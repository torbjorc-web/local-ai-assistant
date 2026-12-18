import hashlib
import sqlite3
from datetime import date

import pytest

from src.job_agent import (
    format_daily_job_recommendations,
    format_daily_report_summary,
    run_daily_job_workflow,
)
from src.services.candidate_profile import build_candidate_profile
from src.services.job_evaluation import evaluate_job_ad

TODAY = date(2026, 12, 17)


def _db(tmp_path, rows=()):
    db_path = tmp_path / "jobs.db"
    connection = sqlite3.connect(db_path)
    connection.execute(
        "CREATE TABLE jobs (JobID INTEGER PRIMARY KEY, Position TEXT NOT NULL, "
        "CompanyName TEXT NOT NULL, Location TEXT, Deadline DATE, JobURL TEXT, "
        "Applied INTEGER DEFAULT 0, Status TEXT DEFAULT 'Vurderes', "
        "Notes TEXT, Priority TEXT)"
    )
    for row in rows:
        connection.execute(
            "INSERT INTO jobs (JobID, Position, CompanyName, JobURL) "
            "VALUES (?, ?, ?, ?)",
            row,
        )
    connection.commit()
    connection.close()
    return db_path


def _ad(requirements, **overrides):
    ad = {
        "position": "Dataanalytiker",
        "company": "Eksempel AS",
        "location": "Oslo",
        "deadline": None,
        "url": "https://www.finn.no/job/ad/1",
        "requirements": [
            {"skill": skill, "required": True} for skill in requirements
        ],
        "communication": [],
    }
    ad.update(overrides)
    return ad


def _evaluate(tmp_path, ad, cv_text="Teknisk: Power BI, SQL", rows=()):
    skills = [item["skill"] for item in ad["requirements"]]
    return evaluate_job_ad(
        ad,
        db_path=_db(tmp_path, rows),
        candidate_profile=build_candidate_profile(cv_text, skills),
        today=TODAY,
    )


def test_documented_skills_give_professional_interest_without_commute(tmp_path):
    result = _evaluate(tmp_path, _ad(["Power BI", "SQL"]))

    interest = result["professional_interest"]
    assert interest["status"] == "requires_further_evaluation"
    assert interest["evidence"] == ["Power BI", "SQL"]
    assert interest["final_recommendation"] is False
    assert "commute" in interest["missing_information"]
    assert result["commute"] is None
    assert result["recommendation"] is None


def test_partial_requirement_contributes_only_documented_component(tmp_path):
    result = _evaluate(tmp_path, _ad(["Power BI og Tableau"]))

    interest = result["professional_interest"]
    assert interest["status"] == "requires_further_evaluation"
    assert interest["evidence"] == ["Power BI"]
    assert result["professional_match"] is None


@pytest.mark.parametrize("requirements", [[], ["Python"], ["Minimum 3 år"]])
def test_no_documented_evidence_gives_no_professional_interest(
    tmp_path, requirements
):
    result = _evaluate(tmp_path, _ad(requirements))

    assert result["professional_interest"]["status"] == "insufficient_evidence"
    assert result["professional_interest"]["evidence"] == []


def test_minimum_years_requirement_is_not_evidence(tmp_path):
    ad = _ad([])
    ad["requirements"] = [
        {"skill": "SQL", "minimum_years": 3, "required": True}
    ]

    result = _evaluate(tmp_path, ad)

    assert result["professional_interest"]["status"] == "insufficient_evidence"


def test_existing_job_gets_no_professional_interest(tmp_path):
    ad = _ad(["SQL"])
    result = _evaluate(
        tmp_path,
        ad,
        rows=[(7, "Dataanalytiker", "Eksempel AS", ad["url"])],
    )

    assert result["duplicate"] is True
    assert result["existing_job"]["job"]["JobID"] == 7
    assert "professional_interest" not in result


def test_evaluation_keeps_verified_advertisement_metadata(tmp_path):
    result = _evaluate(tmp_path, _ad(["SQL"], location=None))

    assert result["advertisement"] == {
        "position": "Dataanalytiker",
        "company": "Eksempel AS",
        "location": None,
        "deadline": None,
        "url": "https://www.finn.no/job/ad/1",
    }


def _interesting_evaluation():
    return {
        "verified": True,
        "duplicate": False,
        "continue_evaluation": True,
        "recommendation": None,
        "known_weight": 10,
        "professional_interest": {
            "status": "requires_further_evaluation",
            "evidence": ["Power BI"],
            "missing_information": ["commute", "requirements_match"],
            "final_recommendation": False,
        },
        "advertisement": {
            "position": "Dataanalytiker",
            "company": "Eksempel AS",
            "location": None,
            "deadline": None,
            "url": "https://www.finn.no/job/ad/1",
        },
    }


class _Search:
    def search(self, query, time_range=None):
        return []


async def _run(tmp_path, evaluations):
    db_path = _db(tmp_path)
    before = hashlib.sha256(db_path.read_bytes()).hexdigest()
    candidates = [
        {"source": "finn_result_page", "query": "q", "url": url}
        for url in evaluations
    ]
    served = []

    async def fake_read(*, query, page_url, page_reader, max_candidates=10):
        if served:
            return []
        served.append(page_url)
        return candidates

    async def fake_evaluate(candidate, *, page_reader, db_path, candidate_profile):
        return evaluations[candidate["url"]]

    result = await run_daily_job_workflow(
        today=TODAY,
        db_path=db_path,
        search_service=_Search(),
        page_reader=object(),
        evaluate_candidate_func=fake_evaluate,
        read_finn_result_page_candidates_func=fake_read,
        verify_action_queue_job_func=None,
        load_previous_jobs_func=lambda db_path: [],
    )

    assert hashlib.sha256(db_path.read_bytes()).hexdigest() == before
    return result


@pytest.mark.anyio
async def test_workflow_separates_interesting_from_irrelevant_candidates(tmp_path):
    interesting_url = "https://www.finn.no/job/ad/1"
    irrelevant_url = "https://www.finn.no/job/ad/2"
    irrelevant = _interesting_evaluation()
    irrelevant["professional_interest"] = {
        "status": "insufficient_evidence",
        "evidence": [],
        "missing_information": ["professional_match"],
        "final_recommendation": False,
    }

    result = await _run(
        tmp_path,
        {
            interesting_url: _interesting_evaluation(),
            irrelevant_url: irrelevant,
        },
    )

    assert [
        item["candidate"]["url"] for item in result["further_evaluation"]
    ] == [interesting_url]
    assert result["recommendations"] == []
    assert result["registration_proposals"] == []
    assert result["created_count"] == 0


@pytest.mark.anyio
async def test_recommended_candidate_stays_in_recommendations(tmp_path):
    url = "https://www.finn.no/job/ad/3"
    evaluation = _interesting_evaluation()
    evaluation.update({"recommendation": "VURDER", "job_score": 70})

    result = await _run(tmp_path, {url: evaluation})

    assert [r["action"] for r in result["recommendations"]] == ["VURDER"]
    assert result["further_evaluation"] == []


def test_report_shows_further_evaluation_section_without_recommendation():
    item = {
        "candidate": {"url": "https://www.finn.no/job/ad/1"},
        "evaluation": _interesting_evaluation(),
    }

    report = format_daily_job_recommendations([], further_evaluation=[item])

    assert "KREVER VIDERE VURDERING" in report
    assert "Dataanalytiker – Eksempel AS" in report
    assert "Sted: ukjent" in report
    assert "Frist: ukjent" in report
    assert "Relevante dokumenterte ferdigheter: Power BI" in report
    assert "Mangler for endelig vurdering: commute, requirements_match" in report
    assert "https://www.finn.no/job/ad/1" in report
    assert "Ingen jobber å prioritere" not in report
    assert "None" not in report
    assert "SØK" not in report


def test_report_summary_counts_further_evaluation():
    summary = format_daily_report_summary(
        {"further_evaluation": [{}, {}], "recommendations": []}, TODAY
    )

    assert "Krever videre vurdering: 2" in summary
