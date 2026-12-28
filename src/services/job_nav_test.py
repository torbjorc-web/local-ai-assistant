import asyncio
import http.client
import os
import re
import sqlite3

from src.config import require_job_agent_enabled
from src.job_agent import structure_job_page
from src.services import job_ollama, job_readonly_reader
from src.services.job_evaluation import evaluate_job_ad


_ADVERTISEMENT_ID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


class NavTestError(RuntimeError):
    """The bounded NAV test could not safely complete."""


def _advertisement_url(advertisement_id):
    if not isinstance(advertisement_id, str) or not _ADVERTISEMENT_ID.fullmatch(advertisement_id):
        raise NavTestError("Invalid NAV advertisement ID")
    return f"https://arbeidsplassen.nav.no/stillinger/stilling/{advertisement_id.lower()}"


def _fetch_nav_test_page(advertisement_id, url):
    expected_url = _advertisement_url(advertisement_id)
    if url != expected_url:
        raise NavTestError("Unexpected NAV advertisement URL")
    try:
        page = job_readonly_reader.fetch_job_page(url, allow_redirects=False)
    except (job_readonly_reader.JobPageReadError, OSError, http.client.HTTPException):
        raise NavTestError("NAV advertisement fetch failed") from None
    if page.url != expected_url:
        raise NavTestError("Unexpected NAV advertisement URL")
    return page


async def run_nav_test(
    *, advertisement_id=None, enabled=False, db_path, candidate_profile=None, today=None
):
    if enabled is not True:
        raise NavTestError("NAV test mode is not enabled")
    require_job_agent_enabled()
    url = _advertisement_url(advertisement_id)
    if not isinstance(db_path, (str, os.PathLike)):
        raise NavTestError("A database path is required")
    path = os.fspath(db_path)
    if not isinstance(path, str) or not path.strip():
        raise NavTestError("A database path is required")
    page = await asyncio.to_thread(_fetch_nav_test_page, advertisement_id, url)
    try:
        advertisement = structure_job_page({"url": page.url, "snapshot": page.body})
    except (ValueError, TypeError, RecursionError):
        raise NavTestError("NAV advertisement validation failed") from None
    if not all(
        isinstance(advertisement.get(field), str) and advertisement[field].strip()
        for field in ("position", "company")
    ):
        raise NavTestError("NAV advertisement validation failed")
    if not any(
        advertisement.get(field)
        for field in (
            "work_tasks",
            "required",
            "requirements",
            "unparsed_required",
            "requirements_coverage_uncertain",
            "qualification_groups",
            "preferred",
            "communication",
        )
    ):
        raise NavTestError("NAV advertisement validation failed")

    try:
        evaluation = evaluate_job_ad(
            advertisement,
            db_path=db_path,
            candidate_profile=candidate_profile,
            today=today,
            commute_provider=None,
        )
    except (ValueError, TypeError, OSError, sqlite3.Error):
        raise NavTestError("NAV advertisement evaluation failed") from None
    evaluation["verified"] = True
    history = evaluation.get("history_match") or {}
    if (
        evaluation.get("duplicate") is False
        and evaluation.get("continue_evaluation") is True
        and not history.get("requires_confirmation")
    ):
        model_analysis = await job_ollama.maybe_analyze(evaluation)
        if model_analysis is not None:
            evaluation["ollama_analysis"] = model_analysis
    return evaluation
