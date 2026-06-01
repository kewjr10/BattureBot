# restart_agents.ps1
# Restarts all 6 kaizen agents (swing, hold, moonshot, wheel, edgar, macro),
# staggered by 3 minutes each to prevent simultaneous rate-limit collisions.
#
# Usage:
#   .\restart_agents.ps1
#
# Does NOT restart coordinator (manages its own lifecycle).

$RUNNER    = "C:\Users\kewjr\BattureBot\agent_runner.ps1"
$LOG_DIR   = "C:\Users\kewjr\BattureBot\logs"
$LOG_FILE  = "$LOG_DIR\restart_agents.log"
$STAGGER   = 180   # seconds between each agent start

$null = New-Item -ItemType Directory -Force -Path $LOG_DIR

$agents = @("swing", "hold", "moonshot", "wheel", "edgar", "macro")

foreach ($agent in $agents) {
    $ts  = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    $msg = "[$ts] Starting $agent at $(Get-Date -Format 'HH:mm:ss')..."

    Write-Host $msg -ForegroundColor Cyan
    Add-Content -Path $LOG_FILE -Value $msg

    Start-Process -FilePath "powershell.exe" `
        -ArgumentList "-NoProfile", "-File", $RUNNER, "-AgentName", $agent `
        -WindowStyle Normal

    if ($agent -ne $agents[-1]) {
        Write-Host "  Sleeping $STAGGER s before next agent..." -ForegroundColor DarkGray
        Start-Sleep -Seconds $STAGGER
    }
}

$done = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] All 6 agents launched."
Write-Host $done -ForegroundColor Green
Add-Content -Path $LOG_FILE -Value $done
