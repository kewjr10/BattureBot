# fix_service_autostart.ps1
# Normalizes the BattureBot-Main NSSM service auto-start / crash-restart config and starts it.
# RUN ELEVATED (Administrator) — NSSM config writes require it.
#
# IMPORTANT FINDING (read before running):
#   The service "not persisting between sessions" is mostly BY DESIGN, not a misconfig:
#     - Start type is ALREADY SERVICE_AUTO_START (starts at boot).
#     - AppExit Default = Restart      -> on a CRASH (non-zero exit) NSSM restarts the bot. Good.
#     - AppExit 0       = Exit         -> on a CLEAN exit (code 0) NSSM STOPS the service and stays down.
#   The bot intentionally does a clean exit ("Market closed - auto-exit ... hard stop") when the
#   trading window closes, so NSSM honors AppExit 0=Exit and the service goes Stopped overnight/weekends.
#   The scheduled task 'batture-service-start' (Mon-Fri 08:55) revives it before the open.
#
#   => Do NOT flip AppExit 0 to Restart to force 24/7 running. Each bot startup runs
#      STARTUP_ORPHAN_SWEEP, which QUEUES option-exit orders. Restart-on-clean-exit would
#      re-queue orders every ~30s in a churn loop. Leave AppExit 0 = Exit.
#
# This script only: re-asserts auto-start, re-asserts crash-restart, lowers the crash
# restart delay 30s -> 5s (faster recovery from a REAL crash during market hours), and starts the service.

$ErrorActionPreference = 'Stop'
$svc  = 'BattureBot-Main'
$nssm = 'C:\Users\kewjr\BattureBot\tools\nssm.exe'

# --- elevation check ---
$isAdmin = ([Security.Principal.WindowsPrincipal] `
    [Security.Principal.WindowsIdentity]::GetCurrent()
    ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Write-Host "ERROR: This script must be run from an ELEVATED PowerShell (Run as Administrator)." -ForegroundColor Red
    Write-Host "Right-click PowerShell -> 'Run as administrator', then re-run this script." -ForegroundColor Yellow
    exit 1
}

if (-not (Test-Path $nssm)) { Write-Host "ERROR: nssm.exe not found at $nssm" -ForegroundColor Red; exit 1 }

Write-Host "== Configuring $svc ==" -ForegroundColor Cyan

# 1. Auto-start at boot (idempotent; already SERVICE_AUTO_START).
& $nssm set $svc Start SERVICE_AUTO_START | Out-Null
Write-Host "  [ok] Start            = SERVICE_AUTO_START"

# 2. Restart the bot on a CRASH (non-zero exit). Idempotent; already Restart.
& $nssm set $svc AppExit Default Restart | Out-Null
Write-Host "  [ok] AppExit Default  = Restart   (crash -> restart)"

# 3. Faster recovery from a real crash: 30000ms -> 5000ms.
& $nssm set $svc AppRestartDelay 5000 | Out-Null
Write-Host "  [ok] AppRestartDelay  = 5000 ms"

# NOTE: AppExit 0 is intentionally LEFT as 'Exit' (clean shutdown should not loop-restart).
# AppThrottle (currently 30000ms) is also left unchanged.

# 4. Start the service now (no-op if already running).
$state = (Get-Service $svc).Status
if ($state -ne 'Running') {
    Write-Host "  starting service (was: $state) ..."
    & $nssm start $svc | Out-Null
    Start-Sleep -Seconds 3
} else {
    Write-Host "  service already Running"
}

# --- verification ---
Write-Host "`n== Verification ==" -ForegroundColor Cyan
Write-Host ("  Start          : {0}" -f (& $nssm get $svc Start))
Write-Host ("  AppExit Default: {0}" -f (& $nssm get $svc AppExit Default))
Write-Host ("  AppExit 0      : {0}" -f (& $nssm get $svc AppExit 0))
Write-Host ("  AppRestartDelay: {0}" -f (& $nssm get $svc AppRestartDelay))
Get-Service $svc | Select-Object Name, StartType, Status | Format-List

Write-Host "Done. Tail the bot log to confirm startup:" -ForegroundColor Green
Write-Host "  Get-Content C:\Users\kewjr\BattureBot\logs\service_main.log -Tail 20 -Wait"
