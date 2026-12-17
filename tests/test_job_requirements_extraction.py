import json

import pytest

from src.services.candidate_profile import build_candidate_profile
from src.services.job_advertisement import structure_job_advertisement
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
