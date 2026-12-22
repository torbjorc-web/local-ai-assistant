from pathlib import Path
import base64
import os
import shutil
import subprocess
import sys
import tempfile
import time

import pytest


SCRIPT_PATH = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "start_daily_job_agent.ps1"
)


@pytest.fixture(autouse=True)
def enable_jobagent_for_launcher_tests(monkeypatch):
    monkeypatch.setenv("JOB_AGENT_ENABLED", "true")
    monkeypatch.setenv("JOB_AGENT_RUNNER_ENABLED", "true")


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


def test_daily_job_agent_database_path_uses_current_user_profile():
    script = SCRIPT_PATH.read_text(encoding="utf-8-sig")

    assert '$JobDbPath = Join-Path $env:USERPROFILE "jobs.db"' in script
    assert script.count("$JobDbPath =") == 1
    assert ("C:" + "\\" + "Users" + "\\") not in script
    assert "$JobDbPath -PathType Leaf" in script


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
    repo = tmp_path / "repo"
    repo.mkdir()
    missing = tmp_path / "missing-jobs.db"
    original = SCRIPT_PATH.read_text(encoding="utf-8-sig")
    repo_assignment = '$RepoPath = "C:\\repos\\local-ai-assistant"'
    assignment = '$JobDbPath = Join-Path $env:USERPROFILE "jobs.db"'
    python_assignment = '$PythonPath = Join-Path $RepoPath ".venv\\Scripts\\python.exe"'
    assert all(value in original for value in (repo_assignment, assignment, python_assignment))
    modified = original.replace(repo_assignment, f'$RepoPath = "{repo}"', 1)
    modified = modified.replace(assignment, '$JobDbPath = "' + str(missing) + '"', 1)
    modified = modified.replace(python_assignment, f'$PythonPath = "{sys.executable}"', 1)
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
    env = {
        key: os.environ[key]
        for key in (
            "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "PROGRAMFILES",
            "PROGRAMW6432", "PSModulePath", "COMSPEC",
        )
        if key in os.environ
    }
    env.update({
        "TEMP": str(tmp_path),
        "TMP": str(tmp_path),
        "USERPROFILE": str(tmp_path / "profile"),
        "PYTHONPATH": str(SCRIPT_PATH.parent.parent),
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    result = subprocess.run(
        [str(executable), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        capture_output=True, text=True, env=env,
    )

    assert result.returncode != 0
    assert "JobAgent database is missing or is not a file" in result.stdout
    assert "DOCKER_INVOKED" not in result.stdout
    assert not missing.exists()


def test_daily_job_agent_provisions_only_missing_normal_mode_files(tmp_path):
    executable = _windows_powershell()
    source = SCRIPT_PATH.read_text(encoding="utf-8-sig")
    repo_assignment = '$RepoPath = "C:\\repos\\local-ai-assistant"'
    db_assignment = '$JobDbPath = Join-Path $env:USERPROFILE "jobs.db"'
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


@pytest.fixture
def isolated_lock_runner(tmp_path):
    executable = _windows_powershell()
    source = SCRIPT_PATH.read_text(encoding="utf-8-sig")
    replacements = {
        '$RepoPath = "C:\\repos\\local-ai-assistant"': f'$RepoPath = "{tmp_path}"',
        '$JobDbPath = Join-Path $env:USERPROFILE "jobs.db"': f'$JobDbPath = "{tmp_path / "jobs.db"}"',
        '$PythonPath = Join-Path $RepoPath ".venv\\Scripts\\python.exe"': (
            f'$PythonPath = "{sys.executable}"'
        ),
    }
    for original, replacement in replacements.items():
        assert original in source
        source = source.replace(original, replacement, 1)
    (tmp_path / "jobs.db").write_bytes(b"synthetic database")
    script_path = tmp_path / "synthetic-startup.ps1"
    script_path.write_text(source, encoding="utf-8-sig")
    script = r"""
function global:Get-Content { param($Path) 'EGO_BRIDGE_API_KEY=synthetic-bridge' }
function global:Get-NetTCPConnection { param($LocalPort, $State) 1 }
function global:Invoke-RestMethod {
    param($Uri, $TimeoutSec)
    if ($env:SYNTHETIC_BLOCK_READINESS -eq '1') {
        [System.IO.File]::WriteAllText($env:SYNTHETIC_RUNNER_MARKER, 'ready')
        while (-not [System.IO.File]::Exists($env:SYNTHETIC_RELEASE_MARKER)) {
            Start-Sleep -Milliseconds 50
        }
    }
    return @{ status='ok'; ego_browser_found=$true; api_key_configured=$true; ready=$true }
}
function global:docker {
    [System.IO.File]::WriteAllText($env:SYNTHETIC_DOCKER_MARKER, 'called')
    $global:LASTEXITCODE = 0
    if ($args[0] -eq 'compose' -and $args[1] -eq 'run') {
        $code = @'
import os, sys, time
from pathlib import Path
from src.jobagent_execution_lock import jobagent_execution_lock
with jobagent_execution_lock():
    Path(os.environ["SYNTHETIC_RUNNER_MARKER"]).write_text("running")
    release = os.environ.get("SYNTHETIC_RELEASE_MARKER")
    deadline = time.monotonic() + 30
    while release and not Path(release).exists():
        if time.monotonic() >= deadline:
            raise RuntimeError("Synthetic runner timed out")
        time.sleep(0.05)
    if os.environ.get("SYNTHETIC_FAIL") == "1":
        sys.exit(9)
'@
        $encodedCode = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($code))
        & $env:SYNTHETIC_PYTHON -B -c "exec(__import__('base64').b64decode('$encodedCode'))" 2>&1
        $global:LASTEXITCODE = $LASTEXITCODE
    }
}
& '__SCRIPT_PATH__' __ARGUMENTS__
""".replace("__SCRIPT_PATH__", str(script_path).replace("'", "''"))

    def run(name, *, hold=False, fail=False, dry_run=False, block_readiness=False):
        env = os.environ.copy()
        env.update({
            "PYTHONPATH": str(SCRIPT_PATH.parent.parent),
            "PYTHONDONTWRITEBYTECODE": "1",
            "TEMP": str(tmp_path),
            "TMP": str(tmp_path),
            "JOB_AGENT_EXECUTION_LOCK_PATH": str(tmp_path / "execution.lock"),
            "SYNTHETIC_DOCKER_MARKER": str(tmp_path / f"{name}-docker"),
            "SYNTHETIC_RUNNER_MARKER": str(tmp_path / f"{name}-runner"),
            "SYNTHETIC_RELEASE_MARKER": str(tmp_path / "release") if hold else "",
            "SYNTHETIC_FAIL": "1" if fail else "0",
            "SYNTHETIC_PYTHON": sys.executable,
            "SYNTHETIC_BLOCK_READINESS": "1" if block_readiness else "0",
        })
        command = script.replace("__ARGUMENTS__", "-DryRun" if dry_run else "")
        encoded = base64.b64encode(command.encode("utf-16le")).decode("ascii")
        return subprocess.Popen(
            [str(executable), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
        )

    return run


def _wait_for_synthetic_runner(path, process):
    deadline = time.monotonic() + 15
    while not path.exists():
        if process.poll() is not None:
            stdout, stderr = process.communicate()
            pytest.fail(f"Synthetic runner exited early: {stdout} {stderr}")
        if time.monotonic() >= deadline:
            pytest.fail("Synthetic runner did not reach the mocked Docker call")
        time.sleep(0.05)


def _stop_synthetic_process(process):
    if process.poll() is None:
        subprocess.run(
            [str(_windows_powershell()), "-NoProfile", "-NonInteractive",
             "-Command", f"Stop-Process -Id {process.pid} -Force"],
            capture_output=True, text=True, check=True,
        )
    process.communicate(timeout=10)


def test_scheduled_and_manual_scripts_cannot_overlap_or_remove_active_lock(
    isolated_lock_runner, tmp_path
):
    first = isolated_lock_runner("first", hold=True)
    contenders = []
    try:
        _wait_for_synthetic_runner(tmp_path / "first-runner", first)
        contenders = [
            isolated_lock_runner("second", dry_run=True),
            isolated_lock_runner("third"),
        ]
        for contender in contenders:
            contender.wait(timeout=15)
            assert contender.returncode != 0
        assert not (tmp_path / "second-docker").exists()
        assert not (tmp_path / "third-docker").exists()
        assert first.poll() is None
    finally:
        (tmp_path / "release").touch()
        for process in [first, *contenders]:
            try:
                process.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                _stop_synthetic_process(process)


@pytest.mark.parametrize("fail", [False, True], ids=["success", "failure"])
def test_scheduled_execution_lock_is_released_on_completion(
    isolated_lock_runner, tmp_path, fail
):
    first = isolated_lock_runner("first", fail=fail)
    first.communicate(timeout=15)
    assert (first.returncode != 0) is fail
    second = isolated_lock_runner("second")
    second.communicate(timeout=15)
    assert second.returncode == 0
    assert (tmp_path / "second-runner").exists()


def test_execution_lock_is_released_after_owner_process_terminates(
    isolated_lock_runner, tmp_path
):
    first = isolated_lock_runner("first", hold=True, block_readiness=True)
    try:
        _wait_for_synthetic_runner(tmp_path / "first-runner", first)
        _stop_synthetic_process(first)
        second = isolated_lock_runner("second")
        second.communicate(timeout=15)
        assert second.returncode == 0
        assert (tmp_path / "second-runner").exists()
    finally:
        if first.poll() is None:
            _stop_synthetic_process(first)


def test_direct_manual_runner_cannot_bypass_active_scheduled_lock(
    isolated_lock_runner, tmp_path
):
    first = isolated_lock_runner("first", hold=True)
    manual = None
    try:
        _wait_for_synthetic_runner(tmp_path / "first-runner", first)
        marker = tmp_path / "manual-workflow"
        code = """
import os
from pathlib import Path
from src import job_agent_startup_runner as runner
async def fake_main(*, dry_run=False):
    Path(os.environ["SYNTHETIC_MANUAL_MARKER"]).touch()
    return {"recommendations": []}
runner.main = fake_main
runner.run_cli([], output_path=os.environ["SYNTHETIC_REPORT"])
"""
        env = os.environ.copy()
        env.update({
            "PYTHONDONTWRITEBYTECODE": "1",
            "JOB_REPORT_EMAIL_ENABLED": "false",
            "JOB_AGENT_EXECUTION_LOCK_PATH": str(tmp_path / "execution.lock"),
            "SYNTHETIC_MANUAL_MARKER": str(marker),
            "SYNTHETIC_REPORT": str(tmp_path / "manual-report.txt"),
        })
        manual = subprocess.Popen(
            [sys.executable, "-B", "-c", code], env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        manual.wait(timeout=15)
        assert manual.returncode != 0
        assert not marker.exists()
        assert first.poll() is None
    finally:
        (tmp_path / "release").touch()
        for process in [first, manual]:
            if process is not None:
                try:
                    process.communicate(timeout=15)
                except subprocess.TimeoutExpired:
                    _stop_synthetic_process(process)


def test_concurrent_manual_runs_cannot_deliver_the_same_report_twice(tmp_path):
    code = """
import os, time
from pathlib import Path
from src import job_agent_startup_runner as runner
async def fake_main(*, dry_run=False):
    return {"recommendations": []}
def fake_delivery(report):
    with Path(os.environ["SYNTHETIC_DELIVERIES"]).open("a") as f:
        f.write("delivered\\n")
    Path(os.environ["SYNTHETIC_READY"]).touch()
    deadline = time.monotonic() + 30
    while not Path(os.environ["SYNTHETIC_RELEASE"]).exists():
        if time.monotonic() >= deadline:
            raise RuntimeError("Synthetic delivery timed out")
        time.sleep(0.05)
runner.main = fake_main
runner.run_cli([], output_path=os.environ["SYNTHETIC_REPORT"], delivery_func=fake_delivery)
"""
    env = os.environ.copy()
    env.update({
        "PYTHONDONTWRITEBYTECODE": "1",
        "JOB_AGENT_EXECUTION_LOCK_PATH": str(tmp_path / "execution.lock"),
        "JOB_AGENT_DB_PATH": str(tmp_path / "jobs.db"),
        "JOB_APPROVAL_DB_PATH": str(tmp_path / "approval.db"),
        "JOB_REPORT_STATE_PATH": str(tmp_path / "delivery.json"),
        "SYNTHETIC_DELIVERIES": str(tmp_path / "deliveries.txt"),
        "SYNTHETIC_READY": str(tmp_path / "ready"),
        "SYNTHETIC_RELEASE": str(tmp_path / "release"),
        "SYNTHETIC_REPORT": str(tmp_path / "report.txt"),
    })
    first = subprocess.Popen(
        [sys.executable, "-B", "-c", code], env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        _wait_for_synthetic_runner(tmp_path / "ready", first)
        second = subprocess.run(
            [sys.executable, "-B", "-c", code], env=env,
            capture_output=True, text=True, timeout=15,
        )
        assert second.returncode != 0
        assert (tmp_path / "deliveries.txt").read_text().splitlines() == ["delivered"]
        assert not (tmp_path / "jobs.db").exists()
        assert not (tmp_path / "approval.db").exists()
        assert not (tmp_path / "delivery.json").exists()
    finally:
        (tmp_path / "release").touch()
        try:
            first.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            _stop_synthetic_process(first)
    assert first.returncode == 0


def test_execution_lock_excludes_threads_in_the_same_process(monkeypatch, tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from src.jobagent_execution_lock import (
        JobAgentAlreadyRunningError,
        jobagent_execution_lock,
    )

    monkeypatch.setenv("JOB_AGENT_EXECUTION_LOCK_PATH", str(tmp_path / "lock"))

    def competing_run():
        with jobagent_execution_lock():
            return True

    with jobagent_execution_lock(), ThreadPoolExecutor(max_workers=1) as executor:
        with pytest.raises(JobAgentAlreadyRunningError):
            executor.submit(competing_run).result(timeout=5)

    with jobagent_execution_lock():
        pass
