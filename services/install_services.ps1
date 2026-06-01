# install_services.ps1
# Registers BattureBot Python daemons as Windows Services via NSSM.
# Must be run as Administrator.
#
# Services installed:
#   BattureBot-Main      -> swing_trading_bot_v2.py  (market-hours trading bot)
#   BattureBot-Overnight -> overnight_agent.py        (24/7 research daemon)
#
# Usage (from an elevated PowerShell window):
#   cd C:\Users\kewjr\BattureBot\services
#   .\install_services.ps1

#Requires -RunAsAdministrator

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# ── Configuration ─────────────────────────────────────────────────────────────

$BATTURE_DIR  = "C:\Users\kewjr\BattureBot"
$LOG_DIR      = "$BATTURE_DIR\logs"
$RESTART_MS   = 30000   # 30 seconds between automatic restarts

$SERVICES = @(
    @{
        Name        = "BattureBot-Main"
        Script      = "$BATTURE_DIR\swing_trading_bot_v2.py"
        LogFile     = "$LOG_DIR\service_main.log"
        Description = "BattureBot live paper-trading bot (swing_trading_bot_v2). Runs market hours; exits cleanly at close."
        # Do NOT restart on clean exit (code 0) — bot exits normally after market close.
        # Only restart on crash (non-zero exit codes).
        RestartOnExit0 = $false
    },
    @{
        Name        = "BattureBot-Overnight"
        Script      = "$BATTURE_DIR\overnight_agent.py"
        LogFile     = "$LOG_DIR\service_overnight.log"
        Description = "BattureBot overnight research daemon (overnight_agent). Runs 24/7; manages its own market/off-peak schedule internally."
        # Always restart — this is a true 24/7 daemon.
        RestartOnExit0 = $true
    }
)

# ── Helper functions ───────────────────────────────────────────────────────────

function Write-Header([string]$msg) {
    Write-Host ""
    Write-Host "── $msg" -ForegroundColor Cyan
}

function Write-OK([string]$msg)   { Write-Host "  [OK]   $msg" -ForegroundColor Green  }
function Write-Warn([string]$msg) { Write-Host "  [WARN] $msg" -ForegroundColor Yellow }
function Write-Fail([string]$msg) { Write-Host "  [FAIL] $msg" -ForegroundColor Red    }

# ── Locate NSSM ───────────────────────────────────────────────────────────────

Write-Header "Checking for NSSM"

$nssm = Get-Command nssm.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source

if (-not $nssm) {
    # Check common install locations
    $candidates = @(
        "C:\Users\kewjr\BattureBot\tools\nssm.exe",
        "C:\nssm\nssm.exe",
        "C:\nssm\win64\nssm.exe",
        "C:\tools\nssm\nssm.exe",
        "C:\tools\nssm\win64\nssm.exe",
        "C:\ProgramData\chocolatey\bin\nssm.exe"
    )
    foreach ($c in $candidates) {
        if (Test-Path $c) { $nssm = $c; break }
    }
}

if (-not $nssm) {
    Write-Fail "nssm.exe not found on PATH or in common locations."
    Write-Host ""
    Write-Host "  Download NSSM from:  https://nssm.cc/download" -ForegroundColor Yellow
    Write-Host "  1. Download the ZIP and extract it."
    Write-Host "  2. Copy nssm\win64\nssm.exe to C:\nssm\nssm.exe  (or any folder on your PATH)."
    Write-Host "  3. Re-run this script."
    Write-Host ""
    exit 1
}

Write-OK "NSSM found at: $nssm"

# ── Locate Python ──────────────────────────────────────────────────────────────

Write-Header "Locating Python interpreter"

$python = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
if (-not $python) {
    $python = "C:\Users\kewjr\AppData\Local\Programs\Python\Python313\python.exe"
    if (-not (Test-Path $python)) {
        Write-Fail "python.exe not found. Add Python to PATH or edit `$python in this script."
        exit 1
    }
}

Write-OK "Python: $python"

# ── Ensure log directory exists ────────────────────────────────────────────────

Write-Header "Ensuring log directory exists"

$null = New-Item -ItemType Directory -Force -Path $LOG_DIR
Write-OK "Log directory: $LOG_DIR"

# ── Warn about Task Scheduler conflicts ───────────────────────────────────────

Write-Header "Task Scheduler conflict check"

$conflictTasks = @("batture-trading-bot")
foreach ($t in $conflictTasks) {
    $exists = schtasks /Query /TN $t 2>$null
    if ($LASTEXITCODE -eq 0) {
        Write-Warn "'$t' Task Scheduler entry still exists."
        Write-Host "         Both a Service and a scheduled task will launch the bot at 9 AM." -ForegroundColor DarkYellow
        Write-Host "         Disable the scheduled task to avoid double-start:" -ForegroundColor DarkYellow
        Write-Host "           schtasks /Change /TN $t /Disable" -ForegroundColor White
    }
}

# ── Install each service ───────────────────────────────────────────────────────

foreach ($svc in $SERVICES) {
    $name    = $svc.Name
    $script  = $svc.Script
    $logfile = $svc.LogFile
    $desc    = $svc.Description
    $restartOnExit0 = $svc.RestartOnExit0

    Write-Header "Installing service: $name"

    if (-not (Test-Path $script)) {
        Write-Fail "Script not found: $script  (skipping $name)"
        continue
    }

    # Remove existing service if present.
    # Merge stderr into stdout so NSSM's "Can't open service!" message is captured
    # in $existing as a string rather than thrown as a NativeCommandError. Locally
    # relax $ErrorActionPreference (set to Stop at the top) so the merged stderr
    # record doesn't trip the strict error handler.
    $prevEAP = $ErrorActionPreference
    $ErrorActionPreference = 'SilentlyContinue'
    $existing = & $nssm status $name 2>&1
    $ErrorActionPreference = $prevEAP
    if ($LASTEXITCODE -eq 0) {
        Write-Warn "$name already exists — removing and reinstalling."
        & $nssm stop $name 2>$null | Out-Null
        Start-Sleep -Seconds 2
        & $nssm remove $name confirm 2>$null | Out-Null
    }

    # Install: nssm wraps python.exe, passing the script as the argument
    & $nssm install $name $python "`"$script`""
    if ($LASTEXITCODE -ne 0) {
        Write-Fail "nssm install failed for $name"
        continue
    }

    # Working directory (so relative imports in the script work)
    & $nssm set $name AppDirectory $BATTURE_DIR | Out-Null

    # Description shown in Services console
    & $nssm set $name Description $desc | Out-Null

    # Startup type: Automatic (starts on Windows boot)
    & $nssm set $name Start SERVICE_AUTO_START | Out-Null

    # Stdout + stderr to the same log file (NSSM appends by default)
    & $nssm set $name AppStdout $logfile | Out-Null
    & $nssm set $name AppStderr $logfile | Out-Null

    # Rotate log when it exceeds 50 MB (keeps one backup)
    & $nssm set $name AppStdoutShareMode  1      | Out-Null
    & $nssm set $name AppRotateFiles      1      | Out-Null
    & $nssm set $name AppRotateBytes      52428800 | Out-Null   # 50 MB

    # Restart delay: 30 seconds before NSSM tries to restart the process
    & $nssm set $name AppRestartDelay $RESTART_MS | Out-Null

    # Throttle: if the process exits faster than this (ms), increase restart delay
    & $nssm set $name AppThrottle $RESTART_MS | Out-Null

    # Exit-code restart policy
    if ($restartOnExit0) {
        # Restart on any exit (daemon should never stop)
        & $nssm set $name AppExit Default Restart | Out-Null
    } else {
        # Restart on crash (non-zero exit) only; exit code 0 = clean market-close shutdown
        & $nssm set $name AppExit Default Restart | Out-Null
        & $nssm set $name AppExit 0 Exit          | Out-Null
    }

    # Service account: run as current user so keyring/credentials are accessible.
    # The LogOnAs password prompt will appear for the account you are logged in as.
    # If you want to avoid the prompt, configure via Services console (services.msc)
    # after installation, or uncomment and fill in the lines below:
    #
    #   $svcUser     = "$env:USERDOMAIN\$env:USERNAME"
    #   $svcPassword = "YOUR_WINDOWS_PASSWORD"
    #   & $nssm set $name ObjectName $svcUser $svcPassword | Out-Null

    Write-OK "$name installed."
    Write-Host "         Log: $logfile" -ForegroundColor DarkGray
}

# ── Start services ─────────────────────────────────────────────────────────────

Write-Header "Starting services"

foreach ($svc in $SERVICES) {
    $name = $svc.Name
    $script = $svc.Script
    if (-not (Test-Path $script)) { continue }

    & $nssm start $name
    if ($LASTEXITCODE -eq 0) {
        Write-OK "$name started."
    } else {
        Write-Warn "$name did not start immediately — check: nssm status $($name)"
    }
}

# ── Summary ───────────────────────────────────────────────────────────────────

Write-Host ""
Write-Host "════════════════════════════════════════════════════" -ForegroundColor Cyan
Write-Host " BattureBot services installed." -ForegroundColor Green
Write-Host ""
Write-Host " Useful commands:" -ForegroundColor Yellow
Write-Host "   .\status_services.ps1              # check status"
Write-Host "   nssm start   BattureBot-Main        # manual start"
Write-Host "   nssm stop    BattureBot-Main        # manual stop"
Write-Host "   nssm restart BattureBot-Overnight   # restart overnight daemon"
Write-Host "   nssm edit    BattureBot-Main        # GUI editor"
Write-Host ""
Write-Host " Logs are written to: $LOG_DIR\" -ForegroundColor DarkGray
Write-Host " Manage via: services.msc  or  Get-Service BattureBot*" -ForegroundColor DarkGray
Write-Host "════════════════════════════════════════════════════" -ForegroundColor Cyan
Write-Host ""
