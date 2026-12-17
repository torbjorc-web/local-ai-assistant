import sqlite3
from datetime import date

import pytest

from src.services.candidate_profile import build_candidate_profile
from src.services.job_evaluation import evaluate_job_ad
from src.services.job_matching import (
    match_requirement,
    summarize_requirement_matches,
)

# Skills section plus prose that happens to contain generic words.
CV_TEXT = "\n".join(
    [
        "Technical skills: SQL, Azure, datamodellering, Power BI",
        "Arbeidserfaring",
        "Bruk av data og rapportering i forvaltning, og drift.",
        "Ansvar for kartlegging av systemer. Data og BI: dashboards.",
    ]
)

# Synthetic requirements exercising generic fragments and documented skills.
GENERIC_COMPOUNDS = [
    "automatisering av rutiner og prosesser",
    "data og/eller systemforvaltning",
    "bearbeiding, kontroll og lagring av informasjon",
]
PRODUCT_COMPOUNDS = [
    "og kompetanse innen analyse med Power Apps, Power Automate, "
    "Power BI og Azure",
    "bruk og tilpasning av koblinger for å utveksle informasjon "
    "mellom Power Platform og interne systemer",
]
DATA_REQUIREMENTS = [
    "kodebasert og versjonskontrollert databehandling",
    "datamodellering",
    "SQL",
]
GENERIC_REQUIREMENTS = ["kartlegging og/eller ferskvannsbiologi"]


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


def _evaluate(tmp_path, requirements, rows=()):
    ad = {
        "position": "Rolle",
        "company": "Eksempel AS",
        "location": "Oslo",
        "deadline": None,
        "url": "https://www.finn.no/job/ad/9",
        "requirements": [
            {"skill": skill, "required": True} for skill in requirements
        ],
        "communication": [],
    }
    return evaluate_job_ad(
        ad,
        db_path=_db(tmp_path, rows),
        candidate_profile=build_candidate_profile(CV_TEXT, requirements),
        today=date(2026, 12, 17),
    )


@pytest.mark.parametrize(
    "fragment", ["og", "bruk", "data og", "kartlegging", "eller"]
)
def test_generic_fragments_are_not_documented_skills(fragment):
    profile = build_candidate_profile(CV_TEXT, [f"{fragment}, Tableau"])

    assert profile["skills"][fragment]["status"] == "unknown"


def test_compound_of_generic_words_is_not_matched():
    skill = "kartlegging og data"
    profile = build_candidate_profile(CV_TEXT, [skill])

    match = match_requirement({"skill": skill, "required": True}, profile)

    assert match["status"] != "matched"
    assert summarize_requirement_matches([match])["matched"] == []


@pytest.mark.parametrize(
    "skill", ["SQL", "Azure", "Power BI", "datamodellering"]
)
def test_documented_skills_remain_valid(skill):
    profile = build_candidate_profile(CV_TEXT, [skill])

    assert profile["skills"][skill]["status"] == "documented"


def test_documented_component_of_compound_stays_valid_and_partial():
    skill = "Azure og Tableau"
    profile = build_candidate_profile(CV_TEXT, [skill])

    assert profile["skills"]["Azure"]["status"] == "documented"
    assert profile["skills"]["Tableau"]["status"] == "unknown"
    assert (
        match_requirement({"skill": skill, "required": True}, profile)[
            "status"
        ]
        == "partial"
    )


def test_generic_requirements_have_insufficient_evidence(tmp_path):
    interest = _evaluate(tmp_path, GENERIC_REQUIREMENTS)["professional_interest"]

    assert interest["status"] == "insufficient_evidence"
    assert interest["evidence"] == []


def test_generic_compounds_have_insufficient_evidence(tmp_path):
    interest = _evaluate(tmp_path, GENERIC_COMPOUNDS)["professional_interest"]

    assert interest["status"] == "insufficient_evidence"
    assert interest["evidence"] == []


def test_product_compounds_evidence_is_power_bi_and_azure_only(tmp_path):
    result = _evaluate(tmp_path, PRODUCT_COMPOUNDS)
    interest = result["professional_interest"]

    assert interest["status"] == "requires_further_evaluation"
    assert interest["evidence"] == ["Power BI", "Azure"]
    assert result["professional_match"] is None
    assert result["requirements_match"] is None


def test_data_requirements_evidence_is_datamodellering_and_sql(tmp_path):
    interest = _evaluate(tmp_path, DATA_REQUIREMENTS)["professional_interest"]

    assert interest["status"] == "requires_further_evaluation"
    assert interest["evidence"] == ["datamodellering", "SQL"]


def test_database_duplicate_gets_no_professional_interest(tmp_path):
    result = _evaluate(
        tmp_path,
        DATA_REQUIREMENTS,
        rows=[(5, "Rolle", "Eksempel AS", "https://www.finn.no/job/ad/9")],
    )

    assert result["duplicate"] is True
    assert "professional_interest" not in result
