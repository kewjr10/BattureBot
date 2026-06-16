# BattureBot — Raspberry Pi 400 Migration Guide

**Status:** PLANNING — documentation only, no code changes.
**Date:** 2026-06-15
**Target hardware:** Raspberry Pi 400 (4 GB RAM, ARM Cortex-A72 quad-core, 1.8 GHz)
**Target OS:** Raspberry Pi OS Lite 64-bit (Bullseye / Bookworm)
**Goal:** Run BattureBot 24/7 on the Pi, feed the Rainmeter widget on the Windows PC via SMB network share.

---

## 1. Pi OS setup (headless)

### 1.1 Flash the image

Use the **Raspberry Pi Imager** (runs on Windows) to write **Raspberry Pi OS Lite (64-bit)** to a microSD card (32 GB+ recommended, A2 speed class).

In the Imager's "OS Customisation" (gear icon) before flashing:

| Setting | Value |
|---------|-------|
| Hostname | `batturepi` |
| Enable SSH | Yes — password authentication |
| Username | `batturebot` |
| Password | (choose a strong password) |
| Locale / timezone | `America/Chicago` (**important:** the bot's schedule logic assumes the host clock's timezone — set to US/Central or US/Eastern to match your trading hours) |
| Wi-Fi | enter SSID + password if not using Ethernet |

### 1.2 First boot

1. Insert the SD card into the Pi 400, plug in Ethernet (preferred) or rely on Wi-Fi configured above, power on.
2. From the Windows PC, find the Pi on the network:
   ```
   ping batturepi.local
   ```
   If mDNS doesn't resolve, check your router's DHCP lease list for the Pi's IP.
3. SSH in:
   ```
   ssh batturebot@batturepi.local
   ```

### 1.3 System update

```bash
sudo apt update && sudo apt full-upgrade -y
sudo apt install -y git python3-pip python3-venv build-essential \
    libffi-dev libssl-dev cifs-utils smbclient
```

### 1.4 Set timezone (verify)

```bash
sudo timedatectl set-timezone America/Chicago
# Or for Eastern:
# sudo timedatectl set-timezone America/New_York
timedatectl   # confirm
```

The bot's `schedule` library uses the host clock naively (see memory: `autoexit_tz_skew_eod_jobs.md`). The Pi's timezone **must** match the timezone the bot code expects for market-hours logic. If you use Eastern, the auto-exit and EOD jobs align naturally with NYSE hours.

---

## 2. Network setup — static IP

A static IP ensures the Windows PC can always find the Pi for the SMB share.

### Option A: Router DHCP reservation (recommended)

Assign a fixed IP to the Pi's MAC address in your router's admin panel. No Pi-side config needed.

### Option B: Static IP on the Pi

Edit `/etc/dhcpcd.conf` (Bullseye) or create a NetworkManager profile (Bookworm):

**Bullseye (dhcpcd):**
```bash
sudo nano /etc/dhcpcd.conf
```
Append:
```
interface eth0
static ip_address=192.168.1.50/24
static routers=192.168.1.1
static domain_name_servers=192.168.1.1 8.8.8.8
```

**Bookworm (NetworkManager):**
```bash
sudo nmcli con mod "Wired connection 1" \
    ipv4.method manual \
    ipv4.addresses 192.168.1.50/24 \
    ipv4.gateway 192.168.1.1 \
    ipv4.dns "192.168.1.1 8.8.8.8"
sudo nmcli con up "Wired connection 1"
```

Reboot and verify: `ip addr show eth0`.

---

## 3. Python environment

### 3.1 Install Python 3.11+

Raspberry Pi OS Bookworm ships Python 3.11. Bullseye ships 3.9 — if on Bullseye, build from source or use `deadsnakes`-equivalent:

```bash
python3 --version
# If < 3.11, install from source:
# sudo apt install -y libsqlite3-dev zlib1g-dev libbz2-dev libreadline-dev \
#     libncurses5-dev libgdbm-dev libnss3-dev liblzma-dev tk-dev
# wget https://www.python.org/ftp/python/3.11.9/Python-3.11.9.tgz
# tar xf Python-3.11.9.tgz && cd Python-3.11.9
# ./configure --enable-optimizations && make -j4 && sudo make altinstall
```

### 3.2 Create virtualenv

```bash
mkdir -p ~/batturebot
cd ~/batturebot
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip setuptools wheel
```

### 3.3 Install dependencies

```bash
pip install -r requirements.txt
```

### 3.4 ARM compatibility notes

| Package | ARM64 status | Notes |
|---------|-------------|-------|
| `numpy==2.2.6` | **OK** — pre-built ARM64 wheel on PyPI | |
| `pandas==2.3.3` | **OK** — pre-built ARM64 wheel | |
| `requests==2.33.1` | **OK** — pure Python | |
| `anthropic==0.105.2` | **OK** — pure Python + httpx | |
| `alpaca-py==0.43.4` | **OK** — pure Python (pydantic/httpx) | |
| `oandapyV20==0.7.2` | **OK** — pure Python | |
| `yfinance==1.4.1` | **OK** — pure Python | |
| `schedule==1.2.2` | **OK** — pure Python | |
| `keyring==23.5.0` | **Needs backend** — see §5 below | |
| `psutil==7.2.2` | **OK** — builds C extension, ARM64 wheel available | |
| `pytest==9.0.3` | **OK** — pure Python | |

**No TA-Lib dependency** — BattureBot does not use `TA-Lib` (confirmed: not in `requirements.txt`). The codebase computes EMA/MACD/RSI/ADX with numpy/pandas directly, so the notoriously painful TA-Lib ARM cross-compile is not needed.

**Potential build-from-source packages:** If any pip install fails with "no matching distribution," install the build tools (`build-essential`, `libffi-dev`, `libssl-dev`) and retry — pip will fall back to building from the sdist. On the Pi 400's Cortex-A72, a source build of `numpy` takes ~15 minutes.

---

## 4. Code transfer

### Option A: Git clone (recommended)

```bash
cd ~
git clone <your-repo-url> batturebot
cd batturebot
```

If the repo is private, set up an SSH key or use a personal access token:

```bash
ssh-keygen -t ed25519 -C "batturepi"
cat ~/.ssh/id_ed25519.pub
# Add this key to GitHub → Settings → SSH keys
```

### Option B: Rsync from Windows

From the Windows PC (in PowerShell, using the WSL `rsync` or a Windows rsync binary):

```powershell
rsync -avz --exclude '.venv' --exclude '__pycache__' --exclude 'data/*.csv' `
    C:\Users\kewjr\BattureBot\ batturebot@batturepi.local:~/batturebot/
```

Or from the Pi, pulling from Windows via SSH:

```bash
rsync -avz --exclude '.venv' --exclude '__pycache__' \
    batturebot@192.168.1.XX:/c/Users/kewjr/BattureBot/ ~/batturebot/
```

**Data files:** The `data/` directory contains Stooq CSVs (~hundreds of MB). For initial setup, transfer them. For ongoing sync, `git pull` handles code; data updates can be a cron rsync job.

---

## 5. Configuration — secrets and environment variables

### 5.1 The config.py problem

`config.py` contains hardcoded API keys (Alpaca, Schwab, OANDA). On Windows, some credentials also use `keyring` (Windows Credential Manager backend).

**On Linux, `keyring` defaults to the SecretService backend (GNOME Keyring / KDE Wallet).** On a headless Pi with no desktop environment, this fails. Options:

#### Option A: `keyring` with `keyrings.alt` file backend (simple)

```bash
pip install keyrings.alt
```

Create `~/.config/python_keyring/keyringrc.cfg`:
```ini
[backend]
default-keyring=keyrings.alt.file.PlaintextKeyring
```

Then set credentials:
```python
import keyring
keyring.set_password("alpaca", "api_key", "PKYMO6...")
keyring.set_password("alpaca", "secret_key", "...")
# etc.
```

**Warning:** `PlaintextKeyring` stores secrets in `~/.local/share/python_keyring/keyring_pass.cfg` as plain text. Acceptable for a private home-network Pi; not for a cloud server (see `docs/droplet_architecture.md` for the cloud approach).

#### Option B: Environment variables (preferred for portability)

Modify `config.py` reads to prefer `os.environ` with a fallback to the hardcoded values:

```python
import os
ALPACA_API_KEY = os.environ.get("ALPACA_API_KEY", "PKYMO6...")
```

Then set variables in the systemd service file (§6) or in a `.env` file:

```bash
# ~/batturebot/.env  (chmod 600)
ALPACA_API_KEY=<REDACTED — set real value on the target host only>
ALPACA_SECRET_KEY=...
SCHWAB_CLIENT_ID=...
SCHWAB_CLIENT_SECRET=...
OANDA_ACCESS_TOKEN=...
ANTHROPIC_API_KEY=...
```

**Note:** This requires a one-time code change to `config.py` to read from `os.environ`. That change is out of scope for this document (no live code changes) but is the recommended approach.

### 5.2 OANDA practice vs live

Per memory (`forex_layer_nontrading.md`): the OANDA account is `101-001-22818763-001`, a practice account. The access token and endpoint (`api-fxpractice.oanda.com`) must match. Verify the token works from the Pi:

```bash
curl -s -H "Authorization: Bearer $OANDA_ACCESS_TOKEN" \
    "https://api-fxpractice.oanda.com/v3/accounts/$OANDA_ACCOUNT_ID/summary" | python3 -m json.tool
```

### 5.3 Anthropic API key

The `trade_decider.py` calls Claude (Sonnet/Opus). Ensure `ANTHROPIC_API_KEY` is set. This is a pure HTTP call — no platform dependency.

---

## 6. systemd service setup (replaces NSSM)

### 6.1 Main bot service

Create `/etc/systemd/system/batturebot-main.service`:

```ini
[Unit]
Description=BattureBot Main Trading Bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=batturebot
Group=batturebot
WorkingDirectory=/home/batturebot/batturebot
ExecStart=/home/batturebot/batturebot/.venv/bin/python swing_trading_bot_v2.py

# Restart policy — mirrors NSSM: restart on non-zero exit, stop on clean exit(0)
Restart=on-failure
RestartSec=10

# Poison pill compatibility: bot calls sys.exit(1) → systemd restarts
# Clean shutdown: bot calls sys.exit(0) → systemd stops (no restart)
SuccessExitStatus=0

# Environment — load secrets from file
EnvironmentFile=/home/batturebot/batturebot/.env

# Logging to journald (replaces logs/service_main.log)
StandardOutput=journal
StandardError=journal
SyslogIdentifier=batturebot-main

# Hardening
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=/home/batturebot/batturebot/data /home/batturebot/batturebot/logs /home/batturebot/batturebot/agents
ReadWritePaths=/mnt/batturebot-smb

[Install]
WantedBy=multi-user.target
```

### 6.2 Enable and start

```bash
sudo systemctl daemon-reload
sudo systemctl enable batturebot-main.service
sudo systemctl start batturebot-main.service
sudo systemctl status batturebot-main.service
```

### 6.3 View logs

```bash
# Live tail (replaces nssm log tailing)
journalctl -u batturebot-main -f

# Last 100 lines
journalctl -u batturebot-main -n 100 --no-pager
```

### 6.4 Restart/stop

```bash
sudo systemctl restart batturebot-main.service
sudo systemctl stop batturebot-main.service
```

### 6.5 Poison pill compatibility

The existing `poison_pill.py` writes `.restart_requested` and the bot calls `sys.exit(1)`. Under systemd with `Restart=on-failure`, a non-zero exit triggers an automatic restart — identical behavior to the NSSM `AppExit Default Restart` policy. **No code change needed.**

The `restart_bot.py` script's `schtasks` path will fail on Linux (no `schtasks` binary), but it already has the poison-pill fallback for exactly this case — it catches `FileNotFoundError` from `schtasks` and writes the trigger file instead. **No code change needed.**

### 6.6 Widget daemon service (optional)

If you want the widget daemon running as a separate service:

```ini
[Unit]
Description=BattureBot Widget Daemon
After=batturebot-main.service

[Service]
Type=simple
User=batturebot
WorkingDirectory=/home/batturebot/batturebot/dashboard
ExecStart=/home/batturebot/batturebot/.venv/bin/python widget_daemon.py
Restart=on-failure
RestartSec=10
EnvironmentFile=/home/batturebot/batturebot/.env
StandardOutput=journal
StandardError=journal
SyslogIdentifier=batturebot-widget

[Install]
WantedBy=multi-user.target
```

### 6.7 Forex bot service (optional)

```ini
[Unit]
Description=BattureBot Forex Layer
After=network-online.target

[Service]
Type=simple
User=batturebot
WorkingDirectory=/home/batturebot/batturebot
ExecStart=/home/batturebot/batturebot/.venv/bin/python forex_bot.py
Restart=on-failure
RestartSec=10
EnvironmentFile=/home/batturebot/batturebot/.env
StandardOutput=journal
StandardError=journal
SyslogIdentifier=batturebot-forex

[Install]
WantedBy=multi-user.target
```

---

## 7. Rainmeter widget feed via SMB

The Rainmeter skin on the Windows PC reads `BattureData.inc` from:
```
C:\Users\kewjr\OneDrive\Documents\Rainmeter\Skins\BattureBot\BattureData.inc
```

The bot on the Pi needs to write to this path. Strategy: mount a Windows SMB share on the Pi and configure the bot to write there.

### 7.1 Create a shared folder on Windows

1. On the Windows PC, create a folder (or share an existing one):
   ```
   C:\BattureShare
   ```
2. Right-click → Properties → Sharing → Share with **batturebot** user (or your Windows user), grant Read/Write.
3. Note the share path: `\\PCNAME\BattureShare` (or `\\192.168.1.XX\BattureShare`).

### 7.2 Mount the SMB share on the Pi

```bash
# Create mount point
sudo mkdir -p /mnt/batturebot-smb

# Create credentials file (so password isn't in fstab)
sudo nano /etc/smbcredentials
```

Contents of `/etc/smbcredentials`:
```
username=kewjr
password=YOUR_WINDOWS_PASSWORD
```

```bash
sudo chmod 600 /etc/smbcredentials
```

Add to `/etc/fstab` for auto-mount:
```
//192.168.1.XX/BattureShare /mnt/batturebot-smb cifs credentials=/etc/smbcredentials,uid=batturebot,gid=batturebot,iocharset=utf8,vers=3.0,nofail 0 0
```

Mount now:
```bash
sudo mount -a
ls /mnt/batturebot-smb   # should see the share contents
```

### 7.3 Symlink or configure the widget data path

**Option A: Symlink on Windows (simpler)**

On the Windows PC, create a symlink (run as admin):
```cmd
mklink "C:\Users\kewjr\OneDrive\Documents\Rainmeter\Skins\BattureBot\BattureData.inc" "C:\BattureShare\BattureData.inc"
```

Then configure the bot on the Pi to write `BattureData.inc` to `/mnt/batturebot-smb/BattureData.inc`.

**Option B: Configure the bot's output path**

The `batture_data_writer.py` already has a Linux fallback (line 64-69): when `sys.platform != "win32"` or the Rainmeter Skins directory doesn't exist, it writes to `BattureData.inc` in the repo root. To redirect to the SMB mount:

Set an environment variable in `.env`:
```
BATTUREDATA_INC_PATH=/mnt/batturebot-smb/BattureData.inc
```

Then add to `batture_data_writer.py` (one-time code change, deferred):
```python
_OUT_INC = os.environ.get("BATTUREDATA_INC_PATH", _fallback_path)
```

Until that code change ships, you can use a symlink on the Pi side:
```bash
ln -sf /mnt/batturebot-smb/BattureData.inc ~/batturebot/BattureData.inc
```

### 7.4 `fetch_dashboard_data.py` adaptation

`fetch_dashboard_data.py` currently checks Windows service status via subprocess calls to `nssm`/`sc.exe` for the "Bot Status" widget field. On the Pi, this should use `systemctl is-active batturebot-main`. This is a code change (deferred) — until then, the bot status field will show "UNKNOWN" on the widget, but all other data (equity, positions, P&L, signals) works.

### 7.5 OneDrive caveat

The current Windows setup writes `BattureData.inc` into the OneDrive-synced Rainmeter Skins folder. OneDrive file-locking can interfere with atomic writes (documented in `batture_data_writer.py` line 18-19). With the SMB approach, the Pi writes to a local share that Rainmeter reads directly — **bypassing OneDrive entirely**, which is actually an improvement.

---

## 8. Verification checklist

Run through each item after setup is complete:

### 8.1 System health

- [ ] `ssh batturebot@batturepi.local` connects
- [ ] `timedatectl` shows correct timezone
- [ ] `python3 --version` shows 3.11+
- [ ] `source ~/batturebot/.venv/bin/activate && python -c "import numpy, pandas, alpaca; print('OK')"` passes

### 8.2 Bot starts and connects to Alpaca

- [ ] `sudo systemctl start batturebot-main`
- [ ] `journalctl -u batturebot-main -f` shows startup log (no import errors, no crash)
- [ ] Log shows successful Alpaca connection (account equity read)
- [ ] Log shows scan cycle running (timestamps advancing every 5 min)

### 8.3 Broker connectivity

- [ ] Alpaca paper: bot reads account equity and positions
- [ ] OANDA practice: forex layer connects (if forex service enabled)
- [ ] Anthropic API: `trade_decider.py` can call Claude (check for auth errors in log)

### 8.4 Widget feed

- [ ] `/mnt/batturebot-smb` is mounted and writable: `touch /mnt/batturebot-smb/test && rm /mnt/batturebot-smb/test`
- [ ] `BattureData.inc` appears on the SMB share within one scan cycle
- [ ] Rainmeter widget on Windows PC refreshes and shows current data
- [ ] `LastUpdate` timestamp in the widget is < 10 minutes old

### 8.5 Persistence

- [ ] Reboot the Pi: `sudo reboot`
- [ ] After reboot: `sudo systemctl status batturebot-main` shows active/running
- [ ] SMB share auto-mounted: `ls /mnt/batturebot-smb`
- [ ] Widget continues updating after reboot

### 8.6 Poison pill restart

- [ ] From Pi: `python -c "from poison_pill import request_restart; request_restart()"`
- [ ] `journalctl -u batturebot-main` shows exit + restart within 30 s

### 8.7 Run test suite

```bash
cd ~/batturebot
source .venv/bin/activate
pytest tests/ -x -q
```

Note: Some tests may fail on ARM/Linux due to Windows-specific paths or service checks. These are non-critical for live trading but should be documented.

---

## 9. Rollback plan — switch back to Windows

If the Pi fails (hardware, network, SD card corruption), switch back to the Windows PC:

### 9.1 Immediate (< 5 minutes)

1. On the Windows PC, start the BattureBot service:
   ```
   schtasks /run /tn "batture-service-start"
   ```
   Or run `python restart_bot.py` from `C:\Users\kewjr\BattureBot`.

2. The Windows bot picks up from where it left off — it reads positions from Alpaca on startup.

3. The Rainmeter widget switches back to reading the local `BattureData.inc` (remove the symlink if you created one in §7.3, or just let the Windows bot overwrite it).

### 9.2 Prevent double-running

**Critical:** Never run both the Pi bot and the Windows bot simultaneously. They share the same Alpaca account and will place duplicate orders.

Before starting the Windows bot:
```bash
# On the Pi — stop the service
sudo systemctl stop batturebot-main
sudo systemctl disable batturebot-main
```

Before starting the Pi bot:
```powershell
# On Windows — stop the service
nssm stop BattureBot-Main
# Or just confirm it's not running:
nssm status BattureBot-Main
```

### 9.3 SD card failure recovery

The Pi 400's microSD is the single point of failure. Mitigations:

1. **Regular SD card backups:** Use `rpi-clone` or `dd` to clone the SD card monthly.
2. **Code is in git:** `git clone` gets the bot back on a fresh SD card in minutes.
3. **Data is expendable short-term:** `data/trade_log.jsonl` and `data/equity_log.csv` can be rebuilt from broker history. For safety, add a cron job to rsync `data/` to the Windows PC nightly:
   ```
   0 2 * * * rsync -az ~/batturebot/data/ batturebot@192.168.1.XX:/c/Users/kewjr/BattureBot/data_backup_pi/
   ```

### 9.4 Keep Windows ready

Leave the Windows BattureBot installation intact (code + venv + NSSM service configured but stopped). This is your hot standby. A rollback is just "stop Pi service, start Windows service."

---

## Appendix A — Performance expectations on Pi 400

| Metric | Windows PC (current) | Pi 400 (expected) |
|--------|---------------------|-------------------|
| CPU | Multi-core x86 | 4-core ARM A72 @ 1.8 GHz |
| RAM | 16+ GB | 4 GB |
| Scan cycle | ~5 min | ~5-8 min (API-bound, not CPU-bound) |
| Backtest (walk-forward) | ~2-5 min | ~10-20 min (CPU-intensive numpy) |
| Storage I/O | SSD | microSD (slow writes) |

The bot is **API-bound** (HTTP calls to Alpaca, OANDA, Anthropic), not CPU-bound during normal operation. The Pi 400 handles this workload comfortably. Only backtesting (numpy-heavy) will be noticeably slower — run backtests during off-hours or on the Windows PC.

**RAM:** BattureBot typically uses 200-400 MB. The Pi 400's 4 GB is sufficient with headroom for the OS and other services.

## Appendix B — Windows-specific code that needs Linux adaptation

These are code paths that reference Windows-only constructs. They don't block the migration (the bot runs), but they degrade gracefully or need future patches:

| File | Windows dependency | Linux behavior |
|------|-------------------|----------------|
| `batture_data_writer.py` | Hardcoded `C:\Users\kewjr\OneDrive\...` Rainmeter path | Falls back to repo-root `BattureData.inc` — works with symlink (§7.3) |
| `fetch_dashboard_data.py` | `nssm status` / `sc.exe query` for bot status | Returns "UNKNOWN" — non-critical display field |
| `restart_bot.py` | `schtasks /run /tn batture-service-start` | Catches `FileNotFoundError`, falls back to poison pill — **works as-is** |
| `bot_watchdog.py` | `nssm.exe` paths, `sc.exe` fallback | Unused on Pi — systemd handles restarts natively |
| `setup_agent_schedule.ps1` | PowerShell scheduled tasks | Replace with cron jobs or systemd timers |
| `tools/batture-service-start.xml` | Windows Task Scheduler XML | Not applicable on Pi |
| `config.py` | `keyring` (Windows Credential Manager) | Needs `keyrings.alt` or env-var approach (§5) |
