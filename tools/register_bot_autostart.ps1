# register_bot_autostart.ps1
# DURABLE FIX for the no-UAC bot-start blocker (human_action_required.md item 30).
#
# ROOT CAUSE: the BattureBot-Main service DACL grants SERVICE_START only to
#   SY (LocalSystem) and BA (Builtin Admins). Interactive Users (IU) -- the
#   non-elevated 'kewjr' logon the agent fleet runs as -- have query/status
#   rights only (CCLCSWLOCRRC), NOT RP (SERVICE_START). The existing
#   'batture-service-start' task runs at RunLevel=Limited (an IU token), so its
#   'nssm start BattureBot-Main' action is access-denied. Result: nothing the
#   fleet can do (nssm / Start-Service / schtasks /run) starts the bot.
#
# FIX: re-register 'batture-service-start' to run at RunLevel=Highest (an
#   elevated token, which carries BA and therefore SERVICE_START), add a
#   weekday pre-open trigger (09:25 ET), and set StartWhenAvailable so a missed
#   fire (machine asleep) runs on wake. This must be run ONCE from an ELEVATED
#   PowerShell (registering a Highest-runlevel principal itself needs admin).
#
# Run:  (elevated PowerShell)
#   Set-ExecutionPolicy RemoteSigned -Scope Process
#   C:\Users\kewjr\BattureBot\tools\register_bot_autostart.ps1
#
# Verify after:  schtasks /query /tn "batture-service-start" /v /fo LIST
# Test now:      schtasks /run /tn "batture-service-start"   (then Get-Service BattureBot-Main)

$ErrorActionPreference = 'Stop'

# Refuse to run un-elevated -- the whole point is the elevated token.
$id = [System.Security.Principal.WindowsIdentity]::GetCurrent()
$pr = New-Object System.Security.Principal.WindowsPrincipal($id)
if (-not $pr.IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Error "Must run from an ELEVATED PowerShell (Run as administrator). Aborting."
    exit 1
}

$taskName = 'batture-service-start'
$nssm     = 'C:\Users\kewjr\BattureBot\tools\nssm.exe'

# Action: start the NSSM service.
$action = New-ScheduledTaskAction -Execute $nssm -Argument 'start BattureBot-Main'

# Trigger: weekdays at 07:25 host-local. This box runs ET-1h (UTC-05:00 fixed),
# so 07:25 host = 08:25 ET (~65 min before the 09:30 ET open). Adjust if the
# host timezone changes. A daily trigger filtered to weekdays.
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At 7:25am

# Principal: RunLevel Highest gives the elevated token that can call nssm start.
$principal = New-ScheduledTaskPrincipal -UserId 'kewjr' -LogonType S4U -RunLevel Highest

# Settings: run on wake if the trigger was missed; allow on battery.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 5)

# Replace the existing (broken, Limited-runlevel) task.
if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    Write-Host "Removed old '$taskName' (was RunLevel=Limited)."
}

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger `
    -Principal $principal -Settings $settings -Description `
    'Start BattureBot-Main NSSM service at pre-open (elevated, so SERVICE_START is permitted).'

Write-Host "Registered '$taskName' at RunLevel=Highest with a weekday 07:25 (08:25 ET) pre-open trigger."
Write-Host "Test immediately:  schtasks /run /tn `"$taskName`" ; Start-Sleep 20 ; Get-Service BattureBot-Main"
