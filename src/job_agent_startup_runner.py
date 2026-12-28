import argparse
import asyncio
import json
import logging
import os
from pathlib import Path

from src.config import require_job_agent_runner_enabled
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
    JobReportEmailConfigurationError,
    create_job_report_email_delivery,
    deliver_synthetic_test_email,
)
from src.jobagent_execution_lock import jobagent_execution_lock
from src.services.jobagent_timing import measure
from src.services.job_filters import oslo_today

DEFAULT_DAILY_SUMMARY_PATH = (
    Path(__file__).resolve().parents[1]
    / "data"
    / "logs"
    / "daily-job-recommendations.txt"
)


def _configured_daily_summary_path():
    configured_path = os.environ.get("JOB_REPORT_OUTPUT_PATH")
    if configured_path is None:
        return DEFAULT_DAILY_SUMMARY_PATH
    if not configured_path.strip():
        raise ValueError(
            "JOB_REPORT_OUTPUT_PATH must not be empty or whitespace"
        )
    return Path(configured_path)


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
    ):
        self.runtime = runtime
        self.commute_provider = commute_provider
        self.workflow_func = workflow_func
        self.sleep_func = sleep_func
        self.retry_seconds = retry_seconds
        self.max_readiness_attempts = max_readiness_attempts
        self.today_func = today_func
        self.dry_run = dry_run

    async def run(self):
        require_job_agent_runner_enabled()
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
    require_job_agent_runner_enabled()
    runtime = create_job_agent_runtime()

    runner_kwargs = {}
    commute_provider = create_commute_provider()

    if commute_provider is not None:
        runner_kwargs["commute_provider"] = commute_provider

    runner = DailyJobStartupRunner(
        runtime=runtime,
        dry_run=dry_run,
        **runner_kwargs,
    )

    return await runner.run()


def _format_daily_report(result):
    try:
        return sanitize_report_data(
            format_daily_report_summary(result, oslo_today())
            + "\n\n"
            + format_daily_job_recommendations(
                report_recommendations(result),
                republication_matches=result.get("republication_matches", []),
                registration_proposals=result.get("registration_proposals", []),
                further_evaluation=report_further_evaluation(result),
                evaluated_candidates=result.get("evaluated_candidates", []),
                history_matches=result.get("history_matches", []),
                ollama_activation=result.get("ollama_activation", "disabled"),
            )
        )
    except Exception:
        raise RuntimeError("Report formatting failed.") from None


def _run_cli(
    argv=None,
    output_path=None,
    delivery_func=None,
):
    require_job_agent_runner_enabled()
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
    parser.add_argument(
        "--preview-report",
        action="store_true",
        help="Print the full sanitized report during a dry run.",
    )
    parser.add_argument(
        "--smtp-test",
        action="store_true",
        help="Send one synthetic test email to the configured recipient.",
    )

    args = parser.parse_args(argv)

    if args.smtp_test:
        if args.dry_run or args.details or args.preview_report:
            parser.error("--smtp-test cannot be combined with report options")
        try:
            deliver_synthetic_test_email()
        except JobReportEmailConfigurationError:
            raise
        except Exception:
            raise RuntimeError(
                "SMTP test delivery failed; delivery may be uncertain."
            ) from None
        print("SMTP test accepted.")
        return None

    if args.preview_report and not args.dry_run:
        parser.error("--preview-report requires --dry-run")

    report_output_path = None
    if not args.dry_run and output_path is None:
        report_output_path = _configured_daily_summary_path()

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

    if args.preview_report:
        output = _format_daily_report(result)
        print(output)
    elif args.dry_run:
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
        formatted_recommendations = _format_daily_report(result)

        print(
            formatted_recommendations
        )

        resolved_output_path = (
            output_path
            if output_path is not None
            else report_output_path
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


def run_cli(argv=None, output_path=None, delivery_func=None):
    require_job_agent_runner_enabled()
    with jobagent_execution_lock():
        return _run_cli(argv, output_path, delivery_func)


if __name__ == "__main__":
    timing_logger = logging.getLogger("jobagent.timing")
    timing_logger.setLevel(logging.INFO)
    timing_logger.addHandler(logging.StreamHandler())
    timing_logger.propagate = False
    run_cli()
