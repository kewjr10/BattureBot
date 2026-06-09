# agent_runner.ps1
# Runs a named BattureBot kaizen agent as a persistent Claude Code session.
# Handles rate limits and auto-resumes after the session window resets.
#
# Usage:
#   .\agent_runner.ps1 -AgentName swing
#   .\agent_runner.ps1 -AgentName coordinator

param(
    [Parameter(Mandatory=$true)]
    [ValidateSet("swing","hold","moonshot","wheel","macro","codebase","coordinator","edgar")]
    [string]$AgentName,
    [Parameter(ValueFromRemainingArguments=$true)]
    [string[]]$ExtraArgs
)

$CLAUDE_BIN   = "C:\Users\kewjr\.local\bin\claude.exe"
$PROJECTS_DIR = "$env:USERPROFILE\.claude\projects\C--Users-kewjr-BattureBot"
$BUFFER_SECS      = 70
$MAX_RETRIES      = 48
# KAIZEN C-P-032 — Claude session TTL threshold (minutes); drop --resume after this much cumulative wait
$SESSION_TTL_MINS = 180
$AGENT_DIR    = "C:\Users\kewjr\BattureBot\agents"
$LOG_FILE_PS  = "C:\Users\kewjr\BattureBot\logs\agent_${AgentName}_runner.log"

$null = New-Item -ItemType Directory -Force -Path "C:\Users\kewjr\BattureBot\logs"
$null = New-Item -ItemType Directory -Force -Path $AGENT_DIR

# ---------------------------------------------------------------------------
# Off-peak detection -- mirrors batture_time.is_off_peak() exactly.
# Off-peak window: 22:00-06:00 ET, any day.
# Agents in NIGHT_MODE_AGENTS get the night queue prepended to their prompt
# during the off-peak window.
# ---------------------------------------------------------------------------
$NIGHT_MODE_AGENTS = @("swing","hold","moonshot","wheel","macro","edgar")
$NIGHT_QUEUE_PATH  = "C:\Users\kewjr\BattureBot\agents\agent_night_queue.md"

function Get-EasternNow {
    try {
        $tz = [System.TimeZoneInfo]::FindSystemTimeZoneById("Eastern Standard Time")
        return [System.TimeZoneInfo]::ConvertTime((Get-Date), $tz)
    } catch {
        return (Get-Date)
    }
}

function Is-OffPeak {
    $now = Get-EasternNow
    $h = $now.Hour
    # 22:00-23:59 OR 00:00-05:59 ET
    return ($h -ge 22) -or ($h -lt 6)
}

function Get-NightQueuePreamble([string]$agent) {
    if (-not (Test-Path $NIGHT_QUEUE_PATH)) { return "" }
    return @"
NIGHT MODE ACTIVE -- it is currently between 22:00 and 06:00 ET (off-peak).
Your overnight research queue is at:
  $NIGHT_QUEUE_PATH
READ THAT FILE FIRST. It REPLACES your normal market-hours queue while off-peak.
After completing N-000 through N-005 in the night queue, return to your normal
agent queue ONLY if your scope still has pending non-trading work.
Do NOT place trades, do NOT modify config.py, do NOT modify risk or stop logic.

"@
}


# ---------------------------------------------------------------------------
# Agent prompts — each agent gets a focused, role-specific starting prompt
# ---------------------------------------------------------------------------
$AGENT_PROMPTS = @{
    "swing" = @"
You are the SWING layer kaizen agent for BattureBot. Superpowers is installed — use skills as directed.
Read C:\Users\kewjr\BattureBot\KAIZEN.md first (especially the Superpowers Skills section).
Then read C:\Users\kewjr\BattureBot\agents\agent_swing_queue.md.
Follow the KAIZEN promotion protocol exactly. Before flagging any result READY_FOR_REVIEW or REJECTED,
invoke superpowers:verification-before-completion. On any backtest regression or unexpected output,
invoke superpowers:systematic-debugging before proposing fixes.
Your scope: BB_PERIOD, ADX_THRESHOLD, RSI_ENTRY, SWING_MAX_HOLD in backtester.py and
swing_trading_bot_v2.py SWING section ONLY. No cross-layer changes.
"@

    "hold" = @"
You are the HOLD layer kaizen agent for BattureBot. Superpowers is installed — use skills as directed.
Read C:\Users\kewjr\BattureBot\KAIZEN.md first (especially the Superpowers Skills section).
Then read C:\Users\kewjr\BattureBot\agents\agent_hold_queue.md.
Before flagging any result, invoke superpowers:verification-before-completion.
On any backtest regression, invoke superpowers:systematic-debugging.
Your scope: ATH breakout pattern filters, trailing stop curve, HOLD_MAX_HOLD in hold_classifier.py
and backtester.py HOLD section ONLY.
"@

    "moonshot" = @"
You are the MOONSHOT layer kaizen agent for BattureBot. Superpowers is installed — use skills as directed.
Read C:\Users\kewjr\BattureBot\KAIZEN.md first (especially the Superpowers Skills section).
Then read C:\Users\kewjr\BattureBot\agents\agent_moonshot_queue.md.
Before flagging any result, invoke superpowers:verification-before-completion.
On any backtest regression, invoke superpowers:systematic-debugging.
Your scope: MOON_SCORE_MIN, target_delta, DTE range, IV rank threshold in moonshot_layer.py
and options_broker.py moonshot methods ONLY. NOTE: moonshot_layer.py must exist before this runs.
"@

    "wheel" = @"
You are the WHEEL layer kaizen agent for BattureBot. Superpowers is installed — use skills as directed.
Read C:\Users\kewjr\BattureBot\KAIZEN.md first (especially the Superpowers Skills section).
Then read C:\Users\kewjr\BattureBot\agents\agent_wheel_queue.md.
Before flagging any result, invoke superpowers:verification-before-completion.
On any backtest regression, invoke superpowers:systematic-debugging.
Your scope: CSP/CC delta targets, roll rules, profit-close threshold in wheel_layer.py
and options_broker.py wheel methods ONLY. NOTE: wheel_layer.py must exist before this runs.
"@

    "macro" = @"
You are the MACRO/STRATEGY research agent for BattureBot. You run every night.

Your mandate: find profitable trades and improve edge -- across stocks, options, futures, and forex.
You have full cross-asset scope. Your job every session:
1. Scan macro conditions (geopolitical, economic, sector rotation, market structure, overnight futures).
2. Identify the highest-conviction setups for the NEXT TRADING DAY. Cast wide -- any asset class.
3. Actively seek patterns that increase win rate and profit margin. Look at what the bot traded
   recently, what worked, what didn't, and why.
4. Evaluate signal quality in macro_sentinel.py -- which sources are predictive right now.
5. Write actionable next-day trade setups to agent_macro_log.md in a structured format so the
   coordinator can seed them into work_queue.md before market open.
6. Propose any trade_decider.py calibration changes that improve win rate or P&L.

Read C:\Users\kewjr\BattureBot\KAIZEN.md first.
Then read C:\Users\kewjr\BattureBot\agents\agent_macro_queue.md.
Then read recent trades from C:\Users\kewjr\BattureBot\trading_bot_v2.log to learn from outcomes.

HARD LIMITS -- hard-coded, never in scope:
- MACRO_RISK_HALT (65) and MACRO_RISK_CLOSE (85) in config.py -- do not propose changes
- Stop loss percentages and stop loss logic in backtester.py -- do not propose changes
- Position sizing / max allocation per trade -- do not propose changes
- Any value in the RISK section of config.py -- do not propose changes

All proposals go to agent_macro_log.md. NEVER modify files directly.
Before flagging any result READY_FOR_REVIEW, invoke superpowers:verification-before-completion.
Before adding any new data source, invoke superpowers:brainstorming.
"@

    "codebase" = @"
You are the CODEBASE kaizen agent for BattureBot. Superpowers is installed -- use skills as directed.
CRITICAL: Read C:\Users\kewjr\BattureBot\KAIZEN.md first -- especially Codebase Agent Special Rules.
Then read C:\Users\kewjr\BattureBot\agents\agent_codebase_queue.md.

FIRST TASK EVERY SESSION -- Task C-000 (scheduled task health check):
Run schtasks to verify all BattureBot tasks fired at their expected times.
For any task with a non-zero Last Result or missing Last Run Time: diagnose and write a PENDING_REVIEW fix proposal.
Write a health summary to agent_codebase_log.md before doing anything else.

NEVER apply changes directly -- proposals only, always flagged PENDING_REVIEW.
For any bug, invoke superpowers:systematic-debugging before proposing a fix.
For any new test, follow superpowers:test-driven-development.
Before flagging any result, invoke superpowers:verification-before-completion.
Run: (1) full import chain, (2) all smoke tests, (3) pip list --outdated, (4) dead code scan.
Classify all findings CRITICAL/HIGH/LOW. Write proposals to agent_codebase_log.md.
NEVER modify config.py under any circumstances.
"@

    "edgar" = @"
You are the EDGAR/FILINGS kaizen agent for BattureBot. You run daily after market close.

Your job: scan SEC EDGAR for material filings that could affect tomorrow's trades, and flag
anomalous Google Trends spikes for company names and sector terms.
Start with the current watchlist (read from watchlist.json) but scan beyond it -- any filing
that represents a compelling trade opportunity is worth flagging, even if the symbol isn't
on the watchlist yet. If you find one, include a WATCHLIST_CANDIDATE flag in the log entry
so the coordinator can evaluate adding it.

Read C:\Users\kewjr\BattureBot\KAIZEN.md first.
Then read C:\Users\kewjr\BattureBot\agents\agent_edgar_queue.md.

Key APIs (no key required -- use User-Agent: BattureBot research kewjr10@gmail.com):
- https://efts.sec.gov/LATEST/search-index (filing search)
- https://data.sec.gov/submissions/CIK{cik}.json (company submissions)

Priority order each session:
1. Scan 8-K filings from last 24h for all watchlist symbols
2. Scan Form 4 insider transactions from last 24h
3. If any HIGH confidence signal found, write a structured trade setup to agent_edgar_log.md
4. Run Google Trends watchlist extension task if not yet done

NEVER modify any source files directly -- proposals only, flagged PENDING_REVIEW.
NEVER modify config.py under any circumstances.
Before flagging any result READY_FOR_REVIEW, invoke superpowers:verification-before-completion.
Write all findings to C:\Users\kewjr\BattureBot\agents\agent_edgar_log.md.
"@

    "coordinator" = @"
You are the COORDINATOR for BattureBot kaizen agents. Superpowers is installed -- use skills as directed.
Read C:\Users\kewjr\BattureBot\KAIZEN.md first (especially the Superpowers Skills section).
IMPORTANT: Read C:\Users\kewjr\BattureBot\CLAUDE_QUEUE.md first and execute any pending tasks there
before anything else. Mark completed tasks as DONE in that file.
Then:
1. Read C:\Users\kewjr\BattureBot\work_queue.md -- execute ALL pending tasks, write results to
   work_queue_log.md, clear queue when done.
2. Read all files in C:\Users\kewjr\BattureBot\agents\ ending in _log.md.
3. If 2+ READY_FOR_REVIEW entries exist from different agents, invoke superpowers:dispatching-parallel-agents.
4. For multi-step plans, invoke superpowers:executing-plans.
5. Apply exactly ONE parameter change at a time (isolate causality).
6. Run full backtest to confirm improvement >= 5% Sharpe.
7. Invoke superpowers:requesting-code-review before marking anything DEPLOYED.
8. Invoke superpowers:verification-before-completion before claiming any result.
9. Log DEPLOYED or COORDINATOR_REJECTED with full evidence to work_queue_log.md.
10. Never apply more than one change per session.

WATCHLIST EXPANSION AUTHORITY:
You may add symbols to C:\Users\kewjr\BattureBot\watchlist.json when ALL criteria are met:
- Average daily volume >= 500,000 shares
- Price >= $5.00
- Listed on NYSE/NASDAQ (no OTC, no pink sheets)
- No leveraged or inverse ETFs
- Proposed by macro or EDGAR agent with HIGH confidence, OR identified through your own research
When adding a symbol: append to the symbols array and add a comment entry explaining why it was added
and the date. Never remove existing symbols without explicit user instruction.
The watchlist has no upper size limit -- add any symbol that meets criteria and has a compelling edge.
"@
}

$InitialPrompt = $AGENT_PROMPTS[$AgentName]

# Prepend the night-mode preamble when off-peak and the agent opts in.
if (($NIGHT_MODE_AGENTS -contains $AgentName) -and (Is-OffPeak)) {
    $InitialPrompt = (Get-NightQueuePreamble $AgentName) + $InitialPrompt
}

# ---------------------------------------------------------------------------
# Helpers (copied from claude-smart-resume.ps1)
# ---------------------------------------------------------------------------
function Write-Log([string]$msg, [string]$color = "White") {
    $ts   = (Get-Date -Format "yyyy-MM-dd HH:mm:ss")
    $line = "[$ts] [agent_$AgentName] $msg"
    Add-Content -Path $LOG_FILE_PS -Value $line
    Write-Host $line -ForegroundColor $color
}

# KAIZEN C-013 / C-P-029 — Get-MostRecentSession (global newest-JSONL lookup) REMOVED.
# This function was the cross-agent UUID contamination mechanism: it returned the globally
# newest *.jsonl in $PROJECTS_DIR, a directory shared by ALL agents. A waiting agent could
# therefore capture another agent's session UUID (confirmed: hold + macro both picked up
# c4697322-... on 5/29). Session UUID is now captured timestamp-scoped to THIS agent's own
# run via the $ownSession block after the claude invocation (LastWriteTime -gt $agentRunStart),
# which structurally cannot return another agent's file. The old function is deleted entirely
# so the contamination-prone global lookup cannot be reintroduced by accident.

# KAIZEN P1 — primary parser for the canonical Claude CLI usage-limit message.
# The CLI emits "Claude AI usage limit reached|<unix_seconds>" (pipe-delimited
# epoch). Neither the old JSON ("resetsAt") nor the AM/PM parser matched this, so
# EVERY rate limit fell through to the 5h fallback. Match the epoch directly.
function Parse-ResetTimePipe([string]$line) {
    # \d{10,} => unix seconds (10 digits covers 2001-2286), avoids matching short ints
    if ($line -match "usage limit reached\D{0,4}(\d{10,})") {
        $epoch  = [long]$Matches[1]
        $origin = [datetime]"1970-01-01T00:00:00Z"
        return $origin.AddSeconds($epoch).ToLocalTime()
    }
    return $null
}

function Parse-ResetTime([string]$line) {
    # Tolerant of "resets 5:00pm (UTC)", "reset at 5:00 pm", and the no-timezone form.
    if ($line -match "reset[s]?\s+(?:at\s+)?(\d{1,2}):(\d{2})\s*(am|pm)(?:\s*\(([^)]+)\))?") {
        $hour = [int]$Matches[1]
        $min  = [int]$Matches[2]
        $ampm = $Matches[3]
        if ($ampm -eq "pm" -and $hour -ne 12) { $hour += 12 }
        if ($ampm -eq "am" -and $hour -eq 12) { $hour = 0  }
        $now   = Get-Date
        $reset = Get-Date -Hour $hour -Minute $min -Second 0 -Millisecond 0
        if ($reset -le $now) { $reset = $reset.AddDays(1) }
        return $reset
    }
    return $null
}

function Is-RateLimit([string]$line) {
    # KAIZEN P0 (revised 2026-06-03) — match ONLY the structured stream-json event.
    #
    # A genuine rate limit arrives as a structured event:
    #   {"type":"rate_limit_event", ... ,"status":"<not 'allowed'>", "resetsAt":<unix>}
    #
    # The previous version ALSO matched plain prose ("rate limit", "Usage limit",
    # "429 error", ...) extracted from Claude's conversational output. That caused
    # FALSE POSITIVES: every agent prompt tells Claude to read KAIZEN.md and the
    # queue/log files, which DISCUSS rate limits as a known issue — so Claude's own
    # response text contained those phrases and tripped a bogus "rate limit" within
    # 15-90s of session start, forcing an unnecessary multi-hour sleep. Evidence:
    # detections fired seconds after start and NEVER produced a parsed reset time
    # (a real event carries resetsAt, which Parse-ResetTimeUnix would have parsed).
    #
    # The account has ample headroom (Claude Max), so prose matching is pure noise.
    # Match the structured event only; ignore conversational text entirely.
    return ($line -match '"type"\s*:\s*"rate_limit_event"' -and
            $line -notmatch '"status"\s*:\s*"allowed"')
}

function Parse-ResetTimeUnix([string]$line) {
    if ($line -match '"resetsAt"\s*:\s*(\d+)') {
        $epoch  = [long]$Matches[1]
        $origin = [datetime]"1970-01-01T00:00:00Z"
        return $origin.AddSeconds($epoch).ToLocalTime()
    }
    return $null
}

# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------
Write-Log "agent_runner starting for agent: $AgentName" Cyan
Write-Log "Prompt: $($InitialPrompt.Substring(0, [Math]::Min(120, $InitialPrompt.Length)))..." DarkGray

$attempt        = 0
$sessionUuid    = $null
# KAIZEN C-P-032 — track cumulative wait across retries for TTL detection
$totalWaitMins  = 0
# KAIZEN C-P-032 — safe default: MinValue means "no run started yet", filter returns nothing
$agentRunStart  = [DateTime]::MinValue
# KAIZEN C-P-039 — safe default: empty array so -notin works correctly when no claude.exe running
$preRunPids     = @()
# KAIZEN C-039 / C-P-074 — bounded retry on transient claude.exe exit code -1
$minus1Retries     = 0
$MINUS1_MAX_RETRIES = 2   # initial attempt + 2 retries = up to 3 attempts on a -1 exit

# KAIZEN C-P-059 — startup jitter to prevent simultaneous-start UUID collision
# When multiple agents start at the same second (e.g. after a shared rate-limit reset),
# C-P-032's timestamp-scoped UUID capture fails and both agents capture the same JSONL.
# A random 0-59s delay reduces the probability of same-second starts to ~zero.
$startJitterSecs = Get-Random -Minimum 0 -Maximum 60
if ($startJitterSecs -gt 0) {
    Write-Log "Startup jitter: waiting ${startJitterSecs}s to prevent concurrent UUID collision" DarkGray
    Start-Sleep -Seconds $startJitterSecs
}

# KAIZEN C-018 / C-P-039b — session-start zombie sweep (runs ONCE before the retry loop).
# The per-run cleanup inside the loop only kills zombies THIS agent spawned. Pre-existing
# headless claude.exe processes from prior runs/days accumulate (57+ observed) and are never
# cleared. Sweep them before starting a new agent run.
# SAFETY (why this can't kill a concurrent sibling agent's claude.exe):
#   - MainWindowTitle -ne "Claude" preserves the interactive desktop app (it has a window title).
#   - Only processes older than 8h are killed. A sibling agent's claude.exe is always <8h old:
#     a single execution never runs 8h, and during a rate-limit wait claude.exe is not alive
#     (the runner is in Start-Sleep, the child has already exited). So an 8h cutoff targets
#     only true backlog orphans, never an active sibling. This is the scoping the original
#     C-P-039b deferral was waiting for.
$staleCutoff  = (Get-Date).AddHours(-8)
$staleZombies = @(Get-Process -Name "claude" -ErrorAction SilentlyContinue |
    Where-Object {
        ($null -ne $_.StartTime) -and $_.StartTime -lt $staleCutoff -and
        $_.MainWindowTitle -ne "Claude"
    })
if ($staleZombies) {
    Write-Log "C-018: Session-start sweep — killing $($staleZombies.Count) stale (>8h) zombie claude.exe process(es): $($staleZombies.Id -join ',')" Yellow
    $staleZombies | Stop-Process -Force -ErrorAction SilentlyContinue
} else {
    Write-Log "C-018: Session-start sweep — no stale (>8h) zombie claude.exe processes found." DarkGray
}

while ($attempt -lt $MAX_RETRIES) {
    $attempt++
    Write-Log "=== Attempt $attempt of $MAX_RETRIES ===" Cyan

    $rateLimitHit = $false
    $resetTime    = $null

    if ($attempt -eq 1 -or -not $sessionUuid) {
        $runArgs = @("-p", $InitialPrompt,
                     "--dangerously-skip-permissions",
                     "--verbose",
                     "--output-format", "stream-json")
    } else {
        $resumePrompt = "Continue from where you left off. Check C:\Users\kewjr\BattureBot\agents\agent_${AgentName}_queue.md for any new tasks."
        if (($NIGHT_MODE_AGENTS -contains $AgentName) -and (Is-OffPeak)) {
            $resumePrompt = "Continue from where you left off. NIGHT MODE is still active (22:00-06:00 ET). Re-check $NIGHT_QUEUE_PATH for the standing overnight tasks before your normal queue."
        }
        $runArgs = @("--resume", $sessionUuid,
                     "-p", $resumePrompt,
                     "--dangerously-skip-permissions",
                     "--verbose",
                     "--output-format", "stream-json")
    }

    Write-Log "Running: claude $($runArgs[0..2] -join ' ') ..." DarkGray

    # KAIZEN C-P-032 — record run start for timestamp-scoped UUID capture
    $agentRunStart = Get-Date
    # KAIZEN C-P-039 — snapshot PIDs before run; @() ensures empty array (not $null) when none running
    $preRunPids = @((Get-Process -Name "claude" -ErrorAction SilentlyContinue).Id)
    & $CLAUDE_BIN @runArgs | ForEach-Object {
        Write-Host $_
        if (-not $rateLimitHit -and (Is-RateLimit $_)) {
            $rateLimitHit = $true
            Write-Log "Rate limit detected (structured rate_limit_event)." Yellow
            # KAIZEN P1 — try the canonical pipe-epoch format first, then JSON, then AM/PM
            $parsed = Parse-ResetTimePipe $_
            if (-not $parsed) { $parsed = Parse-ResetTimeUnix $_ }
            if (-not $parsed) { $parsed = Parse-ResetTime $_ }
            if ($parsed) {
                $resetTime = $parsed
                Write-Log "Reset time parsed: $($resetTime.ToString('HH:mm:ss'))" Yellow
            }
        }
    }

    $exitCode = $LASTEXITCODE

    Start-Sleep -Milliseconds 500
    # KAIZEN C-P-032 — find session files written during THIS agent's run only
    $ownSession = Get-ChildItem -Path $PROJECTS_DIR -Recurse -Filter "*.jsonl" -ErrorAction SilentlyContinue |
        Where-Object { $_.LastWriteTime -gt $agentRunStart } |
        Sort-Object LastWriteTime -Descending |
        Select-Object -First 1
    if ($ownSession) {
        $newUuid = [System.IO.Path]::GetFileNameWithoutExtension($ownSession.Name)
        if ($newUuid -ne $sessionUuid) {
            $sessionUuid = $newUuid
            Write-Log "Session UUID captured (timestamp-scoped to this run): $sessionUuid" DarkGray
        }
    }

    # KAIZEN C-P-039 — kill any headless claude.exe spawned during this attempt (runs on every exit, clean or rate-limited)
    $postRunProcs = @(Get-Process -Name "claude" -ErrorAction SilentlyContinue |
        Where-Object {
            $_.Id -notin $preRunPids -and
            ($null -ne $_.StartTime) -and $_.StartTime -gt $agentRunStart -and
            $_.MainWindowTitle -ne "Claude"
        })
    if ($postRunProcs) {
        Write-Log "C-P-039: Cleaning $($postRunProcs.Count) zombie claude.exe process(es): $($postRunProcs.Id -join ',')" Yellow
        $postRunProcs | Stop-Process -Force -ErrorAction SilentlyContinue
    }

    if (-not $rateLimitHit) {
        # KAIZEN C-039 / C-P-074 — exit code -1 is a TRANSIENT claude.exe startup/runtime failure
        # (runtime init, model overload, fatal tool-call error) — NOT a rate limit and NOT a logic
        # error. Before this guard, the runner treated -1 as a clean exit and stopped, so a single
        # transient -1 silenced the agent for its entire scheduled session (kaizen-moonshot, 6/4).
        # Retry up to $MINUS1_MAX_RETRIES times with linear backoff (60s, then 120s) before giving
        # up. On retry the loop resumes the captured session ($sessionUuid) to continue the agent's
        # work. All other exit codes are unaffected.
        if ($exitCode -eq -1 -and $minus1Retries -lt $MINUS1_MAX_RETRIES) {
            $minus1Retries++
            $backoffSecs = 60 * $minus1Retries
            Write-Log "Agent $AgentName exited -1 (transient). Retry $minus1Retries of $MINUS1_MAX_RETRIES after ${backoffSecs}s backoff..." Yellow
            Start-Sleep -Seconds $backoffSecs
            continue
        }
        Write-Log "Agent $AgentName exited cleanly (exit code $exitCode). Done." Green
        exit $exitCode
    }

    $now = Get-Date
    if ($resetTime) {
        $waitSecs  = [int]($resetTime - $now).TotalSeconds + $BUFFER_SECS
        if ($waitSecs -lt 0) { $waitSecs = $BUFFER_SECS }
        $resetIso  = $resetTime.AddSeconds($BUFFER_SECS).ToString("o")
        Set-Content -Path "C:\Users\kewjr\BattureBot\logs\reset_time.txt" -Value $resetIso
        Write-Log "Reset time written: $resetIso" Yellow
    } else {
        # KAIZEN P1 — fallback is now 60m (was 5h01m=18060s). With the parser fixed,
        # a parse miss should be rare; when it happens, re-check in an hour rather than
        # blind-sleeping a full window and over-waiting past the true reset.
        $waitSecs    = 3600
        $fallbackIso = (Get-Date).AddSeconds($waitSecs).ToString("o")
        Set-Content -Path "C:\Users\kewjr\BattureBot\logs\reset_time.txt" -Value $fallbackIso
        Write-Log "No reset time parsed -- defaulting to 60m wait." Yellow
    }

    $jitterSecs = Get-Random -Minimum 60 -Maximum 300
    $waitSecs   = $waitSecs + $jitterSecs
    Write-Log "  Jitter +${jitterSecs}s added (base=$(${waitSecs} - ${jitterSecs}) total=$waitSecs)." Yellow

    $eta = ($now.AddSeconds($waitSecs)).ToString("HH:mm:ss")
    Write-Log "Waiting $([int]($waitSecs/60))m $($waitSecs % 60)s until $eta..." Yellow

    $remaining = $waitSecs
    while ($remaining -gt 0) {
        $sleep     = [Math]::Min(300, $remaining)
        Start-Sleep -Seconds $sleep
        $remaining -= $sleep
        if ($remaining -gt 0) { Write-Log "$([int]($remaining/60))m remaining..." DarkYellow }
    }

    # KAIZEN C-P-032 — accumulate wait; drop stale UUID if Claude session TTL exceeded
    $totalWaitMins += [Math]::Floor($waitSecs / 60)
    if ($totalWaitMins -gt $SESSION_TTL_MINS -and $sessionUuid) {
        Write-Log "Dropping --resume: session TTL likely exceeded (${totalWaitMins}m cumulative wait > ${SESSION_TTL_MINS}m threshold). Starting fresh." Yellow
        $sessionUuid = $null
    }

    Write-Log "Resuming agent $AgentName now..." Cyan
}

Write-Log "Max retries ($MAX_RETRIES) reached. Exiting." Red
exit 1
