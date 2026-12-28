import asyncio
import copy
import importlib
import json
import logging
from datetime import date

import httpx
import pytest

from src import job_agent


MODEL_RESPONSE = {
    "job_summary": "Synthetic SQL role",
    "cv_match": "SQL is documented",
    "uncertainties": ["Experience duration is unknown"],
}
EVALUATION = {
    "verified": True,
    "duplicate": False,
    "continue_evaluation": True,
    "recommendation": "VURDER",
    "job_score": 75,
    "advertisement": {"position": "Synthetic SQL role", "company": "Synthetic AS"},
    "requirement_matches": [{"skill": "SQL", "required": True, "status": "matched"}],
}


@pytest.fixture
def adapter():
    return importlib.import_module("src.services.job_ollama")


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setenv("JOB_AGENT_OLLAMA_ENABLED", "true")
    monkeypatch.delenv("JOB_AGENT_OLLAMA_ENDPOINT", raising=False)
    monkeypatch.delenv("JOB_AGENT_OLLAMA_MODEL", raising=False)


class MockStream(httpx.AsyncByteStream):
    def __init__(self, content):
        self.content = content

    async def __aiter__(self):
        yield self.content


def mock_client(monkeypatch, handler):
    client = httpx.AsyncClient

    def create_client(**kwargs):
        assert kwargs["trust_env"] is False
        assert kwargs["follow_redirects"] is False
        return client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", create_client)


def response(payload, status=200, headers=None):
    body = json.dumps(payload).encode()
    return httpx.Response(status, headers=headers, stream=MockStream(body))


def envelope(content):
    return {"model": "qwen3:4b-instruct", "done": True, "response": content}


def run(adapter, evaluation=EVALUATION):
    return asyncio.run(adapter.maybe_analyze(evaluation))


def test_disabled_by_default_does_not_create_client(adapter, monkeypatch):
    monkeypatch.delenv("JOB_AGENT_OLLAMA_ENABLED", raising=False)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: pytest.fail("client created"))
    assert run(adapter) is None


def test_enabled_valid_response_uses_local_model_and_whitelisted_input(
    adapter, enabled, monkeypatch
):
    def handler(request):
        assert str(request.url) == "http://127.0.0.1:11434/api/generate"
        body = json.loads(request.content)
        assert body["model"] == "qwen3:4b-instruct"
        assert body["stream"] is False
        assert 0 < body["options"]["num_predict"] <= 256
        assert "Synthetic SQL role" in body["prompt"]
        assert "PRIVATE-UNUSED-FIELD" not in body["prompt"]
        return response(envelope(json.dumps(MODEL_RESPONSE)))

    mock_client(monkeypatch, handler)
    evaluation = {**EVALUATION, "private_field": "PRIVATE-UNUSED-FIELD"}
    assert run(adapter, evaluation) == {
        "status": "success",
        "model": "qwen3:4b-instruct",
        "analysis": MODEL_RESPONSE,
    }


@pytest.mark.parametrize(
    "content",
    [
        "not-json",
        json.dumps({"job_summary": "role", "cv_match": "match"}),
        json.dumps({**MODEL_RESPONSE, "unexpected": "field"}),
        json.dumps({**MODEL_RESPONSE, "uncertainties": "not-a-list"}),
        '{"job_summary":"\\ud800","cv_match":"x","uncertainties":[]}',
        '{"job_summary":"a","job_summary":"b","cv_match":"x","uncertainties":[]}',
    ],
)
def test_invalid_model_output_is_rejected(adapter, enabled, monkeypatch, content):
    mock_client(monkeypatch, lambda request: response(envelope(content)))
    assert run(adapter) == {"status": "error", "code": "invalid_response"}


@pytest.mark.parametrize(
    ("exception", "code"),
    [(httpx.ReadTimeout("PRIVATE-TIMEOUT"), "timeout"),
     (httpx.ConnectError("PRIVATE-CONNECTION"), "connection_error")],
)
def test_transport_errors_are_sanitized(adapter, enabled, monkeypatch, caplog, exception, code):
    def handler(request):
        raise exception

    mock_client(monkeypatch, handler)
    with caplog.at_level(logging.DEBUG):
        result = run(adapter)
    assert result == {"status": "error", "code": code}
    assert "PRIVATE-" not in caplog.text


def test_response_over_limit_is_rejected(adapter, enabled, monkeypatch):
    mock_client(
        monkeypatch,
        lambda request: httpx.Response(
            200, stream=MockStream(b"x" * (adapter.MAX_RESPONSE_BYTES + 1))
        ),
    )
    assert run(adapter) == {"status": "error", "code": "response_too_large"}


@pytest.mark.parametrize(
    "payload",
    [
        {"model": "another-model", "done": True, "response": "{}"},
        {"model": "qwen3:4b-instruct", "done": False, "response": "{}"},
    ],
)
def test_unexpected_ollama_envelope_is_rejected(adapter, enabled, monkeypatch, payload):
    mock_client(monkeypatch, lambda request: response(payload))
    assert run(adapter) == {"status": "error", "code": "invalid_response"}


def test_redirect_is_not_followed(adapter, enabled, monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(302, headers={"location": "http://example.com"}, stream=MockStream(b""))

    mock_client(monkeypatch, handler)
    assert run(adapter) == {"status": "error", "code": "http_error"}
    assert len(requests) == 1


def test_total_timeout_cancels_slow_response(adapter, enabled, monkeypatch):
    monkeypatch.setattr(adapter, "TOTAL_TIMEOUT_SECONDS", 0.02)

    async def handler(request):
        await asyncio.sleep(0.2)
        return response(envelope(json.dumps(MODEL_RESPONSE)))

    mock_client(monkeypatch, handler)
    assert run(adapter) == {"status": "error", "code": "timeout"}


def test_total_timeout_cancels_slow_response_body(adapter, enabled, monkeypatch):
    monkeypatch.setattr(adapter, "TOTAL_TIMEOUT_SECONDS", 0.02)

    class SlowStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"{"
            await asyncio.sleep(0.2)
            yield b"}"

    mock_client(monkeypatch, lambda request: httpx.Response(200, stream=SlowStream()))
    assert run(adapter) == {"status": "error", "code": "timeout"}


def test_input_over_limit_is_rejected_without_request(adapter, enabled, monkeypatch):
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: pytest.fail("client created"))
    evaluation = {
        **EVALUATION,
        "advertisement": {"position": "x" * (adapter.MAX_INPUT_BYTES + 1)},
    }
    assert run(adapter, evaluation) == {"status": "error", "code": "input_too_large"}


def test_non_utf8_input_is_rejected_without_request(adapter, enabled, monkeypatch):
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: pytest.fail("client created"))
    evaluation = {**EVALUATION, "advertisement": {"position": "\ud800"}}
    assert run(adapter, evaluation) == {"status": "error", "code": "invalid_input"}


def test_custom_loopback_endpoint_and_model(adapter, enabled, monkeypatch):
    monkeypatch.setenv("JOB_AGENT_OLLAMA_ENDPOINT", "http://127.0.0.1:12345")
    monkeypatch.setenv("JOB_AGENT_OLLAMA_MODEL", "synthetic:local")

    def handler(request):
        assert str(request.url) == "http://127.0.0.1:12345/api/generate"
        assert json.loads(request.content)["model"] == "synthetic:local"
        return response({
            "model": "synthetic:local",
            "done": True,
            "response": json.dumps(MODEL_RESPONSE),
        })

    mock_client(monkeypatch, handler)
    assert run(adapter)["status"] == "success"


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://127.0.0.1:11434",
        "http://example.com:11434",
        "http://192.0.2.1:11434",
        "http://127.0.0.1:11434/api",
        "http://user:password@127.0.0.1:11434",
        "http://127.0.0.1:11434/?redirect=external",
        "http://127.0.0.1:65536",
    ],
)
def test_unexpected_endpoint_is_rejected(adapter, enabled, monkeypatch, endpoint):
    monkeypatch.setenv("JOB_AGENT_OLLAMA_ENDPOINT", endpoint)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: pytest.fail("client created"))
    assert run(adapter) == {"status": "error", "code": "invalid_endpoint"}


def test_invalid_activation_fails_closed(adapter, monkeypatch):
    monkeypatch.setenv("JOB_AGENT_OLLAMA_ENABLED", "yes")
    assert run(adapter) == {"status": "error", "code": "invalid_activation"}


def test_no_raw_model_data_in_logs_on_invalid_response(adapter, enabled, monkeypatch, caplog):
    mock_client(
        monkeypatch,
        lambda request: response(envelope("PRIVATE-MODEL-RESPONSE")),
    )
    evaluation = {
        **EVALUATION,
        "advertisement": {"position": "PRIVATE-PROMPT-MARKER"},
    }
    with caplog.at_level(logging.DEBUG):
        result = run(adapter, evaluation)
    assert result == {"status": "error", "code": "invalid_response"}
    assert "PRIVATE-PROMPT-MARKER" not in caplog.text
    assert "PRIVATE-MODEL-RESPONSE" not in caplog.text


def workflow(monkeypatch, evaluation=EVALUATION, previous_jobs=()):
    monkeypatch.setenv("JOB_AGENT_ENABLED", "true")
    monkeypatch.setattr(job_agent, "default_job_search_profile", lambda: {})
    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])

    def discover(profile, **kwargs):
        return [{"url": "https://example.invalid/synthetic"}]

    async def evaluate(candidate, **kwargs):
        return dict(evaluation)

    return asyncio.run(
        job_agent.run_daily_job_workflow(
            today=date(2026, 12, 19),
            db_path=None,
            search_service=None,
            page_reader=None,
            discover_candidates_func=discover,
            evaluate_candidate_func=evaluate,
            load_previous_jobs_func=lambda db_path: list(previous_jobs),
            verify_action_queue_job_func=None,
        )
    )


def test_disabled_workflow_preserves_existing_evaluation(monkeypatch):
    monkeypatch.delenv("JOB_AGENT_OLLAMA_ENABLED", raising=False)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: pytest.fail("client created"))
    result = workflow(monkeypatch)
    assert result["evaluated_candidates"][0]["evaluation"] == EVALUATION
    assert result["recommendations"][0]["action"] == "VURDER"


def test_enabled_workflow_adds_only_separate_model_result(adapter, enabled, monkeypatch):
    mock_client(monkeypatch, lambda request: response(envelope(json.dumps(MODEL_RESPONSE))))
    result = workflow(monkeypatch)
    evaluation = result["evaluated_candidates"][0]["evaluation"]
    assert {key: value for key, value in evaluation.items() if key != "ollama_analysis"} == EVALUATION
    assert evaluation["ollama_analysis"]["analysis"] == MODEL_RESPONSE
    assert result["recommendations"][0]["action"] == "VURDER"


def test_model_failure_is_not_presented_as_success(adapter, enabled, monkeypatch):
    mock_client(monkeypatch, lambda request: response(envelope("invalid")))
    result = workflow(monkeypatch)
    evaluation = result["evaluated_candidates"][0]["evaluation"]
    assert evaluation["ollama_analysis"] == {"status": "error", "code": "invalid_response"}
    assert {key: value for key, value in evaluation.items() if key != "ollama_analysis"} == EVALUATION
    assert result["recommendations"][0]["action"] == "VURDER"


def test_duplicate_is_not_sent_to_model(adapter, enabled, monkeypatch):
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: pytest.fail("client created"))
    duplicate = {**EVALUATION, "duplicate": True, "continue_evaluation": False}
    result = workflow(monkeypatch, duplicate)
    assert result["evaluated_candidates"][0]["evaluation"] == duplicate


def test_republication_is_not_sent_to_model(adapter, enabled, monkeypatch):
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: pytest.fail("client created"))
    monkeypatch.setattr(
        job_agent,
        "match_republished_job",
        lambda previous, new: {
            "is_republication": True,
            "previous_job_id": 42,
            "requires_confirmation": True,
        },
    )
    result = workflow(monkeypatch, previous_jobs=[{}])
    assert result["republication_matches"]
    assert "ollama_analysis" not in result["evaluated_candidates"][0]["evaluation"]


def report_for(evaluation, activation="enabled"):
    candidate = {"title": "Synthetic SQL role", "url": "https://example.invalid/job"}
    recommendation = {
        "source": "new_candidate",
        "action": "VURDER",
        "reason": "Jobbscore 75 gir anbefalingen VURDER.",
        "candidate": candidate,
        "evaluation": evaluation,
    }
    return job_agent.format_daily_job_recommendations(
        [recommendation],
        evaluated_candidates=[{"candidate": candidate, "evaluation": evaluation}],
        ollama_activation=activation,
    )


def successful_model_result(analysis=None):
    return {
        "status": "success",
        "model": "qwen3:4b-instruct",
        "analysis": copy.deepcopy(MODEL_RESPONSE if analysis is None else analysis),
    }


def test_report_disabled_shows_explicit_status_and_keeps_original_report():
    evaluation = copy.deepcopy(EVALUATION)
    legacy = job_agent.format_daily_job_recommendations([])
    assert legacy == "Ingen jobber å prioritere i dag."
    report = report_for(evaluation, "disabled")
    assert "Lokal AI-vurdering (Qwen3)" in report
    assert "AI-vurdering ikke aktivert" in report
    assert "Jobbscore 75 gir anbefalingen VURDER." in report


def test_report_shows_validated_allowlisted_fields_without_metadata():
    evaluation = {
        **copy.deepcopy(EVALUATION),
        "ollama_analysis": successful_model_result(),
    }
    report = report_for(evaluation)
    assert "Lokal AI-vurdering (Qwen3)" in report
    assert "Synthetic SQL role" in report
    assert "SQL is documented" in report
    assert "Experience duration is unknown" in report
    assert "qwen3:4b-instruct" not in report
    assert '"status"' not in report and '"analysis"' not in report


@pytest.mark.parametrize(
    "model_result",
    [
        None,
        {"status": "error", "code": "timeout"},
        {"status": "error", "code": "connection_error"},
        {"status": "error", "code": "invalid_response"},
        {"status": "success", "model": "qwen3:4b-instruct", "analysis": "{invalid"},
        {"status": "success", "model": "qwen3:4b-instruct", "analysis": {"job_summary": "only"}},
        {"status": "success", "model": "qwen3:4b-instruct", "analysis": {**MODEL_RESPONSE, "extra": "PRIVATE-UNKNOWN"}},
        {**successful_model_result(), "prompt": "PRIVATE-PROMPT"},
        {"status": "success", "model": "other-model", "analysis": MODEL_RESPONSE},
    ],
)
def test_report_missing_errors_and_invalid_results_are_unavailable(model_result):
    evaluation = copy.deepcopy(EVALUATION)
    if model_result is not None:
        evaluation["ollama_analysis"] = model_result
    report = report_for(evaluation)
    assert "AI-vurdering utilgjengelig" in report
    for private in ("timeout", "connection_error", "invalid_response", "PRIVATE-UNKNOWN", "PRIVATE-PROMPT", "{invalid"):
        assert private not in report


def test_report_neutralizes_html_markdown_controls_and_secrets():
    analysis = {
        "job_summary": "<script>alert(1)</script> **synthetic** [link](https://evil.invalid)",
        "cv_match": "SQL\r\n# heading token=PRIVATESECRET password%3DPRIVATEENCODED",
        "uncertainties": ["![image](https://evil.invalid/a) \u202eFOO"],
    }
    evaluation = {**copy.deepcopy(EVALUATION), "ollama_analysis": successful_model_result(analysis)}
    report = report_for(evaluation)
    section = report.split("Lokal AI-vurdering (Qwen3)", 1)[1]
    for unsafe in ("<script>", "</script>", "**", "[link]", "![", "](", "\u202e", "PRIVATESECRET", "PRIVATEENCODED", "# heading"):
        assert unsafe not in section
    assert "synthetic" in section and "SQL" in section
    assert "https://evil.invalid" not in section


@pytest.mark.parametrize(
    "text",
    ["raw_prompt PRIVATE-MARKER", "response: PRIVATE-MARKER", "raw&#95;prompt PRIVATE-MARKER"],
)
def test_report_rejects_raw_prompt_or_response_labels(text):
    analysis = {**MODEL_RESPONSE, "job_summary": text}
    evaluation = {**copy.deepcopy(EVALUATION), "ollama_analysis": successful_model_result(analysis)}
    report = report_for(evaluation)
    assert "AI-vurdering utilgjengelig" in report
    assert "PRIVATE-MARKER" not in report


def test_report_bounds_text_and_preserves_all_uncertainties():
    analysis = {
        "job_summary": "x" * 1000,
        "cv_match": "SQL",
        "uncertainties": [f"Unknown {index}" for index in range(8)],
    }
    evaluation = {**copy.deepcopy(EVALUATION), "ollama_analysis": successful_model_result(analysis)}
    section = report_for(evaluation).split("Lokal AI-vurdering (Qwen3)", 1)[1]
    assert "x" * 240 + " …" in section
    assert "x" * 241 not in section
    assert all(f"Unknown {index}" in section for index in range(8))


def test_report_keeps_history_and_duplicate_state_unchanged():
    history = [{"JobID": 3, "Position": "Synthetic role", "Status": "Avslag", "Applied": 0}]
    before = copy.deepcopy(history)
    legacy = job_agent.format_daily_job_recommendations([], history_matches=history)
    report = job_agent.format_daily_job_recommendations(
        [], history_matches=history, ollama_activation="disabled"
    )
    assert report.startswith(legacy + "\n\n")
    assert "Tidligere avslått" in report
    assert history == before


def test_report_invalid_activation_and_empty_results_are_unavailable():
    for activation in ("invalid", "enabled"):
        report = job_agent.format_daily_job_recommendations([], ollama_activation=activation)
        assert report.startswith("Ingen jobber å prioritere i dag.")
        assert "AI-vurdering utilgjengelig" in report


def test_report_preserves_recommendation_order_with_mixed_model_results():
    first = {"title": "Synthetic first"}
    second = {"title": "Synthetic second"}
    first_eval = {**copy.deepcopy(EVALUATION), "ollama_analysis": successful_model_result()}
    second_eval = {
        **copy.deepcopy(EVALUATION),
        "ollama_analysis": {"status": "error", "code": "timeout"},
    }
    recommendations = [
        {"source": "new_candidate", "action": "SØK", "reason": "First", "candidate": first, "evaluation": first_eval},
        {"source": "new_candidate", "action": "VURDER", "reason": "Second", "candidate": second, "evaluation": second_eval},
    ]
    evaluated = [
        {"candidate": first, "evaluation": first_eval},
        {"candidate": second, "evaluation": second_eval},
    ]
    legacy = job_agent.format_daily_job_recommendations(recommendations, evaluated_candidates=evaluated)
    report = job_agent.format_daily_job_recommendations(
        recommendations, evaluated_candidates=evaluated, ollama_activation="enabled"
    )
    assert report.startswith(legacy + "\n\n")
    assert "Kandidat 1:" in report and "Kandidat 2:" in report
    assert "SQL is documented" in report and "AI-vurdering utilgjengelig" in report


def test_report_does_not_change_matching_recommendations_or_history():
    evaluation = {**copy.deepcopy(EVALUATION), "ollama_analysis": successful_model_result()}
    before = copy.deepcopy(evaluation)
    report = report_for(evaluation)
    assert evaluation == before
    assert evaluation["job_score"] == 75
    assert evaluation["recommendation"] == "VURDER"
    assert evaluation["duplicate"] is False
    assert "Jobbscore 75 gir anbefalingen VURDER." in report


def test_runner_report_uses_workflow_activation_snapshot(adapter, enabled, monkeypatch):
    from src.job_agent_startup_runner import _format_daily_report

    mock_client(monkeypatch, lambda request: response(envelope(json.dumps(MODEL_RESPONSE))))
    result = workflow(monkeypatch)
    monkeypatch.setenv("JOB_AGENT_OLLAMA_ENABLED", "false")
    report = _format_daily_report(result)
    assert "Lokal AI-vurdering (Qwen3)" in report
    assert "SQL is documented" in report
    assert "AI-vurdering ikke aktivert" not in report


def test_runner_report_without_adapter_is_backward_compatible(monkeypatch):
    from src.job_agent_startup_runner import _format_daily_report

    monkeypatch.delenv("JOB_AGENT_OLLAMA_ENABLED", raising=False)
    result = workflow(monkeypatch)
    monkeypatch.setenv("JOB_AGENT_OLLAMA_ENABLED", "true")
    report = _format_daily_report(result)
    assert "AI-vurdering ikke aktivert" in report
    assert "Synthetic SQL role" in report
    assert "VURDER" in report
