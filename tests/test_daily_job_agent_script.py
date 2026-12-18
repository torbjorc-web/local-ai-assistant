from pathlib import Path
import base64
import os
import shutil
import subprocess
import sys
import tempfile

import pytest


SCRIPT_PATH = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "start_daily_job_agent.ps1"
)


def _windows_powershell():
    if os.name != "nt":
        pytest.skip("The scheduled startup script requires Windows")
    executable = shutil.which("powershell") or shutil.which("pwsh")
    if executable is None:
        pytest.skip("PowerShell is required to exercise the startup script")
    return executable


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


def test_daily_job_agent_uses_isolated_one_off_service():
    script = SCRIPT_PATH.read_text(encoding="utf-8")
    runner_section = script.split('$runnerArgs = @(', 1)[1]
    arguments = runner_section.split(")", 1)[0]

    assert "& docker compose up -d assistant 2>&1" in script
    assert '"run"' in arguments
    assert '"--rm"' in arguments
    assert '"--no-deps"' in arguments
    assert '"jobagent-runner"' in arguments
    assert '"assistant"' not in arguments
    assert 'if ($DryRun)' in runner_section
    assert '"--dry-run"' in runner_section


def test_daily_job_agent_redacts_credentials_from_native_output():
    executable = _windows_powershell()
    script_path = str(SCRIPT_PATH).replace("'", "''")
    script = r"""
function global:New-Item { param($ItemType, $Path, [switch]$Force) }
function global:Add-Content { param($Path, $Value) Write-Output $Value }
function global:Get-Content { param($Path) 'EGO_BRIDGE_API_KEY=synthetic-bridge' }
function global:Test-Path { param($LiteralPath, $PathType) $true }
function global:Get-NetTCPConnection { param($LocalPort, $State) 1 }
function global:Invoke-RestMethod {
    param($Uri, $TimeoutSec)
    return @{ status='ok'; ego_browser_found=$true; api_key_configured=$true; ready=$true }
}
function global:docker {
    $global:LASTEXITCODE = 0
    if ($args[0] -eq 'compose' -and $args[1] -ne 'up') {
        'SAFE_AUTH_MARKER Authorization: Basic SYNTHETIC_BASIC_LOG_SECRET'
        'SAFE_URL_MARKER https://example.test/job?ref=public&sig=SYNTHETIC_SIG_LOG_SECRET'
        Write-Error 'SAFE_STDERR_MARKER Authorization: Bearer SYNTHETIC_BEARER_LOG_SECRET'
    }
}
& '__SCRIPT_PATH__'
""".replace("__SCRIPT_PATH__", script_path)
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    result = subprocess.run(
        [str(executable), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        capture_output=True, text=True, check=True,
    )

    assert "SAFE_AUTH_MARKER" in result.stdout
    assert "SAFE_URL_MARKER" in result.stdout
    assert "SAFE_STDERR_MARKER" in result.stdout
    assert "ref=public" in result.stdout
    assert "SYNTHETIC_BASIC_LOG_SECRET" not in result.stdout
    assert "SYNTHETIC_SIG_LOG_SECRET" not in result.stdout
    assert "SYNTHETIC_BEARER_LOG_SECRET" not in result.stdout


def test_daily_job_agent_dry_run_uses_and_removes_temporary_mounts():
    executable = _windows_powershell()
    script_path = str(SCRIPT_PATH).replace("'", "''")
    script = r"""
function global:New-Item { param($ItemType, $Path, [switch]$Force) }
function global:Add-Content { param($Path, $Value) Write-Output $Value }
function global:Get-Content { param($Path) 'EGO_BRIDGE_API_KEY=synthetic-bridge' }
function global:Test-Path { param($LiteralPath, $PathType) $true }
function global:Get-NetTCPConnection { param($LocalPort, $State) 1 }
function global:Invoke-RestMethod {
    param($Uri, $TimeoutSec)
    return @{ status='ok'; ego_browser_found=$true; api_key_configured=$true; ready=$true }
}
function global:Remove-Item {
    param($LiteralPath)
    Write-Output "REMOVED $LiteralPath"
    Microsoft.PowerShell.Management\Remove-Item -LiteralPath $LiteralPath -ErrorAction Stop
}
function global:docker {
    $global:LASTEXITCODE = 0
    if ($args[0] -eq 'compose' -and $args[1] -eq 'run') {
        'RUNNER_ARGUMENTS ' + ($args -join ' ')
    }
}
& '__SCRIPT_PATH__' -DryRun
""".replace("__SCRIPT_PATH__", script_path)
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    result = subprocess.run(
        [str(executable), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        capture_output=True, text=True, check=True,
    )

    assert "RUNNER_ARGUMENTS" in result.stdout
    assert "--dry-run" in result.stdout
    removed = [line.removeprefix("REMOVED ") for line in result.stdout.splitlines()
               if line.startswith("REMOVED ")]
    assert len(removed) == 2
    assert all(
        os.path.normcase(str(Path(path).parent)) == os.path.normcase(tempfile.gettempdir())
        and not Path(path).exists()
        for path in removed
    )


def test_daily_job_agent_does_not_log_unsanitized_output_on_sanitizer_failure(tmp_path):
    executable = _windows_powershell()
    script_path = str(SCRIPT_PATH).replace("'", "''")
    script = r"""
function global:New-Item { param($ItemType, $Path, [switch]$Force) }
function global:Add-Content { param($Path, $Value) Write-Output $Value }
function global:Get-Content { param($Path) 'EGO_BRIDGE_API_KEY=synthetic-bridge' }
function global:Test-Path { param($LiteralPath, $PathType) $true }
function global:Get-NetTCPConnection { param($LocalPort, $State) 1 }
function global:Invoke-RestMethod {
    param($Uri, $TimeoutSec)
    return @{ status='ok'; ego_browser_found=$true; api_key_configured=$true; ready=$true }
}
function global:docker {
    $global:LASTEXITCODE = 0
    if ($args[0] -eq 'compose') {
        'Authorization: Basic SYNTHETIC_FAILED_SANITIZER_SECRET'
    }
}
& '__SCRIPT_PATH__'
""".replace("__SCRIPT_PATH__", script_path)
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    env = os.environ.copy()
    env["PYTHONHOME"] = str(tmp_path / "missing-python-home")
    result = subprocess.run(
        [str(executable), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        capture_output=True, text=True, env=env,
    )

    assert result.returncode != 0
    assert "Could not safely sanitize startup output" in result.stdout
    assert "SYNTHETIC_FAILED_SANITIZER_SECRET" not in result.stdout
    assert "SYNTHETIC_FAILED_SANITIZER_SECRET" not in result.stderr


def test_daily_job_agent_missing_database_stops_before_docker(tmp_path):
    executable = _windows_powershell()
    missing = tmp_path / "missing-jobs.db"
    original = SCRIPT_PATH.read_text(encoding="utf-8-sig")
    assignment = '$JobDbPath = "C:\\Users\\torbj\\jobs.db"'
    assert assignment in original
    modified = original.replace(assignment, '$JobDbPath = "' + str(missing) + '"', 1)
    test_script = tmp_path / "synthetic-startup.ps1"
    test_script.write_text(modified, encoding="utf-8")
    script_path = str(test_script).replace("'", "''")
    script = r"""
function global:New-Item { param($ItemType, $Path, [switch]$Force) }
function global:Add-Content { param($Path, $Value) Write-Output $Value }
function global:docker { 'DOCKER_INVOKED' }
& '__SCRIPT_PATH__'
""".replace("__SCRIPT_PATH__", script_path)
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    result = subprocess.run(
        [str(executable), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        capture_output=True, text=True,
    )

    assert result.returncode != 0
    assert "JobAgent database is missing or is not a file" in result.stdout
    assert "DOCKER_INVOKED" not in result.stdout
    assert not missing.exists()


def test_daily_job_agent_provisions_only_missing_normal_mode_files(tmp_path):
    executable = _windows_powershell()
    source = SCRIPT_PATH.read_text(encoding="utf-8-sig")
    repo_assignment = '$RepoPath = "C:\\repos\\local-ai-assistant"'
    db_assignment = '$JobDbPath = "C:\\Users\\torbj\\jobs.db"'
    python_assignment = '$PythonPath = Join-Path $RepoPath ".venv\\Scripts\\python.exe"'
    assert all(value in source for value in (repo_assignment, db_assignment, python_assignment))
    db = tmp_path / "jobs.db"
    db.touch()
    source = source.replace(repo_assignment, f'$RepoPath = "{tmp_path}"', 1)
    source = source.replace(db_assignment, f'$JobDbPath = "{db}"', 1)
    source = source.replace(python_assignment, f'$PythonPath = "{sys.executable}"', 1)
    synthetic_script = tmp_path / "synthetic-startup.ps1"
    synthetic_script.write_text(source, encoding="utf-8-sig")
    script = r"""
function global:Get-Content { param($Path) 'EGO_BRIDGE_API_KEY=synthetic-bridge' }
function global:Get-NetTCPConnection { param($LocalPort, $State) 1 }
function global:Invoke-RestMethod {
    param($Uri, $TimeoutSec)
    return @{ status='ok'; ego_browser_found=$true; api_key_configured=$true; ready=$true }
}
function global:docker { $global:LASTEXITCODE = 0 }
& '__SCRIPT_PATH__' __DRY_RUN__
""".replace("__SCRIPT_PATH__", str(synthetic_script).replace("'", "''"))
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SCRIPT_PATH.parent.parent)

    def run(dry_run):
        command = script.replace("__DRY_RUN__", "-DryRun" if dry_run else "")
        encoded = base64.b64encode(command.encode("utf-16le")).decode("ascii")
        subprocess.run(
            [str(executable), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            capture_output=True, text=True, env=env, check=True,
        )

    report = tmp_path / "data" / "logs" / "daily-job-recommendations.txt"
    state = tmp_path / "data" / "job-report-last-sent.json"
    run(dry_run=True)
    assert not report.exists()
    assert not state.exists()

    run(dry_run=False)
    assert report.is_file() and state.is_file()
    report.write_text("existing report", encoding="utf-8")
    state.write_text("existing delivery state", encoding="utf-8")
    run(dry_run=False)
    assert report.read_text(encoding="utf-8") == "existing report"
    assert state.read_text(encoding="utf-8") == "existing delivery state"
