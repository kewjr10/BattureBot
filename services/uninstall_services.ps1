# uninstall_services.ps1
# Stops and removes all BattureBot Windows Services registered by install_services.ps1.
# Must be run as Administrator.
#
# Usage (elevated PowerShell):
#   cd C:\Users\kewjr\BattureBot\services
#   .\uninstall_services.ps1

#Requires -RunAsAdministrator

Set-StrictMode -Version Latest
$ErrorActionPreference = "Continue"

$SERVICE_NAMES = @(
    "BattureBot-Main",
    "BattureBot-Overnight"
)

# ── Locate NSSM ───────────────────────────────────────────────────────────────

$nssm = Get-Command nssm.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source

if (-not $nssm) {
    $candidates = @(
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
    Write-Host "[FAIL] nssm.exe not found. Cannot uninstall services automatically." -ForegroundColor Red
    Write-Host "       Manually remove via: sc delete BattureBot-Main" -ForegroundColor Yellow
    Write-Host "                            sc delete BattureBot-Overnight" -ForegroundColor Yellow
    exit 1
}

# ── Stop and remove each service ──────────────────────────────────────────────

Write-Host ""
Write-Host "Removing BattureBot Windows Services..." -ForegroundColor Cyan
Write-Host ""

foreach ($name in $SERVICE_NAMES) {
    $status = & $nssm status $name 2>$null

    if ($LASTEXITCODE -ne 0) {
        Write-Host "  [SKIP] $name — not installed." -ForegroundColor DarkGray
        continue
    }

    Write-Host "  Stopping $name..." -ForegroundColor Yellow
    & $nssm stop $name 2>$null | Out-Null
    Start-Sleep -Seconds 3

    Write-Host "  Removing $name..." -ForegroundColor Yellow
    & $nssm remove $name confirm 2>$null | Out-Null

    if ($LASTEXITCODE -eq 0) {
        Write-Host "  [OK]   $name removed." -ForegroundColor Green
    } else {
        Write-Host "  [FAIL] Could not remove $name. Try: sc delete $name" -ForegroundColor Red
    }
}

Write-Host ""
Write-Host "Done. Re-enable Task Scheduler entries if needed:" -ForegroundColor Cyan
Write-Host "  schtasks /Change /TN batture-trading-bot /Enable" -ForegroundColor White
Write-Host ""
