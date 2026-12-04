from pathlib import Path

from src.services.job_evaluation import evaluate_job_ad
from src.tools.registry import ToolDefinition


JOB_EVALUATE_TOOL_NAME = "job_evaluate"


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
