import pytest

from src.services.candidate_profile import build_candidate_profile


@pytest.mark.parametrize(
    ("text", "title", "completion"),
    [
        ("Fullført bachelorgrad i informatikk.", "bachelorgrad", "COMPLETED"),
        ("Påbegynt bachelorgrad i informatikk.", "bachelorgrad", "IN_PROGRESS"),
        ("Avbrutt bachelorgrad i informatikk.", "bachelorgrad", "INTERRUPTED"),
        ("Fullført cand.mag.-grad i historie.", "cand.mag.-grad", "COMPLETED"),
        ("Bachelorgrad i informatikk.", "bachelorgrad", "UNKNOWN"),
        ("Fullført tilleggsutdanning i IT.", "tilleggsutdanning", "COMPLETED"),
    ],
)
def test_education_evidence_preserves_title_and_completion(text, title, completion):
    profile = build_candidate_profile(text, [])

    evidence = profile["education_evidence"]
    assert len(evidence) == 1
    assert evidence[0]["degree_title"].casefold() == title
    assert evidence[0]["completion_status"] == completion
    assert evidence[0]["source"] == {"type": "cv", "line": 1}
    assert evidence[0]["education_level"] is None


@pytest.mark.parametrize(
    ("text", "context"),
    [
        ("Arbeidserfaring med SQL.", "WORK"),
        ("Prosjekterfaring med SQL.", "PROJECT"),
        ("Skills: SQL", "SKILL"),
    ],
)
def test_experience_context_and_unknown_duration(text, context):
    profile = build_candidate_profile(text, ["SQL"])

    evidence = profile["experience_evidence"]
    assert any(item["context"] == context for item in evidence)
    if context == "SKILL":
        assert not any(item["context"] == "WORK" for item in evidence)
    assert all(item["documented_duration"] is None for item in evidence)


def test_sectioned_cv_records_keep_education_work_and_project_evidence_distinct():
    cv_text = (
        "Kjernekompetanse\n"
        "Data engineering, Python, SQL\n"
        "Utvalgte prosjekter\n"
        "Prosjekt Alpha\n"
        "Utviklet datapipeline med Python og SQL.\n"
        "Arbeidserfaring\n"
        "2018 - 2021\n"
        "2017 - 2019 | https://example.invalid\n"
        "Systemutvikler\n"
        "Forvaltet interne datatjenester.\n"
        "Utdanning\n"
        "2012–2015\n"
        "Cand.mag. i informatikk\n"
        "Teknisk oversikt\n"
        "Python, SQL, Linux\n"
    )
    profile = build_candidate_profile(cv_text, ["Python", "SQL"])

    education, = profile["education_evidence"]
    assert education["degree_title"].casefold() == "cand.mag."
    assert education["completion_status"] == "UNKNOWN"
    assert education["education_level"] is None

    work = [
        item for item in profile["experience_evidence"]
        if item["context"] == "WORK"
    ]
    projects = [
        item for item in profile["experience_evidence"]
        if item["context"] == "PROJECT"
    ]
    assert work
    assert projects
    assert all(item["documented_duration"] is None for item in work + projects)
    dated_work, = [item for item in work if item["start_date"]]
    assert dated_work["start_date"] == "2018"
    assert dated_work["end_date"] == "2021"
    assert not any(
        "example.invalid" in item["area"] for item in work + projects
    )


def test_negated_experience_is_not_positive_evidence():
    profile = build_candidate_profile("Ingen arbeidserfaring med SQL.", ["SQL"])

    assert not any(
        item["context"] == "WORK" and item["status"] == "VERIFIED"
        for item in profile["experience_evidence"]
    )


def test_contradictory_education_is_unknown():
    profile = build_candidate_profile(
        "Fullført bachelorgrad i informatikk.\n"
        "Ikke fullført bachelorgrad i informatikk.",
        [],
    )

    assert not any(
        item["completion_status"] == "COMPLETED"
        for item in profile["education_evidence"]
    )
    assert any(item["status"] == "UNKNOWN" for item in profile["education_evidence"])


def test_future_education_is_not_completed():
    profile = build_candidate_profile(
        "Ønsker å fullføre bachelorgrad i informatikk.", []
    )

    assert not any(
        item["completion_status"] == "COMPLETED"
        for item in profile["education_evidence"]
    )


def test_contradictory_work_experience_is_unknown():
    profile = build_candidate_profile(
        "Arbeidserfaring med SQL.\nIngen arbeidserfaring med SQL.", []
    )

    work = [
        item for item in profile["experience_evidence"] if item["context"] == "WORK"
    ]
    assert len(work) == 2
    assert {item["status"] for item in work} == {"UNKNOWN"}


def test_conflicting_completion_statuses_are_unknown():
    profile = build_candidate_profile(
        "Fullført bachelorgrad i informatikk.\nPåbegynt bachelorgrad i informatikk.",
        [],
    )
    assert {item["status"] for item in profile["education_evidence"]} == {"UNKNOWN"}
    assert {item["completion_status"] for item in profile["education_evidence"]} == {"UNKNOWN"}


def test_unparsed_conflicting_education_does_not_confirm_completion():
    profile = build_candidate_profile(
        "Fullført bachelorgrad i informatikk.\nUtdanningen er ikke fullført.", []
    )
    assert profile["education_evidence"][0]["status"] == "UNKNOWN"
    assert profile["education_evidence"][0]["completion_status"] == "UNKNOWN"


def test_unparsed_negated_work_does_not_confirm_experience():
    profile = build_candidate_profile(
        "Arbeidserfaring med SQL.\nJeg har ingen arbeidserfaring.", []
    )
    assert profile["experience_evidence"][0]["status"] == "UNKNOWN"


def test_unspecified_negated_field_does_not_confirm_degree():
    profile = build_candidate_profile(
        "Fullført bachelorgrad i informatikk.\nIkke fullført bachelorgrad.", []
    )
    assert all(item["status"] == "UNKNOWN" for item in profile["education_evidence"])


def test_unspecified_negation_covers_all_degrees_with_same_title():
    profile = build_candidate_profile(
        "Fullført bachelorgrad i informatikk.\n"
        "Fullført bachelorgrad i historie.\n"
        "Ikke fullført bachelorgrad.", []
    )
    assert all(item["status"] == "UNKNOWN" for item in profile["education_evidence"])
