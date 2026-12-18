import asyncio
import hashlib
import json
import sqlite3
from datetime import date
from urllib.parse import quote_plus

import pytest
import httpx

from src.arbeidsplassen_feed import ArbeidsplassenJobProvider
from src.job_agent import (
    MAX_DIRECT_FINN_REQUESTS,
    build_direct_finn_result_page_requests,
    build_job_search_queries,
    default_job_search_profile,
    run_daily_job_workflow,
)
from src.services.job_evaluation import evaluate_job_ad
from src.services.job_advertisement import structure_job_advertisement
from src.web_search import WebSearchResult


TODAY = date(2026, 12, 18)
PROFILE = {"skills": {"SQL": {"status": "documented"}}}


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
    return path


def feed_item(title, municipality, content, identifier="synthetic"):
    return {
        "id": identifier,
        "url": f"https://pam-stilling-feed.nav.no/api/v1/feedentry/{identifier}",
        "title": title,
        "content_text": content,
        "_feed_entry": {
            "uuid": identifier,
            "status": "ACTIVE",
            "title": title,
            "municipal": municipality,
        },
    }


def normalize(*items):
    diagnostics = {}
    candidates = ArbeidsplassenJobProvider().normalize_feed(
        {"items": list(items)},
        profile=default_job_search_profile(),
        diagnostics=diagnostics,
    )
    return candidates, diagnostics


@pytest.mark.parametrize(
    "term",
    ["dokumentforvalter", "dokumentasjonsforvalter", "masterdata"],
)
def test_daily_profile_generates_queries_for_target_roles(term):
    queries = build_job_search_queries(default_job_search_profile())

    assert any(term in query.casefold().replace(" ", "") for query in queries)


def test_fallback_profile_covers_product_data_and_master_data(tmp_path):
    profile = default_job_search_profile(tmp_path / "missing.toml")
    queries = build_job_search_queries(profile)
    normalized = [query.casefold().replace(" ", "") for query in queries]

    assert any("productdata" in query for query in normalized)
    assert any("masterdata" in query for query in normalized)


@pytest.mark.parametrize(
    ("title", "content"),
    [
        (
            "Dokumentforvalter",
            "Forvaltning av Elements Cloud, digitale dokumenter og systemforbedring.",
        ),
        (
            "Dokumentasjonsforvalter",
            "Systemmigrering, kvalitetssikring og støtte for digitale sakssystemer.",
        ),
    ],
)
def test_nav_retains_technical_document_management_titles(title, content):
    candidates, diagnostics = normalize(feed_item(title, "Oslo", content))

    assert [candidate["title"] for candidate in candidates] == [title]
    assert diagnostics["role_rejected"] == 0


@pytest.mark.parametrize("location", ["Lillestrøm", "Lillestrøm kommune", ""])
def test_nav_does_not_discard_eligible_or_unknown_locations(location):
    candidates, diagnostics = normalize(
        feed_item("Systemforvalter IT", location, "Teknisk systemforvaltning.")
    )

    assert len(candidates) == 1
    assert diagnostics["location_rejected"] == 0


def test_nav_does_not_prioritize_unrelated_traditional_archive_role():
    candidates, diagnostics = normalize(
        feed_item(
            "Arkivmedarbeider",
            "Oslo",
            "Sortering og pakking av fysiske papirarkiver.",
        )
    )

    assert candidates == []
    assert diagnostics["role_rejected"] == 1


def test_nav_excludes_explicit_ostfold_location():
    candidates, diagnostics = normalize(
        feed_item("Systemforvalter", "Fredrikstad, Østfold", "Systemdrift.")
    )

    assert candidates == []
    assert diagnostics["location_rejected"] == 1


def test_nav_keeps_unknown_commute_for_later_review(jobs_db):
    candidates, _ = normalize(
        feed_item("Systemforvalter", "Bergen", "Systemforvaltning.")
    )
    assert len(candidates) == 1

    result = evaluate_job_ad(
        {
            "position": "Systemforvalter",
            "company": "Syntetisk arbeidsgiver",
            "location": "Bergen",
            "deadline": "2026-12-22",
            "url": "https://www.finn.no/job/ad/999211008",
            "required": ["Nyutdannede kan søke."],
            "requirements": [{"skill": "SQL", "required": True}],
            "communication": ["Opplæring"],
        },
        jobs_db,
        candidate_profile=PROFILE,
        today=TODAY,
    )

    assert result["filter_decisions"]["commute"]["status"] == "unknown"
    assert result.get("recommendation") != "SØK"


@pytest.mark.parametrize(
    "title", ["Masterdataforvalter", "Produktdataforvalter", "Arkivsystemforvalter"]
)
def test_nav_retains_relevant_data_management_titles(title):
    candidates, _ = normalize(
        feed_item(title, "Drammen", "Forvaltning og kvalitetssikring av produktdata.")
    )

    assert [candidate["title"] for candidate in candidates] == [title]


def test_nav_matches_spaced_master_data_only_when_configured():
    item = feed_item("Master Data Specialist", "Drammen", "Datakvalitet.")
    provider = ArbeidsplassenJobProvider()

    assert provider.normalize_feed(
        {"items": [item]},
        profile={"preferred_roles": ["masterdata"], "preferred_locations": ["Drammen"]},
    )
    assert not provider.normalize_feed(
        {"items": [item]},
        profile={"preferred_roles": ["systemforvalter"], "preferred_locations": ["Drammen"]},
    )


def test_direct_finn_budget_covers_multiple_role_families_and_locations():
    roles = [
        "applikasjonsforvalter",
        "systemforvalter",
        "IT-rådgiver",
        "digitaliseringsrådgiver",
        "Power BI",
        "dataanalyse",
        "product data",
        "data engineer",
        "teknisk applikasjonsstøtte",
        "Microsoft 365",
        "Entra",
        "Azure",
        "masterdata",
        "dokumentforvalter",
    ]
    locations = ["Drammen", "Asker", "Oslo"]
    requests = build_direct_finn_result_page_requests(
        {"preferred_roles": roles, "preferred_locations": locations}
    )
    queries = [request["query"] for request in requests]

    assert len(requests) <= MAX_DIRECT_FINN_REQUESTS
    assert all(any(query.endswith(f" {place}") for query in queries) for place in locations)
    for role in ("systemforvalter", "data engineer", "masterdata", "dokumentforvalter"):
        assert any(f"{role} {place}" in queries for place in locations)


def test_direct_finn_handles_more_roles_than_request_budget():
    roles = [
        "systemforvalter",
        "data engineer",
        "masterdata",
        "dokumentforvalter",
        *[f"syntetisk rolle {index}" for index in range(25)],
    ]
    requests = build_direct_finn_result_page_requests(
        {"preferred_roles": roles, "preferred_locations": ["Drammen", "Asker", "Oslo"]}
    )
    queries = [request["query"] for request in requests]

    assert len(requests) <= MAX_DIRECT_FINN_REQUESTS
    assert all(
        any(query.endswith(f" {location}") for query in queries)
        for location in ("Drammen", "Asker", "Oslo")
    )


def test_direct_finn_limit_cannot_be_raised_through_helper():
    requests = build_direct_finn_result_page_requests(
        {
            "preferred_roles": [f"role{index}" for index in range(50)],
            "preferred_locations": ["Drammen", "Asker", "Oslo"],
        },
        max_requests=100,
    )

    assert len(requests) <= MAX_DIRECT_FINN_REQUESTS


def test_finn_budget_does_not_skip_roles_when_all_fit_with_fallback_reserve():
    profile = {
        "preferred_roles": [f"role{index}" for index in range(20)],
        "preferred_locations": ["Drammen", "Asker", "Oslo"],
    }

    requests = build_direct_finn_result_page_requests(profile, max_requests=20)
    queries = [request["query"] for request in requests]

    assert all(
        role in queries or any(query.startswith(role + " ") for query in queries)
        for role in profile["preferred_roles"]
    )


def test_workflow_bounds_finn_requests_including_result_page_fallbacks(monkeypatch):
    import src.job_agent as job_agent

    monkeypatch.setattr(
        job_agent,
        "default_job_search_profile",
        lambda: {
            "preferred_roles": [f"syntetisk rolle {index}" for index in range(14)],
            "preferred_locations": ["Drammen", "Asker", "Oslo"],
        },
    )
    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])

    class Search:
        def search(self, query):
            return [
                WebSearchResult(
                    title="Syntetisk resultatside",
                    url=f"https://www.finn.no/job/search?q={quote_plus(query)}",
                    content="",
                )
            ]

    read_pages = []

    async def read_finn(**kwargs):
        read_pages.append(kwargs["page_url"])
        return []

    asyncio.run(
        run_daily_job_workflow(
            today=TODAY,
            db_path=None,
            search_service=Search(),
            page_reader=object(),
            read_finn_result_page_candidates_func=read_finn,
            load_previous_jobs_func=lambda path: [],
            verify_action_queue_job_func=None,
        )
    )

    assert len(read_pages) <= MAX_DIRECT_FINN_REQUESTS
    assert any("%21duckduckgo" in page for page in read_pages)


def test_duplicate_fallback_page_does_not_consume_a_budget_slot(monkeypatch):
    import src.job_agent as job_agent

    profile = {
        "preferred_roles": [f"role{index}" for index in range(20)],
        "preferred_locations": ["Drammen", "Asker", "Oslo"],
    }
    monkeypatch.setattr(job_agent, "default_job_search_profile", lambda: profile)
    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])

    class Search:
        def search(self, query):
            return [WebSearchResult(
                title="Resultatside",
                url="https://finn.no/job/search?q=role0&utm_source=synthetic",
                content="",
            )]

    pages = []

    async def read_finn(**kwargs):
        pages.append(kwargs["page_url"])
        return []

    asyncio.run(
        run_daily_job_workflow(
            today=TODAY,
            db_path=None,
            search_service=Search(),
            page_reader=object(),
            read_finn_result_page_candidates_func=read_finn,
            load_previous_jobs_func=lambda path: [],
            verify_action_queue_job_func=None,
        )
    )

    assert len(pages) == MAX_DIRECT_FINN_REQUESTS
    assert not any("utm_source" in page for page in pages)


def test_missing_document_system_qualification_is_not_a_completed_match(jobs_db):
    ad = {
        "position": "Dokumentasjonsforvalter",
        "company": "Syntetisk arbeidsgiver",
        "location": "Oslo",
        "deadline": "2026-12-22",
        "url": "https://www.finn.no/job/ad/999211001",
        "description": "Migrering og brukerstøtte for digitale sakssystemer.",
        "required": ["Nyutdannede kan søke."],
        "requirements": [
            {"skill": "SQL", "required": True},
            {"skill": "Elements Cloud", "required": True},
        ],
        "communication": ["Brukerstøtte og opplæring"],
        "commute_minutes": 30,
    }

    result = evaluate_job_ad(ad, jobs_db, candidate_profile=PROFILE, today=TODAY)

    assert result.get("recommendation") != "SØK"
    assert result["professional_match"] is None
    assert any(
        item["skill"] == "Elements Cloud" and item["status"] == "unknown"
        for item in result["requirement_matches"]
    )


def test_archive_position_with_incidental_technical_keyword_is_not_highly_recommended(jobs_db):
    ad = {
        "position": "Arkivmedarbeider",
        "company": "Syntetisk arbeidsgiver",
        "location": "Oslo",
        "deadline": "2026-12-22",
        "url": "https://www.finn.no/job/ad/999211002",
        "description": (
            "Sortering, merking og fysisk lagring av papirarkiver. "
            "Arbeidsstedet bruker også SQL, men stillingen har ingen tekniske oppgaver."
        ),
        "required": ["Nyutdannede kan søke."],
        "requirements": [{"skill": "SQL", "required": False}],
        "communication": ["Informere besøkende"],
        "commute_minutes": 30,
    }

    result = evaluate_job_ad(ad, jobs_db, candidate_profile=PROFILE, today=TODAY)

    assert result.get("recommendation") != "SØK"
    assert result["professional_match"] is None
    assert result["professional_match_known"] is False
    assert result.get("job_score") is None


def test_optional_technical_qualification_alone_does_not_create_high_score(jobs_db):
    ad = {
        "position": "IT-rådgiver",
        "company": "Syntetisk arbeidsgiver",
        "location": "Oslo",
        "deadline": "2026-12-22",
        "url": "https://www.finn.no/job/ad/999211010",
        "required": ["Nyutdannede kan søke."],
        "requirements": [{"skill": "SQL", "required": False}],
        "communication": ["Opplæring"],
        "commute_minutes": 30,
    }

    result = evaluate_job_ad(ad, jobs_db, candidate_profile=PROFILE, today=TODAY)

    assert result.get("recommendation") != "SØK"
    assert result.get("job_score") is None


def test_unknown_mandatory_qualification_does_not_create_high_score(jobs_db):
    ad = {
        "position": "IT-rådgiver",
        "company": "Syntetisk arbeidsgiver",
        "location": "Oslo",
        "deadline": "2026-12-22",
        "url": "https://www.finn.no/job/ad/999211011",
        "required": ["Nyutdannede kan søke."],
        "requirements": [
            {"skill": "SQL", "required": True},
            {"skill": "Elements Cloud", "required": True},
        ],
        "communication": ["Opplæring"],
        "commute_minutes": 30,
    }

    result = evaluate_job_ad(ad, jobs_db, candidate_profile=PROFILE, today=TODAY)

    assert result.get("recommendation") != "SØK"
    assert result.get("job_score") is None
    assert result["professional_match_known"] is False


@pytest.mark.parametrize(
    "task",
    [
        "Sortere og lagre fysiske papirarkiver.",
        "Stillingen har ikke ansvar for systemadministrasjon.",
    ],
)
def test_archive_tasks_not_made_technical_by_a_mandatory_keyword(jobs_db, task):
    ad = {
        "position": "Arkivmedarbeider",
        "company": "Syntetisk arbeidsgiver",
        "location": "Oslo",
        "deadline": "2026-12-22",
        "url": "https://www.finn.no/job/ad/999211006",
        "required": ["Nyutdannede kan søke."],
        "requirements": [{"skill": "SQL", "required": True}],
        "work_tasks": [task],
        "communication": ["Informere besøkende"],
        "commute_minutes": 30,
    }

    result = evaluate_job_ad(ad, jobs_db, candidate_profile=PROFILE, today=TODAY)

    assert result.get("recommendation") != "SØK"
    assert result.get("job_score") is None
    assert "work_tasks" in result["professional_interest"]["missing_information"]


@pytest.mark.parametrize(
    "task",
    [
        "Forvalte Elements Cloud og forbedre digitale arbeidsprosesser.",
        "Administrere saksbehandlingssystemet.",
        "Systemadministrasjon av dokumentløsningen.",
    ],
)
def test_technical_document_management_tasks_remain_eligible(jobs_db, task):
    ad = {
        "position": "Dokumentforvalter",
        "company": "Syntetisk arbeidsgiver",
        "location": "Oslo",
        "deadline": "2026-12-22",
        "url": "https://www.finn.no/job/ad/999211007",
        "required": ["Nyutdannede kan søke."],
        "requirements": [{"skill": "SQL", "required": True}],
        "work_tasks": [task],
        "communication": ["Opplæring av brukere"],
        "commute_minutes": 30,
    }

    result = evaluate_job_ad(ad, jobs_db, candidate_profile=PROFILE, today=TODAY)

    assert result["recommendation"] == "SØK"


def test_structuring_retains_document_management_responsibilities():
    ad = structure_job_advertisement(
        "Stilling: Dokumentforvalter\n"
        "Arbeidsoppgaver:\n"
        "- Forvalte Elements Cloud og forbedre digitale arbeidsprosesser.\n"
        "Kvalifikasjoner:\n"
        "- Erfaring med SQL"
    )

    assert ad.get("work_tasks") == [
        "Forvalte Elements Cloud og forbedre digitale arbeidsprosesser."
    ]


def test_structuring_retains_html_document_system_responsibilities():
    posting = {
        "@type": "JobPosting",
        "title": "Dokumentforvalter",
        "description": (
            "<h2>Arbeidsoppgaver</h2><ul>"
            "<li>Administrere digitale dokument- og sakssystemer.</li>"
            "</ul><h2>Kvalifikasjoner</h2><ul>"
            "<li>Erfaring med SQL</li></ul>"
        ),
    }

    ad = structure_job_advertisement(
        '<script type="application/ld+json">' + json.dumps(posting) + "</script>"
    )

    assert ad.get("work_tasks") == [
        "Administrere digitale dokument- og sakssystemer."
    ]


def test_applied_synthetic_lindum_job_keeps_history_id(jobs_db, monkeypatch):
    import src.job_agent as job_agent

    url = "https://www.finn.no/job/ad/999211003"
    with sqlite3.connect(jobs_db) as connection:
        connection.execute(
            """INSERT INTO jobs
               (JobID, Position, CompanyName, Location, JobURL, Applied, Status)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (105, "Systemforvalter IT", "Lindum AS", "Drammen", url, 1, "Søkt"),
        )
    before = hashlib.sha256(jobs_db.read_bytes()).digest()
    ad = {
        "position": "Systemforvalter IT",
        "company": "Lindum",
        "location": "Drammen",
        "deadline": "2026-12-22",
        "url": url,
        "requirements": [{"skill": "SQL", "required": True}],
    }

    result = evaluate_job_ad(ad, jobs_db, candidate_profile=PROFILE, today=TODAY)

    assert result["duplicate"] is True
    assert result["existing_job"]["job"]["JobID"] == 105
    assert result["existing_job"]["job"]["Status"] == "Søkt"
    assert result.get("recommendation") not in {"SØK", "VURDER"}

    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])

    async def evaluate(candidate, **kwargs):
        evaluation = evaluate_job_ad(
            ad, jobs_db, candidate_profile=PROFILE, today=TODAY
        )
        evaluation["verified"] = True
        return evaluation

    workflow = asyncio.run(
        run_daily_job_workflow(
            today=TODAY,
            db_path=jobs_db,
            search_service=object(),
            page_reader=object(),
            candidate_profile=PROFILE,
            discover_candidates_func=lambda profile, **kwargs: [{"url": url}],
            evaluate_candidate_func=evaluate,
            load_previous_jobs_func=lambda path: [],
            verify_action_queue_job_func=None,
        )
    )

    assert workflow["recommendations"] == []
    assert workflow["registration_proposals"] == []
    match = workflow["evaluated_candidates"][0]["evaluation"]["existing_job"]["job"]
    assert match["JobID"] == 105 and match["Status"] == "Søkt"
    assert hashlib.sha256(jobs_db.read_bytes()).digest() == before


@pytest.mark.parametrize(
    ("variant", "expected_count"),
    [
        ("https://www.finn.no/job/ad/999211004?utm_source=synthetic", 1),
        ("https://www.finn.no/job/ad/999211004#details", 1),
        ("https://finn.no/job/ad/999211004", 1),
        ("https://www.finn.no/job/ad/999211004?job_id=different", 2),
    ],
)
def test_discovery_deduplicates_finn_variants_across_web_and_direct_sources(
    monkeypatch, variant, expected_count
):
    import src.job_agent as job_agent

    canonical = "https://www.finn.no/job/ad/999211004"
    monkeypatch.setattr(
        job_agent,
        "default_job_search_profile",
        lambda: {"preferred_roles": ["systemforvalter"], "preferred_locations": ["Oslo"]},
    )
    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])

    class Search:
        def search(self, query):
            return [
                WebSearchResult(
                    title="Syntetisk systemforvalter",
                    url=variant,
                    content="Systemforvaltning",
                )
            ]

    async def read_finn(**kwargs):
        return [{"source": "finn_result_page", "url": canonical}]

    async def evaluate(candidate, **kwargs):
        return {"verified": False}

    result = asyncio.run(
        run_daily_job_workflow(
            today=TODAY,
            db_path=None,
            search_service=Search(),
            page_reader=object(),
            evaluate_candidate_func=evaluate,
            read_finn_result_page_candidates_func=read_finn,
            load_previous_jobs_func=lambda path: [],
            verify_action_queue_job_func=None,
        )
    )

    assert len(result["new_candidates"]) == expected_count
    assert len(result["evaluated_candidates"]) == expected_count


@pytest.mark.parametrize("error", [RuntimeError, httpx.RemoteProtocolError])
def test_searxng_failure_is_reported_even_if_other_sources_succeed(monkeypatch, error):
    import src.job_agent as job_agent

    monkeypatch.setattr(
        job_agent,
        "default_job_search_profile",
        lambda: {"preferred_roles": ["systemforvalter"], "preferred_locations": ["Oslo"]},
    )
    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])

    class Search:
        def __init__(self):
            self.calls = 0

        def search(self, query):
            self.calls += 1
            if self.calls == 1:
                raise error("synthetic-secret")
            return []

    async def read_finn(**kwargs):
        return [{"source": "finn_result_page", "url": "https://www.finn.no/job/ad/999211005"}]

    async def evaluate(candidate, **kwargs):
        return {"verified": False}

    result = asyncio.run(
        run_daily_job_workflow(
            today=TODAY,
            db_path=None,
            search_service=Search(),
            page_reader=object(),
            evaluate_candidate_func=evaluate,
            read_finn_result_page_candidates_func=read_finn,
            load_previous_jobs_func=lambda path: [],
            verify_action_queue_job_func=None,
        )
    )

    assert len(result["new_candidates"]) == 1
    assert any("searx" in error.casefold() for error in result["discovery_errors"])
    assert result["discovery_diagnostics"]["web"]["errors"]
    assert "synthetic-secret" not in " ".join(result["discovery_errors"])


@pytest.mark.parametrize("error", [RuntimeError, ValueError])
def test_nav_provider_failure_is_reported_and_does_not_stop_finn(monkeypatch, error):
    import src.job_agent as job_agent

    monkeypatch.setattr(
        job_agent,
        "default_job_search_profile",
        lambda: {"preferred_roles": ["systemforvalter"], "preferred_locations": ["Oslo"]},
    )
    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])

    class Provider:
        def fetch_feed(self, **kwargs):
            raise error("synthetic-secret")

    class Search:
        def search(self, query):
            return []

    async def read_finn(**kwargs):
        return []

    result = asyncio.run(
        run_daily_job_workflow(
            today=TODAY,
            db_path=None,
            search_service=Search(),
            page_reader=object(),
            arbeidsplassen_provider=Provider(),
            read_finn_result_page_candidates_func=read_finn,
            load_previous_jobs_func=lambda path: [],
            verify_action_queue_job_func=None,
        )
    )

    assert f"arbeidsplassen: {error.__name__}" in result["discovery_errors"]
    assert result["discovery_diagnostics"]["web"]["search_results"] == 0
    assert "errors" not in result["discovery_diagnostics"]["web"]
    assert "synthetic-secret" not in " ".join(result["discovery_errors"])


def test_nav_advertisement_failure_is_reported_without_stopping_other_candidates(
    monkeypatch,
):
    import src.job_agent as job_agent

    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])
    candidates = [
        {"source": "arbeidsplassen", "url": "https://pam-stilling-feed.nav.no/api/v1/feedentry/1"},
        {"source": "web", "url": "https://www.finn.no/job/ad/999211009"},
    ]

    class Provider:
        def fetch_job_ad(self, candidate):
            raise OSError("synthetic-secret")

    async def evaluate(candidate, **kwargs):
        return {"verified": False}

    result = asyncio.run(
        run_daily_job_workflow(
            today=TODAY,
            db_path=None,
            search_service=object(),
            page_reader=object(),
            arbeidsplassen_provider=Provider(),
            discover_candidates_func=lambda profile, **kwargs: candidates,
            evaluate_candidate_func=evaluate,
            load_previous_jobs_func=lambda path: [],
            verify_action_queue_job_func=None,
        )
    )

    assert "arbeidsplassen_ad: OSError" in result["discovery_errors"]
    assert "synthetic-secret" not in " ".join(result["discovery_errors"])
    assert result["evaluated_candidates"][0]["candidate"] == candidates[1]


@pytest.mark.parametrize(
    ("title", "location", "description"),
    [
        (
            "Dokumentforvalter",
            "Lillestrøm",
            "Elements Cloud, digital dokumentforvaltning og prosessforbedring.",
        ),
        (
            "Dokumentasjonsforvalter",
            "Oslo",
            "Migrering av sakssystemer, digitale arbeidsprosesser og brukerstøtte.",
        ),
    ],
)
def test_document_candidate_survives_nav_discovery_and_is_evaluated(
    jobs_db, monkeypatch, title, location, description
):
    import src.job_agent as job_agent

    item = feed_item(title, location, description)
    before = hashlib.sha256(jobs_db.read_bytes()).digest()
    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])

    class Provider(ArbeidsplassenJobProvider):
        def fetch_feed(self, *, profile, diagnostics=None):
            return self.normalize_feed({"items": [item]}, profile, diagnostics)

        def fetch_job_ad(self, candidate):
            return {
                "position": title,
                "company": "Syntetisk arbeidsgiver",
                "location": location,
                "deadline": "2026-12-22",
                "url": "https://arbeidsplassen.nav.no/stillinger/stilling/synthetic",
                "description": description,
                "required": ["Nyutdannede kan søke."],
                "requirements": [
                    {"skill": "SQL", "required": True},
                    {"skill": "Elements Cloud", "required": True},
                ],
            }

    class EmptySearch:
        def search(self, query):
            return []

    async def read_finn(**kwargs):
        return []

    result = asyncio.run(
        run_daily_job_workflow(
            today=TODAY,
            db_path=jobs_db,
            search_service=EmptySearch(),
            page_reader=object(),
            arbeidsplassen_provider=Provider(),
            candidate_profile=PROFILE,
            read_finn_result_page_candidates_func=read_finn,
            load_previous_jobs_func=lambda path: [],
            verify_action_queue_job_func=None,
        )
    )

    assert len(result["evaluated_candidates"]) == 1
    evaluation = result["evaluated_candidates"][0]["evaluation"]
    assert evaluation["verified"] is True
    assert evaluation.get("recommendation") != "SØK"
    assert any(item["status"] == "unknown" for item in evaluation["requirement_matches"])
    assert result["registration_proposals"] == []
    assert hashlib.sha256(jobs_db.read_bytes()).digest() == before
