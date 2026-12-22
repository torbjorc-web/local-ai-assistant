param(
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

if (-not $env:JOB_AGENT_ENABLED -or $env:JOB_AGENT_ENABLED.Trim().ToLowerInvariant() -ne "true") {
    throw "JOB_AGENT_ENABLED must be explicitly true"
}
$env:JOB_AGENT_ENABLED = "true"

if (-not $env:JOB_AGENT_RUNNER_ENABLED -or $env:JOB_AGENT_RUNNER_ENABLED.Trim().ToLowerInvariant() -ne "true") {
    throw "JOB_AGENT_RUNNER_ENABLED must be explicitly true"
}
$env:JOB_AGENT_RUNNER_ENABLED = "true"

$RepoPath = "C:\repos\local-ai-assistant"
$PythonPath = Join-Path $RepoPath ".venv\Scripts\python.exe"
$EnvPath = Join-Path $RepoPath ".env"
$LogDir = Join-Path $RepoPath "data\logs"
$LogPath = Join-Path $LogDir "daily-job-agent.log"
$JobDbPath = Join-Path $env:USERPROFILE "jobs.db"
$temporaryMounts = @()
$lockStream = $null

New-Item `
    -ItemType Directory `
    -Path $LogDir `
    -Force |
    Out-Null

function Write-JobAgentLog {
    param(
        [string]$Message
    )

    $timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"

    Add-Content `
        -Path $LogPath `
        -Value "$timestamp $Message"
}

function Write-SanitizedJobAgentOutput {
    param(
        [string[]]$Lines
    )

    $previousOutputEncoding = $OutputEncoding
    $previousConsoleEncoding = [Console]::OutputEncoding
    $previousPythonEncoding = $env:PYTHONIOENCODING
    $previousBytecodeSetting = $env:PYTHONDONTWRITEBYTECODE
    try {
        $OutputEncoding = New-Object System.Text.UTF8Encoding($false)
        [Console]::OutputEncoding = $OutputEncoding
        $env:PYTHONIOENCODING = "utf-8"
        $env:PYTHONDONTWRITEBYTECODE = "1"
        $sanitized = ($Lines -join "`n") | & $PythonPath -c `
            "import sys; from src.job_agent import sanitize_report_data; sys.stdout.write(sanitize_report_data(sys.stdin.read()))" 2>$null
        if ($LASTEXITCODE -ne 0) {
            throw "Could not sanitize subprocess output."
        }
    }
    finally {
        $OutputEncoding = $previousOutputEncoding
        [Console]::OutputEncoding = $previousConsoleEncoding
        $env:PYTHONIOENCODING = $previousPythonEncoding
        $env:PYTHONDONTWRITEBYTECODE = $previousBytecodeSetting
    }

    foreach ($line in $sanitized) {
        Write-JobAgentLog ([string]$line)
    }
}

function Get-EnvValue {
    param(
        [string]$Name
    )

    $line = Get-Content $EnvPath |
        Where-Object {
            $_ -match "^$([regex]::Escape($Name))="
        } |
        Select-Object -First 1

    if (-not $line) {
        throw "Missing $Name in .env"
    }

    return $line.Substring(
        $Name.Length + 1
    )
}

function Test-DockerEngineReady {
    $previousErrorActionPreference = $ErrorActionPreference

    try {
        $ErrorActionPreference = "Continue"

        & docker info *> $null
        $exitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previousErrorActionPreference
    }

    return ($exitCode -eq 0)
}

try {
    Set-Location $RepoPath

    if (-not (Test-Path -LiteralPath $JobDbPath -PathType Leaf)) {
        throw "JobAgent database is missing or is not a file."
    }
    $env:JOB_AGENT_SCHEDULED_DB_SOURCE = $JobDbPath
    $lockPath = $env:JOB_AGENT_EXECUTION_LOCK_PATH
    if (-not $lockPath) {
        $lockPath = Join-Path $RepoPath "data\jobagent-execution.lock"
    }
    $lockStream = [System.IO.File]::Open(
        $lockPath,
        [System.IO.FileMode]::OpenOrCreate,
        [System.IO.FileAccess]::ReadWrite,
        [System.IO.FileShare]::None
    )
    $env:JOB_AGENT_EXECUTION_LOCK_PATH = $lockPath

    Write-JobAgentLog "Startup run started."

    $env:EGO_BRIDGE_API_KEY = Get-EnvValue `
        -Name "EGO_BRIDGE_API_KEY"

    $existingBridge = Get-NetTCPConnection `
        -LocalPort 8765 `
        -State Listen `
        -ErrorAction SilentlyContinue

    if (-not $existingBridge) {
        Write-JobAgentLog "Starting Ego Bridge."

        Start-Process `
            -FilePath $PythonPath `
            -ArgumentList @(
                "-m",
                "uvicorn",
                "src.ego_bridge_server:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8765"
            ) `
            -WorkingDirectory $RepoPath `
            -WindowStyle Hidden
    }
    else {
        Write-JobAgentLog "Ego Bridge already running."
    }

    $bridgeReady = $false

    for ($attempt = 1; $attempt -le 30; $attempt++) {
        try {
            $health = Invoke-RestMethod `
                -Uri "http://localhost:8765/health" `
                -TimeoutSec 5

            if (
                $health.status -eq "ok" -and
                $health.ego_browser_found -eq $true -and
                $health.api_key_configured -eq $true
            ) {
                $bridgeReady = $true
                break
            }
        }
        catch {
            # Bridge may still be starting.
        }

        Start-Sleep -Seconds 2
    }

    if (-not $bridgeReady) {
        throw "Ego Bridge did not become ready."
    }

    Write-JobAgentLog "Ego Bridge ready."

    $dockerDesktopPath = (
        "C:\Program Files\Docker\Docker\Docker Desktop.exe"
    )

    if (-not (Test-DockerEngineReady)) {
        Write-JobAgentLog "Docker engine is not ready."

        $dockerDesktop = Get-Process `
            -Name "Docker Desktop" `
            -ErrorAction SilentlyContinue

        if (-not $dockerDesktop) {
            if (-not (Test-Path $dockerDesktopPath)) {
                throw "Docker Desktop executable was not found."
            }

            Write-JobAgentLog "Starting Docker Desktop."

            Start-Process `
                -FilePath $dockerDesktopPath
        }
        else {
            Write-JobAgentLog (
                "Docker Desktop is running; waiting for engine."
            )
        }

        $dockerEngineReady = $false

        for ($attempt = 1; $attempt -le 60; $attempt++) {
            if (Test-DockerEngineReady) {
                $dockerEngineReady = $true
                break
            }

            Start-Sleep -Seconds 2
        }

        if (-not $dockerEngineReady) {
            throw "Docker engine did not become ready."
        }
    }

    Write-JobAgentLog "Docker engine ready."
    Write-JobAgentLog "Starting Local AI services."

    $previousErrorActionPreference = $ErrorActionPreference

    try {
        $ErrorActionPreference = "Continue"

        $composeOutput = & docker compose up -d assistant 2>&1
        $composeExitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previousErrorActionPreference
    }

    Write-SanitizedJobAgentOutput @($composeOutput | ForEach-Object { [string]$_ })

    if ($composeExitCode -ne 0) {
        throw "Docker Compose services failed to start with exit code $composeExitCode."
    }

    Write-JobAgentLog "Local AI services started."

    $jobAgentReady = $false

    for ($attempt = 1; $attempt -le 60; $attempt++) {
        try {
            $readiness = Invoke-RestMethod `
                -Uri "http://localhost:8000/job-agent/readiness" `
                -TimeoutSec 5

            if ($readiness.ready -eq $true) {
                $jobAgentReady = $true
                break
            }
        }
        catch {
            # Assistant may still be starting.
        }

        Start-Sleep -Seconds 2
    }

    if (-not $jobAgentReady) {
        throw "JobAgent did not become ready."
    }

    Write-JobAgentLog "JobAgent ready."

    if ($DryRun) {
        $reportFile = New-TemporaryFile
        $temporaryMounts += $reportFile.FullName
        $stateFile = New-TemporaryFile
        $temporaryMounts += $stateFile.FullName
        $env:JOB_AGENT_SCHEDULED_REPORT_SOURCE = $reportFile.FullName
        $env:JOB_AGENT_SCHEDULED_STATE_SOURCE = $stateFile.FullName
    }
    else {
        $env:JOB_AGENT_SCHEDULED_REPORT_SOURCE = Join-Path $LogDir "daily-job-recommendations.txt"
        $env:JOB_AGENT_SCHEDULED_STATE_SOURCE = Join-Path $RepoPath "data\job-report-last-sent.json"
        foreach ($path in @(
            $env:JOB_AGENT_SCHEDULED_REPORT_SOURCE,
            $env:JOB_AGENT_SCHEDULED_STATE_SOURCE
        )) {
            if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
                New-Item -ItemType File -Path $path -ErrorAction Stop | Out-Null
            }
        }
    }

    $runnerArgs = @(
        "compose",
        "run",
        "--rm",
        "--no-deps",
        "--pull",
        "never",
        "-T",
        "jobagent-runner",
        "python",
        "-m",
        "src.job_agent_startup_runner"
    )

    if ($DryRun) {
        $runnerArgs += "--dry-run"
    }

    $previousErrorActionPreference = $ErrorActionPreference

    try {
        $lockStream.Dispose()
        $lockStream = $null
        $ErrorActionPreference = "Continue"

        $output = & docker @runnerArgs 2>&1
        $exitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previousErrorActionPreference
    }

    Write-SanitizedJobAgentOutput @($output | ForEach-Object { [string]$_ })

    if ($exitCode -ne 0) {
        throw "Daily JobAgent exited with code $exitCode."
    }

    Write-JobAgentLog "Startup run completed successfully."

    exit 0
}
catch {
    try {
        Write-SanitizedJobAgentOutput @("ERROR: $($_.Exception.Message)")
    }
    catch {
        Write-JobAgentLog "ERROR: Could not safely sanitize startup output."
    }
    exit 1
}
finally {
    if ($null -ne $lockStream) {
        $lockStream.Dispose()
    }
    foreach ($path in $temporaryMounts) {
        Remove-Item -LiteralPath $path -ErrorAction Stop
    }
}
