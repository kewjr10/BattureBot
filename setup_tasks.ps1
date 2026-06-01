# setup_tasks.ps1 — Register BattureBot loops as Windows scheduled tasks
# Run once from PowerShell (admin not required for interactive tasks):
#   powershell -ExecutionPolicy Bypass -File setup_tasks.ps1

$root   = "C:\Users\kewjr\BattureBot"
$python = (Get-Command python -ErrorAction Stop).Source

Write-Host "`n── BattureBot Task Setup ──────────────────────────────"
Write-Host "  Python: $python"
Write-Host "  Root:   $root"

function Register-BattureTask {
    param(
        [string]$TaskName,
        [string]$Script
    )

    $action   = New-ScheduledTaskAction `
                    -Execute $python `
                    -Argument "`"$Script`"" `
                    -WorkingDirectory $root

    $trigger  = New-ScheduledTaskTrigger -Once -At (Get-Date).AddSeconds(10)

    $settings = New-ScheduledTaskSettingsSet `
                    -ExecutionTimeLimit  (New-TimeSpan -Hours 16) `
                    -MultipleInstances   IgnoreNew `
                    -StartWhenAvailable

    $principal = New-ScheduledTaskPrincipal `
                    -UserId   $env:USERNAME `
                    -LogonType Interactive `
                    -RunLevel Highest

    Register-ScheduledTask `
        -TaskName  "BattureBot\$TaskName" `
        -Action    $action `
        -Trigger   $trigger `
        -Settings  $settings `
        -Principal $principal `
        -Force | Out-Null

    Write-Host "  Registered: BattureBot\$TaskName (starts in ~10s)"
}

Register-BattureTask "SwingLoop" "$root\qc_loop.py"
Register-BattureTask "SPYLoop"   "$root\qc_spy_loop.py"

Write-Host "`n  Both loops will start automatically."
Write-Host "  Monitor progress:"
Write-Host "    Get-Content $root\bt_results\loop.log -Wait"
Write-Host "    Get-Content $root\bt_spy_results\loop.log -Wait"
Write-Host "`n  To stop early:"
Write-Host "    Stop-ScheduledTask -TaskName 'BattureBot\SwingLoop'"
Write-Host "    Stop-ScheduledTask -TaskName 'BattureBot\SPYLoop'"
Write-Host ""
