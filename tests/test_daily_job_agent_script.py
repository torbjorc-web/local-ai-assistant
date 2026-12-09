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
