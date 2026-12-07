from pathlib import Path

from src.job_agent import (
    add_job_candidate,
    get_job_action_queue,
    mark_job_as_applied,
)
from src.services.job_evaluation import evaluate_job_ad
from src.tools.registry import ToolDefinition


JOB_EVALUATE_TOOL_NAME = "job_evaluate"
JOB_MARK_AS_APPLIED_TOOL_NAME = "job_mark_as_applied"
JOB_ADD_CANDIDATE_TOOL_NAME = "job_add_candidate"
JOB_GET_ACTION_QUEUE_TOOL_NAME = "job_get_action_queue"


def create_job_evaluate_tool(
    db_path: Path,
) -> ToolDefinition:
    async def job_evaluate(
        job_ad: dict,
        candidate_profile: dict | None = None,
        known_fields: dict[str, bool] | None = None,
        scores: dict[str, int] | None = None,
    ) -> dict:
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
