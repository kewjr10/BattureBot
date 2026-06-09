#!/usr/bin/env python3
"""
forex_bot.py — Standalone OANDA practice XAU/USD trend-following daemon.
========================================================================

A self-contained 24/5 trading bot that runs as its own NSSM service
(``BattureBot-Forex``), independent of the equities bot. It trades **gold
(XAU/USD) on the OANDA practice endpoint only** — never live FX.

Strategy (ported from ``forex_backtester.py`` — the source of truth)
-------------------------------------------------------------------
- EMA 9/21/50/200 multi-timeframe trend-following on **daily** XAU candles.
- Entry: EMA9/21 crossover, aligned with daily AND weekly trend, gated by the
  EMA200 anchor and the second-touch filter.
- **DXY filter**: when DXY is in a downtrend (EMA9 < EMA21 < EMA50) gold LONGS
  are allowed; a DXY uptrend blocks gold longs (inverse correlation). Symmetric
  for shorts. DXY is pulled from yfinance (DX-Y.NYB) — it is not tradeable on
  OANDA, filter-only.
- Risk: 1.5×ATR(14) stop, 2:1 reward target, attached to the fill server-side
  (OANDA stopLossOnFill / takeProfitOnFill).
- Lot sizing: equity-bracket table from the strategy guide (a ~$100K practice
  account → 0.50 lots = 50 units).
- News blackout: all Fridays (NFP) + hardcoded FOMC dates.

Operational model
------------------
- 15-minute scan cadence (single position at a time, one instrument).
- 30-second heartbeat for responsive poison-pill restart + clean EOD.
- Forex week: opens Sunday 17:00 ET, closes Friday 17:00 ET. Outside that window
  the bot idles (no scans) and logs the next open.
- EOD: flatten all XAU positions Friday 16:45 ET before the weekend close.
- Poison-pill restart: writes/reads ``.restart_requested`` (shared with the
  equities bot) — exits with code 1 so NSSM reloads.

Safety
------
- Practice endpoint is hard-enforced inside ``OANDABroker`` (never api-fxtrade).
- High-volatility hedge rule (CLAUDE.md): if XAU 30-day realised vol exceeds 60%
  annualised the entry is skipped (this single-instrument bot cannot place the
  required simultaneous hedge). Gold normally runs ~12–20% vol, so this is a
  guard rail, not an everyday gate.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import psutil

import numpy as np
import pandas as pd

# ── Project imports ───────────────────────────────────────────────────────────
from forex_broker import OANDABroker, OANDAError
from poison_pill import check_restart_trigger
from batture_time import now_et

# Strategy logic — reuse the backtester so live == source of truth.
import forex_backtester as fbt
from forex_backtester import (
    prepare_gold,
    prepare_dxy,
    generate_signals,
    has_second_touch,
    get_lot_size,
    is_blackout,
    ATR_STOP_MULT,
    RR_MIN,
    WARMUP_BARS,
)

# ── Paths & constants ─────────────────────────────────────────────────────────
BASE_DIR   = Path(__file__).resolve().parent
LOG_DIR    = BASE_DIR / "logs"
DATA_DIR   = BASE_DIR / "data"
LOG_FILE   = LOG_DIR / "forex_bot.log"
PID_FILE   = LOG_DIR / "forex_bot.pid"   # single-instance lock
STATE_FILE = DATA_DIR / "forex_bot_state.json"

LOG_DIR.mkdir(exist_ok=True)
DATA_DIR.mkdir(exist_ok=True)

SYMBOL          = "XAUUSD"        # OANDABroker display symbol → XAU_USD
SCAN_INTERVAL_S = 15 * 60         # 15-minute scan cadence
HEARTBEAT_S     = 30              # poison-pill / EOD check cadence
CANDLE_COUNT    = 260             # daily bars (> WARMUP_BARS=210 for EMA200)

# Forex session boundaries (ET). Opens Sun 17:00, closes Fri 17:00.
WEEK_OPEN_MIN   = 17 * 60         # Sunday 17:00 ET
WEEK_CLOSE_MIN  = 17 * 60         # Friday 17:00 ET
EOD_CLOSE_MIN   = 16 * 60 + 45    # Friday 16:45 ET — flatten before weekend

# Hedge rule: skip entries when annualised realised vol exceeds this (CLAUDE.md).
MAX_REALIZED_VOL = 0.60

# ── Logging ───────────────────────────────────────────────────────────────────
logger = logging.getLogger("forex_bot")
logger.setLevel(logging.INFO)
logger.propagate = False          # don't double-log via imported modules' root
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


# ── Forex market-hours helper ─────────────────────────────────────────────────
def forex_market_open(dt: datetime) -> bool:
    """True when the FX market is open: Sun 17:00 ET → Fri 17:00 ET.

    Closed all day Saturday, Friday after 17:00, and Sunday before 17:00.
    """
    wd = dt.weekday()                 # Mon=0 … Sun=6
    minutes = dt.hour * 60 + dt.minute
    if wd == 5:                       # Saturday — closed
        return False
    if wd == 6:                       # Sunday — opens 17:00 ET
        return minutes >= WEEK_OPEN_MIN
    if wd == 4:                       # Friday — closes 17:00 ET
        return minutes < WEEK_CLOSE_MIN
    return True                       # Mon–Thu — open 24h


def next_market_open(dt: datetime) -> datetime:
    """Return the next datetime (ET, naive-compatible) the FX market opens."""
    # Walk forward day-by-day to the next Sunday 17:00, unless we're mid-week
    # before close (already handled by caller). This is only called when closed.
    probe = dt
    for _ in range(8):
        if forex_market_open(probe):
            return probe
        probe = probe + timedelta(minutes=15)
    return dt + timedelta(hours=1)    # fallback (should not happen)


# ── DXY trend (live, cached hourly) ───────────────────────────────────────────
_dxy_cache: dict = {"ts": 0.0, "trend": "NEUTRAL"}


def get_dxy_trend_live() -> str:
    """Latest DXY EMA9/21/50 trend ('UP'|'DOWN'|'NEUTRAL'), cached ~1h.

    Falls back to 'NEUTRAL' (filter disabled) when DXY data is unavailable,
    matching the backtester's degradation behaviour.
    """
    now = time.monotonic()
    if now - _dxy_cache["ts"] < 3600 and _dxy_cache["trend"] != "NEUTRAL":
        return _dxy_cache["trend"]
    try:
        start = (datetime.now() - timedelta(days=400)).strftime("%Y-%m-%d")
        end   = datetime.now().strftime("%Y-%m-%d")
        raw, _ = fbt._download_one(fbt.DXY_TICKERS, start, end, "DXY", force_refresh=False)
        if raw is None or raw.empty:
            return "NEUTRAL"
        dxy = prepare_dxy(raw)
        trend = str(dxy["dxy_trend"].iloc[-1])
        _dxy_cache.update(ts=now, trend=trend)
        return trend
    except Exception as exc:
        logger.warning("DXY trend fetch failed (%s) — filter disabled this cycle", exc)
        return "NEUTRAL"


# ── State persistence ─────────────────────────────────────────────────────────
def _load_state() -> dict:
    try:
        if STATE_FILE.exists():
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("state load failed: %s", exc)
    return {"last_signal_date": None}


def _save_state(state: dict) -> None:
    try:
        tmp = STATE_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")
        tmp.replace(STATE_FILE)
    except Exception as exc:
        logger.error("state save failed: %s", exc)


# ── The bot ───────────────────────────────────────────────────────────────────
class ForexBot:
    def __init__(self) -> None:
        self.broker = OANDABroker(practice=True)   # practice hard-enforced
        self.state  = _load_state()
        self._last_scan_mono = 0.0
        self._closed_logged  = False
        logger.info(
            "ForexBot init — connected=%s equity=%.2f symbol=%s",
            self.broker.connected, self.broker.equity, SYMBOL,
        )

    # -- Data -----------------------------------------------------------------
    def _fetch_prepared(self) -> Optional[pd.DataFrame]:
        """Daily XAU candles → backtester-prepared DataFrame (completed bars only)."""
        try:
            candles = self.broker.get_candles(SYMBOL, granularity="D", count=CANDLE_COUNT)
        except Exception as exc:
            logger.warning("candle fetch failed: %s", exc)
            return None
        if candles is None or candles.empty or len(candles) < WARMUP_BARS + 5:
            logger.warning("insufficient candles: %s", 0 if candles is None else len(candles))
            return None

        # OANDA returns lowercase columns + a possibly-forming final candle.
        df = candles.rename(columns={
            "open": "Open", "high": "High", "low": "Low",
            "close": "Close", "volume": "Volume",
        }).set_index("time").sort_index()
        df = df.iloc[:-1]                            # drop the still-forming bar
        daily, _ = prepare_gold(df)
        return daily

    @staticmethod
    def _realized_vol(daily: pd.DataFrame, window: int = 21) -> float:
        """Annualised realised vol of daily close returns over `window` bars."""
        rets = daily["Close"].pct_change().dropna().tail(window)
        if len(rets) < 5:
            return 0.0
        return float(rets.std() * np.sqrt(252))

    # -- Position helpers -----------------------------------------------------
    def _open_xau_position(self) -> Optional[dict]:
        try:
            for p in self.broker.get_positions():
                if p.get("symbol") in ("XAU_USD", "XAUUSD") and abs(float(p.get("qty", 0))) > 0:
                    return p
        except Exception as exc:
            logger.warning("get_positions failed: %s", exc)
        return None

    # -- Scan / entry ---------------------------------------------------------
    def scan(self) -> None:
        """One strategy evaluation. Opens at most one new position."""
        daily = self._fetch_prepared()
        if daily is None:
            return

        sigs = generate_signals(daily)
        i    = len(daily) - 1                       # last completed bar
        sig  = sigs.iloc[i]
        last = daily.iloc[i]
        today = daily.index[i].date()

        if sig is None:
            logger.info("scan: no crossover on last completed bar (%s)", today)
            return

        # One action per signal bar.
        if str(self.state.get("last_signal_date")) == str(today):
            return

        # Already in a position → single-instrument, do nothing.
        if self._open_xau_position() is not None:
            logger.info("scan: %s signal but position already open — skip", sig)
            return

        reason = self._gate(sig, last, daily, sigs, i, today)
        if reason:
            logger.info("scan: %s %s blocked — %s", today, sig, reason)
            self.state["last_signal_date"] = str(today)   # don't re-evaluate this bar
            _save_state(self.state)
            return

        self._enter(sig, last, today)

    def _gate(self, sig, last, daily, sigs, i, today) -> Optional[str]:
        """Return a block reason string, or None if the trade is allowed."""
        if is_blackout(today):
            return "news/Friday blackout"

        d_trend = str(last.get("daily_trend", "NEUTRAL"))
        w_trend = str(last.get("weekly_trend", "NEUTRAL"))
        if sig == "LONG" and not (d_trend == "UP" and w_trend == "UP"):
            return f"trend not aligned (d={d_trend} w={w_trend})"
        if sig == "SHORT" and not (d_trend == "DOWN" and w_trend == "DOWN"):
            return f"trend not aligned (d={d_trend} w={w_trend})"

        if sig == "LONG" and last["Close"] < last["ema200"]:
            return "below EMA200 anchor"
        if sig == "SHORT" and last["Close"] > last["ema200"]:
            return "above EMA200 anchor"

        dxy = get_dxy_trend_live()
        if sig == "LONG" and dxy == "UP":
            return "DXY uptrend blocks gold longs"
        if sig == "SHORT" and dxy == "DOWN":
            return "DXY downtrend blocks gold shorts"

        if not has_second_touch(sigs, i, sig):
            return "no second touch (first approach)"

        vol = self._realized_vol(daily)
        if vol > MAX_REALIZED_VOL:
            return f"realised vol {vol:.0%} > {MAX_REALIZED_VOL:.0%} (hedge required)"

        return None

    def _enter(self, sig: str, last, today) -> None:
        atr = float(last.get("atr14", np.nan))
        if not np.isfinite(atr) or atr <= 0:
            logger.warning("scan: ATR unavailable — skip entry")
            return

        try:
            price = self.broker.get_price(SYMBOL)["mid"]
        except Exception as exc:
            logger.warning("price fetch failed: %s — skip entry", exc)
            return
        if not price or price <= 0:
            return

        stop_d = atr * ATR_STOP_MULT
        if sig == "LONG":
            sl, tp = price - stop_d, price + stop_d * RR_MIN
        else:
            sl, tp = price + stop_d, price - stop_d * RR_MIN

        equity = self.broker.equity or 0.0
        try:
            acct = self.broker.get_account()
            equity = acct.get("equity", equity) or equity
        except Exception:
            pass

        lots  = get_lot_size(equity)
        units = self.broker.lots_to_units(lots)
        signed = units if sig == "LONG" else -units

        logger.info(
            "ENTER %s %s @ %.2f | SL %.2f TP %.2f | %.2f lots (%d units) | ATR %.2f equity %.0f",
            sig, SYMBOL, price, sl, tp, lots, signed, atr, equity,
        )
        try:
            res = self.broker.place_market_order(SYMBOL, signed, stop_loss=sl, take_profit=tp)
            logger.info("order placed: id=%s status=%s fill=%s",
                        res.get("id"), res.get("status"), res.get("filled_avg_price"))
            self.state["last_signal_date"] = str(today)
            _save_state(self.state)
        except OANDAError as exc:
            logger.error("order rejected: %s", exc)
        except Exception as exc:
            logger.error("order error: %s", exc)

    # -- EOD ------------------------------------------------------------------
    def eod_close(self) -> None:
        pos = self._open_xau_position()
        if pos is None:
            return
        logger.info("EOD: flattening %s before weekend close", SYMBOL)
        try:
            self.broker.close_position(SYMBOL)
            logger.info("EOD: %s flattened", SYMBOL)
        except Exception as exc:
            logger.error("EOD close failed: %s", exc)

    # -- Main loop ------------------------------------------------------------
    def run(self) -> None:
        logger.info("ForexBot run loop starting (scan every %ds)", SCAN_INTERVAL_S)
        eod_done_date = None

        while True:
            if check_restart_trigger():
                logger.info("Restart requested via poison pill — exiting for NSSM reload.")
                sys.exit(1)

            et = now_et()

            if forex_market_open(et):
                self._closed_logged = False

                # Friday EOD flatten (once per Friday).
                minutes = et.hour * 60 + et.minute
                if et.weekday() == 4 and minutes >= EOD_CLOSE_MIN:
                    if eod_done_date != et.date():
                        self.eod_close()
                        eod_done_date = et.date()
                else:
                    # Scan on cadence.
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
                    logger.info("FX market closed (%s ET) — idling until %s ET",
                                et.strftime("%a %H:%M"), nxt.strftime("%a %H:%M"))
                    self._closed_logged = True

            time.sleep(HEARTBEAT_S)


# ── Single-instance lock (PID lockfile) ───────────────────────────────────────
def _pid_alive(pid: int) -> bool:
    """True if a process with *pid* is currently running.

    Uses ``psutil.pid_exists`` which is cross-platform and correctly handles
    Windows semantics (no raw-ctypes ``OpenProcess``/``WaitForSingleObject``
    juggling, no risk of misreading a dead-but-handle-held process as alive).
    """
    if pid <= 0:
        return False
    return psutil.pid_exists(pid)


def _acquire_single_instance_lock() -> bool:
    """Acquire the PID lockfile. Returns False if another live instance holds it.

    If the lockfile contains a PID that is no longer running (stale — e.g. the
    previous process crashed or was killed by NSSM without a clean exit), the
    stale file is silently removed and startup continues normally.  Only exits
    early when the recorded PID is genuinely alive.
    """
    if PID_FILE.exists():
        try:
            existing = int(PID_FILE.read_text(encoding="utf-8").strip())
        except (ValueError, OSError):
            existing = None
        if existing and existing != os.getpid() and _pid_alive(existing):
            logger.warning("Already running (PID %d), exiting.", existing)
            return False
        # Stale lockfile — owner process is gone.  Delete it silently before
        # writing our own PID so there is no window where the file holds a
        # dead PID that a concurrent startup could mis-read.
        try:
            PID_FILE.unlink(missing_ok=True)
        except OSError:
            pass  # unlink race — file already removed; safe to proceed
    try:
        PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    except OSError as exc:
        logger.error("could not write lockfile %s: %s", PID_FILE, exc)
    return True


def _release_single_instance_lock() -> None:
    """Remove the PID lockfile on clean exit — only if we still own it."""
    try:
        if not PID_FILE.exists():
            return
        try:
            owner = int(PID_FILE.read_text(encoding="utf-8").strip())
        except (ValueError, OSError):
            owner = None
        if owner is None or owner == os.getpid():
            PID_FILE.unlink()
    except OSError as exc:
        logger.warning("could not remove lockfile %s: %s", PID_FILE, exc)


def main() -> int:
    # Broker connects in ForexBot.__init__; acquire the single-instance lock
    # only after a successful init so a failed start never leaves a blocking lock.
    bot = ForexBot()
    if not _acquire_single_instance_lock():
        return 0
    try:
        bot.run()
    except KeyboardInterrupt:
        logger.info("KeyboardInterrupt — clean exit.")
        return 0
    finally:
        _release_single_instance_lock()
    return 0


if __name__ == "__main__":
    sys.exit(main())
