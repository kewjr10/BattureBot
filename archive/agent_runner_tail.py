tail = '''
function Parse-ResetTimeUnix([string]$line) {
    if ($line -match '"resetsAt"\\s*:\\s*(\\d+)') {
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

$attempt     = 0
$sessionUuid = $null

while ($attempt -lt $MAX_RETRIES) {
    $attempt++
    Write-Log "=== Attempt $attempt of $MAX_RETRIES ===" Cyan

    $rateLimitHit = $false
    $resetTime    = $null
    $prevSession  = Get-MostRecentSession

    if ($attempt -eq 1 -or -not $sessionUuid) {
        $runArgs = @("-p", $InitialPrompt,
                     "--dangerously-skip-permissions",
                     "--verbose",
                     "--output-format", "stream-json")
    } else {
        $resumePrompt = "Continue from where you left off. Check C:\\Users\\kewjr\\BattureBot\\agents\\agent_${AgentName}_queue.md for any new tasks."
        $runArgs = @("--resume", $sessionUuid,
                     "-p", $resumePrompt,
                     "--dangerously-skip-permissions",
                     "--verbose",
                     "--output-format", "stream-json")
    }

    Write-Log "Running: claude $($runArgs[0..2] -join ' ') ..." DarkGray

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

    Start-Sleep -Milliseconds 500
    $currentSession = Get-MostRecentSession
    if ($currentSession -and $currentSession -ne $prevSession) {
        $sessionUuid = $currentSession
        Write-Log "New session UUID: $sessionUuid" DarkGray
    }

    if (-not $rateLimitHit) {
        Write-Log "Agent $AgentName exited cleanly (exit code $exitCode). Done." Green
        exit $exitCode
    }

    $now = Get-Date
    if ($resetTime) {
        $waitSecs  = [int]($resetTime - $now).TotalSeconds + $BUFFER_SECS
        if ($waitSecs -lt 0) { $waitSecs = $BUFFER_SECS }
        $resetIso  = $resetTime.AddSeconds($BUFFER_SECS).ToString("o")
        Set-Content -Path "C:\\Users\\kewjr\\BattureBot\\logs\\reset_time.txt" -Value $resetIso
        Write-Log "Reset time written: $resetIso" Yellow
    } else {
        $waitSecs    = 18060
        $fallbackIso = (Get-Date).AddSeconds($waitSecs).ToString("o")
        Set-Content -Path "C:\\Users\\kewjr\\BattureBot\\logs\\reset_time.txt" -Value $fallbackIso
        Write-Log "No reset time parsed -- defaulting to 5h01m wait." Yellow
    }

    $eta = ($now.AddSeconds($waitSecs)).ToString("HH:mm:ss")
    Write-Log "Waiting $([int]($waitSecs/60))m $($waitSecs % 60)s until $eta..." Yellow

    $remaining = $waitSecs
    while ($remaining -gt 0) {
        $sleep     = [Math]::Min(300, $remaining)
        Start-Sleep -Seconds $sleep
        $remaining -= $sleep
        if ($remaining -gt 0) { Write-Log "$([int]($remaining/60))m remaining..." DarkYellow }
    }

    Write-Log "Resuming agent $AgentName now..." Cyan
}

Write-Log "Max retries ($MAX_RETRIES) reached. Exiting." Red
exit 1
'''

with open('/sessions/vigilant-magical-bell/mnt/BattureBot/agent_runner.ps1', 'r', encoding='utf-8') as f:
    content = f.read()

# Find where it was truncated - look for Parse-ResetTimeUnix
truncate_marker = 'function Parse-ResetTimeUnix'
idx = content.find(truncate_marker)
if idx >= 0:
    content = content[:idx] + tail.lstrip('\n')
    with open('/sessions/vigilant-magical-bell/mnt/BattureBot/agent_runner.ps1', 'w', encoding='utf-8') as f:
        f.write(content)
    print(f"Fixed. Total length: {len(content)} chars")
else:
    print("Marker not found, content may be more truncated")
    print(f"Current length: {len(content)}")
    print("Last 200 chars:", repr(content[-200:]))
