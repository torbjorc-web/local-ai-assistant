import asyncio
import sqlite3
from datetime import date
from types import SimpleNamespace

import pytest

from src.job_agent import calculate_deadline_priority, run_daily_job_workflow
from src.services.commute import CommuteResult
from src.services.candidate_profile import build_candidate_profile
from src.services.job_evaluation import evaluate_job_ad
from src.services.job_filters import seniority_decision


TODAY = date(2026, 12, 18)
URL = "https://www.finn.no/job/ad/999100001"
PROFILE = {"skills": {"SQL": {"status": "documented"}}}


@pytest.fixture
def jobs_db(tmp_path):
    path = tmp_path / "jobs.db"
    with sqlite3.connect(path) as connection:
        connection.execute(
            """CREATE TABLE Jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT, CompanyName TEXT, Location TEXT,
                Deadline TEXT, JobURL TEXT, Applied INTEGER,
                Status TEXT, DateApplied TEXT, Notes TEXT, Priority TEXT
            )"""
        )
    return path


def advertisement(**changes):
    ad = {
        "position": "Utvikler",
        "company": "Synthetic Employer AS",
        "location": "Drammen",
        "deadline": "2026-12-28",
        "url": URL,
        "required": ["Nyutdannede kan søke."],
        "requirements": [{"skill": "SQL", "required": True}],
        "communication": ["Opplæring av brukere"],
        "commute_minutes": 30,
    }
    ad.update(changes)
    return ad


def evaluate(jobs_db, **changes):
    return evaluate_job_ad(
        advertisement(**changes),
        db_path=jobs_db,
        candidate_profile=PROFILE,
        today=TODAY,
    )


def decision(result, category):
    return (result.get("filter_decisions") or {}).get(category) or {}


def assert_exclusion(result, category, expected_status):
    assert result.get("recommendation") not in {"SØK", "VURDER"}
    entry = decision(result, category)
    assert entry.get("status") == expected_status
    assert isinstance(entry.get("reason"), str) and entry["reason"].strip()


def test_mixed_senior_junior_title_preserves_junior_option(jobs_db):
    result = evaluate(
        jobs_db,
        position="Senior / Junior Data Engineer",
        required=["Nyutdannede kan søke."],
        requirements=[{"skill": "SQL", "minimum_years": 5, "required": True}],
    )

    seniority = decision(result, "seniority")
    assert seniority["status"] in {"junior", "unknown"}
    assert "junior" in seniority["reason"].casefold()
    assert result["continue_evaluation"] is True
    assert result["requirement_matches"][0]["status"] == "unknown"
    assert result["recommendation"] != "SØK"


def test_mixed_senior_junior_title_allows_qualified_junior(jobs_db):
    result = evaluate(
        jobs_db,
        position="Senior / Junior Data Engineer",
        required=["Nyutdannede kan søke."],
    )

    assert decision(result, "seniority")["status"] == "junior"
    assert result["mandatory_requirements"]["status"] == "matched"
    assert result["recommendation"] == "SØK"


@pytest.mark.parametrize("title", [
    "Senior / Junior Data Engineer",
    "Junior / Senior Data Engineer",
    "Senior og junior utvikler",
])
def test_mixed_senior_junior_title_without_graduate_text_is_not_excluded(title):
    decision = seniority_decision({"position": title, "required": []})
    assert decision["status"] == "unknown"
    assert "junior" in decision["reason"].casefold()


def test_compound_senior_title_takes_precedence_over_graduate_text(jobs_db):
    result = evaluate(
        jobs_db,
        position="Seniorutvikler",
        required=["Nyutdannede kan søke."],
        requirements=[{"skill": "SQL", "minimum_years": 5, "required": True}],
    )

    assert_exclusion(result, "seniority", "senior")
    assert result["requirement_matches"][0]["status"] == "unknown"
    assert result["mandatory_requirements"]["status"] == "unknown"


@pytest.mark.parametrize("title", [
    "Senior / Juniorutvikler",
    "Senior eller juniorutvikler",
    "Juniorutvikler / Seniorutvikler",
])
def test_mixed_compound_title_keeps_junior_alternative(jobs_db, title):
    result = evaluate(
        jobs_db,
        position=title,
        requirements=[{"skill": "SQL", "minimum_years": 5, "required": True}],
    )

    assert decision(result, "seniority")["status"] in {"junior", "unknown"}
    assert "junior" in decision(result, "seniority")["reason"].casefold()
    assert result["continue_evaluation"] is True
    assert result["requirement_matches"][0]["status"] == "unknown"
    assert result["recommendation"] != "SØK"


def test_senior_programmer_title_takes_precedence_over_graduate_text(jobs_db):
    result = evaluate(
        jobs_db,
        position="Seniorprogrammerer",
        requirements=[{"skill": "SQL", "minimum_years": 5, "required": True}],
    )

    assert_exclusion(result, "seniority", "senior")
    assert result["requirement_matches"][0]["status"] == "unknown"
    assert result["mandatory_requirements"]["status"] == "unknown"


@pytest.mark.parametrize("title", [
    "Seniorprosjektleder",
    "Seniorplattformarkitekt",
])
def test_general_compound_senior_title_takes_precedence_over_graduate_text(jobs_db, title):
    result = evaluate(
        jobs_db,
        position=title,
        requirements=[{"skill": "SQL", "minimum_years": 5, "required": True}],
    )

    assert_exclusion(result, "seniority", "senior")
    assert result["requirement_matches"][0]["status"] == "unknown"
    assert result["mandatory_requirements"]["status"] == "unknown"


@pytest.mark.parametrize("title", [
    "Senior / Juniorplattformutvikler",
    "Juniorplattformutvikler / Seniorplattformutvikler",
    "Senior og juniorprosjektleder",
])
def test_general_mixed_compound_title_preserves_junior_alternative(jobs_db, title):
    result = evaluate(
        jobs_db,
        position=title,
        requirements=[{"skill": "SQL", "minimum_years": 5, "required": True}],
    )

    assert decision(result, "seniority")["status"] in {"junior", "unknown"}
    assert "junior" in decision(result, "seniority")["reason"].casefold()
    assert result["continue_evaluation"] is True
    assert result["requirement_matches"][0]["status"] == "unknown"
    assert result["recommendation"] != "SØK"


@pytest.mark.parametrize("title", ["Juniorprosjektleder", "Juniorplattformutvikler"])
def test_general_compound_junior_title_is_recognized_without_graduate_text(title):
    assert seniority_decision({"position": title, "required": []})["status"] == "junior"


def test_general_mixed_compound_title_without_graduate_text_is_not_excluded():
    result = seniority_decision({
        "position": "Senior / Juniorplattformutvikler", "required": [],
    })
    assert result["status"] == "unknown"
    assert "junior" in result["reason"].casefold()


@pytest.mark.parametrize("title", [
    "Senioritet og lønn",
    "Assistent til seniorprosjektleder",
])
def test_seniority_words_or_other_people_do_not_define_job_level(title):
    assert seniority_decision({"position": title, "required": []})["status"] == "unknown"


@pytest.mark.parametrize(
    ("title", "required", "description", "expected"),
    [
        ("Senior Data Engineer", [], "", "senior"),
        ("Senior BI Developer", [], "", "senior"),
        ("Senior Systemforvalter", [], "", "senior"),
        ("Senior Data Engineer", ["Nyutdannede kan søke."], "", "senior"),
        ("Senior BI Developer", ["To års relevant erfaring."], "", "senior"),
        ("Junior Data Engineer", [], "", "junior"),
        ("Nyutdannet utvikler", [], "", "junior"),
        ("Data Engineer", [], "", "unknown"),
        ("Rådgiver/seniorrådgiver", [], "", "unknown"),
        ("Data Engineer", [], "Samarbeid med en senior utvikler.", "unknown"),
        ("Assistent til seniorutvikler", [], "", "unknown"),
        ("Data Engineer", ["Minst fem års erfaring med SQL."], "", "unknown"),
    ],
)
def test_seniority_uses_job_title_not_other_people_or_body_text(
    title, required, description, expected
):
    assert seniority_decision({
        "position": title, "required": required, "description": description,
    })["status"] == expected


@pytest.mark.parametrize(
    ("cv_text", "expected_skill"),
    [("Arbeidserfaring med SQL.", "matched"), ("Ingen dokumentert SQL.", "unknown")],
)
def test_senior_title_does_not_replace_candidate_qualification_assessment(
    jobs_db, cv_text, expected_skill
):
    profile = build_candidate_profile(cv_text, ["SQL"])
    result = evaluate_job_ad(
        advertisement(
            position="Senior Data Engineer",
            required=[],
            requirements=[
                {"skill": "SQL", "required": True},
                {"skill": "SQL", "minimum_years": 5, "required": True},
            ],
        ),
        db_path=jobs_db, candidate_profile=profile, today=TODAY,
    )

    assert decision(result, "seniority")["status"] == "senior"
    assert result["continue_evaluation"] is False
    assert result["recommendation"] not in {"SØK", "VURDER"}
    assert [item["status"] for item in result["requirement_matches"]] == [
        expected_skill, "unknown",
    ]
    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["assessment_status"]["energy_match"]["status"] == "unknown"


def test_senior_title_does_not_negate_documented_candidate_skill(jobs_db):
    profile = build_candidate_profile("Arbeidserfaring med SQL.", ["SQL"])
    result = evaluate_job_ad(
        advertisement(
            position="Senior BI Developer",
            required=[],
            requirements=[{"skill": "SQL", "required": True}],
            commute_minutes=None,
        ),
        db_path=jobs_db, candidate_profile=profile, today=TODAY,
    )

    assert decision(result, "seniority")["status"] == "senior"
    assert result["mandatory_requirements"]["status"] == "matched"
    assert result["professional_evaluation"]["complete"] is True
    assert result["filter_decisions"]["commute"]["status"] == "unknown"
    assert result["recommendation"] is None


@pytest.mark.parametrize(
    "title",
    ["Senior utvikler", "Principal engineer", "Lead architect"],
)
def test_senior_specialist_roles_are_excluded(jobs_db, title):
    result = evaluate(
        jobs_db,
        position=title,
        required=["Stillingen krever minst åtte års senior erfaring."],
    )

    assert_exclusion(result, "seniority", "senior")


def test_strategic_management_responsibilities_are_excluded(jobs_db):
    result = evaluate(
        jobs_db,
        position="Avdelingsleder IT",
        required=["Strategisk lederansvar for avdelingen og personalet."],
    )

    assert_exclusion(result, "seniority", "senior")


def test_regular_developer_is_not_excluded(jobs_db):
    result = evaluate(
        jobs_db,
        required=["To års relevant erfaring er ønskelig."],
    )

    assert result.get("recommendation") in {"SØK", "VURDER"}
    assert decision(result, "seniority").get("status") != "senior"


def test_mixed_adviser_title_accepting_juniors_is_not_excluded(jobs_db):
    result = evaluate(
        jobs_db,
        position="Rådgiver/seniorrådgiver",
        required=["Ansettelse som rådgiver er mulig. Nyutdannede kan søke."],
    )

    assert result.get("recommendation") in {"SØK", "VURDER"}
    assert decision(result, "seniority").get("status") != "senior"


def test_senior_title_with_explicit_junior_entry_is_not_prioritized(jobs_db):
    result = evaluate(
        jobs_db,
        position="Senior utvikler",
        required=["Nyutdannede kan søke."],
    )

    assert_exclusion(result, "seniority", "senior")


def test_mixed_level_conflicting_requirements_need_review(jobs_db):
    result = evaluate(
        jobs_db,
        position="Rådgiver/seniorrådgiver",
        required=[
            "Nyutdannede kan søke.",
            "Stillingen krever minst åtte års erfaring.",
        ],
    )

    assert result.get("recommendation") not in {"SØK", "STYR UNNA"}
    assert decision(result, "seniority").get("status") == "unknown"
    assert not any(
        item["code"] == "seniority" for item in result["exclusion_reasons"]
    )


def test_optional_senior_experience_does_not_cause_exclusion(jobs_db):
    result = evaluate(
        jobs_db,
        position="Rådgiver",
        required=["Det er ønskelig med minst åtte års erfaring."],
    )

    assert result.get("recommendation") != "STYR UNNA"
    assert decision(result, "seniority").get("status") != "senior"


@pytest.mark.parametrize(
    ("title", "requirements", "expected"),
    [
        ("Junior utvikler", ["Nyutdannede kan søke."], "junior"),
        ("Utvikler", ["To års relevant erfaring er ønskelig."], "regular"),
        ("IT-rådgiver", [], "unknown"),
    ],
)
def test_seniority_distinguishes_junior_regular_and_unknown(
    jobs_db, title, requirements, expected
):
    result = evaluate(jobs_db, position=title, required=requirements)

    assert decision(result, "seniority").get("status") == expected


@pytest.mark.parametrize("location", ["Drammen", "Asker", "Oslo"])
def test_preferred_city_remains_eligible(jobs_db, location):
    result = evaluate(jobs_db, location=location)

    assert result.get("recommendation") in {"SØK", "VURDER"}
    assert decision(result, "geography").get("status") != "excluded"


@pytest.mark.parametrize(
    "location",
    ["Østfold", "Fredrikstad, Østfold", "Moss", "Fredrikstad, Viken", "1600 Fredrikstad"],
)
def test_ostfold_locations_are_excluded(jobs_db, location):
    result = evaluate(jobs_db, location=location)

    assert_exclusion(result, "geography", "excluded")


@pytest.mark.parametrize("location", ["Lier", "Kongsberg", "Horten", "Lillestrøm"])
def test_other_locations_with_verified_realistic_commute_remain_eligible(
    jobs_db, location
):
    result = evaluate(jobs_db, location=location, commute_minutes=55)

    assert result.get("recommendation") in {"SØK", "VURDER"}
    assert decision(result, "geography").get("status") != "excluded"


def test_unknown_commute_is_not_presented_as_verified(jobs_db):
    result = evaluate(jobs_db, location="Lillestrøm", commute_minutes=None)

    assert result["commute"] is None
    assert result.get("recommendation") not in {"SØK", "STYR UNNA"}
    assert decision(result, "commute").get("status") == "unknown"


def test_unfamiliar_location_with_unknown_commute_is_not_rejected(jobs_db):
    result = evaluate(jobs_db, location="Ukjent kommune", commute_minutes=None)

    assert result.get("recommendation") != "STYR UNNA"
    assert decision(result, "geography").get("status") == "unknown"
    assert decision(result, "commute").get("status") == "unknown"


def test_ambiguous_municipality_is_not_assumed_to_be_in_ostfold(jobs_db):
    result = evaluate(jobs_db, location="Våler", commute_minutes=None)

    assert decision(result, "geography").get("status") == "unknown"
    assert result.get("recommendation") != "STYR UNNA"


@pytest.mark.parametrize("location", ["Østfold / Oslo", "Østfold eller Oslo"])
def test_multiple_locations_including_ostfold_are_not_automatically_excluded(
    jobs_db, location
):
    result = evaluate(jobs_db, location=location, commute_minutes=None)

    assert decision(result, "geography").get("status") == "unknown"
    assert result.get("recommendation") != "STYR UNNA"


def test_unknown_seniority_is_not_invented_or_automatically_rejected(jobs_db):
    result = evaluate(jobs_db, position="IT-rådgiver", required=[])

    assert result.get("recommendation") not in {"SØK", "STYR UNNA"}
    assert decision(result, "seniority").get("status") == "unknown"


def test_expired_deadline_is_excluded(jobs_db):
    result = evaluate(jobs_db, deadline="2026-12-17")

    assert_exclusion(result, "deadline", "expired")


def test_future_deadline_remains_eligible(jobs_db):
    result = evaluate(jobs_db, deadline="2027-01-15")

    assert result.get("recommendation") in {"SØK", "VURDER"}
    assert decision(result, "deadline").get("status") != "expired"


def test_deadline_today_remains_eligible(jobs_db):
    result = evaluate(jobs_db, deadline="2026-12-18")

    assert result.get("recommendation") in {"SØK", "VURDER"}
    assert decision(result, "deadline").get("status") != "expired"


@pytest.mark.parametrize("deadline", [None, "ikke oppgitt"])
def test_unknown_deadline_is_not_treated_as_expired(jobs_db, deadline):
    result = evaluate(jobs_db, deadline=deadline)

    assert result.get("recommendation") != "STYR UNNA"
    assert decision(result, "deadline").get("status") == "unknown"


@pytest.mark.parametrize("deadline", ["snarest mulig", "Fortløpende"])
def test_rolling_application_remains_eligible(jobs_db, deadline):
    result = evaluate(jobs_db, deadline=deadline)

    assert result.get("recommendation") in {"SØK", "VURDER"}
    assert decision(result, "deadline").get("status") == "rolling"


@pytest.mark.parametrize(
    "deadline",
    ["Ikke fortløpende", "2026-12-17 (søknader behandles fortløpende)"],
)
def test_ambiguous_rolling_deadline_is_not_treated_as_open(jobs_db, deadline):
    result = evaluate(jobs_db, deadline=deadline)

    assert result.get("recommendation") != "SØK"
    assert decision(result, "deadline").get("status") != "rolling"


def test_approaching_deadline_is_distinguished(jobs_db):
    result = evaluate(jobs_db, deadline="2026-12-21")

    assert decision(result, "deadline").get("status") == "approaching"


@pytest.mark.parametrize("deadline", ["21.12.2026", "21. desember 2026"])
def test_norwegian_deadlines_are_parsed(deadline):
    assert calculate_deadline_priority({"deadline": deadline}, TODAY) == 5


def test_deadline_timestamp_uses_oslo_date():
    deadline = "2026-12-18T23:30:00Z"

    assert calculate_deadline_priority(
        {"deadline": deadline}, date(2026, 12, 19)
    ) == 5


def test_local_expired_timestamp_is_excluded(jobs_db):
    result = evaluate(jobs_db, deadline="2026-12-18T00:30:00+14:00")

    assert_exclusion(result, "deadline", "expired")


def test_combined_exclusions_are_each_explained(jobs_db):
    result = evaluate(
        jobs_db,
        position="Senior utvikler",
        required=["Stillingen krever minst åtte års senior erfaring."],
        location="Fredrikstad, Østfold",
        deadline="2026-12-17",
    )

    for category, expected in (
        ("seniority", "senior"),
        ("geography", "excluded"),
        ("deadline", "expired"),
    ):
        entry = decision(result, category)
        assert entry.get("status") == expected
        assert isinstance(entry.get("reason"), str) and entry["reason"].strip()
    assert result.get("recommendation") not in {"SØK", "VURDER"}


def test_hard_exclusion_applies_when_scores_are_supplied(jobs_db):
    ad = advertisement(location="Østfold")

    result = evaluate_job_ad(
        ad,
        db_path=jobs_db,
        candidate_profile=PROFILE,
        today=TODAY,
        scores={"requirements_match": 15, "energy_match": 15, "commute": 10},
    )

    assert_exclusion(result, "geography", "excluded")


def test_daily_workflow_does_not_recommend_combined_exclusions(jobs_db):
    snapshot = "\n".join(
        [
            "Stilling: Senior utvikler",
            "Arbeidsgiver: Synthetic Employer AS",
            "Sted: Fredrikstad, Østfold",
            "Søknadsfrist: 2026-12-17",
            "Kvalifikasjoner:",
            "- Erfaring med SQL",
            "- Stillingen krever åtte års senior erfaring og lederansvar.",
            "Arbeidsoppgaver:",
            "- Opplæring av brukere",
        ]
    )
    candidate = {"url": URL}

    class PageReader:
        async def read_page(self, url):
            return SimpleNamespace(title="Synthetic job", url=url, snapshot=snapshot)

    class CommuteProvider:
        def lookup(self, destination, today=None):
            return CommuteResult("ok", "synthetic journey", 30, 5, 0)

    result = asyncio.run(
        run_daily_job_workflow(
            today=TODAY,
            db_path=jobs_db,
            search_service=SimpleNamespace(),
            page_reader=PageReader(),
            candidate_profile=PROFILE,
            discover_candidates_func=lambda profile, **kwargs: [candidate],
            load_previous_jobs_func=lambda path: [],
            verify_action_queue_job_func=None,
            commute_provider=CommuteProvider(),
        )
    )

    assert not [
        item for item in result["recommendations"]
        if item["source"] == "new_candidate"
    ]
    assert result["registration_proposals"] == []


def test_existing_applied_job_keeps_history_match_and_job_id(jobs_db):
    with sqlite3.connect(jobs_db) as connection:
        connection.execute(
            """INSERT INTO Jobs
               (JobID, Position, CompanyName, Location, JobURL, Applied, Status)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (1000001, "Utvikler", "Synthetic Employer AS", "Drammen", URL, 1, "Søkt"),
        )
    before = jobs_db.read_bytes()

    result = evaluate(jobs_db)

    assert result["duplicate"] is True
    assert result["existing_job"]["job"]["JobID"] == 1000001
    assert result.get("recommendation") not in {"SØK", "VURDER"}
    assert jobs_db.read_bytes() == before
