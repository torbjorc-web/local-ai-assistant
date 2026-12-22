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


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, False), ("", False), ("invalid", False), ("false", False),
     ("true", True), (" TRUE ", True)],
)
def test_jobagent_runner_requires_explicit_activation(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("JOB_AGENT_RUNNER_ENABLED", raising=False)
    else:
        monkeypatch.setenv("JOB_AGENT_RUNNER_ENABLED", value)
    assert config.job_agent_runner_enabled() is expected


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


@pytest.mark.parametrize(
    ("job_value", "runner_value"),
    [
        ("true", None),
        ("true", ""),
        ("true", "false"),
        ("true", "invalid"),
        (None, "true"),
        ("", "true"),
        ("false", "true"),
        ("invalid", "true"),
    ],
)
@pytest.mark.parametrize("entrypoint", ["cli", "smtp", "main", "workflow", "report"])
def test_runner_requires_both_flags_before_any_side_effect(
    monkeypatch, tmp_path, job_value, runner_value, entrypoint,
):
    if job_value is None:
        monkeypatch.delenv("JOB_AGENT_ENABLED", raising=False)
    else:
        monkeypatch.setenv("JOB_AGENT_ENABLED", job_value)
    if runner_value is None:
        monkeypatch.delenv("JOB_AGENT_RUNNER_ENABLED", raising=False)
    else:
        monkeypatch.setenv("JOB_AGENT_RUNNER_ENABLED", runner_value)

    def forbidden(*args, **kwargs):
        pytest.fail("A disabled JobAgent runner attempted a side effect")

    monkeypatch.setattr(runner, "jobagent_execution_lock", forbidden)
    monkeypatch.setattr(runner, "create_job_agent_runtime", forbidden)
    monkeypatch.setattr(runner, "deliver_synthetic_test_email", forbidden)
    monkeypatch.setattr(runner, "create_job_report_email_delivery", forbidden)
    monkeypatch.setattr(job_agent, "WebSearchService", forbidden)
    monkeypatch.setattr(job_agent, "EgoBrowserService", forbidden)
    monkeypatch.setattr(sqlite3, "connect", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(smtplib, "SMTP", forbidden)
    monkeypatch.setattr(smtplib, "SMTP_SSL", forbidden)

    with pytest.raises(RuntimeError, match="JOB_AGENT"):
        if entrypoint == "cli":
            runner.run_cli(["--dry-run"], output_path=tmp_path / "report.txt")
        elif entrypoint == "smtp":
            runner._run_cli(["--smtp-test"])
        elif entrypoint == "main":
            asyncio.run(runner.main())
        elif entrypoint == "workflow":
            asyncio.run(runner.DailyJobStartupRunner(runtime=object()).run())
        else:
            runner._run_cli([], output_path=tmp_path / "report.txt")

    assert not list(tmp_path.iterdir())


def test_runner_continues_with_both_flags_in_mock(monkeypatch):
    from contextlib import contextmanager

    monkeypatch.setenv("JOB_AGENT_ENABLED", "true")
    monkeypatch.setenv("JOB_AGENT_RUNNER_ENABLED", "true")
    observed = []

    @contextmanager
    def fake_lock():
        observed.append("locked")
        yield

    async def fake_main(*, dry_run=False):
        observed.append(("main", dry_run))
        return {
            "created_count": 0,
            "duplicate_count": 0,
            "new_candidates": [],
            "evaluated_candidates": [],
            "action_queue": [],
            "registration_proposals": [],
        }

    monkeypatch.setattr(runner, "jobagent_execution_lock", fake_lock)
    monkeypatch.setattr(runner, "main", fake_main)

    result = runner.run_cli(["--dry-run"])

    assert observed == ["locked", ("main", True)]
    assert result["created_count"] == 0


def _compose_test_environment(tmp_path):
    env_file = tmp_path / "synthetic.env"
    env_file.write_text(
        "ARBEIDSPLASSEN_FEED_TOKEN=synthetic\n"
        "EGO_BRIDGE_API_KEY=synthetic\n"
        "MULTICOM_OLLAMA_HOST=http://ollama:11434\n"
        f"MULTICOM_AUTH_USERNAME_SECRET_FILE={tmp_path / 'username'}\n"
        f"MULTICOM_AUTH_PASSWORD_HASH_SECRET_FILE={tmp_path / 'password'}\n"
        "MULTICOM_AUTH_SECRETS_GID=32123\n",
        encoding="utf-8",
    )
    allowed = {
        "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "USERPROFILE", "HOME",
        "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG",
        "DOCKER_CLI_PLUGIN_EXTRA_DIRS", "APPDATA", "LOCALAPPDATA", "TEMP",
        "TMP", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432",
        "COMSPEC", "HOMEDRIVE", "HOMEPATH",
    }
    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper() in allowed
    }
    env["HOME"] = str(tmp_path)
    return env_file, env


def test_compose_test_environment_keeps_docker_paths_and_synthetic_env(
    monkeypatch, tmp_path,
):
    monkeypatch.setenv("PROGRAMFILES", r"C:\Program Files\Docker")
    monkeypatch.setenv("PROGRAMW6432", r"C:\Program Files")
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / "docker-config"))
    monkeypatch.setenv("DOCKER_CLI_PLUGIN_EXTRA_DIRS", str(tmp_path / "plugins"))
    monkeypatch.setenv("UNRELATED_PRODUCTION_TOKEN", "must-not-copy")

    env_file, env = _compose_test_environment(tmp_path)

    assert env["PROGRAMFILES"] == r"C:\Program Files\Docker"
    assert env["PROGRAMW6432"] == r"C:\Program Files"
    assert env["DOCKER_CONFIG"] == str(tmp_path / "docker-config")
    assert env["DOCKER_CLI_PLUGIN_EXTRA_DIRS"] == str(tmp_path / "plugins")
    assert "UNRELATED_PRODUCTION_TOKEN" not in env
    assert "ARBEIDSPLASSEN_FEED_TOKEN=synthetic" in env_file.read_text(encoding="utf-8")


def _compose_config(
    tmp_path,
    files,
    value=None,
    runner_value=None,
    profile=None,
    process_value=None,
    process_runner_value=None,
):
    env_file, env = _compose_test_environment(tmp_path)
    with env_file.open("a", encoding="utf-8") as file:
        if value is not None:
            file.write(f"JOB_AGENT_ENABLED={value}\n")
        if runner_value is not None:
            file.write(f"JOB_AGENT_RUNNER_ENABLED={runner_value}\n")
    if process_value is not None:
        env["JOB_AGENT_ENABLED"] = process_value
    if process_runner_value is not None:
        env["JOB_AGENT_RUNNER_ENABLED"] = process_runner_value

    args = ["docker", "compose", "--env-file", str(env_file)]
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
    result = _compose_config(
        tmp_path, ["compose.yaml"], value, profile="jobagent-scheduled",
    )
    assert result.returncode == 0, result.stderr
    services = json.loads(result.stdout)["services"]
    expected = value if value else "false"
    assert services["assistant"]["environment"]["JOB_AGENT_ENABLED"] == expected
    assert services["jobagent-runner"]["environment"]["JOB_AGENT_ENABLED"] == expected
    assert services["jobagent-runner"]["environment"]["JOB_AGENT_RUNNER_ENABLED"] == "false"


def test_default_compose_does_not_start_scheduled_runner(tmp_path):
    result = _compose_config(tmp_path, ["compose.yaml"])
    assert result.returncode == 0, result.stderr
    assert "jobagent-runner" not in json.loads(result.stdout)["services"]


@pytest.mark.parametrize(
    ("job_value", "runner_value", "expected_job", "expected_runner"),
    [
        ("true", None, "true", "false"),
        (None, "true", "false", "true"),
        ("true", "true", "true", "true"),
    ],
)
def test_compose_runner_flag_is_independent(
    tmp_path, job_value, runner_value, expected_job, expected_runner,
):
    result = _compose_config(
        tmp_path, ["compose.yaml"], job_value, runner_value,
        profile="jobagent-scheduled",
    )
    assert result.returncode == 0, result.stderr
    services = json.loads(result.stdout)["services"]
    runner_environment = services["jobagent-runner"]["environment"]
    assert runner_environment["JOB_AGENT_ENABLED"] == expected_job
    assert runner_environment["JOB_AGENT_RUNNER_ENABLED"] == expected_runner


def test_process_false_overrides_dotenv_true_for_both_flags(tmp_path):
    result = _compose_config(
        tmp_path,
        ["compose.yaml"],
        value="true",
        runner_value="true",
        profile="jobagent-scheduled",
        process_value="false",
        process_runner_value="false",
    )
    assert result.returncode == 0, result.stderr
    runner_environment = json.loads(result.stdout)["services"]["jobagent-runner"]["environment"]
    assert runner_environment["JOB_AGENT_ENABLED"] == "false"
    assert runner_environment["JOB_AGENT_RUNNER_ENABLED"] == "false"


def test_combined_compose_is_rejected(tmp_path):
    result = _compose_config(
        tmp_path, ["compose.yaml", "compose.multicom.yaml"],
        profile="jobagent-scheduled",
    )
    assert result.returncode != 0
    assert (
        "invalid compose project" in result.stderr.lower()
        or "already mounted as" in result.stderr.lower()
    )
    assert "target /app/data" in result.stderr
    assert "tmpfs" in result.stderr.lower()


def test_windows_launcher_checks_explicit_opt_in_before_side_effects():
    script = (ROOT / "scripts/start_daily_job_agent.ps1").read_text(encoding="utf-8-sig")
    preflight = script.split("New-Item", 1)[0]
    assert '$env:JOB_AGENT_ENABLED.Trim().ToLowerInvariant() -ne "true"' in preflight
    assert "JOB_AGENT_ENABLED must be explicitly true" in preflight
    assert '$env:JOB_AGENT_ENABLED = "true"' in preflight
    assert '$env:JOB_AGENT_RUNNER_ENABLED.Trim().ToLowerInvariant() -ne "true"' in preflight
    assert "JOB_AGENT_RUNNER_ENABLED must be explicitly true" in preflight
    assert '$env:JOB_AGENT_RUNNER_ENABLED = "true"' in preflight
