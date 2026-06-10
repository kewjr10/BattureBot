<#
.SYNOPSIS
    Register the `batture-overnight-scanner` scheduled task (N-027).

.DESCRIPTION
    Runs `python overnight_scanner.py --once` every 30 minutes across the
    overnight macro window, when the live swing bot is dark. Each fire is a
    short-lived process: one scan cycle (Bluesky geo-signals + ADSB military
    flights + XAU_USD spike), then exit. The scanner self-gates -- it skips
    immediately if the US equity market is open and idles outside its own ET
    window -- so a fire slightly outside the intended window is a safe no-op.

    Window: this box runs on Central time, so the trigger fires 21:00-07:00 CT,
    which is 22:00-08:00 ET (ET and CT observe DST together, so the 1-hour
    offset is constant). The scanner's internal guards use America/New_York
    directly, so the precise gating is ET-correct regardless of the box's TZ.

    Principal: current user (kewjr), LogonType S4U (runs whether or not the user
    is logged on, no stored password), RunLevel Highest.

    LocalMachine execution policy is RemoteSigned, which permits this locally
    authored script -- no -ExecutionPolicy Bypass needed.

    Re-runnable: -Force replaces any existing definition.

.NOTES
    Registering an S4U + Highest task may require an elevated (admin) shell.
    To verify after registering:   schtasks /query /tn "batture-overnight-scanner"
    To run one cycle on demand:     schtasks /run   /tn "batture-overnight-scanner"
    To remove:                      schtasks /delete /tn "batture-overnight-scanner" /f
#>
[CmdletBinding()]
param()
$ErrorActionPreference = "Stop"

$TaskName = "batture-overnight-scanner"
$RepoDir  = "C:\Users\kewjr\BattureBot"
$UserId   = "$env:USERDOMAIN\$env:USERNAME"   # e.g. DESKTOP\kewjr

# Resolve the python interpreter at registration time so the task does not
# depend on PATH in the S4U logon session.
$Python = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $Python) { $Python = "python" }

$action = New-ScheduledTaskAction `
    -Execute $Python `
    -Argument "overnight_scanner.py --once" `
    -WorkingDirectory $RepoDir

# Daily anchor at 21:00 CT (= 22:00 ET).
$trigger = New-ScheduledTaskTrigger -Daily -At "9:00PM"

# Attach a 30-minute repetition spanning the 10-hour overnight window
# (21:00 -> 07:00 CT = 22:00 -> 08:00 ET). Borrow the Repetition object from a
# throwaway -Once trigger.
$rep = (New-ScheduledTaskTrigger -Once -At "9:00PM" `
    -RepetitionInterval (New-TimeSpan -Minutes 30) `
    -RepetitionDuration (New-TimeSpan -Hours 10)).Repetition
$trigger.Repetition = $rep

$principal = New-ScheduledTaskPrincipal `
    -UserId $UserId `
    -LogonType S4U `
    -RunLevel Highest

$settings = New-ScheduledTaskSettingsSet `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 8) `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -RunOnlyIfNetworkAvailable

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $action `
    -Trigger $trigger `
    -Principal $principal `
    -Settings $settings `
    -Description "Every 30 min, 22:00-08:00 ET: run overnight_scanner.py --once (Bluesky geo-signals + ADSB + XAU spike). Self-skips when market open. N-027." `
    -Force | Out-Null

Write-Host "Registered scheduled task '$TaskName' as $UserId (S4U / Highest)."
Write-Host "Verify: schtasks /query /tn `"$TaskName`""
