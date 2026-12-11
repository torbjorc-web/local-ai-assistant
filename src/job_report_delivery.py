import os
import smtplib
from email.message import EmailMessage


class JobReportEmailConfigurationError(RuntimeError):
    """Raised when JobAgent email delivery is not configured correctly."""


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

    return delivery
