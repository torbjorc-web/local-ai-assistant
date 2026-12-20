import re
from datetime import date, datetime

from src.services.commute import COMPOUND_DESTINATION, TIMEZONE


_MONTHS = {
    name: number
    for number, names in enumerate(
        (
            ("januar", "jan"),
            ("februar", "feb"),
            ("mars", "mar"),
            ("april", "apr"),
            ("mai",),
            ("juni", "jun"),
            ("juli", "jul"),
            ("august", "aug"),
            ("september", "sep"),
            ("oktober", "okt"),
            ("november", "nov"),
            ("desember", "des"),
        ),
        start=1,
    )
    for name in names
}

_OSTFOLD_MUNICIPALITIES = {
    "aremark", "fredrikstad", "halden", "hvaler", "indre østfold",
    "marker", "moss", "rakkestad", "råde", "sarpsborg", "skiptvet",
}


def oslo_today() -> date:
    return datetime.now(TIMEZONE).date()


def oslo_date(value: date | datetime) -> date:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=TIMEZONE)
        return value.astimezone(TIMEZONE).date()
    return value


def parse_deadline(value) -> date | None:
    if isinstance(value, (date, datetime)):
        return oslo_date(value)
    if not isinstance(value, str) or not value.strip():
        return None

    text = value.strip().casefold()
    try:
        return oslo_date(datetime.fromisoformat(text.replace("z", "+00:00")))
    except ValueError:
        pass

    match = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", text)
    if match:
        day, month, year = (int(part) for part in match.groups())
    else:
        match = re.fullmatch(r"(\d{1,2})\.\s*([a-zæøå]+)\.?\s+(\d{4})", text)
        if not match or match.group(2) not in _MONTHS:
            return None
        day, month, year = int(match.group(1)), _MONTHS[match.group(2)], int(match.group(3))

    try:
        return date(year, month, day)
    except ValueError:
        return None


def deadline_decision(value, today: date | datetime) -> dict:
    deadline = parse_deadline(value)
    if deadline is None:
        if isinstance(value, str):
            text = value.casefold()
            if (
                re.search(r"\b(?:snarest|fortløpende|løpende)\b", text)
                and not re.search(r"\bikke\b|\d", text)
            ):
                return {"status": "rolling", "reason": "Søknader behandles løpende."}
        return {"status": "unknown", "reason": "Søknadsfristen er ikke avklart."}

    days_left = (deadline - oslo_date(today)).days
    if days_left < 0:
        return {"status": "expired", "reason": "Søknadsfristen er utløpt."}
    if days_left <= 7:
        return {"status": "approaching", "reason": "Søknadsfristen nærmer seg."}
    return {"status": "open", "reason": "Søknadsfristen er ikke utløpt."}


def seniority_decision(job_ad: dict) -> dict:
    title = str(job_ad.get("position") or "").strip().casefold()
    required = job_ad.get("required")
    texts = [
        item.casefold()
        for item in required if isinstance(item, str)
    ] if isinstance(required, list) else []
    requirements = job_ad.get("requirements")
    requirements = requirements if isinstance(requirements, list) else []
    junior_open = any(
        re.search(r"\bnyutdannede\s+(?:kan|oppfordres\s+til\s+å)\s+søke\b", text)
        and not re.search(r"\bikke\b.*\bnyutdannede\b", text)
        for text in texts
    )
    mixed_adviser = "rådgiver/seniorrådgiver" in title
    compound_role = r"[^\W\d_]+"
    senior_prefix = r"senior(?!itet(?:s|\b)|er\b)"
    junior_prefix = r"junior(?!itet(?:s|\b)|er\b)"
    mixed_senior_junior = bool(re.match(
        rf"^(?:{senior_prefix}(?:{compound_role})?"
        rf"(?:\s*/\s*|\s+(?:og|eller)\s+)"
        rf"{junior_prefix}(?:{compound_role})?"
        rf"|{junior_prefix}(?:{compound_role})?"
        rf"(?:\s*/\s*|\s+(?:og|eller)\s+)"
        rf"{senior_prefix}(?:{compound_role})?)\b",
        title,
    ))
    senior_title = bool(re.match(
        rf"^{senior_prefix}(?:[\s-]+\S|{compound_role}\b)",
        title,
    ))
    junior_title = bool(re.match(
        rf"^(?:{junior_prefix}(?:[\s-]+\S|{compound_role}\b)"
        r"|nyutdannet[\s-]+\S)",
        title,
    ))

    extensive_years = any(
        isinstance(item, dict)
        and item.get("required") is True
        and isinstance(item.get("minimum_years"), (int, float))
        and item["minimum_years"] >= 8
        for item in requirements
    )
    def requires_extensive_experience(text: str) -> bool:
        if re.search(r"\b(?:ønskelig|fordel)\b", text) or re.search(
            r"\bikke\s+(?:minimum|minst|krav)\b", text
        ):
            return False
        return bool(
            re.search(
                r"\b(?:minimum|minst|krever)\s+(?:[89]|[1-9]\d+|åtte|ni|ti)\s+års?\b",
                text,
            )
        )

    senior_requirement = any(requires_extensive_experience(text) for text in texts)
    strategic_management = any(
        "strategisk" in text
        and re.search(r"\b(?:lederansvar|personalansvar)\b", text)
        for text in texts
    )

    if mixed_senior_junior:
        if junior_open and not (extensive_years or senior_requirement or strategic_management):
            return {
                "status": "junior",
                "reason": "Blandet senior- og juniorstilling åpner for nyutdannede.",
            }
        return {
            "status": "unknown",
            "reason": "Blandet senior- og juniorstilling krever individuell vurdering.",
        }
    if mixed_adviser and junior_open and (
        extensive_years
        or strategic_management
        or any(
            requires_extensive_experience(text) and "seniorrådgiver" not in text
            for text in texts
        )
    ):
        return {
            "status": "unknown",
            "reason": "Annonsen har motstridende opplysninger om ansiennitet.",
        }
    if senior_title and not mixed_adviser:
        return {"status": "senior", "reason": "Stillingstittelen angir seniornivå."}
    if (extensive_years or senior_requirement or strategic_management) and not (
        mixed_adviser and junior_open
    ):
        return {
            "status": "senior",
            "reason": "Krav eller lederansvar tilsier et seniornivå.",
        }
    if junior_title:
        return {"status": "junior", "reason": "Stillingstittelen angir juniornivå."}
    if junior_open:
        return {"status": "junior", "reason": "Annonsen åpner for nyutdannede."}
    if any(re.search(r"\b(?:to|tre|fire|[2-4])\s+års?\s+relevant\s+erfaring\b", text) for text in texts):
        return {"status": "regular", "reason": "Annonsen beskriver ordinær erfaring."}
    return {"status": "unknown", "reason": "Ansiennitetsnivået er ikke avklart."}


def geography_decision(job_ad: dict, max_commute_minutes: int) -> tuple[dict, dict]:
    location = job_ad.get("location")
    location = " ".join(location.casefold().split()) if isinstance(location, str) else ""
    minutes = job_ad.get("commute_minutes")
    verified = isinstance(minutes, (int, float)) and not isinstance(minutes, bool) and minutes >= 0
    commute = (
        {"status": "verified", "reason": "Reisetid er oppgitt."}
        if verified
        else {"status": "unknown", "reason": "Reisetid er ikke verifisert."}
    )

    if COMPOUND_DESTINATION.search(location):
        return {
            "status": "unknown",
            "reason": "Flere arbeidssteder krever individuell vurdering.",
        }, commute

    parts = [part.strip() for part in re.split(r"[,;]", location)]
    municipality = re.sub(r"^\d{4}\s+", "", parts[0])
    municipality = re.sub(r"\s+kommune$", "", municipality)
    unambiguous_place = all(
        part in {"norge", "norway", "viken"} for part in parts[1:]
    )
    if re.search(r"(?<!\w)østfold(?!\w)", location) or (
        unambiguous_place and municipality in _OSTFOLD_MUNICIPALITIES
    ):
        return {"status": "excluded", "reason": "Arbeidsstedet ligger i Østfold."}, commute
    if not location:
        return {"status": "unknown", "reason": "Arbeidsstedet er ikke avklart."}, commute
    if unambiguous_place and municipality in {"drammen", "asker", "oslo"}:
        return {"status": "eligible", "reason": "Arbeidsstedet er prioritert."}, commute
    if verified and minutes <= max_commute_minutes:
        return {"status": "eligible", "reason": "Oppgitt reisetid er innenfor grensen."}, commute
    return {"status": "unknown", "reason": "Reisevei eller arbeidssted krever vurdering."}, commute
