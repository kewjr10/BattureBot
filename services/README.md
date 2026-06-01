# BattureBot Windows Services

Runs `swing_trading_bot_v2.py` and `overnight_agent.py` as proper Windows Services
via NSSM — no open terminal windows, auto-start on boot, restart on crash.

## What gets installed

| Service | Script | Behavior |
|---|---|---|
| `BattureBot-Main` | `swing_trading_bot_v2.py` | Restarts on crash only. On clean exit (code 0 = normal market-close shutdown), NSSM does **not** restart. |
| `BattureBot-Overnight` | `overnight_agent.py` | Always restarts. This is a 24/7 daemon that manages its own market/off-peak schedule internally. |

## Prerequisites

### 1. Install NSSM

Download from **https://nssm.cc/download**

1. Extract the ZIP.
2. Copy `nssm\win64\nssm.exe` to a permanent location, e.g. `C:\nssm\nssm.exe`.
3. Optionally add `C:\nssm` to your system PATH so `nssm` works from any terminal.

NSSM does not require any installer — it's a single `.exe`.

### 2. Verify Python is on PATH

```powershell
python --version
```

If not found, the install script will fall back to
`C:\Users\kewjr\AppData\Local\Programs\Python\Python313\python.exe`.

## Install

Open PowerShell **as Administrator** and run:

```powershell
cd C:\Users\kewjr\BattureBot\services
.\install_services.ps1
```

The script will:
- Verify NSSM is available (prints download URL if not)
- Register both services with auto-start
- Configure stdout + stderr logging to `logs\service_*.log`
- Enable NSSM log rotation at 50 MB
- Start both services immediately

### Service account (important)

By default the services install under **LocalSystem**, which does not have access to
your user keyring or `%APPDATA%` credentials. If the bot fails to authenticate to Alpaca
or Schwab, change the service logon account:

1. Open `services.msc`
2. Right-click `BattureBot-Main` → Properties → Log On
3. Select "This account" and enter your Windows username + password
4. Repeat for `BattureBot-Overnight`
5. Restart both services

Alternatively, uncomment the `ObjectName` lines in `install_services.ps1` and re-run.

### Task Scheduler conflict

If you previously registered `batture-trading-bot` via `register_tasks.ps1`, disable it
to avoid double-launching the trading bot at 9 AM:

```powershell
schtasks /Change /TN batture-trading-bot /Disable
```

The NSSM service takes over. The kaizen agents (swing, hold, moonshot, etc.) continue
to run via Task Scheduler — they are Claude Code sessions and are not affected.

## Check status

```powershell
.\status_services.ps1
```

Or use native PowerShell:

```powershell
Get-Service BattureBot*
```

## Start / Stop individual services

```powershell
# Start
nssm start BattureBot-Main
nssm start BattureBot-Overnight

# Stop
nssm stop BattureBot-Main
nssm stop BattureBot-Overnight

# Restart
nssm restart BattureBot-Overnight

# Edit configuration (GUI)
nssm edit BattureBot-Main
```

Or use the Services console (`services.msc`) for point-and-click control.

## Tail logs in real time

```powershell
Get-Content C:\Users\kewjr\BattureBot\logs\service_main.log      -Wait -Tail 30
Get-Content C:\Users\kewjr\BattureBot\logs\service_overnight.log  -Wait -Tail 30
```

## Log rotation

NSSM is configured to rotate each log file when it exceeds **50 MB**, keeping one
backup (`service_main.log.old`). For longer-term retention, set up a scheduled task
to archive or compress `logs\*.log` files periodically.

The `logs\` directory is git-ignored. The `.gitkeep` file only preserves the directory
in version control; actual log files are never committed.

## Uninstall

```powershell
cd C:\Users\kewjr\BattureBot\services
.\uninstall_services.ps1
```

This stops and removes both services. Re-enable Task Scheduler entries if you want to
revert to the previous setup:

```powershell
schtasks /Change /TN batture-trading-bot /Enable
```
