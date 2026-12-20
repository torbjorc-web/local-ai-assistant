import asyncio
import hashlib
import socket
import sqlite3
import zipfile
from datetime import date
from types import SimpleNamespace

import pytest

from src import job_agent
from src.services.candidate_profile import build_candidate_profile
from src.services.commute import CommuteResult
from src.services.job_advertisement import structure_job_advertisement


TODAY = date(2026, 12, 19)


@pytest.mark.parametrize(("heading", "content", "professional_complete"), [
    ("Sikkerhetskrav", "<ul><li>Sikkerhetsklarering</li></ul>", True),
    ("Andre betingelser", "<ul><li>Sikkerhetsklarering</li></ul>", True),
    ("Praktisk informasjon", "<p>Du må kunne sikkerhetsklareres.</p>", False),
    ("Arbeidsoppgaver", "<ul><li>Du må fremlegge politiattest.</li></ul>", True),
    ("Andre forhold", "<ul><li>Førerkort klasse B</li></ul>", True),
    ("Praktisk informasjon", "<ul><li>Ingen krav om SQL</li><li>Sikkerhetsklarering</li></ul>", True),
    ("Sikkerhetsklarering", "", True),
    ("Andre forhold", "<ul><li>Autorisasjon</li></ul>", True),
    ("Praktisk informasjon", "<p>Du må kunne jobbe natt.</p>", True),
    ("Vi tilbyr", "<p>Du må være norsk statsborger.</p>", True),
    ("Andre forhold", "<ul><li>Gyldig pass</li></ul>", True),
    ("Ukjent emne", "<ul><li>Informasjon foreligger</li></ul>", True),
    ("Ukjent emne", "<ul><li><h3>Dokumentasjon</h3>Gyldig pass</li></ul>", True),
    ("Ukjent emne", "<p>Sted</p><p>Drammen</p>", True),
    ("Andre betingelser", "<p>Azure er en fordel.</p>", True),
])
@pytest.mark.parametrize("section_first", [False, True])
def test_nav_possible_requirements_in_other_sections_remain_unresolved(
    isolated_data, heading, content, professional_complete, section_first,
):
    qualifications = (
        "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p>"
        "<ul><li>SQL</li></ul>"
    )
    section = f"<h2>{heading}</h2>{content}"
    description = section + qualifications if section_first else qualifications + section
    structured = structure_job_advertisement(description, nav_fragment=True)
    assert {"skill": "SQL", "required": True} in structured["requirements"]
    assert any(
        item["section"] == heading and item["text"]
        for item in structured["requirements_coverage_uncertain"]
    )

    class Provider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Junior Data Engineer",
                "company": "Synthetic AS",
                "location": "Drammen",
                "deadline": "2027-01-15",
                "url": candidate["url"],
                "commute_minutes": 30,
                "communication": ["Opplæring av brukere"],
                "description": description,
            }

    result = asyncio.run(job_agent.evaluate_arbeidsplassen_candidate(
        {"url": "https://arbeidsplassen.nav.no/stillinger/stilling/synthetic"},
        Provider(), isolated_data,
        candidate_profile=build_candidate_profile("Skills: SQL", ["SQL"]),
        today=TODAY,
    ))

    assert {"skill": "SQL", "required": True, "status": "matched"} in result["requirement_matches"]
    assert result["requirements_coverage_uncertain"] == structured["requirements_coverage_uncertain"]
    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["professional_evaluation"]["complete"] is professional_complete
    assert result["requirements_match_known"] is False
    assert result["assessment_status"]["requirements_match"]["status"] == "unknown"
    assert "requirements_coverage" in result["recommendation_diagnostic"]["unknown_inputs"]
    assert result["recommendation"] != "SØK"
    assert not job_agent._complete_evaluation(result)


@pytest.mark.parametrize(("heading", "content"), [
    ("Sikkerhetskrav", "Sikkerhetsklarering"),
    ("Andre betingelser", "Sikkerhetsklarering"),
    ("Andre forhold", "Gyldig pass"),
])
def test_nav_coverage_remains_unknown_with_bare_sql_list(isolated_data, heading, content):
    description = (
        "<h2>Kvalifikasjoner</h2><ul><li>SQL</li></ul>"
        f"<h2>{heading}</h2><ul><li>{content}</li></ul>"
    )
    structured = structure_job_advertisement(description, nav_fragment=True)
    assert "SQL" in structured["unparsed_required"]
    assert structured["requirements_coverage_uncertain"][0]["section"] == heading

    class Provider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Junior Data Engineer",
                "company": "Synthetic AS",
                "location": "Drammen",
                "deadline": "2027-01-15",
                "url": candidate["url"],
                "commute_minutes": 30,
                "communication": ["Opplæring av brukere"],
                "description": description,
            }

    result = asyncio.run(job_agent.evaluate_arbeidsplassen_candidate(
        {"url": "https://arbeidsplassen.nav.no/stillinger/stilling/synthetic"},
        Provider(), isolated_data,
        candidate_profile=build_candidate_profile("Skills: SQL", ["SQL"]),
        today=TODAY,
    ))

    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["recommendation"] != "SØK"
    assert not job_agent._complete_evaluation(result)


@pytest.mark.parametrize("fragment", [
    "<h2>Ukjent seksjon</h2>",
    "<h2>Ukjent seksjon</h2><p>&nbsp; — ...</p>",
    "<h3>Ukjent seksjon</h3>",
    "<ul><li>SQL<h3>Ukjent seksjon</h3></li></ul>",
])
def test_empty_unknown_nav_section_does_not_block_evaluation(isolated_data, fragment):
    description = (
        "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p>"
        + (fragment if fragment.startswith("<ul>") else "<ul><li>SQL</li></ul>" + fragment)
    )
    structured = structure_job_advertisement(description, nav_fragment=True)
    assert {"skill": "SQL", "required": True} in structured["requirements"]
    assert not structured.get("requirements_coverage_uncertain")
    assert not structured.get("unparsed_required")

    class Provider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Junior Data Engineer",
                "company": "Synthetic AS",
                "location": "Drammen",
                "deadline": "2027-01-15",
                "url": candidate["url"],
                "commute_minutes": 30,
                "communication": ["Opplæring av brukere"],
                "description": description,
            }

    result = asyncio.run(job_agent.evaluate_arbeidsplassen_candidate(
        {"url": "https://arbeidsplassen.nav.no/stillinger/stilling/synthetic"},
        Provider(), isolated_data,
        candidate_profile=build_candidate_profile("Skills: SQL", ["SQL"]),
        today=TODAY,
    ))

    assert result["mandatory_requirements"]["status"] == "matched"
    assert result["recommendation"] == "SØK"
    assert job_agent._complete_evaluation(result)


def test_nav_title_and_metadata_do_not_create_unknown_section(isolated_data):
    description = (
        "<h1>Junior Data Engineer</h1>"
        "<p>Arbeidsgiver</p><p>Synthetic AS</p><p>Sted</p><p>Drammen</p>"
        "<p>Søk senest <span>15. januar</span></p>"
        "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p>"
        "<ul><li>SQL</li></ul>"
    )
    structured = structure_job_advertisement(description, nav_fragment=True)
    assert not structured.get("requirements_coverage_uncertain")
    assert {"skill": "SQL", "required": True} in structured["requirements"]

    class Provider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Junior Data Engineer",
                "company": "Synthetic AS",
                "location": "Drammen",
                "deadline": "2027-01-15",
                "url": candidate["url"],
                "commute_minutes": 30,
                "communication": ["Opplæring av brukere"],
                "description": description,
            }

    result = asyncio.run(job_agent.evaluate_arbeidsplassen_candidate(
        {"url": "https://arbeidsplassen.nav.no/stillinger/stilling/synthetic"},
        Provider(), isolated_data,
        candidate_profile=build_candidate_profile("Skills: SQL", ["SQL"]),
        today=TODAY,
    ))

    assert result["mandatory_requirements"]["status"] == "matched"
    assert result["recommendation"] == "SØK"
    assert job_agent._complete_evaluation(result)


@pytest.mark.parametrize("fragment", [
    "<ul><li>SQL</li></ul><h3>Ukjent seksjon</h3><ul><li>Gyldig pass</li></ul>",
    "<ul><li>SQL<h3>Ukjent seksjon</h3><ul><li>Gyldig pass</li></ul></li></ul>",
    "<ul><li>SQL<h3>Ukjent seksjon</h3><ul><li><h4>Dokumentasjon</h4>Gyldig pass</li></ul></li></ul>",
])
def test_unknown_nav_subsection_with_content_is_unresolved(isolated_data, fragment):
    description = (
        "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p>" + fragment
    )
    structured = structure_job_advertisement(description, nav_fragment=True)
    assert {"skill": "SQL", "required": True} in structured["requirements"]
    assert any(
        item["section"] in {"Ukjent seksjon", "Dokumentasjon"}
        and "Gyldig pass" in item["text"]
        for item in structured["requirements_coverage_uncertain"]
    )

    class Provider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Junior Data Engineer",
                "company": "Synthetic AS",
                "location": "Drammen",
                "deadline": "2027-01-15",
                "url": candidate["url"],
                "commute_minutes": 30,
                "communication": ["Opplæring av brukere"],
                "description": description,
            }

    result = asyncio.run(job_agent.evaluate_arbeidsplassen_candidate(
        {"url": "https://arbeidsplassen.nav.no/stillinger/stilling/synthetic"},
        Provider(), isolated_data,
        candidate_profile=build_candidate_profile("Skills: SQL", ["SQL"]),
        today=TODAY,
    ))

    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["recommendation"] != "SØK"
    assert not job_agent._complete_evaluation(result)


@pytest.mark.parametrize(("heading", "content"), [
    ("Om oss", "Vi er et lite teknologiselskap."),
    ("Vi tilbyr", "Fleksibel arbeidstid og gode kolleger."),
    ("Arbeidsoppgaver", "Utvikle dataløsninger sammen med teamet."),
    ("Kontaktinformasjon", "Kontakt rekrutterer for spørsmål."),
    ("Praktisk informasjon", "Kontoret ligger ved stasjonen."),
    ("Praktisk informasjon", "Du må kontakte oss via e-post."),
    ("Vi tilbyr", "Vi tilbyr opplæring og sertifisering."),
    ("Praktisk informasjon", "Du må kontakte oss. Vi tilbyr kurs i språk."),
])
def test_nav_informational_sections_do_not_block_evaluation(
    isolated_data, heading, content,
):
    description = (
        "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p>"
        "<ul><li>SQL</li></ul>"
        f"<h2>{heading}</h2><p>{content}</p>"
    )
    structured = structure_job_advertisement(description, nav_fragment=True)
    assert {"skill": "SQL", "required": True} in structured["requirements"]
    assert not structured.get("requirements_coverage_uncertain")
    assert not structured.get("unparsed_required")

    class Provider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Junior Data Engineer",
                "company": "Synthetic AS",
                "location": "Drammen",
                "deadline": "2027-01-15",
                "url": candidate["url"],
                "commute_minutes": 30,
                "communication": ["Opplæring av brukere"],
                "description": description,
            }

    result = asyncio.run(job_agent.evaluate_arbeidsplassen_candidate(
        {"url": "https://arbeidsplassen.nav.no/stillinger/stilling/synthetic"},
        Provider(), isolated_data,
        candidate_profile=build_candidate_profile("Skills: SQL", ["SQL"]),
        today=TODAY,
    ))

    assert result["mandatory_requirements"]["status"] == "matched"
    assert result["professional_evaluation"]["complete"] is True
    assert result["recommendation"] == "SØK"
    assert job_agent._complete_evaluation(result)


@pytest.mark.parametrize("heading", [
    "Minimumskrav",
    "Minimumskrav til stillingen",
    "Krav til stillingen",
    "Tilleggskrav til rollen",
    "Absolutte krav",
])
@pytest.mark.parametrize("heading_in_list", [True, False])
def test_nav_mandatory_heading_context_keeps_clearance_unresolved(isolated_data, heading, heading_in_list):
    optional_section = (
        f"<ul><li>Azure<h3>{heading}</h3><ul><li>Sikkerhetsklarering</li></ul></li></ul>"
        if heading_in_list else
        f"<ul><li>Azure</li></ul><h3>{heading}</h3><ul><li>Sikkerhetsklarering</li></ul>"
    )
    description = (
        "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p>"
        "<ul><li>Kjennskap til SQL</li></ul>"
        "<h2>Ønskelige kvalifikasjoner</h2>" + optional_section
    )
    structured = structure_job_advertisement(description, nav_fragment=True)
    assert "Azure" in structured["preferred"]
    assert "Sikkerhetsklarering" in structured["required"]
    assert "Sikkerhetsklarering" in structured["unparsed_required"]
    assert not any("Sikkerhetsklarering" in item for item in structured["preferred"])
    assert heading not in structured["required"]

    class Provider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Junior Data Engineer",
                "company": "Synthetic AS",
                "location": "Drammen",
                "deadline": "2027-01-15",
                "url": candidate["url"],
                "commute_minutes": 30,
                "communication": ["Opplæring av brukere"],
                "description": description,
            }

    result = asyncio.run(job_agent.evaluate_arbeidsplassen_candidate(
        {"url": "https://arbeidsplassen.nav.no/stillinger/stilling/synthetic"},
        Provider(), isolated_data,
        candidate_profile=build_candidate_profile("Skills: SQL", ["SQL"]),
        today=TODAY,
    ))

    assert {"skill": "SQL", "required": True, "status": "matched"} in result["requirement_matches"]
    assert {
        "skill": "Sikkerhetsklarering", "required": True, "status": "unknown",
    } in result["requirement_matches"]
    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["professional_evaluation"]["complete"] is False
    assert result["recommendation"] != "SØK"
    assert not job_agent._complete_evaluation(result)


@pytest.mark.parametrize("heading", [
    "Det er ønskelig med",
    "Ønskelig med",
    "Det er også ønskelig med",
])
@pytest.mark.parametrize("heading_in_list", [True, False])
def test_nav_optional_heading_context_does_not_make_azure_mandatory(isolated_data, heading, heading_in_list):
    qualifications = (
        f"<ul><li>Kjennskap til SQL<h3>{heading}</h3>Kjennskap til Azure</li></ul>"
        if heading_in_list else
        f"<ul><li>Kjennskap til SQL</li></ul><h3>{heading}</h3><ul><li>Kjennskap til Azure</li></ul>"
    )
    description = (
        "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p>" + qualifications
    )
    structured = structure_job_advertisement(description, nav_fragment=True)
    assert "Kjennskap til Azure" in structured["preferred"]
    assert not any("Azure" in item for item in structured["required"])
    assert heading not in structured["required"]

    class Provider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Junior Data Engineer",
                "company": "Synthetic AS",
                "location": "Drammen",
                "deadline": "2027-01-15",
                "url": candidate["url"],
                "commute_minutes": 30,
                "communication": ["Opplæring av brukere"],
                "description": description,
            }

    result = asyncio.run(job_agent.evaluate_arbeidsplassen_candidate(
        {"url": "https://arbeidsplassen.nav.no/stillinger/stilling/synthetic"},
        Provider(), isolated_data,
        candidate_profile=build_candidate_profile("Skills: SQL", ["SQL"]),
        today=TODAY,
    ))

    assert {"skill": "SQL", "required": True, "status": "matched"} in result["requirement_matches"]
    assert not any(
        "Azure" in match["skill"] and match["required"]
        for match in result["requirement_matches"]
    )
    assert result["mandatory_requirements"]["status"] == "matched"
    assert result["professional_evaluation"]["complete"] is True
    assert result["recommendation"] == "SØK"
    assert job_agent._complete_evaluation(result)


@pytest.mark.parametrize("heading", ["Andre betingelser", "Vurderes særskilt"])
@pytest.mark.parametrize("heading_in_list", [True, False])
def test_ambiguous_nav_heading_does_not_hide_possible_clearance(isolated_data, heading, heading_in_list):
    optional_section = (
        f"<ul><li>Azure<h3>{heading}</h3><ul><li>Sikkerhetsklarering</li></ul></li></ul>"
        if heading_in_list else
        f"<ul><li>Azure</li></ul><h3>{heading}</h3><ul><li>Sikkerhetsklarering</li></ul>"
    )
    description = (
        "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p>"
        "<ul><li>Kjennskap til SQL</li></ul>"
        "<h2>Ønskelige kvalifikasjoner</h2>" + optional_section
    )
    structured = structure_job_advertisement(description, nav_fragment=True)
    assert any("overskriftskontekst" in item for item in structured["unparsed_required"])
    assert heading not in structured["required"]

    class Provider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Junior Data Engineer",
                "company": "Synthetic AS",
                "location": "Drammen",
                "deadline": "2027-01-15",
                "url": candidate["url"],
                "commute_minutes": 30,
                "communication": ["Opplæring av brukere"],
                "description": description,
            }

    result = asyncio.run(job_agent.evaluate_arbeidsplassen_candidate(
        {"url": "https://arbeidsplassen.nav.no/stillinger/stilling/synthetic"},
        Provider(), isolated_data,
        candidate_profile=build_candidate_profile("Skills: SQL", ["SQL"]),
        today=TODAY,
    ))

    assert {"skill": "SQL", "required": True, "status": "matched"} in result["requirement_matches"]
    assert any(
        "overskriftskontekst" in match["skill"]
        and match["required"] is True and match["status"] == "unknown"
        for match in result["requirement_matches"]
    )
    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["professional_evaluation"]["complete"] is False
    assert result["recommendation"] != "SØK"
    assert not job_agent._complete_evaluation(result)


@pytest.mark.parametrize(
    ("optional", "mandatory", "nested"),
    [
        ("Azure er en fordel", "Sikkerhetsklarering", False),
        ("Azure er ønskelig", "Dokumentert erfaring med Windows Server", False),
        ("Azure er en fordel", "Sikkerhetsklarering", True),
    ],
)
def test_nav_sibling_list_context_does_not_hide_mandatory_requirement(
    isolated_data, optional, mandatory, nested,
):
    child = f"<ul><li>{mandatory}</li></ul>"
    if nested:
        child = f"<ul><li>Kjennskap til SQL{child}</li></ul>"
    description = (
        "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p>"
        f"<ul><li>Kjennskap til SQL<ul><li>{optional}</li></ul>"
        f"{child}</li></ul>"
    )
    structured = structure_job_advertisement(description, nav_fragment=True)
    assert optional in structured["preferred"]
    assert mandatory in structured["required"]
    assert mandatory not in structured["preferred"]

    class Provider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Junior Data Engineer",
                "company": "Synthetic AS",
                "location": "Drammen",
                "deadline": "2027-01-15",
                "url": candidate["url"],
                "commute_minutes": 30,
                "communication": ["Opplæring av brukere"],
                "description": description,
            }

    result = asyncio.run(job_agent.evaluate_arbeidsplassen_candidate(
        {"url": "https://arbeidsplassen.nav.no/stillinger/stilling/synthetic"},
        Provider(), isolated_data,
        candidate_profile=build_candidate_profile("Skills: SQL", ["SQL"]),
        today=TODAY,
    ))

    assert any(
        match["skill"] == mandatory and match["required"] is True
        and match["status"] == "unknown"
        for match in result["requirement_matches"]
    )
    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["recommendation"] != "SØK"
    assert not job_agent._complete_evaluation(result)


@pytest.mark.parametrize("items", [
    "<li>Kjennskap til SQL</li><li>Sikkerhetsklarering",
    "<li>Kjennskap til SQL<li>Sikkerhetsklarering</ul>",
    "<li>Kjennskap til SQL</li><li>Du må kunne sikkerhetsklareres",
    "<li>Kjennskap til SQL</li></ul><p>Sikkerhetsklarering",
    "<li>Kjennskap til SQL</li></ul><h3>Sikkerhetsklarering",
])
def test_incomplete_nav_list_cannot_produce_a_completed_recommendation(
    isolated_data, items,
):
    description = (
        "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p><ul>" + items
    )

    class Provider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Junior Data Engineer",
                "company": "Synthetic AS",
                "location": "Drammen",
                "deadline": "2027-01-15",
                "url": candidate["url"],
                "commute_minutes": 30,
                "communication": ["Opplæring av brukere"],
                "description": description,
            }

    result = asyncio.run(job_agent.evaluate_arbeidsplassen_candidate(
        {"url": "https://arbeidsplassen.nav.no/stillinger/stilling/synthetic"},
        Provider(), isolated_data,
        candidate_profile=build_candidate_profile("Skills: SQL", ["SQL"]),
        today=TODAY,
    ))

    assert result["mandatory_requirements"]["status"] != "matched"
    assert result["recommendation"] != "SØK"
    assert not job_agent._complete_evaluation(result)
    assert any(
        match["required"] is True and match["status"] == "unknown"
        for match in result["requirement_matches"]
    )


@pytest.mark.parametrize("clearance", [
    "Du må kunne sikkerhetsklareres",
    "<ul><li>Du må kunne sikkerhetsklareres</li></ul>",
])
def test_optional_heading_preserves_mandatory_clearance_end_to_end(isolated_data, clearance):
    description = (
        "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p><ul>"
        "<li>Kjennskap til SQL<h3>Ønskelig</h3>Azure. "
        f"{clearance}</li></ul>"
    )
    structured = structure_job_advertisement(description, nav_fragment=True)
    assert any("Azure" in item for item in structured["preferred"])
    assert not any("Azure" in item for item in structured["required"])

    class Provider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Junior Data Engineer",
                "company": "Synthetic AS",
                "location": "Drammen",
                "deadline": "2027-01-15",
                "url": candidate["url"],
                "commute_minutes": 30,
                "communication": ["Opplæring av brukere"],
                "description": description,
            }

    result = asyncio.run(job_agent.evaluate_arbeidsplassen_candidate(
        {"url": "https://arbeidsplassen.nav.no/stillinger/stilling/synthetic"},
        Provider(), isolated_data,
        candidate_profile=build_candidate_profile("Skills: SQL", ["SQL"]),
        today=TODAY,
    ))

    assert any(
        "sikkerhetsklareres" in match["skill"] and match["required"] is True
        and match["status"] == "unknown"
        for match in result["requirement_matches"]
    )
    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["recommendation"] != "SØK"
    assert not job_agent._complete_evaluation(result)


def test_mandatory_heading_in_optional_section_cannot_hide_clearance(isolated_data):
    class Provider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Junior Data Engineer",
                "company": "Synthetic AS",
                "location": "Drammen",
                "deadline": "2027-01-15",
                "url": candidate["url"],
                "commute_minutes": 30,
                "communication": ["Opplæring av brukere"],
                "description": (
                    "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p>"
                    "<ul><li>Kjennskap til SQL</li></ul>"
                    "<h2>Ønskelige kvalifikasjoner</h2><ul><li>Azure"
                    "<h3>Krav</h3><ul><li>Sikkerhetsklarering</li>"
                    "</ul></li></ul>"
                ),
            }

    result = asyncio.run(job_agent.evaluate_arbeidsplassen_candidate(
        {"url": "https://arbeidsplassen.nav.no/stillinger/stilling/synthetic"},
        Provider(), isolated_data,
        candidate_profile=build_candidate_profile("Skills: SQL", ["SQL"]),
        today=TODAY,
    ))

    assert {
        "skill": "Sikkerhetsklarering", "required": True, "status": "unknown",
    } in result["requirement_matches"]
    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["recommendation"] != "SØK"
    assert not job_agent._complete_evaluation(result)


def test_nested_nav_list_keeps_clearance_separate_and_unresolved(isolated_data):
    class Provider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Junior Data Engineer",
                "company": "Synthetic AS",
                "location": "Drammen",
                "deadline": "2027-01-15",
                "url": candidate["url"],
                "commute_minutes": 30,
                "communication": ["Opplæring av brukere"],
                "description": (
                    "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p>"
                    "<ul><li>Kjennskap til SQL, som for eksempel:<ul>"
                    "<li>Du må kunne sikkerhetsklareres</li>"
                    "<li>SQL Server</li></ul></li></ul>"
                ),
            }

    profile = build_candidate_profile("Skills: SQL", ["SQL"])
    result = asyncio.run(job_agent.evaluate_arbeidsplassen_candidate(
        {"url": "https://arbeidsplassen.nav.no/stillinger/stilling/synthetic"},
        Provider(), isolated_data, candidate_profile=profile, today=TODAY,
    ))

    assert {
        "skill": "Du må kunne sikkerhetsklareres",
        "status": "unknown",
        "required": True,
    } in result["requirement_matches"]
    assert {"skill": "SQL", "status": "matched", "required": True} in result["requirement_matches"]
    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["recommendation"] != "SØK"
    assert not job_agent._complete_evaluation(result)


def test_nav_heading_inside_list_preserves_requirements_and_context(isolated_data):
    class Provider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Junior Data Engineer",
                "company": "Synthetic AS",
                "location": "Drammen",
                "deadline": "2027-01-15",
                "url": candidate["url"],
                "commute_minutes": 30,
                "description": (
                    "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p><ul>"
                    "<li><h3>Erfaring</h3>Du må kunne sikkerhetsklareres</li>"
                    "<li>Kjennskap til SQL</li></ul>"
                ),
            }

    profile = build_candidate_profile("Skills: SQL", ["SQL"])
    result = asyncio.run(job_agent.evaluate_arbeidsplassen_candidate(
        {"url": "https://arbeidsplassen.nav.no/stillinger/stilling/synthetic"},
        Provider(), isolated_data, candidate_profile=profile, today=TODAY,
    ))

    assert any(
        "sikkerhetsklareres" in match["skill"]
        and match["required"] is True
        and match["status"] == "unknown"
        for match in result["requirement_matches"]
    )
    assert {"skill": "SQL", "status": "matched", "required": True} in result["requirement_matches"]
    assert result["verified"] is True
    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["recommendation"] != "SØK"
    assert not job_agent._complete_evaluation(result)


def test_arbeidsplassen_html_fragment_keeps_mandatory_and_skill_requirements(
    isolated_data,
):
    class Provider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Systemforvalter",
                "company": "Eksempel AS",
                "location": "Drammen",
                "deadline": "2027-01-15",
                "url": candidate["url"],
                "description": (
                    "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p>"
                    "<ul><li>Kjennskap til SQL</li>"
                    "<li>Kjennskap til Python</li>"
                    "<li>Nyutdannede kan søke.</li></ul>"
                    "<h2>Ønskelige kvalifikasjoner</h2><ul>"
                    "<li>Må dokumentere erfaring med Windows Server</li>"
                    "<li>Azure er en fordel</li></ul>"
                ),
            }

    profile = build_candidate_profile(
        "Skills: SQL, Python", ["SQL", "Python", "Windows Server", "Azure"]
    )
    result = asyncio.run(job_agent.evaluate_arbeidsplassen_candidate(
        {"url": "https://arbeidsplassen.nav.no/stillinger/stilling/synthetic"},
        Provider(), isolated_data, candidate_profile=profile, today=TODAY,
    ))

    assert {
        "skill": "Må dokumentere erfaring med Windows Server",
        "status": "unknown", "required": True,
    } in result["requirement_matches"]
    assert {"skill": "SQL", "status": "matched", "required": True} in result["requirement_matches"]
    assert {"skill": "Python", "status": "matched", "required": True} in result["requirement_matches"]
    assert not any(
        match["skill"] == "Nyutdannede kan søke."
        for match in result["requirement_matches"]
    )
    assert result["seniority"]["status"] == "junior"
    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["professional_evaluation"]["complete"] is False
    assert result["recommendation"] != "SØK"


def test_arbeidsplassen_html_fragment_accepts_new_graduates_without_intro(isolated_data):
    class Provider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Dataanalytiker",
                "company": "Eksempel AS",
                "location": "Oslo",
                "deadline": "2027-01-15",
                "url": candidate["url"],
                "description": (
                    "<h2>Kvalifikasjoner</h2><ul>"
                    "<li>Nyutdannede kan søke.</li></ul>"
                ),
            }

    profile = build_candidate_profile("Skills: SQL", ["SQL"])
    result = asyncio.run(job_agent.evaluate_arbeidsplassen_candidate(
        {"url": "https://arbeidsplassen.nav.no/stillinger/stilling/synthetic"},
        Provider(), isolated_data, candidate_profile=profile, today=TODAY,
    ))

    assert not any(
        match["skill"] == "Nyutdannede kan søke."
        for match in result["requirement_matches"]
    )
    assert result["seniority"]["status"] == "junior"


def test_arbeidsplassen_html_fragment_keeps_conditional_clearance(isolated_data):
    class Provider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Systemforvalter",
                "company": "Eksempel AS",
                "location": "Drammen",
                "deadline": "2027-01-15",
                "url": candidate["url"],
                "description": (
                    "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p>"
                    "<ul><li>Kjennskap til SQL</li></ul>"
                    "<h2>Øvrig informasjon</h2><p>"
                    "Stillingen kan på et senere tidspunkt bli underlagt krav om "
                    "sikkerhetsklarering.</p>"
                ),
            }

    profile = build_candidate_profile("Skills: SQL", ["SQL"])
    result = asyncio.run(job_agent.evaluate_arbeidsplassen_candidate(
        {"url": "https://arbeidsplassen.nav.no/stillinger/stilling/synthetic"},
        Provider(), isolated_data, candidate_profile=profile, today=TODAY,
    ))

    assert any(
        match.get("conditional_requirement")
        and "sikkerhetsklarering" in match["skill"]
        and match["status"] == "unknown"
        for match in result["requirement_matches"]
    )
    assert result["recommendation"] != "SØK"


@pytest.fixture
def isolated_data(tmp_path, monkeypatch):
    db = tmp_path / "jobs.db"
    with sqlite3.connect(db) as connection:
        connection.execute(
            """CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY, Position TEXT, CompanyName TEXT,
                Location TEXT, Deadline TEXT, JobURL TEXT, Applied INTEGER,
                Status TEXT, DateApplied TEXT, Notes TEXT, Priority TEXT
            )"""
        )
        connection.execute(
            "INSERT INTO jobs (JobID, Position, CompanyName, JobURL, Applied, Status) "
            "VALUES (1, 'Systemforvalter', 'Tidligere AS', ?, 1, 'Søkt')",
            ("https://www.finn.no/job/ad/100",),
        )
    cv = tmp_path / "cv.docx"
    with zipfile.ZipFile(cv, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/'
            'wordprocessingml/2006/main"><w:body><w:p>'
            "<w:r><w:t>Skills: SQL, Python</w:t></w:r>"
            "</w:p></w:body></w:document>",
        )
    monkeypatch.setenv("JOB_AGENT_DB_PATH", str(db))
    monkeypatch.setenv("JOB_AGENT_CV_PATH", str(cv))
    original_connect = socket.socket.connect

    def connect(sock, address):
        if isinstance(address, tuple) and address[0] == "127.0.0.1":
            return original_connect(sock, address)
        pytest.fail("external network access")

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])
    return db


def snapshot(position, company, qualifications):
    items = "\n".join(f'list_item\ntext "{item}"' for item in qualifications)
    return (
        f"Stilling: {position}\nArbeidsgiver: {company}\nSted: Oslo\n"
        "Søknadsfrist: 2027-01-15\n"
        f'heading\ntext "Kvalifikasjoner"\nunordered_list\n{items}\n'
        'heading\ntext "Vi tilbyr"\n'
    )


def data_engineer_cv(path):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/'
            'wordprocessingml/2006/main"><w:body><w:p>'
            "<w:r><w:t>Skills: Python, SQL, datamodellering, datapipelines</w:t></w:r>"
            "</w:p></w:body></w:document>",
        )


def test_synthetic_finn_workflow_evaluates_and_preserves_history(isolated_data):
    ads = [
        ("101", "Dataingeniør", "Data AS", ["Kjennskap til Python.", "Nyutdannede kan søke."]),
        ("102", "Systemforvalter", "System AS", ["Kjennskap til SQL.", "Nyutdannede kan søke."]),
        ("103", "Dataingeniør", "Krav AS", ["Kjennskap til SQL.", "Relevant høyere utdanning.", "Nyutdannede kan søke."]),
        ("104", "Dataingeniør", "Ufullstendig AS", []),
        ("100", "Systemforvalter", "Tidligere AS", ["Erfaring med SQL.", "Nyutdannede kan søke."]),
    ]
    candidates = [
        {"url": f"https://www.finn.no/job/ad/{number}", "title": title}
        for number, title, _, _ in ads
    ]
    pages = {
        candidate["url"]: snapshot(title, company, qualifications)
        for candidate, (_, title, company, qualifications) in zip(candidates, ads)
    }

    class Reader:
        async def read_page(self, url):
            return SimpleNamespace(title="synthetic", url=url, snapshot=pages[url])

    class Commute:
        def lookup(self, destination, today=None):
            return CommuteResult(status="ok", reason="synthetic", commute_minutes=30)

    before = hashlib.sha256(isolated_data.read_bytes()).digest()
    result = asyncio.run(job_agent.run_daily_job_workflow(
        today=TODAY, db_path=isolated_data, search_service=object(),
        page_reader=Reader(), commute_provider=Commute(),
        discover_candidates_func=lambda profile, **kwargs: candidates,
        load_previous_jobs_func=lambda path: [], verify_action_queue_job_func=None,
    ))
    evaluations = [item["evaluation"] for item in result["evaluated_candidates"]]

    assert evaluations[0]["professional_match"] == 30
    assert evaluations[1]["requirements_match"] == 15
    assert job_agent._complete_evaluation(evaluations[0])
    assert job_agent._complete_evaluation(evaluations[1])
    assert evaluations[2]["recommendation"] != "SØK"
    assert evaluations[2]["mandatory_requirements"]["status"] == "unknown"
    assert any(
        match["skill"] == "Relevant høyere utdanning." and match["status"] == "unknown"
        for match in evaluations[2]["mandatory_requirements"]["matches"]
    )
    assert evaluations[3]["recommendation"] != "SØK"
    assert evaluations[3]["mandatory_requirements"]["reason"]
    for evaluation in evaluations[:4]:
        assert {
            "professional_match", "requirements_match", "mandatory_requirements",
            "seniority", "commute", "energy_match", "recommendation", "reasoning",
        } <= evaluation.keys()
        assert evaluation["reasoning"]
        assert evaluation["assessment_status"]["energy_match"]["status"] == "unknown"
        assert evaluation["assessment_status"]["energy_match"]["reason"]
    assert evaluations[4]["duplicate"] is True
    assert all(item["candidate"]["url"] != candidates[4]["url"] for item in result["recommendations"])
    summary = job_agent.format_daily_report_summary(result, TODAY)
    assert "Fullførte vurderinger: 2" in summary
    assert "Ufullstendige vurderinger: 3" in summary
    assert hashlib.sha256(isolated_data.read_bytes()).digest() == before


def test_unknown_commute_and_missing_qualifications_are_explicit(isolated_data):
    class Reader:
        async def read_page(self, url):
            return SimpleNamespace(
                title="synthetic", url=url,
                snapshot=snapshot("Dataingeniør", "Eksempel AS", ["Erfaring med Python.", "Nyutdannede kan søke."]),
            )

    evaluation = asyncio.run(job_agent.evaluate_job_candidate(
        {"url": "https://www.finn.no/job/ad/200"},
        page_reader=Reader(), db_path=isolated_data, today=TODAY,
    ))
    assert evaluation["filter_decisions"]["commute"]["status"] == "unknown"
    assert evaluation["filter_decisions"]["commute"]["reason"]
    assert evaluation["recommendation"] != "SØK"


def test_synthetic_nav_description_matches_punctuated_skill(isolated_data):
    class Provider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Dataingeniør",
                "company": "NAV Eksempel AS",
                "location": "Oslo",
                "deadline": "2027-01-15",
                "url": candidate["url"],
                "description": "Kvalifikasjoner:\n- Erfaring med Python.\n",
            }

    evaluation = asyncio.run(job_agent.evaluate_arbeidsplassen_candidate(
        {"url": "https://arbeidsplassen.nav.no/stillinger/stilling/synthetic"},
        arbeidsplassen_provider=Provider(), db_path=isolated_data, today=TODAY,
    ))
    assert evaluation["professional_match"] is None
    assert evaluation["requirement_matches"][0]["skill"] == "Python"
    assert evaluation["requirement_matches"][0]["status"] == "matched"
    assert {
        "skill": "Erfaring med Python.", "status": "unknown", "required": True
    } in evaluation["requirement_matches"]
    assert evaluation["filter_decisions"]["commute"]["status"] == "unknown"
    assert evaluation["recommendation"] != "SØK"


@pytest.mark.parametrize(
    ("extra", "requirement"),
    [
        ("<h2>Øvrig informasjon</h2><p>Du må kunne bli sikkerhetsklarert.</p>",
         "Du må kunne bli sikkerhetsklarert."),
        ("<h2>Øvrig informasjon</h2><p>Det kan bli krav om sikkerhetsklarering.</p>",
         "Det kan bli krav om sikkerhetsklarering."),
        ("<p>Ønskelige kvalifikasjoner:</p><ul>"
         "<li>Søkeren skal ha erfaring med Python</li></ul>",
         "Søkeren skal ha erfaring med Python"),
    ],
)
def test_synthetic_nav_provider_preserves_unresolved_requirements(
    isolated_data, extra, requirement
):
    from src.services.candidate_profile import build_candidate_profile

    base = (
        "<h2>Kvalifikasjoner</h2><p>Vi søker deg som har:</p>"
        "<ul><li>Kjennskap til SQL</li><li>Nyutdannede kan søke.</li></ul>"
    )
    candidate = {"url": "https://arbeidsplassen.nav.no/stillinger/stilling/synthetic"}
    profile = build_candidate_profile("Skills: SQL", ["SQL", "Python"])

    def evaluate(description):
        class Provider:
            def fetch_job_ad(self, candidate):
                return {
                    "position": "Systemforvalter", "company": "Eksempel AS",
                    "location": "Drammen", "deadline": "2026-12-22",
                    "url": candidate["url"], "description": description,
                    "commute_minutes": 30, "communication": ["Opplæring av brukere"],
                }

        return asyncio.run(job_agent.evaluate_arbeidsplassen_candidate(
            candidate, arbeidsplassen_provider=Provider(), db_path=isolated_data,
            candidate_profile=profile, today=TODAY,
        ))

    baseline = evaluate(base)
    result = evaluate(base + extra)

    assert baseline["job_score"] == 100
    assert baseline["recommendation"] == "SØK"
    assert {
        "skill": requirement, "status": "unknown", "required": True,
    } in result["requirement_matches"]
    assert result["mandatory_requirements"]["status"] == "unknown"
    assert result["professional_match"] is None
    assert not result["professional_evaluation"]["complete"]
    assert result["recommendation"] != "SØK"


@pytest.mark.parametrize(
    "qualification",
    ["God erfaring med Python.", "Kjennskap til Python.", "Minimum tre års erfaring med Python."],
)
def test_nav_does_not_discard_recognized_mandatory_qualifications(isolated_data, qualification):
    class Provider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Dataingeniør", "company": "Syntetisk AS", "location": "Oslo",
                "deadline": "2027-01-15", "url": candidate["url"], "commute_minutes": 30,
                "description": (
                    "Kvalifikasjoner:\n- Erfaring med SQL.\n"
                    f"- {qualification}\n- Nyutdannede kan søke.\n"
                ),
            }

    evaluation = asyncio.run(job_agent.evaluate_arbeidsplassen_candidate(
        {"url": "https://arbeidsplassen.nav.no/stillinger/stilling/synthetic"},
        arbeidsplassen_provider=Provider(), db_path=isolated_data, today=TODAY,
        candidate_profile={"skills": {"SQL": {"status": "documented"}}},
    ))
    assert evaluation["recommendation"] != "SØK"
    assert any(
        item["skill"] == "Python" and item["status"] == "unknown"
        for item in evaluation["requirement_matches"]
    )
    assert evaluation["mandatory_requirements"]["status"] == "unknown"


def test_unreadable_ad_has_explicit_unknowns(isolated_data):
    class Reader:
        async def read_page(self, url):
            return SimpleNamespace(title="synthetic", url=url, snapshot="")

    evaluation = asyncio.run(job_agent.evaluate_job_candidate(
        {"url": "https://www.finn.no/job/ad/201"},
        page_reader=Reader(), db_path=isolated_data, today=TODAY,
    ))
    assert evaluation["verified"] is False
    assert evaluation["recommendation"] is None
    assert evaluation["mandatory_requirements"]["reason"]
    assert evaluation["seniority"]["status"] == "unknown"
    assert evaluation["filter_decisions"]["commute"]["status"] == "unknown"
    assert evaluation["assessment_status"]["energy_match"]["reason"]
    assert evaluation["reasoning"]


@pytest.mark.parametrize(
    ("qualifications", "commute", "professional_complete", "mandatory_status"),
    [
        (["Kjennskap til Python.", "Kjennskap til SQL.", "Kjennskap til datamodellering.",
          "Kjennskap til datapipelines.", "Nyutdannede kan søke."], 30, True, "matched"),
        (["Kjennskap til Python.", "Kjennskap til SQL.", "Kjennskap til datamodellering.",
          "Kjennskap til datapipelines.", "Nyutdannede kan søke."], None, True, "matched"),
        (["Minimum 3 års erfaring med Python.", "Kjennskap til SQL.",
          "Kjennskap til datamodellering.", "Kjennskap til datapipelines."], None, True, "unknown"),
        (["Kjennskap til Python.", "Kjennskap til SQL.", "Kjennskap til datamodellering.",
          "Kjennskap til datapipelines.", "Kjennskap til Terraform.",
          "Nyutdannede kan søke."], None, False, "unknown"),
        ([], None, False, "unknown"),
    ],
    ids=["complete", "unknown-commute", "unknown-years", "missing-skill", "incomplete-ad"],
)
def test_professional_completeness_is_independent_of_practical_conditions(
    isolated_data, qualifications, commute, professional_complete, mandatory_status
):
    data_engineer_cv(isolated_data.parent / "cv.docx")

    class Reader:
        async def read_page(self, url):
            return SimpleNamespace(
                title="Dataingeniør", url=url,
                snapshot=snapshot("Dataingeniør", "Syntetisk AS", qualifications),
            )

    class Commute:
        def lookup(self, destination, today=None):
            return CommuteResult(status="ok", reason="synthetic", commute_minutes=commute)

    evaluation = asyncio.run(job_agent.evaluate_job_candidate(
        {"url": "https://www.finn.no/job/ad/300"},
        page_reader=Reader(), db_path=isolated_data, today=TODAY,
        commute_provider=Commute() if commute is not None else None,
    ))
    professional = evaluation["professional_evaluation"]
    assert professional["complete"] is professional_complete
    assert professional["reason"]
    assert evaluation["mandatory_requirements"]["status"] == mandatory_status
    assert evaluation["filter_decisions"]["commute"]["status"] == (
        "verified" if commute is not None else "unknown"
    )
    if commute is None:
        assert evaluation["recommendation"] != "SØK"
        assert evaluation["commute"] is None
    if qualifications and qualifications[0].startswith("Minimum"):
        assert evaluation["seniority"]["status"] == "unknown"
        assert evaluation["requirement_matches"][0]["status"] == "unknown"
        assert "Python" in professional["evidence"]
    if any("Terraform" in item for item in qualifications):
        assert "Terraform" in professional["unknown"]
    if not qualifications:
        assert not professional["evidence"]
    if professional_complete:
        assert set(professional["evidence"]) == {
            "Python", "SQL", "datamodellering", "datapipelines"
        }


def test_summary_separates_professional_final_and_manual_counts():
    matched = {"complete": True, "reason": "synthetic", "evidence": ["SQL"], "unknown": []}
    complete = {
        "verified": True, "recommendation": "SØK",
        "professional_match_known": True, "requirements_match_known": True,
        "professional_evaluation": matched,
        "advertisement": dict.fromkeys(("position", "company", "location", "deadline", "url"), "x"),
        "history_match": {"status": "new"},
        "filter_decisions": {
            "seniority": {"status": "junior"}, "geography": {"status": "eligible"},
            "commute": {"status": "verified"}, "deadline": {"status": "open"},
        },
    }
    candidates = [{"url": f"https://example.test/{n}"} for n in range(4)]
    needs_commute = {**complete, "recommendation": "VURDER", "filter_decisions": {
        **complete["filter_decisions"], "commute": {"status": "unknown"},
    }}
    incomplete = {"verified": True, "professional_evaluation": {
        "complete": False, "reason": "ukjent", "evidence": [], "unknown": ["SQL"],
    }}
    result = {
        "new_candidates": candidates, "evaluated_candidates": [
            {"candidate": candidates[0], "evaluation": complete},
            {"candidate": candidates[1], "evaluation": needs_commute},
            {"candidate": candidates[2], "evaluation": incomplete},
        ],
        "evaluation_failures": [{"candidate": candidates[3], "evaluation": {"verified": False}}],
        "recommendations": [{"source": "new_candidate", "action": "SØK",
                             "candidate": candidates[0], "evaluation": complete}],
        "further_evaluation": [
            {"candidate": candidates[1], "evaluation": needs_commute},
            {"candidate": candidates[2], "evaluation": incomplete},
        ],
        "republication_matches": [{"candidate": dict(candidates[2])}],
        "history_matches": [{"JobID": 1}],
        "discovery_errors": [], "registration_proposals": [],
    }
    summary = job_agent.format_daily_report_summary(result, TODAY)
    for line in (
        "Kandidater funnet: 4", "Faglig fullførte vurderinger: 2",
        "Ufullstendige faglige vurderinger: 2", "Fullførte vurderinger: 1",
        "Endelig fullførte vurderinger: 1", "Ufullstendige vurderinger: 3",
        "Krever manuell vurdering: 3", "Nye anbefalinger: 1",
        "Eksisterende treff i databasen: 1",
    ):
        assert line in summary


def test_summary_does_not_claim_manual_count_when_failures_are_unavailable():
    summary = job_agent.format_daily_report_summary({
        "evaluated_candidates": [], "recommendations": [], "further_evaluation": [],
        "republication_matches": [], "discovery_errors": ["finn_ad: OSError"],
    }, TODAY)
    assert "Ufullstendige faglige vurderinger: Ikke tilgjengelig" in summary
    assert "Krever manuell vurdering: Ikke tilgjengelig" in summary
    missing_errors = job_agent.format_daily_report_summary({
        "evaluated_candidates": [], "recommendations": [], "further_evaluation": [],
        "republication_matches": [],
    }, TODAY)
    assert "Ufullstendige faglige vurderinger: Ikke tilgjengelig" in missing_errors
    assert "Krever manuell vurdering: Ikke tilgjengelig" in missing_errors


def test_optional_unknown_skill_does_not_make_mandatory_evaluation_incomplete(isolated_data):
    from src.services.job_evaluation import evaluate_job_ad

    data_engineer_cv(isolated_data.parent / "cv.docx")
    evaluation = evaluate_job_ad({
        "position": "Dataingeniør", "company": "Syntetisk AS", "location": "Oslo",
        "deadline": "2027-01-15", "url": "https://www.finn.no/job/ad/400",
        "required": ["Nyutdannede kan søke."], "commute_minutes": 30,
        "requirements": [
            {"skill": "Python", "required": True},
            {"skill": "Terraform", "required": False},
        ],
    }, isolated_data, today=TODAY)
    evaluation["verified"] = True
    assert evaluation["professional_evaluation"]["complete"] is True
    assert evaluation["requirement_matches"][1]["status"] == "unknown"
    assert job_agent._complete_evaluation(evaluation)


@pytest.mark.parametrize(
    "cv_text",
    [
        "Skills: SQL\nIngen erfaring med Python.",
        "Skills: Python, SQL\nJeg har ikke erfaring med Python.",
        "Skills: SQL\nJeg har verken erfaring med Python eller Java.",
        "Skills: SQL\nJeg har manglende erfaring med Python.",
    ],
    ids=["explicit-negation", "conflicting-evidence", "neither", "lack-of-experience"],
)
def test_negated_cv_skill_is_not_a_confirmed_match(isolated_data, cv_text):
    with zipfile.ZipFile(isolated_data.parent / "cv.docx", "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/'
            'wordprocessingml/2006/main"><w:body>'
            + "".join(f"<w:p><w:r><w:t>{line}</w:t></w:r></w:p>" for line in cv_text.splitlines())
            + "</w:body></w:document>",
        )

    class Reader:
        async def read_page(self, url):
            return SimpleNamespace(
                title="Dataingeniør", url=url,
                snapshot=snapshot("Dataingeniør", "Syntetisk AS", [
                    "Erfaring med Python.", "Nyutdannede kan søke.",
                ]),
            )

    class Commute:
        def lookup(self, destination, today=None):
            return CommuteResult(status="ok", reason="synthetic", commute_minutes=30)

    evaluation = asyncio.run(job_agent.evaluate_job_candidate(
        {"url": "https://www.finn.no/job/ad/500"},
        page_reader=Reader(), db_path=isolated_data, today=TODAY, commute_provider=Commute(),
    ))
    assert evaluation["mandatory_requirements"]["status"] == "unknown"
    assert evaluation["professional_evaluation"]["complete"] is False
    assert evaluation["recommendation"] != "SØK"


def test_cv_negation_about_another_skill_does_not_hide_positive_evidence():
    from src.services.candidate_profile import build_candidate_profile

    profile = build_candidate_profile(
        "Jeg har ikke erfaring med Java, men har arbeidet med Python.", ["Python"]
    )
    assert profile["skills"]["Python"]["status"] == "documented"


def test_summary_distinguishes_excluded_from_manual_review():
    summary = job_agent.format_daily_report_summary({
        "evaluated_candidates": [{
            "candidate": {"url": "https://example.test/expired"},
            "evaluation": {"verified": True, "exclusion_reasons": [
                {"code": "deadline", "reason": "Søknadsfristen er utløpt."}
            ]},
        }],
        "recommendations": [], "further_evaluation": [], "republication_matches": [],
        "discovery_errors": [],
    }, TODAY)
    assert "Ekskluderte kandidater: 1" in summary
    assert "Krever manuell vurdering: 0" in summary


def test_isolated_completeness_workflow_includes_history_and_reposts(isolated_data):
    data_engineer_cv(isolated_data.parent / "cv.docx")
    rejected_url = "https://www.finn.no/job/ad/306"
    with sqlite3.connect(isolated_data) as connection:
        connection.execute(
            "INSERT INTO jobs (JobID, Position, CompanyName, JobURL, Applied, Status) "
            "VALUES (2, 'Dataanalytiker', 'Avvist AS', ?, 1, 'Avslag')",
            (rejected_url,),
        )

    skills = [
        "Kjennskap til Python.", "Kjennskap til SQL.",
        "Kjennskap til datamodellering.", "Kjennskap til datapipelines.",
    ]
    ads = [
        ("301", "Dataingeniør", "Komplett AS", skills + ["Nyutdannede kan søke."]),
        ("302", "Dataingeniør", "Pendling AS", skills + ["Nyutdannede kan søke."]),
        ("303", "Dataingeniør", "Erfaring AS", ["Minimum 3 års erfaring med Python."] + skills[1:]),
        ("304", "Dataingeniør", "Krav AS", skills + ["Kjennskap til Terraform.", "Nyutdannede kan søke."]),
        ("305", "Dataingeniør", "Ufullstendig AS", []),
        ("100", "Systemforvalter", "Tidligere AS", skills),
        ("306", "Dataanalytiker", "Avvist AS", skills),
        ("307", "Systemforvalter!", "Tidligere AS", skills),
    ]
    candidates = [
        {"url": f"https://www.finn.no/job/ad/{number}", "title": title}
        for number, title, _, _ in ads
    ]
    pages = {
        candidate["url"]: snapshot(title, company, qualifications)
        for candidate, (_, title, company, qualifications) in zip(candidates, ads)
    }

    class Reader:
        async def read_page(self, url):
            return SimpleNamespace(title="synthetic", url=url, snapshot=pages[url])

    class Commute:
        def lookup(self, destination, today=None):
            return CommuteResult(status="ok", reason="synthetic", commute_minutes=30)

    async def evaluate(candidate, **kwargs):
        return await job_agent.evaluate_job_candidate(
            candidate, page_reader=kwargs["page_reader"], db_path=kwargs["db_path"],
            today=TODAY, commute_provider=Commute() if candidate is candidates[0] else None,
        )

    before = hashlib.sha256(isolated_data.read_bytes()).digest()
    result = asyncio.run(job_agent.run_daily_job_workflow(
        today=TODAY, db_path=isolated_data, search_service=object(), page_reader=Reader(),
        discover_candidates_func=lambda profile, **kwargs: candidates,
        evaluate_candidate_func=evaluate, load_previous_jobs_func=lambda path: [],
        verify_action_queue_job_func=None, persist_candidate_func=None,
    ))
    evaluations = [item["evaluation"] for item in result["evaluated_candidates"]]
    assert [evaluation["professional_evaluation"]["complete"] for evaluation in evaluations] == [
        True, True, True, False, False, False, False, False,
    ]
    assert job_agent._complete_evaluation(evaluations[0])
    assert evaluations[1]["filter_decisions"]["commute"]["status"] == "unknown"
    assert evaluations[2]["seniority"]["status"] == "unknown"
    assert evaluations[2]["mandatory_requirements"]["status"] == "unknown"
    details = job_agent.format_further_evaluation([
        next(item for item in result["further_evaluation"] if item["candidate"] is candidates[2])
    ])
    assert "Kompetansevurdering: fullført" in details
    assert "varighet vurderes separat" in details
    assert "Uavklarte kvalifikasjoner: Python" in details
    assert "Python" in details.split("Relevante dokumenterte ferdigheter: ", 1)[1].splitlines()[0]
    assert "Terraform" in evaluations[3]["professional_evaluation"]["unknown"]
    assert evaluations[4]["professional_evaluation"]["evidence"] == []
    assert evaluations[5]["duplicate"] and evaluations[6]["duplicate"]
    assert evaluations[6]["existing_job"]["job"]["Status"] == "Avslag"
    assert evaluations[7]["history_match"]["status"] == "possible_repost"
    assert result["republication_matches"][0]["requires_confirmation"]
    assert all(
        item["candidate"]["url"] not in {candidate["url"] for candidate in candidates[5:]}
        for item in result["recommendations"]
    )
    assert result["created_count"] == 0
    summary = job_agent.format_daily_report_summary(result, TODAY)
    for line in (
        "Kandidater funnet: 8", "Faglig fullførte vurderinger: 3",
        "Ufullstendige faglige vurderinger: 5", "Fullførte vurderinger: 1",
        "Endelig fullførte vurderinger: 1", "Ufullstendige vurderinger: 7",
        "Krever manuell vurdering: 5", "Nye anbefalinger: 1",
        "Eksisterende treff i databasen: 2", "Mulige gjenutlysninger: 1",
    ):
        assert line in summary
    assert hashlib.sha256(isolated_data.read_bytes()).digest() == before
