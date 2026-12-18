import pytest


def test_deliver_job_report_sends_report_over_smtp():
    from src.job_report_delivery import deliver_job_report

    calls = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            calls.append(("connect", host, port, timeout))

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def starttls(self, context=None):
            calls.append(("starttls", context))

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
        30,
    )
    assert calls[1][0] == "starttls"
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
    tmp_path,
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
        state_path=tmp_path / "sent.json",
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


def test_deduplicating_delivery_skips_identical_report_on_same_day(tmp_path):
    from datetime import date

    from src.job_report_delivery import deduplicate_delivery

    sent = []
    delivery = deduplicate_delivery(
        sent.append,
        state_path=tmp_path / "sent.json",
        today_func=lambda: date(2026, 12, 18),
    )

    delivery("rapport A")
    delivery("rapport A")
    delivery("rapport B")

    assert sent == ["rapport A", "rapport B"]


def test_deduplicating_delivery_sends_same_report_on_a_new_day(tmp_path):
    from datetime import date

    from src.job_report_delivery import deduplicate_delivery

    sent = []
    today = [date(2026, 12, 18)]
    delivery = deduplicate_delivery(
        sent.append,
        state_path=tmp_path / "sent.json",
        today_func=lambda: today[0],
    )

    delivery("rapport A")
    today[0] = date(2026, 12, 19)
    delivery("rapport A")

    assert sent == ["rapport A", "rapport A"]


def test_deduplicating_delivery_retries_after_failed_send(tmp_path):
    from datetime import date

    from src.job_report_delivery import deduplicate_delivery

    attempts = []

    def flaky(report):
        attempts.append(report)
        if len(attempts) == 1:
            raise OSError("smtp down")

    delivery = deduplicate_delivery(
        flaky,
        state_path=tmp_path / "sent.json",
        today_func=lambda: date(2026, 12, 18),
    )

    with pytest.raises(OSError):
        delivery("rapport A")
    delivery("rapport A")

    assert attempts == ["rapport A", "rapport A"]


def test_deduplicating_delivery_state_contains_no_report_text(tmp_path):
    from datetime import date

    from src.job_report_delivery import deduplicate_delivery

    state = tmp_path / "sent.json"
    deduplicate_delivery(
        lambda report: None,
        state_path=state,
        today_func=lambda: date(2026, 12, 18),
    )("hemmelig rapporttekst")

    assert "hemmelig" not in state.read_text(encoding="utf-8")


def test_deduplicating_delivery_tolerates_corrupt_state(tmp_path):
    from datetime import date

    from src.job_report_delivery import deduplicate_delivery

    state = tmp_path / "sent.json"
    state.write_text("{not json", encoding="utf-8")
    sent = []

    deduplicate_delivery(
        sent.append,
        state_path=state,
        today_func=lambda: date(2026, 12, 18),
    )("rapport A")

    assert sent == ["rapport A"]


def test_smtp_starttls_requires_verified_context_and_does_not_log_credentials(
    capsys, caplog
):
    import ssl

    from src.job_report_delivery import deliver_job_report

    calls = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self, context=None):
            calls.append(("starttls", context))

        def login(self, username, password):
            calls.append(("login", username, password))

        def send_message(self, message):
            calls.append(("send",))

    deliver_job_report(
        report="Synthetic report",
        recipient="recipient@example.test",
        sender="sender@example.test",
        smtp_host="smtp.example.test",
        smtp_port=587,
        password="SYNTHETIC_SMTP_PASSWORD",
        smtp_factory=FakeSMTP,
    )

    context = calls[0][1]
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname
    assert [call[0] for call in calls] == ["starttls", "login", "send"]
    output = capsys.readouterr()
    assert "SYNTHETIC_SMTP_PASSWORD" not in output.out + output.err + caplog.text


@pytest.mark.parametrize("reason", ["invalid certificate", "hostname mismatch"])
def test_smtp_tls_verification_failure_never_falls_back_or_authenticates(reason):
    import ssl

    from src.job_report_delivery import deliver_job_report

    calls = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self, context=None):
            calls.append("starttls")
            if (
                context is not None
                and context.verify_mode == ssl.CERT_REQUIRED
                and context.check_hostname
            ):
                raise ssl.SSLCertVerificationError(reason)

        def login(self, username, password):
            calls.append("login")

        def send_message(self, message):
            calls.append("send")

    with pytest.raises(ssl.SSLCertVerificationError):
        deliver_job_report(
            report="Synthetic report",
            recipient="recipient@example.test",
            sender="sender@example.test",
            smtp_host="smtp.example.test",
            smtp_port=587,
            password="synthetic-password",
            smtp_factory=FakeSMTP,
        )

    assert calls == ["starttls"]


@pytest.fixture
def synthetic_smtp_environment(monkeypatch, tmp_path):
    values = {
        "JOB_REPORT_EMAIL_TO": "configured@example.test",
        "JOB_REPORT_EMAIL_FROM": "sender@example.test",
        "JOB_REPORT_SMTP_HOST": "smtp.example.test",
        "JOB_REPORT_SMTP_PORT": "587",
        "JOB_REPORT_SMTP_PASSWORD": "SYNTHETIC_SMTP_PASSWORD",
        "JOB_REPORT_STATE_PATH": str(tmp_path / "delivery.json"),
        "JOB_AGENT_DB_PATH": str(tmp_path / "jobs.db"),
        "JOB_APPROVAL_DB_PATH": str(tmp_path / "approval.db"),
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    (tmp_path / "delivery.json").write_text("existing state", encoding="utf-8")
    (tmp_path / "jobs.db").write_bytes(b"synthetic database")
    return tmp_path


def test_synthetic_email_uses_configured_recipient_without_touching_state_or_database(
    synthetic_smtp_environment, capsys, caplog
):
    from src import job_report_delivery

    tmp_path = synthetic_smtp_environment
    messages = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self, context=None):
            pass

        def login(self, username, password):
            pass

        def send_message(self, message):
            messages.append(message)

    job_report_delivery.deliver_synthetic_test_email(smtp_factory=FakeSMTP)

    assert len(messages) == 1
    assert messages[0]["To"] == "configured@example.test"
    assert messages[0]["Subject"] == "[TEST] JobAgent SMTP delivery verification"
    assert "No job discovery or database registration was performed." in (
        messages[0].get_content()
    )
    assert (tmp_path / "delivery.json").read_text(encoding="utf-8") == "existing state"
    assert (tmp_path / "jobs.db").read_bytes() == b"synthetic database"
    assert not (tmp_path / "approval.db").exists()
    output = capsys.readouterr()
    assert "SYNTHETIC_SMTP_PASSWORD" not in output.out + output.err + caplog.text


def test_synthetic_email_does_not_retry_ambiguous_smtp_failure(
    synthetic_smtp_environment
):
    from src import job_report_delivery

    attempts = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self, context=None):
            pass

        def login(self, username, password):
            pass

        def send_message(self, message):
            attempts.append("send")
            raise TimeoutError("synthetic ambiguous delivery")

    with pytest.raises(TimeoutError):
        job_report_delivery.deliver_synthetic_test_email(smtp_factory=FakeSMTP)

    assert attempts == ["send"]
    assert (synthetic_smtp_environment / "delivery.json").read_text(
        encoding="utf-8"
    ) == "existing state"


def test_synthetic_email_does_not_accept_a_recipient_override(
    synthetic_smtp_environment
):
    from src import job_report_delivery

    send = getattr(job_report_delivery, "deliver_synthetic_test_email", None)
    assert callable(send)

    def forbidden_smtp(*args, **kwargs):
        pytest.fail("A recipient override must never start SMTP")

    with pytest.raises(TypeError):
        send(recipient="other@example.test", smtp_factory=forbidden_smtp)
    assert (synthetic_smtp_environment / "delivery.json").read_text(
        encoding="utf-8"
    ) == "existing state"


def test_normal_email_delivery_failure_does_not_expose_credentials(
    synthetic_smtp_environment, capsys, caplog
):
    import smtplib
    import traceback

    from src.job_report_delivery import (
        JobReportEmailDeliveryError,
        create_job_report_email_delivery,
    )

    calls = []

    def failed_delivery(**kwargs):
        calls.append(True)
        raise smtplib.SMTPAuthenticationError(535, b"SYNTHETIC_SMTP_PASSWORD")

    delivery = create_job_report_email_delivery(deliver_func=failed_delivery)
    with pytest.raises(JobReportEmailDeliveryError) as error:
        delivery("Synthetic report")

    output = capsys.readouterr()
    assert "SYNTHETIC_SMTP_PASSWORD" not in (
        output.out + output.err + caplog.text
        + "".join(traceback.format_exception(error.value))
    )
    assert calls == [True]
    assert (synthetic_smtp_environment / "delivery.json").read_text(
        encoding="utf-8"
    ) == "existing state"


@pytest.mark.parametrize("reason", ["untrusted", "hostname"])
def test_smtp_tls_rejects_real_invalid_certificate_handshakes(reason, tmp_path):
    pytest.importorskip("cryptography")
    import datetime
    import ssl

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    from src.job_report_delivery import deliver_job_report

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "valid.example.test")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName("valid.example.test")]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / "synthetic-cert.pem"
    key_path = tmp_path / "synthetic-key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    ))
    calls = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self, context=None):
            assert context is not None
            if reason == "hostname":
                context.load_verify_locations(cafile=str(cert_path))
            server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server_context.load_cert_chain(str(cert_path), str(key_path))
            client_in, client_out = ssl.MemoryBIO(), ssl.MemoryBIO()
            server_in, server_out = ssl.MemoryBIO(), ssl.MemoryBIO()
            client = context.wrap_bio(
                client_in, client_out, server_hostname=(
                    "wrong.example.test" if reason == "hostname" else "valid.example.test"
                ),
            )
            server = server_context.wrap_bio(server_in, server_out, server_side=True)
            for _ in range(10):
                try:
                    client.do_handshake()
                except ssl.SSLWantReadError:
                    pass
                server_in.write(client_out.read())
                try:
                    server.do_handshake()
                except ssl.SSLWantReadError:
                    pass
                client_in.write(server_out.read())
            pytest.fail("Invalid TLS handshake unexpectedly succeeded")

        def login(self, username, password):
            calls.append("login")

        def send_message(self, message):
            calls.append("send")

    with pytest.raises(ssl.SSLCertVerificationError) as error:
        deliver_job_report(
            report="Synthetic report",
            recipient="recipient@example.test",
            sender="sender@example.test",
            smtp_host="smtp.example.test",
            smtp_port=587,
            password="synthetic-password",
            smtp_factory=FakeSMTP,
        )

    assert ("hostname mismatch" in error.value.verify_message.lower()) is (
        reason == "hostname"
    )
    assert calls == []
