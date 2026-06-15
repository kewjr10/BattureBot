"""
bot_watchdog.py — Persistent watchdog for BattureBot-Main.

Runs as its own NSSM service (BattureBot-Watchdog).  Polls the
BattureBot-Main service status every 30 seconds and restarts it whenever
it is found STOPPED during market hours (Mon-Fri 09:25-18:00 ET).

Register once with setup_watchdog.bat — then it runs forever, self-healing
via NSSM's AppExit Default Restart policy.

No GUI, no UAC, no user interaction required after initial setup.
"""

import subprocess
import time
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

# ── Logging ────────────────────────────────────────────────────────────────────
LOG_FILE = Path(__file__).parent / "logs" / "bot_watchdog.log"
LOG_FILE.parent.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("bot_watchdog")

# ── Constants ──────────────────────────────────────────────────────────────────
POLL_INTERVAL_SECS = 30
SERVICE_NAME = "BattureBot-Main"
ET = ZoneInfo("America/New_York")

# Market hours: Mon-Fri 09:25 ET (pre-scan buffer) to 18:00 ET (hard stop +1h)
MARKET_OPEN_HOUR = 9
MARKET_OPEN_MIN = 25
MARKET_CLOSE_HOUR = 18
MARKET_CLOSE_MIN = 0

NSSM_CANDIDATES = [
    r"C:\nssm\nssm.exe",
    r"C:\Program Files\nssm\nssm.exe",
    r"C:\Windows\nssm.exe",
    str(Path(__file__).parent / "nssm.exe"),
]


def _find_nssm() -> str | None:
    for path in NSSM_CANDIDATES:
        if Path(path).is_file():
            return path
    return None


def _is_market_hours() -> bool:
    """Return True if current ET time is within the watchdog's active window."""
    now = datetime.now(tz=ET)
    if now.weekday() >= 5:  # Saturday=5, Sunday=6
        return False
    after_open = (now.hour, now.minute) >= (MARKET_OPEN_HOUR, MARKET_OPEN_MIN)
    before_close = (now.hour, now.minute) < (MARKET_CLOSE_HOUR, MARKET_CLOSE_MIN)
    return after_open and before_close


def _get_service_status(nssm_path: str) -> str:
    """Return the raw status string from nssm (e.g. 'SERVICE_RUNNING')."""
    try:
        result = subprocess.run(
            [nssm_path, "status", SERVICE_NAME],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return (result.stdout + result.stderr).strip()
    except Exception as e:
        logger.warning(f"nssm status check failed: {e}")
        return "UNKNOWN"


def _start_service(nssm_path: str) -> bool:
    """
    Fire the batture-service-start scheduled task (no UAC path).
    Falls back to nssm start directly if schtasks fails.
    """
    # Primary: schtasks — no UAC, matches approved restart path
    try:
        r = subprocess.run(
            ["schtasks", "/run", "/tn", "batture-service-start"],
            capture_output=True, text=True, timeout=15,
        )
        if r.returncode == 0:
            logger.info(f"schtasks triggered batture-service-start: {r.stdout.strip()}")
            return True
        logger.warning(f"schtasks failed (rc={r.returncode}): {r.stderr.strip()}")
    except Exception as e:
        logger.warning(f"schtasks unavailable: {e}")

    # Fallback: nssm start directly
    try:
        r = subprocess.run(
            [nssm_path, "start", SERVICE_NAME],
            capture_output=True, text=True, timeout=15,
        )
        if r.returncode == 0:
            logger.info(f"nssm start {SERVICE_NAME}: {r.stdout.strip()}")
            return True
        logger.warning(
            f"nssm start {SERVICE_NAME} failed (rc={r.returncode}): {r.stderr.strip()}"
        )
    except Exception as e:
        logger.error(f"nssm start exception: {e}")

    return False


def main() -> None:
    logger.info("BattureBot-Watchdog starting.")
    nssm_path = _find_nssm()
    if not nssm_path:
        # Last resort: use sc.exe (built into Windows, no nssm needed)
        logger.warning("nssm.exe not found — will use sc.exe for status checks.")

    consecutive_failures = 0
    last_restart_ts: float = 0.0

    while True:
        try:
            in_market = _is_market_hours()

            if in_market:
                if nssm_path:
                    status = _get_service_status(nssm_path)
                else:
                    # sc.exe fallback status
                    try:
                        r = subprocess.run(
                            ["sc.exe", "query", SERVICE_NAME],
                            capture_output=True, text=True, timeout=10,
                        )
                        status = r.stdout + r.stderr
                    except Exception as e:
                        logger.warning(f"sc.exe query failed: {e}")
                        status = "UNKNOWN"

                is_stopped = (
                    "SERVICE_STOPPED" in status
                    or "STOPPED" in status.upper()
                    and "RUNNING" not in status.upper()
                )

                if is_stopped:
                    now_ts = time.time()
                    # Rate-limit restart attempts: no more than once per 90 s
                    if now_ts - last_restart_ts >= 90:
                        logger.warning(
                            f"{SERVICE_NAME} is STOPPED during market hours — "
                            f"firing restart (status={status!r})"
                        )
                        started = _start_service(nssm_path or "nssm")
                        if started:
                            last_restart_ts = now_ts
                            consecutive_failures = 0
                            logger.info(
                                "Restart command sent. Sleeping 60 s before next check."
                            )
                            time.sleep(60)
                            continue
                        else:
                            consecutive_failures += 1
                            logger.error(
                                f"Restart attempt #{consecutive_failures} failed."
                            )
                    else:
                        secs_since = int(now_ts - last_restart_ts)
                        logger.info(
                            f"{SERVICE_NAME} still STOPPED — restart rate-limited "
                            f"({secs_since}s since last attempt). Waiting."
                        )
                else:
                    consecutive_failures = 0
                    logger.debug(f"{SERVICE_NAME} ok ({status!r})")
            else:
                logger.debug("Outside market hours — watchdog passive.")

        except Exception as e:
            logger.error(f"Watchdog loop error: {e}", exc_info=True)

        time.sleep(POLL_INTERVAL_SECS)


if __name__ == "__main__":
    main()
