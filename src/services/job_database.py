from __future__ import annotations

import sqlite3
from html.parser import HTMLParser
from pathlib import Path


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


def _job_url_matches(stored_url: str, job_url: str) -> bool:
    stored_url = stored_url.strip()
    job_url = job_url.strip()

    if stored_url == job_url:
        return True

    parser = _StoredJobUrlParser()
    parser.feed(stored_url)
    candidates = parser.hrefs + parser.text_parts
    return any(candidate.strip() == job_url for candidate in candidates)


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
    if not company_name or not position:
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

        if row is None:
            return None

        return dict(row)
    finally:
        db.close()


def find_existing_job(
    db_path,
    job_url: str | None,
    company_name: str,
    position: str,
):
    if job_url:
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
