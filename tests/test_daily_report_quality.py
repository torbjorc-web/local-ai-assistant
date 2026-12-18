from datetime import date

import pytest

from src.job_agent import (
    format_daily_report_summary,
    run_daily_job_workflow,
)


def _result(**overrides):
    result = {
        "new_candidates": [{"url": "https://example.com/1"}] * 3,
        "evaluated_candidates": [{}] * 3,
        "duplicate_count": 2,
        "republication_matches": [{}],
        "registration_proposals": [{}, {}],
        "recommendations": [],
        "discovery_errors": [],
    }
    result.update(overrides)
    return result


def test_summary_reports_date_and_counts():
    summary = format_daily_report_summary(_result(), date(2026, 12, 17))

    assert "DAGLIG JOBBRAPPORT 2026-12-17" in summary
    assert "Kandidater funnet: 3" in summary
    assert "Evaluerte kandidater: 3" in summary
    assert "Eksisterende treff i databasen: 2" in summary
    assert "Mulige gjenutlysninger: 1" in summary
    assert "Registreringsforslag: 2" in summary
    assert "Feil i jobbsøk: ingen" in summary


def test_summary_lists_discovery_errors_without_secrets():
    summary = format_daily_report_summary(
        _result(discovery_errors=["arbeidsplassen: ResponseError"]),
        date(2026, 12, 17),
    )

    assert "Feil i jobbsøk: 1" in summary
    assert "arbeidsplassen: ResponseError" in summary
    assert "ingen" not in summary


def test_summary_tolerates_missing_keys():
    summary = format_daily_report_summary({}, date(2026, 12, 17))

    assert "Kandidater funnet: Ikke tilgjengelig" in summary
    assert "Feil i jobbsøk: Ikke tilgjengelig" in summary


def test_cli_report_has_summary_even_without_recommendations(
    monkeypatch, tmp_path, capsys
):
    from src import job_agent_startup_runner as runner

    async def fake_main(*, dry_run=False):
        return _result(
            new_candidates=[],
            evaluated_candidates=[],
            duplicate_count=0,
            republication_matches=[],
            registration_proposals=[],
            discovery_errors=["finn: RuntimeError"],
        )

    monkeypatch.setattr(runner, "main", fake_main)
    sent = []

    runner.run_cli(
        [],
        output_path=tmp_path / "report.txt",
        delivery_func=sent.append,
    )

    report = (tmp_path / "report.txt").read_text(encoding="utf-8")
    assert "DAGLIG JOBBRAPPORT" in report
    assert "Ingen jobber å prioritere i dag." in report
    assert "finn: RuntimeError" in report
    assert sent == [report]
    assert "DAGLIG JOBBRAPPORT" in capsys.readouterr().out


@pytest.mark.anyio
async def test_workflow_isolates_finn_remote_protocol_error(tmp_path):
    import hashlib
    import sqlite3

    import httpx

    db_path = tmp_path / "jobs.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "CREATE TABLE jobs (JobID INTEGER PRIMARY KEY, Position TEXT NOT NULL, "
            "CompanyName TEXT NOT NULL, Location TEXT, Deadline DATE, JobURL TEXT, "
            "Applied INTEGER DEFAULT 0, Status TEXT DEFAULT 'Vurderes', "
            "Notes TEXT, Priority TEXT)"
        )
    connection.close()
    before = hashlib.sha256(db_path.read_bytes()).hexdigest()

    good_url = "https://www.finn.no/job/ad/9000000002"

    class FakeSearch:
        def search(self, query, time_range=None):
            return []

    read_urls = []

    async def fake_read(*, query, page_url, page_reader, max_candidates=10):
        read_urls.append(page_url)
        if len(read_urls) == 1:
            raise httpx.RemoteProtocolError(
                "Server disconnected without sending a response."
            )
        if len(read_urls) == 2:
            return [{"source": "finn_result_page", "query": query, "url": good_url}]
        return []

    async def fake_evaluate(candidate, *, page_reader, db_path, candidate_profile):
        return {"verified": False, "duplicate": False}

    result = await run_daily_job_workflow(
        today=date(2026, 12, 17),
        db_path=db_path,
        search_service=FakeSearch(),
        page_reader=object(),
        evaluate_candidate_func=fake_evaluate,
        read_finn_result_page_candidates_func=fake_read,
        verify_action_queue_job_func=None,
        load_previous_jobs_func=lambda db_path: [],
    )

    assert len(read_urls) > 2
    assert good_url in [c["url"] for c in result["new_candidates"]]
    assert "finn: RemoteProtocolError" in result["discovery_errors"]
    summary = format_daily_report_summary(result, date(2026, 12, 17))
    assert "finn: RemoteProtocolError" in summary
    assert hashlib.sha256(db_path.read_bytes()).hexdigest() == before


@pytest.mark.anyio
async def test_workflow_records_finn_and_arbeidsplassen_failures(tmp_path):
    import sqlite3

    db_path = tmp_path / "jobs.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "CREATE TABLE jobs (JobID INTEGER PRIMARY KEY, Position TEXT NOT NULL, "
            "CompanyName TEXT NOT NULL, Location TEXT, Deadline DATE, JobURL TEXT, "
            "Applied INTEGER DEFAULT 0, Status TEXT DEFAULT 'Vurderes', "
            "Notes TEXT, Priority TEXT)"
        )
    connection.close()

    class FailingProvider:
        def fetch_feed(self, *, profile, diagnostics=None):
            raise OSError("401 token=secret-value")

    class EmptySearch:
        def search(self, query, time_range=None):
            return []

    async def failing_read(**kwargs):
        raise RuntimeError("Ego Bridge returned HTTP 500 key=secret-value")

    result = await run_daily_job_workflow(
        today=date(2026, 12, 17),
        db_path=db_path,
        search_service=EmptySearch(),
        page_reader=object(),
        arbeidsplassen_provider=FailingProvider(),
        read_finn_result_page_candidates_func=failing_read,
        verify_action_queue_job_func=None,
        load_previous_jobs_func=lambda db_path: [],
    )

    errors = result["discovery_errors"]
    assert "arbeidsplassen: OSError" in errors
    assert any(error.startswith("finn: RuntimeError") for error in errors)
    assert "secret-value" not in " ".join(errors)


def _empty_jobs_db(tmp_path):
    import sqlite3

    db_path = tmp_path / "jobs.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "CREATE TABLE jobs (JobID INTEGER PRIMARY KEY, Position TEXT NOT NULL, "
            "CompanyName TEXT NOT NULL, Location TEXT, Deadline DATE, JobURL TEXT, "
            "Applied INTEGER DEFAULT 0, Status TEXT DEFAULT 'Vurderes', "
            "Notes TEXT, Priority TEXT)"
        )
    connection.close()
    return db_path


async def _run_with_ads(tmp_path, urls, evaluate):
    db_path = tmp_path / "jobs.db"
    if not db_path.exists():
        _empty_jobs_db(tmp_path)
    class EmptySearch:
        def search(self, query, time_range=None):
            return []

    served = []

    async def fake_read(*, query, page_url, page_reader, max_candidates=10):
        if served:
            return []
        served.append(page_url)
        return [
            {"source": "finn_result_page", "query": query, "url": url}
            for url in urls
        ]

    return await run_daily_job_workflow(
        today=date(2026, 12, 17),
        db_path=db_path,
        search_service=EmptySearch(),
        page_reader=object(),
        evaluate_candidate_func=evaluate,
        read_finn_result_page_candidates_func=fake_read,
        verify_action_queue_job_func=None,
        load_previous_jobs_func=lambda db_path: [],
    )


BAD_AD = "https://www.finn.no/job/ad/1"
GOOD_AD = "https://www.finn.no/job/ad/2"


@pytest.mark.anyio
async def test_workflow_skips_ad_with_ego_bridge_http_500(tmp_path):
    from src.services.ego_browser import EgoBrowserResponseError

    evaluated = []

    async def evaluate(candidate, *, page_reader, db_path, candidate_profile):
        if candidate["url"] == BAD_AD:
            raise EgoBrowserResponseError(
                "Ego Bridge returned HTTP 500 key=secret-value"
            )
        evaluated.append(candidate["url"])
        return {"verified": False, "duplicate": False}

    result = await _run_with_ads(tmp_path, [BAD_AD, GOOD_AD], evaluate)

    assert evaluated == [GOOD_AD]
    assert [
        item["candidate"]["url"] for item in result["evaluated_candidates"]
    ] == [GOOD_AD]
    assert "finn_ad: EgoBrowserResponseError" in result["discovery_errors"]
    assert "secret-value" not in " ".join(result["discovery_errors"])
    assert result["registration_proposals"] == []
    summary = format_daily_report_summary(result, date(2026, 12, 17))
    assert "Evaluerte kandidater: 1" in summary
    assert "finn_ad: EgoBrowserResponseError" in summary


@pytest.mark.anyio
async def test_workflow_skips_ad_with_connection_failure(tmp_path):
    import httpx

    async def evaluate(candidate, *, page_reader, db_path, candidate_profile):
        if candidate["url"] == BAD_AD:
            raise httpx.RemoteProtocolError("Server disconnected")
        return {"verified": False, "duplicate": False}

    result = await _run_with_ads(tmp_path, [BAD_AD, GOOD_AD], evaluate)

    assert len(result["evaluated_candidates"]) == 1
    assert "finn_ad: RemoteProtocolError" in result["discovery_errors"]


@pytest.mark.anyio
async def test_workflow_does_not_swallow_programming_errors(tmp_path):
    async def evaluate(candidate, *, page_reader, db_path, candidate_profile):
        raise ValueError("bug")

    with pytest.raises(ValueError):
        await _run_with_ads(tmp_path, [BAD_AD], evaluate)


@pytest.mark.anyio
async def test_workflow_with_all_ads_failing_is_incomplete_not_successful(
    tmp_path,
):
    import hashlib

    from src.services.ego_browser import EgoBrowserResponseError

    async def evaluate(candidate, *, page_reader, db_path, candidate_profile):
        raise EgoBrowserResponseError("HTTP 500")

    before = hashlib.sha256(
        _empty_jobs_db(tmp_path).read_bytes()
    ).hexdigest()

    result = await _run_with_ads(tmp_path, [BAD_AD, GOOD_AD], evaluate)

    assert result["evaluated_candidates"] == []
    assert result["recommendations"] == []
    assert result["registration_proposals"] == []
    assert result["further_evaluation"] == []
    assert result["discovery_errors"].count(
        "finn_ad: EgoBrowserResponseError"
    ) == 2
    summary = format_daily_report_summary(result, date(2026, 12, 17))
    assert "Evaluerte kandidater: 0" in summary
    assert "Feil i jobbsøk: 2" in summary
    assert (
        hashlib.sha256((tmp_path / "jobs.db").read_bytes()).hexdigest()
        == before
    )
