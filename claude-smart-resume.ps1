# claude-smart-resume.ps1
# Auto-resumes Claude Code sessions after hitting usage/rate limits.
# Runs fully unattended -- no keyboard input required.
#
# Usage:
#   .\claude-smart-resume.ps1                          # runs default BattureBot task
#   .\claude-smart-resume.ps1 -Prompt "your task here" # custom task
# Runs fully unattended -- no keyboard input required.

param(
    [string]$Prompt = "You are the BattureBot coordinator. Do the following in order: 1. Read C:\Users\kewjr\BattureBot\KAIZEN.md; 2. Read C:\Users\kewjr\BattureBot\CLAUDE_QUEUE.md and execute any pending tasks, marking them DONE when complete; 3. Read C:\Users\kewjr\BattureBot\work_queue.md — execute ALL pending tasks, write results to work_queue_log.md, clear queue when done; 4. Read all files in C:\Users\kewjr\BattureBot\agents\ ending in _log.md; 5. For each READY_FOR_REVIEW entry: apply exactly one change, run full backtest, confirm improvement >=5% Sharpe, deploy or revert, log decision to work_queue_log.md as DEPLOYED or COORDINATOR_REJECTED; 6. Never apply more than one parameter change per session (isolate causality); 7. After all tasks: run smoke tests, confirm all layers present (moonshot/wheel/forex/futures), log final status.",
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ClaudeArgs
)

$CLAUDE_BIN   = "C:\Users\kewjr\.local\bin\claude.exe"
$PROJECTS_DIR = "$env:USERPROFILE\.claude\projects\C--Users-kewjr-BattureBot"
$BUFFER_SECS  = 70     # extra seconds after reset before resuming
$MAX_RETRIES  = 48     # enough for a full day of 5-hour cycles
$LOG_FILE     = "C:\Users\kewjr\BattureBot\logs\smart_resume.log"

$null = New-Item -ItemType Directory -Force -Path (Split-Path $LOG_FILE)

function Write-Log([string]$msg, [string]$color = "White") {
    $ts   = (Get-Date -Format "yyyy-MM-dd HH:mm:ss")
    $line = "[$ts] $msg"
    Add-Content -Path $LOG_FILE -Value $line
    Write-Host $line -ForegroundColor $color
}

function Get-MostRecentSession {
    $f = Get-ChildItem -Path $PROJECTS_DIR -Recurse -Filter "*.jsonl" -ErrorAction SilentlyContinue |
         Sort-Object LastWriteTime -Descending |
         Select-Object -First 1
    if ($f) { return [System.IO.Path]::GetFileNameWithoutExtension($f.Name) }
    return $null
}

function Parse-ResetTime([string]$line) {
    if ($line -match "resets\s+(\d{1,2}):(\d{2})(am|pm)\s*\(([^)]+)\)") {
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

function Extract-TextFromJson([string]$line) {
    # If the line looks like JSON, try to pull out the human-readable text content.
    # stream-json wraps rate limit messages inside "result", "message", or "error" fields.
    if ($line -notmatch '^\s*\{') { return $line }
    # Skip hook_response lines (Superpowers plugin, etc.) -- not real Claude output
    if ($line -match '"subtype"\s*:\s*"hook_response"') { return "" }
    # Try to extract a "result" string (common for rate limit errors)
    if ($line -match '"result"\s*:\s*"([^"]+)"') { return $Matches[1] }
    # Try to extract "message" string
    if ($line -match '"message"\s*:\s*"([^"]+)"') { return $Matches[1] }
    # Try to extract text content from assistant messages
    if ($line -match '"text"\s*:\s*"([^"]{20,})"') { return $Matches[1] }
    # Fall back to raw line (regex will scan the whole JSON string)
    return $line
}

function Is-RateLimit([string]$line) {
    # Detect structured rate_limit_event with a non-allowed status
    if ($line -match '"type"\s*:\s*"rate_limit_event"' -and
        $line -notmatch '"status"\s*:\s*"allowed"') {
        return $true
    }
    $text = Extract-TextFromJson $line
    if ($text -eq "") { return $false }   # filtered out (e.g. hook_response)
    return ($text -match "session limit"     -or
            $text -match "rate limit"        -or
            $text -match "Rate limit"        -or
            $text -match "Usage limit"       -or
            $text -match "too many requests" -or
            ($text -match "429" -and $text -match "error"))
}

function Parse-ResetTimeUnix([string]$line) {
    # rate_limit_event carries resetsAt as a Unix timestamp (seconds) -- more reliable than AM/PM parsing
    if ($line -match '"resetsAt"\s*:\s*(\d+)') {
        $epoch  = [long]$Matches[1]
        $origin = [datetime]"1970-01-01T00:00:00Z"
        return $origin.AddSeconds($epoch).ToLocalTime()
    }
    return $null
}

# -- Main loop ------------------------------------------------------------------

Write-Log "smart-resume starting. Claude binary: $CLAUDE_BIN" Cyan
Write-Log "Prompt: $Prompt" DarkGray

$attempt     = 0
$sessionUuid = $null

while ($attempt -lt $MAX_RETRIES) {
    $attempt++
    Write-Log "=== Attempt $attempt of $MAX_RETRIES ===" Cyan

    $rateLimitHit = $false
    $resetTime    = $null

    $prevSession = Get-MostRecentSession

    # First run uses the supplied prompt; subsequent runs resume the session.
    if ($attempt -eq 1 -or -not $sessionUuid) {
        $runArgs = @("-p", $Prompt,
                     "--dangerously-skip-permissions",
                     "--verbose",
                     "--output-format", "stream-json")
    } else {
        $resumePrompt = "Continue from where you left off. Check work_queue.md for any new tasks."
        $runArgs = @("--resume", $sessionUuid,
                     "-p", $resumePrompt,
                     "--dangerously-skip-permissions",
                     "--verbose",
                     "--output-format", "stream-json")
    }

    Write-Log "Running: claude $($runArgs -join ' ')" DarkGray

    & $CLAUDE_BIN @runArgs | ForEach-Object {
        Write-Host $_
        if (-not $rateLimitHit -and (Is-RateLimit $_)) {
            $rateLimitHit = $true
            Write-Log "Rate limit detected." Yellow
            $parsed = Parse-ResetTimeUnix $_
            if (-not $parsed) { $parsed = Parse-ResetTime $_ }
            if ($parsed) {
                $resetTime = $parsed
                Write-Log "Reset time parsed: $($resetTime.ToString('HH:mm:ss'))" Yellow
            }
        }
    }

    $exitCode = $LASTEXITCODE

    # Give claude 500 ms to flush its JSONL session file, then read the UUID.
    Start-Sleep -Milliseconds 500
    $currentSession = Get-MostRecentSession
    if ($currentSession -and $currentSession -ne $prevSession) {
        $sessionUuid = $currentSession
        Write-Log "New session UUID: $sessionUuid" DarkGray
    }

    if (-not $rateLimitHit) {
        Write-Log "Claude exited cleanly (exit code $exitCode). Done." Green
        exit $exitCode
    }

    # Calculate how long to wait.
    $now = Get-Date
    if ($resetTime) {
        $waitSecs = [int]($resetTime - $now).TotalSeconds + $BUFFER_SECS
        if ($waitSecs -lt 0) { $waitSecs = $BUFFER_SECS }
        # Write reset time to file so Cowork scheduled task can reschedule itself
        $resetIso = $resetTime.AddSeconds($BUFFER_SECS).ToString("o")
        Set-Content -Path "C:\Users\kewjr\BattureBot\logs\reset_time.txt" -Value $resetIso
        Write-Log "Reset time written to reset_time.txt: $resetIso" Yellow
    } else {
        $waitSecs = 18060   # 5 h 01 m -- typical session window fallback
        Write-Log "Could not parse reset time -- defaulting to 5h01m wait" Yellow
        # Write fallback reset time so Cowork task knows roughly when to retry
        $fallbackIso = (Get-Date).AddSeconds($waitSecs).ToString("o")
        Set-Content -Path "C:\Users\kewjr\BattureBot\logs\reset_time.txt" -Value $fallbackIso
        Write-Log "Fallback reset time written to reset_time.txt: $fallbackIso" Yellow
    }

    $eta = ($now.AddSeconds($waitSecs)).ToString("HH:mm:ss")
    Write-Log "Waiting $([int]($waitSecs/60))m $($waitSecs % 60)s until $eta..." Yellow

    $remaining = $waitSecs
    while ($remaining -gt 0) {
        $sleep     = [Math]::Min(300, $remaining)
        Start-Sleep -Seconds $sleep
        $remaining -= $sleep
        if ($remaining -gt 0) {
            Write-Log "$([int]($remaining/60))m remaining..." DarkYellow
        }
    }

    Write-Log "Resuming now..." Cyan
}

Write-Log "Max retries ($MAX_RETRIES) reached. Exiting." Red
exit 1
