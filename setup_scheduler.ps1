<#
.SYNOPSIS
    One-shot Windows Task Scheduler setup for the autonomous exit pipeline.

.DESCRIPTION
    Registers two scheduled tasks under \BattureBot\ in Task Scheduler:

      \BattureBot\PositionMonitor
          Runs position_monitor.py at 08:30, 12:30, and 15:00 local time
          on weekdays. Scores every open position and writes EXIT/HEDGE
          signals to data\pending_exits.json.

      \BattureBot\ExecuteExits
          Runs execute_pending_exits.ps1 every 5 minutes from 09:30 to
          16:00 local time on weekdays. Consumes pending_exits.json, places
          Alpaca paper orders, logs to data\exit_log.jsonl.

    Together these two tasks provide an end-to-end autonomous exit/hedge
    path with no human intervention between signal and fill. This replaces
    the ad-hoc one-shot exit scripts used during the 2026-05-29 JPM cover.

    The task XML files (position_monitor_schedule.xml and
    execute_exits_schedule.xml) are the source of truth. If you edit times
    or arguments, edit the XML and re-run this script.

    IMPORTANT (timezone): the StartBoundary times in the XML files are
    LOCAL time. If your Windows clock is not in US/Eastern, edit the XML
    files (or temporarily change your clock to ET while registering) so
    the triggers land at the right market-time minutes. ET-equivalents:
        Monitor  : 08:30, 12:30, 15:00 ET
        Executor : 09:30 ET start, 6h30m repetition window @ 5-min interval

.PARAMETER Force
    Replace existing task registrations of the same name without prompting.
    Without this flag, schtasks /create returns an error if a task with the
    same path already exists; pass -Force to overwrite.

.PARAMETER Unregister
    Remove both tasks instead of registering them. Useful for clean teardown.

.EXAMPLE
    # Register both tasks (first time)
    .\setup_scheduler.ps1

    # Re-register after editing one of the XML files
    .\setup_scheduler.ps1 -Force

    # Remove both tasks (clean uninstall)
    .\setup_scheduler.ps1 -Unregister
#>

[CmdletBinding()]
param(
    [switch]$Force,
    [switch]$Unregister
)

$ErrorActionPreference = "Stop"

$ScriptDir   = Split-Path -Parent $MyInvocation.MyCommand.Path
$MonitorXml  = Join-Path $ScriptDir "position_monitor_schedule.xml"
$ExecutorXml = Join-Path $ScriptDir "execute_exits_schedule.xml"
$MonitorName  = "\BattureBot\PositionMonitor"
$ExecutorName = "\BattureBot\ExecuteExits"

function Write-Section($title) {
    Write-Host ""
    Write-Host ("=" * 64) -ForegroundColor DarkGray
    Write-Host $title -ForegroundColor Cyan
    Write-Host ("=" * 64) -ForegroundColor DarkGray
}

function Test-XmlReadable($path) {
    if (-not (Test-Path $path)) {
        throw "Missing schedule XML: $path"
    }
    try {
        [xml]$null = Get-Content -Raw -Path $path
    } catch {
        throw ("Schedule XML at {0} is not valid XML: {1}" -f $path, $_.Exception.Message)
    }
}

function Register-FromXml($taskName, $xmlPath, $force) {
    Write-Host ("Registering {0} from {1}" -f $taskName, (Split-Path $xmlPath -Leaf))
    $args = @("/Create", "/TN", $taskName, "/XML", $xmlPath)
    if ($force) { $args += "/F" }
    $proc = Start-Process -FilePath "schtasks.exe" -ArgumentList $args -NoNewWindow -Wait -PassThru
    if ($proc.ExitCode -ne 0) {
        throw ("schtasks /create failed for {0} with exit code {1}. " +
               "If the task already exists, re-run with -Force.") -f $taskName, $proc.ExitCode
    }
    Write-Host ("  OK -- {0} registered" -f $taskName) -ForegroundColor Green
}

function Unregister-Task($taskName) {
    Write-Host ("Unregistering {0}" -f $taskName)
    $proc = Start-Process -FilePath "schtasks.exe" -ArgumentList @("/Delete", "/TN", $taskName, "/F") -NoNewWindow -Wait -PassThru
    if ($proc.ExitCode -ne 0) {
        Write-Host ("  WARN -- schtasks /delete exit code {0} (task may not have existed)" -f $proc.ExitCode) -ForegroundColor Yellow
    } else {
        Write-Host ("  OK -- {0} removed" -f $taskName) -ForegroundColor Green
    }
}

Write-Section "BattureBot autonomous exit pipeline -- scheduler setup"
Write-Host ("ScriptDir : {0}" -f $ScriptDir)
Write-Host ("Mode      : {0}" -f $(if ($Unregister) { "UNREGISTER" } else { "REGISTER" }))
Write-Host ("Force     : {0}" -f $Force)

if ($Unregister) {
    Unregister-Task $MonitorName
    Unregister-Task $ExecutorName
    Write-Section "Done -- both tasks removed"
    exit 0
}

# Pre-flight: validate XMLs and verify referenced files exist.
Test-XmlReadable $MonitorXml
Test-XmlReadable $ExecutorXml

$monitorPyPath = Join-Path $ScriptDir "position_monitor.py"
$executorPs1Path = Join-Path $ScriptDir "execute_pending_exits.ps1"
if (-not (Test-Path $monitorPyPath))   { throw "Missing position_monitor.py at $monitorPyPath" }
if (-not (Test-Path $executorPs1Path)) { throw "Missing execute_pending_exits.ps1 at $executorPs1Path" }

# Pre-flight: sanity-check python is on PATH (the XML embeds an absolute path
# but a missing python.exe is the most common silent failure).
try {
    $pythonProbe = & python.exe --version 2>&1
    Write-Host ("python  : {0}" -f $pythonProbe)
} catch {
    Write-Host "WARN: python.exe not resolvable on PATH. The XML uses an absolute path; verify it matches your install." -ForegroundColor Yellow
}

Register-FromXml $MonitorName  $MonitorXml  $Force
Register-FromXml $ExecutorName $ExecutorXml $Force

Write-Section "Registered tasks"
schtasks.exe /Query /TN $MonitorName  /FO LIST | Select-String -Pattern "TaskName|Next Run Time|Status"
Write-Host ""
schtasks.exe /Query /TN $ExecutorName /FO LIST | Select-String -Pattern "TaskName|Next Run Time|Status"

Write-Section "Next steps"
Write-Host "  1. Verify the Next Run Time values above match your intent."
Write-Host "  2. Run a one-shot dry-run of each component:"
Write-Host "       python position_monitor.py --dry-run"
Write-Host "       .\execute_pending_exits.ps1 -DryRun"
Write-Host "  3. Tail the run logs after the first scheduled fire:"
Write-Host "       logs\position_monitor.log"
Write-Host "       logs\execute_pending_exits.log"
Write-Host "       data\exit_log.jsonl"
Write-Host ""
Write-Host "If your local clock is not in US/Eastern, edit the StartBoundary"
Write-Host "lines in position_monitor_schedule.xml and execute_exits_schedule.xml"
Write-Host "and re-run setup_scheduler.ps1 -Force."
