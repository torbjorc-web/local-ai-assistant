param(
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

$RepoPath = "C:\repos\local-ai-assistant"
$PythonPath = Join-Path $RepoPath ".venv\Scripts\python.exe"
$EnvPath = Join-Path $RepoPath ".env"
$LogDir = Join-Path $RepoPath "data\logs"
$LogPath = Join-Path $LogDir "daily-job-agent.log"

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

try {
    Set-Location $RepoPath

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

    $dockerReady = $false

    for ($attempt = 1; $attempt -le 30; $attempt++) {
        docker compose ps --status running 2>$null |
            Out-Null

        if ($LASTEXITCODE -eq 0) {
            try {
                $readiness = Invoke-RestMethod `
                    -Uri "http://localhost:8000/job-agent/readiness" `
                    -TimeoutSec 5

                if ($readiness.ready -eq $true) {
                    $dockerReady = $true
                    break
                }
            }
            catch {
                # Docker or assistant may still be starting.
            }
        }

        Start-Sleep -Seconds 2
    }

    if (-not $dockerReady) {
        throw "JobAgent did not become ready."
    }

    Write-JobAgentLog "JobAgent ready."

    $runnerArgs = @(
        "compose",
        "exec",
        "-T",
        "assistant",
        "python",
        "-m",
        "src.job_agent_startup_runner"
    )

    if ($DryRun) {
        $runnerArgs += "--dry-run"
    }

    $output = & docker @runnerArgs 2>&1

    $exitCode = $LASTEXITCODE

    foreach ($line in $output) {
        Write-JobAgentLog $line
    }

    if ($exitCode -ne 0) {
        throw "Daily JobAgent exited with code $exitCode."
    }

    Write-JobAgentLog "Startup run completed successfully."

    exit 0
}
catch {
    Write-JobAgentLog "ERROR: $($_.Exception.Message)"
    exit 1
}
