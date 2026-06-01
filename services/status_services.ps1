# status_services.ps1
# Shows running/stopped status of all BattureBot Windows Services,
# plus last 10 lines of each service log.
#
# Usage (no admin required for read-only status):
#   cd C:\Users\kewjr\BattureBot\services
#   .\status_services.ps1

Set-StrictMode -Version Latest
$ErrorActionPreference = "Continue"

$LOG_DIR = "C:\Users\kewjr\BattureBot\logs"

$SERVICES = @(
    @{ Name = "BattureBot-Main";      LogFile = "$LOG_DIR\service_main.log"      },
    @{ Name = "BattureBot-Overnight"; LogFile = "$LOG_DIR\service_overnight.log" }
)

# ── Locate NSSM (optional — fallback to Get-Service) ──────────────────────────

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

# ── Status display ─────────────────────────────────────────────────────────────

Write-Host ""
Write-Host "══════════════════════════════════════════════════════" -ForegroundColor Cyan
Write-Host "  BattureBot Service Status  —  $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')" -ForegroundColor Cyan
Write-Host "══════════════════════════════════════════════════════" -ForegroundColor Cyan

foreach ($svc in $SERVICES) {
    $name    = $svc.Name
    $logfile = $svc.LogFile

    Write-Host ""
    Write-Host "  ▸ $name" -ForegroundColor White

    # Try Get-Service first (always available, no NSSM required)
    $gsvc = Get-Service -Name $name -ErrorAction SilentlyContinue
    if ($gsvc) {
        $stateColor = switch ($gsvc.Status) {
            "Running" { "Green"  }
            "Stopped" { "Red"    }
            default   { "Yellow" }
        }
        Write-Host "    Status  : $($gsvc.Status)" -ForegroundColor $stateColor
        Write-Host "    StartType: $($gsvc.StartType)"

        # If NSSM available, also show its internal status (includes "Starting", "Stopping" etc.)
        if ($nssm) {
            $nssmStatus = & $nssm status $name 2>$null
            if ($LASTEXITCODE -eq 0) {
                Write-Host "    NSSM    : $nssmStatus" -ForegroundColor DarkGray
            }
        }
    } else {
        Write-Host "    Status  : NOT INSTALLED" -ForegroundColor DarkGray
    }

    # Show last 10 lines of service log
    if (Test-Path $logfile) {
        $size = (Get-Item $logfile).Length
        $sizeKB = [Math]::Round($size / 1KB, 1)
        Write-Host "    Log     : $logfile  ($sizeKB KB)" -ForegroundColor DarkGray
        Write-Host "    ── Last 10 lines ─────────────────────────────────" -ForegroundColor DarkGray
        Get-Content $logfile -Tail 10 | ForEach-Object {
            Write-Host "    │ $_" -ForegroundColor Gray
        }
        Write-Host "    ──────────────────────────────────────────────────" -ForegroundColor DarkGray
    } else {
        Write-Host "    Log     : (no log file yet — service may not have run)" -ForegroundColor DarkGray
    }
}

# ── Related Task Scheduler entries ────────────────────────────────────────────

Write-Host ""
Write-Host "  ── Related Task Scheduler entries ────────────────" -ForegroundColor DarkCyan
$tasks = @("batture-trading-bot", "batture-overnight", "kaizen-coordinator")
foreach ($t in $tasks) {
    $info = schtasks /Query /TN $t /FO LIST 2>$null
    if ($LASTEXITCODE -eq 0) {
        $statusLine = $info | Where-Object { $_ -match "Status:" } | Select-Object -First 1
        $lastRun    = $info | Where-Object { $_ -match "Last Run Time:" } | Select-Object -First 1
        Write-Host "    $t" -ForegroundColor Gray
        if ($statusLine) { Write-Host "      $statusLine" -ForegroundColor DarkGray }
        if ($lastRun)    { Write-Host "      $lastRun"    -ForegroundColor DarkGray }
    } else {
        Write-Host "    $t  (not registered)" -ForegroundColor DarkGray
    }
}

Write-Host ""
Write-Host "══════════════════════════════════════════════════════" -ForegroundColor Cyan
Write-Host "  Quick controls:" -ForegroundColor Yellow
Write-Host "    Start  : nssm start   BattureBot-Main"
Write-Host "    Stop   : nssm stop    BattureBot-Main"
Write-Host "    Restart: nssm restart BattureBot-Overnight"
Write-Host "    Tail   : Get-Content $LOG_DIR\service_main.log -Wait -Tail 20"
Write-Host ""
