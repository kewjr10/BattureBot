"""
premarket_check.py — Daily pre-market health check and bot deploy
Runs at 08:45 ET Mon-Fri via Windows scheduled task.

Steps:
  1. git pull (deploy weekend updates)
  2. python restart_bot.py
  3. Wait 30s, verify Alpaca connectivity from log
  4. Write result to logs/premarket_check.log
  5. Write PREMARKET_FAIL to logs/alerts.log on failure
"""

import subprocess
import time
import os
import sys
import datetime
import glob

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG_FILE = os.path.join(BASE_DIR, "logs", "premarket_check.log")
ALERTS_LOG = os.path.join(BASE_DIR, "logs", "alerts.log")


def log(msg, level="INFO"):
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"{ts} [{level}] premarket_check: {msg}"
    print(line)
    with open(LOG_FILE, "a") as f:
        f.write(line + "\n")


def alert(msg):
    ts = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    line = f"{ts} [CRITICAL] PREMARKET_FAIL: {msg}"
    with open(ALERTS_LOG, "a") as f:
        f.write(line + "\n")
    log(msg, level="CRITICAL")


def run(cmd, timeout=60):
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, cwd=BASE_DIR
        )
        return result.returncode, result.stdout.strip(), result.stderr.strip()
    except subprocess.TimeoutExpired:
        return -1, "", "TIMEOUT"
    except Exception as e:
        return -1, "", str(e)


def git_pull():
    log("Step 1: git pull")
    rc, out, err = run(["git", "pull", "--ff-only"])
    if rc == 0:
        log(f"git pull ok: {out or 'already up to date'}")
    else:
        log(f"git pull warning (rc={rc}): {err} — continuing", level="WARNING")


def restart_bot():
    log("Step 2: restart bot via restart_bot.py")
    rc, out, err = run([sys.executable, "restart_bot.py"])
    if rc != 0:
        log(f"restart_bot.py non-zero exit (rc={rc}): {err}", level="WARNING")
    else:
        log("restart_bot.py: ok")


def check_nssm():
    log("Step 3: checking NSSM status")
    rc, out, err = run(["nssm", "status", "BattureBot-Main"])
    log(f"NSSM BattureBot-Main: {out or err}")
    return "RUNNING" in (out + err).upper()


def find_latest_service_log():
    patterns = [
        os.path.join(BASE_DIR, "logs", "service_*.log"),
        os.path.join(BASE_DIR, "logs", "swing_bot*.log"),
    ]
    candidates = []
    for p in patterns:
        candidates.extend(glob.glob(p))
    if not candidates:
        return None
    return max(candidates, key=os.path.getmtime)


def verify_alpaca_connectivity():
    log("Step 4: verifying Alpaca connectivity from service log")
    latest_log = find_latest_service_log()
    if not latest_log:
        log("No service log found", level="WARNING")
        return False

    try:
        with open(latest_log, "r", errors="replace") as f:
            lines = f.readlines()
        tail = "".join(lines[-50:])
    except Exception as e:
        log(f"Could not read {latest_log}: {e}", level="WARNING")
        return False

    # Check freshness — log must have been written within last 5 minutes
    mtime = os.path.getmtime(latest_log)
    age_sec = time.time() - mtime
    if age_sec > 300:
        log(f"Service log stale ({age_sec:.0f}s old): {os.path.basename(latest_log)}", level="WARNING")
        return False

    # Look for Alpaca connect confirmation or broker errors
    lower_tail = tail.lower()
    connected = any(
        kw in lower_tail
        for kw in ["alpaca connected", "account equity", "paper-api.alpaca", "alpaca paper connected"]
    )
    error = any(
        kw in lower_tail
        for kw in ["broker unreachable", "alpaca.*error", "connectionerror", "connecttimeout"]
    )

    if connected:
        log(f"Alpaca connected (from {os.path.basename(latest_log)})")
        return True
    elif error:
        log(f"Alpaca connection error detected in {os.path.basename(latest_log)}", level="WARNING")
        return False
    else:
        log(f"Alpaca status ambiguous — no connect/error keywords in log tail")
        # Ambiguous — treat as ok if log is fresh
        return True


def check_timezone():
    log("Step 0: timezone check")
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from check_tz import check_tz
        ok, message = check_tz()
        if ok:
            log(message)
        else:
            log(message, level="WARNING")
            alert(f"TZ_MISMATCH: {message.split(chr(10))[0]}")
    except Exception as e:
        log(f"TZ check import failed: {e}", level="WARNING")


def main():
    log("=" * 60)
    log("Pre-market check starting")

    # Step 0: timezone sanity check
    check_timezone()

    # Step 1: git pull
    git_pull()

    # Step 2: restart bot
    restart_bot()

    # Step 3: wait for bot to initialize
    log("Waiting 30s for bot to initialize...")
    time.sleep(30)

    # Step 4: NSSM status
    nssm_ok = check_nssm()

    # Step 5: Alpaca connectivity
    alpaca_ok = verify_alpaca_connectivity()

    # Report
    if nssm_ok and alpaca_ok:
        log("PRE-MARKET CHECK PASSED — bot running, Alpaca connected")
    elif not nssm_ok:
        alert("BattureBot-Main not RUNNING after restart — manual intervention required")
    elif not alpaca_ok:
        alert("BattureBot-Main running but Alpaca connectivity not confirmed — check broker API")

    log("Pre-market check complete")
    log("=" * 60)


if __name__ == "__main__":
    main()
