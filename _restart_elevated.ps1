$out = 'C:\Users\kewjr\BattureBot\_restart_result.txt'
$lines = @()
# 1. Kill stale PID 55200
try {
    Stop-Process -Id 55200 -Force -ErrorAction Stop
    Start-Sleep -Seconds 2
    if (Get-Process -Id 55200 -ErrorAction SilentlyContinue) { $lines += 'KILL: STILL ALIVE' }
    else { $lines += 'KILL: 55200 gone' }
} catch {
    if (Get-Process -Id 55200 -ErrorAction SilentlyContinue) { $lines += "KILL: ERROR $($_.Exception.Message)" }
    else { $lines += 'KILL: 55200 already gone' }
}
# 2. Remove HALT file if present
if (Test-Path 'C:\Users\kewjr\BattureBot\data\HALT') {
    Remove-Item 'C:\Users\kewjr\BattureBot\data\HALT' -Force
    $lines += 'HALT: removed'
} else {
    $lines += 'HALT: not present'
}
# 3. Start the service
& 'C:\Users\kewjr\BattureBot\tools\nssm.exe' start BattureBot-Main 2>&1 | Out-Null
Start-Sleep -Seconds 3
$status = & 'C:\Users\kewjr\BattureBot\tools\nssm.exe' status BattureBot-Main 2>&1
$lines += "SERVICE_STATUS: $(( $status -join '' ).Trim())"
# 4. Record python PIDs now running
$pids = (Get-Process python -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id) -join ','
$lines += "PYTHON_PIDS: $pids"
$lines | Set-Content -Path $out -Encoding utf8
