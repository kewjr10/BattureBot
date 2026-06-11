"""
monitor_truth_social.py — standalone @realDonaldTrump Truth Social poll loop
============================================================================
Polls Truth Social every POLL_INTERVAL_SECONDS (5 min), fetches new
@realDonaldTrump posts, categorizes them into macro signals, alerts on new
high-confidence posts (handled inside the fetcher), updates signal_health,
and logs to logs/truth_social_monitor.log.

The actual fetch / categorize / dedup / alert / signal_health logic lives in
signal_sources/truth_social.py — this file is only the scheduling loop. New
posts are deduped on disk (data/truth_social_state.json), so each cycle emits
only posts not seen before.

Run manually:
    python monitor_truth_social.py

Stop with Ctrl-C (handled cleanly).

────────────────────────────────────────────────────────────────────────────
SCHEDULING (do NOT create the task automatically — operator runs this)
────────────────────────────────────────────────────────────────────────────
This is a long-running loop, so it is scheduled as an AT-LOGON / one-shot task
that stays alive (the loop owns its own 5-min cadence), NOT a recurring
schtasks trigger. This mirrors the house pattern in setup_agent_schedule.ps1:
SYSTEM principal at Highest run level, working dir = repo root.

Exact schtasks command (run from an ELEVATED prompt):

    schtasks /create /tn "batture-truth-social-monitor" ^
      /tr "\"C:\\Users\\kewjr\\AppData\\Local\\Programs\\Python\\Python311\\python.exe\" \"C:\\Users\\kewjr\\BattureBot\\monitor_truth_social.py\"" ^
      /sc onstart ^
      /ru SYSTEM ^
      /rl HIGHEST ^
      /f

  (adjust the python.exe path to the interpreter this repo uses —
   `(Get-Command python).Source` to confirm.)

Alternatively, to fold it into the existing fleet schedule, add a task block to
setup_agent_schedule.ps1 alongside the position monitors (SYSTEM principal),
pointing /tr at this script with no recurrence — the loop self-paces.

If you prefer schtasks-driven cadence instead of an internal loop, run this in
one-shot mode (see RUN_ONCE below) on a /sc minute /mo 5 trigger:

    schtasks /create /tn "batture-truth-social-poll" ^
      /tr "\"<python.exe>\" \"C:\\Users\\kewjr\\BattureBot\\monitor_truth_social.py\" --once\" ^
      /sc minute /mo 5 /ru SYSTEM /rl HIGHEST /f
────────────────────────────────────────────────────────────────────────────
"""

from __future__ import annotations

import logging
import os
import sys
import time

POLL_INTERVAL_SECONDS = 300  # 5 minutes

_REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

_LOG_PATH = os.path.join(_REPO_ROOT, "logs", "truth_social_monitor.log")


def _setup_logging() -> logging.Logger:
    os.makedirs(os.path.dirname(_LOG_PATH), exist_ok=True)
    logger = logging.getLogger("truth_social_monitor")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
        fh = logging.FileHandler(_LOG_PATH, encoding="utf-8")
        fh.setFormatter(fmt)
        logger.addHandler(fh)
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        logger.addHandler(sh)
    return logger


def _poll_once(logger: logging.Logger) -> int:
    """Run one fetch cycle. Returns count of NEW signals. Never raises."""
    try:
        from signal_sources.truth_social import fetch_truth_social_signals
        new = fetch_truth_social_signals()
        if new:
            logger.info("%d new post(s):", len(new))
            for s in new:
                logger.info(
                    "  [%s conf=%.2f cats=%s] %s",
                    s["macro_impact"], s["confidence"],
                    ",".join(s["categories"]) or "-", s["text"],
                )
        else:
            logger.info("no new posts")
        return len(new)
    except Exception as e:  # noqa: BLE001 — loop must survive any failure
        logger.warning("poll cycle failed: %s", e)
        return 0


def main() -> int:
    logger = _setup_logging()
    run_once = "--once" in sys.argv

    if run_once:
        logger.info("Truth Social monitor — single poll (--once)")
        _poll_once(logger)
        return 0

    logger.info(
        "Truth Social monitor started — polling @realDonaldTrump every %ds",
        POLL_INTERVAL_SECONDS,
    )
    try:
        while True:
            _poll_once(logger)
            time.sleep(POLL_INTERVAL_SECONDS)
    except KeyboardInterrupt:
        logger.info("Truth Social monitor stopped (KeyboardInterrupt)")
        return 0


if __name__ == "__main__":
    sys.exit(main())
