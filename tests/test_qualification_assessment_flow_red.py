"""Contract tests for explicitly confirmed, advertisement-bound assessments."""

import asyncio
from copy import deepcopy
from datetime import date
from pathlib import Path

import pytest

from src.services import job_evaluation, job_matching
from src.services.candidate_profile import build_candidate_profile
from src.services.job_advertisement import structure_job_advertisement
from src.services.job_matching import match_qualification_group
from src.tools import job_agent_tool


GROUP_TEXT = "Relevant utdanning eller tilsvarende relevant erfaring."
URL_A = "https://example.test/jobs/a"
URL_B = "https://example.test/jobs/b"
ADVERTISEMENT_A = "synthetic-ad-a"
ADVERTISEMENT_B = "synthetic-ad-b"
CV_V1 = (
    "Utdanning\n"
    "Fullført bachelorgrad i informatikk.\n"
    "Arbeidserfaring\n"
    "2020-2024 | Systemutvikler med Python.\n"
    "Prosjekter\n"
    "Prosjekterfaring med SQL.\n"
    "Teknisk oversikt\n"
    "Python, SQL\n"
)
CV_V2 = CV_V1 + "CV-notat\nVersjon to.\n"
HIGH_SCORES = {
    "professional_match": 30,
    "requirements_match": 15,
    "energy_match": 15,
    "accommodation_potential": 10,
    "commute": 10,
    "career_value": 10,
    "technology_communication": 5,
    "deadline_priority": 5,
}


def _profile(text=CV_V1):
    return build_candidate_profile(text, ["Python", "SQL"])


def _group(*, alternatives=None, advertisement_id=ADVERTISEMENT_A):
    return {
        "operator": "OR",
        "required": True,
        "alternatives": alternatives or [
            {"type": "education"},
            {"type": "experience", "equivalence_required": True},
        ],
        "source_text": GROUP_TEXT,
        "advertisement_id": advertisement_id,
    }


def _assessment(
    profile,
    kind="education",
    *,
    job_url=URL_A,
    advertisement_id=ADVERTISEMENT_A,
    evidence_id=None,
):
    evidence_key = (
        "education_evidence" if kind == "education"
        else "experience_evidence"
    )
    if evidence_id is None:
        evidence = next(
            item for item in profile[evidence_key]
            if kind == "education" or item["context"] == "WORK"
        )
        evidence_id = evidence["id"]
    return {
        "job_url": job_url,
        "advertisement_id": advertisement_id,
        "source_text": GROUP_TEXT,
        "alternative_type": kind,
        "evidence_id": evidence_id,
        "qualification_evidence_version": (
            profile["qualification_evidence_version"]
        ),
        "status": "VERIFIED",
        "relevance": "VERIFIED",
        "equivalence": "VERIFIED",
        "user_confirmed": True,
        "source": "synthetic explicit user review",
    }


def _job_ad(group, *, url=URL_A, advertisement_id=ADVERTISEMENT_A,
            unparsed_required=None):
    return {
        "position": "Synthetic Data Engineer",
        "company": "Example Systems",
        "location": "Oslo",
        "deadline": "2027-01-15",
        "url": url,
        "advertisement_id": advertisement_id,
        "commute_minutes": 30,
        "qualification_groups": [group],
        "requirements": [],
        "required": [],
        "unparsed_required": unparsed_required or [],
        "preferred": [],
        "communication": [],
    }


def _evaluate(monkeypatch, job_ad, profile, *, scores=None):
    monkeypatch.setattr(
        job_evaluation,
        "find_existing_job",
        lambda *args, **kwargs: None,
    )
    return job_evaluation.evaluate_job_ad(
        job_ad,
        db_path=None,
        candidate_profile=profile,
        scores=scores,
        today=date(2026, 12, 19),
        trusted_qualification_assessments=profile.get(
            "qualification_assessments", []
        ),
    )


def _qualification_status(group, profile, job_url=URL_A):
    return match_qualification_group(
        group,
        profile,
        job_url,
        trusted_assessments=profile.get("qualification_assessments", []),
    )["qualification_status"]


def test_missing_assessment_stays_unknown_and_blocks_apply_recommendation(
    monkeypatch,
):
    profile = _profile()
    group = _group()

    match = match_qualification_group(group, profile, URL_A)
    evaluation = _evaluate(
        monkeypatch,
        _job_ad(group),
        profile,
        scores=HIGH_SCORES,
    )

    assert "qualification_assessments" not in profile
    assert match["qualification_status"] == "UNKNOWN"
    assert match["status"] == "unknown"
    assert evaluation["professional_evaluation"]["complete"] is False
    assert evaluation.get("job_score") is None
    assert evaluation["recommendation"] != "SØK"


def test_one_confirmed_or_alternative_does_not_clear_other_requirements(
    monkeypatch,
):
    profile = _profile()
    group = _group()
    profile["qualification_assessments"] = [
        _assessment(profile, "education")
    ]
    education_only = {
        **group,
        "alternatives": [{"type": "education"}],
    }
    experience_only = {
        **group,
        "alternatives": [
            {"type": "experience", "equivalence_required": True}
        ],
    }

    assert _qualification_status(education_only, profile) == "VERIFIED"
    assert _qualification_status(experience_only, profile) == "UNKNOWN"
    assert _qualification_status(group, profile) == "VERIFIED"

    evaluation = _evaluate(
        monkeypatch,
        _job_ad(
            group,
            unparsed_required=["Another mandatory criterion is unresolved."],
        ),
        profile,
        scores=HIGH_SCORES,
    )

    assert evaluation["professional_evaluation"]["complete"] is False
    assert evaluation.get("job_score") is None
    assert evaluation["recommendation"] != "SØK"


def test_profile_assessments_are_ignored_without_the_trusted_evaluation_path(
    monkeypatch,
):
    monkeypatch.setattr(
        job_evaluation,
        "find_existing_job",
        lambda *args, **kwargs: None,
    )
    profile = _profile()
    group = _group(alternatives=[{"type": "education"}])
    profile["qualification_assessments"] = [_assessment(profile)]

    evaluation = job_evaluation.evaluate_job_ad(
        _job_ad(group),
        db_path=None,
        candidate_profile=profile,
        scores=HIGH_SCORES,
        today=date(2026, 12, 19),
    )

    assert _qualification_status(group, profile) == "VERIFIED"
    assert evaluation["requirement_matches"][0]["status"] == "unknown"


def test_assessment_for_another_url_is_not_reused():
    profile = _profile()
    profile["qualification_assessments"] = [
        _assessment(profile, job_url=URL_A)
    ]

    assert _qualification_status(_group(), profile, URL_B) == "UNKNOWN"


def test_assessment_for_another_advertisement_id_is_not_reused():
    profile = _profile()
    profile["qualification_assessments"] = [
        _assessment(profile, advertisement_id=ADVERTISEMENT_A)
    ]

    assert _qualification_status(
        _group(advertisement_id=ADVERTISEMENT_B), profile, URL_A
    ) == "UNKNOWN"


def test_old_cv_evidence_id_is_not_reused_after_cv_changes():
    old_profile = _profile(CV_V1)
    new_profile = _profile(CV_V2)
    old_assessment = _assessment(old_profile)
    new_profile["qualification_assessments"] = [old_assessment]

    assert (
        old_profile["qualification_evidence_version"]
        != new_profile["qualification_evidence_version"]
    )
    assert _qualification_status(_group(), new_profile) == "UNKNOWN"


def test_cv_fingerprint_mismatch_is_rejected_even_if_source_id_resolves():
    old_profile = _profile(CV_V1)
    new_profile = _profile(CV_V2)
    stable_source_id = "synthetic-cv-source:education:1"
    old_profile["education_evidence"][0]["id"] = stable_source_id
    new_profile["education_evidence"][0]["id"] = stable_source_id
    new_profile["qualification_assessments"] = [
        _assessment(old_profile)
    ]

    assert (
        old_profile["qualification_evidence_version"]
        != new_profile["qualification_evidence_version"]
    )
    assert _qualification_status(_group(), new_profile) == "UNKNOWN"


def test_project_evidence_remains_project_and_cannot_verify_work_alternative():
    profile = _profile()
    project = next(
        item for item in profile["experience_evidence"]
        if item["context"] == "PROJECT"
    )
    profile["qualification_assessments"] = [
        _assessment(
            profile,
            "experience",
            evidence_id=project["id"],
        )
    ]
    experience_only = _group(
        alternatives=[
            {"type": "experience", "equivalence_required": True}
        ]
    )

    assert project["context"] == "PROJECT"
    assert _qualification_status(experience_only, profile) == "UNKNOWN"


def test_user_confirmation_without_evidence_remains_unknown():
    profile = build_candidate_profile("", [])
    profile["qualification_assessments"] = [{
        "job_url": URL_A,
        "advertisement_id": ADVERTISEMENT_A,
        "source_text": GROUP_TEXT,
        "alternative_type": "education",
        "evidence_id": "missing-synthetic-evidence",
        "qualification_evidence_version": (
            profile["qualification_evidence_version"]
        ),
        "status": "VERIFIED",
        "relevance": "VERIFIED",
        "equivalence": "VERIFIED",
        "user_confirmed": True,
        "source": "synthetic explicit user review",
    }]

    assert _qualification_status(_group(), profile) == "UNKNOWN"


@pytest.mark.parametrize(
    "missing_or_invalid",
    [
        "evidence_id",
        "source",
        "job_url",
        "advertisement_id",
        "alternative_type",
    ],
)
def test_incomplete_assessment_bindings_remain_unknown(missing_or_invalid):
    profile = _profile()
    assessment = _assessment(profile)
    if missing_or_invalid == "alternative_type":
        assessment["alternative_type"] = "training"
    else:
        assessment.pop(missing_or_invalid)
    profile["qualification_assessments"] = [assessment]

    assert _qualification_status(_group(), profile) == "UNKNOWN"


@pytest.mark.parametrize("alternative_type", ["training", ["education"]])
def test_group_with_unknown_alternative_type_fails_closed(alternative_type):
    profile = _profile()
    invalid_group = _group(
        alternatives=[{"type": alternative_type}]
    )

    assert _qualification_status(invalid_group, profile) == "UNKNOWN"


def test_assessment_without_current_cv_binding_is_not_verified():
    profile = _profile()
    assessment = _assessment(profile)
    assessment.pop("qualification_evidence_version")
    profile["qualification_assessments"] = [assessment]

    assert _qualification_status(_group(), profile) == "UNKNOWN"


@pytest.mark.parametrize("confirmation", ["missing", False, None])
def test_verified_status_without_explicit_user_confirmation_is_unknown(
    confirmation,
):
    profile = _profile()
    assessment = _assessment(profile)
    if confirmation == "missing":
        assessment.pop("user_confirmed")
    else:
        assessment["user_confirmed"] = confirmation
    profile["qualification_assessments"] = [assessment]

    assert _qualification_status(_group(), profile) == "UNKNOWN"


def test_experience_equivalence_requires_both_relevance_and_equivalence():
    profile = _profile()
    experience_only = _group(
        alternatives=[
            {"type": "experience", "equivalence_required": True}
        ]
    )
    assessment = _assessment(profile, "experience")
    assessment["equivalence"] = "UNKNOWN"
    profile["qualification_assessments"] = [assessment]

    assert _qualification_status(experience_only, profile) == "UNKNOWN"
    profile["qualification_assessments"][0]["equivalence"] = "VERIFIED"
    assert _qualification_status(experience_only, profile) == "VERIFIED"


def test_cand_mag_is_not_equivalent_without_explicit_confirmation():
    profile = build_candidate_profile(
        "Utdanning\nFullført cand.mag.-grad i historie.\n", []
    )
    assessment = _assessment(profile, "education")
    assessment["equivalence"] = "UNKNOWN"
    profile["qualification_assessments"] = [assessment]
    education_only = _group(
        alternatives=[{"type": "education"}]
    )

    assert _qualification_status(education_only, profile) == "UNKNOWN"
    profile["qualification_assessments"][0]["equivalence"] = "VERIFIED"
    assert _qualification_status(education_only, profile) == "VERIFIED"


def test_automatic_profile_evidence_is_traceable_and_not_user_confirmed():
    profile = _profile()
    education, = profile["education_evidence"]
    work = next(
        item for item in profile["experience_evidence"]
        if item["context"] == "WORK"
    )
    project = next(
        item for item in profile["experience_evidence"]
        if item["context"] == "PROJECT"
    )

    assert education["source"]["type"] == "cv"
    assert isinstance(education["source"]["line"], int)
    assert work["source"]["type"] == "cv"
    assert isinstance(work["source"]["line"], int)
    assert project["context"] == "PROJECT"
    assert "qualification_assessments" not in profile
    assert all(
        "relevance" not in item and "equivalence" not in item
        for item in profile["education_evidence"]
        + profile["experience_evidence"]
    )


def test_evaluation_tool_does_not_trust_profile_supplied_assessments(
    monkeypatch,
):
    captured = {}

    def fake_evaluate_job_ad(job_ad, **kwargs):
        captured.update(kwargs)
        return {"recommendation": None}

    monkeypatch.setattr(
        job_agent_tool,
        "evaluate_job_ad",
        fake_evaluate_job_ad,
    )
    tool = job_agent_tool.create_job_evaluate_tool(
        Path("unused-synthetic-db")
    )
    profile = _profile()
    profile["qualification_assessments"] = [
        _assessment(profile)
    ]

    asyncio.run(
        tool.handler(
            _job_ad(_group()),
            candidate_profile=profile,
        )
    )

    assert "qualification_assessments" not in captured["candidate_profile"]


def test_requirement_specific_evidence_suggestion_api_is_available():
    suggest = getattr(job_matching, "suggest_qualification_evidence", None)
    assert callable(suggest), (
        "The ordinary flow has no requirement-specific evidence suggestion "
        "API; CV evidence is extracted but not proposed against a group."
    )

    profile = _profile()
    concrete_group = {
        **_group(),
        "source_text": (
            "Bachelorgrad i informatikk eller arbeidserfaring med Python."
        ),
    }
    original_profile = deepcopy(profile)
    suggestions = suggest(
        concrete_group,
        profile,
        job_url=URL_A,
        advertisement_id=ADVERTISEMENT_A,
    )

    assert {item["evidence_type"] for item in suggestions} == {
        "EDUCATION",
        "WORK",
    }
    assert all(
        item["evidence_id"]
        and item["source"]["type"] == "cv"
        and item["source"]["line"] > 0
        and item["qualification_evidence_version"]
            == profile["qualification_evidence_version"]
        and item["advertisement_id"] == ADVERTISEMENT_A
        and item["job_url"] == URL_A
        for item in suggestions
    )
    assert all(
        "status" not in item
        and "relevance" not in item
        and "equivalence" not in item
        and "user_confirmed" not in item
        for item in suggestions
    )
    assert "qualification_assessments" not in profile
    assert profile == original_profile


def test_missing_relevant_evidence_returns_no_suggestions():
    profile = build_candidate_profile("", [])
    group = {
        **_group(alternatives=[{"type": "experience"}]),
        "source_text": "Arbeidserfaring med Python.",
    }

    assert job_matching.suggest_qualification_evidence(
        group,
        profile,
        job_url=URL_A,
        advertisement_id=ADVERTISEMENT_A,
    ) == []


def test_project_evidence_is_not_suggested_for_work_alternative():
    profile = _profile()
    group = {
        **_group(alternatives=[{"type": "experience"}]),
        "source_text": "Arbeidserfaring med SQL.",
    }

    suggestions = job_matching.suggest_qualification_evidence(
        group,
        profile,
        job_url=URL_A,
        advertisement_id=ADVERTISEMENT_A,
    )

    assert suggestions == []


def test_education_and_training_evidence_are_not_suggested_as_work():
    profile = build_candidate_profile(
        "Kurs\nOpplæring i Python.\n"
        "Utdanning\nFullført tilleggsutdanning i Python.",
        [],
    )
    group = {
        **_group(alternatives=[{"type": "experience"}]),
        "source_text": "Arbeidserfaring med Python.",
    }

    assert job_matching.suggest_qualification_evidence(
        group,
        profile,
        job_url=URL_A,
        advertisement_id=ADVERTISEMENT_A,
    ) == []


def test_unknown_evidence_alternative_type_never_produces_a_suggestion():
    profile = _profile()
    group = {
        **_group(alternatives=[{"type": "training"}]),
        "source_text": "Python training.",
    }

    assert job_matching.suggest_qualification_evidence(
        group,
        profile,
        job_url=URL_A,
        advertisement_id=ADVERTISEMENT_A,
    ) == []


def test_synthetic_cv_to_advertisement_assessment_integration(
    monkeypatch,
):
    monkeypatch.setattr(
        job_evaluation,
        "find_existing_job",
        lambda *args, **kwargs: None,
    )
    profile = build_candidate_profile(
        "Utdanning\n"
        "Fullført bachelorgrad i informatikk.\n"
        "Arbeidserfaring\n"
        "Systemutvikler med Python.\n"
        "Prosjekter\n"
        "Prosjektarbeid med SQL.\n",
        [],
    )
    job_ad = structure_job_advertisement(
        "Kvalifikasjoner:\n"
        "- Relevant høyere utdanning eller tilsvarende relevant erfaring.\n"
        "- Sikkerhetsklarering er påkrevd.\n"
    )
    job_ad.update({
        "position": "Synthetic Data Engineer",
        "company": "Example Systems",
        "location": "Oslo",
        "deadline": "2027-01-15",
        "url": URL_A,
        "advertisement_id": ADVERTISEMENT_A,
        "commute_minutes": 30,
        "unparsed_required": [
            "Sikkerhetsklarering er påkrevd.",
        ],
    })
    group, = job_ad["qualification_groups"]
    assert group["operator"] == "OR"

    suggestions = job_matching.suggest_qualification_evidence(
        group,
        profile,
        job_url=URL_A,
        advertisement_id=ADVERTISEMENT_A,
    )
    education_suggestion = next(
        suggestion for suggestion in suggestions
        if suggestion["evidence_type"] == "EDUCATION"
    )
    assert education_suggestion["match_basis"] == "alternative_type_only"
    assert "qualification_assessments" not in profile

    without_review = job_evaluation.evaluate_job_ad(
        job_ad,
        db_path=None,
        candidate_profile=profile,
        scores=HIGH_SCORES,
        today=date(2026, 12, 19),
    )
    group_match = next(
        match for match in without_review["requirement_matches"]
        if match["skill"] == group["source_text"]
    )
    assert group_match["qualification_status"] == "UNKNOWN"
    assert without_review.get("job_score") is None
    assert without_review["recommendation"] != "SØK"

    confirmed_assessment = {
        **education_suggestion,
        "status": "VERIFIED",
        "relevance": "VERIFIED",
        "user_confirmed": True,
        "source": "synthetic explicit user review",
    }
    with_review = job_evaluation.evaluate_job_ad(
        job_ad,
        db_path=None,
        candidate_profile=profile,
        scores=HIGH_SCORES,
        today=date(2026, 12, 19),
        trusted_qualification_assessments=[confirmed_assessment],
    )
    group_match = next(
        match for match in with_review["requirement_matches"]
        if match["skill"] == group["source_text"]
    )
    assert group_match["qualification_status"] == "VERIFIED"
    assert any(
        "sikkerhetsklarering" in match["skill"].casefold()
        and match["status"] == "unknown"
        for match in with_review["requirement_matches"]
    )
    assert with_review["mandatory_requirements"]["status"] == "unknown"
    assert with_review.get("job_score") is None
    assert with_review["recommendation"] != "SØK"
