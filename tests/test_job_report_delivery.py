import pytest


def test_deliver_job_report_sends_report_over_smtp():
    from src.job_report_delivery import deliver_job_report

    calls = []

    class FakeSMTP:
        def __init__(self, host, port):
            calls.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def starttls(self):
            calls.append(("starttls",))

        def login(self, username, password):
            calls.append(("login", username, password))

        def send_message(self, message):
            calls.append(("send_message", message))

    deliver_job_report(
        report="SØK I DAG\nSystemforvalter – Example AS",
        recipient="recipient@example.com",
        sender="sender@example.com",
        smtp_host="smtp.example.com",
        smtp_port=587,
        password="test-secret",
        smtp_factory=FakeSMTP,
    )

    assert calls[0] == (
        "connect",
        "smtp.example.com",
        587,
    )
    assert calls[1] == ("starttls",)
    assert calls[2] == (
        "login",
        "sender@example.com",
        "test-secret",
    )

    assert calls[3][0] == "send_message"

    message = calls[3][1]

    assert message["From"] == "sender@example.com"
    assert message["To"] == "recipient@example.com"
    assert message["Subject"] == "JobAgent – dagens jobber"

    body = message.get_content()

    assert (
        "SØK I DAG\nSystemforvalter – Example AS"
        in body
    )

    assert "test-secret" not in body


def test_create_job_report_email_delivery_reads_environment(
    monkeypatch,
):
    from src.job_report_delivery import (
        create_job_report_email_delivery,
    )

    monkeypatch.setenv(
        "JOB_REPORT_EMAIL_TO",
        "recipient@example.com",
    )
    monkeypatch.setenv(
        "JOB_REPORT_EMAIL_FROM",
        "sender@example.com",
    )
    monkeypatch.setenv(
        "JOB_REPORT_SMTP_HOST",
        "smtp.example.com",
    )
    monkeypatch.setenv(
        "JOB_REPORT_SMTP_PORT",
        "587",
    )
    monkeypatch.setenv(
        "JOB_REPORT_SMTP_PASSWORD",
        "test-secret",
    )

    captured = {}

    def fake_deliver_job_report(**kwargs):
        captured.update(kwargs)

    delivery = create_job_report_email_delivery(
        deliver_func=fake_deliver_job_report,
    )

    delivery("Dagens JobAgent-rapport")

    assert captured == {
        "report": "Dagens JobAgent-rapport",
        "recipient": "recipient@example.com",
        "sender": "sender@example.com",
        "smtp_host": "smtp.example.com",
        "smtp_port": 587,
        "password": "test-secret",
    }


def test_create_job_report_email_delivery_requires_configuration(
    monkeypatch,
):
    from src.job_report_delivery import (
        JobReportEmailConfigurationError,
        create_job_report_email_delivery,
    )

    variables = [
        "JOB_REPORT_EMAIL_TO",
        "JOB_REPORT_EMAIL_FROM",
        "JOB_REPORT_SMTP_HOST",
        "JOB_REPORT_SMTP_PORT",
        "JOB_REPORT_SMTP_PASSWORD",
    ]

    for variable in variables:
        monkeypatch.delenv(
            variable,
            raising=False,
        )

    with pytest.raises(
        JobReportEmailConfigurationError,
        match="JOB_REPORT_EMAIL_TO",
    ):
        create_job_report_email_delivery()


@pytest.mark.parametrize(
    "variable",
    [
        "JOB_REPORT_EMAIL_TO",
        "JOB_REPORT_EMAIL_FROM",
        "JOB_REPORT_SMTP_HOST",
        "JOB_REPORT_SMTP_PORT",
        "JOB_REPORT_SMTP_PASSWORD",
    ],
)
@pytest.mark.parametrize("value", [None, ""])
def test_create_job_report_email_delivery_rejects_missing_or_empty_variable(
    monkeypatch, variable, value,
):
    from src.job_report_delivery import (
        JobReportEmailConfigurationError,
        create_job_report_email_delivery,
    )

    for name in (
        "JOB_REPORT_EMAIL_TO",
        "JOB_REPORT_EMAIL_FROM",
        "JOB_REPORT_SMTP_HOST",
        "JOB_REPORT_SMTP_PORT",
        "JOB_REPORT_SMTP_PASSWORD",
    ):
        monkeypatch.setenv(name, "587" if name == "JOB_REPORT_SMTP_PORT" else "value")
    if value is None:
        monkeypatch.delenv(variable)
    else:
        monkeypatch.setenv(variable, value)

    with pytest.raises(JobReportEmailConfigurationError, match=variable):
        create_job_report_email_delivery()
