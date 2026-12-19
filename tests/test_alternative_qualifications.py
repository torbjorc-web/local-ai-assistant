import asyncio
import json
import sqlite3
from datetime import date

import pytest

from src.services.candidate_profile import build_candidate_profile
from src.services.job_advertisement import structure_job_advertisement
from src.services.job_evaluation import evaluate_job_ad as _evaluate_job_ad


OR_TEXT = "Relevant høyere utdanning eller tilsvarende relevant erfaring."
AND_TEXT = "Relevant høyere utdanning og relevant erfaring."
DFO_OR_TEXT = (
    "Relevant høyere utdanning, minimum bachelorgrad. Relevant "
    "arbeidserfaring kan kompensere for utdanningskravet."
)
URL = "https://www.finn.no/job/ad/999000123"


def evaluate_job_ad(job_ad, db_path, candidate_profile=None, **kwargs):
    profile_assessments = (
        candidate_profile.get("qualification_assessments", [])
        if isinstance(candidate_profile, dict)
        else []
    )
    return _evaluate_job_ad(
        job_ad,
        db_path,
        candidate_profile=candidate_profile,
        trusted_qualification_assessments=profile_assessments,
        **kwargs,
    )


@pytest.fixture
def jobs_db(tmp_path):
    path = tmp_path / "jobs.db"
    with sqlite3.connect(path) as connection:
        connection.execute(
            """CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY, Position TEXT, CompanyName TEXT,
                Location TEXT, Deadline TEXT, JobURL TEXT, Applied INTEGER,
                Status TEXT, DateApplied TEXT, Notes TEXT, Priority TEXT
            )"""
        )
    return path


def advertisement(qualification=OR_TEXT):
    result = structure_job_advertisement(
        "Kvalifikasjoner:\n"
        f"- {qualification}\n"
        "- Kjennskap til Windows Server.\n"
        "- Sikkerhetsklarering er påkrevd.\n"
        "- Nyutdannede kan søke.\n"
    )
    result.update({
        "position": "Systemforvalter", "company": "Syntetisk AS",
        "location": "Drammen", "deadline": "2027-01-15",
        "url": URL, "commute_minutes": 30,
    })
    return result


def assessment(profile, kind, source_text=OR_TEXT, *, url=URL):
    key = "education_evidence" if kind == "education" else "experience_evidence"
    evidence = next(
        item for item in profile[key]
        if kind == "education" or item["context"] == "WORK"
    )
    return {
        "job_url": url, "advertisement_id": URL,
        "qualification_evidence_version": (
            profile["qualification_evidence_version"]
        ),
        "user_confirmed": True,
        "source_text": source_text,
        "alternative_type": kind, "evidence_id": evidence["id"],
        "status": "VERIFIED", "relevance": "VERIFIED",
        "equivalence": "VERIFIED", "source": "synthetic manual review",
    }


@pytest.mark.parametrize(("text", "operator"), [(OR_TEXT, "OR"), (AND_TEXT, "AND")])
def test_qualification_group_preserves_operator_without_double_counting(text, operator):
    ad = advertisement(text)
    group, = ad["qualification_groups"]
    assert group["operator"] == operator
    assert group["required"] is True
    assert group["source_text"] == text
    assert [item["type"] for item in group["alternatives"]] == ["education", "experience"]
    assert text not in ad.get("unparsed_required", [])
    assert any("sikkerhetsklarering" in item.lower() for item in ad["unparsed_required"])


@pytest.mark.parametrize(
    ("text", "kind", "expected"),
    [
        ("Fullført bachelorgrad i informatikk.", "education", "matched"),
        ("Påbegynt bachelorgrad i informatikk.", "education", "unknown"),
        ("Arbeidserfaring med SQL.", "experience", "matched"),
        ("Prosjekterfaring med SQL.", "experience", "unknown"),
        ("Fullført cand.mag.-grad i historie.", "education", "matched"),
    ],
)
def test_only_confirmed_eligible_evidence_satisfies_or(text, kind, expected, jobs_db):
    profile = build_candidate_profile(text, [])
    if "Prosjekt" not in text:
        profile["qualification_assessments"] = [assessment(profile, kind)]
    result = evaluate_job_ad(advertisement(), jobs_db, candidate_profile=profile, today=date(2026, 12, 19))
    matches = [item for item in result["requirement_matches"] if item["skill"] == OR_TEXT]
    assert len(matches) == 1
    assert matches[0]["status"] == expected
    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["recommendation"] != "SØK"


def test_no_assessment_or_unverified_equivalence_remains_unknown(jobs_db):
    profile = build_candidate_profile("Arbeidserfaring med SQL.", [])
    ad = advertisement()
    result = evaluate_job_ad(ad, jobs_db, candidate_profile=profile, today=date(2026, 12, 19))
    assert next(item for item in result["requirement_matches"] if item["skill"] == OR_TEXT)["status"] == "unknown"
    item = assessment(profile, "experience")
    item["equivalence"] = "UNKNOWN"
    profile["qualification_assessments"] = [item]
    result = evaluate_job_ad(ad, jobs_db, candidate_profile=profile, today=date(2026, 12, 19))
    assert next(item for item in result["requirement_matches"] if item["skill"] == OR_TEXT)["status"] == "unknown"
    item["equivalence"] = "VERIFIED"
    item["relevance"] = "UNKNOWN"
    result = evaluate_job_ad(ad, jobs_db, candidate_profile=profile, today=date(2026, 12, 19))
    assert next(item for item in result["requirement_matches"] if item["skill"] == OR_TEXT)["status"] == "unknown"


def test_cand_mag_with_unknown_equivalence_remains_unknown(jobs_db):
    profile = build_candidate_profile("Fullført cand.mag.-grad i historie.", [])
    review = assessment(profile, "education")
    review["equivalence"] = "UNKNOWN"
    profile["qualification_assessments"] = [review]
    result = evaluate_job_ad(advertisement(), jobs_db, candidate_profile=profile, today=date(2026, 12, 19))
    assert next(item for item in result["requirement_matches"] if item["skill"] == OR_TEXT)["status"] == "unknown"


@pytest.mark.parametrize(
    "text",
    ["Prosjekterfaring med SQL.", "Skills: SQL", "Ingen arbeidserfaring med SQL."],
)
def test_review_does_not_convert_project_skills_or_negation_to_work(text, jobs_db):
    profile = build_candidate_profile(text, ["SQL"])
    item = profile["experience_evidence"][0]
    profile["qualification_assessments"] = [{
        "job_url": URL, "source_text": OR_TEXT, "alternative_type": "experience",
        "evidence_id": item["id"], "status": "VERIFIED", "relevance": "VERIFIED",
        "equivalence": "VERIFIED", "source": "synthetic manual review",
    }]
    result = evaluate_job_ad(advertisement(), jobs_db, candidate_profile=profile, today=date(2026, 12, 19))
    assert next(item for item in result["requirement_matches"] if item["skill"] == OR_TEXT)["status"] == "unknown"


def test_and_requires_both_alternatives(jobs_db):
    profile = build_candidate_profile(
        "Fullført bachelorgrad i informatikk.\nArbeidserfaring med SQL.", []
    )
    profile["qualification_assessments"] = [assessment(profile, "education", AND_TEXT)]
    ad = advertisement(AND_TEXT)
    result = evaluate_job_ad(ad, jobs_db, candidate_profile=profile, today=date(2026, 12, 19))
    assert next(item for item in result["requirement_matches"] if item["skill"] == AND_TEXT)["status"] == "unknown"
    profile["qualification_assessments"].append(assessment(profile, "experience", AND_TEXT))
    result = evaluate_job_ad(ad, jobs_db, candidate_profile=profile, today=date(2026, 12, 19))
    assert next(item for item in result["requirement_matches"] if item["skill"] == AND_TEXT)["status"] == "matched"


def test_assessment_is_bound_to_advertisement(jobs_db):
    profile = build_candidate_profile("Fullført bachelorgrad i informatikk.", [])
    profile["qualification_assessments"] = [assessment(profile, "education", url="https://example.test/other")]
    result = evaluate_job_ad(advertisement(), jobs_db, candidate_profile=profile, today=date(2026, 12, 19))
    assert next(item for item in result["requirement_matches"] if item["skill"] == OR_TEXT)["status"] == "unknown"


def test_assessment_is_bound_to_cv_content(jobs_db):
    profile = build_candidate_profile("Fullført bachelorgrad i informatikk.", [])
    review = assessment(profile, "education")
    changed = build_candidate_profile("Fullført bachelorgrad i historie.", [])
    changed["qualification_assessments"] = [review]
    result = evaluate_job_ad(advertisement(), jobs_db, candidate_profile=changed, today=date(2026, 12, 19))
    assert next(item for item in result["requirement_matches"] if item["skill"] == OR_TEXT)["status"] == "unknown"


@pytest.mark.parametrize(
    "text",
    [
        "Relevant utdanning eller tilsvarende erfaring.",
        "Bachelor innen IT, informatikk eller tilsvarende. Relevant erfaring kan kompensere for manglende formell utdanning.",
        DFO_OR_TEXT,
    ],
)
@pytest.mark.parametrize("source", ["plain", "finn", "nav"])
def test_qualification_group_preserves_observed_bullet_as_one(text, source):
    if source == "plain":
        content = f"Kvalifikasjoner:\n- {text}\n"
    elif source == "nav":
        content = f"<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p><ul><li>{text}</li></ul>"
    else:
        description = f"<p><strong>Faglige kvalifikasjoner</strong></p><ul><li>{text}</li></ul>"
        content = '<script type="application/ld+json">' + json.dumps(
            {"@type": "JobPosting", "description": description}
        ) + "</script>"
    ad = structure_job_advertisement(content)
    group, = ad["qualification_groups"]
    assert group["operator"] == "OR"
    assert group["source_text"] == text
    if "kompensere" in text:
        assert group["alternatives"][1]["equivalence_required"] is True
    assert text not in ad.get("unparsed_required", [])
    assert not any(clause in ad.get("unparsed_required", []) for clause in text.split(". ") if clause != text)


@pytest.mark.parametrize("position", ["Rådgiver", "Dataingeniør"])
@pytest.mark.parametrize(
    "source_text",
    [
        "For innplassering som seniorrådgiver må søkeren ha minimum fem års relevant arbeidserfaring.",
        "Ved innplassering som seniorrådgiver kreves det minst fem års relevant arbeidserfaring.",
    ],
)
def test_senior_placement_experience_is_not_a_global_requirement(
    position, source_text, jobs_db
):
    ad = structure_job_advertisement(
        "Kvalifikasjoner:\n- Minimum tre års relevant arbeidserfaring.\n"
        f"- {source_text}\n"
    )

    conditional, = ad["conditional_requirements"]
    assert "Minimum tre års relevant arbeidserfaring." in ad["required"]
    assert "Minimum tre års relevant arbeidserfaring." in ad["unparsed_required"]
    assert conditional["applies_to_role_level"] == "seniorrådgiver"
    assert conditional["conditional_requirement"] is True
    assert conditional["minimum_years"] == 5
    assert conditional["source_text"] == source_text
    assert source_text not in ad["required"]
    assert source_text not in ad.get("unparsed_required", [])

    ad.update({
        "position": position, "company": "Syntetisk AS",
        "location": "Drammen", "deadline": "2027-01-15",
        "url": URL, "commute_minutes": 30,
    })
    result = evaluate_job_ad(
        ad,
        jobs_db,
        candidate_profile=build_candidate_profile("", []),
        today=date(2026, 12, 19),
    )
    match, = result["conditional_requirement_matches"]
    assert match["required"] is False
    assert match["status"] == (
        "unknown" if position == "Dataingeniør" else "not_applicable"
    )


@pytest.mark.parametrize(
    "position",
    ["Seniorrådgiver", "Rådgiver/Seniorrådgiver", "Uavklart stillingsnivå"],
)
def test_senior_placement_is_unknown_until_role_and_experience_are_documented(
    position, jobs_db
):
    source_text = (
        "For innplassering som seniorrådgiver kreves minst fem års relevant "
        "arbeidserfaring."
    )
    ad = structure_job_advertisement(f"Kvalifikasjoner:\n- {source_text}\n")
    ad.update({
        "position": position, "company": "Syntetisk AS",
        "location": "Drammen", "deadline": "2027-01-15",
        "url": URL, "commute_minutes": 30,
    })
    result = evaluate_job_ad(
        ad,
        jobs_db,
        candidate_profile=build_candidate_profile("", []),
        scores={
            "professional_match": 100,
            "requirements_match": 100,
            "technology_communication": 100,
            "commute": 100,
            "deadline_priority": 100,
        },
        today=date(2026, 12, 19),
    )

    match, = result["conditional_requirement_matches"]
    assert match["status"] == "unknown"
    assert match["required"] is True
    assert result["recommendation"] != "SØK"


def test_dfo_compensating_experience_requires_verified_equivalence(jobs_db):
    profile = build_candidate_profile("Arbeidserfaring med SQL.", [])
    review = assessment(profile, "experience", DFO_OR_TEXT)
    review["equivalence"] = "UNKNOWN"
    profile["qualification_assessments"] = [review]
    ad = advertisement(DFO_OR_TEXT)

    result = evaluate_job_ad(
        ad,
        jobs_db,
        candidate_profile=profile,
        today=date(2026, 12, 19),
    )
    match, = [
        item for item in result["requirement_matches"]
        if item["skill"] == DFO_OR_TEXT
    ]
    assert match["qualification_status"] == "UNKNOWN"

    review["equivalence"] = "VERIFIED"
    result = evaluate_job_ad(
        ad,
        jobs_db,
        candidate_profile=profile,
        today=date(2026, 12, 19),
    )
    match, = [
        item for item in result["requirement_matches"]
        if item["skill"] == DFO_OR_TEXT
    ]
    assert match["qualification_status"] == "VERIFIED"


def test_project_section_cannot_satisfy_dfo_experience_alternative(jobs_db):
    profile = build_candidate_profile(
        "Utvalgte prosjekter\nProsjekt Alpha\nUtviklet datapipeline med SQL.",
        [],
    )
    project = next(
        item for item in profile["experience_evidence"]
        if item["context"] == "PROJECT"
    )
    profile["qualification_assessments"] = [{
        "job_url": URL,
        "source_text": DFO_OR_TEXT,
        "alternative_type": "experience",
        "evidence_id": project["id"],
        "status": "VERIFIED",
        "relevance": "VERIFIED",
        "equivalence": "VERIFIED",
        "source": "synthetic manual review",
    }]
    result = evaluate_job_ad(
        advertisement(DFO_OR_TEXT),
        jobs_db,
        candidate_profile=profile,
        today=date(2026, 12, 19),
    )

    match, = [
        item for item in result["requirement_matches"]
        if item["skill"] == DFO_OR_TEXT
    ]
    assert match["qualification_status"] == "UNKNOWN"


def test_mandatory_group_cannot_override_clearance_or_score_safeguards(jobs_db):
    from src.job_agent import get_job_score_weights

    profile = build_candidate_profile(
        "Fullført bachelorgrad i informatikk.\nSkills: Windows Server", ["Windows Server"]
    )
    profile["qualification_assessments"] = [assessment(profile, "education")]
    baseline_ad = advertisement()
    baseline_ad["unparsed_required"] = []
    baseline = evaluate_job_ad(
        baseline_ad, jobs_db, candidate_profile=profile,
        scores=get_job_score_weights(), today=date(2026, 12, 19),
    )
    assert baseline["job_score"] == 100
    assert baseline["recommendation"] == "SØK"
    result = evaluate_job_ad(
        advertisement(), jobs_db, candidate_profile=profile,
        scores=get_job_score_weights(),
        today=date(2026, 12, 19),
    )
    assert any(item["skill"] == OR_TEXT and item["status"] == "matched" for item in result["requirement_matches"])
    assert any(item["skill"] == "Windows Server" and item["status"] == "matched" for item in result["requirement_matches"])
    assert any("sikkerhetsklarering" in item["skill"].lower() and item["status"] == "unknown" for item in result["requirement_matches"])
    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["job_score"] is None
    assert result["recommendation"] != "SØK"


def test_profile_tool_cannot_supply_internal_assessments(monkeypatch, tmp_path):
    from src.tools import job_agent_tool

    captured = {}

    def fake_evaluation(job_ad, db_path, candidate_profile, **kwargs):
        captured.update(candidate_profile)
        return {}

    monkeypatch.setattr(job_agent_tool, "evaluate_job_ad", fake_evaluation)
    tool = job_agent_tool.create_job_evaluate_tool(tmp_path / "jobs.db")
    profile = {"skills": {}, "qualification_assessments": [{"status": "VERIFIED"}]}
    asyncio.run(tool.handler(job_ad={}, candidate_profile=profile))
    assert captured == {"skills": {}}
    assert "qualification_assessments" in profile


def test_one_confirmed_or_alternative_completes_professional_evaluation(jobs_db):
    profile = build_candidate_profile(
        "Fullført bachelorgrad i informatikk.\nSkills: Windows Server", ["Windows Server"]
    )
    profile["qualification_assessments"] = [assessment(profile, "education")]
    ad = advertisement()
    ad["unparsed_required"] = []
    result = evaluate_job_ad(ad, jobs_db, candidate_profile=profile, today=date(2026, 12, 19))
    assert result["mandatory_requirements"]["status"] == "matched"
    assert result["professional_evaluation"]["complete"] is True
    assert len([item for item in result["requirement_matches"] if item["skill"] == OR_TEXT]) == 1


def test_conclusive_negative_is_not_automatic_rejection(jobs_db):
    profile = build_candidate_profile("", [])
    profile["qualification_assessments"] = [
        {
            "job_url": URL, "advertisement_id": URL,
            "qualification_evidence_version": profile[
                "qualification_evidence_version"
            ],
            "user_confirmed": True,
            "source_text": OR_TEXT, "alternative_type": kind,
            "status": "CONTRADICTED", "scope": "ENTIRE_ALTERNATIVE",
            "source": "synthetic manual review",
        }
        for kind in ("education", "experience")
    ]
    result = evaluate_job_ad(advertisement(), jobs_db, candidate_profile=profile, today=date(2026, 12, 19))
    match = next(item for item in result["requirement_matches"] if item["skill"] == OR_TEXT)
    assert match["qualification_status"] == "NOT_MET"
    assert match["status"] == "unknown"
    assert result["recommendation"] != "SØK"
    changed = build_candidate_profile("Skills: SQL", ["SQL"])
    changed["qualification_assessments"] = profile["qualification_assessments"]
    result = evaluate_job_ad(advertisement(), jobs_db, candidate_profile=changed, today=date(2026, 12, 19))
    match = next(item for item in result["requirement_matches"] if item["skill"] == OR_TEXT)
    assert match["qualification_status"] == "UNKNOWN"


def test_conflicting_manual_assessments_remain_unknown(jobs_db):
    profile = build_candidate_profile("Fullført bachelorgrad i informatikk.", [])
    positive = assessment(profile, "education")
    negative = {
        "job_url": URL, "advertisement_id": URL,
        "qualification_evidence_version": profile[
            "qualification_evidence_version"
        ],
        "user_confirmed": True,
        "source_text": OR_TEXT, "alternative_type": "education",
        "status": "CONTRADICTED", "scope": "ENTIRE_ALTERNATIVE",
        "source": "synthetic manual review",
    }
    profile["qualification_assessments"] = [positive, negative]
    result = evaluate_job_ad(advertisement(), jobs_db, candidate_profile=profile, today=date(2026, 12, 19))
    assert next(item for item in result["requirement_matches"] if item["skill"] == OR_TEXT)["qualification_status"] == "UNKNOWN"


def test_preferred_education_is_not_made_mandatory():
    ad = structure_job_advertisement(
        "Kvalifikasjoner:\nDet er ønskelig at du har:\n"
        f"- {OR_TEXT}\n"
    )
    assert not ad.get("qualification_groups")
    assert OR_TEXT in ad["preferred"]


def test_nav_merge_retains_qualification_group(jobs_db):
    from src.job_agent import evaluate_arbeidsplassen_candidate

    class Provider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Systemforvalter", "company": "Syntetisk AS",
                "location": "Drammen", "deadline": "2027-01-15", "url": URL,
                "unparsed_required": [OR_TEXT],
                "description": f"<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p><ul><li>{OR_TEXT}</li></ul>",
            }

    result = asyncio.run(evaluate_arbeidsplassen_candidate(
        {"url": URL}, arbeidsplassen_provider=Provider(), db_path=jobs_db,
        candidate_profile=build_candidate_profile("", []), today=date(2026, 12, 19),
    ))
    matches = [item for item in result["requirement_matches"] if item["skill"] == OR_TEXT]
    assert len(matches) == 1
    assert matches[0]["status"] == "unknown"


@pytest.mark.parametrize(
    ("operator", "statuses", "expected"),
    [
        ("OR", ["VERIFIED", "UNKNOWN"], "VERIFIED"),
        ("OR", ["NOT_MET", "UNKNOWN"], "UNKNOWN"),
        ("OR", ["NOT_MET", "NOT_MET"], "NOT_MET"),
        ("AND", ["VERIFIED", "VERIFIED"], "VERIFIED"),
        ("AND", ["VERIFIED", "UNKNOWN"], "UNKNOWN"),
        ("AND", ["NOT_MET", "UNKNOWN"], "NOT_MET"),
    ],
)
def test_conservative_group_logic(operator, statuses, expected):
    from src.services.job_matching import combine_qualification_statuses

    assert combine_qualification_statuses(operator, statuses) == expected
