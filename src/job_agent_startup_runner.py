import argparse
import asyncio
import json
import logging
import os
from pathlib import Path

from src.job_agent import (
    create_job_agent_runtime,
    format_daily_job_recommendations,
    format_daily_report_summary,
    run_daily_job_workflow,
    report_further_evaluation,
    report_recommendations,
    sanitize_report_data,
)
from src.job_report_delivery import (
    create_job_report_email_delivery,
)
from src.services.jobagent_timing import measure
from src.services.job_filters import oslo_today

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
        today_func=oslo_today,
        dry_run=False,
        commute_provider=None,
        proposal_queue=None,
    ):
        self.runtime = runtime
        self.proposal_queue = proposal_queue
        self.commute_provider = commute_provider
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

                if self.commute_provider is not None:
                    workflow_kwargs["commute_provider"] = (
                        self.commute_provider
                    )

                if self.dry_run:
                    workflow_kwargs[
                        "persist_candidate_func"
                    ] = None

                result = await self.workflow_func(
                    **workflow_kwargs
                )
                return self._enqueue_proposals(result)

            if attempt < self.max_readiness_attempts:
                await self.sleep_func(
                    self.retry_seconds
                )

        raise JobAgentStartupTimeoutError(
            "JobAgent did not become ready."
        )

    def _enqueue_proposals(self, result):
        # Only approval metadata is stored; jobs.db is never written.
        if (
            self.dry_run
            or self.proposal_queue is None
            or not isinstance(result, dict)
            or not result.get("registration_proposals")
        ):
            return result

        from src.job_approval import enqueue_registration_proposals

        try:
            outcome = enqueue_registration_proposals(
                result["registration_proposals"],
                queue=self.proposal_queue,
                db_path=self.runtime.db_path,
            )
        except Exception as error:
            return {
                **result,
                "proposal_queue_error": type(error).__name__,
            }

        return {
            **result,
            "registration_proposals": outcome["enqueued"],
            "skipped_registration_proposals": outcome["skipped"],
        }


def create_commute_provider(env=None):
    from src.services.commute import commute_provider_from_env

    env = os.environ if env is None else env

    if env.get("JOB_AGENT_COMMUTE_ENABLED", "").strip().lower() != "true":
        return None

    return commute_provider_from_env(env)


async def main(
    *,
    dry_run=False,
):
    runtime = create_job_agent_runtime()

    runner_kwargs = {}
    commute_provider = create_commute_provider()

    if commute_provider is not None:
        runner_kwargs["commute_provider"] = commute_provider

    if not dry_run:
        from src.job_approval import create_job_approval_queue

        try:
            proposal_queue = create_job_approval_queue(runtime.db_path)
        except Exception:
            proposal_queue = None
        if proposal_queue is not None:
            runner_kwargs["proposal_queue"] = proposal_queue

    runner = DailyJobStartupRunner(
        runtime=runtime,
        dry_run=dry_run,
        **runner_kwargs,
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
            "registration_proposals_count": len(
                result.get("registration_proposals", [])
            ),
        }

        if args.details:
            summary["registration_proposals"] = result.get(
                "registration_proposals", []
            )
            summary["new_candidates"] = result[
                "new_candidates"
            ]
            summary["evaluated_candidates"] = result[
                "evaluated_candidates"
            ]
            summary["discovery_diagnostics"] = result[
                "discovery_diagnostics"
            ]

        with measure("report_formatting"):
            output = json.dumps(
                sanitize_report_data(summary), ensure_ascii=False,
            )
        print(output)
    else:
        formatted_recommendations = (
            format_daily_report_summary(result, oslo_today())
            + "\n\n"
            + format_daily_job_recommendations(
                report_recommendations(result),
                republication_matches=result.get(
                    "republication_matches", []
                ),
                registration_proposals=result.get(
                    "registration_proposals", []
                ),
                further_evaluation=report_further_evaluation(result),
                evaluated_candidates=result.get("evaluated_candidates", []),
                history_matches=result.get("history_matches", []),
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
    timing_logger = logging.getLogger("jobagent.timing")
    timing_logger.setLevel(logging.INFO)
    timing_logger.addHandler(logging.StreamHandler())
    timing_logger.propagate = False
    run_cli()
