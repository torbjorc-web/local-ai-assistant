import os
from pathlib import Path, PureWindowsPath
import socket
import sqlite3
import smtplib
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
SERVICE_PATH = ROOT / "systemd" / "jobagent-linux-runner.service"
TIMER_PATH = ROOT / "systemd" / "jobagent-linux-runner.timer"


def _runner():
    from src import jobagent_linux_runner

    return jobagent_linux_runner


def _test_roots(monkeypatch, tmp_path):
    runner = _runner()
    monkeypatch.setattr(runner, "APP_DIRECTORY", tmp_path / "app")
    monkeypatch.setattr(runner, "INPUT_DIRECTORY", tmp_path / "input")
    monkeypatch.setattr(runner, "REPORT_DIRECTORY", tmp_path / "reports")
    monkeypatch.setattr(runner, "STATE_DIRECTORY", tmp_path / "state")
    monkeypatch.setattr(runner, "LOCK_DIRECTORY", tmp_path / "run")
    return runner


@pytest.mark.parametrize(
    ("job_enabled", "runner_enabled"),
    [
        ("false", "true"),
        ("true", "false"),
        ("", "true"),
        ("true", ""),
        ("invalid", "true"),
        ("true", "invalid"),
    ],
)
def test_linux_runner_requires_both_explicit_activation_flags(
    monkeypatch, job_enabled, runner_enabled
):
    runner = _runner()
    monkeypatch.setenv("JOB_AGENT_ENABLED", job_enabled)
    monkeypatch.setenv("JOB_AGENT_RUNNER_ENABLED", runner_enabled)

    with pytest.raises(RuntimeError, match="JOB_AGENT"):
        runner.main()


def test_linux_runner_defaults_to_disabled_and_does_not_touch_resources(
    monkeypatch,
):
    runner = _runner()
    monkeypatch.delenv("JOB_AGENT_ENABLED", raising=False)
    monkeypatch.delenv("JOB_AGENT_RUNNER_ENABLED", raising=False)
    invoked = []

    from src import job_agent_startup_runner

    monkeypatch.setattr(
        job_agent_startup_runner,
        "run_cli",
        lambda *args: invoked.append(args),
    )
    monkeypatch.setattr(
        sqlite3, "connect",
        lambda *args, **kwargs: pytest.fail("Database access is forbidden"),
    )
    monkeypatch.setattr(
        smtplib, "SMTP",
        lambda *args, **kwargs: pytest.fail("SMTP is forbidden"),
    )
    monkeypatch.setattr(
        socket, "create_connection",
        lambda *args, **kwargs: pytest.fail("Network access is forbidden"),
    )

    with pytest.raises(RuntimeError, match="JOB_AGENT"):
        runner.main()

    assert invoked == []


def test_linux_runner_defaults_are_disabled_and_use_linux_paths():
    runner = _runner()
    environment = {}

    runner.configure_environment(environment)

    assert environment["JOB_AGENT_ENABLED"] == "false"
    assert environment["JOB_AGENT_RUNNER_ENABLED"] == "false"
    assert environment["JOB_REPORT_EMAIL_ENABLED"] == "false"
    for key in (
        "PROJECT_ROOT",
        "JOB_AGENT_DB_PATH",
        "JOB_AGENT_CV_PATH",
        "JOB_REPORT_OUTPUT_PATH",
        "JOB_REPORT_STATE_PATH",
        "JOB_AGENT_EXECUTION_LOCK_PATH",
        "TESSERACT_COMMAND",
    ):
        value = environment[key]
        assert Path(value).is_absolute()
        assert not PureWindowsPath(value).drive
        assert "\\" not in value


def test_linux_paths_are_separate_and_confined_to_their_write_roots(
    monkeypatch, tmp_path
):
    runner = _test_roots(monkeypatch, tmp_path)
    environment = {}

    runner.configure_environment(environment)

    report = Path(environment["JOB_REPORT_OUTPUT_PATH"])
    state = Path(environment["JOB_REPORT_STATE_PATH"])
    lock = Path(environment["JOB_AGENT_EXECUTION_LOCK_PATH"])
    assert report.is_relative_to(runner.REPORT_DIRECTORY)
    assert state.is_relative_to(runner.STATE_DIRECTORY)
    assert lock.is_relative_to(runner.LOCK_DIRECTORY)
    assert len({report, state, lock}) == 3
    assert len({report.parent, state.parent, lock.parent}) == 3


def test_linux_runner_rejects_report_path_outside_runtime_write_root(
    monkeypatch, tmp_path
):
    runner = _test_roots(monkeypatch, tmp_path)
    environment = {}
    runner.configure_environment(environment)
    environment["JOB_REPORT_OUTPUT_PATH"] = str(
        tmp_path / "outside" / "report.txt"
    )

    with pytest.raises(ValueError, match="JOB_REPORT_OUTPUT_PATH"):
        runner.configure_environment(environment)


def test_linux_runner_rejects_windows_data_paths():
    runner = _runner()
    environment = {}
    runner.configure_environment(environment)
    environment["JOB_AGENT_DB_PATH"] = r"C:\production\jobs.db"

    with pytest.raises(ValueError, match="JOB_AGENT_DB_PATH"):
        runner.configure_environment(environment)


def test_linux_runner_rejects_email_opt_in_before_invoking_jobagent(
    monkeypatch,
):
    runner = _runner()
    monkeypatch.setenv("JOB_AGENT_ENABLED", "true")
    monkeypatch.setenv("JOB_AGENT_RUNNER_ENABLED", "true")
    monkeypatch.setenv("JOB_REPORT_EMAIL_ENABLED", "true")
    invoked = []

    from src import job_agent_startup_runner

    monkeypatch.setattr(
        job_agent_startup_runner,
        "run_cli",
        lambda *args: invoked.append(args),
    )
    monkeypatch.setattr(
        smtplib, "SMTP",
        lambda *args, **kwargs: pytest.fail("SMTP is forbidden"),
    )

    with pytest.raises(RuntimeError, match="email"):
        runner.main()

    assert invoked == []


@pytest.mark.parametrize("argument", ["--smtp-test", "--smtp-t"])
def test_linux_runner_rejects_smtp_test_option_and_abbreviations(
    monkeypatch, argument
):
    runner = _runner()
    monkeypatch.setenv("JOB_AGENT_ENABLED", "true")
    monkeypatch.setenv("JOB_AGENT_RUNNER_ENABLED", "true")
    monkeypatch.setenv("JOB_REPORT_EMAIL_ENABLED", "false")
    monkeypatch.setenv("JOB_REPORT_EMAIL_TO", "synthetic@example.invalid")
    monkeypatch.setenv("JOB_REPORT_EMAIL_FROM", "runner@example.invalid")
    monkeypatch.setenv("JOB_REPORT_SMTP_HOST", "smtp.example.invalid")
    monkeypatch.setenv("JOB_REPORT_SMTP_PORT", "587")
    monkeypatch.setenv("JOB_REPORT_SMTP_PASSWORD", "not-a-secret")
    invoked = []

    from src import job_agent_startup_runner

    monkeypatch.setattr(
        job_agent_startup_runner,
        "run_cli",
        lambda *args: invoked.append(args),
    )

    with pytest.raises(RuntimeError, match="SMTP test mode"):
        runner.main([argument])

    assert invoked == []


def test_linux_runner_reuses_posix_lock_between_processes(monkeypatch, tmp_path):
    lock_path = tmp_path / "runner.lock"
    child_code = """
import time
from src.jobagent_execution_lock import jobagent_execution_lock
with jobagent_execution_lock():
    print("locked", flush=True)
    time.sleep(1)
"""
    monkeypatch.setenv("JOB_AGENT_EXECUTION_LOCK_PATH", str(lock_path))
    environment = os.environ.copy()
    environment["JOB_AGENT_EXECUTION_LOCK_PATH"] = str(lock_path)
    process = subprocess.Popen(
        [sys.executable, "-c", child_code],
        cwd=ROOT,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert process.stdout.readline().strip() == "locked"
        from src.jobagent_execution_lock import (
            JobAgentAlreadyRunningError,
            jobagent_execution_lock,
        )

        with pytest.raises(JobAgentAlreadyRunningError):
            with jobagent_execution_lock():
                pass
    finally:
        process.communicate(timeout=5)
        assert process.returncode == 0


def test_systemd_service_is_hardened_and_disabled_by_default():
    service = SERVICE_PATH.read_text(encoding="utf-8")

    for directive in (
        "Type=oneshot",
        "User=jobagent",
        "Group=jobagent",
        "NoNewPrivileges=yes",
        "ProtectSystem=strict",
        "ProtectHome=yes",
        "PrivateTmp=yes",
        "CapabilityBoundingSet=",
        "UMask=0077",
        "StandardOutput=journal",
        "StandardError=journal",
        "Restart=no",
        "JOB_AGENT_ENABLED=false",
        "JOB_AGENT_RUNNER_ENABLED=false",
        "JOB_REPORT_EMAIL_ENABLED=false",
        "RestrictAddressFamilies=AF_UNIX",
        "IPAddressDeny=any",
        "ReadWritePaths=",
        "/opt/jobagent/venv/bin/python",
    ):
        assert directive in service
    assert "[Install]" not in service
    assert "docker.sock" not in service
    assert "Environment=JOB_REPORT_SMTP_PASSWORD" not in service
    assert "UnsetEnvironment=" in service
    assert "JOB_REPORT_SMTP_PASSWORD" in service.split("UnsetEnvironment=", 1)[1]


def test_systemd_timer_requires_explicit_enablement_and_has_no_persistence():
    timer = TIMER_PATH.read_text(encoding="utf-8")

    assert TIMER_PATH.is_relative_to(ROOT)
    assert "OnCalendar=*-*-* 06:00:00 Europe/Oslo" in timer
    assert "Persistent=false" in timer
    assert "Unit=jobagent-linux-runner.service" in timer
    assert "[Install]" in timer
    assert "WantedBy=timers.target" in timer
    assert "systemctl enable" not in timer


def test_linux_units_deny_network_and_have_no_docker_or_ollama_dependency():
    service = SERVICE_PATH.read_text(encoding="utf-8").lower()
    runner_source = (
        ROOT / "src" / "jobagent_linux_runner.py"
    ).read_text(encoding="utf-8").lower()

    assert "privatenetwork=yes" in service
    assert "restrictaddressfamilies=af_unix" in service
    assert "docker" not in service + runner_source
    assert "ollama" not in service + runner_source
    assert "smtp_password" not in runner_source
