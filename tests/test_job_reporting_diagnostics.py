import asyncio
import hashlib
import json
import re
import sqlite3
from datetime import date

import pytest

from src import job_agent
from src.job_agent import (
    build_direct_finn_result_page_requests,
    format_daily_report_summary,
    run_daily_job_workflow,
)
from src.services.job_evaluation import evaluate_job_ad
from src.web_search import WebSearchResult


TODAY = date(2026, 12, 18)
PROFILE = {"skills": {"SQL": {"status": "documented"}}}
LINDUM_URL = "https://www.finn.no/job/ad/999221001"
REJECTED_URL = "https://www.finn.no/job/ad/999221002"


@pytest.fixture
def jobs_db(tmp_path):
    path = tmp_path / "jobs.db"
    with sqlite3.connect(path) as connection:
        connection.execute(
            """CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT, CompanyName TEXT, Location TEXT,
                Deadline TEXT, JobURL TEXT, Applied INTEGER,
                Status TEXT, DateApplied TEXT, Notes TEXT, Priority TEXT
            )"""
        )
        connection.executemany(
            """INSERT INTO jobs
               (JobID, Position, CompanyName, Location, JobURL,
                Applied, Status, Notes)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (105, "Systemforvalter IT", "Lindum AS", "Drammen",
                 LINDUM_URL, 1, "Søkt", "synthetic-private-note"),
                (106, "Dataanalytiker", "Syntetisk Analyse AS", "Oslo",
                 REJECTED_URL, 1, "Avslag", ""),
            ],
        )
    return path


def advertisement(**changes):
    ad = {
        "position": "Systemforvalter",
        "company": "Syntetisk Arbeidsgiver AS",
        "location": "Drammen",
        "deadline": "2026-12-22",
        "url": "https://www.finn.no/job/ad/999221003",
        "required": ["Nyutdannede kan søke."],
        "requirements": [{"skill": "SQL", "required": True}],
        "communication": ["Opplæring av brukere"],
        "commute_minutes": 30,
    }
    ad.update(changes)
    return ad


def workflow_for_ads(jobs_db, monkeypatch, ads):
    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])
    before = hashlib.sha256(jobs_db.read_bytes()).digest()
    candidates = [
        {"source": "web", "title": ad.get("position"), "url": ad.get("url"), "ad": ad}
        for ad in ads
    ]

    async def evaluate(candidate, **kwargs):
        result = evaluate_job_ad(
            candidate["ad"], jobs_db, candidate_profile=PROFILE, today=TODAY
        )
        result["verified"] = True
        return result

    result = asyncio.run(
        run_daily_job_workflow(
            today=TODAY,
            db_path=jobs_db,
            search_service=object(),
            page_reader=object(),
            candidate_profile=PROFILE,
            discover_candidates_func=lambda profile, **kwargs: candidates,
            evaluate_candidate_func=evaluate,
            load_previous_jobs_func=lambda path: [],
            verify_action_queue_job_func=None,
        )
    )
    assert hashlib.sha256(jobs_db.read_bytes()).digest() == before
    return result


def cli_report(result, monkeypatch, tmp_path):
    from src import job_agent_startup_runner as runner

    async def fake_main(*, dry_run=False):
        return result

    monkeypatch.setattr(runner, "main", fake_main)
    monkeypatch.setattr(runner, "oslo_today", lambda: TODAY)
    deliveries = []
    path = tmp_path / "synthetic-report.txt"
    runner.run_cli([], output_path=path, delivery_func=deliveries.append)
    text = path.read_text(encoding="utf-8")
    assert deliveries == [text]
    return text


def test_complete_new_recommendation_includes_verified_ad_details(
    jobs_db, monkeypatch, tmp_path
):
    result = workflow_for_ads(jobs_db, monkeypatch, [advertisement()])
    assert result["recommendations"][0]["action"] == "SØK"

    report = cli_report(result, monkeypatch, tmp_path)

    for expected in (
        "Systemforvalter", "Syntetisk Arbeidsgiver AS", "Drammen",
        "2026-12-22", "https://www.finn.no/job/ad/999221003", "SQL",
    ):
        assert expected in report
    assert "pendling" in report.casefold()
    assert "kvalifikasjon" in report.casefold()


def test_incomplete_document_role_reports_missing_qualifications_and_commute(
    jobs_db, monkeypatch, tmp_path
):
    ad = advertisement(
        position="Dokumentforvalter",
        company="Syntetisk Dokumentetat",
        location="Lillestrøm",
        commute_minutes=None,
        work_tasks=["Administrere digitale sakssystemer."],
        requirements=[
            {"skill": "SQL", "required": True},
            {"skill": "Elements Cloud", "required": True},
        ],
    )
    result = workflow_for_ads(jobs_db, monkeypatch, [ad])
    assert len(result["further_evaluation"]) == 1

    report = cli_report(result, monkeypatch, tmp_path)

    assert "KREVER VIDERE VURDERING" in report
    assert "Dokumentforvalter" in report
    assert "Elements Cloud" in report
    assert "commute" in report.casefold() or "pendling" in report.casefold()
    assert "SØK" not in report


def test_vurder_candidate_is_reported_as_further_evaluation_not_application(
    jobs_db, monkeypatch, tmp_path
):
    result = workflow_for_ads(
        jobs_db, monkeypatch, [advertisement(required=[])]
    )
    assert result["evaluated_candidates"][0]["evaluation"]["recommendation"] == "VURDER"

    report = cli_report(result, monkeypatch, tmp_path)

    assert "KREVER VIDERE VURDERING" in report
    assert "Systemforvalter" in report
    assert "SØK" not in report


def test_vurder_candidate_is_counted_as_requiring_further_evaluation(
    jobs_db, monkeypatch, tmp_path
):
    result = workflow_for_ads(jobs_db, monkeypatch, [advertisement(required=[])])
    assert result["evaluated_candidates"][0]["evaluation"]["recommendation"] == "VURDER"

    report = cli_report(result, monkeypatch, tmp_path).casefold()

    assert re.search(r"krever videre vurdering[^\n]*\b1\b", report)


def test_unsupported_sok_is_reported_as_incomplete(monkeypatch, tmp_path):
    candidate = {"title": "Systemforvalter", "url": "https://www.finn.no/job/ad/8"}

    async def evaluate(candidate, **kwargs):
        return {
            "verified": True, "duplicate": False, "continue_evaluation": True,
            "recommendation": "SØK", "job_score": 99,
        }

    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])
    result = asyncio.run(run_daily_job_workflow(
        today=TODAY, db_path=None, search_service=object(), page_reader=object(),
        discover_candidates_func=lambda profile, **kwargs: [candidate],
        evaluate_candidate_func=evaluate, load_previous_jobs_func=lambda path: [],
        verify_action_queue_job_func=None,
    ))

    report = cli_report(result, monkeypatch, tmp_path)

    assert "KREVER VIDERE VURDERING" in report
    assert "Nye anbefalinger: 0" in report
    assert "SØK" not in report


def test_failed_advertisement_read_is_counted_as_incomplete(monkeypatch, tmp_path):
    candidate = {"title": "Systemforvalter", "url": "https://www.finn.no/job/ad/8"}

    async def evaluate(candidate, **kwargs):
        raise OSError("private connection details")

    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])
    result = asyncio.run(run_daily_job_workflow(
        today=TODAY, db_path=None, search_service=object(), page_reader=object(),
        discover_candidates_func=lambda profile, **kwargs: [candidate],
        evaluate_candidate_func=evaluate, load_previous_jobs_func=lambda path: [],
        verify_action_queue_job_func=None,
    ))

    report = cli_report(result, monkeypatch, tmp_path)

    assert "Ufullstendige vurderinger: 1" in report
    assert "KREVER VIDERE VURDERING" in report
    assert "Systemforvalter" in report
    assert "private connection details" not in report


@pytest.mark.parametrize(
    ("ad", "job_id", "status"),
    [
        (
            advertisement(
                position="Systemforvalter IT",
                company="Lindum",
                url=LINDUM_URL,
            ),
            105,
            "Søkt",
        ),
        (
            advertisement(
                position="Dataanalytiker",
                company="Syntetisk Analyse AS",
                location="Oslo",
                url=REJECTED_URL,
            ),
            106,
            "Avslag",
        ),
    ],
)
def test_rediscovered_history_shows_job_id_and_status_without_new_application(
    jobs_db, monkeypatch, tmp_path, ad, job_id, status
):
    result = workflow_for_ads(jobs_db, monkeypatch, [ad])
    evaluation = result["evaluated_candidates"][0]["evaluation"]
    assert evaluation["existing_job"]["job"]["JobID"] == job_id
    assert evaluation["existing_job"]["job"]["Status"] == status
    assert result["recommendations"] == []

    report = cli_report(result, monkeypatch, tmp_path)

    assert str(job_id) in report
    assert status.casefold() in report.casefold()
    assert ad["position"] in report
    assert "SØK" not in report


def test_possible_republication_shows_status_and_requires_manual_review(
    jobs_db, monkeypatch, tmp_path
):
    ad = advertisement(
        position="Systemforvalter IT!",
        company="Lindum",
        url="https://www.finn.no/job/ad/999221004",
    )
    result = workflow_for_ads(jobs_db, monkeypatch, [ad])
    assert len(result["republication_matches"]) == 1
    assert result["republication_matches"][0]["previous_job_id"] == 105
    assert result["recommendations"] == []

    report = cli_report(result, monkeypatch, tmp_path)

    assert ad["url"] in report and ad["position"] in report
    assert "105" in report and "søkt" in report.casefold()
    assert "manuell" in report.casefold()
    assert "vurder å søke på nytt" not in report.casefold()


def test_republication_of_rejected_position_remains_manual_review(
    jobs_db, monkeypatch, tmp_path
):
    ad = advertisement(
        position="Dataanalytiker!", company="Syntetisk Analyse AS", location="Oslo",
        url="https://www.finn.no/job/ad/999221008",
    )
    result = workflow_for_ads(jobs_db, monkeypatch, [ad])

    report = cli_report(result, monkeypatch, tmp_path)

    assert result["recommendations"] == []
    assert "106" in report
    assert "avslag" in report.casefold()
    assert "manuell" in report.casefold()
    assert "SØK" not in report


def test_rejected_status_variant_is_distinguished_from_applied():
    report = job_agent.format_daily_job_recommendations(
        [], history_matches=[{
            "JobID": 3, "Position": "Utvikler", "CompanyName": "Eksempel",
            "Applied": 1, "Status": "Avslått",
        }],
    )

    assert "Tidligere avslått" in report
    assert "Avslått" in report


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        (
            {"position": "Seniorutvikler", "required": ["Minimum 8 års erfaring med SQL."]},
            "senior",
        ),
        ({"location": "Fredrikstad, Østfold"}, "østfold"),
        ({"deadline": "2026-12-17"}, "utløpt"),
    ],
)
def test_hard_exclusions_are_explained_in_zero_recommendation_report(
    jobs_db, monkeypatch, tmp_path, changes, reason
):
    ad = advertisement(**changes)
    result = workflow_for_ads(jobs_db, monkeypatch, [ad])
    assert result["evaluated_candidates"][0]["evaluation"]["exclusion_reasons"]
    assert result["recommendations"] == []

    report = cli_report(result, monkeypatch, tmp_path)

    assert reason in report.casefold()
    assert ad["position"] in report
    assert "SØK" not in report


def test_missing_advertisement_metadata_is_shown_as_incomplete(
    jobs_db, monkeypatch, tmp_path
):
    ad = advertisement(company=None, position=None)
    result = workflow_for_ads(jobs_db, monkeypatch, [ad])
    assert result["evaluated_candidates"][0]["evaluation"]["history_match"]["status"] == "incomplete"

    report = cli_report(result, monkeypatch, tmp_path)

    assert "KREVER VIDERE VURDERING" in report
    assert "ukjent" in report.casefold()
    assert "SØK" not in report
    assert "None" not in report


def test_avoid_classifying_styr_unna_as_new_recommendation(monkeypatch):
    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])
    candidate = {"url": "https://www.finn.no/job/ad/999221005", "title": "Arkivmedarbeider"}

    async def evaluate(candidate, **kwargs):
        return {
            "verified": True, "duplicate": False, "continue_evaluation": True,
            "recommendation": "STYR UNNA", "job_score": 30,
        }

    result = asyncio.run(
        run_daily_job_workflow(
            today=TODAY, db_path=None, search_service=object(), page_reader=object(),
            discover_candidates_func=lambda profile, **kwargs: [candidate],
            evaluate_candidate_func=evaluate,
            load_previous_jobs_func=lambda path: [],
            verify_action_queue_job_func=None,
        )
    )

    assert not [item for item in result["recommendations"] if item.get("source") == "new_candidate"]


def test_missing_counts_are_unknown_not_fabricated_zero():
    summary = format_daily_report_summary({}, TODAY)

    assert "Kandidater funnet: 0" not in summary
    assert "Feil i jobbsøk: ingen" not in summary
    assert "ukjent" in summary.casefold() or "ikke tilgjengelig" in summary.casefold()


def test_summary_distinguishes_completed_and_incomplete_evaluations(jobs_db):
    complete = evaluate_job_ad(
        advertisement(), jobs_db, candidate_profile=PROFILE, today=TODAY
    )
    complete["verified"] = True
    assert complete["recommendation"] == "SØK"
    result = {
        "new_candidates": [{"url": "a"}, {"url": "b"}],
        "evaluated_candidates": [
            {"candidate": {"url": "a"}, "evaluation": complete},
            {"candidate": {"url": "b"}, "evaluation": {
                "verified": False, "continue_evaluation": False,
            }},
        ],
        "duplicate_count": 0,
        "republication_matches": [],
        "registration_proposals": [],
        "further_evaluation": [],
        "discovery_errors": [],
    }

    summary = format_daily_report_summary(result, TODAY).casefold()

    assert "evaluerte kandidater: 2" in summary
    assert re.search(r"(?:fullfør\w*|komplette)[^\n]*\b1\b", summary)
    assert re.search(r"(?:ufullfør\w*|ufullstendige)[^\n]*\b1\b", summary)


def test_source_error_is_visible_in_summary_without_exception_message():
    result = {"discovery_errors": ["searxng: RuntimeError"]}

    summary = format_daily_report_summary(result, TODAY)

    assert "searxng: RuntimeError" in summary
    assert "Feil i jobbsøk: ingen" not in summary


def test_report_identifies_failed_search_query_without_sensitive_error_details(
    monkeypatch, tmp_path
):
    profile = {
        "preferred_roles": ["systemforvalter"],
        "preferred_locations": ["Drammen"],
    }
    monkeypatch.setattr(job_agent, "default_job_search_profile", lambda: profile)
    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])

    class Search:
        def __init__(self):
            self.calls = 0

        def search(self, query):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("synthetic-secret-token")
            return []

    async def read_finn(**kwargs):
        return []

    result = asyncio.run(
        run_daily_job_workflow(
            today=TODAY, db_path=None, search_service=Search(), page_reader=object(),
            read_finn_result_page_candidates_func=read_finn,
            load_previous_jobs_func=lambda path: [],
            verify_action_queue_job_func=None,
        )
    )
    assert "searxng: RuntimeError" in result["discovery_errors"]

    report = cli_report(result, monkeypatch, tmp_path)

    assert "searxng" in report.casefold()
    assert "systemforvalter Drammen" in report
    assert "synthetic-secret-token" not in report


def test_report_identifies_finn_queries_skipped_by_budget(monkeypatch, tmp_path):
    profile = {
        "preferred_roles": [f"syntetiskrolle{index}" for index in range(30)],
        "preferred_locations": ["Drammen", "Asker", "Oslo"],
    }
    direct = build_direct_finn_result_page_requests(profile)
    direct_queries = [request["query"] for request in direct]
    skipped = next(
        role for role in profile["preferred_roles"]
        if not any(query == role or query.startswith(role + " ") for query in direct_queries)
    )
    monkeypatch.setattr(job_agent, "default_job_search_profile", lambda: profile)
    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])

    class Search:
        def search(self, query):
            return []

    pages = []

    async def read_finn(**kwargs):
        pages.append(kwargs["page_url"])
        return []

    result = asyncio.run(
        run_daily_job_workflow(
            today=TODAY, db_path=None, search_service=Search(), page_reader=object(),
            read_finn_result_page_candidates_func=read_finn,
            load_previous_jobs_func=lambda path: [],
            verify_action_queue_job_func=None,
        )
    )
    assert len(pages) == 24

    report = cli_report(result, monkeypatch, tmp_path)

    assert "finn" in report.casefold()
    assert "budsjett" in report.casefold()
    assert skipped in report


def test_existing_url_filtered_during_discovery_remains_visible_in_history_report(
    jobs_db, monkeypatch, tmp_path
):
    profile = {
        "preferred_roles": ["systemforvalter"],
        "preferred_locations": ["Drammen"],
    }
    monkeypatch.setattr(job_agent, "default_job_search_profile", lambda: profile)
    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])

    class Search:
        def search(self, query):
            return [WebSearchResult(
                title="Systemforvalter IT",
                url=LINDUM_URL,
                content="Syntetisk stilling",
            )]

    async def read_finn(**kwargs):
        return []

    before = hashlib.sha256(jobs_db.read_bytes()).digest()
    result = asyncio.run(
        run_daily_job_workflow(
            today=TODAY, db_path=jobs_db, search_service=Search(), page_reader=object(),
            read_finn_result_page_candidates_func=read_finn,
            load_previous_jobs_func=lambda path: [],
            verify_action_queue_job_func=None,
        )
    )
    assert result["discovery_diagnostics"]["web"]["database_duplicates"] == 1
    assert result["recommendations"] == []

    report = cli_report(result, monkeypatch, tmp_path)

    assert "105" in report
    assert "søkt" in report.casefold()
    assert "Kandidater funnet: 1" in report
    assert hashlib.sha256(jobs_db.read_bytes()).digest() == before


@pytest.fixture
def duplicated_discovery(monkeypatch):
    profile = {
        "preferred_roles": ["systemforvalter"],
        "preferred_locations": ["Drammen"],
    }
    monkeypatch.setattr(job_agent, "default_job_search_profile", lambda: profile)
    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])
    url = "https://www.finn.no/job/ad/999221006"

    class Search:
        def __init__(self):
            self.calls = 0

        def search(self, query):
            self.calls += 1
            if self.calls == 1:
                return [WebSearchResult(
                    title="Syntetisk systemforvalter",
                    url=url + "?utm_source=synthetic",
                    content="Syntetisk stilling",
                )]
            return []

    served = []

    async def read_finn(**kwargs):
        if served:
            return []
        served.append(True)
        return [{"source": "finn_result_page", "url": url}]

    async def evaluate(candidate, **kwargs):
        return {"verified": False}

    return asyncio.run(
        run_daily_job_workflow(
            today=TODAY, db_path=None, search_service=Search(), page_reader=object(),
            evaluate_candidate_func=evaluate,
            read_finn_result_page_candidates_func=read_finn,
            load_previous_jobs_func=lambda path: [],
            verify_action_queue_job_func=None,
        )
    )


def test_duplicate_advertisements_are_counted_separately_from_unique_candidates(
    duplicated_discovery, monkeypatch, tmp_path
):
    assert len(duplicated_discovery["new_candidates"]) == 1

    report = cli_report(duplicated_discovery, monkeypatch, tmp_path).casefold()

    assert "kandidater funnet: 1" in report
    assert re.search(r"duplik\w*[^\n]*\b1\b", report)


def test_duplicate_advertisement_retains_both_source_references(duplicated_discovery):
    assert len(duplicated_discovery["new_candidates"]) == 1

    candidate = json.dumps(duplicated_discovery["new_candidates"][0]).casefold()

    assert "searx" in candidate
    assert "finn_result_page" in candidate


def test_zero_recommendations_still_show_useful_counts():
    result = {
        "new_candidates": [], "evaluated_candidates": [],
        "duplicate_count": 0, "republication_matches": [],
        "registration_proposals": [], "further_evaluation": [],
        "discovery_errors": [],
    }

    summary = format_daily_report_summary(result, TODAY)

    assert "Kandidater funnet: 0" in summary
    assert "Evaluerte kandidater: 0" in summary
    assert "Feil i jobbsøk: ingen" in summary


def test_report_does_not_expose_private_history_notes(jobs_db, monkeypatch, tmp_path):
    ad = advertisement(position="Systemforvalter IT", company="Lindum", url=LINDUM_URL)
    result = workflow_for_ads(jobs_db, monkeypatch, [ad])

    report = cli_report(result, monkeypatch, tmp_path)

    assert "synthetic-private-note" not in report


def test_report_does_not_expose_token_in_advertisement_url(jobs_db, monkeypatch, tmp_path):
    ad = advertisement(url="https://www.finn.no/job/ad/999221007?token=synthetic-secret")
    result = workflow_for_ads(jobs_db, monkeypatch, [ad])

    report = cli_report(result, monkeypatch, tmp_path)

    assert "www.finn.no/job/ad/999221007" in report
    assert "synthetic-secret" not in report


@pytest.mark.parametrize(
    "parameter",
    ["access_token", "TOKEN", "api_key", "auth", "signature", "session", "X-Amz-Signature"],
)
def test_report_redacts_sensitive_url_parameters_without_changing_candidate(
    jobs_db, monkeypatch, tmp_path, parameter
):
    url = f"https://www.finn.no/job/ad/999221007?ref=public&{parameter}=secret-value"
    result = workflow_for_ads(jobs_db, monkeypatch, [advertisement(url=url)])

    report = cli_report(result, monkeypatch, tmp_path)

    assert "secret-value" not in report
    assert "ref=public" in report
    assert result["new_candidates"][0]["url"] == url


def test_nested_sensitive_query_parameters_are_not_exposed():
    url = (
        "https://www.finn.no/job/ad/1?ref=public"
        "&redirect=https%253A%252F%252Fexample.test%252F%253Ftoken%253Dsecret-value"
        "#access_token=fragment-secret"
    )

    safe = job_agent.sanitize_report_url(url)

    assert "secret-value" not in safe
    assert "fragment-secret" not in safe
    assert "ref=public" in safe


def test_safe_url_with_fragment_is_preserved():
    url = "https://www.finn.no/job/ad/1?ref=public#details"

    assert job_agent.sanitize_report_url(url) == url


def test_dry_run_details_redact_urls_and_private_fields(monkeypatch, capsys):
    from src import job_agent_startup_runner as runner

    url = "https://user:password@www.finn.no/job/ad/1?token=secret-value&ref=public"

    async def fake_main(*, dry_run=False):
        return {
            "created_count": 0, "duplicate_count": 0,
            "new_candidates": [{"url": url, "content": "private-cv"}],
            "evaluated_candidates": [{
                "candidate": {"url": url},
                "evaluation": {"existing_job": {"job": {
                    "JobID": 1, "Status": "Søkt", "Notes": "private-note",
                }}},
            }],
            "discovery_diagnostics": {"sample": {"url": url}},
            "action_queue": [], "registration_proposals": [],
        }

    monkeypatch.setattr(runner, "main", fake_main)
    runner.run_cli(["--dry-run", "--details"])
    output = capsys.readouterr().out

    for private in ("password", "secret-value", "private-cv", "private-note"):
        assert private not in output
    assert "ref=public" in output
    assert "Søkt" in output


def test_rejected_discovery_url_does_not_log_credentials(caplog):
    url = "https://example.test/invalid?token=secret-value&ref=public"

    def fake_search(profile, **kwargs):
        return [{"url": url}]

    result = job_agent.discover_job_candidates(
        {}, search_service=object(), search_jobs_func=fake_search, diagnostics={}
    )

    assert result == []
    assert "secret-value" not in caplog.text
    assert "ref=public" in caplog.text


def test_search_diagnostics_do_not_expose_sensitive_query_values(caplog):
    class Search:
        def search(self, query):
            raise RuntimeError("secret-value")

    diagnostics = {}
    job_agent.search_jobs(
        {"preferred_roles": ["role token=secret-value"], "preferred_locations": ["Oslo"]},
        Search(), diagnostics=diagnostics, result_page_requests=[],
    )

    assert "secret-value" not in json.dumps(diagnostics)
    assert "secret-value" not in caplog.text


def test_dry_run_does_not_deliver_or_write_report(monkeypatch, tmp_path, capsys):
    from src import job_agent_startup_runner as runner

    async def fake_main(*, dry_run=False):
        assert dry_run is True
        return {
            "created_count": 0, "duplicate_count": 0,
            "new_candidates": [], "evaluated_candidates": [],
            "action_queue": [], "registration_proposals": [],
        }

    monkeypatch.setattr(runner, "main", fake_main)
    delivered = []
    path = tmp_path / "must-not-be-created.txt"
    runner.run_cli(["--dry-run"], output_path=path, delivery_func=delivered.append)

    assert json.loads(capsys.readouterr().out)["dry_run"] is True
    assert delivered == []
    assert not path.exists()


def test_delivery_suppresses_duplicate_report_with_mocked_transport(tmp_path):
    from src.job_report_delivery import deduplicate_delivery

    sent = []
    deliver = deduplicate_delivery(
        sent.append, state_path=tmp_path / "sent.json", today_func=lambda: TODAY
    )
    deliver("Syntetisk rapport")
    deliver("Syntetisk rapport")

    assert sent == ["Syntetisk rapport"]
