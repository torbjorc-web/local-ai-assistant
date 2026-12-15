import argparse
import asyncio
import json
import os
from datetime import date
from pathlib import Path

from src.job_agent import (
    create_job_agent_runtime,
    format_daily_job_recommendations,
    run_daily_job_workflow,
)
from src.job_report_delivery import (
    create_job_report_email_delivery,
)

DEFAULT_DAILY_SUMMARY_PATH = (
    Path(__file__).resolve().parents[1]
    / "data"
    / "logs"
    / "daily-job-recommendations.txt"
)


class JobAgentStartupTimeoutError(RuntimeError):
    """Raised when JobAgent does not become ready in time."""


class DailyJobStartupRunner:
    def __init__(
        self,
        *,
        runtime,
        workflow_func=run_daily_job_workflow,
        sleep_func=asyncio.sleep,
        retry_seconds=5,
        max_readiness_attempts=12,
        today_func=date.today,
        dry_run=False,
    ):
        self.runtime = runtime
        self.workflow_func = workflow_func
        self.sleep_func = sleep_func
        self.retry_seconds = retry_seconds
        self.max_readiness_attempts = max_readiness_attempts
        self.today_func = today_func
        self.dry_run = dry_run

    async def run(self):
        for attempt in range(
            1,
            self.max_readiness_attempts + 1,
        ):
            readiness = await self.runtime.readiness()

            if readiness["ready"]:
                workflow_kwargs = {
                    "today": self.today_func(),
                    "db_path": self.runtime.db_path,
                    "search_service": self.runtime.search_service,
                    "page_reader": self.runtime.page_reader,
                    "arbeidsplassen_provider": getattr(
                        self.runtime,
                        "arbeidsplassen_provider",
                        None,
                    ),
                }

                if self.dry_run:
                    workflow_kwargs[
                        "persist_candidate_func"
                    ] = None

                return await self.workflow_func(
                    **workflow_kwargs
                )

            if attempt < self.max_readiness_attempts:
                await self.sleep_func(
                    self.retry_seconds
                )

        raise JobAgentStartupTimeoutError(
            "JobAgent did not become ready."
        )


async def main(
    *,
    dry_run=False,
):
    runtime = create_job_agent_runtime()

    runner = DailyJobStartupRunner(
        runtime=runtime,
        dry_run=dry_run,
    )

    return await runner.run()


def run_cli(
    argv=None,
    output_path=None,
    delivery_func=None,
):
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run the daily workflow without persisting new candidates.",
    )
    parser.add_argument(
        "--details",
        action="store_true",
        help="Include candidate and evaluation details in dry-run output.",
    )

    args = parser.parse_args(argv)

    if (
        delivery_func is None
        and not args.dry_run
        and os.getenv(
            "JOB_REPORT_EMAIL_ENABLED",
            "",
        ).strip().lower() == "true"
    ):
        delivery_func = (
            create_job_report_email_delivery()
        )

    result = asyncio.run(
        main(
            dry_run=args.dry_run,
        )
    )

    if args.dry_run:
        summary = {
            "dry_run": args.dry_run,
            "created_count": result["created_count"],
            "duplicate_count": result["duplicate_count"],
            "new_candidates_count": len(
                result["new_candidates"]
            ),
            "evaluated_candidates_count": len(
                result["evaluated_candidates"]
            ),
            "action_queue_count": len(
                result["action_queue"]
            ),
        }

        if args.details:
            summary["new_candidates"] = result[
                "new_candidates"
            ]
            summary["evaluated_candidates"] = result[
                "evaluated_candidates"
            ]
            summary["discovery_diagnostics"] = result[
                "discovery_diagnostics"
            ]

        print(
            json.dumps(
                summary,
                ensure_ascii=False,
            )
        )
    else:
        formatted_recommendations = (
            format_daily_job_recommendations(
                result.get("recommendations", []),
                republication_matches=result.get(
                    "republication_matches", []
                ),
            )
        )

        print(
            formatted_recommendations
        )

        resolved_output_path = (
            output_path
            if output_path is not None
            else DEFAULT_DAILY_SUMMARY_PATH
        )

        resolved_output_path = Path(resolved_output_path)
        resolved_output_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )
        resolved_output_path.write_text(
            formatted_recommendations,
            encoding="utf-8",
        )

        if delivery_func is not None:
            delivery_func(
                formatted_recommendations
            )

    return result

if __name__ == "__main__":
    run_cli()
