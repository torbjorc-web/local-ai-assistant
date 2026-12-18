from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def connect_read_only(db_path) -> sqlite3.Connection:
    # mode=ro never creates or modifies the database file.
    return sqlite3.connect(
        f"{Path(db_path).resolve().as_uri()}?mode=ro",
        uri=True,
    )


class _StoredJobUrlParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hrefs: list[str] = []
        self.text_parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "a":
            for name, value in attrs:
                if name.lower() == "href" and value:
                    self.hrefs.append(value.strip())

    def handle_data(self, data):
        text = data.strip()
        if text:
            self.text_parts.append(text)


def companies_match(first: str, second: str) -> bool:
    first = " ".join(first.casefold().split())
    second = " ".join(second.casefold().split())
    if not first or not second:
        return False
    if first == second:
        return True
    suffix = r"\s+(?:as|asa|ab)$"
    return (
        re.sub(suffix, "", first) == second
        or re.sub(suffix, "", second) == first
    )


def _normalize_job_url(url: str) -> str:
    url = url.strip()
    try:
        parsed = urlsplit(url)
    except ValueError:
        return url
    if parsed.scheme.casefold() not in {"http", "https"} or not parsed.netloc:
        return url

    host = parsed.netloc.casefold()
    if host == "www.finn.no":
        host = "finn.no"
    query = urlencode(
        [
            (key, value)
            for key, value in parse_qsl(parsed.query, keep_blank_values=True)
            if not key.casefold().startswith("utm_")
            and key.casefold() not in {"gclid", "fbclid", "msclkid"}
        ],
        doseq=True,
    )
    return urlunsplit((parsed.scheme.casefold(), host, parsed.path, query, ""))


def _job_url_matches(stored_url: str, job_url: str) -> bool:
    stored_url = stored_url.strip()
    job_url = job_url.strip()

    if stored_url == job_url:
        return True

    normalized_url = _normalize_job_url(job_url)
    if _normalize_job_url(stored_url) == normalized_url:
        return True

    parser = _StoredJobUrlParser()
    parser.feed(stored_url)
    candidates = parser.hrefs + parser.text_parts
    return any(
        _normalize_job_url(candidate) == normalized_url
        for candidate in candidates
    )


def find_job_by_url(db_path, job_url: str):
    db = connect_read_only(db_path)
    db.row_factory = sqlite3.Row

    try:
        row = db.execute(
            """
            SELECT *
            FROM Jobs
            WHERE JobURL = ?
            LIMIT 1
            """,
            (job_url,),
        ).fetchone()

        if row is not None:
            return dict(row)

        rows = db.execute(
            """
            SELECT *
            FROM Jobs
            WHERE JobURL IS NOT NULL
            """
        ).fetchall()

        for candidate_row in rows:
            if _job_url_matches(candidate_row["JobURL"], job_url):
                return dict(candidate_row)

        return None
    finally:
        db.close()


def find_job_by_company_and_position(
    db_path,
    company_name: str,
    position: str,
):
    if not isinstance(company_name, str) or not isinstance(position, str):
        return None
    if not company_name.strip() or not position.strip():
        return None

    db = connect_read_only(db_path)
    db.row_factory = sqlite3.Row

    try:
        row = db.execute(
            """
            SELECT *
            FROM Jobs
            WHERE CompanyName = ?
              AND Position = ?
            LIMIT 1
            """,
            (
                company_name,
                position,
            ),
        ).fetchone()

        if row is not None:
            return dict(row)

        wanted_position = " ".join(position.casefold().split())

        rows = db.execute(
            "SELECT * FROM Jobs WHERE CompanyName IS NOT NULL AND Position IS NOT NULL"
        ).fetchall()
        for candidate in rows:
            if (
                companies_match(candidate["CompanyName"], company_name)
                and " ".join(candidate["Position"].casefold().split()) == wanted_position
            ):
                return dict(candidate)
        return None
    finally:
        db.close()


def find_existing_job(
    db_path,
    job_url: str | None,
    company_name: str,
    position: str,
):
    if not (
        isinstance(job_url, str) and job_url.strip()
    ) and not (
        isinstance(company_name, str)
        and company_name.strip()
        and isinstance(position, str)
        and position.strip()
    ):
        with closing(connect_read_only(db_path)):
            return None

    if isinstance(job_url, str) and job_url.strip():
        job = find_job_by_url(
            db_path,
            job_url,
        )

        if job is not None:
            return {
                "match_type": "url",
                "job": job,
            }

    job = find_job_by_company_and_position(
        db_path,
        company_name=company_name,
        position=position,
    )

    if job is not None:
        return {
            "match_type": "company_position",
            "job": job,
        }

    return None
