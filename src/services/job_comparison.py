from __future__ import annotations

import re
import sqlite3
from difflib import SequenceMatcher

from src.services.job_database import (
    companies_match,
    connect_read_only,
    find_existing_job,
)

EXPIRED_STATUSES = {"utløpt", "frist utløpt", "stengt"}
REPOST_SIMILARITY = 0.85


def _normalize_position(position: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", position.casefold()).split())


def _find_possible_repost(db_path, job_ad: dict) -> dict | None:
    company = job_ad.get("company")
    position = job_ad.get("position")

    if not isinstance(company, str) or not isinstance(position, str):
        return None
    if not company.strip() or not position.strip():
        return None

    wanted_position = _normalize_position(position)
    if not wanted_position:
        return None

    db = connect_read_only(db_path)
    db.row_factory = sqlite3.Row

    try:
        rows = db.execute(
            "SELECT * FROM Jobs ORDER BY JobID DESC"
        ).fetchall()
    finally:
        db.close()

    for row in rows:
        if not companies_match(row["CompanyName"] or "", company):
            continue

        similarity = SequenceMatcher(
            None,
            wanted_position,
            _normalize_position(row["Position"] or ""),
        ).ratio()

        if similarity >= REPOST_SIMILARITY:
            return dict(row)

    return None


_NOT_CHECKED = object()


def compare_job_ad_with_database(
    db_path, job_ad: dict, *, existing_job=_NOT_CHECKED
) -> dict:
    """Classify an advertisement against jobs.db without writing to it."""
    existing = existing_job
    if existing is _NOT_CHECKED:
        existing = find_existing_job(
            db_path,
            job_url=job_ad.get("url"),
            company_name=job_ad.get("company"),
            position=job_ad.get("position"),
        )

    if existing is not None:
        job = existing["job"]
        job_id = job["JobID"]
        status_text = str(job.get("Status") or "")

        if job.get("Applied") == 1 or status_text.casefold() == "søkt":
            status = "already_applied"
            explanation = (
                f"Already registered as JobID {job_id} and marked as "
                "applied; do not apply again unless the position has "
                "materially changed."
            )
        elif status_text.casefold() in EXPIRED_STATUSES:
            status = "expired"
            explanation = (
                f"Registered as JobID {job_id} with status "
                f"'{status_text}'."
            )
        else:
            status = "existing"
            explanation = (
                f"Already registered as JobID {job_id} "
                f"(status '{status_text}'); previously evaluated."
            )

        return {
            "status": status,
            "job_id": job_id,
            "match_type": existing["match_type"],
            "existing_job": job,
            "explanation": explanation,
            # Same employer and title under another URL may be a repost.
            "requires_confirmation": (
                existing["match_type"] == "company_position"
            ),
        }

    previous = _find_possible_repost(db_path, job_ad)

    if previous is not None:
        return {
            "status": "possible_repost",
            "job_id": None,
            "previous_job_id": previous["JobID"],
            "previous_job": previous,
            "requires_confirmation": True,
            "explanation": (
                "Same employer and a very similar title as JobID "
                f"{previous['JobID']} ({previous['Position']}, "
                f"{previous['CompanyName']}) but a different URL; "
                "confirm whether this is a repost before treating it "
                "as a new opportunity."
            ),
        }

    if not all(
        isinstance(job_ad.get(field), str) and job_ad[field].strip()
        for field in ("url", "company", "position")
    ):
        return {
            "status": "incomplete",
            "job_id": None,
            "requires_confirmation": True,
            "explanation": "Insufficient advertisement metadata to rule out job history matches.",
        }

    return {
        "status": "new",
        "job_id": None,
        "explanation": "No matching record in jobs.db.",
        "registration_proposal": {
            "action": "register",
            "url": job_ad.get("url"),
            "position": job_ad.get("position"),
            "company": job_ad.get("company"),
            "requires_approval": True,
        },
    }
