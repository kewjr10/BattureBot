<#
.SYNOPSIS
    Register the `batture-pending-exits` scheduled task.

.DESCRIPTION
    Runs execute_pending_exits.ps1 every 10 minutes during US market hours,
    Monday-Friday. The executor consumes data/pending_exits.json and turns each
    queued equity/option EXIT/HEDGE signal into a fill, then self-terminates if
    the market is closed (so a fire slightly outside the window is a safe no-op).

    Trigger window: 08:30-15:00 America/Chicago == 09:30-16:00 America/New_York
    (ET and CT observe DST together, so the 1-hour offset is constant; this box
    is on Central time). Repetition interval PT10M, duration PT6H30M.

    Principal: current user (kewjr), LogonType S4U (runs whether or not the user
    is logged on, no stored password), RunLevel Highest.

    LocalMachine execution policy is RemoteSigned, which permits this locally
    authored script -- no -ExecutionPolicy Bypass needed in the action.

    Re-runnable: -Force replaces any existing definition.

.NOTES
    Registering an S4U + Highest task may require an elevated (admin) shell.
#>
[CmdletBinding()]
param()
$ErrorActionPreference = "Stop"

$TaskName  = "batture-pending-exits"
$RepoDir   = "C:\Users\kewjr\BattureBot"
$Script    = Join-Path $RepoDir "execute_pending_exits.ps1"
$UserId    = "$env:USERDOMAIN\$env:USERNAME"   # e.g. DESKTOP\kewjr

$action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument ('-NoProfile -File "{0}"' -f $Script) `
    -WorkingDirectory $RepoDir

# Weekly Mon-Fri anchor at 08:30 CT (= 09:30 ET).
$trigger = New-ScheduledTaskTrigger -Weekly `
    -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday `
    -At "8:30AM"

# Attach a 10-minute repetition spanning the 6h30m session (last fire 15:00 CT
# = 16:00 ET). Borrow the Repetition object from a throwaway -Once trigger.
$rep = (New-ScheduledTaskTrigger -Once -At "8:30AM" `
    -RepetitionInterval (New-TimeSpan -Minutes 10) `
    -RepetitionDuration (New-TimeSpan -Hours 6 -Minutes 30)).Repetition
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
    -Description "Every 10 min, 09:30-16:00 ET Mon-Fri: execute queued equity/option EXIT/HEDGE signals from data/pending_exits.json via execute_pending_exits.ps1. Self-terminates when market closed." `
    -Force | Out-Null

Write-Host "Registered scheduled task '$TaskName' as $UserId (S4U / Highest)."
