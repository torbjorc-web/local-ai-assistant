from __future__ import annotations

import logging
import os
import re
import tomllib
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from html import unescape
from json import JSONDecodeError
from pathlib import Path
from urllib.parse import unquote_plus, urlencode, urljoin, urlparse, urlsplit, urlunsplit

import httpx
from ollama import RequestError, ResponseError

from src.config import require_job_agent_enabled
from src.services.ego_browser import (
    EgoBrowserError,
    EgoBrowserResponseError,
    EgoBrowserService,
)
from src.services.job_readonly_reader import ReadOnlyJobPageReader
from src.services.job_network import (
    create_job_search_service,
    open_nav_request,
    readonly_network_enabled,
)
from src.services.job_database import connect_read_only, find_job_by_url, normalize_job_url
from src.services.job_filters import (
    deadline_decision,
    geography_decision,
    oslo_date,
    parse_deadline,
    seniority_decision,
)
from src.services.jobagent_timing import (
    candidate_context,
    measure,
    timed,
    timed_async,
)
from src.services.job_advertisement import (
    structure_job_advertisement,
)
from src.arbeidsplassen_feed import (
    ArbeidsplassenJobProvider,
)
from src.web_search import WebSearchService
from src.web_result_ranker import WebResultRanker


DEFAULT_JOB_SEARCH_CONFIG_PATH = (
    Path(__file__).resolve().parents[1]
    / "data"
    / "job_search.toml"
)


def _sensitive_report_key(key: str) -> bool:
    normalized = key.casefold().replace("-", "_")
    return (
        normalized in {"sig", "code", "key", "jwt", "pwd"}
        or normalized.endswith("_sig")
        or any(term in normalized for term in (
            "token", "api_key", "apikey", "access_key", "accesskey", "auth",
            "signature", "session", "password", "passwd", "secret", "credential",
        ))
    )


def sanitize_report_url(url: str) -> str:
    """Remove credentials from an output URL without changing the source URL."""
    try:
        parsed = urlsplit(url)
    except ValueError:
        return "[ugyldig URL]"
    if parsed.scheme.casefold() not in {"http", "https"} or not parsed.netloc:
        return "[ugyldig URL]"
    def decode(text):
        decoded = text
        while True:
            unquoted = unquote_plus(decoded)
            if unquoted == decoded:
                return decoded
            decoded = unquoted

    def contains_sensitive_parameter(text):
        return bool(
            re.search(r"(?i)https?://[^/\s?#]*@", text)
            or re.search(
                r"(?i)(?:\bauthorization\s*[:=]\s*basic|\bbearer)\s+\S+",
                text,
            )
        ) or any(
            _sensitive_report_key(match.group(1))
            for match in re.finditer(r"(?:^|[?&;#])([^?&;#=]+)=", text)
        )

    query = []
    for part in re.split(r"[&;]", parsed.query):
        if not part:
            continue
        decoded = decode(part)
        key = decoded.partition("=")[0]
        if not _sensitive_report_key(key) and not contains_sensitive_parameter(decoded):
            query.append(part)
    fragment = parsed.fragment
    if contains_sensitive_parameter(decode(fragment)):
        fragment = ""
    return urlunsplit((
        parsed.scheme, parsed.netloc.rsplit("@", 1)[-1], parsed.path,
        "&".join(query), fragment,
    ))


def sanitize_report_data(value):
    """Sanitize diagnostic output without mutating workflow data."""
    if isinstance(value, dict):
        private_keys = {"notes", "dateapplied", "content", "snapshot", "cv",
                        "cv_text", "candidate_profile", "description", "resume"}
        history_keys = {"jobid", "position", "companyname", "location",
                        "deadline", "joburl", "applied", "status"}
        is_history = "JobID" in value
        return {
            key: sanitize_report_data(item)
            for key, item in value.items()
            if str(key).casefold() not in private_keys
            and not _sensitive_report_key(str(key))
            and (not is_history or str(key).casefold() in history_keys)
        }
    if isinstance(value, list):
        return [sanitize_report_data(item) for item in value]
    if isinstance(value, str):
        text = re.sub(
            r"https?://[^\s\"'<>]+",
            lambda match: sanitize_report_url(match.group()),
            value,
            flags=re.IGNORECASE,
        )
        text = re.sub(
            r"""(?i)\b(authorization|proxy-authorization|auth)\s*["']?\s*[:=]\s*["']?\s*(basic|bearer)\s+[^\s,;"']+""",
            r"\1: \2 [REDACTED]",
            text,
        )
        text = re.sub(
            r"""(?i)\bbearer\s+[^\s,;"']+""",
            "Bearer [REDACTED]",
            text,
        )
        return re.sub(
            r"""(?i)\b([a-z0-9_-]*(?:token|api[_-]?key|access[_-]?key|accesskey|"""
            r"""auth|signature|session|password|passwd|secret|credential)[a-z0-9_-]*|"""
            r"""(?:[a-z0-9]+[_-])*sig|code|key|jwt|pwd)\s*[:=]\s*"""
            r"""(?:"[^"]*"|'[^']*'|[^\s&;,]+)""",
            r"\1=[REDACTED]",
            text,
        )
    return value


def _history_details(job: dict) -> dict:
    return {
        key: job[key]
        for key in ("JobID", "Position", "CompanyName", "Status", "Applied")
        if key in job
    }


def _record_candidate_sources(candidate: dict, *sources: str) -> None:
    existing = candidate.setdefault("sources", [])
    for source in sources:
        if source and source not in existing:
            existing.append(source)


def load_job_search_profile(config_path) -> dict:
    with open(config_path, "rb") as config_file:
        profile = tomllib.load(config_file)

    preferred_roles = profile.get(
        "preferred_roles"
    )

    if not isinstance(preferred_roles, list):
        raise ValueError(
            "preferred_roles must be a list"
        )

    preferred_locations = profile.get(
        "preferred_locations"
    )

    if not isinstance(preferred_locations, list):
        raise ValueError(
            "preferred_locations must be a list"
        )

    excluded_locations = profile.get(
        "excluded_locations"
    )

    if not isinstance(excluded_locations, list):
        raise ValueError(
            "excluded_locations must be a list"
        )

    max_commute_minutes = profile.get(
        "max_commute_minutes"
    )

    if not isinstance(max_commute_minutes, int):
        raise ValueError(
            "max_commute_minutes must be an integer"
        )

    if max_commute_minutes < 0:
        raise ValueError(
            "max_commute_minutes must not be negative"
        )

    return profile


def get_job_profile() -> dict:
    return {
        "preferred_roles": [
            "systemforvalter",
            "applikasjonsforvalter",
            "power_bi",
            "microsoft_365",
            "azure",
        ],
        "preferred_locations": [
            "Drammen",
            "Asker",
            "Oslo",
        ],
        "excluded_locations": [
            "Østfold",
        ],
        "max_commute_minutes": 65,
    }


def should_reject_job(
    job: dict,
    today=None,
) -> bool:
    return (
        seniority_decision(job)["status"] == "senior"
        or geography_decision(job, get_job_profile()["max_commute_minutes"])[0]["status"]
        == "excluded"
        or (
            today is not None
            and deadline_decision(job.get("deadline"), today)["status"] == "expired"
        )
    )


def get_job_score_weights() -> dict[str, int]:
    return {
        "professional_match": 30,
        "requirements_match": 15,
        "energy_match": 15,
        "accommodation_potential": 10,
        "commute": 10,
        "career_value": 10,
        "technology_communication": 5,
        "deadline_priority": 5,
    }


def calculate_job_score(scores: dict[str, int]) -> int:
    weights = get_job_score_weights()

    for name, score in scores.items():
        max_score = weights[name]

        if score < 0:
            raise ValueError(
                f"{name} cannot be negative"
            )

        if score > max_score:
            raise ValueError(
                f"{name} cannot exceed {max_score}"
            )

    return sum(scores.values())


def calculate_known_job_score(
    scores: dict[str, int],
) -> dict[str, int]:
    weights = get_job_score_weights()

    raw_score = 0
    known_weight = 0

    for name, score in scores.items():
        max_score = weights[name]

        if score < 0:
            raise ValueError(
                f"{name} cannot be negative"
            )

        if score > max_score:
            raise ValueError(
                f"{name} cannot exceed {max_score}"
            )

        raw_score += score
        known_weight += max_score

    job_score = (
        round(raw_score * 100 / known_weight)
        if known_weight
        else 0
    )

    return {
        "raw_score": raw_score,
        "known_weight": known_weight,
        "job_score": job_score,
    }


def recommend_job(
    job_score: int,
    commute_minutes: int | None = None,
) -> str:
    if (
        commute_minutes is not None
        and commute_minutes
        > get_job_profile()["max_commute_minutes"]
    ):
        return "VURDER"

    if job_score >= 80:
        return "SØK"

    if job_score >= 60:
        return "VURDER"

    return "STYR UNNA"


def calculate_confidence_score(
    known_fields: dict[str, bool],
) -> int:
    weights = get_job_score_weights()

    known_weight = sum(
        weights[name]
        for name, is_known in known_fields.items()
        if is_known
    )

    return known_weight




def get_job_database_path():
    import os
    from pathlib import Path

    try:
        db_path = os.environ["JOB_AGENT_DB_PATH"]
    except KeyError as exc:
        raise ValueError(
            "Job database path is not configured"
        ) from exc

    return Path(db_path)


def load_withdrawn_applied_jobs(db_path) -> list[dict]:
    import sqlite3

    con = sqlite3.connect(
        f"{Path(db_path).resolve().as_uri()}?mode=ro",
        uri=True,
    )
    con.row_factory = sqlite3.Row

    try:
        rows = con.execute(
            """
            SELECT JobID, Position, CompanyName, Location, JobURL
            FROM Jobs
            WHERE Applied = 1
              AND LOWER(Notes) LIKE '%trukket av arbeidsgiver%'
            """
        ).fetchall()

        return [
            {
                "id": row["JobID"],
                "title": row["Position"],
                "employer": row["CompanyName"],
                "location": row["Location"],
                "url": row["JobURL"],
                "status": "withdrawn",
                "application_status": "applied",
            }
            for row in rows
        ]
    finally:
        con.close()


def find_jobs_by_text(
    db_path,
    query: str | None = None,
    position: str | None = None,
    company: str | None = None,
) -> list[dict]:
    import sqlite3

    query = (query or "").strip()
    position = (position or "").strip()
    company = (company or "").strip()

    if not query and not position and not company:
        return []

    conditions = []
    parameters = []

    job_id_query = None
    if query:
        match = re.fullmatch(
            r"JobID\s+(\d+)",
            query,
            flags=re.IGNORECASE,
        )
        if match:
            job_id_query = match.group(1)

    if query:
        pattern = f"%{query}%"
        conditions.append(
            "(Position LIKE ? COLLATE NOCASE "
            "OR CompanyName LIKE ? COLLATE NOCASE "
            "OR CAST(JobID AS TEXT) = ?)"
        )
        parameters.extend(
            [
                pattern,
                pattern,
                job_id_query or query,
            ]
        )

    if position:
        conditions.append(
            "Position LIKE ? COLLATE NOCASE"
        )
        parameters.append(f"%{position}%")

    if company:
        conditions.append(
            "CompanyName LIKE ? COLLATE NOCASE"
        )
        parameters.append(f"%{company}%")

    where_clause = " AND ".join(conditions)

    with closing(connect_read_only(db_path)) as connection:
        connection.row_factory = sqlite3.Row

        rows = connection.execute(
            f"""
            SELECT
                JobID,
                Position,
                CompanyName,
                Applied,
                Status,
                DateApplied
            FROM jobs
            WHERE {where_clause}
            ORDER BY JobID DESC
            """,
            parameters,
        ).fetchall()

    return [
        dict(row)
        for row in rows
    ]


def mark_job_as_applied(
    db_path,
    job_id: int,
    date_applied: str | None = None,
) -> dict:
    import sqlite3

    db_uri = f"{Path(db_path).resolve().as_uri()}?mode=rw"
    with sqlite3.connect(db_uri, uri=True) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute(
            """
            UPDATE jobs
            SET Applied = 1,
                Status = 'Søkt',
                DateApplied = COALESCE(?, date('now'))
            WHERE JobID = ?
            """,
            (date_applied, job_id),
        )
        row = connection.execute(
            """
            SELECT JobID, Applied, Status, DateApplied
            FROM jobs
            WHERE JobID = ?
            """,
            (job_id,),
        ).fetchone()

    if row is None:
        raise ValueError(f"job not found: {job_id}")

    return dict(row)


def add_job_candidate(
    db_path,
    position: str,
    company_name: str,
    location: str | None = None,
    deadline: str | None = None,
    job_url: str | None = None,
) -> dict:
    import sqlite3

    if hasattr(deadline, "isoformat"):
        deadline = deadline.isoformat()

    db_uri = f"{Path(db_path).resolve().as_uri()}?mode=rw"
    with sqlite3.connect(db_uri, uri=True) as connection:
        connection.row_factory = sqlite3.Row

        if job_url is not None:
            duplicate = connection.execute(
                """
                SELECT JobID
                FROM jobs
                WHERE JobURL = ?
                """,
                (job_url,),
            ).fetchone()

            if duplicate is not None:
                raise ValueError(
                    f"duplicate job: {job_url}"
                )

        cursor = connection.execute(
            """
            INSERT INTO jobs (
                Position,
                CompanyName,
                Location,
                Deadline,
                JobURL,
                Applied,
                Status
            )
            VALUES (?, ?, ?, ?, ?, 0, 'Vurderes')
            """,
            (
                position,
                company_name,
                location,
                deadline,
                job_url,
            ),
        )

        row = connection.execute(
            """
            SELECT
                JobID,
                Position,
                CompanyName,
                Location,
                Deadline,
                JobURL,
                Applied,
                Status
            FROM jobs
            WHERE JobID = ?
            """,
            (cursor.lastrowid,),
        ).fetchone()

    return dict(row)


def calculate_action_queue_days_ahead(today) -> int:
    weekday = today.weekday()

    if weekday in (3, 4):
        return 3

    return 2


def get_job_action_queue(
    db_path,
    today,
) -> list[dict]:
    import sqlite3
    from datetime import date

    days_ahead = calculate_action_queue_days_ahead(today)

    deadline_limit = date.fromordinal(
        today.toordinal() + days_ahead
    )

    with closing(connect_read_only(db_path)) as connection:
        connection.row_factory = sqlite3.Row

        rows = connection.execute(
            """
            SELECT
                JobID,
                Position,
                CompanyName,
                Deadline,
                JobURL,
                Applied,
                Status,
                Notes,
                Priority
            FROM jobs
            WHERE Applied = 0
              AND Status = 'Vurderes'
            """
        ).fetchall()

    result = []

    for row in rows:
        item = dict(row)
        notes = str(item.get("Notes") or "")
        is_asap = "snarest" in notes.lower()

        if is_asap:
            result.append(item)
            continue

        if item["Deadline"] is None:
            continue

        deadline = date.fromisoformat(
            item["Deadline"]
        )

        job_deadline_limit = deadline_limit

        if item.get("Priority") == "Høy":
            job_deadline_limit = date.fromordinal(
                today.toordinal() + 8
            )

        if today <= deadline <= job_deadline_limit:
            result.append(item)

    result.sort(
        key=lambda item: (
            item["Deadline"] is not None,
            item["Deadline"] or "",
        )
    )

    return result


def get_candidate_cv_path():
    import os
    from pathlib import Path

    try:
        cv_path = os.environ["JOB_AGENT_CV_PATH"]
    except KeyError as exc:
        raise ValueError(
            "Candidate CV path is not configured"
        ) from exc

    return Path(cv_path)


def calculate_professional_match(
    requirement_match: dict,
) -> int | None:
    matched = requirement_match["matched"]
    unknown = requirement_match["unknown"]
    partial = requirement_match.get("partial", [])

    if matched and not unknown and not partial:
        return 30

    return None


def is_professional_match_known(
    requirement_match: dict,
) -> bool:
    return not bool(
        requirement_match["unknown"]
        or requirement_match.get("partial", [])
    )


def calculate_technology_communication_match(
    job_ad: dict,
) -> int:
    requirements = job_ad.get("requirements", [])
    communication = job_ad.get("communication", [])

    has_technology = bool(requirements)
    has_communication = bool(communication)

    if has_technology and has_communication:
        return 5

    return 0


def calculate_deadline_priority(
    job: dict,
    today,
) -> int | None:
    deadline = parse_deadline(job.get("deadline"))
    if deadline is None:
        return None

    days_left = (deadline - oslo_date(today)).days

    if 0 <= days_left <= 7:
        return 5

    return 0


def calculate_commute_score(
    job: dict,
) -> int | None:
    commute_minutes = job.get("commute_minutes")

    if commute_minutes is None:
        return None

    max_commute_minutes = get_job_profile()[
        "max_commute_minutes"
    ]

    if commute_minutes <= max_commute_minutes:
        return 10

    return 0


def calculate_public_transport_match(
    travel_minutes: int | None,
    max_minutes: int = 65,
) -> str:
    if travel_minutes is None:
        return "Uavklart"

    if travel_minutes <= max_minutes:
        return "God"

    return "For lang"


def calculate_requirements_match(
    requirement_match: dict,
) -> int | None:
    matched = requirement_match["matched"]
    unknown = requirement_match["unknown"]
    partial = requirement_match.get("partial", [])

    if matched and not unknown and not partial:
        return 15

    return None


def is_requirements_match_known(
    requirement_match: dict,
) -> bool:
    return not bool(
        requirement_match["unknown"]
        or requirement_match.get("partial", [])
    )


def default_job_search_profile(
    config_path=None,
) -> dict:
    if config_path is None:
        config_path = DEFAULT_JOB_SEARCH_CONFIG_PATH

    if config_path.exists():
        return load_job_search_profile(config_path)

    return {
        "preferred_roles": [
            "applikasjonsforvalter",
            "systemforvalter",
            "IT-rådgiver",
            "digitaliseringsrådgiver",
            "Power BI",
            "dataanalyse",
            "product data",
            "data engineer",
            "teknisk applikasjonsstøtte",
            "teknisk systemstøtte",
            "Microsoft 365",
            "Entra",
            "Azure",
            "junior cloud",
            "dokumentforvalter",
            "dokumentasjonsforvalter",
            "digital dokumentforvaltning",
            "saksbehandlingssystem",
            "arkivsystem",
            "masterdata",
            "produktdata",
        ],
        "preferred_locations": [
            "Drammen",
            "Asker",
            "Oslo",
        ],
        "max_commute_minutes": get_job_profile()[
            "max_commute_minutes"
        ],
    }


def build_republication_search_queries(
    previous_jobs: list[dict],
) -> list[str]:
    queries = []

    for job in previous_jobs:
        if (
            job.get("status") != "withdrawn"
            or job.get("application_status") != "applied"
        ):
            continue

        title = (job.get("title") or "").strip()
        employer = (job.get("employer") or "").strip()

        if not title or not employer:
            continue

        query = f"{title} {employer}"

        if query not in queries:
            queries.append(query)

    return queries


def build_job_search_queries(
    profile: dict,
    *,
    include_locations: bool = True,
) -> list[str]:
    roles = profile.get("preferred_roles", [])

    if not include_locations:
        return list(roles)

    locations = profile.get("preferred_locations", [])

    if not roles or not locations:
        return []

    return [
        f"{role} {location}"
        for location in locations
        for role in roles
    ]


DIRECT_FINN_MAX_CANDIDATES_PER_QUERY = 10
MAX_DIRECT_FINN_REQUESTS = 24
MAX_FINN_FALLBACK_REQUESTS = 4


def build_direct_finn_result_page_requests(
    profile: dict,
    *,
    max_requests: int = MAX_DIRECT_FINN_REQUESTS,
) -> list[dict]:
    max_requests = min(max_requests, MAX_DIRECT_FINN_REQUESTS)
    if max_requests <= 0:
        return []
    roles = list(dict.fromkeys(
        role.casefold() for role in profile.get("preferred_roles", [])
    ))
    original_roles = {
        role.casefold(): role for role in reversed(profile.get("preferred_roles", []))
    }
    roles = [original_roles[role] for role in roles]
    locations = list(dict.fromkeys(
        location.casefold() for location in profile.get("preferred_locations", [])
    ))
    original_locations = {
        location.casefold(): location
        for location in reversed(profile.get("preferred_locations", []))
    }
    locations = [original_locations[location] for location in locations]

    def evenly_spaced(indexes, count):
        if not count:
            return []
        if count == 1:
            return [indexes[0]]
        return [
            indexes[round(index * (len(indexes) - 1) / (count - 1))]
            for index in range(count)
        ]

    if len(roles) * (1 + len(locations)) <= max_requests:
        queries = list(roles)
        queries.extend(
            f"{role} {location}" for role in roles for location in locations
        )
    else:
        location_reserve = min(len(locations), max_requests) if roles else 0
        generic_count = min(len(roles), max_requests - location_reserve)
        if generic_count < len(roles):
            leading = (generic_count + 1) // 2
            generic_indexes = list(range(leading)) + evenly_spaced(
                list(range(leading, len(roles))), generic_count - leading
            )
        else:
            generic_indexes = list(range(generic_count))
        queries = [roles[index] for index in generic_indexes]
        remaining = max_requests - len(queries)
        if roles and locations and remaining:
            missing = [
                index for index in range(len(roles))
                if index not in generic_indexes
            ]
            missing_count = min(len(missing), remaining)
            indexes = evenly_spaced(missing, missing_count)
            other_count = min(len(generic_indexes), remaining - missing_count)
            indexes.extend(evenly_spaced(generic_indexes, other_count))
            queries.extend(
                f"{roles[role_index]} {locations[index % len(locations)]}"
                for index, role_index in enumerate(indexes)
            )
            queries.extend(
                f"{role} {location}" for role in roles for location in locations
            )

    requests = []
    seen_queries = set()

    for query in queries:
        key = query.casefold()

        if key in seen_queries:
            continue

        seen_queries.add(key)
        requests.append(
            {
                "query": query,
                "page_url": (
                    "https://www.finn.no/job/search?"
                    + urlencode({"q": query})
                ),
                "max_candidates": (
                    DIRECT_FINN_MAX_CANDIDATES_PER_QUERY
                ),
            }
        )

        if len(requests) >= max_requests:
            break

    return requests


def find_job_advertisement(
    position: str,
    company: str,
    search_service,
) -> dict:
    query = f"{position.strip()} {company.strip()}".strip()

    search_results = search_service.search(query)

    candidates = [
        result
        for result in search_results
        if is_job_source_url(result.url)
    ]

    if not candidates:
        job_query = (
            f'jobb stilling {company.strip()} '
            f'"{position.strip()}"'
        )

        candidates = [
            result
            for result in search_service.search(
                job_query
            )
            if is_job_source_url(result.url)
        ]

    if not candidates:
        fallback_query = f"site:finn.no/job {query}"

        candidates = [
            result
            for result in search_service.search(
                fallback_query
            )
            if is_job_source_url(result.url)
        ]

    ranked_results = WebResultRanker().rank(
        candidates,
        query=query,
        current_information=True,
        max_results=len(candidates),
    )

    normalized_position = position.strip().casefold()

    def normalized_result_title(result):
        title = result.title.strip().casefold()

        suffix = " - arbeidsplassen.no"
        if title.endswith(suffix):
            title = title.removesuffix(suffix).strip()

        return title

    ranked_results.sort(
        key=lambda result: (
            normalized_result_title(result)
            != normalized_position
        )
    )

    preferred = None

    if ranked_results:
        result = ranked_results[0]
        preferred = {
            "title": result.title,
            "url": result.url,
            "content": result.content,
        }

    return {
        "query": query,
        "preferred": preferred,
        "alternatives": [
            {
                "title": result.title,
                "url": result.url,
                "content": result.content,
            }
            for result in ranked_results[1:]
        ],
    }


def search_jobs(
    profile: dict,
    search_service,
    db_path=None,
    diagnostics=None,
    result_page_discovery_func=None,
    result_page_requests=None,
) -> list:
    queries = build_job_search_queries(profile)
    verified_domains = get_verified_discovery_domains(profile)

    results = []
    seen_urls = set()
    seen_result_pages = set()
    search_results_count = 0
    source_url_rejected = 0
    source_url_rejected_samples = []
    url_duplicates = 0
    database_duplicates = 0
    errors = []
    failed_queries = []
    attempted_queries = []
    history_matches = []

    searches = (
        (query, search_query, is_general)
        for query in queries
        for search_query, is_general in (
            (f"!duckduckgo site:finn.no/job {query}", False),
            (query, True),
        )
    )

    for query, search_query, is_general in searches:
        try:
            attempted_queries.append(search_query)
            with measure("searxng_search"):
                search_results = search_service.search(search_query)
            if not search_results and not is_general:
                search_query = f"!google site:finn.no/job {query}"
                attempted_queries.append(search_query)
                with measure("searxng_search"):
                    search_results = search_service.search(search_query)
        except (
            RuntimeError,
            OSError,
            JSONDecodeError,
            RequestError,
            ResponseError,
            httpx.HTTPError,
        ) as error:
            logging.getLogger(__name__).warning(
                "Job search query %r failed: %s",
                sanitize_report_data(search_query),
                type(error).__name__,
            )
            errors.append(f"searxng: {type(error).__name__}")
            failed_queries.append(query)
            continue

        if not search_results and is_general:
            retry_query = f"jobb stilling {query}"

            try:
                attempted_queries.append(retry_query)
                with measure("searxng_search"):
                    search_results = search_service.search(
                        retry_query
                    )
            except (
                RuntimeError,
                OSError,
                JSONDecodeError,
                RequestError,
                ResponseError,
                httpx.HTTPError,
            ) as error:
                logging.getLogger(__name__).warning(
                    "Job context search query %r failed: %s",
                    sanitize_report_data(retry_query),
                    type(error).__name__,
                )
                errors.append(f"searxng: {type(error).__name__}")
                failed_queries.append(query)
                continue

        search_results_count += len(search_results)

        direct_results_for_query = 0
        finn_result_pages = []

        for result in search_results:
            if is_finn_job_search_url(result.url):
                finn_result_pages.append(result)
                continue

            if not (
                is_job_source_url(result.url)
                or is_allowed_discovery_url(
                    result.url,
                    verified_domains=verified_domains,
                )
            ):
                source_url_rejected += 1
                if len(source_url_rejected_samples) < 10:
                    source_url_rejected_samples.append(
                        {
                            "title": result.title,
                            "url": sanitize_report_url(result.url),
                        }
                    )
                continue

            url_key = normalize_job_url(result.url)
            if url_key in seen_urls:
                url_duplicates += 1
                continue

            seen_urls.add(url_key)

            existing = find_job_by_url(db_path, result.url) if db_path is not None else None
            if existing is not None:
                database_duplicates += 1
                if "JobID" in existing:
                    history_matches.append(_history_details(existing))
                continue

            results.append(
                {
                    "query": query,
                    "title": result.title,
                    "url": result.url,
                    "content": result.content,
                }
            )
            direct_results_for_query += 1

        if (
            direct_results_for_query == 0
            and finn_result_pages
            and (
                result_page_requests is not None
                or result_page_discovery_func is not None
            )
        ):
            result_page_key = (query, finn_result_pages[0].url)
            if result_page_key in seen_result_pages:
                finn_result_pages = []
            else:
                seen_result_pages.add(result_page_key)

        if (
            direct_results_for_query == 0
            and finn_result_pages
            and result_page_requests is not None
        ):
            result_page = finn_result_pages[0]

            result_page_requests.append(
                {
                    "query": query,
                    "page_url": result_page.url,
                    "max_candidates": 10,
                }
            )

        if (
            direct_results_for_query == 0
            and finn_result_pages
            and result_page_discovery_func is not None
        ):
            result_page = finn_result_pages[0]

            try:
                discovered = result_page_discovery_func(
                    query=query,
                    page_url=result_page.url,
                    max_candidates=10,
                )
            except (
                RuntimeError,
                OSError,
                JSONDecodeError,
                RequestError,
                ResponseError,
                httpx.HTTPError,
            ) as error:
                logging.getLogger(__name__).warning(
                    "FINN result-page discovery failed "
                    "for %r: %s",
                    sanitize_report_url(result_page.url),
                    type(error).__name__,
                )
                errors.append(f"finn: {type(error).__name__}")
                discovered = []

            for candidate in discovered:
                url = candidate.get("url")

                if not url or not is_job_source_url(url):
                    continue

                url_key = normalize_job_url(url)
                if url_key in seen_urls:
                    url_duplicates += 1
                    continue

                seen_urls.add(url_key)

                existing = find_job_by_url(db_path, url) if db_path is not None else None
                if existing is not None:
                    database_duplicates += 1
                    if "JobID" in existing:
                        history_matches.append(_history_details(existing))
                    continue

                results.append(candidate)

    if diagnostics is not None:
        diagnostics.update(
            {
                "search_results": search_results_count,
                "source_url_rejected": source_url_rejected,
                "source_url_rejected_samples": (
                    source_url_rejected_samples
                ),
                "url_duplicates": url_duplicates,
                "database_duplicates": database_duplicates,
                "returned": len(results),
            }
        )
        if errors:
            diagnostics["errors"] = errors
            diagnostics["failed_queries"] = failed_queries
        if history_matches and result_page_requests is not None:
            diagnostics["history_matches"] = history_matches
        if result_page_requests is not None:
            diagnostics["attempted_queries"] = attempted_queries
        safe_diagnostics = sanitize_report_data(diagnostics)
        diagnostics.clear()
        diagnostics.update(safe_diagnostics)

    return results


def get_preferred_advertisement_url(
    advertisement: dict,
) -> str | None:
    preferred = advertisement.get("preferred")

    if not isinstance(preferred, dict):
        return None

    url = preferred.get("url")

    if not isinstance(url, str) or not url:
        return None

    return url


@timed("discovery")
def discover_job_candidates(
    profile: dict,
    *,
    search_service,
    arbeidsplassen_provider=None,
    search_jobs_func=search_jobs,
    db_path=None,
    diagnostics=None,
    result_page_requests=None,
) -> list:
    candidates = []
    seen_urls = set()
    verified_domains = get_verified_discovery_domains(profile)

    arbeidsplassen_candidates = []
    arbeidsplassen_database_duplicates = 0
    history_matches = []
    arbeidsplassen_provider_diagnostics = (
        {} if diagnostics is not None else None
    )

    if arbeidsplassen_provider is not None:
        try:
            with measure("arbeidsplassen_request"):
                arbeidsplassen_candidates = (
                    arbeidsplassen_provider.fetch_feed(
                        profile=profile,
                        diagnostics=arbeidsplassen_provider_diagnostics,
                    )
                )
        except (
            RuntimeError,
            ValueError,
            OSError,
            JSONDecodeError,
            RequestError,
            ResponseError,
        ) as error:
            logging.getLogger(__name__).warning(
                "Arbeidsplassen feed query failed: %s",
                type(error).__name__,
            )
            if diagnostics is not None:
                diagnostics["arbeidsplassen_error"] = type(error).__name__

    arbeidsplassen_before_database_filter = len(
        arbeidsplassen_candidates
    )

    if db_path is not None:
        filtered_candidates = []

        for candidate in arbeidsplassen_candidates:
            existing = find_job_by_url(db_path, candidate["url"])
            if existing is not None:
                arbeidsplassen_database_duplicates += 1
                if "JobID" in existing:
                    history_matches.append(_history_details(existing))
                continue

            filtered_candidates.append(candidate)

        arbeidsplassen_candidates = filtered_candidates

    web_diagnostics = (
        {} if diagnostics is not None else None
    )
    search_kwargs = {
        "search_service": search_service,
        "db_path": db_path,
        "diagnostics": web_diagnostics,
    }

    fallback_requests = []
    if (
        result_page_requests is not None
        and search_jobs_func is search_jobs
    ):
        search_kwargs["result_page_requests"] = (
            fallback_requests
        )

    web_candidates = search_jobs_func(
        profile,
        **search_kwargs,
    )
    if web_diagnostics is not None:
        history_matches.extend(web_diagnostics.pop("history_matches", []))
        attempted_queries = web_diagnostics.pop("attempted_queries", None)
    else:
        attempted_queries = None
    if diagnostics is not None and attempted_queries is not None:
        diagnostics["search_queries_attempted"] = attempted_queries

    if result_page_requests is not None and search_jobs_func is search_jobs:
        available = max(0, MAX_DIRECT_FINN_REQUESTS - len(result_page_requests))
        all_direct = build_direct_finn_result_page_requests(profile)
        seen_pages = {
            normalize_job_url(request["page_url"])
            for request in result_page_requests + all_direct
        }
        fallback = []
        for request in fallback_requests:
            key = normalize_job_url(request["page_url"])
            if key not in seen_pages:
                seen_pages.add(key)
                fallback.append(request)
        reserve = min(MAX_FINN_FALLBACK_REQUESTS, len(fallback), available)
        if available > reserve:
            if available == MAX_DIRECT_FINN_REQUESTS and not reserve:
                direct = all_direct
            else:
                direct = build_direct_finn_result_page_requests(
                    profile, max_requests=available - reserve
                )
        else:
            direct = []
        seen_pages = {
            normalize_job_url(request["page_url"]) for request in result_page_requests
        }
        for request in direct + fallback[:reserve] + all_direct:
            key = normalize_job_url(request["page_url"])
            if key in seen_pages:
                continue
            if len(result_page_requests) >= MAX_DIRECT_FINN_REQUESTS:
                break
            seen_pages.add(key)
            result_page_requests.append(request)
        if diagnostics is not None:
            selected = {request["query"].casefold() for request in result_page_requests}
            potential = list(profile.get("preferred_roles", []))
            potential.extend(
                f"{role} {location}"
                for role in profile.get("preferred_roles", [])
                for location in profile.get("preferred_locations", [])
            )
            potential.extend(request["query"] for request in fallback)
            diagnostics["finn_budget"] = {
                "limit": MAX_DIRECT_FINN_REQUESTS,
                "planned": len(result_page_requests),
                "skipped_queries": list(dict.fromkeys(
                    query for query in potential if query.casefold() not in selected
                )) if len(result_page_requests) >= MAX_DIRECT_FINN_REQUESTS else [],
            }

    if diagnostics is not None:
        diagnostics["arbeidsplassen"] = {
            **arbeidsplassen_provider_diagnostics,
            "before_database_filter": (
                arbeidsplassen_before_database_filter
            ),
            "database_duplicates": (
                arbeidsplassen_database_duplicates
            ),
            "returned": len(arbeidsplassen_candidates),
        }
        diagnostics["web"] = {
            **web_diagnostics,
            "returned": len(web_candidates),
        }

    url_duplicates = 0
    candidates_by_url = {}

    with measure("candidate_normalization"):
        for candidate in (
            arbeidsplassen_candidates
            + web_candidates
        ):
            url = candidate.get("url")

            if url:
                parsed_url = urlparse(url)
                is_nav_feed_url = (
                    candidate.get("source") == "arbeidsplassen"
                    and parsed_url.scheme == "https"
                    and parsed_url.hostname == "pam-stilling-feed.nav.no"
                    and parsed_url.path.startswith("/api/v1/feedentry/")
                )
                if not (
                    is_nav_feed_url
                    or is_job_source_url(url)
                    or is_allowed_discovery_url(
                        url,
                        verified_domains=verified_domains,
                    )
                ):
                    logging.getLogger(__name__).warning(
                        "Rejected unverified discovery URL: %r",
                        sanitize_report_url(url),
                    )
                    continue

            url_key = normalize_job_url(url) if url else None
            if url_key and url_key in seen_urls:
                url_duplicates += 1
                first = candidates_by_url[url_key]
                _record_candidate_sources(
                    first, first.get("source") or "searxng",
                    candidate.get("source") or "searxng",
                )
                continue

            if url_key:
                seen_urls.add(url_key)
                candidates_by_url[url_key] = candidate

            candidates.append(candidate)

    if diagnostics is not None:
        diagnostics["combined"] = {
            "url_duplicates": url_duplicates,
            "accepted": len(candidates),
        }
        if history_matches:
            diagnostics["history_matches"] = history_matches
        safe_diagnostics = sanitize_report_data(diagnostics)
        diagnostics.clear()
        diagnostics.update(safe_diagnostics)

    return candidates


@timed_async("advertisement_read")
async def read_job_page(
    candidate: dict,
    page_reader,
) -> dict:
    page = await page_reader.read_page(
        candidate["url"],
    )

    return {
        "title": page.title,
        "url": page.url,
        "snapshot": page.snapshot,
    }


@timed("advertisement_parsing")
def structure_job_page(
    page: dict,
) -> dict:
    snapshot = page.get("snapshot")

    if not isinstance(snapshot, str) or not snapshot.strip():
        raise ValueError(
            "Page snapshot does not contain verifiable "
            "job advertisement content"
        )

    job_ad = structure_job_advertisement(
        snapshot,
    )

    if not job_ad.get("position"):
        raise ValueError(
            "Page snapshot does not contain verifiable "
            "job advertisement content"
        )

    job_ad["url"] = page["url"]

    return job_ad


async def verify_action_queue_job(
    job: dict,
    page_reader,
) -> dict:
    job_url = job.get("JobURL")

    if not job_url:
        return {
            "verified": False,
            "active": False,
        }

    candidate = {
        "title": job.get("Position"),
        "url": job_url,
    }

    page = await read_job_page(
        candidate,
        page_reader=page_reader,
    )

    snapshot = str(page.get("snapshot") or "").lower()

    inactive_markers = (
        '"adstatus","inactive"',
        r'\"adstatus\",\"inactive\"',
        '"adstatus": "inactive"',
        '"adstatus":"inactive"',
        "annonsen er ikke lenger aktiv",
        "stillingen kan være besatt eller utløpt",
    )

    if any(
        marker in snapshot
        for marker in inactive_markers
    ):
        return {
            "verified": False,
            "active": False,
        }

    try:
        structure_job_page(page)
    except ValueError:
        return {
            "verified": False,
            "active": False,
        }

    return {
        "verified": True,
        "active": True,
    }


def _unverified_job_evaluation(reason: str) -> dict:
    unknown = {"status": "unknown", "reason": reason}
    return {
        "verified": False,
        "continue_evaluation": False,
        "professional_match": None,
        "requirements_match": None,
        "mandatory_requirements": {**unknown, "matches": []},
        "seniority": dict(unknown),
        "commute": None,
        "energy_match": None,
        "recommendation": None,
        "reasoning": reason,
        "professional_evaluation": {
            "complete": False, "reason": reason, "evidence": [], "unknown": [], "matches": [],
        },
        "filter_decisions": {"seniority": dict(unknown), "commute": dict(unknown)},
        "assessment_status": {
            name: dict(unknown)
            for name in ("professional_match", "requirements_match", "energy_match")
        },
    }


async def evaluate_job_candidate(
    candidate: dict,
    page_reader,
    db_path,
    candidate_profile: dict | None = None,
    today=None,
    commute_provider=None,
) -> dict:
    from src.services.job_evaluation import evaluate_job_ad

    page = await read_job_page(
        candidate,
        page_reader=page_reader,
    )

    try:
        job_ad = structure_job_page(page)
    except ValueError:
        return _unverified_job_evaluation(
            "Annonseteksten kunne ikke verifiseres."
        )

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
        candidate_profile=candidate_profile,
        today=today,
        commute_provider=commute_provider,
    )
    result["verified"] = True
    return result


async def evaluate_arbeidsplassen_candidate(
    candidate: dict,
    arbeidsplassen_provider,
    db_path,
    candidate_profile: dict | None = None,
    today=None,
    commute_provider=None,
) -> dict:
    from src.services.job_evaluation import evaluate_job_ad
    from src.services.job_advertisement import (
        structure_job_advertisement,
    )

    with measure("advertisement_read"):
        job_ad = arbeidsplassen_provider.fetch_job_ad(
            candidate
        )

    if not isinstance(job_ad, dict):
        return _unverified_job_evaluation(
            "Annonseteksten kunne ikke hentes."
        )

    job_ad = dict(job_ad)
    description = job_ad.get("description")
    structured_job_ad = {}

    if isinstance(description, str) and description.strip():
        with measure("advertisement_parsing"):
            structured_job_ad = structure_job_advertisement(
                description, nav_fragment=True,
            )

        for field in (
            "position",
            "company",
            "location",
            "deadline",
        ):
            if not job_ad.get(field):
                job_ad[field] = structured_job_ad.get(field)

        for field in (
            "required",
            "requirements",
            "unparsed_required",
            "requirements_coverage_uncertain",
            "qualification_groups",
            "conditional_requirements",
            "preferred",
            "communication",
            "work_tasks",
        ):
            existing = job_ad.get(field, [])
            if existing is None:
                existing = []
            if not isinstance(existing, list):
                raise ValueError(
                    f"Arbeidsplassen job ad {field} must be a list."
                )

            parsed = structured_job_ad.get(field, [])
            job_ad[field] = existing + [
                item
                for item in parsed
                if item not in existing
            ]

        grouped_texts = {
            group["source_text"]
            for group in structured_job_ad.get("qualification_groups", [])
            if group["required"] is True
        }
        job_ad["unparsed_required"] = [
            item for item in job_ad["unparsed_required"]
            if item not in grouped_texts
        ]

    has_ad_content = (
        isinstance(description, str)
        and bool(description.strip())
    ) or any(
        job_ad.get(field)
        for field in (
            "required",
            "requirements",
            "preferred",
            "communication",
        )
    )

    if not all(
        isinstance(job_ad.get(field), str)
        and job_ad[field].strip()
        for field in ("position", "company", "url")
    ) or not has_ad_content:
        return _unverified_job_evaluation(
            "Annonsen mangler verifiserbare opplysninger eller innhold."
        )

    job_ad.setdefault(
        "url",
        candidate["url"],
    )

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
        candidate_profile=candidate_profile,
        today=today,
        commute_provider=commute_provider,
    )
    result["verified"] = True
    return result


@dataclass
class JobAgentRuntime:
    search_service: object
    page_reader: object
    db_path: object
    arbeidsplassen_provider: object

    async def readiness(self) -> dict:
        require_job_agent_enabled()
        from pathlib import Path

        database_ready = Path(self.db_path).is_file()

        cv_path = os.getenv("JOB_AGENT_CV_PATH", "")
        cv_ready = bool(cv_path) and Path(cv_path).is_file()

        try:
            health = await self.page_reader.health()
        except (
            EgoBrowserError,
            RuntimeError,
            AttributeError,
        ) as error:
            logging.getLogger(__name__).warning(
                "Job agent page reader readiness check failed: %s",
                type(error).__name__,
            )
            page_reader_ready = False
        else:
            page_reader_ready = health.status == "ok"

        return {
            "ready": (
                database_ready
                and cv_ready
                and page_reader_ready
            ),
            "database": database_ready,
            "cv": cv_ready,
            "page_reader": page_reader_ready,
        }

    async def run_daily_search(
        self,
        profile: dict | None = None,
        candidate_profile: dict | None = None,
    ) -> list:
        require_job_agent_enabled()
        if profile is None:
            profile = default_job_search_profile()

        return await run_daily_job_search(
            profile,
            search_service=self.search_service,
            page_reader=self.page_reader,
            db_path=self.db_path,
            candidate_profile=candidate_profile,
        )


def create_job_agent_runtime(
    *,
    search_service=None,
    page_reader=None,
    db_path=None,
    arbeidsplassen_provider=None,
) -> JobAgentRuntime:
    require_job_agent_enabled()
    readonly_network = readonly_network_enabled()
    if search_service is None:
        search_service = create_job_search_service() if readonly_network else WebSearchService()

    if page_reader is None:
        page_reader = ReadOnlyJobPageReader() if readonly_network else EgoBrowserService()

    if db_path is None:
        db_path = os.environ["JOB_AGENT_DB_PATH"]

    if arbeidsplassen_provider is None:
        arbeidsplassen_provider = (
            ArbeidsplassenJobProvider(opener=open_nav_request, token="")
            if readonly_network
            else ArbeidsplassenJobProvider()
        )

    if not callable(getattr(page_reader, "read_page", None)):
        raise TypeError("page_reader must provide read_page")

    return JobAgentRuntime(
        search_service=search_service,
        page_reader=page_reader,
        db_path=db_path,
        arbeidsplassen_provider=(
            arbeidsplassen_provider
        ),
    )


async def run_daily_job_search(
    profile: dict,
    search_service,
    page_reader,
    db_path,
    candidate_profile: dict | None = None,
) -> list:
    require_job_agent_enabled()
    candidates = search_jobs(
        profile,
        search_service=search_service,
        db_path=db_path,
    )

    results = []

    for candidate in candidates:
        evaluation = await evaluate_job_candidate(
            candidate,
            page_reader=page_reader,
            db_path=db_path,
            candidate_profile=candidate_profile,
        )

        results.append(evaluation)

    return results


def format_commute_report_lines(commute_info: dict | None) -> list[str]:
    if not commute_info:
        return []

    status = commute_info.get("status")
    minutes = commute_info.get("commute_minutes")
    limit = get_job_profile()["max_commute_minutes"]
    lines = []

    if status == "ok" and minutes is not None:
        details = [
            f'gange {commute_info.get("walk_minutes")} min',
            f'bytter {commute_info.get("transfers")}',
        ]

        if commute_info.get("arrival_time"):
            details.append(f'ankomst {commute_info["arrival_time"]}')

        if commute_info.get("origin_label"):
            details.append(f'fra {commute_info["origin_label"]}')

        label = (
            f"PENDLING: over grensen ({minutes} min, maks {limit} min)"
            if minutes > limit
            else f"PENDLING: verifisert {minutes} min"
        )
        lines.append(f'{label} ({", ".join(details)})')
    else:
        headings = {
            "excessive_walking": "ukjent, for mye gange",
            "excessive_transfers": "ukjent, for mange bytter",
        }
        heading = headings.get(status, "ukjent")
        lines.append(
            f"PENDLING: {heading} ({status}: "
            f'{commute_info.get("reason")})'
        )

    if commute_info.get("hybrid"):
        lines.append(f'Hybrid (kun informasjon): {commute_info["hybrid"]}')

    return lines


@timed("registration_proposal_formatting")
def format_registration_proposals(proposals: list[dict]) -> str:
    blocks = []

    for proposal in proposals:
        title = proposal.get("position") or "Ukjent stilling"
        company = proposal.get("company") or "Ukjent arbeidsgiver"
        lines = [
            "FORSLAG TIL REGISTRERING",
            f"{title} – {company}",
            f'Handling: {proposal.get("action") or "ukjent"}',
            "Krever godkjenning: ja",
        ]

        if proposal.get("proposal_id"):
            lines.append(f'Forslag-ID: {proposal["proposal_id"]}')
        if proposal.get("requires_additional_confirmation"):
            lines.append(
                "Mulig gjenutlysning: krever ekstra bekreftelse"
            )

        if proposal.get("url"):
            lines.extend(["ANNONSE:", proposal["url"]])

        blocks.append("\n".join(lines))

    return sanitize_report_data("\n\n".join(blocks))


def format_further_evaluation(items: list[dict]) -> str:
    blocks = ["KREVER VIDERE VURDERING (ikke en anbefaling om å søke)"]

    for item in items:
        evaluation = item.get("evaluation") or {}
        advertisement = evaluation.get("advertisement") or {}
        interest = evaluation.get("professional_interest") or {}
        professional = evaluation.get("professional_evaluation") or {}
        candidate = item.get("candidate") or {}
        evidence = list(interest.get("evidence") or [])
        evidence.extend(
            skill for skill in professional.get("evidence") or []
            if skill not in evidence
        )

        title = (
            advertisement.get("position")
            or candidate.get("title")
            or candidate.get("position")
            or "Ukjent stilling"
        )
        company = advertisement.get("company") or "Ukjent arbeidsgiver"
        url = advertisement.get("url") or candidate.get("url")

        lines = [
            f"{title} – {company}",
            f'Sted: {advertisement.get("location") or "ukjent"}',
            f'Frist: {advertisement.get("deadline") or "ukjent"}',
            "Relevante dokumenterte ferdigheter: "
            + (", ".join(evidence) or "ukjent"),
            "Mangler for endelig vurdering: "
            + (
                ", ".join(interest.get("missing_information") or [])
                or "ukjent"
            ),
        ]
        if isinstance(professional.get("complete"), bool):
            status = "fullført" if professional["complete"] else "ufullstendig"
            lines.append(
                f'Kompetansevurdering: {status}. {professional.get("reason") or "Årsak ukjent."}'
            )
        gaps = [
            str(match.get("skill"))
            for match in evaluation.get("requirement_matches", [])
            if match.get("required") and match.get("status") != "matched"
            and match.get("skill")
        ]
        if gaps:
            lines.append("Uavklarte kvalifikasjoner: " + ", ".join(gaps))
        sources = candidate.get("sources") or (
            [candidate["source"]] if candidate.get("source") else []
        )
        if sources:
            lines.append("Kilder: " + ", ".join(sources))
        unknown = (evaluation.get("recommendation_diagnostic") or {}).get(
            "unknown_inputs", []
        )
        if unknown:
            lines.append("Uavklart: " + ", ".join(unknown))
        commute = (evaluation.get("filter_decisions") or {}).get("commute") or {}
        if commute.get("reason"):
            lines.append(f'Pendling: {commute["reason"]}')

        if url:
            lines.extend(["ANNONSE:", url])

        blocks.append("\n".join(lines))

    return sanitize_report_data("\n\n".join(blocks))


@timed("report_formatting")
def format_daily_job_recommendations(
    recommendations: list[dict],
    republication_matches: list[dict] | None = None,
    registration_proposals: list[dict] | None = None,
    further_evaluation: list[dict] | None = None,
    evaluated_candidates: list[dict] | None = None,
    history_matches: list[dict] | None = None,
    ollama_activation: str | None = None,
) -> str:
    republication_matches = republication_matches or []
    registration_proposals = registration_proposals or []
    further_evaluation = further_evaluation or []
    evaluated_candidates = evaluated_candidates or []
    history_matches = history_matches or []
    exclusions = [
        item for item in evaluated_candidates
        if not (item.get("evaluation") or {}).get("duplicate")
        and (
            (item.get("evaluation") or {}).get("exclusion_reasons")
            or (item.get("evaluation") or {}).get("recommendation") == "STYR UNNA"
        )
    ]

    if (
        not recommendations
        and not republication_matches
        and not registration_proposals
        and not further_evaluation
        and not history_matches
        and not exclusions
    ):
        original = "Ingen jobber å prioritere i dag."
        if ollama_activation is None:
            return original
        return original + "\n\n" + _format_ollama_report(
            ollama_activation, evaluated_candidates, republication_matches,
        )

    formatted = []

    for recommendation in recommendations:
        if recommendation["source"] == "action_queue":
            job = recommendation["job"]

            lines = [
                recommendation["action"],
                (
                    f'{job["Position"]} – '
                    f'{job["CompanyName"]}'
                ),
            ]

            job_id = job.get("JobID")
            if job_id is not None:
                lines.append(f"JobID: {job_id}")

            lines.extend(
                [
                    recommendation["urgency"],
                    recommendation["reason"],
                ]
            )

            job_url = job.get("JobURL") or job.get("url")

            if job_url:
                lines.extend(
                    [
                        "ANNONSE:",
                        job_url,
                    ]
                )

            formatted.append(
                "\n".join(lines)
            )
            continue

        candidate = recommendation["candidate"]

        title = (
            candidate.get("title")
            or candidate.get("position")
            or "Ukjent stilling"
        )

        lines = [
            recommendation.get("action") or "INGEN ANBEFALING",
            title,
            recommendation.get("reason") or "",
        ]
        evaluation = recommendation.get("evaluation") or {}
        advertisement = evaluation.get("advertisement") or evaluation.get("job_ad")
        if advertisement:
            lines[1] = (
                f'{advertisement.get("position") or title} – '
                f'{advertisement.get("company") or "Ukjent arbeidsgiver"}'
            )
            lines.extend([
                f'Sted: {advertisement.get("location") or "ukjent"}',
                f'Frist: {advertisement.get("deadline") or "ukjent"}',
                "Faglig match: " + (
                    ", ".join((evaluation.get("professional_interest") or {}).get("evidence") or [])
                    or "ukjent"
                ),
            ])
            gaps = [
                str(match["skill"])
                for match in evaluation.get("requirement_matches", [])
                if match.get("required") and match.get("status") != "matched"
                and match.get("skill")
            ]
            lines.append(
                "Kvalifikasjonsmangler: "
                + (", ".join(gaps) if gaps else (
                    "ingen påvist" if evaluation.get("requirements_match_known") else "ukjent"
                ))
            )
            commute = (evaluation.get("filter_decisions") or {}).get("commute") or {}
            if commute.get("reason"):
                lines.append(f'Pendling: {commute["reason"]}')
            elif not evaluation.get("commute_info"):
                lines.append("Pendling: ukjent")
            sources = candidate.get("sources") or (
                [candidate["source"]] if candidate.get("source") else []
            )
            if sources:
                lines.append("Kilder: " + ", ".join(sources))

        lines.extend(
            format_commute_report_lines(
                (recommendation.get("evaluation") or {}).get(
                    "commute_info"
                )
            )
        )

        candidate_url = candidate.get("url")

        if candidate_url:
            lines.extend(
                [
                    "ANNONSE:",
                    candidate_url,
                ]
            )

        formatted.append(
            "\n".join(lines)
        )

    for match in republication_matches:
        candidate = match.get("candidate") or {}
        job_ad = match.get("job_ad") or {}
        previous_job = match.get("previous_job") or {}
        previous_status = previous_job.get("Status") or "ukjent"
        if previous_job.get("Applied") == 1 and str(previous_status).casefold() != "søkt":
            previous_status = f"{previous_status} (tidligere søkt)"

        lines = [
            "MULIG NYUTLYSNING",
            (
                f'{job_ad.get("position", "")} – '
                f'{job_ad.get("company", "")}'
            ),
            f'JobID: {match["previous_job_id"]}',
            f"Tidligere status: {previous_status}",
            f'Årsak: {match.get("reason") or "Mulig samsvar med tidligere stilling."}',
            "Krever manuell gjennomgang.",
        ]

        url = candidate.get("url")

        if url:
            lines.extend(
                [
                    "ANNONSE:",
                    url,
                ]
            )

        formatted.append(
            "\n".join(lines)
        )

    if registration_proposals:
        formatted.append(
            format_registration_proposals(registration_proposals)
        )

    if further_evaluation:
        formatted.append(
            format_further_evaluation(further_evaluation)
        )

    if history_matches:
        lines = ["EKSISTERENDE JOBBHISTORIKK"]
        for job in history_matches:
            status = job.get("Status") or "ukjent"
            category = (
                "Tidligere avslått" if str(status).strip().casefold().startswith(("avslag", "avslått"))
                else "Tidligere søkt" if job.get("Applied") == 1
                or str(status).casefold() == "søkt" else "Registrert"
            )
            lines.append(
                f'{category}: {job.get("Position") or "Ukjent stilling"} – '
                f'{job.get("CompanyName") or "Ukjent arbeidsgiver"}; '
                f'JobID: {job.get("JobID")}; Status: {status}'
            )
        formatted.append("\n".join(lines))

    if exclusions:
        groups = {}
        for item in exclusions:
            evaluation = item.get("evaluation") or {}
            ad = evaluation.get("advertisement") or {}
            title = ad.get("position") or (item.get("candidate") or {}).get("title") or "Ukjent stilling"
            reasons = evaluation.get("exclusion_reasons") or []
            if not reasons:
                diagnostic = evaluation.get("recommendation_diagnostic") or {}
                gaps = [
                    str(match["skill"])
                    for match in evaluation.get("requirement_matches", [])
                    if match.get("required") and match.get("status") != "matched"
                    and match.get("skill")
                ]
                reason = (
                    "Obligatoriske kvalifikasjoner er uavklart: " + ", ".join(gaps)
                    if gaps else diagnostic.get("reason") or "Årsak ikke tilgjengelig"
                )
                reasons = [{"reason": reason}]
            for reason in reasons:
                text = reason.get("reason") or "Årsak ikke tilgjengelig"
                groups.setdefault(text, []).append(title)
        lines = ["EKSKLUDERTE KANDIDATER"]
        for reason, titles in groups.items():
            lines.append(f'{reason}: {len(titles)} ({", ".join(titles[:3])})')
        formatted.append("\n".join(lines))

    if ollama_activation is not None:
        formatted.append(
            _format_ollama_report(
                ollama_activation, evaluated_candidates, republication_matches,
            )
        )

    return sanitize_report_data("\n\n".join(formatted))


def _normalize_ai_report_text(value: str) -> str:
    while True:
        normalized = unescape(unquote_plus(value))
        if normalized == value:
            return value
        value = normalized


def _ai_report_text(value: str, limit: int) -> str:
    text = sanitize_report_data(_normalize_ai_report_text(value))
    text = "".join(
        character if character.isalnum() or character in " ," else " "
        for character in text
    )
    text = " ".join(text.split())
    if len(text) > limit:
        text = text[:limit].rstrip() + " …"
    return text or "Ikke oppgitt"


def _format_ollama_report(activation, evaluated_candidates, republication_matches) -> str:
    from src.services.job_ollama import AdapterError, validate_analysis

    lines = ["Lokal AI-vurdering (Qwen3)"]
    if activation == "disabled":
        return "\n".join(lines + ["AI-vurdering ikke aktivert"])
    if activation != "enabled":
        return "\n".join(lines + ["AI-vurdering utilgjengelig"])

    republications = {id(match.get("candidate")) for match in republication_matches}
    eligible = [
        item for item in evaluated_candidates
        if (item.get("evaluation") or {}).get("verified") is True
        and (item.get("evaluation") or {}).get("duplicate") is False
        and (item.get("evaluation") or {}).get("continue_evaluation") is True
        and id(item.get("candidate")) not in republications
    ]
    if not eligible:
        return "\n".join(lines + ["AI-vurdering utilgjengelig"])

    for index, item in enumerate(eligible, start=1):
        evaluation = item["evaluation"]
        advertisement = evaluation.get("advertisement") or {}
        position = advertisement.get("position")
        title = _ai_report_text(position, 160) if isinstance(position, str) else "Ukjent stilling"
        lines.append(f"Kandidat {index}: {title}")
        model_result = evaluation.get("ollama_analysis")
        if (
            not isinstance(model_result, dict)
            or set(model_result) != {"status", "model", "analysis"}
            or model_result.get("status") != "success"
            or not isinstance(model_result.get("model"), str)
            or not (
                model_result["model"] == "qwen3"
                or model_result["model"].startswith("qwen3:")
            )
        ):
            lines.append("AI-vurdering utilgjengelig")
            continue
        try:
            analysis = validate_analysis(model_result["analysis"])
        except AdapterError:
            lines.append("AI-vurdering utilgjengelig")
            continue
        texts = [analysis["job_summary"], analysis["cv_match"], *analysis["uncertainties"]]
        if any(
            re.search(
                r"""(?i)\b(?:raw[\s_-]*(?:prompt|response)|(?:prompt|response)\s*["']?\s*[:=])""",
                _normalize_ai_report_text(text),
            )
            for text in texts
        ):
            lines.append("AI-vurdering utilgjengelig")
            continue
        lines.append("Stillingsoppsummering: " + _ai_report_text(analysis["job_summary"], 240))
        lines.append("CV-match: " + _ai_report_text(analysis["cv_match"], 240))
        uncertainties = analysis["uncertainties"]
        lines.append(
            "Uavklart: "
            + (", ".join(_ai_report_text(item, 160) for item in uncertainties) or "Ingen oppgitt")
        )
    return "\n".join(lines)


async def read_finn_result_page_candidates(
    *,
    query: str,
    page_url: str,
    page_reader,
    max_candidates: int = 10,
) -> list[dict]:
    with measure("finn_result_page_read"):
        page = await page_reader.read_page(
            page_url
        )

    with measure("finn_result_page_parsing"):
        return discover_finn_result_page_candidates(
            query=query,
            page_url=page.url,
            snapshot=page.snapshot,
            max_candidates=max_candidates,
        )


def build_registration_proposal(candidate: dict, evaluation: dict) -> dict:
    job_ad = evaluation.get("job_ad") or {}

    return {
        "action": "register_candidate",
        "position": job_ad.get("position")
        or candidate.get("position")
        or candidate.get("title"),
        "company": job_ad.get("company") or candidate.get("company"),
        "url": job_ad.get("url") or candidate.get("url"),
        "requires_approval": True,
    }


@timed_async("workflow")
async def run_daily_job_workflow(
    *,
    today,
    db_path,
    search_service,
    page_reader,
    candidate_profile=None,
    search_jobs_func=search_jobs,
    arbeidsplassen_provider=None,
    discover_candidates_func=discover_job_candidates,
    evaluate_candidate_func=evaluate_job_candidate,
    evaluate_arbeidsplassen_candidate_func=(
        evaluate_arbeidsplassen_candidate
    ),
    persist_candidate_func=None,
    load_previous_jobs_func=None,
    enable_republication_search: bool = False,
    verify_action_queue_job_func=verify_action_queue_job,
    find_job_advertisement_func=find_job_advertisement,
    read_finn_result_page_candidates_func=(
        read_finn_result_page_candidates
    ),
    commute_provider=None,
) -> dict:
    require_job_agent_enabled()
    from datetime import date
    from src.services.job_ollama import activation_status

    ollama_activation = activation_status()

    commute_kwargs = (
        {"commute_provider": commute_provider}
        if commute_provider is not None
        else {}
    )

    discovery_diagnostics = {}
    result_page_requests = []
    discovery_kwargs = {
        "search_service": search_service,
        "arbeidsplassen_provider": arbeidsplassen_provider,
        "db_path": db_path,
        "diagnostics": discovery_diagnostics,
    }

    if discover_candidates_func is discover_job_candidates:
        discovery_kwargs["search_jobs_func"] = (
            search_jobs_func
        )
        discovery_kwargs["result_page_requests"] = (
            result_page_requests
        )

    search_profile = default_job_search_profile()
    new_candidates = discover_candidates_func(
        search_profile,
        **discovery_kwargs,
    )

    verified_domains = get_verified_discovery_domains(search_profile)
    existing_candidate_urls = {
        normalize_job_url(candidate["url"])
        for candidate in new_candidates
        if candidate.get("url")
    }
    candidates_by_url = {
        normalize_job_url(candidate["url"]): candidate
        for candidate in new_candidates if candidate.get("url")
    }
    candidate_sources = {
        key: {
            "url": candidate["url"],
            "sources": list(candidate.get("sources") or [candidate.get("source") or "searxng"]),
        }
        for key, candidate in candidates_by_url.items()
    }

    read_page_urls = set()
    discovery_errors = []
    finn_raw_results = 0
    finn_duplicates = 0
    finn_database_duplicates = 0
    finn_failed_queries = []
    discovered_history = discovery_diagnostics.setdefault("history_matches", [])

    if discovery_diagnostics.get("arbeidsplassen_error"):
        discovery_errors.append(
            f'arbeidsplassen: {discovery_diagnostics["arbeidsplassen_error"]}'
        )
    discovery_errors.extend(
        discovery_diagnostics.get("web", {}).get("errors", [])
    )

    for request in result_page_requests:
        page_key = request["page_url"].casefold()

        if page_key in read_page_urls:
            continue

        read_page_urls.add(page_key)

        try:
            with measure("finn_result_page"):
                discovered_candidates = (
                    await read_finn_result_page_candidates_func(
                        query=request["query"],
                        page_url=request["page_url"],
                        page_reader=page_reader,
                        max_candidates=request["max_candidates"],
                    )
                )
        except (
            EgoBrowserError,
            RuntimeError,
            OSError,
            JSONDecodeError,
            RequestError,
            ResponseError,
            httpx.HTTPError,
        ) as error:
            logging.getLogger(__name__).warning(
                "FINN result-page read failed "
                "for %r: %s",
                sanitize_report_url(request["page_url"]),
                type(error).__name__,
            )
            discovery_errors.append(f"finn: {type(error).__name__}")
            finn_failed_queries.append(request["query"])
            continue

        finn_raw_results += len(discovered_candidates)
        with measure("finn_candidate_normalization"):
            for candidate in discovered_candidates:
                candidate_url = candidate.get("url")

                if not candidate_url:
                    continue

                if not (
                    is_job_source_url(candidate_url)
                    or is_allowed_discovery_url(
                        candidate_url,
                        verified_domains=verified_domains,
                    )
                ):
                    logging.getLogger(__name__).warning(
                        "Rejected unverified discovery URL: %r",
                        sanitize_report_url(candidate_url),
                    )
                    continue

                candidate_key = normalize_job_url(candidate_url)
                if candidate_key in existing_candidate_urls:
                    finn_duplicates += 1
                    first = candidates_by_url.get(candidate_key)
                    if first is not None:
                        _record_candidate_sources(
                            first, first.get("source") or "searxng",
                            candidate.get("source") or "finn_result_page",
                        )
                        candidate_sources[candidate_key]["sources"] = list(first["sources"])
                    continue

                existing = (
                    find_job_by_url(db_path, candidate_url)
                    if db_path is not None else None
                )
                if existing is not None:
                    finn_database_duplicates += 1
                    if "JobID" in existing:
                        discovered_history.append(_history_details(existing))
                    existing_candidate_urls.add(candidate_key)
                    continue

                existing_candidate_urls.add(candidate_key)
                new_candidates.append(candidate)
                candidates_by_url[candidate_key] = candidate
                candidate_sources[candidate_key] = {
                    "url": candidate_url,
                    "sources": [candidate.get("source") or "finn_result_page"],
                }

    if discover_candidates_func is discover_job_candidates and search_jobs_func is search_jobs:
        discovery_diagnostics["finn"] = {
            "requests_attempted": len(read_page_urls),
            "search_results": finn_raw_results,
            "url_duplicates": finn_duplicates,
            "database_duplicates": finn_database_duplicates,
            "failed_queries": finn_failed_queries,
        }
        discovery_diagnostics["sources"] = (
            (["SearXNG"] if discovery_diagnostics.get("search_queries_attempted") else [])
            + (["FINN"] if read_page_urls else [])
            + (["Arbeidsplassen"] if arbeidsplassen_provider is not None else [])
        )
        discovery_diagnostics["candidate_sources"] = list(candidate_sources.values())

    evaluated_candidates = []
    evaluation_failures = []
    duplicate_count = 0
    created_count = 0
    registration_proposals = []
    previous_jobs = (
        load_previous_jobs_func(db_path)
        if load_previous_jobs_func is not None
        else load_withdrawn_applied_jobs(db_path)
        if db_path is not None
        else []
    )
    republication_matches = []

    if enable_republication_search:
        previous_urls = {
            job.get("url")
            for job in previous_jobs
            if job.get("url")
        }

        queries = build_republication_search_queries(previous_jobs)

        for query in queries:
            search_results = search_service.search(query)

            for result in search_results:
                url = result.url

                if not is_job_source_url(url):
                    continue

                if url in previous_urls:
                    continue

                url_key = normalize_job_url(url)
                if url_key in existing_candidate_urls:
                    continue

                if (
                    db_path is not None
                    and find_job_by_url(db_path, url) is not None
                ):
                    continue

                existing_candidate_urls.add(url_key)
                new_candidates.append(
                    {
                        "query": query,
                        "title": result.title,
                        "url": url,
                        "content": result.content,
                    }
                )

    for candidate_index, candidate in enumerate(new_candidates, start=1):
        if candidate.get("source") == "arbeidsplassen":
            arbeidsplassen_kwargs = dict(commute_kwargs)

            if (
                evaluate_arbeidsplassen_candidate_func
                is evaluate_arbeidsplassen_candidate
            ):
                arbeidsplassen_kwargs["today"] = today

            try:
                with candidate_context(candidate_index), measure("candidate_evaluation"):
                    evaluation = (
                        await evaluate_arbeidsplassen_candidate_func(
                            candidate,
                            arbeidsplassen_provider=(
                                arbeidsplassen_provider
                            ),
                            db_path=db_path,
                            candidate_profile=candidate_profile,
                            **arbeidsplassen_kwargs,
                        )
                    )
            except (
                RuntimeError,
                ValueError,
                OSError,
                RequestError,
                ResponseError,
                httpx.HTTPError,
            ) as error:
                logging.getLogger(__name__).warning(
                    "Arbeidsplassen advertisement read failed for %r: %s",
                    sanitize_report_url(candidate.get("url") or ""),
                    type(error).__name__,
                )
                discovery_errors.append(
                    f"arbeidsplassen_ad: {type(error).__name__}"
                )
                evaluation_failures.append({
                    "candidate": candidate,
                    "evaluation": {"verified": False},
                })
                continue
        else:
            web_kwargs = dict(commute_kwargs)

            if evaluate_candidate_func is evaluate_job_candidate:
                web_kwargs["today"] = today

            try:
                with candidate_context(candidate_index), measure("candidate_evaluation"):
                    evaluation = await evaluate_candidate_func(
                        candidate,
                        page_reader=page_reader,
                        db_path=db_path,
                        candidate_profile=candidate_profile,
                        **web_kwargs,
                    )
            except (
                EgoBrowserError,
                httpx.HTTPError,
                OSError,
                JSONDecodeError,
            ) as error:
                source = (
                    "finn_ad"
                    if candidate.get("source") == "finn_result_page"
                    else candidate.get("source") or "web_ad"
                )
                logging.getLogger(__name__).warning(
                    "Advertisement read failed for %r: %s",
                    sanitize_report_url(candidate.get("url") or ""),
                    type(error).__name__,
                )
                discovery_errors.append(
                    f"{source}: {type(error).__name__}"
                )
                evaluation_failures.append({
                    "candidate": candidate,
                    "evaluation": {"verified": False},
                })
                continue

        evaluated_candidates.append(
            {
                "candidate": candidate,
                "evaluation": evaluation,
            }
        )

        job_ad = evaluation.get("job_ad") or evaluation.get("advertisement") or {}
        new_job = {
            "employer": job_ad.get("company") or "",
            "title": job_ad.get("position") or "",
            "location": job_ad.get("location") or "",
            "url": job_ad.get("url") or candidate.get("url"),
        }

        candidate_republications = []
        history_match = evaluation.get("history_match") or {}
        if (
            evaluation.get("verified") is True
            and history_match.get("requires_confirmation") is True
            and history_match.get("status") != "incomplete"
        ):
            candidate_republications.append({
                "is_republication": True,
                "previous_job_id": (
                    history_match.get("previous_job_id")
                    or history_match.get("job_id")
                ),
                "requires_confirmation": True,
                "candidate": candidate,
                "job_ad": job_ad,
                "previous_job": _history_details(
                    history_match.get("previous_job")
                    or history_match.get("existing_job") or {}
                ),
                "reason": history_match.get("explanation"),
            })

        if evaluation.get("verified") is True:
            for previous in previous_jobs:
                match = match_republished_job(
                    previous,
                    new_job,
                )

                if match["is_republication"] and not any(
                    item["previous_job_id"] == match["previous_job_id"]
                    for item in candidate_republications
                ):
                    candidate_republications.append({
                        **match,
                        "candidate": candidate,
                        "job_ad": job_ad,
                        "previous_job": {
                            "Applied": 1 if previous.get("application_status") == "applied" else None,
                        },
                        "reason": "Samme arbeidsgiver og stilling med ny annonse-URL.",
                    })
        republication_matches.extend(candidate_republications)

        if (
            evaluation.get("verified") is True
            and evaluation.get("duplicate") is False
            and evaluation.get("continue_evaluation") is True
            and not candidate_republications
        ):
            from src.services.job_ollama import maybe_analyze

            model_analysis = await maybe_analyze(evaluation, activation=ollama_activation)
            if model_analysis is not None:
                evaluation["ollama_analysis"] = model_analysis

        if evaluation.get("duplicate"):
            duplicate_count += 1
            continue

        if candidate_republications:
            continue

        if evaluation.get("verified") is False:
            continue

        if evaluation.get("continue_evaluation") is not True:
            continue

        if (
            evaluation.get("job_score") is None
            or evaluation.get("recommendation") not in (
                "SØK",
                "VURDER",
            )
        ):
            continue

        if evaluation.get("recommendation") == "STYR UNNA":
            continue

        registration_proposals.append(
            build_registration_proposal(candidate, evaluation)
        )

        if persist_candidate_func is not None:
            job_ad = evaluation.get("job_ad", {})

            persist_candidate_func(
                db_path=db_path,
                position=job_ad["position"],
                company_name=job_ad["company"],
                location=job_ad.get("location"),
                deadline=job_ad.get("deadline"),
                job_url=job_ad.get("url") or candidate.get("url"),
            )
            created_count += 1

    action_queue = get_job_action_queue(
        db_path=db_path,
        today=today,
    )

    recommendations = []

    for job in action_queue:
        job_url = job.get("JobURL")

        if (
            verify_action_queue_job_func is not None
            and job_url
            and not is_job_source_url(job_url)
            and find_job_advertisement_func is not None
        ):
            advertisement = find_job_advertisement_func(
                position=job["Position"],
                company=job["CompanyName"],
                search_service=search_service,
            )

            preferred = advertisement.get("preferred")

            if preferred and preferred.get("url"):
                job = dict(job)
                job["JobURL"] = preferred["url"]

        if verify_action_queue_job_func is not None:
            try:
                verification = await verify_action_queue_job_func(
                    job,
                    page_reader,
                )
            except EgoBrowserResponseError as error:
                logging.getLogger(__name__).warning(
                    "Action-queue verification failed for JobID %s "
                    "(%s); advertisement was not confirmed inactive.",
                    job.get("JobID"),
                    type(error).__name__,
                )
                continue

            if (
                verification.get("verified") is not True
                or verification.get("active") is False
            ):
                continue

        deadline = job.get("Deadline")

        reason = (
            f"Søknadsfristen er {deadline}."
            if deadline is not None
            else "Jobben har høy prioritet."
        )

        urgency = "HASTER"
        if deadline is not None:
            deadline_date = date.fromisoformat(str(deadline))
            urgency = (
                "HASTER"
                if deadline_date <= date.fromordinal(
                    today.toordinal() + 1
                )
                else "PLANLEGG"
            )
        else:
            urgency = (
                "HASTER"
                if "snarest" in str(job.get("Notes") or "").lower()
                else "PLANLEGG"
            )

        action = (
            "SØK I DAG"
            if urgency == "HASTER"
            else "PLANLEGG"
        )

        recommendations.append(
            {
                "source": "action_queue",
                "action": action,
                "reason": reason,
                "urgency": urgency,
                "job": job,
            }
        )

    new_recommendations = []
    further_evaluation = []

    for item in evaluated_candidates:
        evaluation = item["evaluation"]

        if evaluation.get("verified") is not True:
            continue

        if evaluation.get("duplicate") or any(
            match.get("candidate") is item["candidate"]
            for match in republication_matches
        ):
            continue

        job_score = evaluation.get("job_score")
        action = evaluation.get("recommendation")

        if evaluation.get("exclusion_reasons") or action == "STYR UNNA":
            continue

        if (evaluation.get("history_match") or {}).get("status") == "incomplete":
            further_evaluation.append(item)
            continue

        if not action:
            interest = evaluation.get("professional_interest") or {}

            if (
                interest.get("status") == "requires_further_evaluation"
                and evaluation.get("duplicate") is not True
            ):
                further_evaluation.append(item)
            continue

        reason = (
            f"Jobbscore {job_score} gir anbefalingen {action}."
            if job_score is not None
            else f"Anbefalingen er {action}."
        )

        new_recommendations.append(
            {
                "source": "new_candidate",
                "action": action,
                "reason": reason,
                "candidate": item["candidate"],
                "evaluation": evaluation,
            }
        )

    new_recommendations.sort(
        key=lambda item: item["evaluation"].get(
            "job_score",
            0,
        ),
        reverse=True,
    )

    recommendations.extend(new_recommendations)
    history_by_id = {
        job["JobID"]: job for job in discovered_history if job.get("JobID") is not None
    }
    for item in evaluated_candidates:
        evaluation = item["evaluation"]
        history_match = evaluation.get("history_match") or {}
        if history_match.get("requires_confirmation"):
            continue
        existing = (evaluation.get("existing_job") or {}).get("job")
        if existing and existing.get("JobID") is not None:
            history_by_id[existing["JobID"]] = _history_details(existing)
    if not discovered_history:
        discovery_diagnostics.pop("history_matches", None)
    safe_diagnostics = sanitize_report_data(discovery_diagnostics)
    discovery_diagnostics.clear()
    discovery_diagnostics.update(safe_diagnostics)

    return {
        "ollama_activation": ollama_activation,
        "action_queue": action_queue,
        "new_candidates": new_candidates,
        "evaluated_candidates": evaluated_candidates,
        "discovery_diagnostics": discovery_diagnostics,
        "recommendations": recommendations,
        "republication_matches": republication_matches,
        "duplicate_count": duplicate_count,
        "created_count": created_count,
        "registration_proposals": registration_proposals,
        "further_evaluation": further_evaluation,
        "discovery_errors": discovery_errors,
        **({"evaluation_failures": evaluation_failures} if evaluation_failures else {}),
        **(
            {"history_matches": list(history_by_id.values())}
            if history_by_id or republication_matches
            or (discover_candidates_func is discover_job_candidates and search_jobs_func is search_jobs)
            else {}
        ),
    }


@timed("report_formatting")
def format_daily_report_summary(result: dict, today) -> str:
    unavailable = "Ikke tilgjengelig"

    def count_list(key):
        value = result.get(key)
        return len(value) if isinstance(value, list) else unavailable

    errors = result.get("discovery_errors")
    evaluations = result.get("evaluated_candidates")
    history = result.get("history_matches")
    diagnostics = result.get("discovery_diagnostics") or {}
    web = diagnostics.get("web") or {}
    finn = diagnostics.get("finn") or {}
    nav = diagnostics.get("arbeidsplassen") or {}
    sources = diagnostics.get("sources")
    raw = unavailable
    duplicates = unavailable
    if isinstance(sources, list) and "search_results" in web and "search_results" in finn:
        nav_raw = nav.get("items") if "Arbeidsplassen" in sources else 0
        if isinstance(nav_raw, int):
            raw = web["search_results"] + finn["search_results"] + nav_raw
        combined = diagnostics.get("combined") or {}
        if all("url_duplicates" in part for part in (web, finn, combined)):
            duplicates = sum(part["url_duplicates"] for part in (web, finn, combined))

    completed = incomplete = excluded = unavailable
    professional_completed = professional_incomplete = unavailable
    if isinstance(evaluations, list):
        completed = sum(_complete_evaluation(item.get("evaluation") or {}) for item in evaluations)
        incomplete = len(evaluations) - completed
        professional_completed = sum(
            evaluation.get("verified") is True
            and (evaluation.get("professional_evaluation") or {}).get("complete") is True
            for item in evaluations
            for evaluation in [item.get("evaluation") or {}]
        )
        professional_incomplete = len(evaluations) - professional_completed
        failures = result.get("evaluation_failures")
        if isinstance(failures, list):
            incomplete += len(failures)
            professional_incomplete += len(failures)
        elif any("_ad:" in str(error) for error in errors or []):
            incomplete = unavailable
            professional_incomplete = unavailable
        elif not isinstance(errors, list):
            professional_incomplete = unavailable
        excluded = sum(
            not (item.get("evaluation") or {}).get("duplicate")
            and (
                bool((item.get("evaluation") or {}).get("exclusion_reasons"))
                or (item.get("evaluation") or {}).get("recommendation") == "STYR UNNA"
            )
            for item in evaluations
        )
    recommendations = result.get("recommendations")
    new_recommendations = (
        sum(item.get("source") == "new_candidate" and item.get("action") == "SØK"
            for item in report_recommendations(result))
        if isinstance(recommendations, list) else unavailable
    )
    existing = (
        len(history) if isinstance(history, list)
        else result.get("duplicate_count", unavailable)
    )
    unique_candidates = count_list("new_candidates")
    if isinstance(unique_candidates, int) and "history_matches" in diagnostics:
        known_ids = {
            job.get("JobID") for job in diagnostics["history_matches"]
            if job.get("JobID") is not None
        }
        unique_candidates += len(known_ids)
    manual = unavailable
    if (
        isinstance(evaluations, list)
        and incomplete != unavailable
        and isinstance(errors, list)
        and isinstance(result.get("further_evaluation"), list)
        and isinstance(recommendations, list)
        and isinstance(result.get("republication_matches"), list)
    ):
        manual_candidates = set()
        for item in report_further_evaluation(result) + result["republication_matches"]:
            candidate = item.get("candidate")
            candidate = candidate if isinstance(candidate, dict) else {}
            url = candidate.get("url")
            manual_candidates.add(
                ("url", normalize_job_url(url))
                if isinstance(url, str) and url.strip()
                else ("object", id(candidate) if candidate else id(item))
            )
        manual = len(manual_candidates)
    lines = [
        f"DAGLIG JOBBRAPPORT {today.isoformat()}",
        f"Råresultater mottatt: {raw}",
        f"Kandidater funnet: {unique_candidates}",
        f"Duplikater fjernet: {duplicates}",
        f"Ekskludert før evaluering: {unavailable}",
        f'Evaluerte kandidater: {count_list("evaluated_candidates")}',
        f"Faglig fullførte vurderinger: {professional_completed}",
        f"Ufullstendige faglige vurderinger: {professional_incomplete}",
        f"Fullførte vurderinger: {completed}",
        f"Endelig fullførte vurderinger: {completed}",
        f"Ufullstendige vurderinger: {incomplete}",
        f"Ekskluderte kandidater: {excluded}",
        f"Eksisterende treff i databasen: {existing}",
        f'Mulige gjenutlysninger: {count_list("republication_matches")}',
        f"Nye anbefalinger: {new_recommendations}",
        f'Registreringsforslag: {count_list("registration_proposals")}',
        f'Krever videre vurdering: {len(report_further_evaluation(result)) if isinstance(result.get("further_evaluation"), list) and isinstance(recommendations, list) else unavailable}',
        f"Krever manuell vurdering: {manual}",
        f"Feil i jobbsøk: {len(errors) if errors else 'ingen' if isinstance(errors, list) else unavailable}",
    ]
    lines.extend(f"- {error}" for error in errors or [])
    if isinstance(sources, list):
        lines.append("Søkekilder: " + ", ".join(sources))
    attempted = diagnostics.get("search_queries_attempted")
    if isinstance(attempted, list):
        lines.append("SearXNG-søk forsøkt: " + (", ".join(attempted) or "ingen"))
    for query in web.get("failed_queries", []):
        lines.append(f"Mislykket SearXNG-søk: {query}")
    for query in finn.get("failed_queries", []):
        lines.append(f"Mislykket FINN-søk: {query}")
    budget = diagnostics.get("finn_budget")
    if isinstance(budget, dict):
        lines.append(
            f'FINN-budsjett: {budget["planned"]} av {budget["limit"]} forespørsler planlagt'
        )
        for query in budget.get("skipped_queries", []):
            lines.append(f"Ikke søkt direkte på FINN grunnet budsjett: {query}")
    return sanitize_report_data("\n".join(lines))


def _complete_evaluation(evaluation: dict) -> bool:
    advertisement = evaluation.get("advertisement") or {}
    history = evaluation.get("history_match") or {}
    decisions = evaluation.get("filter_decisions") or {}
    return bool(
        evaluation.get("verified") is True
        and evaluation.get("recommendation") in ("SØK", "STYR UNNA")
        and evaluation.get("professional_match_known") is True
        and evaluation.get("requirements_match_known") is True
        and all(advertisement.get(field) for field in ("position", "company", "location", "deadline", "url"))
        and history.get("status") == "new"
        and not evaluation.get("exclusion_reasons")
        and all(
            (decisions.get(name) or {}).get("status") in allowed
            for name, allowed in (
                ("seniority", {"junior", "regular"}),
                ("geography", {"eligible"}),
                ("commute", {"verified"}),
                ("deadline", {"open", "approaching", "rolling"}),
            )
        )
    )


def report_recommendations(result: dict) -> list[dict]:
    return [
        item for item in result.get("recommendations") or []
        if item.get("source") != "new_candidate"
        or (
            item.get("action") == "SØK"
            and _complete_evaluation(item.get("evaluation") or {})
        )
    ]


def report_further_evaluation(result: dict) -> list[dict]:
    items = list(result.get("further_evaluation") or [])
    seen = {id(item.get("candidate")) for item in items}

    def add(candidate, evaluation):
        if id(candidate) not in seen:
            seen.add(id(candidate))
            items.append({"candidate": candidate, "evaluation": evaluation})

    for recommendation in result.get("recommendations") or []:
        evaluation = recommendation.get("evaluation") or {}
        if recommendation.get("source") == "new_candidate" and (
            recommendation.get("action") == "VURDER"
            or (recommendation.get("action") == "SØK" and not _complete_evaluation(evaluation))
        ):
            add(recommendation.get("candidate") or {}, evaluation)

    republications = {
        id(match.get("candidate")) for match in result.get("republication_matches") or []
    }
    for item in result.get("evaluated_candidates") or []:
        evaluation = item.get("evaluation") or {}
        candidate = item.get("candidate") or {}
        interest = evaluation.get("professional_interest") or {}
        if (
            not evaluation.get("duplicate")
            and id(candidate) not in republications
            and not evaluation.get("exclusion_reasons")
            and evaluation.get("recommendation") != "STYR UNNA"
            and (evaluation.get("verified") is False
                 or interest.get("status") == "insufficient_evidence")
        ):
            add(candidate, evaluation)
    for item in result.get("evaluation_failures") or []:
        add(item.get("candidate") or {}, item.get("evaluation") or {})
    return items


def is_finn_job_search_url(
    url: str,
) -> bool:
    parsed = urlparse(url)

    hostname = (
        parsed.hostname
        or ""
    ).lower()

    if hostname.startswith("www."):
        hostname = hostname[4:]

    if hostname != "finn.no":
        return False

    path = parsed.path.rstrip("/")

    return path == "/job/search"


def extract_finn_job_ad_urls(
    page_url: str,
    snapshot: str,
) -> list[str]:
    import re

    urls = []
    seen = set()

    hrefs = re.findall(
        r'href=["\']([^"\']+)["\']',
        snapshot,
        flags=re.IGNORECASE,
    )

    for href in hrefs:
        url = urljoin(page_url, href)
        parsed = urlparse(url)

        hostname = (
            parsed.hostname
            or ""
        ).lower()

        if hostname.startswith("www."):
            hostname = hostname[4:]

        if hostname != "finn.no":
            continue

        path = parsed.path.rstrip("/")

        if not path.startswith("/job/ad/"):
            continue

        parts = path.split("/")

        if (
            len(parts) != 4
            or not parts[-1].isdigit()
        ):
            continue

        normalized_url = (
            f"https://www.finn.no{path}"
        )

        if normalized_url in seen:
            continue

        seen.add(normalized_url)
        urls.append(normalized_url)

    return urls


def discover_finn_result_page_candidates(
    *,
    query: str,
    page_url: str,
    snapshot: str,
    max_candidates: int = 10,
) -> list[dict]:
    if (
        isinstance(max_candidates, bool)
        or not isinstance(max_candidates, int)
        or max_candidates < 1
    ):
        raise ValueError(
            "max_candidates must be a positive integer"
        )

    urls = extract_finn_job_ad_urls(
        page_url=page_url,
        snapshot=snapshot,
    )

    return [
        {
            "source": "finn_result_page",
            "query": query,
            "url": url,
        }
        for url in urls[:max_candidates]
    ]


def get_verified_discovery_domains(config: dict) -> set[str]:
    return set(config.get("verified_discovery_domains", []))


def is_allowed_discovery_url(
    url: str,
    *,
    verified_domains: set[str],
) -> bool:
    hostname = (urlparse(url).hostname or "").lower()

    return bool(hostname) and any(
        domain and (
            hostname == domain.lower()
            or hostname.endswith("." + domain.lower())
        )
        for domain in verified_domains
    )


def is_job_source_url(
    url: str,
) -> bool:
    parsed = urlparse(url)

    hostname = (
        parsed.hostname
        or ""
    ).lower()

    if hostname.startswith("www."):
        hostname = hostname[4:]

    path = parsed.path.rstrip("/")

    if hostname == "finn.no":
        return path.startswith("/job/ad/")

    if hostname == "arbeidsplassen.nav.no":
        return path.startswith(
            "/stillinger/stilling/"
        )

    return False


def match_republished_job(previous: dict, new: dict) -> dict:
    def normalize(value: str) -> str:
        return (
            value.lower()
            .replace("(usn)", "")
            .strip()
        )

    eligible = (
        previous.get("status") == "withdrawn"
        and previous.get("application_status") == "applied"
    )

    same_employer = (
        normalize(previous.get("employer", ""))
        == normalize(new.get("employer", ""))
    )

    same_title = (
        normalize(previous.get("title", ""))
        == normalize(new.get("title", ""))
    )

    same_location = (
        normalize(previous.get("location", ""))
        == normalize(new.get("location", ""))
    )

    different_url = previous.get("url") != new.get("url")

    score = (
        35 * same_employer
        + 30 * same_title
        + 15 * same_location
        + 5 * different_url
    )

    is_republication = (
        eligible
        and same_employer
        and same_title
        and different_url
        and score >= 80
    )

    return {
        "is_republication": is_republication,
        "previous_job_id": previous.get("id"),
        "requires_confirmation": is_republication,
        "score": score,
    }
