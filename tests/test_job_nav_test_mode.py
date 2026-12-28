import asyncio
import importlib
import json
import logging
import socket
from datetime import date
from email.message import Message
from unittest.mock import AsyncMock

import httpx
import pytest

from src.services import job_evaluation, job_ollama, job_readonly_reader


AD_ID = "00000000-0000-0000-0000-000000000001"
AD_URL = f"https://arbeidsplassen.nav.no/stillinger/stilling/{AD_ID}"
PROFILE = {"skills": {"SQL": {"status": "documented"}}}


@pytest.fixture
def nav():
    return importlib.import_module("src.services.job_nav_test")


@pytest.fixture(autouse=True)
def jobagent_enabled(monkeypatch):
    monkeypatch.setenv("JOB_AGENT_ENABLED", "true")
    monkeypatch.delenv("JOB_AGENT_CV_PATH", raising=False)


@pytest.fixture
def no_database(monkeypatch):
    monkeypatch.setattr(job_evaluation, "find_existing_job", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        job_evaluation,
        "compare_job_ad_with_database",
        lambda *args, **kwargs: {"status": "new", "requires_confirmation": False},
    )


def advertisement():
    data = {
        "@type": "JobPosting",
        "title": "Synthetic developer",
        "hiringOrganization": {"name": "Synthetic company"},
        "description": (
            "<h3>Kvalifikasjoner</h3><ul><li>Du må ha erfaring med SQL</li></ul>"
        ),
    }
    return (
        '<script type="application/ld+json">'
        + json.dumps(data)
        + "</script>"
        + '<a href="https://example.invalid/SECRET-LINK">link</a>'
        + '<img src="https://example.invalid/SECRET-IMAGE">'
    ).encode()


@pytest.fixture
def http(monkeypatch):
    requests = []
    state = {"status": 200, "statuses": [], "body": advertisement(), "error": None}

    class Response:
        def __init__(self):
            self.status = state["statuses"].pop(0) if state["statuses"] else state["status"]
            self.headers = Message()
            self.headers["Content-Type"] = "text/html; charset=utf-8"
            self.headers["Location"] = AD_URL

        def getheader(self, name):
            return self.headers.get(name)

        def read(self, limit):
            return state["body"][:limit]

    class Connection:
        def request(self, method, path, headers):
            requests.append((method, path, headers))
            if state["error"]:
                raise state["error"]

        def getresponse(self):
            return Response()

        def close(self):
            pass

    monkeypatch.setattr(job_readonly_reader, "_resolve_public", lambda host: "93.184.216.34")
    monkeypatch.setattr(
        job_readonly_reader, "_connection", lambda host, address, timeout: Connection()
    )
    return requests, state


def run(nav, *, advertisement_id=AD_ID, enabled=True):
    return asyncio.run(
        nav.run_nav_test(
            advertisement_id=advertisement_id,
            enabled=enabled,
            db_path="unused-synthetic-database",
            candidate_profile=PROFILE,
            today=date(2026, 12, 23),
        )
    )


def test_disabled_by_default_does_not_fetch(nav, http):
    requests, _ = http
    with pytest.raises(nav.NavTestError, match="not enabled"):
        asyncio.run(nav.run_nav_test(advertisement_id=AD_ID, db_path="unused"))
    assert requests == []


def test_jobagent_must_also_be_enabled(nav, http, monkeypatch):
    requests, _ = http
    monkeypatch.setenv("JOB_AGENT_ENABLED", "false")
    with pytest.raises(RuntimeError):
        run(nav)
    assert requests == []


@pytest.mark.parametrize("db_path", [None, "", "  "])
def test_missing_database_path_stops_before_request(nav, http, db_path):
    requests, _ = http
    with pytest.raises(nav.NavTestError, match="database path"):
        asyncio.run(nav.run_nav_test(advertisement_id=AD_ID, enabled=True, db_path=db_path))
    assert requests == []


@pytest.mark.parametrize("enabled", [False, None, "true", 1])
def test_only_explicit_boolean_activation_is_accepted(nav, http, enabled):
    requests, _ = http
    with pytest.raises(nav.NavTestError):
        run(nav, enabled=enabled)
    assert requests == []


@pytest.mark.parametrize(
    "ad_id",
    [None, "", "not-a-uuid", f" {AD_ID}", AD_ID + "/extra", AD_URL, AD_ID + "?x=1"],
)
def test_invalid_or_missing_id_stops_before_request(nav, http, ad_id):
    requests, _ = http
    with pytest.raises(nav.NavTestError):
        run(nav, advertisement_id=ad_id)
    assert requests == []


@pytest.mark.parametrize(
    "url",
    [
        AD_URL.replace("https:", "http:"),
        AD_URL.replace("arbeidsplassen.nav.no", "evil.invalid"),
        AD_URL.replace("arbeidsplassen.nav.no", "arbeidsplassen.nav.no:444"),
        AD_URL.replace("arbeidsplassen.nav.no", "user@arbeidsplassen.nav.no"),
        AD_URL + "?secret=value",
        AD_URL + "#fragment",
        AD_URL.replace(AD_ID, "00000000-0000-0000-0000-000000000002"),
    ],
)
def test_unexpected_url_is_rejected_before_request(nav, http, url):
    requests, _ = http
    with pytest.raises(nav.NavTestError):
        nav._fetch_nav_test_page(AD_ID, url)
    assert requests == []


def test_valid_advertisement_uses_one_get_and_existing_matching(
    nav, http, no_database, monkeypatch
):
    requests, _ = http
    monkeypatch.delenv("JOB_AGENT_OLLAMA_ENABLED", raising=False)
    monkeypatch.setattr(job_ollama, "maybe_analyze", AsyncMock(return_value=None))
    result = run(nav)
    assert result["verified"] is True
    assert result["advertisement"]["position"] == "Synthetic developer"
    assert result["advertisement"]["company"] == "Synthetic company"
    assert result["advertisement"]["url"] == AD_URL
    assert len(requests) == 1
    assert requests[0][0:2] == ("GET", f"/stillinger/stilling/{AD_ID}")
    assert "Authorization" not in requests[0][2]
    assert "Cookie" not in requests[0][2]


@pytest.mark.parametrize("status", [301, 302, 307, 308, 401, 403, 404, 429, 500, 503])
def test_http_failures_stop_without_model_or_followup(
    nav, http, monkeypatch, status
):
    requests, state = http
    state["status"] = status
    model = AsyncMock()
    monkeypatch.setenv("JOB_AGENT_OLLAMA_ENABLED", "true")
    monkeypatch.setattr(job_ollama, "maybe_analyze", model)
    with pytest.raises(nav.NavTestError):
        run(nav)
    assert len(requests) == 1
    model.assert_not_awaited()


@pytest.mark.parametrize("error", [socket.timeout("SECRET-TIMEOUT"), OSError("SECRET-CONNECTION")])
def test_transport_errors_stop_without_retry_or_raw_logs(
    nav, http, monkeypatch, caplog, error
):
    requests, state = http
    state["error"] = error
    model = AsyncMock()
    monkeypatch.setenv("JOB_AGENT_OLLAMA_ENABLED", "true")
    monkeypatch.setattr(job_ollama, "maybe_analyze", model)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(nav.NavTestError) as caught:
            run(nav)
    assert len(requests) == 1
    assert "SECRET" not in str(caught.value)
    assert "SECRET" not in caplog.text
    model.assert_not_awaited()


def test_dns_failure_stops_before_request_or_model(nav, http, monkeypatch):
    requests, _ = http

    def fail_dns(host):
        raise job_readonly_reader.JobPageReadError("SECRET-DNS-DATA")

    monkeypatch.setattr(job_readonly_reader, "_resolve_public", fail_dns)
    model = AsyncMock()
    monkeypatch.setenv("JOB_AGENT_OLLAMA_ENABLED", "true")
    monkeypatch.setattr(job_ollama, "maybe_analyze", model)
    with pytest.raises(nav.NavTestError) as caught:
        run(nav)
    assert "SECRET-DNS-DATA" not in str(caught.value)
    assert requests == []
    model.assert_not_awaited()


@pytest.mark.parametrize(
    "body",
    [
        b"<html>SECRET-RAW-ADVERTISEMENT</html>",
        b'<script type="application/ld+json">'
        b'{"@type":"JobPosting","title":"SECRET-RAW-ADVERTISEMENT"}</script>',
    ],
)
def test_invalid_advertisement_does_not_reach_model(nav, http, monkeypatch, caplog, body):
    requests, state = http
    state["body"] = body
    model = AsyncMock()
    monkeypatch.setenv("JOB_AGENT_OLLAMA_ENABLED", "true")
    monkeypatch.setattr(job_ollama, "maybe_analyze", model)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(nav.NavTestError):
            run(nav)
    assert len(requests) == 1
    assert "SECRET-RAW-ADVERTISEMENT" not in caplog.text
    model.assert_not_awaited()


def test_metadata_only_advertisement_does_not_reach_model(nav, http, no_database, monkeypatch):
    requests, state = http
    data = {
        "@type": "JobPosting",
        "title": "Synthetic developer",
        "hiringOrganization": {"name": "Synthetic company"},
    }
    state["body"] = ('<script type="application/ld+json">' + json.dumps(data) + "</script>").encode()
    model = AsyncMock()
    monkeypatch.setenv("JOB_AGENT_OLLAMA_ENABLED", "true")
    monkeypatch.setattr(job_ollama, "maybe_analyze", model)
    with pytest.raises(nav.NavTestError):
        run(nav)
    assert len(requests) == 1
    model.assert_not_awaited()


def test_oversized_advertisement_does_not_reach_model(nav, http, monkeypatch):
    requests, state = http
    state["body"] = b"x" * (2 * 1024 * 1024 + 1)
    model = AsyncMock()
    monkeypatch.setenv("JOB_AGENT_OLLAMA_ENABLED", "true")
    monkeypatch.setattr(job_ollama, "maybe_analyze", model)
    with pytest.raises(nav.NavTestError):
        run(nav)
    assert len(requests) == 1
    model.assert_not_awaited()


def test_evaluation_failure_is_sanitized_and_does_not_reach_model(nav, http, monkeypatch, caplog):
    requests, _ = http

    def fail_evaluation(*args, **kwargs):
        raise ValueError("SECRET-EVALUATION-DATA")

    monkeypatch.setattr(nav, "evaluate_job_ad", fail_evaluation)
    model = AsyncMock()
    monkeypatch.setenv("JOB_AGENT_OLLAMA_ENABLED", "true")
    monkeypatch.setattr(job_ollama, "maybe_analyze", model)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(nav.NavTestError) as caught:
            run(nav)
    assert "SECRET-EVALUATION-DATA" not in str(caught.value)
    assert "SECRET-EVALUATION-DATA" not in caplog.text
    assert len(requests) == 1
    model.assert_not_awaited()


@pytest.mark.parametrize(
    "model_result",
    [
        {"status": "error", "code": "timeout"},
        {
            "status": "success",
            "model": "qwen3:4b-instruct",
            "analysis": {"job_summary": "Synthetic", "cv_match": "SQL", "uncertainties": []},
        },
    ],
)
def test_enabled_model_is_called_once_without_changing_matching(
    nav, http, no_database, monkeypatch, model_result
):
    requests, _ = http
    monkeypatch.delenv("JOB_AGENT_OLLAMA_ENABLED", raising=False)
    baseline = run(nav)
    model = AsyncMock(return_value=model_result)
    monkeypatch.setenv("JOB_AGENT_OLLAMA_ENABLED", "true")
    monkeypatch.setattr(job_ollama, "maybe_analyze", model)
    result = run(nav)
    model.assert_awaited_once()
    assert result.pop("ollama_analysis") == model_result
    assert result == baseline
    assert len(requests) == 2


def test_real_adapter_uses_one_mocked_ollama_request(nav, http, no_database, monkeypatch):
    requests, _ = http
    model_requests = []
    analysis = {"job_summary": "Synthetic", "cv_match": "SQL", "uncertainties": []}

    class ModelStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield json.dumps(
                {"model": "qwen3:4b-instruct", "done": True, "response": json.dumps(analysis)}
            ).encode()

    def handle_model(request):
        model_requests.append(request)
        return httpx.Response(200, stream=ModelStream())

    client = httpx.AsyncClient
    monkeypatch.setattr(
        job_ollama.httpx,
        "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(handle_model), **kwargs),
    )
    monkeypatch.setenv("JOB_AGENT_OLLAMA_ENABLED", "true")
    monkeypatch.delenv("JOB_AGENT_OLLAMA_MODEL", raising=False)
    monkeypatch.delenv("JOB_AGENT_OLLAMA_ENDPOINT", raising=False)
    result = run(nav)
    assert len(requests) == 1
    assert len(model_requests) == 1
    assert result["ollama_analysis"]["analysis"] == analysis


def test_duplicate_is_not_sent_to_the_model(nav, http, monkeypatch):
    requests, _ = http
    monkeypatch.setattr(
        nav,
        "evaluate_job_ad",
        lambda *args, **kwargs: {
            "duplicate": True,
            "continue_evaluation": False,
            "history_match": {"requires_confirmation": False},
        },
    )
    model = AsyncMock()
    monkeypatch.setenv("JOB_AGENT_OLLAMA_ENABLED", "true")
    monkeypatch.setattr(job_ollama, "maybe_analyze", model)
    result = run(nav)
    assert result["duplicate"] is True
    assert len(requests) == 1
    model.assert_not_awaited()


def test_existing_reader_still_follows_safe_redirects(http):
    requests, state = http
    state["statuses"] = [302, 200]
    page = job_readonly_reader.fetch_job_page(AD_URL)
    assert page.url == AD_URL
    assert len(requests) == 2


def test_no_alternative_sources_are_used(nav, http, no_database, monkeypatch):
    from src import job_agent

    requests, _ = http
    monkeypatch.delenv("JOB_AGENT_OLLAMA_ENABLED", raising=False)
    for name in (
        "discover_job_candidates",
        "search_jobs",
        "find_job_advertisement",
        "verify_action_queue_job",
    ):
        monkeypatch.setattr(job_agent, name, lambda *args, **kwargs: pytest.fail("unexpected source"))
    run(nav)
    assert len(requests) == 1
