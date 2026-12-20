import asyncio
import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import date
from types import SimpleNamespace

import pytest

from src.services.candidate_profile import build_candidate_profile
from src.services.job_advertisement import structure_job_advertisement
from src.services.job_evaluation import evaluate_job_ad
from src.job_agent import evaluate_arbeidsplassen_candidate, evaluate_job_candidate, structure_job_page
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
def nav_list_description():
    return (
        "<h2>Arbeidsoppgaver</h2><br />Dine viktigste arbeidsoppgaver:"
        "<ul><li>Utvikle og forvalte datapipelines</li></ul>"
        "<h2>Kvalifikasjoner</h2><br />Vi søker deg som har:<ul>"
        "<li>minimum tre års relevant arbeidserfaring</li>"
        "<li>erfaring med datapipelines og teknologi, som for eksempel Python og SQL</li>"
        "</ul><br />Det vil være positivt om du har erfaring med eller kjennskap "
        "til ett eller flere av følgende områder:<ul>"
        "<li>Erfaring med Kubernetes</li></ul>"
        "<h2>Vi tilbyr</h2><ul><li>Opplæring i Java</li></ul>"
    )


@pytest.fixture
def finn_list_snapshot():
    description = (
        "<h3>Hva skal du lære og jobbe med?</h3>"
        "<p><strong>Analyse</strong></p>"
        "<ul><li>Undersøke sikkerhetshendelser</li></ul>"
        "<p><strong>Slik blir du fulgt opp</strong></p><p>Du får opplæring.</p>"
        "<h3>Hvem ser vi etter?</h3><p>Vi ser etter deg som:</p>"
        "<ul><li>Har grunnleggende kjennskap til nettverk og Linux.</li>"
        "<li>Har relevant utdanning.</li></ul>"
        "<p><strong>Det er en fordel om du også har:</strong></p>"
        "<ul><li>Kjennskap til sikkerhetsverktøy.</li></ul>"
        "<h3>Vi tilbyr</h3><ul><li>Opplæring i Java</li></ul>"
    )
    return (
        '<script type="application/ld+json">'
        + json.dumps(
            {"@type": "JobPosting", "title": "Rolle", "description": description},
            ensure_ascii=False,
        )
        + "</script>"
    )


def test_nav_list_sections_extract_tasks_and_classify_qualifications(nav_list_description):
    result = structure_job_advertisement(nav_list_description)

    assert result["work_tasks"] == ["Utvikle og forvalte datapipelines"]
    assert "minimum tre års relevant arbeidserfaring" in result["required"]
    assert "minimum tre års relevant arbeidserfaring" in result["unparsed_required"]
    assert any("erfaring med datapipelines" in item for item in result["required"])
    assert result["preferred"] == ["Erfaring med Kubernetes"]
    assert {"skill": "Python", "required": False} in result["requirements"]
    assert {"skill": "SQL", "required": False} in result["requirements"]
    assert not any(item["skill"] == "Java" for item in result["requirements"])


def test_nested_nav_list_inherits_optional_context_but_keeps_explicit_mandatory():
    result = structure_job_advertisement(
        "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p><ul>"
        "<li>Kjennskap til SQL</li><li>Det er ønskelig med:<ul>"
        "<li>Azure</li><li>Du må kunne sikkerhetsklareres</li>"
        "</ul></li></ul>",
        nav_fragment=True,
    )

    assert "Azure" in result["preferred"]
    assert "Azure" not in result["required"]
    assert "Du må kunne sikkerhetsklareres" in result["required"]
    assert "Du må kunne sikkerhetsklareres" in result["unparsed_required"]


def test_optional_nested_item_does_not_make_parent_requirement_optional():
    result = structure_job_advertisement(
        "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p><ul>"
        "<li>Kjennskap til SQL<ul><li>Azure er en fordel</li></ul></li>"
        "</ul>",
        nav_fragment=True,
    )

    assert {"skill": "SQL", "required": True} in result["requirements"]
    assert "Azure er en fordel" in result["preferred"]


def test_optional_nested_item_does_not_become_required_by_parent():
    result = structure_job_advertisement(
        "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p><ul>"
        "<li>Du må ha kjennskap til SQL<ul>"
        "<li>Azure er en fordel</li></ul></li></ul>",
        nav_fragment=True,
    )

    assert "Du må ha kjennskap til SQL" in result["required"]
    assert not any(
        item["skill"] == "Azure" and item["required"]
        for item in result["requirements"]
    )
    assert not any("Azure" in item for item in result["required"])
    assert "Azure er en fordel" in result["preferred"]


@pytest.mark.parametrize("heading_in_list", [True, False])
def test_nav_heading_can_itself_contain_a_mandatory_requirement(heading_in_list):
    qualifications = (
        "<ul><li><h3>Du må kunne sikkerhetsklareres</h3></li>"
        "<li>Kjennskap til SQL</li></ul>"
        if heading_in_list else
        "<h3>Du må kunne sikkerhetsklareres</h3><ul><li>Kjennskap til SQL</li></ul>"
    )
    result = structure_job_advertisement(
        "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p>"
        + qualifications,
        nav_fragment=True,
    )

    assert "Du må kunne sikkerhetsklareres" in result["unparsed_required"]
    assert {"skill": "SQL", "required": True} in result["requirements"]


def test_nav_sibling_subheadings_between_lists_set_separate_contexts():
    result = structure_job_advertisement(
        "<h2>Ønskelige kvalifikasjoner</h2><ul><li>Azure</li></ul>"
        "<h3>Minimumskrav</h3><ul><li>Sikkerhetsklarering</li></ul>"
        "<h3>Det er ønskelig med</h3><ul><li>Python</li></ul>",
        nav_fragment=True,
    )

    assert "Azure" in result["preferred"]
    assert "Python" in result["preferred"]
    assert "Sikkerhetsklarering" in result["required"]
    assert "Sikkerhetsklarering" in result["unparsed_required"]


def test_incomplete_nav_qualification_heading_is_unresolved():
    result = structure_job_advertisement(
        "<h2>Kvalifikasjoner", nav_fragment=True,
    )

    assert any("Ufullstendig HTML" in item for item in result["unparsed_required"])


@pytest.mark.parametrize("heading", ["Ønskelig", "Ønskelige kvalifikasjoner"])
def test_nav_optional_heading_inside_item_sets_context_without_becoming_a_requirement(heading):
    result = structure_job_advertisement(
        "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p><ul>"
        f"<li>Kjennskap til SQL<h3>{heading}</h3>Azure"
        "<ul><li>Python</li><li>Du må kunne sikkerhetsklareres</li></ul>"
        "</li></ul>",
        nav_fragment=True,
    )

    assert {"skill": "SQL", "required": True} in result["requirements"]
    assert heading not in result["required"]
    assert "Azure" in result["preferred"]
    assert "Python" in result["preferred"]
    assert not any("Azure" in item or "Python" in item for item in result["required"])
    assert "Du må kunne sikkerhetsklareres" in result["unparsed_required"]


@pytest.mark.parametrize("heading", ["Krav", "Obligatoriske kvalifikasjoner", "Påkrevd"])
def test_nav_mandatory_heading_inside_optional_item_sets_context(heading):
    result = structure_job_advertisement(
        "<h2>Ønskelige kvalifikasjoner</h2><ul>"
        f"<li>Azure<h3>{heading}</h3>"
        "<ul><li>Sikkerhetsklarering</li></ul></li></ul>",
        nav_fragment=True,
    )

    assert "Azure" in result["preferred"]
    assert heading not in result["required"]
    assert "Sikkerhetsklarering" in result["unparsed_required"]
    assert not any("Sikkerhetsklarering" in item for item in result["preferred"])


def test_nearest_nav_heading_controls_context_without_affecting_siblings():
    result = structure_job_advertisement(
        "<h2>Ønskelige kvalifikasjoner</h2><ul><li>Azure"
        "<h3>Minimumskrav</h3><ul><li>Sikkerhetsklarering</li></ul>"
        "<h3>Det er ønskelig med</h3><ul><li>Python</li></ul></li>"
        "<li>Kubernetes</li></ul>",
        nav_fragment=True,
    )

    assert "Sikkerhetsklarering" in result["required"]
    assert "Sikkerhetsklarering" in result["unparsed_required"]
    assert all(item in result["preferred"] for item in ("Azure", "Python", "Kubernetes"))
    assert not any(
        item in requirement
        for item in ("Azure", "Python", "Kubernetes")
        for requirement in result["required"]
    )


@pytest.mark.parametrize(
    ("items", "mandatory", "optional"),
    [
        ("<li>Azure er en fordel</li><li>Sikkerhetsklarering</li>",
         "Sikkerhetsklarering", "Azure er en fordel"),
        ("<li>Det er ønskelig med:<ul><li>Azure</li>"
         "<li>Du må kunne sikkerhetsklareres</li></ul></li>",
         "Du må kunne sikkerhetsklareres", "Azure"),
        ("<li>Kjennskap til SQL<ul><li>Azure er en fordel</li></ul>"
         "<ul><li>Sikkerhetsklarering</li></ul></li>",
         "Sikkerhetsklarering", "Azure er en fordel"),
        ("<li>Kjennskap til SQL<ul><li>Azure er ønskelig</li></ul>"
         "<ul><li>Kjennskap til SQL<ul><li>Sikkerhetsklarering</li>"
         "</ul></li></ul></li>",
         "Sikkerhetsklarering", "Azure er ønskelig"),
        ("<li>Kjennskap til SQL<ul><li>Azure er en fordel</li>"
         "<li>Sikkerhetsklarering</li></ul></li>",
         "Sikkerhetsklarering", "Azure er en fordel"),
        ("<li><h3>Ønskelig</h3>Azure</li><li>Sikkerhetsklarering</li>",
         "Sikkerhetsklarering", "Azure"),
    ],
)
def test_nav_qualification_context_is_scoped_to_its_list_item(items, mandatory, optional):
    result = structure_job_advertisement(
        "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p>"
        f"<ul>{items}</ul>",
        nav_fragment=True,
    )

    assert mandatory in result["required"]
    assert not any(mandatory in item for item in result["preferred"])
    assert optional in result["preferred"]
    assert not any(optional in item for item in result["required"])


def test_nav_negated_examples_do_not_create_skill_requirements(nav_list_description):
    result = structure_job_advertisement(
        nav_list_description.replace(
            "erfaring med datapipelines og teknologi, som for eksempel Python og SQL",
            "erfaring med datapipelines, for eksempel ikke Python eller SQL",
        )
    )

    assert not any(item["skill"] in {"SQL", "Python"} for item in result["requirements"])


def test_finn_list_sections_extract_tasks_and_qualifications(finn_list_snapshot):
    result = structure_job_advertisement(finn_list_snapshot)

    assert result["work_tasks"] == ["Undersøke sikkerhetshendelser"]
    assert result["required"] == [
        "Har grunnleggende kjennskap til nettverk og Linux.",
        "Har relevant utdanning.",
    ]
    assert result["preferred"] == ["Kjennskap til sikkerhetsverktøy."]
    assert set(result["unparsed_required"]) == set(result["required"])
    assert not any("Java" in str(item) for item in result["requirements"])


def test_finn_list_sections_do_not_invent_optional_or_missing_requirements(
    finn_list_snapshot,
):
    result = structure_job_advertisement(
        finn_list_snapshot.replace(
            "<ul><li>Kjennskap til sikkerhetsverktøy.</li></ul>", "<ul></ul>"
        )
    )

    assert result["preferred"] == []
    assert len(result["required"]) == 2
    assert not any("sikkerhetsverktøy" in str(item) for item in result["requirements"])


def test_finn_conditional_clearance_remains_unknown(finn_list_snapshot):
    result = structure_job_advertisement(
        finn_list_snapshot.replace(
            "<h3>Vi tilbyr</h3>",
            "<h3>Vi tilbyr</h3><p>Stillingen kan kreve sikkerhetsklarering. "
            "Du må derfor være innstilt på å kunne klareres.</p>",
        )
    )

    assert any("sikkerhetsklarering" in item for item in result["unparsed_required"])


def test_nav_mandatory_intro_after_preferred_does_not_hide_requirements(nav_list_description):
    result = structure_job_advertisement(
        nav_list_description.replace(
            "<h2>Vi tilbyr</h2>",
            "<p>Du må ha:</p><ul><li>Erfaring med Java</li></ul><h2>Vi tilbyr</h2>",
        )
    )

    assert "Erfaring med Java" in result["required"]
    assert "Erfaring med Java" not in result["preferred"]
    assert "Erfaring med Java" in result["unparsed_required"]


def test_last_explicit_qualification_marker_takes_precedence(finn_list_snapshot):
    result = structure_job_advertisement(
        finn_list_snapshot.replace(
            "Vi ser etter deg som:", "Det er en fordel, men du må:"
        )
    )

    assert "Har relevant utdanning." in result["required"]
    assert "Har relevant utdanning." not in result["preferred"]


def test_unmarked_list_after_preferred_stays_unresolved(nav_list_description):
    result = structure_job_advertisement(
        nav_list_description.replace(
            "<h2>Vi tilbyr</h2>",
            "<ul><li>Relevant erfaring med IT</li></ul><h2>Vi tilbyr</h2>",
        )
    )

    assert "Relevant erfaring med IT" not in result["preferred"]
    assert "Relevant erfaring med IT" in result["unparsed_required"]


def test_nav_list_description_reaches_evaluation(nav_list_description, tmp_path):
    db_path = tmp_path / "jobs.db"
    with sqlite3.connect(db_path) as db:
        db.execute(
            "CREATE TABLE jobs (JobID INTEGER PRIMARY KEY, Position TEXT, "
            "CompanyName TEXT, Location TEXT, Deadline TEXT, JobURL TEXT, "
            "Applied INTEGER, Status TEXT, DateApplied TEXT, Notes TEXT, Priority TEXT)"
        )

    class Provider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Dataingeniør", "company": "Eksempel AS",
                "url": candidate["url"], "description": nav_list_description,
            }

    profile = build_candidate_profile("Skills: SQL", ["SQL", "Python"])
    result = asyncio.run(evaluate_arbeidsplassen_candidate(
        {"url": "https://arbeidsplassen.nav.no/stillinger/stilling/example"},
        arbeidsplassen_provider=Provider(), db_path=db_path, candidate_profile=profile,
        today=date(2026, 12, 19),
    ))
    matches = {item["skill"]: item for item in result["requirement_matches"]}

    assert matches["SQL"]["status"] == "matched"
    assert matches["SQL"]["required"] is False
    assert matches["minimum tre års relevant arbeidserfaring"]["status"] == "unknown"
    assert result["professional_match"] is None
    assert result["recommendation"] != "SØK"


def test_partial_skill_evidence_does_not_override_unknown_mandatory_requirements(tmp_path):
    db_path = tmp_path / "jobs.db"
    with sqlite3.connect(db_path) as db:
        db.execute(
            "CREATE TABLE jobs (JobID INTEGER PRIMARY KEY, Position TEXT, "
            "CompanyName TEXT, Location TEXT, Deadline TEXT, JobURL TEXT, "
            "Applied INTEGER, Status TEXT, DateApplied TEXT, Notes TEXT, Priority TEXT)"
        )
    ad = {
        "position": "Systemforvalter", "company": "Eksempel AS",
        "url": "https://www.finn.no/job/ad/1",
        "requirements": [
            {"skill": "SQL", "required": True},
            {"skill": "Windows Server", "required": True},
            {"skill": "systemdrift", "minimum_years": 3, "required": True},
        ],
        "unparsed_required": ["Må kunne sikkerhetsklareres"],
    }
    profile = build_candidate_profile("Skills: SQL", ["SQL", "Windows Server", "systemdrift"])
    result = evaluate_job_ad(ad, db_path, profile, today=date(2026, 12, 19))
    matches = {item["skill"]: item["status"] for item in result["requirement_matches"]}

    assert matches["SQL"] == "matched"
    assert matches["Windows Server"] == "unknown"
    assert matches["systemdrift"] == "unknown"
    assert matches["Må kunne sikkerhetsklareres"] == "unknown"
    assert result["professional_match"] is None
    assert result["professional_evaluation"]["complete"] is False
    assert result["recommendation"] != "SØK"


@pytest.fixture
def experience_evaluation_db(tmp_path):
    db_path = tmp_path / "jobs.db"
    with sqlite3.connect(db_path) as db:
        db.execute(
            "CREATE TABLE jobs (JobID INTEGER PRIMARY KEY, Position TEXT, "
            "CompanyName TEXT, Location TEXT, Deadline TEXT, JobURL TEXT, "
            "Applied INTEGER, Status TEXT, DateApplied TEXT, Notes TEXT, Priority TEXT)"
        )
    return db_path


def _mixed_qualification_ad(source, intro, items):
    item_html = "".join(f"<li>{item}</li>" for item in items)
    if source == "nav":
        text = f"<h2>Kvalifikasjoner</h2><p>{intro}</p><ul>{item_html}</ul>"
    elif source == "nav_plain":
        text = f"Kvalifikasjoner:\n{intro}\n" + "\n".join(f"- {item}" for item in items)
    elif source == "finn_snapshot":
        text = f'heading\ntext "Kvalifikasjoner"\ntext "{intro}"\nunordered_list\n' + "\n".join(
            f'list_item\ntext "{item}"' for item in items
        )
    else:
        heading = {
            "finn_list": "<h3>Hvem ser vi etter?</h3>",
            "finn_heading": "<h3>Kvalifikasjoner</h3>",
            "finn_bold": "<p><strong>Faglige kvalifikasjoner</strong></p>",
        }[source]
        description = f"{heading}<p>{intro}</p><ul>{item_html}</ul>"
        text = (
            '<script type="application/ld+json">'
            + json.dumps({"@type": "JobPosting", "description": description}, ensure_ascii=False)
            + "</script>"
        )
    ad = structure_job_advertisement(text)
    ad.update(
        position="Systemforvalter", company="Eksempel AS",
        url="https://www.finn.no/job/ad/1",
    )
    return ad


@pytest.mark.parametrize(
    "source", ["nav", "nav_plain", "finn_list", "finn_heading", "finn_bold", "finn_snapshot"]
)
@pytest.mark.parametrize(
    "item",
    [
        "Python er et krav",
        "Python er et absolutt krav",
        "Python er obligatorisk",
        "Det er et krav med Python",
        "Krav til Python",
        "Du skal beherske Python",
        "Søkeren skal ha erfaring med Python",
        "Søkeren skal ikke bare ha erfaring med Python",
        "Ingen krav om SQL og søkeren skal ha erfaring med Python",
        "Ingen krav om SQL, og Python er et krav",
    ],
)
def test_consolidated_mandatory_wording_overrides_preferred(source, item):
    ad = _mixed_qualification_ad(source, "Ønskelige kvalifikasjoner", [item])

    assert item in ad["required"]
    assert item in ad.get("unparsed_required", [])
    assert item not in ad["preferred"]
    assert not any(entry["skill"] == "SQL" and entry["required"] for entry in ad["requirements"])


@pytest.mark.parametrize(
    "source", ["nav", "nav_plain", "finn_list", "finn_heading", "finn_bold", "finn_snapshot"]
)
@pytest.mark.parametrize(
    "item", [
        "Python er ikke obligatorisk",
        "Python er ikke et absolutt krav",
        "Søkeren skal ikke ha erfaring med Python",
    ]
)
def test_consolidated_negated_wording_is_not_mandatory(source, item):
    ad = _mixed_qualification_ad(source, "Vi søker deg som har", [item])

    assert item not in ad["required"]
    assert item not in ad.get("unparsed_required", [])
    assert not any(entry["required"] for entry in ad["requirements"])


@pytest.mark.parametrize("source", ["nav", "finn"])
@pytest.mark.parametrize(
    ("statement", "mandatory"),
    [
        ("Sikkerhetsklarering kreves.", True),
        ("Stillingen forutsetter sikkerhetsklarering.", True),
        ("Du må kunne bli sikkerhetsklarert.", True),
        ("Stillingen kan kreve sikkerhetsklarering.", False),
        ("Det kan bli krav om sikkerhetsklarering.", False),
        ("Sikkerhetsklarering kan kreves.", False),
        ("Sikkerhetsklarering kan være påkrevd.", False),
    ],
)
def test_consolidated_clearance_outside_qualification_section(source, statement, mandatory):
    ad = _ad_with_clearance(source, statement.rstrip("."))

    assert statement in ad.get("unparsed_required", [])
    assert (statement in ad["required"]) is mandatory


def test_future_clearance_in_finn_posting_is_separate_and_remains_unknown():
    first = (
        "Stillingen kan på et senere tidspunkt bli underlagt krav om "
        "sikkerhetsklarering etter sikkerhetsloven."
    )
    second = "Du må derfor være innstilt på å kunne klareres."
    ad = _ad_with_clearance(
        "finn",
        first[:-1] + ". " + second[:-1],
    )

    conditional_sources = {
        item["source_text"] for item in ad["conditional_requirements"]
    }

    assert {first, second} <= conditional_sources
    assert not any(
        first in item or second in item
        for item in ad.get("unparsed_required", [])
    )
    assert not any(
        first in item or second in item
        for item in ad["required"]
    )


@pytest.mark.parametrize("source", ["nav", "finn"])
@pytest.mark.parametrize(
    "statement", [
        "Sikkerhetsklarering kreves ikke.",
        "Sikkerhetsklarering er ikke et krav.",
        "Du må ikke kunne bli sikkerhetsklarert.",
        "Det kan ikke bli krav om sikkerhetsklarering.",
        "Stillingen skal ikke på et senere tidspunkt bli underlagt krav om sikkerhetsklarering.",
    ]
)
def test_consolidated_negated_clearance_is_not_mandatory(source, statement):
    ad = _ad_with_clearance(source, statement.rstrip("."))

    assert statement not in ad["required"]
    assert statement not in ad.get("unparsed_required", [])


@pytest.mark.parametrize("source", ["nav", "finn", "finn-repeated", "finn-bold"])
def test_consolidated_multiple_qualification_sections_are_combined(source):
    first = "<ul><li>Kjennskap til SQL</li></ul>"
    second = "<ul><li>Du må beherske Python</li><li>Kjennskap til SQL</li></ul>"
    if source == "nav":
        text = (
            "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p>" + first
            + "<h2>Kvalifikasjoner</h2><p>Du må ha:</p>" + second
        )
    else:
        second_heading = {
            "finn": "<h3>Hvem ser vi etter?</h3><p>Vi ser etter deg som:</p>",
            "finn-repeated": "<h3>Kvalifikasjoner</h3>",
            "finn-bold": "<p><strong>Faglige kvalifikasjoner</strong></p>",
        }[source]
        description = "<h3>Kvalifikasjoner</h3>" + first + second_heading + second
        text = (
            '<script type="application/ld+json">'
            + json.dumps({"@type": "JobPosting", "description": description}, ensure_ascii=False)
            + "</script>"
        )

    ad = structure_job_advertisement(text)

    assert ad["required"].count("Kjennskap til SQL") == 1
    assert ad["requirements"].count({"skill": "SQL", "required": True}) == 1
    assert "Du må beherske Python" in ad["required"]
    assert "Du må beherske Python" in ad["unparsed_required"]


def test_consolidated_multiple_finn_snapshot_qualification_sections_are_combined(
    experience_evaluation_db,
):
    snapshot = (
        'heading\ntext "Kvalifikasjoner"\n'
        'list_item\ntext "Kjennskap til SQL"\n'
        'heading\ntext "Arbeidsoppgaver"\n'
        'list_item\ntext "Arbeid med Python"\n'
        'heading\ntext "Kvalifikasjoner"\n'
        'list_item\ntext "Du må beherske Python"\n'
    )

    ad = structure_job_advertisement(snapshot)

    assert {"skill": "SQL", "required": True} in ad["requirements"]
    assert "Du må beherske Python" in ad["required"]
    assert "Du må beherske Python" in ad["unparsed_required"]
    assert "Arbeid med Python" not in ad["required"]
    ad.update(
        position="Systemforvalter", company="Eksempel AS",
        url="https://example.com/1", location="Drammen", deadline="2026-12-22",
        commute_minutes=30, communication=["Opplæring av brukere"],
    )
    profile = build_candidate_profile("Skills: SQL", ["SQL", "Python"])
    result = evaluate_job_ad(ad, experience_evaluation_db, profile, today=date(2026, 12, 19))
    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["professional_match"] is None
    assert result["recommendation"] != "SØK"


def _sec06_snapshot(*sections):
    snapshot = "Stilling: Systemforvalter\nArbeidsgiver: Eksempel AS\n"
    for intro, item in sections:
        snapshot += (
            'heading\ntext "Kvalifikasjoner"\n'
            f'text "{intro}"\nunordered_list\nlist_item\ntext "{item}"\n'
        )
    return snapshot


class _Sec06Reader:
    def __init__(self, snapshots):
        self.snapshots = iter(snapshots)
        self.urls = []

    async def read_page(self, url):
        self.urls.append(url)
        return SimpleNamespace(
            title="Systemforvalter", url=url, snapshot=next(self.snapshots)
        )


def test_sec06_same_ad_snapshots_are_independently_parsed_and_evaluated(
    experience_evaluation_db,
):
    url = "https://www.finn.no/job/ad/999000123"
    snapshots = [
        _sec06_snapshot(("Ønskelige kvalifikasjoner", "Kjennskap til SQL")),
        _sec06_snapshot(("Du må ha", "Python er et krav")),
    ]
    parsed = [structure_job_page({"url": url, "snapshot": text}) for text in snapshots]
    reader = _Sec06Reader(snapshots)
    profile = build_candidate_profile("Skills: SQL", ["SQL", "Python"])
    candidate = {"url": url}

    async def evaluate_both():
        return [
            await evaluate_job_candidate(
                candidate, page_reader=reader, db_path=experience_evaluation_db,
                candidate_profile=profile, today=date(2026, 12, 19),
            )
            for _ in snapshots
        ]

    first, second = asyncio.run(evaluate_both())

    assert reader.urls == [url, url]
    assert parsed[0]["preferred"] == ["Kjennskap til SQL"]
    assert not parsed[0]["required"]
    assert parsed[1]["preferred"] == []
    assert parsed[1]["required"] == ["Python er et krav"]
    assert "Python er et krav" in parsed[1]["unparsed_required"]
    assert first["verified"] and second["verified"]
    assert not first["duplicate"] and not second["duplicate"]
    assert second["mandatory_requirements"]["status"] == "unknown"
    assert second["professional_match"] is None
    assert second["recommendation"] != "SØK"


def test_sec06_same_ad_snapshots_preserve_history_and_do_not_register(
    experience_evaluation_db, monkeypatch,
):
    from src import job_agent

    url = "https://www.finn.no/job/ad/999000123"
    with closing(sqlite3.connect(experience_evaluation_db)) as db:
        db.execute(
            "INSERT INTO jobs (JobID, Position, CompanyName, JobURL, Applied, Status) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (1, "Systemforvalter", "Eksempel AS", url, 1, "Søkt"),
        )
        db.commit()
    before = hashlib.sha256(experience_evaluation_db.read_bytes()).digest()
    snapshots = [
        _sec06_snapshot(("Ønskelige kvalifikasjoner", "Kjennskap til SQL")),
        _sec06_snapshot(("Du må ha", "Python er et krav")),
    ]
    reader = _Sec06Reader(snapshots)
    candidates = [{"url": url}, {"url": url}]
    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])

    def unexpected_registration(**kwargs):
        pytest.fail("A previously recorded advertisement must not be registered again")

    result = asyncio.run(job_agent.run_daily_job_workflow(
        today=date(2026, 12, 19), db_path=experience_evaluation_db,
        search_service=SimpleNamespace(), page_reader=reader,
        candidate_profile=build_candidate_profile("Skills: SQL", ["SQL", "Python"]),
        discover_candidates_func=lambda profile, **kwargs: candidates,
        load_previous_jobs_func=lambda path: [], verify_action_queue_job_func=None,
        persist_candidate_func=unexpected_registration,
    ))

    assert reader.urls == [url, url]
    assert len(result["evaluated_candidates"]) == 2
    assert all(item["evaluation"]["duplicate"] for item in result["evaluated_candidates"])
    assert result["duplicate_count"] == 2
    assert result["registration_proposals"] == []
    assert result["created_count"] == 0
    assert hashlib.sha256(experience_evaluation_db.read_bytes()).digest() == before


def test_sec06_repeated_snapshot_sections_keep_required_and_preferred_distinct():
    snapshot = _sec06_snapshot(
        ("Ønskelige kvalifikasjoner", "Kjennskap til SQL"),
        ("Du må ha", "Python er et krav"),
        ("Ønskelige kvalifikasjoner", "Kjennskap til SQL"),
    )

    ad = structure_job_advertisement(snapshot)

    assert "Python er et krav" in ad["required"]
    assert "Python er et krav" in ad["unparsed_required"]
    assert "Kjennskap til SQL" in ad["preferred"]
    assert "Kjennskap til SQL" not in ad["required"]
    assert not any(item["skill"] == "SQL" and item["required"] for item in ad["requirements"])


@pytest.mark.parametrize(
    ("case", "extra"),
    [
        ("mandatory", "<p>Ønskelige kvalifikasjoner:</p><ul><li>Python er et krav</li></ul>"),
        ("experience", "<ul><li>Erfaring med Python</li></ul>"),
        ("clearance", "<h2>Øvrig informasjon</h2><p>Sikkerhetsklarering kreves.</p>"),
        ("possible-clearance", "<h2>Øvrig informasjon</h2><p>Stillingen kan kreve sikkerhetsklarering.</p>"),
        ("be-cleared", "<h2>Øvrig informasjon</h2><p>Du må kunne bli sikkerhetsklarert.</p>"),
        ("may-be-clearance", "<h2>Øvrig informasjon</h2><p>Det kan bli krav om sikkerhetsklarering.</p>"),
        ("applicant-experience", "<p>Ønskelige kvalifikasjoner:</p><ul><li>Søkeren skal ha erfaring med Python</li></ul>"),
        ("clearance-possible", "<h2>Øvrig informasjon</h2><p>Sikkerhetsklarering kan kreves.</p>"),
        ("clearance-possible-required", "<h2>Øvrig informasjon</h2><p>Sikkerhetsklarering kan være påkrevd.</p>"),
        ("later-section", "<h2>Kvalifikasjoner</h2><p>Du må ha:</p><ul><li>Du må beherske Python</li></ul>"),
        ("mixed", "<p>Ønskelige kvalifikasjoner:</p><ul><li>Ingen krav om Azure, og Python er et krav</li></ul>"),
        ("ambiguous", "<p>Ønskelige kvalifikasjoner:</p><ul><li>Python kan være påkrevd</li></ul>"),
    ],
)
def test_consolidated_unresolved_requirements_block_baseline_score_100(
    experience_evaluation_db, case, extra
):
    base = (
        "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p>"
        "<ul><li>Kjennskap til SQL</li><li>Nyutdannede kan søke.</li></ul>"
    )
    profile = build_candidate_profile("Skills: SQL", ["SQL", "Python"])

    def evaluate(text):
        ad = structure_job_advertisement(text)
        ad.update(
            position="Systemforvalter", company="Eksempel AS",
            url="https://example.com/1", location="Drammen", deadline="2026-12-22",
            commute_minutes=30, communication=["Opplæring av brukere"],
        )
        return ad, evaluate_job_ad(ad, experience_evaluation_db, profile, today=date(2026, 12, 19))

    _, baseline = evaluate(base)
    ad, result = evaluate(base + extra)

    assert baseline["job_score"] == 100
    assert baseline["recommendation"] == "SØK"
    assert ad.get("unparsed_required")
    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["professional_match"] is None
    assert result["professional_evaluation"]["complete"] is False
    assert result["recommendation"] != "SØK"


@pytest.mark.parametrize(
    "source", ["nav", "nav_plain", "finn_list", "finn_heading", "finn_bold", "finn_snapshot"]
)
@pytest.mark.parametrize(
    ("item", "category"),
    [
        ("Du må ha erfaring med SQL", "required"),
        ("Erfaring med Azure er en fordel", "preferred"),
        ("Ingen krav om SQL og erfaring med Python kreves", "required"),
        ("Du må kunne sikkerhetsklareres", "required"),
        ("Solid erfaring med Windows Server", "required"),
        ("Ingen krav om SQL eller Python", None),
    ],
    ids=["ordinary", "preferred", "mixed", "clearance", "experience", "negated"],
)
def test_qualification_item_contract_preserves_original_text(source, item, category):
    ad = _mixed_qualification_ad(source, "Vi søker deg som har", [item])

    assert ad["required"] == ([item] if category == "required" else [])
    assert ad["preferred"] == ([item] if category == "preferred" else [])
    if category == "required":
        assert item in ad["unparsed_required"]
    else:
        assert item not in ad.get("unparsed_required", [])
    if category is None or item.startswith("Ingen krav"):
        assert not any(entry["required"] for entry in ad["requirements"])


@pytest.mark.parametrize(
    "source", ["nav", "nav_plain", "finn_list", "finn_heading", "finn_bold", "finn_snapshot"]
)
@pytest.mark.parametrize(
    ("item", "required", "preferred", "unresolved"),
    [
        ("Ingen krav om SQL og erfaring med Python kreves",
         ["Ingen krav om SQL og erfaring med Python kreves"], [], []),
        ("SQL er ikke nødvendig, men Python kreves",
         ["SQL er ikke nødvendig, men Python kreves"], [], []),
        ("Erfaring med Azure er en fordel, men du må kunne Windows Server",
         ["du må kunne Windows Server"], ["Erfaring med Azure er en fordel"], []),
        ("Det kreves ikke SQL, men erfaring med databaser er nødvendig",
         ["Det kreves ikke SQL, men erfaring med databaser er nødvendig"], [], []),
        ("Erfaring med Python og det er ikke krav om SQL",
         ["Erfaring med Python og det er ikke krav om SQL"], [], []),
        ("Du må kunne Python, men ikke SQL",
         ["Du må kunne Python, men ikke SQL"], [], []),
        ("Ingen krav om SQL eller Python", [], [], []),
        ("SQL og Python er ikke nødvendigvis påkrevd",
         [], [], ["SQL og Python er ikke nødvendigvis påkrevd"]),
        ("Ingen krav om SQL og erfaring med Python",
         [], [], ["Ingen krav om SQL og erfaring med Python"]),
    ],
    ids=["mixed-and", "negated-but", "preferred-but", "negated-experience",
         "experience-before-negation", "short-negation",
         "negative-control", "uncertain-scope", "uncertain-and"],
)
def test_mixed_negated_and_mandatory_qualification_clauses(
    source, item, required, preferred, unresolved
):
    ad = _mixed_qualification_ad(source, "Vi søker deg som har", [item])

    assert ad["required"] == required
    assert ad["preferred"] == preferred
    assert ad.get("unparsed_required", []) == required + unresolved
    assert not any(
        entry["required"] and entry["skill"] == "SQL" for entry in ad["requirements"]
    )


@pytest.mark.parametrize(
    "source", ["nav", "nav_plain", "finn_list", "finn_heading", "finn_bold", "finn_snapshot"]
)
def test_mixed_negation_preserves_unknown_experience_in_evaluation(
    experience_evaluation_db, source
):
    item = "Ingen krav om SQL og erfaring med Python kreves"
    ad = _mixed_qualification_ad(
        source, "Vi søker deg som har", [item],
    )
    profile = build_candidate_profile("Skills: SQL, Python", ["SQL", "Python"])

    result = evaluate_job_ad(ad, experience_evaluation_db, profile, today=date(2026, 12, 19))

    assert ad["required"] == [item]
    assert {
        "skill": item, "status": "unknown", "required": True
    } in result["requirement_matches"]
    assert not any(
        match["skill"] == "SQL" and match["required"]
        for match in result["requirement_matches"]
    )
    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["professional_match"] is None
    assert result["professional_evaluation"]["complete"] is False
    assert result["recommendation"] != "SØK"


@pytest.mark.parametrize(
    "source", ["nav", "nav_plain", "finn_list", "finn_heading", "finn_bold", "finn_snapshot"]
)
@pytest.mark.parametrize(
    ("item", "category"),
    [
        ("Python er påkrevd", "required"),
        ("Erfaring med Python er påkrevd", "required"),
        ("SQL er ikke påkrevd og Python er påkrevd", "required"),
        ("Python er ikke påkrevd", "negated"),
        ("SQL og Python er ikke påkrevd", "negated"),
        ("Python er ikke nødvendigvis påkrevd", "unknown"),
        ("Python er ikke alltid påkrevd", "unknown"),
        ("Python kan være påkrevd", "unknown"),
    ],
)
def test_pakrevd_qualification_and_negation(source, item, category):
    ad = _mixed_qualification_ad(source, "Ønskelige kvalifikasjoner", [item])

    assert ad["required"] == ([item] if category == "required" else [])
    assert ad["preferred"] == []
    assert ad.get("unparsed_required", []) == (
        [item] if category in {"required", "unknown"} else []
    )
    assert not any(requirement["required"] for requirement in ad["requirements"])


@pytest.mark.parametrize(
    "source", ["nav", "nav_plain", "finn_list", "finn_heading", "finn_bold", "finn_snapshot"]
)
def test_pakrevd_skill_remains_unknown_in_evaluation(experience_evaluation_db, source):
    item = "Python er påkrevd"
    ad = _mixed_qualification_ad(source, "Ønskelige kvalifikasjoner", [item])
    ad["requirements"].append({"skill": "SQL", "required": True})
    profile = build_candidate_profile("Skills: SQL", ["SQL", "Python"])

    result = evaluate_job_ad(ad, experience_evaluation_db, profile, today=date(2026, 12, 19))

    assert {"skill": "SQL", "status": "matched", "required": True} in result["requirement_matches"]
    assert {"skill": item, "status": "unknown", "required": True} in result["requirement_matches"]
    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["professional_match"] is None
    assert result["recommendation"] != "SØK"


@pytest.mark.parametrize(
    "source", ["nav", "nav_plain", "finn_list", "finn_heading", "finn_bold", "finn_snapshot"]
)
@pytest.mark.parametrize(
    ("item", "mandatory"),
    [
        ("SQL er ikke nødvendig og Python kreves", True),
        ("SQL er ikke nødvendig og Python er nødvendig", True),
        ("SQL er ikke nødvendig og Python kreves ikke", False),
        ("SQL og Python kreves ikke", False),
    ],
)
def test_negated_qualification_followed_by_skill_requirement(source, item, mandatory):
    ad = _mixed_qualification_ad(source, "Vi søker deg som har", [item])

    assert ad["required"] == ([item] if mandatory else [])
    assert ad.get("unparsed_required", []) == ([item] if mandatory else [])
    assert not any(entry["required"] for entry in ad["requirements"])


@pytest.mark.parametrize(
    "source", ["nav", "nav_plain", "finn_list", "finn_heading", "finn_bold", "finn_snapshot"]
)
@pytest.mark.parametrize(
    "item",
    [
        "SQL er ikke nødvendig og Python må beherskes",
        "Må kunne SQL og Python kreves ikke",
    ],
)
def test_unresolved_mixed_negation_preserves_possible_mandatory_clause(source, item):
    ad = _mixed_qualification_ad(source, "Vi søker deg som har", [item])

    assert item in ad.get("unparsed_required", [])
    assert not any(entry["required"] for entry in ad["requirements"])


@pytest.mark.parametrize(
    "source", ["nav", "nav_plain", "finn_list", "finn_heading", "finn_bold", "finn_snapshot"]
)
def test_negated_sql_does_not_hide_required_python_in_evaluation(
    experience_evaluation_db, source
):
    item = "SQL er ikke nødvendig og Python kreves"
    ad = _mixed_qualification_ad(
        source, "Vi søker deg som har", ["Kjennskap til Windows Server", item]
    )
    profile = build_candidate_profile("Skills: Windows Server", ["Windows Server", "Python"])

    result = evaluate_job_ad(ad, experience_evaluation_db, profile, today=date(2026, 12, 19))

    assert {"skill": "Windows Server", "status": "matched", "required": True} in result["requirement_matches"]
    assert {"skill": item, "status": "unknown", "required": True} in result["requirement_matches"]
    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["professional_match"] is None
    assert result["professional_evaluation"]["complete"] is False
    assert result["recommendation"] != "SØK"


@pytest.mark.parametrize(
    "source", ["nav", "nav_plain", "finn_list", "finn_heading", "finn_bold", "finn_snapshot"]
)
@pytest.mark.parametrize(
    ("intro", "items", "required", "preferred"),
    [
        (
            "Ønskelige kvalifikasjoner",
            ["Erfaring med Azure er en fordel", "Du må ha erfaring med SQL"],
            ["Du må ha erfaring med SQL"],
            ["Erfaring med Azure er en fordel"],
        ),
        (
            "Det er ønskelig at du",
            ["Har erfaring med Python", "Du må kunne sikkerhetsklareres"],
            ["Du må kunne sikkerhetsklareres"],
            ["Har erfaring med Python"],
        ),
        (
            "Vi ser gjerne at du",
            ["Kjenner til Power BI", "Du må ha minst tre års relevant erfaring"],
            ["Du må ha minst tre års relevant erfaring"],
            ["Kjenner til Power BI"],
        ),
        (
            "Vi søker deg som har",
            ["Du må ha erfaring med SQL", "Det er en fordel med Azure"],
            ["Du må ha erfaring med SQL"],
            ["Det er en fordel med Azure"],
        ),
        (
            "Vi søker deg som har",
            ["Det er ønskelig at du har erfaring med SQL"],
            [],
            ["Det er ønskelig at du har erfaring med SQL"],
        ),
        (
            "Vi søker deg som har",
            [
                "Du må kunne Python", "Vi ser gjerne at du kjenner Azure",
                "Sikkerhetsklarering er nødvendig", "Kjennskap til Power BI er en fordel",
            ],
            ["Du må kunne Python", "Sikkerhetsklarering er nødvendig"],
            ["Vi ser gjerne at du kjenner Azure", "Kjennskap til Power BI er en fordel"],
        ),
    ],
    ids=["mandatory-after-preferred", "clearance", "experience", "preferred-after-mandatory",
         "preferred-only", "mixed"],
)
def test_explicit_qualification_classification(source, intro, items, required, preferred):
    ad = _mixed_qualification_ad(source, intro, items)

    assert ad["required"] == required
    assert ad["preferred"] == preferred
    assert all(item in ad.get("unparsed_required", []) for item in required)


@pytest.mark.parametrize(
    "source", ["nav", "nav_plain", "finn_list", "finn_heading", "finn_bold", "finn_snapshot"]
)
def test_latest_qualification_context_marker_wins(source):
    ad = _mixed_qualification_ad(
        source,
        "Du må ha relevant bakgrunn. Det er en fordel med kurs, men du må ha:",
        ["Kunnskap om Windows Server"],
    )

    assert ad["required"] == ["Kunnskap om Windows Server"]
    assert ad["preferred"] == []


@pytest.mark.parametrize(
    "source", ["nav", "nav_plain", "finn_list", "finn_heading", "finn_bold", "finn_snapshot"]
)
def test_mixed_qualifications_remain_conservative_in_evaluation(experience_evaluation_db, source):
    ad = _mixed_qualification_ad(
        source, "Ønskelige kvalifikasjoner",
        ["Azure er en fordel", "Du må ha erfaring med SQL", "Du må kunne sikkerhetsklareres"],
    )
    profile = build_candidate_profile("Skills: Azure, SQL", ["Azure", "SQL"])

    result = evaluate_job_ad(ad, experience_evaluation_db, profile, today=date(2026, 12, 19))

    assert ad["preferred"] == ["Azure er en fordel"]
    for requirement in ("Du må ha erfaring med SQL", "Du må kunne sikkerhetsklareres"):
        assert requirement in ad["required"]
        assert {
            "skill": requirement, "status": "unknown", "required": True
        } in result["requirement_matches"]
    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["professional_evaluation"]["complete"] is False
    assert result["recommendation"] != "SØK"


@pytest.mark.parametrize(
    "source", ["nav", "nav_plain", "finn_list", "finn_heading", "finn_bold", "finn_snapshot"]
)
@pytest.mark.parametrize(
    "item",
    [
        "Må dokumentere erfaring med Windows Server",
        "Må ha erfaring med SQL",
        "Kreves erfaring med Python",
        "Det stilles krav om erfaring med Azure",
        "Forutsetter erfaring med databaser",
        "Du må kunne sikkerhetsklareres",
        "Sikkerhetsklarering er nødvendig",
        "Minimum tre års relevant erfaring",
        "Dokumentert erfaring med systemforvaltning kreves",
        "Søker må beherske PowerShell",
    ],
)
def test_mandatory_wording_overrides_preferred_context(source, item):
    ad = _mixed_qualification_ad(source, "Ønskelige kvalifikasjoner", [item])

    assert item in ad["required"]
    assert item not in ad["preferred"]
    assert item in ad.get("unparsed_required", [])


@pytest.mark.parametrize(
    "source", ["nav", "nav_plain", "finn_list", "finn_heading", "finn_bold", "finn_snapshot"]
)
@pytest.mark.parametrize(
    "item",
    [
        "Ønskelig med erfaring fra Azure",
        "Erfaring med SQL er en fordel",
        "Vi ser gjerne at du kjenner Python",
        "Kjennskap til Power BI er ønskelig",
        "Det er positivt om du har erfaring med Docker",
        "Gjerne erfaring med automatisering",
        "Erfaring med Azure kan være en fordel",
    ],
)
def test_preferred_wording_overrides_mandatory_context(source, item):
    ad = _mixed_qualification_ad(source, "Vi søker deg som har", [item])

    assert item in ad["preferred"]
    assert item not in ad["required"]
    assert item not in ad.get("unparsed_required", [])


@pytest.mark.parametrize(
    "source", ["nav", "nav_plain", "finn_list", "finn_heading", "finn_bold", "finn_snapshot"]
)
@pytest.mark.parametrize(
    "item",
    [
        "Ingen erfaring med SQL",
        "Ikke krav om erfaring med SQL",
        "Sikkerhetsklarering er ikke nødvendig",
        "Søker må ikke ha erfaring med SQL",
        "Det kreves ikke erfaring med SQL",
        "Ingen krav om erfaring med SQL",
        "Erfaring med SQL er ikke et krav",
    ],
)
def test_negated_qualification_is_not_required(source, item):
    ad = _mixed_qualification_ad(source, "Vi søker deg som har", [item])

    assert item not in ad["required"]
    assert item not in ad.get("unparsed_required", [])
    assert not any(requirement.get("required") for requirement in ad["requirements"])


@pytest.mark.parametrize(
    "source", ["nav", "nav_plain", "finn_list", "finn_heading", "finn_bold", "finn_snapshot"]
)
def test_ambiguous_qualification_is_not_verified(source):
    item = "Du bør ha erfaring med Python"
    ad = _mixed_qualification_ad(source, "Ønskelige kvalifikasjoner", [item])

    assert item in ad.get("unparsed_required", [])
    assert item not in ad["preferred"]


@pytest.mark.parametrize(
    "source", ["nav", "nav_plain", "finn_list", "finn_heading", "finn_bold", "finn_snapshot"]
)
def test_qualification_item_does_not_change_context_for_next_item(source):
    ad = _mixed_qualification_ad(
        source, "Ønskelige kvalifikasjoner",
        ["Må beherske Python", "Kjennskap til SQL"],
    )

    assert ad["required"] == ["Må beherske Python"]
    assert ad["preferred"] == ["Kjennskap til SQL"]


@pytest.mark.parametrize(
    "source", ["nav", "nav_plain", "finn_list", "finn_heading", "finn_bold", "finn_snapshot"]
)
@pytest.mark.parametrize(
    "item",
    [
        "Ikke krav om erfaring med SQL, men du må kunne Python",
        "Ingen krav om SQL, men du må kunne Python",
        "Du må kunne Python, og det er ikke krav om erfaring med SQL",
    ],
)
def test_negated_clause_does_not_hide_later_mandatory_clause(source, item):
    ad = _mixed_qualification_ad(source, "Ønskelige kvalifikasjoner", [item])

    assert item in ad["required"]
    assert item in ad.get("unparsed_required", [])
    assert item not in ad["preferred"]


@pytest.mark.parametrize(
    "source", ["nav", "nav_plain", "finn_list", "finn_heading", "finn_bold", "finn_snapshot"]
)
def test_windows_experience_is_not_hidden_by_preferred_sql(experience_evaluation_db, source):
    item = "Må dokumentere erfaring med Windows Server"
    ad = _mixed_qualification_ad(
        source, "Ønskelige kvalifikasjoner", ["SQL er ønskelig", item]
    )
    profile = build_candidate_profile("Skills: SQL", ["SQL", "Windows Server"])

    result = evaluate_job_ad(ad, experience_evaluation_db, profile, today=date(2026, 12, 19))

    assert "SQL er ønskelig" in ad["preferred"]
    assert item in ad["required"]
    assert {
        "skill": item, "status": "unknown", "required": True
    } in result["requirement_matches"]
    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["professional_evaluation"]["complete"] is False
    assert result["professional_match"] is None
    assert result["recommendation"] != "SØK"


def test_matching_sql_does_not_hide_mandatory_windows_experience(experience_evaluation_db):
    item = "Må dokumentere erfaring med Windows Server"
    ad = structure_job_advertisement(
        "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p>"
        "<ul><li>Kjennskap til SQL</li></ul>"
        "<p>Ønskelige kvalifikasjoner:</p>"
        f"<ul><li>{item}</li></ul>"
    )
    ad.update(
        position="Systemforvalter", company="Eksempel AS",
        url="https://www.finn.no/job/ad/1",
    )
    profile = build_candidate_profile("Skills: SQL", ["SQL", "Windows Server"])

    result = evaluate_job_ad(ad, experience_evaluation_db, profile, today=date(2026, 12, 19))

    assert {"skill": "SQL", "status": "matched", "required": True} in result["requirement_matches"]
    assert {"skill": item, "status": "unknown", "required": True} in result["requirement_matches"]
    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["professional_match"] is None
    assert result["recommendation"] != "SØK"


def _ad_with_clearance(source, statement):
    if source == "nav":
        description = (
            "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p>"
            "<ul><li>Kjennskap til SQL</li><li>Kunnskap om Windows Server</li></ul>"
            f"<h2>Øvrig informasjon</h2><p>{statement}.</p>"
        )
        text = description
    else:
        description = (
            "<h3>Hvem ser vi etter?</h3><p>Vi ser etter deg som:</p>"
            "<ul><li>Kjennskap til SQL</li><li>Kunnskap om Windows Server</li></ul>"
            f"<h3>Øvrig informasjon</h3><p>{statement}.</p>"
        )
        text = (
            '<script type="application/ld+json">'
            + json.dumps({"@type": "JobPosting", "description": description}, ensure_ascii=False)
            + "</script>"
        )
    ad = structure_job_advertisement(text)
    ad.update(
        position="Systemforvalter", company="Eksempel AS",
        url="https://www.finn.no/job/ad/1",
    )
    return ad


@pytest.mark.parametrize("source", ["nav", "finn"])
@pytest.mark.parametrize(
    "statement",
    [
        "Du må kunne sikkerhetsklareres",
        "Må kunne sikkerhetsklareres",
        "Krever sikkerhetsklarering",
        "Sikkerhetsklarering er nødvendig",
        "Sikkerhetsklarering er påkrevd",
        "Må kunne autoriseres",
    ],
)
def test_mandatory_clearance_remains_unknown_in_evaluation(
    experience_evaluation_db, source, statement,
):
    ad = _ad_with_clearance(source, statement)
    profile = build_candidate_profile("Skills: SQL, Windows Server", ["SQL", "Windows Server"])

    result = evaluate_job_ad(ad, experience_evaluation_db, profile, today=date(2026, 12, 19))

    assert f"{statement}." in ad["required"]
    assert f"{statement}." in ad["unparsed_required"]
    for skill in ("SQL", "Windows Server"):
        assert {
            "skill": skill, "status": "matched", "required": True
        } in result["requirement_matches"]
    assert {
        "skill": f"{statement}.", "status": "unknown", "required": True
    } in result["requirement_matches"]
    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["professional_match"] is None
    assert result["recommendation"] != "SØK"
    assert not result["exclusion_reasons"]


@pytest.mark.parametrize("source", ["nav", "finn"])
def test_preferred_clearance_is_not_mandatory(source):
    ad = _ad_with_clearance(source, "Sikkerhetsklarering er en fordel")

    assert not any("Sikkerhetsklarering" in item for item in ad["required"])
    assert not any("Sikkerhetsklarering" in item for item in ad.get("unparsed_required", []))


def test_snapshot_clearance_does_not_hide_other_qualifications():
    ad = structure_job_advertisement(
        'heading\ntext "Kvalifikasjoner"\nunordered_list\n'
        'list_item\ntext "Kjennskap til SQL"\n'
        'heading\ntext "Øvrig informasjon"\ntext "Du må kunne sikkerhetsklareres"'
    )

    assert {"skill": "SQL", "required": True} in ad["requirements"]
    assert "Du må kunne sikkerhetsklareres" in ad["required"]
    assert "Du må kunne sikkerhetsklareres" in ad["unparsed_required"]


@pytest.mark.parametrize(
    "heading", ["<h3>Kvalifikasjoner</h3>", "<p><strong>Faglige kvalifikasjoner</strong></p>"]
)
def test_finn_qualification_items_without_list_wrapper_are_preserved(heading):
    description = f"{heading}<li>Kjennskap til SQL</li>"
    text = (
        '<script type="application/ld+json">'
        + json.dumps({"@type": "JobPosting", "description": description}, ensure_ascii=False)
        + "</script>"
    )

    ad = structure_job_advertisement(text)

    assert {"skill": "SQL", "required": True} in ad["requirements"]


@pytest.mark.parametrize("source", ["nav", "finn"])
@pytest.mark.parametrize(
    ("requirement", "skill"),
    [
        ("Solid erfaring med SQL", "SQL"),
        ("God erfaring med Python", "Python"),
        ("Omfattende erfaring med Azure", "Azure"),
        ("Flere års erfaring med Windows Server", "Windows Server"),
    ],
)
def test_experience_requirement_remains_unknown_with_skill_only(
    experience_evaluation_db, source, requirement, skill,
):
    if source == "nav":
        text = (
            "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p>"
            f"<ul><li>{requirement}</li></ul>"
        )
    else:
        text = _snapshot([requirement])
    ad = structure_job_advertisement(text)
    ad.update(
        position="Systemforvalter", company="Eksempel AS",
        url="https://www.finn.no/job/ad/1",
    )
    profile = build_candidate_profile(f"Skills: {skill}", [skill])

    result = evaluate_job_ad(ad, experience_evaluation_db, profile, today=date(2026, 12, 19))

    assert requirement in ad["unparsed_required"]
    assert {
        "skill": requirement, "status": "unknown", "required": True
    } in result["requirement_matches"]
    if skill in {"SQL", "Python"}:
        assert {
            "skill": skill, "status": "matched", "required": True
        } in result["requirement_matches"]
    assert result["professional_match"] is None
    assert result["professional_evaluation"]["complete"] is False
    assert result["recommendation"] != "SØK"


@pytest.mark.parametrize(
    ("requirement", "unknown"),
    [
        ("Minst tre års erfaring med SQL", "Minst tre års erfaring med SQL"),
        ("Minimum tre års erfaring med SQL", "SQL"),
    ],
)
def test_documented_years_do_not_automatically_verify_experience(
    experience_evaluation_db, requirement, unknown,
):
    ad = structure_job_advertisement(_snapshot([requirement]))
    ad.update(
        position="Systemforvalter", company="Eksempel AS",
        url="https://www.finn.no/job/ad/1",
    )
    profile = build_candidate_profile("Fire års dokumentert arbeidserfaring med SQL", ["SQL"])

    result = evaluate_job_ad(ad, experience_evaluation_db, profile, today=date(2026, 12, 19))

    assert {
        "skill": unknown, "status": "unknown", "required": True
    } in result["requirement_matches"]
    assert result["professional_match"] is None


def test_negated_experience_does_not_satisfy_requirement(experience_evaluation_db):
    requirement = "Erfaring med SQL"
    ad = structure_job_advertisement(_snapshot([requirement]))
    ad.update(
        position="Systemforvalter", company="Eksempel AS",
        url="https://www.finn.no/job/ad/1",
    )
    profile = build_candidate_profile("Ingen arbeidserfaring med SQL", ["SQL"])

    result = evaluate_job_ad(ad, experience_evaluation_db, profile, today=date(2026, 12, 19))

    assert all(
        match["status"] != "matched" for match in result["requirement_matches"]
    )
    assert {
        "skill": requirement, "status": "unknown", "required": True
    } in result["requirement_matches"]
    assert result["professional_match"] is None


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
