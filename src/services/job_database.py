from __future__ import annotations

import sqlite3


def find_job_by_url(db_path, job_url: str):
    db = sqlite3.connect(db_path)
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

        if row is None:
            return None

        return dict(row)
    finally:
        db.close()


def find_job_by_company_and_position(
    db_path,
    company_name: str,
    position: str,
):
    db = sqlite3.connect(db_path)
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
