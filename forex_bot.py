#!/usr/bin/env python3
"""
forex_bot.py — Standalone OANDA practice multi-pair trend-following daemon.
===========================================================================

A self-contained 24/5 trading bot that runs as its own NSSM service
(``BattureBot-Forex``), independent of the equities bot. It trades a basket
of **major FX pairs plus the precious metals** on the OANDA practice endpoint
only — never live FX.

Instrument universe (majors only — no exotics, crypto, or equity CFDs)
----------------------------------------------------------------------
- 7 standard majors: EUR_USD, GBP_USD, USD_JPY, AUD_USD, USD_CAD, USD_CHF,
  NZD_USD
- Precious metals: XAU_USD (gold), XAG_USD (silver)

Strategy (ported from ``forex_backtester.py`` — the source of truth)
-------------------------------------------------------------------
- EMA 9/21/50/200 multi-timeframe trend-following on **daily** candles.
- Entry: EMA9/21 crossover, aligned with daily AND weekly trend, gated by the
  EMA200 anchor and the second-touch filter.
- **DXY filter (metals only)**: when DXY is in a downtrend (EMA9 < EMA21 <
  EMA50) gold/silver LONGS are allowed; a DXY uptrend blocks metal longs
  (inverse correlation). Symmetric for shorts. The DXY inverse-correlation
  thesis is specific to precious metals, so the filter is applied to XAU/XAG
  only — never to the FX majors, where it was neither designed nor backtested
  (a base/quote-aware USD-basket filter for the majors is queued for research,
  see agents/agent_night_queue.md). DXY is pulled from yfinance (DX-Y.NYB) —
  it is not tradeable on OANDA, filter-only.
- Risk: 1.5×ATR(14) stop, 2:1 reward target, attached to the fill server-side
  (OANDA stopLossOnFill / takeProfitOnFill).
- Lot sizing: equity-bracket table from the strategy guide (unchanged — see the
  sizing caveat flagged for coordinator review in
  agents/human_action_required.md, item 18).
- News blackout: all Fridays (NFP) + hardcoded FOMC dates.

Concentration control (the real goal: diversification, not gross risk level)
----------------------------------------------------------------------------
Primary concern is CONCENTRATION — dollars working across genuinely uncorrelated
setups, not the same directional bet expressed through several instruments.
Three layered guards, applied each scan:

1. **One position per instrument.**

2. **Correlated-asset bucket.** XAU and XAG are the same precious-metals bet —
   they share the ``"metal"`` bucket and at most ONE metals position may be open
   at a time.

3. **Net directional concentration cap (notional).** Each open position
   contributes its USD notional to its base currency (signed by direction) and
   the opposite to its quote currency. No single currency's |net directional
   exposure| may exceed ``CONCENTRATION_CAP_PCT`` (≈33%) of total open notional —
   *but only when that currency is genuinely STACKED*, i.e. ≥2 open positions
   push it in the same direction. The stacking condition matters because every
   instrument here is a USD pair/metal, so USD is the only currency that can
   accumulate across positions (each non-USD currency appears in exactly one
   pair); without it the cap would wrongly fire on a lone position (100% of its
   own currencies) or on healthy offsetting pairs. Examples:
     - long EUR_USD + long GBP_USD → both short USD (2 same-direction
       contributors); the second is blocked once USD share > cap.
     - long USD_JPY + long USD_CHF + long USD_CAD → triple long USD; blocked.
     - long EUR_USD + long USD_JPY → USD offsets (one short, one long, net ≈0);
       NOT stacked, both run.

4. **Conviction-ranked selection.** When several pairs signal in the same scan,
   candidates are admitted greedily in descending ``conviction_score`` order, so
   the stronger of two correlated setups is taken and the weaker is dropped by
   the bucket/concentration guards — we add genuine diversification, not the
   same bet twice.

Cross-layer note (per coordinator): the forex layer persists ``entry_score``
(the conviction score used to enter) alongside each open position in its state
file so a FUTURE cross-layer portfolio manager can compare forex positions
against equity/futures positions for rotation decisions. That manager is NOT
built here — this layer only makes the data available. The same
conviction-score-per-position contract is intended to be exposed by every layer.

Operational model
------------------
- 15-minute scan cadence; each scan evaluates every instrument and may open
  multiple positions (subject to the concentration guards above).
- 30-second heartbeat for responsive poison-pill restart + clean EOD.
- Forex week: opens Sunday 17:00 ET, closes Friday 17:00 ET. Outside that window
  the bot idles (no scans) and logs the next open.
- EOD: flatten ALL open positions Friday 16:45 ET before the weekend close.
- Poison-pill restart: writes/reads ``.restart_requested`` (shared with the
  equities bot) — exits with code 1 so NSSM reloads.

Safety
------
- Practice endpoint is hard-enforced inside ``OANDABroker`` (never api-fxtrade).
- High-volatility hedge rule (CLAUDE.md): if an instrument's 30-day realised
  vol exceeds 60% annualised the entry is skipped (this bot cannot place the
  required simultaneous hedge). FX majors run ~5–12% vol and metals ~12–25%, so
  this is a guard rail, not an everyday gate.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

import psutil

import numpy as np
import pandas as pd

# ── Self-contained import path ────────────────────────────────────────────────
# Make first-party imports (forex_broker → config, poison_pill, forex_backtester)
# resolve from this file's directory regardless of the launcher's working
# directory. `python forex_bot.py` already prepends the script dir to sys.path,
# but `python -m forex_bot`, a wrapper, or a scheduled task with a different
# "Start In" would not — and a missing config import there would surface as a
# mysterious downstream 401 instead of a clean ImportError. Insert unconditionally
# (idempotent) before any project import.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# ── Project imports ───────────────────────────────────────────────────────────
from forex_broker import OANDABroker, OANDAError
from poison_pill import check_restart_trigger
from batture_time import now_et
try:
    from tools.batture_data_writer import write_batture_data_inc as _write_dashboard
except ImportError:  # graceful fallback if tools/ not on path
    def _write_dashboard(positions=None, equity=None, bot_name="FOREX"):  # type: ignore[misc]
        pass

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

SCAN_INTERVAL_S = 15 * 60         # 15-minute scan cadence
HEARTBEAT_S     = 30              # poison-pill / EOD check cadence
CANDLE_COUNT    = 260             # daily bars (> WARMUP_BARS=210 for EMA200)


# ── Instrument universe ─────────────────────────────────────────────────────--
@dataclass(frozen=True)
class Instrument:
    """A tradeable OANDA instrument and its currency decomposition.

    `bucket` groups correlated instruments that must not double-up: the two
    precious metals share the "metal" bucket (XAU/XAG move together); each FX
    major is its own bucket. `is_metal` also gates the DXY inverse-correlation
    filter (precious metals only).
    """
    oanda:  str       # OANDA notation, e.g. "EUR_USD" — canonical key everywhere
    base:   str       # base currency (long = +1 exposure)
    quote:  str       # quote currency (long = -1 exposure)
    kind:   str       # "metal" | "fx"
    bucket: str       # correlation bucket — "metal" for XAU/XAG, else the symbol

    @property
    def is_metal(self) -> bool:
        return self.kind == "metal"


# Majors only. XAU_USD first to preserve the original single-instrument priority.
INSTRUMENTS: List[Instrument] = [
    Instrument("XAU_USD", "XAU", "USD", "metal", "metal"),
    Instrument("EUR_USD", "EUR", "USD", "fx",    "EUR_USD"),
    Instrument("GBP_USD", "GBP", "USD", "fx",    "GBP_USD"),
    Instrument("USD_JPY", "USD", "JPY", "fx",    "USD_JPY"),
    Instrument("AUD_USD", "AUD", "USD", "fx",    "AUD_USD"),
    Instrument("USD_CAD", "USD", "CAD", "fx",    "USD_CAD"),
    Instrument("USD_CHF", "USD", "CHF", "fx",    "USD_CHF"),
    Instrument("NZD_USD", "NZD", "USD", "fx",    "NZD_USD"),
    Instrument("XAG_USD", "XAG", "USD", "metal", "metal"),
]

_BY_OANDA: Dict[str, Instrument] = {i.oanda: i for i in INSTRUMENTS}

# OANDA price precision (decimal places) per instrument. SL/TP prices that carry
# more precision than the instrument allows are rejected by OANDA, so the bot
# rounds to these before sending the order (the broker's defensive round(,5) is
# then a no-op for values already at instrument precision). Default 5.
PRICE_PRECISION: Dict[str, int] = {
    "EUR_USD": 5, "GBP_USD": 5, "AUD_USD": 5, "NZD_USD": 5,
    "USD_CAD": 5, "USD_CHF": 5,
    "USD_JPY": 3,
    "XAU_USD": 3, "XAG_USD": 3,
}

# Concentration cap: no single STACKED currency may exceed this share of total
# open notional (see module docstring, guard #3). ~1/3 keeps the book spread
# across at least three genuinely independent directional bets.
#
# NB calibration caveat: this cap is measured in notional, which is only
# meaningful once per-instrument sizing is correct. Live sizing is still the
# gold-calibrated oz stub (item 18 in agents/human_action_required.md), under
# which XAU notional dwarfs FX notional — so the cap's numeric effect on a mixed
# book must be re-validated alongside the sizing fix in the N-015 backtest. The
# *logic* (stacking-aware net directional concentration) is sizing-independent
# and correct as written; only the 0.33 threshold is sizing-coupled.
CONCENTRATION_CAP_PCT = 0.33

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


# ── Geopolitical spike detection ──────────────────────────────────────────────
GEO_SPIKE_THRESH       = 0.020   # +2.0% daily gold return = geopolitical shock
GEO_SPIKE_WINDOW_BARS  = 4       # override window duration (daily bars)


def _in_spike_window(
    daily: pd.DataFrame,
    thresh: float = GEO_SPIKE_THRESH,
    window: int = GEO_SPIKE_WINDOW_BARS,
) -> bool:
    """True if the instrument has had a geopolitical spike (>= +`thresh` 1-bar
    return) in the last `window` bars.

    Generalized from the gold-only `_gold_in_spike_window` (FOREX-G001). During
    an acute geopolitical shock, safe-haven / supply-shock demand drives price
    regardless of the usual trend-following or DXY filters — the normal
    correlation decouples. The window stays open for `window` bars so that both
    the spike-day entry and the continuation bars are allowed through.

    Backtest confirmed for gold (2020-2026 OOS): 58 override trades, mean +1.70%
    5d return, 77.6% win rate. Walk-forward gates: all three PASS.
    """
    if daily is None or len(daily) < 2:
        return False
    rets = daily["Close"].pct_change().dropna()
    recent = rets.iloc[-window:]
    return bool((recent >= thresh).any())


def _in_reversal_window(
    daily: pd.DataFrame,
    spike_thresh: float = GEO_SPIKE_THRESH,
    rev_thresh: float = 0.010,
    spike_window: int = GEO_SPIKE_WINDOW_BARS,
    rev_window: int = 3,
) -> bool:
    """True when a post-spike mean-reversion drop is underway.

    The asymmetry of geopolitical events: price spikes UP on the shock, then
    mean-reverts DOWN as the premium bleeds out. This detector catches that
    drop so a SHORT can be taken even though the daily/weekly trend is still
    nominally UP (it lags the spike).

    Returns True when BOTH:
      - a spike (>= +`spike_thresh` 1-bar return) occurred in the last
        `spike_window` bars (delegated to `_in_spike_window`), AND
      - within the last `rev_window` bars price has dropped >= `rev_thresh`
        from the local high in that window:
        (high - current_close) / high >= rev_thresh.
    """
    if daily is None or len(daily) < 2:
        return False
    if not _in_spike_window(daily, thresh=spike_thresh, window=spike_window):
        return False
    closes = daily["Close"].dropna()
    if len(closes) < 1:
        return False
    recent = closes.iloc[-rev_window:]
    local_high = float(recent.max())
    if local_high <= 0:
        return False
    current_close = float(closes.iloc[-1])
    return bool((local_high - current_close) / local_high >= rev_thresh)


# ── State persistence ─────────────────────────────────────────────────────────
def _default_state() -> dict:
    # positions: {oanda: {side, entry_score, entry_date, entry_price, units}} —
    # the per-position conviction record consumed by the future cross-layer PM.
    return {"last_signal_date": {}, "positions": {}}


def _load_state() -> dict:
    """Load persisted state, normalising the per-instrument maps.

    Older single-instrument state stored ``last_signal_date`` as a scalar; any
    non-dict value (and a missing ``positions`` map) is reset to an empty map.
    """
    try:
        if STATE_FILE.exists():
            st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if not isinstance(st, dict):
                return _default_state()
            if not isinstance(st.get("last_signal_date"), dict):
                st["last_signal_date"] = {}
            if not isinstance(st.get("positions"), dict):
                st["positions"] = {}
            return st
    except Exception as exc:
        logger.warning("state load failed: %s", exc)
    return _default_state()


def _save_state(state: dict) -> None:
    try:
        tmp = STATE_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")
        tmp.replace(STATE_FILE)
    except Exception as exc:
        logger.error("state save failed: %s", exc)


# ── Conviction score (pure — unit-tested) ─────────────────────────────────────
def conviction_score(row, sig: str) -> float:
    """Entry conviction for a signalled bar: ATR-normalised trend strength.

    Combines three with-trend components, each scaled by ATR so instruments of
    different price levels are comparable:
      - crossover momentum   (EMA9 − EMA21) / ATR
      - intermediate slope   (EMA21 − EMA50) / ATR
      - anchor distance      (Close − EMA200) / ATR
    Sign-flipped for shorts so a strong with-trend setup always scores high.
    Higher = stronger. This is the score persisted as ``entry_score`` and used
    to rank competing correlated signals.

    Heuristic — the *formula* (not the gates) is new and is queued for
    validation in the N-015 forex backtest; the gates that decide whether a
    trade is allowed at all are unchanged from the backtester.
    """
    atr = float(row.get("atr14", 0.0) or 0.0)
    if atr <= 0 or not np.isfinite(atr):
        return 0.0
    try:
        mom    = (float(row["ema9"])  - float(row["ema21"]))  / atr
        slope  = (float(row["ema21"]) - float(row["ema50"]))  / atr
        anchor = (float(row["Close"]) - float(row["ema200"])) / atr
    except (KeyError, TypeError, ValueError):
        return 0.0
    if sig == "SHORT":
        mom, slope, anchor = -mom, -slope, -anchor
    score = mom + slope + anchor
    if not np.isfinite(score):
        return 0.0
    return round(float(score), 4)


# ── Notional + concentration helpers (pure — unit-tested) ─────────────────────
def position_notional_usd(inst: Instrument, units: float, price: float) -> float:
    """Approximate USD notional of a position.

    USD-quote pairs/metals (EUR_USD … XAU_USD): |units| × price (base units × $).
    USD-base pairs (USD_JPY/USD_CAD/USD_CHF): |units| (already USD units).
    """
    u = abs(float(units or 0))
    if inst.quote == "USD":
        return u * float(price or 0)
    if inst.base == "USD":
        return u
    return u * float(price or 0)   # no non-USD crosses in this universe


def _entry_notional(entry: dict) -> float:
    inst = _BY_OANDA.get(entry["symbol"])
    if inst is None:
        return 0.0
    return position_notional_usd(inst, entry.get("qty", 0), entry.get("price", 0))


def concentration_breach(book: List[dict], candidate: dict) -> Optional[str]:
    """Return a reason if adding `candidate` over-concentrates one of its
    currencies, else None.

    Only the candidate's own base/quote currencies can newly breach (adding the
    candidate changes only those two net exposures). A currency breaches when it
    is STACKED — ≥2 positions push it the same direction — AND its |net
    directional notional| exceeds ``CONCENTRATION_CAP_PCT`` of total open
    notional. The stacking requirement prevents false positives from a lone
    position or from offsetting pairs (see module docstring guard #3).

    `book` / `candidate` entries are dicts: {symbol, side('long'|'short'), qty, price}.
    """
    cand_inst = _BY_OANDA.get(candidate["symbol"])
    if cand_inst is None:
        return None
    entries = list(book) + [candidate]
    total = sum(_entry_notional(e) for e in entries)
    if total <= 0:
        return None

    for ccy in (cand_inst.base, cand_inst.quote):
        net = 0.0
        pos_contrib = neg_contrib = 0
        for e in entries:
            inst = _BY_OANDA.get(e["symbol"])
            if inst is None:
                continue
            notional = _entry_notional(e)
            side_sign = 1 if str(e.get("side", "")).lower() == "long" else -1
            if inst.base == ccy:
                contrib = side_sign            # long base → +base
            elif inst.quote == ccy:
                contrib = -side_sign           # long pair → -quote
            else:
                continue
            net += contrib * notional
            if contrib > 0:
                pos_contrib += 1
            elif contrib < 0:
                neg_contrib += 1

        stacked = max(pos_contrib, neg_contrib) >= 2
        share = abs(net) / total
        if stacked and share > CONCENTRATION_CAP_PCT:
            n = max(pos_contrib, neg_contrib)
            return (f"{ccy} net directional concentration {share:.0%} > "
                    f"{CONCENTRATION_CAP_PCT:.0%} (stacked across {n} positions)")
    return None


# ── The bot ───────────────────────────────────────────────────────────────────
class ForexBot:
    def __init__(self) -> None:
        self.broker = OANDABroker(practice=True)   # practice hard-enforced
        self.state  = _load_state()
        self._last_scan_mono = 0.0
        self._closed_logged  = False
        # In-memory dedup so a persistent (daily-bar) signal that is blocked by a
        # transient concentration/bucket guard logs once per instrument per day,
        # not every 15-minute cycle. Not persisted — the block is transient.
        self._blocked_logged: Dict[str, str] = {}
        logger.info(
            "ForexBot init — connected=%s equity=%.2f instruments=%d",
            self.broker.connected, self.broker.equity, len(INSTRUMENTS),
        )

    # -- Data -----------------------------------------------------------------
    def _fetch_prepared(self, inst: Instrument) -> Optional[pd.DataFrame]:
        """Daily candles → backtester-prepared DataFrame (completed bars only)."""
        try:
            candles = self.broker.get_candles(inst.oanda, granularity="D", count=CANDLE_COUNT)
        except Exception as exc:
            logger.warning("%s candle fetch failed: %s", inst.oanda, exc)
            return None
        if candles is None or candles.empty or len(candles) < WARMUP_BARS + 5:
            logger.warning("%s insufficient candles: %s",
                           inst.oanda, 0 if candles is None else len(candles))
            return None

        # OANDA returns lowercase columns + a possibly-forming final candle.
        df = candles.rename(columns={
            "open": "Open", "high": "High", "low": "Low",
            "close": "Close", "volume": "Volume",
        }).set_index("time").sort_index()
        df = df.iloc[:-1]                            # drop the still-forming bar
        daily, _ = prepare_gold(df)                 # generic daily indicator prep
        return daily

    @staticmethod
    def _realized_vol(daily: pd.DataFrame, window: int = 21) -> float:
        """Annualised realised vol of daily close returns over `window` bars."""
        rets = daily["Close"].pct_change().dropna().tail(window)
        if len(rets) < 5:
            return 0.0
        return float(rets.std() * np.sqrt(252))

    # -- Position helpers -----------------------------------------------------
    def _open_positions(self) -> Dict[str, dict]:
        """Open positions keyed by OANDA instrument (qty != 0 only)."""
        out: Dict[str, dict] = {}
        try:
            for p in self.broker.get_positions():
                if abs(float(p.get("qty", 0) or 0)) > 0:
                    out[p.get("symbol")] = p
        except Exception as exc:
            logger.warning("get_positions failed: %s", exc)
        return out

    def _reconcile_positions(self, open_positions: Dict[str, dict]) -> None:
        """Drop persisted conviction records for instruments no longer open."""
        stale = [k for k in self.state.get("positions", {}) if k not in open_positions]
        if stale:
            for k in stale:
                self.state["positions"].pop(k, None)
            _save_state(self.state)

    @staticmethod
    def _book_entry(symbol: str, side: str, qty: float, price: float) -> dict:
        return {"symbol": symbol, "side": side, "qty": qty, "price": price}

    def _open_book(self, open_positions: Dict[str, dict]) -> List[dict]:
        """Normalise broker positions into concentration-guard `book` entries."""
        book: List[dict] = []
        for sym, p in open_positions.items():
            if sym not in _BY_OANDA:
                continue
            book.append(self._book_entry(
                sym, str(p.get("side", "")).lower(),
                abs(float(p.get("qty", 0) or 0)),
                float(p.get("avg_entry_price", 0) or 0),
            ))
        return book

    def _dedup_log(self, oanda: str, today, message: str) -> None:
        if self._blocked_logged.get(oanda) != str(today):
            logger.info(message)
            self._blocked_logged[oanda] = str(today)

    # -- Scan / entry ---------------------------------------------------------
    def scan(self) -> None:
        """One strategy evaluation across the whole universe.

        Pass 1 collects every gated-pass candidate with its conviction score.
        Pass 2 admits them greedily in descending conviction order, enforcing the
        correlated-bucket and net-directional-concentration guards — so the
        strongest of competing correlated setups wins and the rest are dropped.
        """
        open_positions = self._open_positions()
        self._reconcile_positions(open_positions)

        # ── Pass 1: gather candidates that clear every single-name gate ──────
        candidates = []   # (score, inst, sig, last, today)
        for inst in INSTRUMENTS:
            if inst.oanda in open_positions:
                continue

            daily = self._fetch_prepared(inst)
            if daily is None:
                continue

            sigs = generate_signals(daily)
            i    = len(daily) - 1                   # last completed bar
            sig  = sigs.iloc[i]
            last = daily.iloc[i]
            today = daily.index[i].date()

            if sig not in ("LONG", "SHORT"):   # covers None, NaN, "", any non-direction
                continue
            if str(self.state["last_signal_date"].get(inst.oanda)) == str(today):
                continue

            reason = self._gate(inst, sig, last, daily, sigs, i, today)
            if reason:
                logger.info("scan: %s %s %s blocked — %s",
                            inst.oanda, today, sig, reason)
                self.state["last_signal_date"][inst.oanda] = str(today)
                _save_state(self.state)
                continue

            candidates.append((conviction_score(last, sig), inst, sig, last, today))

        if not candidates:
            return

        # ── Pass 2: greedy admission, strongest conviction first ─────────────
        candidates.sort(key=lambda c: c[0], reverse=True)
        book = self._open_book(open_positions)
        metal_open = any(_BY_OANDA[e["symbol"]].is_metal for e in book)

        for score, inst, sig, last, today in candidates:
            # Correlated-asset bucket: at most one precious-metals position.
            if inst.is_metal and metal_open:
                self._dedup_log(
                    inst.oanda, today,
                    f"scan: {inst.oanda} {today} {sig} blocked — precious-metals "
                    f"bucket already open (XAU/XAG correlated)")
                continue

            priced = self._price_and_units(inst)
            if priced is None:
                continue
            price, signed, units, equity = priced

            cand = self._book_entry(
                inst.oanda, "long" if sig == "LONG" else "short", units, price)
            breach = concentration_breach(book, cand)
            if breach:
                self._dedup_log(
                    inst.oanda, today,
                    f"scan: {inst.oanda} {today} {sig} blocked — {breach}")
                continue

            if self._enter(inst, sig, last, today, price, signed, equity, score):
                book.append(cand)
                if inst.is_metal:
                    metal_open = True

    def _gate(self, inst: Instrument, sig, last, daily, sigs, i, today) -> Optional[str]:
        """Return a block reason string, or None if the trade is allowed."""
        if is_blackout(today):
            return "news/Friday blackout"

        # NOTE (FOREX-G002): a generalized geopolitical spike/reversal bypass was
        # prototyped here (spike→LONG and reversal→SHORT bypass trend-alignment).
        # It was TESTED_REJECTED on the source-of-truth backtester: the bypass is
        # metrics-neutral on XAU_USD (0 new trades, OOS Sharpe unchanged at 0.907,
        # < the KAIZEN ×1.05 gate). Reason: the EMA200 anchor (below) runs before
        # any bypass, so a post-spike SHORT — taken while price is still above
        # EMA200 — is rejected by the anchor; and bypassed spike-LONGs are still
        # caught by the second-touch filter. The detectors `_in_spike_window` /
        # `_in_reversal_window` are retained for future use (e.g. a reversal path
        # that also relaxes the EMA200 anchor — needs its own backtest + sign-off).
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

        # DXY inverse-correlation filter — precious metals only. The thesis
        # (USD strength suppresses gold/silver) does not transfer to the FX
        # majors without a base/quote-aware reformulation, which would change
        # the (backtested) strategy; that is queued for research, not applied
        # here.
        # OVERRIDE: if gold has had a geopolitical spike (>= +2% 1-bar return)
        # in the last GEO_SPIKE_WINDOW_BARS bars, bypass the DXY filter.
        # Rationale: in acute geopolitical shocks, safe-haven demand drives gold
        # regardless of DXY direction (causality: event → gold, not DXY → gold).
        # The 4-bar window self-expires; trend-following resumes automatically.
        if inst.is_metal:
            dxy = get_dxy_trend_live()
            in_spike_window = _in_spike_window(daily)
            if in_spike_window:
                logger.info(
                    "scan: %s geo spike window active — DXY filter bypassed "
                    "(gold +%.0f%%+ in last %d bars)",
                    inst.oanda, GEO_SPIKE_THRESH * 100, GEO_SPIKE_WINDOW_BARS,
                )
            elif sig == "LONG" and dxy == "UP":
                return "DXY uptrend blocks metal longs"
            elif sig == "SHORT" and dxy == "DOWN":
                return "DXY downtrend blocks metal shorts"

        if not has_second_touch(sigs, i, sig):
            return "no second touch (first approach)"

        vol = self._realized_vol(daily)
        if vol > MAX_REALIZED_VOL:
            return f"realised vol {vol:.0%} > {MAX_REALIZED_VOL:.0%} (hedge required)"

        return None

    def _price_and_units(self, inst: Instrument):
        """Fetch live price and compute signed units. Returns
        (price, signed_units, abs_units, equity) or None on failure.
        """
        try:
            price = self.broker.get_price(inst.oanda)["mid"]
        except Exception as exc:
            logger.warning("%s price fetch failed: %s — skip entry", inst.oanda, exc)
            return None
        if not price or price <= 0:
            return None

        equity = self.broker.equity or 0.0
        try:
            acct = self.broker.get_account()
            equity = acct.get("equity", equity) or equity
        except Exception:
            pass

        lots  = get_lot_size(equity)
        units = self.broker.lots_to_units(lots)
        return price, units, units, equity

    def _enter(self, inst: Instrument, sig: str, last, today,
               price: float, signed_units: int, equity: float, score: float) -> bool:
        """Place the entry order (signed_units already directional? no — we sign
        here). Returns True on a successful fill/placement and records the
        per-position conviction (entry_score) in state.
        """
        atr = float(last.get("atr14", np.nan))
        if not np.isfinite(atr) or atr <= 0:
            logger.warning("scan: %s ATR unavailable — skip entry", inst.oanda)
            return False

        ndp = PRICE_PRECISION.get(inst.oanda, 5)
        stop_d = atr * ATR_STOP_MULT
        if sig == "LONG":
            sl, tp = price - stop_d, price + stop_d * RR_MIN
        else:
            sl, tp = price + stop_d, price - stop_d * RR_MIN
        sl, tp = round(sl, ndp), round(tp, ndp)

        signed = signed_units if sig == "LONG" else -signed_units

        logger.info(
            "ENTER %s %s @ %.5f | SL %.5f TP %.5f | %d units | ATR %.5f "
            "equity %.0f conviction %.3f",
            sig, inst.oanda, price, sl, tp, signed, atr, equity, score,
        )
        try:
            res = self.broker.place_market_order(inst.oanda, signed, stop_loss=sl, take_profit=tp)
            logger.info("order placed: %s id=%s status=%s fill=%s",
                        inst.oanda, res.get("id"), res.get("status"),
                        res.get("filled_avg_price"))
            self.state["last_signal_date"][inst.oanda] = str(today)
            # Cross-layer contract: persist the conviction record per position.
            self.state["positions"][inst.oanda] = {
                "side":        "long" if sig == "LONG" else "short",
                "entry_score": score,
                "entry_date":  str(today),
                "entry_price": price,
                "units":       signed,
            }
            _save_state(self.state)
            return True
        except OANDAError as exc:
            logger.error("%s order rejected: %s", inst.oanda, exc)
        except Exception as exc:
            logger.error("%s order error: %s", inst.oanda, exc)
        return False

    # -- EOD ------------------------------------------------------------------
    def eod_close(self) -> None:
        """Flatten every open position before the weekend close."""
        open_positions = self._open_positions()
        if not open_positions:
            return
        logger.info("EOD: flattening %d position(s) before weekend close",
                    len(open_positions))
        for oanda in list(open_positions):
            try:
                self.broker.close_position(oanda)
                logger.info("EOD: %s flattened", oanda)
                self.state["positions"].pop(oanda, None)
            except Exception as exc:
                logger.error("EOD close failed for %s: %s", oanda, exc)
        _save_state(self.state)

    # -- Dashboard heartbeat --------------------------------------------------
    def _update_dashboard(self) -> None:
        """Write a fresh LastUpdate + current OANDA positions to BattureData.inc.

        Called after every scan cycle and after EOD flatten so the Rainmeter
        widget never goes stale when this bot is the active layer.  Always
        silent — any failure is caught inside write_batture_data_inc.
        """
        try:
            open_pos = self._open_positions()
            equity   = self.broker.equity or None
            _write_dashboard(positions=open_pos, equity=equity, bot_name="FOREX")
        except Exception as exc:  # noqa: BLE001
            logger.debug("_update_dashboard: %s", exc)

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
                        self._update_dashboard()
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
                        self._update_dashboard()
            else:
                if not self._closed_logged:
                    nxt = next_market_open(et)
                    logger.info("FX market closed (%s ET) — idling until %s ET",
                                et.strftime("%a %H:%M"), nxt.strftime("%a %H:%M"))
                    self._closed_logged = True

            time.sleep(HEARTBEAT_S)


# ── Single-instance lock (PID lockfile) ───────────────────────────────────────
def _pid_alive(pid: int) -> bool:
    """True only if *pid* is a live python process running forex_bot.

    A bare ``psutil.pid_exists()`` check is insufficient: after a hard restart
    (NSSM kill, crash) the OS frequently recycles the dead daemon's PID onto an
    unrelated process. Treating that recycled PID as "alive" makes the bot
    refuse to start indefinitely — the bug this guard fixes. We therefore
    confirm the process is (a) python and (b) actually running ``forex_bot``
    before declaring the lock genuinely held; anything else is stale and the
    caller reclaims it.

    Conservatism on the unreadable case: if the process is too privileged to
    introspect (``AccessDenied`` — e.g. a LocalSystem NSSM service instance) we
    treat it as alive, because refusing here is far cheaper than the
    double-instance hazard of two daemons trading the same account.
    """
    if pid <= 0:
        return False
    try:
        proc = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return False
    except Exception:
        # Unexpected psutil failure — fall back to the bare existence check.
        return psutil.pid_exists(pid)

    try:
        name = (proc.name() or "").lower()
    except psutil.NoSuchProcess:
        return False
    except psutil.AccessDenied:
        return True   # privileged (possibly our own service) — do not reclaim

    if "python" not in name:
        return False  # PID recycled onto a non-python process — stale, reclaim

    # A python process — make sure it is *our* daemon and not, say, the equities
    # bot that happens to hold a recycled PID.
    try:
        cmdline = " ".join(proc.cmdline()).lower()
    except (psutil.AccessDenied, psutil.NoSuchProcess, Exception):
        return True   # cannot read args but it is python — be conservative
    return "forex_bot" in cmdline


def _acquire_single_instance_lock() -> bool:
    """Acquire the PID lockfile. Returns False if another live instance holds it.

    If the lockfile contains a PID that is not a live forex_bot python process
    (stale — the previous process crashed/was killed, or its PID was recycled
    onto an unrelated process), the stale file is silently removed and startup
    continues normally. Only exits early when the recorded PID is a genuinely
    live forex_bot instance.
    """
    if PID_FILE.exists():
        try:
            existing = int(PID_FILE.read_text(encoding="utf-8").strip())
        except (ValueError, OSError):
            existing = None
        if existing and existing != os.getpid() and _pid_alive(existing):
            logger.warning("Already running (PID %d), exiting.", existing)
            return False
        # Stale lockfile — owner process is gone or not us. Delete it silently
        # before writing our own PID so there is no window where the file holds
        # a dead/foreign PID that a concurrent startup could mis-read.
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
