import json
import sqlite3
from datetime import date

import pytest

from src.services.candidate_profile import build_candidate_profile
from src.services.job_advertisement import structure_job_advertisement
from src.services.job_evaluation import evaluate_job_ad
from src.services.job_matching import (
    match_requirement,
    summarize_requirement_matches,
)


def _snapshot(qualification_items):
    items = "".join(f"<li>{item}</li>" for item in qualification_items)
    description = f"<h3>Kvalifikasjoner</h3><ul>{items}</ul><h3>Vi tilbyr</h3>"

    return (
        '<script type="application/ld+json">'
        + json.dumps(
            {
                "script:ld+json": {
                    "@type": "JobPosting",
                    "title": "Rolle",
                    "description": description,
                }
            },
            ensure_ascii=False,
        )
        + "</script>"
    )


def _skills(items):
    return [
        requirement["skill"]
        for requirement in structure_job_advertisement(_snapshot(items))[
            "requirements"
        ]
    ]


@pytest.fixture
def finn_bold_sections():
    description = (
        "<p><strong>Arbeidsoppgaver</strong></p>"
        "<ul><li>Drift og videreutvikling av systemer</li></ul>"
        "<p><strong>Faglige kvalifikasjoner</strong></p>"
        "<p><em>Vi ser etter deg som har:</em></p><ul>"
        "<li>God kompetanse på Windows Server og tilhørende infrastruktur</li>"
        "<li>Erfaring med applikasjonsdrift</li></ul>"
        "<p><em>Det er også en fordel om du har erfaring med ett eller flere "
        "av følgende områder:</em></p><ul>"
        "<li>SQL-databaser og samspillet mellom applikasjoner og databaser</li>"
        "</ul><p><strong>Vi tilbyr</strong></p>"
        "<ul><li>Erfaring med Python</li></ul>"
        "<p><em>Du må kunne sikkerhetsklareres.</em></p>"
    )
    return (
        '<script type="application/ld+json">'
        + json.dumps(
            {"@type": "JobPosting", "title": "IT Engineer", "description": description},
            ensure_ascii=False,
        )
        + "</script>"
    )


def test_finn_bold_sections_preserve_mandatory_experience_and_windows(finn_bold_sections):
    result = structure_job_advertisement(finn_bold_sections)

    assert {
        "skill": "Windows Server og tilhørende infrastruktur", "required": True
    } in result["requirements"]
    assert {"skill": "applikasjonsdrift", "required": True} in result["requirements"]
    assert "Erfaring med applikasjonsdrift" in result["required"]


def test_finn_bold_sections_preserve_preferred_sql_without_inventing_requirements(
    finn_bold_sections,
):
    result = structure_job_advertisement(finn_bold_sections)

    assert {"skill": "SQL", "required": False} in result["requirements"]
    assert any("SQL-databaser" in item for item in result["preferred"])
    assert not any("SQL" in item for item in result["required"])
    assert not any("Python" in str(item) for item in result["requirements"])


def test_finn_bold_sections_extract_responsibilities(finn_bold_sections):
    result = structure_job_advertisement(finn_bold_sections)

    assert result["work_tasks"] == ["Drift og videreutvikling av systemer"]


def test_finn_security_clearance_outside_list_remains_unknown(finn_bold_sections):
    result = structure_job_advertisement(finn_bold_sections)

    assert "Du må kunne sikkerhetsklareres." in result["unparsed_required"]


def test_finn_experience_is_not_verified_by_skill_alone(finn_bold_sections, tmp_path):
    db_path = tmp_path / "jobs.db"
    with sqlite3.connect(db_path) as db:
        db.execute(
            "CREATE TABLE jobs (JobID INTEGER PRIMARY KEY, Position TEXT, "
            "CompanyName TEXT, Location TEXT, Deadline TEXT, JobURL TEXT, "
            "Applied INTEGER, Status TEXT, DateApplied TEXT, Notes TEXT, Priority TEXT)"
        )
    ad = structure_job_advertisement(finn_bold_sections)
    ad.update(company="Eksempel AS", url="https://www.finn.no/job/ad/1")
    profile = build_candidate_profile(
        "Skills: applikasjonsdrift",
        [requirement["skill"] for requirement in ad["requirements"]],
    )
    evaluation = evaluate_job_ad(ad, db_path, profile, today=date(2026, 12, 19))

    assert {
        "skill": "Erfaring med applikasjonsdrift",
        "status": "unknown",
        "required": True,
    } in evaluation["requirement_matches"]


def test_nav_competence_wording_remains_unparsed():
    result = structure_job_advertisement(
        _snapshot(["God kompetanse på Windows Server"])
    )

    assert result["requirements"] == []
    assert result["unparsed_required"] == ["God kompetanse på Windows Server"]


@pytest.mark.parametrize(
    "intro", ["Det er en fordel", "Det er ønskelig", "Ønskede kvalifikasjoner"]
)
def test_finn_alternative_preferred_intro_never_becomes_mandatory(
    finn_bold_sections, intro
):
    result = structure_job_advertisement(
        finn_bold_sections.replace("Det er også en fordel", intro)
    )
    assert {"skill": "SQL", "required": False} in result["requirements"]
    assert not any("SQL" in item for item in result["required"])


def test_finn_mandatory_list_after_preferred_list_remains_mandatory(finn_bold_sections):
    result = structure_job_advertisement(
        finn_bold_sections.replace(
            "</ul><p><strong>Vi tilbyr</strong></p>",
            "</ul><p><em>Du må også ha:</em></p>"
            "<ul><li>Erfaring med Python</li></ul>"
            "<p><strong>Vi tilbyr</strong></p>",
        )
    )

    assert "Erfaring med Python" in result["required"]
    assert "Erfaring med Python" not in result["preferred"]
    assert "Erfaring med Python" in result["unparsed_required"]


def test_finn_preferred_negation_does_not_invent_sql(finn_bold_sections):
    result = structure_job_advertisement(
        finn_bold_sections.replace(
            "SQL-databaser og samspillet mellom applikasjoner og databaser",
            "SQL-databaser er ikke nødvendig",
        )
    )
    assert not any(item["skill"] == "SQL" for item in result["requirements"])


def test_finn_bold_sections_reach_evaluation_without_filling_unknowns(
    finn_bold_sections, tmp_path
):
    db_path = tmp_path / "jobs.db"
    with sqlite3.connect(db_path) as db:
        db.execute(
            "CREATE TABLE jobs (JobID INTEGER PRIMARY KEY, Position TEXT, "
            "CompanyName TEXT, Location TEXT, Deadline TEXT, JobURL TEXT, "
            "Applied INTEGER, Status TEXT, DateApplied TEXT, Notes TEXT, Priority TEXT)"
        )
    ad = structure_job_advertisement(finn_bold_sections)
    ad.update(company="Eksempel AS", url="https://www.finn.no/job/ad/1")
    profile = build_candidate_profile(
        "Skills: SQL, Windows Server",
        [requirement["skill"] for requirement in ad["requirements"]],
    )

    evaluation = evaluate_job_ad(ad, db_path, profile, today=date(2026, 12, 19))
    matches = {item["skill"]: item for item in evaluation["requirement_matches"]}

    assert matches["SQL"]["status"] == "matched"
    assert matches["SQL"]["required"] is False
    assert matches["applikasjonsdrift"]["status"] == "unknown"
    assert matches["Du må kunne sikkerhetsklareres."]["status"] == "unknown"
    assert evaluation["filter_decisions"]["commute"]["status"] == "unknown"
    assert evaluation["filter_decisions"]["seniority"]["status"] == "unknown"
    assert evaluation["recommendation"] != "SØK"
    assert evaluation["professional_evaluation"]["complete"] is False

    documented = build_candidate_profile(
        "Skills: Windows Server og tilhørende infrastruktur, applikasjonsdrift, SQL",
        [requirement["skill"] for requirement in ad["requirements"]],
    )
    evaluation = evaluate_job_ad(ad, db_path, documented, today=date(2026, 12, 19))
    assert evaluation["professional_evaluation"]["complete"] is False
    assert evaluation["recommendation"] != "SØK"


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        ("Kjennskap til Power BI.", ["Power BI"]),
        ("Kunnskap om Microsoft 365.", ["Microsoft 365"]),
        ("Erfaring fra Azure.", ["Azure"]),
        ("Erfaring med eller kjennskap til Dynamics 365.", ["Dynamics 365"]),
        (
            "God erfaring med datamodellering og gode ferdigheter i SQL.",
            ["datamodellering", "SQL"],
        ),
    ],
)
def test_extracts_skills_from_additional_norwegian_phrasings(item, expected):
    assert _skills([item]) == expected


@pytest.mark.parametrize(
    ("item", "skill", "years"),
    [
        ("Minimum 3 års erfaring med Python.", "Python", 3),
        ("Minimum tre års erfaring med Azure.", "Azure", 3),
    ],
)
def test_extracts_minimum_years_requirements_in_qualification_lists(
    item, skill, years
):
    result = structure_job_advertisement(_snapshot([item]))

    assert result["requirements"] == [
        {"skill": skill, "minimum_years": years, "required": True}
    ]


def test_unrelated_qualifications_do_not_create_skills():
    assert _skills(
        [
            "Relevant høyere utdanning.",
            "Gode norskkunnskaper, muntlig og skriftlig.",
            "Interesse for automatisering.",
        ]
    ) == []


def test_minimum_years_requirement_stays_unknown_even_with_documented_skill():
    profile = build_candidate_profile("Teknisk: Azure", ["Azure"])

    match = match_requirement(
        {"skill": "Azure", "minimum_years": 3, "required": True}, profile
    )

    assert match["status"] == "unknown"


def test_compound_requirement_with_one_documented_part_is_partial():
    profile = build_candidate_profile("Teknisk: Azure", ["Azure og SQL"])

    matches = [
        match_requirement(
            {"skill": "Azure og SQL", "required": True}, profile
        )
    ]

    assert matches[0]["status"] == "partial"
    assert summarize_requirement_matches(matches)["matched"] == []


def test_undocumented_skill_is_never_matched():
    profile = build_candidate_profile("Teknisk: Azure", ["Python"])

    match = match_requirement({"skill": "Python", "required": True}, profile)

    assert match["status"] == "unknown"
