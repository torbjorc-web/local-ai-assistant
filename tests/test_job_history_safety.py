import asyncio
import sqlite3
from datetime import date
from types import SimpleNamespace

import pytest

from src.job_agent import add_job_candidate, mark_job_as_applied, run_daily_job_workflow
from src.job_approval import JobApprovalQueue
from src.services.job_comparison import compare_job_ad_with_database
from src.services.job_database import find_job_by_url
from src.services.job_evaluation import evaluate_job_ad


TODAY = date(2026, 12, 18)
JOB_ID = 1000001
ORIGINAL_URL = "https://www.finn.no/job/ad/999000001"


def make_jobs_db(path, *, applied=1, status="Søkt", notes=""):
    with sqlite3.connect(path) as connection:
        connection.execute(
            """CREATE TABLE Jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT, CompanyName TEXT, Location TEXT,
                Deadline TEXT, JobURL TEXT, Applied INTEGER,
                Status TEXT, DateApplied TEXT, Notes TEXT, Priority TEXT
            )"""
        )
        connection.execute(
            """INSERT INTO Jobs
               (JobID, Position, CompanyName, Location, JobURL,
                Applied, Status, Notes)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                JOB_ID,
                "Synthetic System Administrator",
                "Synthetic Lindum AS",
                "Drammen",
                ORIGINAL_URL,
                applied,
                status,
                notes,
            ),
        )
    return path


def synthetic_ad(**changes):
    ad = {
        "position": "Synthetic System Administrator",
        "company": "Synthetic Lindum AS",
        "location": "Drammen",
        "deadline": "2027-01-10",
        "url": ORIGINAL_URL,
        "requirements": [{"skill": "SQL", "required": True}],
        "communication": ["Synthetic communication"],
        "commute_minutes": 30,
    }
    ad.update(changes)
    return ad


def run_workflow(db_path, ads, *, load_previous_jobs_func=None):
    candidates = [{"url": ad["url"], "ad": ad} for ad in ads]

    def discover(profile, **kwargs):
        return candidates

    async def evaluate(candidate, *, db_path, candidate_profile, **kwargs):
        result = evaluate_job_ad(
            candidate["ad"],
            db_path,
            candidate_profile=candidate_profile,
            today=TODAY,
        )
        result["verified"] = True
        return result

    return asyncio.run(
        run_daily_job_workflow(
            today=TODAY,
            db_path=db_path,
            search_service=SimpleNamespace(),
            page_reader=SimpleNamespace(),
            candidate_profile={"skills": {"SQL": {"status": "documented"}}},
            discover_candidates_func=discover,
            evaluate_candidate_func=evaluate,
            load_previous_jobs_func=load_previous_jobs_func,
            verify_action_queue_job_func=None,
        )
    )


def new_recommendations(result):
    return [
        item for item in result["recommendations"]
        if item["source"] == "new_candidate"
    ]


def test_already_applied_exact_ad_is_not_a_new_recommendation(tmp_path):
    db_path = make_jobs_db(tmp_path / "jobs.db")

    result = run_workflow(db_path, [synthetic_ad()])

    assert new_recommendations(result) == []
    assert result["evaluated_candidates"][0]["evaluation"]["existing_job"][
        "job"
    ]["JobID"] == JOB_ID


def test_rejected_republication_is_not_a_new_recommendation(tmp_path):
    db_path = make_jobs_db(
        tmp_path / "jobs.db", status="Avslag", notes="Avslag fra arbeidsgiver"
    )
    ad = synthetic_ad(
        company="Synthetic Lindum",
        url="https://www.finn.no/job/ad/999000002",
    )

    result = run_workflow(db_path, [ad])

    assert new_recommendations(result) == []
    assert result["registration_proposals"] == []


def test_rejected_exact_ad_is_not_a_new_recommendation(tmp_path):
    db_path = make_jobs_db(
        tmp_path / "jobs.db", status="Avslag", notes="Avslag fra arbeidsgiver"
    )

    result = run_workflow(db_path, [synthetic_ad()])

    assert new_recommendations(result) == []
    assert result["registration_proposals"] == []


@pytest.mark.parametrize(
    "variant",
    [
        ORIGINAL_URL + "?utm_source=synthetic",
        ORIGINAL_URL + "#details",
        "https://finn.no/job/ad/999000001",
    ],
    ids=["tracking-query", "fragment", "finn-host"],
)
def test_advertisement_url_variants_match_existing_job(tmp_path, variant):
    db_path = make_jobs_db(tmp_path / "jobs.db")

    match = find_job_by_url(db_path, variant)

    assert match is not None
    assert match["JobID"] == JOB_ID


def test_nontracking_query_parameter_is_not_discarded(tmp_path):
    db_path = make_jobs_db(tmp_path / "jobs.db")

    assert find_job_by_url(db_path, ORIGINAL_URL + "?job_id=another") is None


def test_employer_legal_suffix_does_not_make_applied_job_new(tmp_path):
    db_path = make_jobs_db(tmp_path / "jobs.db")
    ad = synthetic_ad(
        company="Synthetic Lindum",
        url="https://www.finn.no/job/ad/999000003",
    )

    result = run_workflow(db_path, [ad])

    assert new_recommendations(result) == []
    assert result["registration_proposals"] == []


def test_different_position_at_same_employer_is_not_a_history_match(tmp_path):
    db_path = make_jobs_db(tmp_path / "jobs.db")
    ad = synthetic_ad(
        position="Synthetic Data Engineer",
        url="https://www.finn.no/job/ad/999000005",
    )

    result = run_workflow(db_path, [ad])

    assert len(new_recommendations(result)) == 1
    assert result["evaluated_candidates"][0]["evaluation"]["duplicate"] is False


def test_different_legal_company_suffixes_do_not_match(tmp_path):
    db_path = make_jobs_db(tmp_path / "jobs.db")
    ad = synthetic_ad(
        company="Synthetic Lindum ASA",
        url="https://www.finn.no/job/ad/999000007",
    )

    result = compare_job_ad_with_database(db_path, ad)

    assert result["status"] == "new"


def test_possible_repost_comparison_preserves_id_and_requires_review(tmp_path):
    db_path = make_jobs_db(tmp_path / "jobs.db")
    ad = synthetic_ad(
        position="Synthetic System Administrators",
        company="Synthetic Lindum",
        url="https://www.finn.no/job/ad/999000006",
    )

    result = compare_job_ad_with_database(db_path, ad)

    assert result["status"] == "possible_repost"
    assert result["previous_job_id"] == JOB_ID
    assert result["requires_confirmation"] is True


def test_republication_keeps_job_id_and_requires_manual_review(tmp_path):
    db_path = make_jobs_db(
        tmp_path / "jobs.db", notes="Stillingen trukket av arbeidsgiver"
    )
    ad = synthetic_ad(url="https://www.finn.no/job/ad/999000004")

    result = run_workflow(db_path, [ad])

    assert len(result["republication_matches"]) == 1
    match = result["republication_matches"][0]
    assert match["previous_job_id"] == JOB_ID
    assert match["requires_confirmation"] is True
    assert new_recommendations(result) == []


def test_similar_republication_is_not_a_new_recommendation(tmp_path):
    db_path = make_jobs_db(tmp_path / "jobs.db")
    ad = synthetic_ad(
        position="Synthetic System Administrators",
        company="Synthetic Lindum",
        url="https://www.finn.no/job/ad/999000008",
    )

    result = run_workflow(db_path, [ad])

    assert new_recommendations(result) == []
    assert result["registration_proposals"] == []
    assert result["republication_matches"][0]["previous_job_id"] == JOB_ID
    assert result["republication_matches"][0]["requires_confirmation"] is True


def test_possible_republication_with_missing_old_url_requires_review(tmp_path):
    db_path = make_jobs_db(tmp_path / "jobs.db")
    with sqlite3.connect(db_path) as connection:
        connection.execute("UPDATE Jobs SET JobURL = NULL WHERE JobID = ?", (JOB_ID,))
    ad = synthetic_ad(
        position="Synthetic System Administrators",
        url="https://www.finn.no/job/ad/999000010",
    )

    result = run_workflow(db_path, [ad])

    assert new_recommendations(result) == []
    assert result["republication_matches"][0]["previous_job_id"] == JOB_ID
    assert result["republication_matches"][0]["requires_confirmation"] is True


def test_missing_employer_cannot_bypass_history_matching(tmp_path):
    db_path = make_jobs_db(tmp_path / "jobs.db")
    ad = synthetic_ad(
        company=None,
        url=ORIGINAL_URL + "?utm_source=synthetic",
    )

    result = run_workflow(db_path, [ad])

    assert new_recommendations(result) == []
    assert result["registration_proposals"] == []


@pytest.mark.parametrize("company", [None, 42])
def test_unmatched_incomplete_metadata_cannot_be_recommended(tmp_path, company):
    db_path = make_jobs_db(tmp_path / "jobs.db")
    ad = synthetic_ad(
        company=company,
        url="https://www.finn.no/job/ad/999000009",
    )

    result = run_workflow(db_path, [ad])

    assert new_recommendations(result) == []
    assert result["registration_proposals"] == []
    assert result["evaluated_candidates"][0]["evaluation"]["history_match"][
        "status"
    ] == "incomplete"


def test_daily_workflow_does_not_modify_existing_database(tmp_path):
    db_path = make_jobs_db(tmp_path / "jobs.db")
    before = db_path.read_bytes()

    run_workflow(db_path, [synthetic_ad()])

    assert db_path.read_bytes() == before


def test_daily_workflow_does_not_create_missing_database(tmp_path):
    db_path = tmp_path / "missing-jobs.db"

    with pytest.raises(sqlite3.OperationalError):
        run_workflow(db_path, [], load_previous_jobs_func=lambda _: [])

    assert not db_path.exists()


@pytest.mark.parametrize("operation", ["add", "mark_applied"])
def test_internal_write_does_not_create_missing_database(tmp_path, operation):
    db_path = tmp_path / "missing #jobs.db"

    with pytest.raises(sqlite3.OperationalError):
        if operation == "add":
            add_job_candidate(db_path, "Synthetic role", "Synthetic company")
        else:
            mark_job_as_applied(db_path, JOB_ID)

    assert not db_path.exists()
    assert not (tmp_path / "missing ").exists()


@pytest.mark.parametrize("operation", ["add", "mark_applied"])
def test_internal_write_supports_database_path_with_hash(tmp_path, operation):
    directory = tmp_path / "synthetic #1"
    directory.mkdir()
    db_path = make_jobs_db(directory / "jobs.db", applied=0, status="Vurderes")

    if operation == "add":
        result = add_job_candidate(db_path, "Synthetic role", "Synthetic company")
        assert result["Position"] == "Synthetic role"
        assert result["CompanyName"] == "Synthetic company"
    else:
        result = mark_job_as_applied(db_path, JOB_ID, date_applied="2026-12-18")
        assert result["Applied"] == 1
        assert result["Status"] == "Søkt"
        assert result["DateApplied"] == "2026-12-18"

    assert not (tmp_path / "synthetic ").exists()


def test_missing_database_with_incomplete_metadata_is_not_created(tmp_path):
    db_path = tmp_path / "missing-jobs.db"

    with pytest.raises(sqlite3.OperationalError):
        compare_job_ad_with_database(db_path, {})

    assert not db_path.exists()


def test_daily_workflow_opens_job_database_read_only(tmp_path, monkeypatch):
    db_path = make_jobs_db(tmp_path / "jobs.db")
    original_connect = sqlite3.connect
    connections = []

    def record_connect(database, *args, **kwargs):
        connections.append((str(database), kwargs.get("uri", False)))
        return original_connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", record_connect)
    run_workflow(db_path, [])

    assert connections
    assert all(uri and "mode=ro" in path for path, uri in connections)


def test_approval_lookup_opens_existing_database_read_only(tmp_path, monkeypatch):
    db_path = make_jobs_db(tmp_path / "jobs.db")
    queue = JobApprovalQueue(db_path=db_path, queue_path=tmp_path / "approvals.db")
    before = db_path.read_bytes()
    original_connect = sqlite3.connect
    connections = []

    def record_connect(database, *args, **kwargs):
        connections.append((str(database), kwargs.get("uri", False)))
        return original_connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", record_connect)
    match = queue.find_existing(ORIGINAL_URL)

    assert match["JobID"] == JOB_ID
    assert connections
    assert all(uri and "mode=ro" in path for path, uri in connections)
    assert db_path.read_bytes() == before


def test_approval_lookup_handles_uri_special_characters_read_only(tmp_path):
    directory = tmp_path / "synthetic #1"
    directory.mkdir()
    db_path = make_jobs_db(directory / "jobs.db")
    queue = JobApprovalQueue(db_path=db_path, queue_path=tmp_path / "approvals.db")
    before = db_path.read_bytes()

    match = queue.find_existing(ORIGINAL_URL)

    assert match["JobID"] == JOB_ID
    assert db_path.read_bytes() == before
    assert not (tmp_path / "synthetic ").exists()
