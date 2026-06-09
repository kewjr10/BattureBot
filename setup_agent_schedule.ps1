# setup_agent_schedule.ps1
# Re-registers the BattureBot kaizen agents and position-monitor tasks so they
# survive the interactive user logging off / the RDP session disconnecting.
#
# Originally these 12 tasks were created by register_tasks.ps1 under the
# interactive "kewjr" user at Limited run level, which means Windows tears them
# down when that user's session ends. This script changes ONLY the principal;
# triggers, actions, working directories and settings are preserved exactly as
# register_tasks.ps1 defined them.
#
# Two principals are used (Option B):
#   * 8 kaizen agents  -> run as "kewjr" with LogonType S4U (Service-For-User),
#     RunLevel Highest. S4U is the "run whether user is logged on or not" mode
#     that does NOT require storing a password, yet survives session
#     disconnect. Running as kewjr (not SYSTEM) keeps the correct USERPROFILE /
#     %APPDATA% / Python environment the agents expect — the SYSTEM account's
#     profile (%windir%\system32, no user env) caused the USERPROFILE mismatch.
#   * 4 position monitors -> stay as SYSTEM. They're plain `python
#     position_monitor.py` invocations with no per-user profile dependency, so
#     SYSTEM is simpler and avoids any S4U network caveat.
#
# S4U note: an S4U logon has NO network credentials, so tasks needing
# authenticated network shares can fail. The kaizen agents only make outbound
# HTTPS API calls (auth via in-app API keys), which need no Windows network
# identity, so S4U is sufficient. If you DO hit a network-auth limitation,
# re-run with -UsePassword to register the kaizen tasks under stored
# credentials (LogonType Password); you'll be prompted for the password at
# runtime via Read-Host -AsSecureString.
#
# Tasks fixed (12):
#   8 kaizen : kaizen-edgar, kaizen-swing, kaizen-hold, kaizen-moonshot,
#              kaizen-wheel, kaizen-codebase, kaizen-macro, kaizen-coordinator
#   4 monitor: batture-monitor-pre-open, batture-monitor-at-open,
#              batture-monitor-midday, batture-monitor-pre-close
#
# NOT touched: batture-trading-bot, batture-service-start, batture-overnight.
#
# Usage (must be run from an ELEVATED PowerShell window):
#   cd C:\Users\kewjr\BattureBot
#   .\setup_agent_schedule.ps1                # kaizen as kewjr via S4U (default)
#   .\setup_agent_schedule.ps1 -UsePassword   # kaizen as kewjr via stored password

param(
    # Fall back to LogonType Password (stored credentials) for the kaizen tasks
    # instead of S4U. Prompts for the kewjr password at runtime. Use only if S4U
    # proves insufficient for network access on this local (non-domain) account.
    [switch]$UsePassword
)

# ── Elevation check ─────────────────────────────────────────────────────────
# Registering a task with a SYSTEM principal at RunLevel Highest requires admin.
$identity  = [System.Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object System.Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host ""
    Write-Host "ERROR: This script must be run from an elevated (Administrator) PowerShell." -ForegroundColor Red
    Write-Host "       Right-click PowerShell -> 'Run as administrator', then re-run:" -ForegroundColor Yellow
    Write-Host "         cd C:\Users\kewjr\BattureBot" -ForegroundColor White
    Write-Host "         .\setup_agent_schedule.ps1" -ForegroundColor White
    Write-Host ""
    exit 1
}

$BATTURE = "C:\Users\kewjr\BattureBot"
$RUNNER  = "$BATTURE\agent_runner.ps1"
$PSHELL  = "powershell.exe"

# Resolve python the same way register_tasks.ps1 does.
$PYTHON = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
if (-not $PYTHON) { $PYTHON = "C:\Users\kewjr\AppData\Local\Programs\Python\Python313\python.exe" }
$MONITOR_SCRIPT = "$BATTURE\position_monitor.py"

# SYSTEM principal for the 4 position monitors — highest privileges, runs
# whether or not a user is logged on.
$SystemPrincipal = New-ScheduledTaskPrincipal -UserId "SYSTEM" `
                   -LogonType ServiceAccount -RunLevel Highest

# Kaizen principal: run as "kewjr" so the agents inherit that user's profile.
# Default is S4U (no stored password, survives logoff). -UsePassword switches to
# LogonType Password, which requires the password be supplied to
# Register-ScheduledTask via -User/-Password rather than a principal object, so
# we build a splat of the register-time credential args accordingly. The bare
# "kewjr" UserId matches the format the existing tasks already use (computer
# name is literally "DESKTOP", so "DESKTOP\kewjr" and "kewjr" resolve the same).
$KAIZEN_USER = "kewjr"
if ($UsePassword) {
    Write-Host ""
    Write-Host "Registering kaizen tasks with LogonType Password (stored credentials)." -ForegroundColor Yellow
    $securePw = Read-Host -AsSecureString "Enter the Windows password for '$KAIZEN_USER'"
    $bstr     = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($securePw)
    $plainPw  = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    $KaizenRegArgs = @{ User = $KAIZEN_USER; Password = $plainPw; RunLevel = "Highest" }
    $kaizenMode    = "kewjr/Password"
} else {
    $KaizenPrincipal = New-ScheduledTaskPrincipal -UserId $KAIZEN_USER `
                       -LogonType S4U -RunLevel Highest
    $KaizenRegArgs   = @{ Principal = $KaizenPrincipal }
    $kaizenMode      = "kewjr/S4U"
}

Write-Host ""
Write-Host "Re-registering BattureBot agent tasks (kaizen=$kaizenMode, monitors=SYSTEM)..." -ForegroundColor Cyan
Write-Host ""

# ─────────────────────────────────────────────────────────────────────────────
# Kaizen agents  (DAILY, preserved start times; powershell -> agent_runner.ps1)
# Same -File/-AgentName invocation as register_tasks.ps1's Register-Agent.
# WorkingDirectory is pinned to $BATTURE so relative paths resolve under SYSTEM,
# whose default cwd is %windir%\system32.
# ─────────────────────────────────────────────────────────────────────────────
$kaizenTasks = @(
    @{ Task = "kaizen-edgar";       Agent = "edgar";       Time = "17:30" },
    @{ Task = "kaizen-swing";       Agent = "swing";       Time = "18:30" },
    @{ Task = "kaizen-hold";        Agent = "hold";        Time = "18:35" },
    @{ Task = "kaizen-moonshot";    Agent = "moonshot";    Time = "18:40" },
    @{ Task = "kaizen-wheel";       Agent = "wheel";       Time = "18:45" },
    @{ Task = "kaizen-codebase";    Agent = "codebase";    Time = "19:00" },
    @{ Task = "kaizen-macro";       Agent = "macro";       Time = "20:00" },
    @{ Task = "kaizen-coordinator"; Agent = "coordinator"; Time = "02:00" }
)

foreach ($k in $kaizenTasks) {
    try {
        $scriptArg = "-ExecutionPolicy Bypass -NonInteractive -File `"$RUNNER`" -AgentName $($k.Agent)"
        $action    = New-ScheduledTaskAction -Execute $PSHELL -Argument $scriptArg -WorkingDirectory $BATTURE
        $trigger   = New-ScheduledTaskTrigger -Daily -At $k.Time
        $settings  = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable
        Register-ScheduledTask -TaskName $k.Task -Action $action -Trigger $trigger `
            -Settings $settings @KaizenRegArgs -Force -ErrorAction Stop | Out-Null
        Write-Host "[OK]   $($k.Task)  ($kaizenMode, DAILY $($k.Time) -AgentName $($k.Agent))" -ForegroundColor Green
    } catch {
        Write-Host "[FAIL] $($k.Task): $_" -ForegroundColor Red
    }
}

# ─────────────────────────────────────────────────────────────────────────────
# Position monitors  (WEEKLY Mon-Fri; python position_monitor.py --session X)
# Triggers / args / 20-min limit / IgnoreNew preserved from register_tasks.ps1.
# ─────────────────────────────────────────────────────────────────────────────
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
        Register-ScheduledTask -TaskName $m.Task -Action $action -Trigger $trigger `
            -Settings $settings -Principal $SystemPrincipal -Force -ErrorAction Stop | Out-Null
        Write-Host "[OK]   $($m.Task)  (SYSTEM, WEEKDAYS $($m.Time) --session $($m.Session))" -ForegroundColor Green
    } catch {
        Write-Host "[FAIL] $($m.Task): $_" -ForegroundColor Red
    }
}

Write-Host ""
Write-Host "Done. 8 kaizen tasks re-registered as $kaizenMode; 4 monitors as SYSTEM." -ForegroundColor Cyan
Write-Host ""
Write-Host "Verify kaizen principal (should show 'kewjr', LogonType S4U or Password, RunLevel Highest):" -ForegroundColor Yellow
Write-Host "  Get-ScheduledTask kaizen-swing | Select-Object -ExpandProperty Principal" -ForegroundColor White
Write-Host "  schtasks /Query /TN kaizen-swing /V /FO LIST | Select-String 'Run As User','Logon Mode'" -ForegroundColor White
Write-Host ""
Write-Host "Verify a monitor principal (should show 'NT AUTHORITY\SYSTEM' / 'HighestAvailable'):" -ForegroundColor Yellow
Write-Host "  Get-ScheduledTask batture-monitor-at-open | Select-Object -ExpandProperty Principal" -ForegroundColor White
Write-Host ""
