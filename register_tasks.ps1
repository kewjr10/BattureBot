# register_tasks.ps1
# Run this ONCE from a PowerShell window (as Administrator if schtasks requires it).
# Registers all BattureBot kaizen agents and the coordinator in Windows Task Scheduler.
#
# Usage:
#   cd C:\Users\kewjr\BattureBot
#   .\register_tasks.ps1

$BATTURE  = "C:\Users\kewjr\BattureBot"
$RUNNER   = "$BATTURE\agent_runner.ps1"
$RESUME   = "$BATTURE\claude-smart-resume.ps1"
$PSHELL   = "powershell.exe"

function Register-Agent {
    param(
        [string]$TaskName,
        [string]$AgentArg,
        [string]$Schedule,
        [string]$StartTime,
        [string]$Day = ""
    )

    if ($AgentArg -eq "__resume__") {
        $scriptArg = "-ExecutionPolicy Bypass -NonInteractive -File `"$RESUME`""
    } else {
        $scriptArg = "-ExecutionPolicy Bypass -NonInteractive -File `"$RUNNER`" -AgentName $AgentArg"
    }

    if ($Schedule -eq "WEEKLY") {
        $result = schtasks /Create /TN $TaskName /TR "`"$PSHELL`" $scriptArg" `
                  /SC WEEKLY /D $Day /ST $StartTime /F 2>&1
    } else {
        $result = schtasks /Create /TN $TaskName /TR "`"$PSHELL`" $scriptArg" `
                  /SC DAILY /ST $StartTime /F 2>&1
    }

    if ($LASTEXITCODE -eq 0) {
        Write-Host "[OK]   $TaskName  ($Schedule $StartTime $Day)" -ForegroundColor Green
    } else {
        Write-Host "[FAIL] $TaskName" -ForegroundColor Red
        Write-Host "       $result"
    }
}

Write-Host ""
Write-Host "Registering BattureBot kaizen tasks in Windows Task Scheduler..." -ForegroundColor Cyan
Write-Host ""

# Live trading bot — starts at 9:00 AM ET (auto-exits at 4:30-5:00 PM ET)
$PYTHON     = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
if (-not $PYTHON) { $PYTHON = "C:\Users\kewjr\AppData\Local\Programs\Python\Python313\python.exe" }
$BOT_SCRIPT = "$BATTURE\swing_trading_bot_v2.py"
try {
    $action   = New-ScheduledTaskAction -Execute $PYTHON -Argument "`"$BOT_SCRIPT`"" -WorkingDirectory $BATTURE
    $trigger  = New-ScheduledTaskTrigger -Daily -At "09:00AM"
    $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 10) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName "batture-trading-bot" -Action $action -Trigger $trigger -Settings $settings -Force -ErrorAction Stop | Out-Null
    Write-Host "[OK]   batture-trading-bot  (DAILY 09:00)" -ForegroundColor Green
} catch {
    Write-Host "[FAIL] batture-trading-bot: $_" -ForegroundColor Red
}

# ── Morning service start — ensures BattureBot-Main is running each day ──────
# Starts the NSSM-managed service at 08:55 AM (weekdays) so the bot is up
# without needing a reboot. Idempotent: NSSM no-ops if already running.
$NSSM = "$BATTURE\tools\nssm.exe"
try {
    $action   = New-ScheduledTaskAction -Execute $NSSM -Argument "start BattureBot-Main" -WorkingDirectory $BATTURE
    $trigger  = New-ScheduledTaskTrigger -Weekly `
                -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday `
                -At "08:55AM"
    $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName "batture-service-start" -Action $action -Trigger $trigger -Settings $settings -Force -ErrorAction Stop | Out-Null
    Write-Host "[OK]   batture-service-start  (WEEKDAYS 08:55 start BattureBot-Main)" -ForegroundColor Green
} catch {
    Write-Host "[FAIL] batture-service-start: $_" -ForegroundColor Red
}

# ── Position monitor — 4 automated checks per trading day ───────────────────
# Re-scores every open Alpaca position and acts without human intervention:
#   pre_open  (08:30) — scores positions, flags exits for at_open execution
#   at_open   (09:30) — executes pre_open's flagged exits via limit orders
#   midday    (12:30) — full re-score + act (close or hedge)
#   pre_close (15:00) — full re-score + act
# See position_monitor.py for thresholds and action logic.
$MONITOR_SCRIPT = "$BATTURE\position_monitor.py"
$monitorSessions = @(
    @{ Task = "batture-monitor-pre-open";  Time = "08:30AM"; Session = "pre_open" },
    @{ Task = "batture-monitor-at-open";   Time = "09:30AM"; Session = "at_open" },
    @{ Task = "batture-monitor-midday";    Time = "12:30PM"; Session = "midday" },
    @{ Task = "batture-monitor-pre-close"; Time = "03:00PM"; Session = "pre_close" }
)
foreach ($m in $monitorSessions) {
    try {
        $action   = New-ScheduledTaskAction -Execute $PYTHON `
                    -Argument "`"$MONITOR_SCRIPT`" --session $($m.Session)" `
                    -WorkingDirectory $BATTURE
        $trigger  = New-ScheduledTaskTrigger -Weekly `
                    -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday `
                    -At $m.Time
        $settings = New-ScheduledTaskSettingsSet `
                    -ExecutionTimeLimit (New-TimeSpan -Minutes 20) `
                    -MultipleInstances IgnoreNew
        Register-ScheduledTask -TaskName $m.Task -Action $action `
            -Trigger $trigger -Settings $settings -Force -ErrorAction Stop | Out-Null
        Write-Host "[OK]   $($m.Task)  (WEEKDAYS $($m.Time) --session $($m.Session))" -ForegroundColor Green
    } catch {
        Write-Host "[FAIL] $($m.Task): $_" -ForegroundColor Red
    }
}

# EDGAR filing scan (5:30 PM — after close, before other post-market agents)
Register-Agent -TaskName "kaizen-edgar"       -AgentArg "edgar"       -Schedule "DAILY"  -StartTime "17:30"

# Daily post-market agents (6:30-7:00 PM, after markets close at 4 PM ET)
Register-Agent -TaskName "kaizen-swing"       -AgentArg "swing"       -Schedule "DAILY"  -StartTime "18:30"
Register-Agent -TaskName "kaizen-hold"        -AgentArg "hold"        -Schedule "DAILY"  -StartTime "18:35"
Register-Agent -TaskName "kaizen-moonshot"    -AgentArg "moonshot"    -Schedule "DAILY"  -StartTime "18:40"
Register-Agent -TaskName "kaizen-wheel"       -AgentArg "wheel"       -Schedule "DAILY"  -StartTime "18:45"

# Weekly agents (Sunday night)
Register-Agent -TaskName "kaizen-macro"       -AgentArg "macro"       -Schedule "DAILY"  -StartTime "20:00"
Register-Agent -TaskName "kaizen-codebase"    -AgentArg "codebase"    -Schedule "DAILY"  -StartTime "19:00"

# Coordinator (2 AM - after all daily agents have finished)
Register-Agent -TaskName "kaizen-coordinator" -AgentArg "coordinator" -Schedule "DAILY"  -StartTime "02:00"

# Overnight build session (smart-resume, runs work_queue.md tasks)
Register-Agent -TaskName "batture-overnight"  -AgentArg "__resume__"  -Schedule "DAILY"  -StartTime "01:30"

Write-Host ""
Write-Host "Done. Re-registering with ExecutionPolicy Bypass fix." -ForegroundColor Cyan
Write-Host ""
Write-Host "VERIFY the fix works NOW -- run this in a separate PowerShell window:" -ForegroundColor Yellow
Write-Host "  schtasks /Run /TN batture-overnight" -ForegroundColor White
Write-Host "  Start-Sleep 10" -ForegroundColor White
Write-Host "  Get-Content C:\Users\kewjr\BattureBot\logs\smart_resume.log -Tail 5" -ForegroundColor White
Write-Host "  (You should see a new timestamp. If no new line appears, check Event Viewer > Windows Logs > System for task errors.)" -ForegroundColor Gray
Write-Host ""
Write-Host "Verify task registration with: schtasks /Query /TN kaizen-swing" -ForegroundColor Cyan
Write-Host ""
Write-Host "Schedule summary:" -ForegroundColor Yellow
Write-Host "  08:30  batture-monitor-pre-open   (weekdays - score positions, flag exits)"
Write-Host "  09:00  batture-trading-bot        (daily - live paper trading, auto-exits ~4:30 PM ET)"
Write-Host "  09:30  batture-monitor-at-open    (weekdays - execute flagged exits)"
Write-Host "  12:30  batture-monitor-midday     (weekdays - score + act)"
Write-Host "  15:00  batture-monitor-pre-close  (weekdays - score + act)"
Write-Host "  17:30  kaizen-edgar       (daily - SEC filings + Google Trends anomalies)
  18:30  kaizen-swing       (daily)"
Write-Host "  18:35  kaizen-hold        (daily)"
Write-Host "  18:40  kaizen-moonshot    (daily)"
Write-Host "  18:45  kaizen-wheel       (daily)"
Write-Host "  01:30  batture-overnight  (daily - runs work_queue.md)"
Write-Host "  02:00  kaizen-coordinator (daily - reviews agent logs)"
Write-Host "  20:00  kaizen-macro       (daily - overnight strategy research)"
Write-Host "  19:00  kaizen-codebase    (daily)"
Write-Host ""
