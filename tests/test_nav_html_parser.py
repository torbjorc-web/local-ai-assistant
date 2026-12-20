from datetime import date

from src.services.job_advertisement import structure_job_advertisement
from src.services.job_filters import deadline_decision


_TASKS = [
    "Task 1: maintain the data platform",
    "Task 2: prepare data for analysis",
    "Task 3: improve data flows",
    "Task 4: document platform changes",
    "Task 5: support data owners",
    "Task 6: monitor data quality",
    "Task 7: manage access controls",
    "Task 8: publish approved data",
    "Task 9: collaborate across teams",
]

_QUALIFICATIONS = [
    (
        "Relevant høyere utdanning, minimum bachelorgrad. Lang og relevant "
        "arbeidserfaring kan kompensere for utdanningskravet."
    ),
    "Minimum tre års relevant arbeidserfaring.",
    (
        "For innplassering som seniorrådgiver kreves minimum fem års "
        "relevant arbeidserfaring."
    ),
    "Erfaring med moderne dataplattformer.",
    "Kunnskap om én eller flere teknologier: Python SQL",
    "Erfaring med store datamengder.",
    "Erfaring med oppsett av skyløsninger.",
    "God skriftlig og muntlig formidlingsevne på norsk.",
    "Implementering av dataintegrasjoner.",
    "Verktøy for utvikling og orkestrering av datapipelines.",
    "Bruk av CI/CD.",
    "Containerisering med Kubernetes.",
    "Håndtering av persondata.",
    "Tilgangsstyring og federering.",
]


def _li(items):
    return "".join(f"<li>{item}</li>" for item in items)


def _nav_html():
    tasks = list(_TASKS)
    tasks[2] = "Task 3: improve data flows <span>and quality</span>"
    tasks[3] = "Task 4: document changes<ul><li>with source links</li></ul>"
    qualifications = list(_QUALIFICATIONS)
    qualifications[4] = (
        "Kunnskap om én eller flere teknologier:"
        "<ul><li>Python</li><li>SQL</li></ul>"
    )
    return (
        "<!doctype html><html><head>"
        "<title>Build a better public data platform - arbeidsplassen.no</title>"
        "</head><body>"
        "<h1>Build a better public data platform</h1>"
        "<dl><dt>Stillingstittel</dt><dd>Dataingeniør</dd></dl>"
        "<p>Arbeidsgiver</p><p>Eksempeldirektorat</p>"
        "<p>Sted</p><p>Oslo</p>"
        "<p>Søk senest <span>søndag 10. januar</span></p>"
        "<h3>Arbeidsoppgaver</h3><ul>"
        + _li(tasks)
        + "</ul><h3>Kvalifikasjoner</h3>"
        "<p>Vi søker deg som har:</p><ul>"
        + _li(qualifications)
        + "</ul><h3>Ønskelige kvalifikasjoner</h3><ul>"
        "<li>Erfaring med Apache Spark er en fordel.</li>"
        "<li>Du må dokumentere erfaring med sikker drift.</li>"
        "</ul><h3>Øvrig informasjon</h3>"
        "<p>Stillingen kan på et senere tidspunkt bli underlagt krav om "
        "sikkerhetsklarering. Du må derfor være innstilt på å kunne klareres.</p>"
        "<h3>Lignende annonser</h3>"
        "<dl><dt>Stillingstittel</dt><dd>Distractor role</dd></dl>"
        "<p>Arbeidsgiver</p><p>Distractor employer</p>"
        "<h3>Arbeidsoppgaver</h3><ul><li>Related job task</li></ul>"
        "</body></html>"
    )


def _nav_personal_attributes_html():
    return (
        "<!doctype html><html><body>"
        "<h1>Dataingeniør</h1>"
        "<dl><dt>Stillingstittel</dt><dd>Dataingeniør</dd></dl>"
        "<p>Arbeidsgiver</p><p>Eksempeldirektorat</p>"
        "<p>Sted</p><p>Oslo</p>"
        "<h3>Arbeidsoppgaver</h3><ul>"
        "<li>Bygge og vedlikeholde dataløsninger.</li>"
        "</ul><h3>Kvalifikasjoner</h3>"
        "<p>Vi søker deg som har:</p><ul>"
        "<li>Relevant utdanning eller tilsvarende relevant erfaring.</li>"
        "</ul><h3>Personlige egenskaper</h3><ul>"
        "<li>Du er strukturert og samarbeidsorientert.</li>"
        "<li>Det er ønskelig at du er selvstendig.</li>"
        "<li>Du må kunne kommunisere godt på norsk.</li>"
        "<li>Du er strukturert eller samarbeidsorientert.</li>"
        "</ul></body></html>"
    )


def test_nav_html_extracts_fields_tasks_qualifications_and_unresolved_deadline():
    result = structure_job_advertisement(_nav_html())

    assert result["position"] == "Dataingeniør"
    assert result["company"] == "Eksempeldirektorat"
    assert result["location"] == "Oslo"
    assert result["deadline"] == "søndag 10. januar"
    assert len(result["work_tasks"]) == 9
    assert result["work_tasks"][2] == "Task 3: improve data flows and quality"
    assert result["work_tasks"][3] == (
        "Task 4: document changes with source links"
    )
    assert deadline_decision(
        result["deadline"], today=date(2026, 12, 19)
    )["status"] == "unknown"


def test_nav_heading_inside_task_item_preserves_single_task():
    html = (
        "<h2>Arbeidsoppgaver</h2><ul>"
        "<li><h3>Drift</h3>Vedlikeholde dataplattformen</li></ul>"
    )

    result = structure_job_advertisement(html, nav_fragment=True)

    assert result["work_tasks"] == ["Drift Vedlikeholde dataplattformen"]


def test_nav_html_uses_employer_and_location_before_position_label():
    html = (
        "<html><body>"
        "<p>Eksempeldirektorat</p><p>0580 Oslo</p>"
        "<dl><dt>Stillingstittel</dt><dd>Dataingeniør</dd></dl>"
        "<h3>Arbeidsoppgaver</h3><ul><li>Bygge datapipelines</li></ul>"
        "<h3>Kvalifikasjoner</h3><ul><li>Python</li></ul>"
        "</body></html>"
    )

    result = structure_job_advertisement(html)

    assert result["position"] == "Dataingeniør"
    assert result["company"] == "Eksempeldirektorat"
    assert result["location"] == "0580 Oslo"


def test_nav_html_preserves_and_classifies_all_qualification_points():
    result = structure_job_advertisement(_nav_html())
    group, = result["qualification_groups"]
    conditional = next(
        item for item in result["conditional_requirements"]
        if item["source_text"] == _QUALIFICATIONS[2]
    )

    assert len(_QUALIFICATIONS) == 14
    assert group["operator"] == "OR"
    assert group["source_text"] == _QUALIFICATIONS[0]
    assert conditional["source_text"] == _QUALIFICATIONS[2]
    assert _QUALIFICATIONS[1] in result["required"]
    assert _QUALIFICATIONS[1] in result["unparsed_required"]
    assert "Erfaring med Apache Spark er en fordel." in result["preferred"]
    assert "Erfaring med Apache Spark er en fordel." not in result["required"]
    assert "Du må dokumentere erfaring med sikker drift." in result["required"]
    assert "Du må dokumentere erfaring med sikker drift." not in result["preferred"]

    preserved = (
        result["required"]
        + result["preferred"]
        + result.get("unparsed_required", [])
        + [item["source_text"] for item in result["qualification_groups"]]
        + [item["source_text"] for item in result["conditional_requirements"]]
    )
    for source_text in _QUALIFICATIONS:
        assert source_text in preserved


def test_nav_future_security_clearance_is_conditional_not_currently_mandatory():
    result = structure_job_advertisement(_nav_html())
    source_text = (
        "Stillingen kan på et senere tidspunkt bli underlagt krav om "
        "sikkerhetsklarering."
    )

    assert any(
        item["conditional_requirement"]
        and source_text in item["source_text"]
        for item in result["conditional_requirements"]
    )
    assert not any(source_text in item for item in result["required"])
    assert not any(
        source_text in item for item in result.get("unparsed_required", [])
    )


def test_nav_unknown_qualification_text_is_preserved_without_becoming_preferred():
    html = (
        "<html><body><dl><dt>Stillingstittel</dt><dd>Dataingeniør</dd></dl>"
        "<p>Arbeidsgiver</p><p>Eksempeldirektorat</p>"
        "<h3>Kvalifikasjoner</h3>"
        "<div><span>Uavklart kvalifikasjonstekst</span></div>"
        "</body></html>"
    )

    result = structure_job_advertisement(html)

    assert "Uavklart kvalifikasjonstekst" in result["unparsed_required"]
    assert "Uavklart kvalifikasjonstekst" not in result["preferred"]


def test_nav_personal_attributes_are_separate_and_unclassified_text_stays_unknown():
    result = structure_job_advertisement(_nav_personal_attributes_html())
    structured = "Du er strukturert og samarbeidsorientert."
    attribute, = [
        item for item in result["personal_attributes"]
        if item["source_text"] == structured
    ]

    assert attribute["section"] == "Personlige egenskaper"
    assert attribute["required"] is None
    assert attribute["clause_text"] == structured
    assert structured not in result["required"]
    assert structured not in result["preferred"]
    assert structured not in result.get("unparsed_required", [])


def test_nav_personal_attributes_preserve_explicit_required_and_desirable_wording():
    result = structure_job_advertisement(_nav_personal_attributes_html())
    required_text = "Du må kunne kommunisere godt på norsk."
    desirable_text = "Det er ønskelig at du er selvstendig."
    attributes = {
        item["source_text"]: item
        for item in result["personal_attributes"]
    }

    assert required_text in result["required"]
    assert required_text not in result["preferred"]
    assert attributes[required_text]["required"] is True
    assert desirable_text in result["preferred"]
    assert desirable_text not in result["required"]
    assert attributes[desirable_text]["required"] is False


def test_nav_personal_attributes_do_not_create_qualification_groups():
    result = structure_job_advertisement(_nav_personal_attributes_html())

    assert len(result["qualification_groups"]) == 1
    group, = result["qualification_groups"]
    assert group["operator"] == "OR"
    assert group["source_text"] == (
        "Relevant utdanning eller tilsvarende relevant erfaring."
    )


def test_nav_personal_attributes_without_cv_evidence_do_not_recommend_apply(
    monkeypatch,
):
    from src.services import job_evaluation
    from src.services.candidate_profile import build_candidate_profile

    monkeypatch.setattr(
        job_evaluation,
        "find_existing_job",
        lambda *args, **kwargs: None,
    )
    advertisement = structure_job_advertisement(
        _nav_personal_attributes_html()
    )
    profile = build_candidate_profile("", [])

    evaluation = job_evaluation.evaluate_job_ad(
        advertisement,
        None,
        candidate_profile=profile,
        today=date(2026, 12, 19),
    )

    assert evaluation["recommendation"] != "SØK"
    assert evaluation["professional_evaluation"]["complete"] is False
    assert not any(
        match["status"] == "matched"
        for match in evaluation["professional_evaluation"]["matches"]
    )
