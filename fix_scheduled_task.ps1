# fix_scheduled_task.ps1
# Repairs the 'batture-service-start' Scheduled Task so it reliably starts the
# BattureBot-Main NSSM service each weekday at 08:55 local.
#
# RUN ELEVATED (Run as Administrator).
#
# DIAGNOSIS (2026-06-02): LastTaskResult=3 each morning. The Execute path was
# already the full nssm.exe path, but the task Principal ran at RunLevel=Limited.
# Starting a LocalSystem service requires elevation, so nssm returned a failure
# (surfaced as task result 3). Fix: re-register the task with RunLevel=Highest,
# the full nssm path, the same Mon-Fri 08:55 trigger, and don't gate on network.

$ErrorActionPreference = 'Stop'

$taskName = 'batture-service-start'
$nssm     = 'C:\Users\kewjr\BattureBot\tools\nssm.exe'
$svc      = 'BattureBot-Main'
$botLog   = 'C:\Users\kewjr\BattureBot\trading_bot_v2.log'

# --- elevation check ---
$isAdmin = ([Security.Principal.WindowsPrincipal] `
    [Security.Principal.WindowsIdentity]::GetCurrent()
    ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Write-Host "ERROR: This script must be run from an ELEVATED PowerShell (Run as Administrator)." -ForegroundColor Red
    Write-Host "Right-click PowerShell -> 'Run as administrator', then re-run this script." -ForegroundColor Yellow
    exit 1
}

if (-not (Test-Path $nssm)) {
    Write-Host "ERROR: nssm.exe not found at $nssm" -ForegroundColor Red
    exit 1
}

Write-Host "== Repairing scheduled task '$taskName' ==" -ForegroundColor Cyan

# Show the current action before we change it (for the record).
try {
    $old = (Get-ScheduledTask -TaskName $taskName -ErrorAction Stop).Actions |
        Select-Object -First 1 Execute, Arguments
    Write-Host ("  current Execute  : {0}" -f $old.Execute)
    Write-Host ("  current Arguments: {0}" -f $old.Arguments)
} catch {
    Write-Host "  (task '$taskName' not currently registered)" -ForegroundColor Yellow
}

# --- rebuild the task definition ---
$action = New-ScheduledTaskAction -Execute $nssm -Argument "start $svc" `
    -WorkingDirectory 'C:\Users\kewjr\BattureBot'

# Same schedule: weekly, Mon-Fri, 08:55 local time.
$trigger = New-ScheduledTaskTrigger -Weekly `
    -DaysOfWeek Monday, Tuesday, Wednesday, Thursday, Friday `
    -At '8:55AM'

# Run as SYSTEM (ServiceAccount) so the task fires even when no user is logged in.
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" `
    -LogonType ServiceAccount -RunLevel Highest

# Don't block on network availability; start if a scheduled run was missed.
$settings = New-ScheduledTaskSettingsSet `
    -RunOnlyIfNetworkAvailable:$false `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries

# Unregister the old task, then register the repaired one.
if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    Write-Host "  [ok] unregistered old task"
}

Register-ScheduledTask -TaskName $taskName `
    -Action $action -Trigger $trigger -Principal $principal -Settings $settings `
    -Description 'Start BattureBot-Main NSSM service before the open (Mon-Fri 08:55).' | Out-Null
Write-Host "  [ok] re-registered task with RunLevel=Highest" -ForegroundColor Green

# Echo back the new action / principal for confirmation.
$new = Get-ScheduledTask -TaskName $taskName
Write-Host "`n== New task definition ==" -ForegroundColor Cyan
$new.Actions   | Format-List Execute, Arguments, WorkingDirectory
$new.Principal | Format-List UserId, LogonType, RunLevel
$new.Triggers  | Format-List

# --- run it now to test ---
Write-Host "== Test run (Start-ScheduledTask) ==" -ForegroundColor Cyan
Start-ScheduledTask -TaskName $taskName
Write-Host "  started; waiting 20s for the service to come up ..."
Start-Sleep -Seconds 20

# --- verification ---
Write-Host "`n== Verification ==" -ForegroundColor Cyan
Get-ScheduledTaskInfo -TaskName $taskName |
    Format-List LastRunTime, LastTaskResult, NextRunTime

Write-Host "  Service status:"
Get-Service $svc | Select-Object Name, Status, StartType | Format-List

Write-Host "  Last 5 lines of $botLog :" -ForegroundColor Cyan
if (Test-Path $botLog) {
    Get-Content $botLog -Tail 5
} else {
    Write-Host "  (log not found at $botLog yet)" -ForegroundColor Yellow
}

Write-Host "`nDone." -ForegroundColor Green
Write-Host "Note: LastTaskResult should be 0. A 'Running' service + a fresh log line confirm the fix." -ForegroundColor Green
