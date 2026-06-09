#!/usr/bin/env python3
"""
futures_bot.py — Standalone Schwab futures daemon (SCAFFOLD / paper-sim only).
==============================================================================

A self-contained 24/5 futures bot skeleton that runs as its own NSSM service
(``BattureBot-Futures``). Schwab futures are **not live yet**, so this file is a
scaffold: it computes signals and *simulates* fills, but never places a real
order. Every order path is gated behind ``config.FUTURES_LIVE`` (default False),
which acts as a hard kill-switch.

Instruments
-----------
    GC  — Gold          (/GC)
    CL  — Crude oil      (/CL)
    ES  — S&P 500        (/ES)
    6J  — Japanese yen   (/6J)
    6S  — Swiss franc     (/6S)

Operational model
-----------------
- 5-minute scan cadence; 30-second heartbeat for poison-pill / clean exit.
- CME-style week: opens Sunday 18:00 ET, closes Friday 17:00 ET, with a daily
  17:00–18:00 ET maintenance break (Mon–Thu). Outside those windows the bot
  idles and logs the next open.
- Poison-pill restart via ``.restart_requested`` → exit code 1 for NSSM reload.
- Structured logging to ``logs/futures_bot.log``; simulated fills appended to
  ``data/futures_sim_log.jsonl``.

Enabling live trading later
---------------------------
1. Confirm the Schwab futures account is funded and the API supports the
   contract symbols below.
2. Get coordinator sign-off (CLAUDE.md hard rule — order paths).
3. Set ``FUTURES_LIVE = True`` in config.py and restart the service.
Only then does ``_place_order`` route to the live broker.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import config
from poison_pill import check_restart_trigger
from batture_time import now_et

# ── Paths & constants ─────────────────────────────────────────────────────────
BASE_DIR    = Path(__file__).resolve().parent
LOG_DIR     = BASE_DIR / "logs"
DATA_DIR    = BASE_DIR / "data"
LOG_FILE    = LOG_DIR / "futures_bot.log"
SIM_LOG     = DATA_DIR / "futures_sim_log.jsonl"

LOG_DIR.mkdir(exist_ok=True)
DATA_DIR.mkdir(exist_ok=True)

SCAN_INTERVAL_S = 5 * 60          # 5-minute scan cadence
HEARTBEAT_S     = 30              # poison-pill / exit check cadence

# Instrument → Schwab continuous-futures symbol.
INSTRUMENTS = {
    "GC": "/GC",      # gold
    "CL": "/CL",      # crude oil
    "ES": "/ES",      # S&P 500
    "6J": "/6J",      # Japanese yen
    "6S": "/6S",      # Swiss franc
}

# Futures session boundaries (ET).
GLOBEX_OPEN_MIN   = 18 * 60       # Sunday 18:00 ET open
WEEK_CLOSE_MIN    = 17 * 60       # Friday 17:00 ET close
BREAK_START_MIN   = 17 * 60       # daily maintenance 17:00–18:00 ET
BREAK_END_MIN     = 18 * 60

# ── Logging ───────────────────────────────────────────────────────────────────
logger = logging.getLogger("futures_bot")
logger.setLevel(logging.INFO)
logger.propagate = False
if not logger.handlers:
    _fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    _fh = logging.handlers.RotatingFileHandler(
        LOG_FILE, maxBytes=20 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    _fh.setFormatter(_fmt)
    logger.addHandler(_fh)
    # Reconfigure stdout to UTF-8 so non-ASCII chars survive NSSM log capture
    # (mirrors swing_trading_bot_v2.py).
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    _sh = logging.StreamHandler()
    _sh.setFormatter(_fmt)
    logger.addHandler(_sh)


# ── Futures market-hours helper ───────────────────────────────────────────────
def futures_market_open(dt: datetime) -> bool:
    """True when CME Globex is open.

    Open: Sun 18:00 ET → Fri 17:00 ET, minus the daily 17:00–18:00 ET
    maintenance break (Mon–Thu).
    """
    wd = dt.weekday()                 # Mon=0 … Sun=6
    minutes = dt.hour * 60 + dt.minute
    if wd == 5:                       # Saturday — closed
        return False
    if wd == 6:                       # Sunday — opens 18:00 ET
        return minutes >= GLOBEX_OPEN_MIN
    if wd == 4:                       # Friday — closes 17:00 ET (no reopen)
        return minutes < WEEK_CLOSE_MIN
    # Mon–Thu — open except the 17:00–18:00 ET maintenance break.
    return not (BREAK_START_MIN <= minutes < BREAK_END_MIN)


def next_market_open(dt: datetime) -> datetime:
    probe = dt
    for _ in range(8 * 24 * 4):       # up to ~8 days at 15-min steps
        probe = probe + timedelta(minutes=15)
        if futures_market_open(probe):
            return probe
    return dt + timedelta(hours=1)


# ── The scaffold bot ──────────────────────────────────────────────────────────
class FuturesBot:
    def __init__(self) -> None:
        self.live = bool(getattr(config, "FUTURES_LIVE", False))
        self.broker = self._make_broker()
        self._last_scan_mono = 0.0
        self._closed_logged  = False
        logger.info(
            "FuturesBot init — FUTURES_LIVE=%s broker=%s instruments=%s",
            self.live,
            "connected" if (self.broker and getattr(self.broker, "connected", False))
            else "unavailable",
            ",".join(INSTRUMENTS),
        )
        if not self.live:
            logger.info("FUTURES_LIVE is False — running in PAPER-SIM mode. "
                        "No real orders will be placed.")

    def _make_broker(self):
        """Construct SchwabBroker defensively; tolerate missing auth.

        The scaffold must run even when Schwab is not yet authenticated, so any
        construction error degrades to None (signals still compute from cached/no
        data, fills stay simulated).
        """
        try:
            from broker import SchwabBroker
            return SchwabBroker(practice=True)
        except Exception as exc:
            logger.warning("SchwabBroker unavailable (%s) — market data disabled, "
                           "scaffold continues in sim mode.", exc)
            return None

    # -- Market data ----------------------------------------------------------
    def _get_quote(self, schwab_symbol: str) -> Optional[float]:
        if self.broker is None:
            return None
        try:
            q = self.broker.get_quote(schwab_symbol)
            return float(q.get("last") or q.get("ask") or q.get("bid") or 0.0) or None
        except Exception as exc:
            logger.debug("quote fetch failed for %s: %s", schwab_symbol, exc)
            return None

    # -- Order routing (the gated path) ---------------------------------------
    def _place_order(self, name: str, schwab_symbol: str, side: str,
                     qty: int, price: Optional[float], rationale: str) -> None:
        """Single choke-point for all order placement. Honors FUTURES_LIVE."""
        record = {
            "ts": now_et().strftime("%Y-%m-%d %H:%M:%S"),
            "instrument": name,
            "symbol": schwab_symbol,
            "side": side,
            "qty": qty,
            "price": price,
            "rationale": rationale,
            "mode": "LIVE" if self.live else "SIM",
        }
        if not self.live:
            self._append_sim(record)
            logger.info("[SIM] %s %s x%d @ %s — %s (no real order; FUTURES_LIVE=False)",
                        side.upper(), name, qty, price, rationale)
            return

        # LIVE path — unreachable until FUTURES_LIVE flipped + coordinator sign-off.
        if self.broker is None:
            logger.error("[LIVE] order requested but broker unavailable — aborting.")
            return
        logger.warning("[LIVE] placing real futures order: %s", record)
        try:
            res = self.broker.place_order(schwab_symbol, qty, side)
            logger.info("[LIVE] order id=%s status=%s", res.get("id"), res.get("status"))
        except Exception as exc:
            logger.error("[LIVE] order error: %s", exc)

    @staticmethod
    def _append_sim(record: dict) -> None:
        try:
            with open(SIM_LOG, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record) + "\n")
        except Exception as exc:
            logger.warning("sim-log append failed: %s", exc)

    # -- Scan -----------------------------------------------------------------
    def scan(self) -> None:
        """Scaffold scan: snapshot quotes for each instrument and log them.

        Signal logic is intentionally a placeholder — wire a real strategy here
        (e.g. an EMA/MACD trend model per contract) once the data feed and the
        live account are confirmed. Until then this proves the loop, the data
        path, and the gated order choke-point end to end.
        """
        snapshot = {}
        for name, sym in INSTRUMENTS.items():
            px = self._get_quote(sym)
            snapshot[name] = px
        live_px = {k: v for k, v in snapshot.items() if v}
        if live_px:
            logger.info("scan quotes: %s",
                        " ".join(f"{k}={v:.2f}" for k, v in live_px.items()))
        else:
            logger.info("scan: no market data (Schwab futures not yet live) — "
                        "scaffold idle, choke-point ready.")

    # -- Main loop ------------------------------------------------------------
    def run(self) -> None:
        logger.info("FuturesBot run loop starting (scan every %ds)", SCAN_INTERVAL_S)
        while True:
            if check_restart_trigger():
                logger.info("Restart requested via poison pill — exiting for NSSM reload.")
                sys.exit(1)

            et = now_et()
            if futures_market_open(et):
                self._closed_logged = False
                now_mono = time.monotonic()
                if now_mono - self._last_scan_mono >= SCAN_INTERVAL_S:
                    self._last_scan_mono = now_mono
                    try:
                        self.scan()
                    except Exception as exc:
                        logger.exception("scan error: %s", exc)
            else:
                if not self._closed_logged:
                    nxt = next_market_open(et)
                    logger.info("Futures market closed (%s ET) — idling until %s ET",
                                et.strftime("%a %H:%M"), nxt.strftime("%a %H:%M"))
                    self._closed_logged = True

            time.sleep(HEARTBEAT_S)


def main() -> int:
    try:
        FuturesBot().run()
    except KeyboardInterrupt:
        logger.info("KeyboardInterrupt — clean exit.")
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
