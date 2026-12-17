import asyncio
import hashlib
import json
import logging
import runpy
import sqlite3
import sys
from contextlib import closing
from datetime import date
from types import SimpleNamespace

import httpx
import pytest

from src import job_agent


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "jobs.db"
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(
            "CREATE TABLE jobs (JobID INTEGER PRIMARY KEY, Position TEXT NOT NULL, "
            "CompanyName TEXT NOT NULL, Location TEXT, Deadline DATE, JobURL TEXT, "
            "Applied INTEGER DEFAULT 0, Status TEXT DEFAULT 'Vurderes', "
            "Notes TEXT, Priority TEXT)"
        )
        connection.commit()
    return path


def events(caplog):
    return [
        json.loads(record.getMessage())
        for record in caplog.records
        if record.name == "jobagent.timing"
    ]


def setup_discovery(monkeypatch):
    monkeypatch.setattr(job_agent, "build_job_search_queries", lambda *a, **k: ["role"])
    monkeypatch.setattr(
        job_agent,
        "build_direct_finn_result_page_requests",
        lambda profile: [
            {"query": "role", "page_url": "https://finn.no/job/search", "max_candidates": 10}
        ],
    )


class Search:
    def search(self, *args, **kwargs):
        return []


class Provider:
    def fetch_feed(self, **kwargs):
        return []


async def result_page(**kwargs):
    return [{"source": "finn_result_page", "url": "https://www.finn.no/job/ad/123"}]


async def workflow(db_path, page_reader):
    return await job_agent.run_daily_job_workflow(
        today=date(2026, 12, 17),
        db_path=db_path,
        search_service=Search(),
        page_reader=page_reader,
        arbeidsplassen_provider=Provider(),
        read_finn_result_page_candidates_func=result_page,
        verify_action_queue_job_func=None,
        load_previous_jobs_func=lambda path: [],
    )


@pytest.mark.anyio
async def test_timing_covers_workflow_and_preserves_results(
    db_path, monkeypatch, caplog
):
    setup_discovery(monkeypatch)
    monkeypatch.delenv("JOB_AGENT_CV_PATH", raising=False)
    before = hashlib.sha256(db_path.read_bytes()).hexdigest()

    class Reader:
        async def read_page(self, url):
            return SimpleNamespace(
                title="Synthetic",
                url=url,
                snapshot='<script type="application/ld+json">'
                '{"@type":"JobPosting","title":"Synthetic"}</script>',
            )

    with caplog.at_level(logging.INFO, logger="jobagent.timing"):
        result = await workflow(db_path, Reader())
        report = job_agent.format_daily_job_recommendations(
            result["recommendations"],
            registration_proposals=[{"position": "Synthetic", "action": "register"}],
        )
        job_agent.format_daily_report_summary(result, date(2026, 12, 17))

    logged = events(caplog)
    phases = {item["phase"] for item in logged}
    assert {
        "workflow", "arbeidsplassen_request", "searxng_search",
        "finn_result_page", "candidate_normalization", "finn_candidate_normalization", "advertisement_read",
        "advertisement_parsing", "candidate_evaluation", "database_comparison",
        "report_formatting", "registration_proposal_formatting",
    } <= phases
    assert all(item["event"] == "jobagent_timing" for item in logged)
    assert all(item["status"] == "success" and item["duration_ms"] >= 0 for item in logged)
    for phase in ("advertisement_read", "advertisement_parsing", "database_comparison", "candidate_evaluation"):
        assert any(e["phase"] == phase and e["candidate_index"] == 1 for e in logged)
    assert len(result["evaluated_candidates"]) == 1
    assert result["evaluated_candidates"][0]["evaluation"]["verified"] is True
    assert result["registration_proposals"] == []
    assert "Synthetic" in report
    assert hashlib.sha256(db_path.read_bytes()).hexdigest() == before
    assert "https://" not in json.dumps(logged)
    assert "Synthetic" not in json.dumps(logged)
    with caplog.at_level(logging.CRITICAL, logger="jobagent.timing"):
        assert await workflow(db_path, Reader()) == result


@pytest.mark.anyio
async def test_failed_advertisement_retains_safe_timing(db_path, monkeypatch, caplog):
    setup_discovery(monkeypatch)

    class Reader:
        async def read_page(self, url):
            raise httpx.RemoteProtocolError("secret-token and CV content")

    with caplog.at_level(logging.INFO, logger="jobagent.timing"):
        result = await workflow(db_path, Reader())
    logged = events(caplog)
    for phase in ("advertisement_read", "candidate_evaluation"):
        assert any(
            e["phase"] == phase and e["status"] == "failure"
            and e["exception_type"] == "RemoteProtocolError"
            for e in logged
        )
    assert result["evaluated_candidates"] == []
    assert "secret-token" not in json.dumps(logged)
    assert "CV content" not in json.dumps(logged)


@pytest.mark.anyio
async def test_cancellation_is_propagated_and_logged(db_path, monkeypatch, caplog):
    setup_discovery(monkeypatch)
    entered = asyncio.Event()
    finished = asyncio.Event()
    before = hashlib.sha256(db_path.read_bytes()).hexdigest()

    class Reader:
        async def read_page(self, url):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                finished.set()

    with caplog.at_level(logging.INFO, logger="jobagent.timing"):
        task = asyncio.create_task(workflow(db_path, Reader()))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    logged = events(caplog)
    for phase in ("advertisement_read", "candidate_evaluation", "workflow"):
        assert any(
            e["phase"] == phase and e["status"] == "cancelled"
            and e["exception_type"] == "CancelledError"
            for e in logged
        )
    assert finished.is_set()
    assert hashlib.sha256(db_path.read_bytes()).hexdigest() == before


def test_timing_uses_monotonic_clock_and_ignores_handled_exceptions(
    monkeypatch, caplog
):
    from src.services import jobagent_timing

    ticks = iter([1.0, 1.125])
    monkeypatch.setattr(jobagent_timing, "time", SimpleNamespace(perf_counter=lambda: next(ticks)))
    with caplog.at_level(logging.INFO, logger="jobagent.timing"):
        try:
            raise ValueError("not a timing failure")
        except ValueError:
            with jobagent_timing.measure("test"):
                pass
    assert events(caplog) == [{
        "event": "jobagent_timing",
        "phase": "test",
        "duration_ms": 125.0,
        "status": "success",
    }]


@pytest.mark.anyio
async def test_failed_result_page_is_timed_and_does_not_expose_details(
    db_path, monkeypatch, caplog
):
    setup_discovery(monkeypatch)

    async def failed_page(**kwargs):
        raise httpx.RemoteProtocolError("secret-token")

    with caplog.at_level(logging.INFO, logger="jobagent.timing"):
        result = await job_agent.run_daily_job_workflow(
            today=date(2026, 12, 17),
            db_path=db_path,
            search_service=Search(),
            page_reader=object(),
            arbeidsplassen_provider=Provider(),
            read_finn_result_page_candidates_func=failed_page,
            verify_action_queue_job_func=None,
            load_previous_jobs_func=lambda path: [],
        )
    logged = events(caplog)
    assert any(
        e["phase"] == "finn_result_page" and e["status"] == "failure"
        and e["exception_type"] == "RemoteProtocolError"
        for e in logged
    )
    assert result["discovery_errors"] == ["finn: RemoteProtocolError"]
    assert "secret-token" not in json.dumps(logged)


@pytest.mark.anyio
async def test_finn_result_page_read_and_parsing_are_timed_separately(caplog):
    class Reader:
        async def read_page(self, url):
            return SimpleNamespace(
                url=url,
                snapshot='<a href="https://www.finn.no/job/ad/123">Job</a>',
            )

    with caplog.at_level(logging.INFO, logger="jobagent.timing"):
        candidates = await job_agent.read_finn_result_page_candidates(
            query="role",
            page_url="https://www.finn.no/job/search",
            page_reader=Reader(),
        )
    assert candidates[0]["url"] == "https://www.finn.no/job/ad/123"
    assert {item["phase"] for item in events(caplog)} == {
        "finn_result_page_read", "finn_result_page_parsing",
    }


@pytest.mark.filterwarnings(
    "ignore:.*src.job_agent_startup_runner.*found in sys.modules:RuntimeWarning"
)
def test_cli_emits_timing_to_stderr_without_changing_json(monkeypatch, capsys):
    logger = logging.getLogger("jobagent.timing")
    previous_level, previous_handlers, previous_propagate = (
        logger.level, logger.handlers[:], logger.propagate
    )
    result = {
        "created_count": 0, "duplicate_count": 0, "new_candidates": [],
        "evaluated_candidates": [], "action_queue": [], "registration_proposals": [],
    }

    def fake_run(coroutine):
        coroutine.close()
        return result

    monkeypatch.setattr(asyncio, "run", fake_run)
    monkeypatch.setattr(sys, "argv", ["job_agent_startup_runner", "--dry-run"])
    try:
        runpy.run_module("src.job_agent_startup_runner", run_name="__main__")
        captured = capsys.readouterr()
    finally:
        logger.handlers = previous_handlers
        logger.setLevel(previous_level)
        logger.propagate = previous_propagate

    assert json.loads(captured.out)["dry_run"] is True
    timing_event = json.loads(captured.err)
    assert timing_event["phase"] == "report_formatting"
    assert timing_event["status"] == "success"
