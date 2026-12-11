from pathlib import Path


SCRIPT_PATH = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "start_daily_job_agent.ps1"
)


def test_daily_job_agent_docker_probe_tolerates_native_command_failure():
    script = SCRIPT_PATH.read_text(encoding="utf-8")

    assert "function Test-DockerEngineReady" in script
    assert '$ErrorActionPreference = "Continue"' in script
    assert "& docker info" in script
    assert "return ($exitCode -eq 0)" in script


def test_daily_job_agent_runner_captures_native_command_failure_output():
    script = SCRIPT_PATH.read_text(encoding="utf-8")

    runner_section = script.split('$runnerArgs = @(', 1)[1]

    assert '$previousErrorActionPreference = $ErrorActionPreference' in runner_section
    assert '$ErrorActionPreference = "Continue"' in runner_section
    assert '$output = & docker @runnerArgs 2>&1' in runner_section
    assert '$exitCode = $LASTEXITCODE' in runner_section
    assert '$ErrorActionPreference = $previousErrorActionPreference' in runner_section
