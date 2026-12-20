from pathlib import Path
import zipfile
from xml.etree import ElementTree

from src.job_agent import (
    add_job_candidate,
    find_jobs_by_text,
    get_candidate_cv_path,
    get_job_action_queue,
    mark_job_as_applied,
)
from src.services.job_evaluation import evaluate_job_ad
from src.services.candidate_profile import (
    build_candidate_profile,
    discover_candidate_skills,
    read_cv_text,
)
from src.tools.registry import ToolDefinition
from src.services.ego_browser import EgoBrowserService
from src.services.job_network import create_job_search_service, readonly_network_enabled
from src.services.job_readonly_reader import ReadOnlyJobPageReader
from src.web_search import WebSearchService


JOB_EVALUATE_TOOL_NAME = "job_evaluate"
JOB_MARK_AS_APPLIED_TOOL_NAME = "job_mark_as_applied"
JOB_ADD_CANDIDATE_TOOL_NAME = "job_add_candidate"
JOB_GET_ACTION_QUEUE_TOOL_NAME = "job_get_action_queue"
JOB_FIND_ADVERTISEMENT_TOOL_NAME = "job_find_advertisement"
JOB_FIND_EXISTING_TOOL_NAME = "job_find_existing"
JOB_VERIFY_ADVERTISEMENT_TOOL_NAME = "job_verify_advertisement"
JOB_GET_CANDIDATE_PROFILE_TOOL_NAME = "job_get_candidate_profile"


def create_job_get_candidate_profile_tool() -> ToolDefinition:
    async def job_get_candidate_profile(
        skills: list[str] | None = None,
    ) -> dict:
        try:
            cv_text = read_cv_text(
                get_candidate_cv_path(),
            )
        except (
            OSError,
            ValueError,
            KeyError,
            EOFError,
            zipfile.BadZipFile,
            ElementTree.ParseError,
        ):
            raise ValueError(
                "Candidate CV is unavailable or unreadable."
            ) from None

        if skills is not None:
            profile = build_candidate_profile(
                cv_text,
                skills,
            )
            return {"skills": profile["skills"]}

        candidate_profile = build_candidate_profile(
            cv_text,
            discover_candidate_skills(cv_text),
        )
        return {
            "skills": {
                skill: {
                    "status": evidence["status"],
                }
                for skill, evidence in candidate_profile["skills"].items()
                if evidence["status"] == "documented"
            },
        }

    return ToolDefinition(
        name=JOB_GET_CANDIDATE_PROFILE_TOOL_NAME,
        description=(
            "Build a structured profile for the requested skills "
            "from the configured candidate CV. Returns only relevant "
            "skill status and evidence; this tool is read-only."
        ),
        parameters={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "skills": {
                    "type": "array",
                    "items": {
                        "type": "string",
                    },
                    "minItems": 1,
                },
            },
        },
        handler=job_get_candidate_profile,
        read_only=True,
        controlled_execution=False,
    )


def create_job_verify_advertisement_tool(
    page_reader=None,
) -> ToolDefinition:
    from src.job_agent import structure_job_page

    async def job_verify_advertisement(
        url: str,
    ) -> dict:
        reader = page_reader
        if reader is None:
            reader = ReadOnlyJobPageReader() if readonly_network_enabled() else EgoBrowserService()

        try:
            page = await reader.read_page(url)

            structured = structure_job_page(
                {
                    "title": page.title,
                    "url": page.url,
                    "snapshot": page.snapshot,
                }
            )
        except ValueError:
            return {
                "verified": False,
                "url": url,
                "reason": (
                    "Page does not contain verifiable "
                    "job advertisement content"
                ),
            }

        return {
            "verified": True,
            "url": structured["url"],
            "job_ad": structured,
        }

    return ToolDefinition(
        name=JOB_VERIFY_ADVERTISEMENT_TOOL_NAME,
        description=(
            "Verify and structure a specific job advertisement URL. "
            "Invalid page content is rejected and raw page content "
            "is never returned. This tool is read-only."
        ),
        parameters={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "url": {
                    "type": "string",
                },
            },
            "required": [
                "url",
            ],
        },
        handler=job_verify_advertisement,
        read_only=True,
    )


def create_job_find_advertisement_tool(
    search_service,
) -> ToolDefinition:
    from src.job_agent import find_job_advertisement

    service = search_service
    if service is None:
        service = (
            create_job_search_service(max_results=10)
            if readonly_network_enabled()
            else WebSearchService(max_results=10)
        )

    async def job_find_advertisement(
        position: str,
        company: str,
    ) -> dict:
        return find_job_advertisement(
            position=position,
            company=company,
            search_service=service,
        )

    return ToolDefinition(
        name=JOB_FIND_ADVERTISEMENT_TOOL_NAME,
        description=(
            "Find the best specific job advertisement for a known "
            "position and company. Returns a deterministically ranked "
            "preferred URL and alternatives. This tool is read-only."
        ),
        parameters={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "position": {
                    "type": "string",
                },
                "company": {
                    "type": "string",
                },
            },
            "required": [
                "position",
                "company",
            ],
        },
        handler=job_find_advertisement,
        read_only=True,
    )


def create_job_evaluate_tool(
    db_path: Path,
) -> ToolDefinition:
    async def job_evaluate(
        job_ad: dict,
        candidate_profile: dict | None = None,
        known_fields: dict[str, bool] | None = None,
        scores: dict[str, int] | None = None,
    ) -> dict:
        if candidate_profile is not None:
            candidate_profile = {
                key: value for key, value in candidate_profile.items()
                if key != "qualification_assessments"
            }
        return evaluate_job_ad(
            job_ad,
            db_path=db_path,
            candidate_profile=candidate_profile,
            known_fields=known_fields,
            scores=scores,
        )

    return ToolDefinition(
        name=JOB_EVALUATE_TOOL_NAME,
        description=(
            "Evaluate a structured job advertisement "
            "against the configured jobs database and "
            "candidate profile. This tool is read-only."
        ),
        parameters={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "job_ad": {
                    "type": "object",
                },
                "candidate_profile": {
                    "type": "object",
                },
                "known_fields": {
                    "type": "object",
                },
                "scores": {
                    "type": "object",
                },
            },
            "required": [
                "job_ad",
            ],
        },
        handler=job_evaluate,
        read_only=True,
    )


def create_job_find_existing_tool(
    db_path: Path,
) -> ToolDefinition:
    async def job_find_existing(
        query: str | None = None,
        position: str | None = None,
        company: str | None = None,
    ) -> dict:
        return {
            "jobs": find_jobs_by_text(
                db_path=db_path,
                query=query,
                position=position,
                company=company,
            ),
        }

    return ToolDefinition(
        name=JOB_FIND_EXISTING_TOOL_NAME,
        description=(
            "Find existing jobs in the jobs database "
            "by position or company name. "
            "Returns all matching jobs so ambiguous "
            "matches can be resolved before a write."
        ),
        parameters={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "query": {
                    "type": "string",
                },
                "position": {
                    "type": "string",
                },
                "company": {
                    "type": "string",
                },
            },
        },
        handler=job_find_existing,
        read_only=True,
    )


def create_job_mark_as_applied_tool(
    db_path: Path,
) -> ToolDefinition:
    async def job_mark_as_applied(
        job_id: int,
        date_applied: str | None = None,
    ) -> dict:
        return mark_job_as_applied(
            db_path=db_path,
            job_id=job_id,
            date_applied=date_applied,
        )

    return ToolDefinition(
        name=JOB_MARK_AS_APPLIED_TOOL_NAME,
        description=(
            "Mark an existing job as applied in the jobs database."
        ),
        parameters={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "job_id": {
                    "type": "integer",
                },
                "date_applied": {
                    "type": "string",
                },
            },
            "required": [
                "job_id",
            ],
        },
        handler=job_mark_as_applied,
        read_only=False,
        controlled_execution=True,
    )


def create_job_add_candidate_tool(
    db_path: Path,
) -> ToolDefinition:
    async def job_add_candidate(
        position: str,
        company_name: str,
        location: str | None = None,
        deadline: str | None = None,
        job_url: str | None = None,
    ) -> dict:
        return add_job_candidate(
            db_path=db_path,
            position=position,
            company_name=company_name,
            location=location,
            deadline=deadline,
            job_url=job_url,
        )

    return ToolDefinition(
        name=JOB_ADD_CANDIDATE_TOOL_NAME,
        description=(
            "Add a new job candidate to the jobs database "
            "with status Vurderes."
        ),
        parameters={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "position": {
                    "type": "string",
                },
                "company_name": {
                    "type": "string",
                },
                "location": {
                    "type": "string",
                },
                "deadline": {
                    "type": "string",
                },
                "job_url": {
                    "type": "string",
                },
            },
            "required": [
                "position",
                "company_name",
            ],
        },
        handler=job_add_candidate,
        read_only=False,
    )


def create_job_get_action_queue_tool(
    db_path: Path,
) -> ToolDefinition:
    async def job_get_action_queue(
        today: str,
    ) -> dict:
        from datetime import date

        jobs = get_job_action_queue(
            db_path=db_path,
            today=date.fromisoformat(today),
        )

        return {
            "jobs": jobs,
        }

    return ToolDefinition(
        name=JOB_GET_ACTION_QUEUE_TOOL_NAME,
        description=(
            "Get unapplied job candidates that need attention "
            "based on their application deadlines."
        ),
        parameters={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "today": {
                    "type": "string",
                },
            },
            "required": [
                "today",
            ],
        },
        handler=job_get_action_queue,
        read_only=True,
    )
