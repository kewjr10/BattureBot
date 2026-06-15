# BattureBot — DigitalOcean Droplet Architecture

**Status:** PLANNING — documentation only, no code changes.
**Date:** 2026-06-15
**Prerequisite:** Bot proven profitable on Alpaca paper (Pi or Windows), ready for live Schwab trading.
**Companion doc:** `schwab_migration_checklist.md` (broker migration), `pi400_migration.md` (Pi migration).

---

## 1. Why a droplet

The Pi 400 is a solid local runner, but live Schwab trading demands:

- **Uptime SLA** — a power outage or router reboot at home means missed exits / orphaned stops.
- **Low-latency API access** — a datacenter in NYC (DO `nyc1`/`nyc3`) puts the bot ~1 ms from Schwab/Alpaca servers vs. ~30 ms from a residential connection.
- **No single-point-of-failure hardware** — microSD card corruption on the Pi is a real risk for a 24/7 service; DO droplets run on redundant SSD storage.

The Pi stays as a **local dashboard feeder + fallback runner**. The droplet is the **production trading host**.

---

## 2. Recommended droplet spec

| Resource | Spec | Rationale |
|----------|------|-----------|
| **Plan** | Basic (Regular) | Shared vCPU is fine — bot is API-bound |
| **vCPUs** | 1 | Single-threaded scan loop, no parallelism needed |
| **RAM** | 2 GB | Bot uses ~300 MB; leaves room for OS + monitoring |
| **Disk** | 50 GB SSD | Code (~100 MB) + data CSVs (~500 MB) + logs + OS |
| **Region** | `nyc1` or `nyc3` | Closest to NYSE/Schwab/Alpaca infrastructure |
| **Image** | Ubuntu 22.04 LTS (x86_64) | LTS = security patches through 2027; systemd native |
| **Monthly cost** | **~$12/month** ($0.018/hr) | The "Regular 2 GB" tier as of 2026 |

**Scaling note:** If you later add heavier workloads (walk-forward backtests, multiple bot instances), step up to the $24/month 4 GB / 2 vCPU tier. The 2 GB tier handles the trading bot comfortably.

---

## 3. Initial droplet setup

### 3.1 Create the droplet

Via DO console or CLI (`doctl`):

```bash
doctl compute droplet create batturebot \
    --region nyc1 \
    --size s-1vcpu-2gb \
    --image ubuntu-22-04-x64 \
    --ssh-keys <your-ssh-key-fingerprint> \
    --enable-monitoring \
    --tag-names batturebot,trading
```

### 3.2 SSH in and harden

```bash
ssh root@<droplet-ip>

# Create service user (no sudo, no login shell for the service)
adduser --disabled-password --gecos "" batturebot
mkdir -p /home/batturebot/.ssh
cp ~/.ssh/authorized_keys /home/batturebot/.ssh/
chown -R batturebot:batturebot /home/batturebot/.ssh

# Firewall — SSH only (bot makes outbound HTTPS; no inbound ports needed)
ufw allow OpenSSH
ufw enable

# Disable root SSH login
sed -i 's/^PermitRootLogin yes/PermitRootLogin no/' /etc/ssh/sshd_config
systemctl restart sshd

# System updates
apt update && apt full-upgrade -y
apt install -y python3-pip python3-venv build-essential git \
    libffi-dev libssl-dev unattended-upgrades
```

### 3.3 Enable automatic security updates

```bash
dpkg-reconfigure -plow unattended-upgrades
# Select "Yes" to enable auto security updates
```

---

## 4. Python environment and code deployment

Same as the Pi setup:

```bash
su - batturebot
git clone <your-repo-url> ~/batturebot
cd ~/batturebot
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip setuptools wheel
pip install -r requirements.txt
```

All packages have x86_64 wheels — no ARM compilation issues.

---

## 5. Secrets management

### 5.1 Environment file (baseline)

Create `/home/batturebot/batturebot/.env` with restricted permissions:

```bash
touch /home/batturebot/batturebot/.env
chmod 600 /home/batturebot/batturebot/.env
chown batturebot:batturebot /home/batturebot/batturebot/.env
```

Contents:
```bash
# Alpaca (paper — kept for backtesting and fallback)
ALPACA_API_KEY=PKYMO6...
ALPACA_SECRET_KEY=...

# Schwab (live trading)
SCHWAB_CLIENT_ID=...
SCHWAB_CLIENT_SECRET=...
SCHWAB_ACCOUNT_ID=...

# OANDA (forex practice)
OANDA_ACCESS_TOKEN=...
OANDA_ACCOUNT_ID=101-001-22818763-001

# Anthropic (trade_decider Claude calls)
ANTHROPIC_API_KEY=...

# Bluesky (optional, signal source)
BLUESKY_HANDLE=...
BLUESKY_APP_PASSWORD=...
```

The systemd service file loads this via `EnvironmentFile=` (see §6).

### 5.2 DO Secrets (future upgrade)

DigitalOcean App Platform has a Secrets feature, but droplets don't natively integrate with it. For a single droplet, the `.env` file with `chmod 600` is the pragmatic choice.

For stronger isolation:
- **HashiCorp Vault** (self-hosted or HCP) — overkill for a single bot, but available.
- **DO Spaces + encrypted file** — store an encrypted `.env` in a private S3-compatible bucket, decrypt at boot. Marginal benefit over local `.env` with proper file permissions.

### 5.3 Never commit secrets

The `.env` file is in `.gitignore`. Double-check:

```bash
grep -q '\.env' .gitignore || echo '.env' >> .gitignore
```

---

## 6. systemd service setup

Identical to the Pi setup (see `pi400_migration.md` §6). The only differences are file paths and the absence of SMB mount paths:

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

# Restart on non-zero exit (poison pill = exit(1) → restart)
# Clean exit(0) → stop
Restart=on-failure
RestartSec=10

# Load secrets
EnvironmentFile=/home/batturebot/batturebot/.env

# Logging
StandardOutput=journal
StandardError=journal
SyslogIdentifier=batturebot-main

# Hardening
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=/home/batturebot/batturebot/data /home/batturebot/batturebot/logs /home/batturebot/batturebot/agents

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now batturebot-main.service
```

### 6.2 Forex bot service

Same pattern as Pi (see `pi400_migration.md` §6.7), using `/home/batturebot/batturebot` as the working directory.

---

## 7. Rainmeter widget feed — droplet to Pi/Windows

The droplet has no local network access to the Windows PC. Two architectures:

### Architecture A: Pi pulls from droplet via SSH/rsync (recommended)

```
[Droplet] writes BattureData.inc locally
    ↓ (rsync over SSH, every 5s)
[Pi 400] receives BattureData.inc
    ↓ (SMB share, per pi400_migration.md §7)
[Windows PC] Rainmeter reads BattureData.inc
```

**On the Pi**, set up a pull loop:

```bash
# /home/batturebot/pull_widget_data.sh
#!/bin/bash
while true; do
    rsync -az -e "ssh -o StrictHostKeyChecking=no" \
        batturebot@<droplet-ip>:/home/batturebot/batturebot/BattureData.inc \
        /mnt/batturebot-smb/BattureData.inc 2>/dev/null
    sleep 5
done
```

```bash
chmod +x /home/batturebot/pull_widget_data.sh
```

systemd service for the pull loop (`/etc/systemd/system/batturebot-widget-pull.service`):

```ini
[Unit]
Description=Pull BattureData.inc from droplet
After=network-online.target

[Service]
Type=simple
User=batturebot
ExecStart=/home/batturebot/pull_widget_data.sh
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

**SSH key setup:** Generate a key on the Pi, add the public key to the droplet's `~batturebot/.ssh/authorized_keys`.

**Latency:** rsync over SSH on a LAN-to-cloud link adds ~50-200 ms per pull. At a 5-second interval, the widget is at most ~5 seconds stale — acceptable for a dashboard.

### Architecture B: Droplet pushes to a lightweight HTTPS endpoint

```
[Droplet] POST BattureData.inc → HTTPS endpoint
    ↓
[Pi 400] runs a tiny HTTP server, receives POST, writes to SMB
    ↓
[Windows PC] Rainmeter reads BattureData.inc
```

**On the Pi**, run a minimal receiver:

```python
# widget_receiver.py — runs on Pi, receives BattureData.inc from droplet
from http.server import HTTPServer, BaseHTTPRequestHandler
import os

SMB_PATH = "/mnt/batturebot-smb/BattureData.inc"
AUTH_TOKEN = os.environ.get("WIDGET_AUTH_TOKEN", "changeme")

class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.headers.get("Authorization") != f"Bearer {AUTH_TOKEN}":
            self.send_response(401)
            self.end_headers()
            return
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        with open(SMB_PATH, "wb") as f:
            f.write(body)
        self.send_response(200)
        self.end_headers()

HTTPServer(("0.0.0.0", 8099), Handler).serve_forever()
```

**On the droplet**, a cron or systemd timer pushes every 5 seconds:

```bash
curl -s -X POST -H "Authorization: Bearer $WIDGET_AUTH_TOKEN" \
    --data-binary @/home/batturebot/batturebot/BattureData.inc \
    http://<pi-public-ip-or-ddns>:8099/
```

**Drawback:** Requires the Pi to be reachable from the internet (port forwarding + dynamic DNS), which adds attack surface. Architecture A (Pi pulls via SSH) is simpler and more secure.

### Architecture C: No Pi — droplet serves widget data, Windows polls directly

If the Pi is eliminated from the stack:

1. Run `dashboard/widget_server.py` on the droplet (it already serves JSON on an HTTP port).
2. On the Windows PC, use a scheduled task or a small script to poll the droplet's HTTP endpoint and write `BattureData.inc` locally.
3. Or: modify Rainmeter to read from a URL directly (Rainmeter's `WebParser` measure can fetch HTTP).

This removes the Pi entirely but requires exposing the droplet's widget port to the internet (behind HTTPS + auth).

---

## 8. Monitoring and alerting

### 8.1 DigitalOcean built-in monitoring

Enable at droplet creation (`--enable-monitoring`) or install the agent:

```bash
curl -sSL https://repos.insights.digitalocean.com/install.sh | sudo bash
```

Set up alerts in the DO console:

| Alert | Threshold | Action |
|-------|-----------|--------|
| CPU | > 80% for 5 min | Email notification |
| Memory | > 85% for 5 min | Email notification |
| Disk | > 80% used | Email notification |
| Droplet down | Unreachable for 2 min | Email + SMS |

### 8.2 systemd failure alerting

Create a script that emails/notifies on service failure:

```bash
# /home/batturebot/notify_failure.sh
#!/bin/bash
SERVICE=$1
STATUS=$(systemctl is-failed "$SERVICE")
if [ "$STATUS" = "failed" ]; then
    curl -s -X POST "https://api.pushover.net/1/messages.json" \
        -d "token=$PUSHOVER_APP_TOKEN" \
        -d "user=$PUSHOVER_USER_KEY" \
        -d "message=BattureBot $SERVICE FAILED on $(hostname)" \
        -d "priority=1"
fi
```

Add an `OnFailure=` directive to the service file:

```ini
[Unit]
OnFailure=batturebot-failure-notify@%n.service
```

Or use a simpler approach — a systemd timer that checks service health every minute:

```ini
# /etc/systemd/system/batturebot-healthcheck.service
[Service]
Type=oneshot
ExecStart=/home/batturebot/notify_failure.sh batturebot-main
```

```ini
# /etc/systemd/system/batturebot-healthcheck.timer
[Unit]
Description=Check BattureBot health every minute

[Timer]
OnCalendar=*:*:00
Persistent=true

[Install]
WantedBy=timers.target
```

### 8.3 Application-level monitoring

The bot already writes to `logs/alerts.log` for signal source failures. On the droplet, add a log watcher:

```bash
# Simple: tail alerts.log for SIGNAL_SOURCE_STALE
journalctl -u batturebot-main -f | grep --line-buffered "SIGNAL_SOURCE_STALE\|CRITICAL\|ERROR" | while read line; do
    # Send notification via Pushover/Telegram/email
    echo "$line" | mail -s "BattureBot ALERT" kewjr10@gmail.com
done
```

---

## 9. Deployment workflow

### 9.1 Code updates

```bash
ssh batturebot@<droplet-ip>
cd ~/batturebot
git pull origin main
sudo systemctl restart batturebot-main
journalctl -u batturebot-main -f   # verify clean startup
```

### 9.2 Zero-downtime restart

The bot's scan cycle is ~5 minutes. A restart between cycles is effectively zero-downtime. The poison pill mechanism works identically:

```bash
python -c "from poison_pill import request_restart; request_restart()"
```

systemd detects the non-zero exit and restarts within 10 seconds.

### 9.3 Rollback (droplet → Pi or Windows)

1. Stop the droplet bot:
   ```bash
   ssh batturebot@<droplet-ip> "sudo systemctl stop batturebot-main"
   ```
2. Start the Pi bot:
   ```bash
   ssh batturebot@batturepi.local "sudo systemctl start batturebot-main"
   ```
   Or start the Windows bot: `schtasks /run /tn "batture-service-start"`

3. **Never run both simultaneously** — same Alpaca/Schwab account, duplicate orders.

---

## 10. Cost breakdown

| Item | Monthly cost |
|------|-------------|
| Droplet (s-1vcpu-2gb, nyc1) | $12.00 |
| Bandwidth (included 2 TB) | $0.00 (bot uses < 1 GB/month) |
| Backups (optional, 20% of droplet) | $2.40 |
| DO Monitoring (included) | $0.00 |
| **Total** | **$12.00 – $14.40/month** |

**Optional add-ons:**

| Item | Cost | When to add |
|------|------|-------------|
| DO Spaces (S3 backup for data/) | $5/month for 250 GB | When data/ grows large or you want off-droplet backups |
| Reserved IP | $5/month (free if attached) | If you need a stable IP for the widget push endpoint |
| Larger droplet (4 GB / 2 vCPU) | $24/month | If you add backtesting workloads to the droplet |

---

## 11. Security checklist

- [ ] SSH key auth only (password auth disabled)
- [ ] Root SSH login disabled
- [ ] UFW enabled, only SSH inbound
- [ ] `.env` is `chmod 600`, owned by `batturebot`
- [ ] `.env` is in `.gitignore`
- [ ] `unattended-upgrades` enabled for security patches
- [ ] No API keys in environment variables visible to other users (`/proc/*/environ` is restricted by user)
- [ ] Schwab OAuth token refresh tested (tokens expire; bot must refresh without human intervention)
- [ ] `EXPECTED_ACCOUNT_SUFFIX` set in config to prevent wrong-account trading
- [ ] Droplet snapshots/backups enabled

---

## 12. Architecture diagram

```
┌─────────────────────────────────────────────────────────────┐
│                    DigitalOcean (nyc1)                       │
│  ┌───────────────────────────────────────────────────────┐  │
│  │  Droplet: batturebot (Ubuntu 22.04, 2GB)              │  │
│  │                                                       │  │
│  │  systemd services:                                    │  │
│  │    batturebot-main    → swing_trading_bot_v2.py       │  │
│  │    batturebot-forex   → forex_bot.py                  │  │
│  │                                                       │  │
│  │  Outbound API calls:                                  │  │
│  │    → Schwab (live trading)                            │  │
│  │    → Alpaca (paper / options)                         │  │
│  │    → OANDA (forex practice)                           │  │
│  │    → Anthropic (trade_decider)                        │  │
│  │    → Data sources (yfinance, RSS, Bluesky, etc.)      │  │
│  │                                                       │  │
│  │  Writes: BattureData.inc (local)                      │  │
│  └──────────────────┬────────────────────────────────────┘  │
│                     │ rsync / SSH (Pi pulls every 5s)        │
└─────────────────────┼───────────────────────────────────────┘
                      │
              ┌───────▼───────┐
              │  Pi 400 (LAN) │
              │               │
              │  Pulls        │
              │  BattureData  │
              │  .inc         │
              │       │       │
              │       ▼       │
              │  SMB share    │
              └───────┬───────┘
                      │
              ┌───────▼───────┐
              │  Windows PC   │
              │               │
              │  Rainmeter    │
              │  reads        │
              │  BattureData  │
              │  .inc from    │
              │  SMB share    │
              └───────────────┘
```

---

## 13. Migration sequence (recommended order)

1. **Now:** Pi 400 migration (see `pi400_migration.md`). Run the bot on the Pi with Alpaca paper. Prove stability for 3+ weeks.
2. **After Pi stable:** Create the droplet. Deploy the same code. Run on droplet with Alpaca paper. Confirm identical behavior. The Pi becomes the widget relay + hot standby.
3. **After droplet stable + Schwab broker built:** Follow `schwab_migration_checklist.md`. Flip to Schwab live on the droplet. The Pi continues as widget relay.
4. **Steady state:** Droplet = production trader. Pi = widget relay + local backup. Windows PC = dashboard display + development workstation.
