# BattureBot Dashboard Launcher
# Run from the BattureBot/ root directory, or double-click from anywhere.
# Starts widget_server.py in background, then opens the HTML in default browser.

$ErrorActionPreference = "Stop"

# ── Resolve paths ─────────────────────────────────────────────────────────────
$Root       = Split-Path -Parent $PSScriptRoot   # BattureBot/ root
$Dashboard  = Join-Path $Root "dashboard"
$ServerPy   = Join-Path $Dashboard "widget_server.py"
$HtmlFile   = Join-Path $Dashboard "batture_widget.html"
$Port       = 7731

# ── Sanity checks ─────────────────────────────────────────────────────────────
if (-not (Test-Path $ServerPy)) {
    Write-Error "widget_server.py not found at: $ServerPy"
    exit 1
}
if (-not (Test-Path $HtmlFile)) {
    Write-Error "batture_widget.html not found at: $HtmlFile"
    exit 1
}

# ── Find python ───────────────────────────────────────────────────────────────
$Python = $null
foreach ($candidate in @("python", "python3", "py")) {
    try {
        $ver = & $candidate --version 2>&1
        if ($ver -match "Python 3") { $Python = $candidate; break }
    } catch {}
}
if (-not $Python) {
    Write-Error "Python 3 not found. Install Python and ensure it is on PATH."
    exit 1
}

# ── Kill any previous server on the same port ─────────────────────────────────
$existing = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($existing) {
    Write-Host "[launcher] Killing existing process on port $Port..."
    $existing | ForEach-Object {
        Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Milliseconds 500
}

# ── Launch server in background ───────────────────────────────────────────────
Write-Host "[launcher] Starting widget_server.py from $Root ..."
$serverArgs = @("-u", $ServerPy)
$proc = Start-Process -FilePath $Python `
    -ArgumentList $serverArgs `
    -WorkingDirectory $Root `
    -WindowStyle Hidden `
    -PassThru

Write-Host "[launcher] Server PID: $($proc.Id)"

# ── Wait for server to be ready (up to 6s) ────────────────────────────────────
$ready = $false
for ($i = 0; $i -lt 12; $i++) {
    Start-Sleep -Milliseconds 500
    try {
        $resp = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 2 -UseBasicParsing -ErrorAction Stop
        if ($resp.StatusCode -eq 200) { $ready = $true; break }
    } catch {}
}

if (-not $ready) {
    Write-Warning "[launcher] Server did not respond in time. Opening browser anyway — try refreshing in a moment."
}

# ── Open HTML in default browser ──────────────────────────────────────────────
Write-Host "[launcher] Opening $HtmlFile ..."
Start-Process $HtmlFile

Write-Host "[launcher] Done. Server running on http://127.0.0.1:$Port"
Write-Host "[launcher] Close this window or press Ctrl+C to stop the server."

# Keep window open so the server (child process) stays visible
try {
    $proc.WaitForExit()
} catch {
    # If user closes window, server stays running as a background process
}
