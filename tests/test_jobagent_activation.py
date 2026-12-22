import asyncio
import json
import os
from pathlib import Path
import smtplib
import socket
import sqlite3
import subprocess

import pytest

from src import config, job_agent, job_agent_startup_runner as runner


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, False), ("", False), ("invalid", False), ("false", False),
     ("true", True), (" TRUE ", True)],
)
def test_jobagent_requires_explicit_activation(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("JOB_AGENT_ENABLED", raising=False)
    else:
        monkeypatch.setenv("JOB_AGENT_ENABLED", value)
    assert config.job_agent_enabled() is expected


@pytest.mark.parametrize("value", [None, "", "invalid", "false"])
@pytest.mark.parametrize(
    "entrypoint",
    ["cli", "smtp", "main", "runtime", "workflow", "readiness",
     "runtime-search", "search", "daily"],
)
def test_disabled_entrypoints_have_no_side_effects(
    monkeypatch, tmp_path, value, entrypoint,
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("JOB_AGENT_DB_PATH", str(tmp_path / "jobs.db"))
    if value is None:
        monkeypatch.delenv("JOB_AGENT_ENABLED", raising=False)
    else:
        monkeypatch.setenv("JOB_AGENT_ENABLED", value)

    def forbidden(*args, **kwargs):
        pytest.fail("A disabled JobAgent attempted a side effect")

    monkeypatch.setattr(runner, "jobagent_execution_lock", forbidden)
    monkeypatch.setattr(runner, "create_job_agent_runtime", forbidden)
    monkeypatch.setattr(runner, "deliver_synthetic_test_email", forbidden)
    monkeypatch.setattr(runner, "create_job_report_email_delivery", forbidden)
    monkeypatch.setattr(job_agent, "WebSearchService", forbidden)
    monkeypatch.setattr(job_agent, "EgoBrowserService", forbidden)
    monkeypatch.setattr(job_agent, "search_jobs", forbidden)
    monkeypatch.setattr(job_agent, "default_job_search_profile", forbidden)
    monkeypatch.setattr(sqlite3, "connect", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(smtplib, "SMTP", forbidden)
    monkeypatch.setattr(smtplib, "SMTP_SSL", forbidden)

    with pytest.raises(RuntimeError, match="JOB_AGENT_ENABLED"):
        if entrypoint == "cli":
            runner.run_cli([])
        elif entrypoint == "smtp":
            runner._run_cli(["--smtp-test"])
        elif entrypoint == "main":
            asyncio.run(runner.main())
        elif entrypoint == "workflow":
            asyncio.run(runner.DailyJobStartupRunner(runtime=object()).run())
        elif entrypoint == "readiness":
            class Reader:
                health = forbidden

            runtime = job_agent.JobAgentRuntime(
                search_service=object(), page_reader=Reader(),
                db_path=tmp_path / "jobs.db", arbeidsplassen_provider=object(),
            )
            asyncio.run(runtime.readiness())
        elif entrypoint == "runtime-search":
            runtime = job_agent.JobAgentRuntime(
                search_service=object(), page_reader=object(),
                db_path=tmp_path / "jobs.db", arbeidsplassen_provider=object(),
            )
            asyncio.run(runtime.run_daily_search())
        elif entrypoint == "search":
            asyncio.run(job_agent.run_daily_job_search({}, object(), object(), "unused"))
        elif entrypoint == "daily":
            asyncio.run(job_agent.run_daily_job_workflow(
                today=None, db_path="unused", search_service=object(),
                page_reader=object(),
            ))
        else:
            job_agent.create_job_agent_runtime(db_path=tmp_path / "jobs.db")
    assert not list(tmp_path.iterdir())


def _compose_config(tmp_path, files, value=None, profile=None):
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "ARBEIDSPLASSEN_FEED_TOKEN": "synthetic",
        "EGO_BRIDGE_API_KEY": "synthetic",
        "MULTICOM_OLLAMA_HOST": "http://ollama:11434",
        "MULTICOM_AUTH_USERNAME_SECRET_FILE": str(tmp_path / "username"),
        "MULTICOM_AUTH_PASSWORD_HASH_SECRET_FILE": str(tmp_path / "password"),
        "MULTICOM_AUTH_SECRETS_GID": "32123",
    }
    if value is not None:
        env["JOB_AGENT_ENABLED"] = value
    args = ["docker", "compose", "--env-file", os.devnull]
    for file in files:
        args += ["-f", str(ROOT / file)]
    if profile:
        args += ["--profile", profile]
    return subprocess.run(
        [*args, "config", "--format", "json"],
        cwd=ROOT, env=env, capture_output=True, text=True,
    )


@pytest.mark.parametrize("value", [None, "", "invalid", "false", "true"])
def test_standard_compose_forwards_flag_to_both_services(tmp_path, value):
    result = _compose_config(tmp_path, ["compose.yaml"], value, "jobagent-scheduled")
    assert result.returncode == 0, result.stderr
    services = json.loads(result.stdout)["services"]
    expected = value if value else "false"
    for name in ("assistant", "jobagent-runner"):
        assert services[name]["environment"]["JOB_AGENT_ENABLED"] == expected


def test_combined_compose_is_rejected(tmp_path):
    result = _compose_config(
        tmp_path, ["compose.yaml", "compose.multicom.yaml"],
        profile="jobagent-scheduled",
    )
    assert result.returncode != 0
    assert "invalid compose project" in result.stderr.lower()
    assert "target /app/data" in result.stderr
    assert "tmpfs" in result.stderr.lower()


def test_windows_launcher_checks_explicit_opt_in_before_side_effects():
    script = (ROOT / "scripts/start_daily_job_agent.ps1").read_text(encoding="utf-8-sig")
    preflight = script.split("New-Item", 1)[0]
    assert '$env:JOB_AGENT_ENABLED.Trim().ToLowerInvariant() -ne "true"' in preflight
    assert "JOB_AGENT_ENABLED must be explicitly true" in preflight
    assert '$env:JOB_AGENT_ENABLED = "true"' in preflight
