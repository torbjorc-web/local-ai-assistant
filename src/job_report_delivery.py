import hashlib
import json
import os
import smtplib
from datetime import date
from email.message import EmailMessage
from pathlib import Path

SMTP_TIMEOUT_SECONDS = 30
DEFAULT_STATE_PATH = "data/job-report-last-sent.json"


class JobReportEmailConfigurationError(RuntimeError):
    """Raised when JobAgent email delivery is not configured correctly."""


def deduplicate_delivery(
    delivery,
    *,
    state_path,
    today_func=date.today,
):
    state_path = Path(state_path)

    def deduplicated(report):
        digest = hashlib.sha256(report.encode("utf-8")).hexdigest()
        today = today_func().isoformat()

        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}

        if state.get("date") == today and state.get("sha256") == digest:
            return None

        result = delivery(report)

        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(
            json.dumps({"date": today, "sha256": digest}),
            encoding="utf-8",
        )

        return result

    return deduplicated


def deliver_job_report(
    *,
    report,
    recipient,
    sender,
    smtp_host,
    smtp_port,
    password,
    smtp_factory=smtplib.SMTP,
):
    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = "JobAgent – dagens jobber"
    message.set_content(report)

    with smtp_factory(
        smtp_host,
        smtp_port,
        timeout=SMTP_TIMEOUT_SECONDS,
    ) as smtp:
        smtp.starttls()
        smtp.login(
            sender,
            password,
        )
        smtp.send_message(
            message,
        )


def create_job_report_email_delivery(
    *,
    deliver_func=deliver_job_report,
    state_path=None,
):
    required_variables = [
        "JOB_REPORT_EMAIL_TO",
        "JOB_REPORT_EMAIL_FROM",
        "JOB_REPORT_SMTP_HOST",
        "JOB_REPORT_SMTP_PORT",
        "JOB_REPORT_SMTP_PASSWORD",
    ]

    for variable in required_variables:
        if not os.environ.get(variable):
            raise JobReportEmailConfigurationError(
                f"Missing required configuration: {variable}"
            )

    recipient = os.environ["JOB_REPORT_EMAIL_TO"]
    sender = os.environ["JOB_REPORT_EMAIL_FROM"]
    smtp_host = os.environ["JOB_REPORT_SMTP_HOST"]
    smtp_port = int(
        os.environ["JOB_REPORT_SMTP_PORT"]
    )
    password = os.environ[
        "JOB_REPORT_SMTP_PASSWORD"
    ]

    def delivery(report):
        return deliver_func(
            report=report,
            recipient=recipient,
            sender=sender,
            smtp_host=smtp_host,
            smtp_port=smtp_port,
            password=password,
        )

    return deduplicate_delivery(
        delivery,
        state_path=(
            state_path
            or os.environ.get("JOB_REPORT_STATE_PATH")
            or DEFAULT_STATE_PATH
        ),
    )
