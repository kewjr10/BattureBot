#!/usr/bin/env python
"""
morning_conviction_scan.py -- PLAN-WRITING tool for BattureBot.

Builds a high-conviction next-session trading plan across the equity layer and
the OANDA forex/metals layer, classifies each pick as INTRADAY or SWING, sizes
it accordingly, and writes a dated plan to ``plans/trading_plan_<date>.md``.

INTRADAY vs SWING model
-----------------------
- Every pick is tagged INTRADAY or SWING. INTRADAY is the PRIMARY framework:
  the position is held only within the cash session and flattened by 15:30 ET
  via a TRAILING STOP, so overnight capital stays free for the forex/futures
  layers. SWING is a genuine multi-day trend entry (strong confluence + a >3%
  stop cushion) held across sessions toward a 12% take-profit.
- The expected INTRADAY directional move is a CONSERVATIVE fraction of the
  daily ATR (0.35 x ATR), NOT the full ATR and NOT the distance to the 12% TP.
  A favorable 0.5 x ATR scenario is reported alongside it.
- INTRADAY sizing targets ~$500 gross at 0.35 x ATR, then is hard-capped by a
  2% per-trade risk cap AND a 20% notional/concentration cap (MIN of all).
- SWING sizing keeps the existing risk-based geometry toward the 12% TP.

CRITICAL SAFETY INVARIANT
-------------------------
This tool NEVER places, cancels, or modifies any broker order. It only READS
account state (Alpaca equity, OANDA NAV) and market data (Stooq daily CSVs,
OANDA candles/pricing) and WRITES a markdown plan + a one-line log entry.
There is no order-placement code path anywhere in this file.

Data caveats (honest labelling)
-------------------------------
- Equity data is DAILY Stooq CSVs -- there is NO intraday minute data, so the
  "first-30-min ATR" the original spec asked for does not exist. We use the
  DAILY ATR(14) as an expected-move PROXY and label it as such everywhere.
- Equity entries are the last DAILY CLOSE (labelled), not a live pre-market
  quote. Forex entries are the current OANDA mid (labelled live) when the
  practice API is reachable, else the last daily close (labelled).
- Generated 2026-06-15 evening off close data; plan is for the next session.

Usage
-----
    python tools/morning_conviction_scan.py --dry-run

``--dry-run`` is currently the only supported mode; it computes everything,
prints the plan to stdout, and writes the plan file. (There is intentionally
no non-dry-run mode that does anything different -- no orders, ever.)
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

# Repo root = parent of this tools/ directory
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

log = logging.getLogger("morning_conviction_scan")

# ---------------------------------------------------------------------------
# Tunables
# ---------------------------------------------------------------------------
TARGET_GROSS_PNL = 500.0     # $ gross P&L we *aim* for at the target
MAX_RISK_PCT     = 0.02      # hard cap: risk at stop <= 2% of account equity
TOP_PICKS        = 2         # final plan size (1-2)

# "Normal lot" caps -- a sane structural ceiling so a single name can't dominate.
EQUITY_MAX_NOTIONAL_PCT = 0.20   # <= 20% of equity notional per equity/intraday pick
FX_MAX_LOTS             = 1.0    # <= 1.0 lot (=100 units) per forex pick

# ---------------------------------------------------------------------------
# INTRADAY vs SWING model
# ---------------------------------------------------------------------------
# CRITICAL: ATR(14) is the average DAILY RANGE, not the directional capture in a
# single session. Modelling one session's expected directional move as the full
# ATR (or worse, the distance to a 12% swing TP) massively overstates intraday
# P&L. We therefore use a conservative fraction of ATR as the expected INTRADAY
# directional move, and a slightly larger fraction as a "favorable" scenario for
# reporting only.
INTRADAY_MOVE_FRAC   = 0.35   # conservative expected intraday directional move (x ATR)
INTRADAY_FAVOR_FRAC  = 0.50   # favorable-scenario intraday move for reporting (x ATR)

# A pick is a genuine multi-day SWING entry only when BOTH hold:
#   - stop cushion (entry - stop)/entry > SWING_MIN_STOP_CUSHION (room for a
#     multi-day hold without getting stopped on noise), AND
#   - the full SWING confluence is strong (>= SWING_MIN_CONFLUENCE on the
#     7.80-threshold scale / all gates passed).
# Everything else is treated as INTRADAY (the PRIMARY framework): held only
# within the session and flattened by INTRADAY_TIME_EXIT_ET via a trailing stop,
# so overnight capital stays free for the forex/futures layers.
SWING_MIN_STOP_CUSHION = 0.03   # (entry-stop)/entry must exceed 3%
SWING_MIN_CONFLUENCE   = 7.80   # SWING entry threshold (confluence score)
INTRADAY_TIME_EXIT_ET  = "15:30 ET"   # hard time-exit for intraday positions

# Forex majors/metals to score (OANDA notation)
FX_INSTRUMENTS = ["EUR_USD", "USD_JPY", "GBP_USD", "USD_CAD", "XAU_USD", "XAG_USD"]

# Pip value / contract conventions for the forex layer.
#   - For USD-quoted pairs (EUR_USD, GBP_USD, USD_CAD*) and metals, P&L in USD
#     for a long of N units is approximately N * (exit - entry) in quote terms;
#     we approximate per-unit USD P&L as units * price_move for USD-quote pairs
#     and metals (XAU/XAG quoted in USD), and convert for JPY/CAD-quote pairs.
# This is an approximation suitable for PLAN sizing, clearly labelled as such.

# OPTIONAL hard override for the plan date. Leave None to compute the next
# trading day dynamically (see resolve_plan_date). It may be set via the
# MORNING_PLAN_DATE env var or the --date CLI flag; an explicit value here also
# wins. Format: YYYY-MM-DD.
DATE_OVERRIDE: Optional[str] = None

# US equity cash session close (Eastern). After this we roll to the next
# session. We compute "today" in the local clock; this tool runs as a normal
# script (not a sandbox) so datetime.now()/date.today() are valid here.
_MARKET_CLOSE = dtime(16, 0)


def _next_weekday(d: date) -> date:
    """Return the next Mon-Fri date strictly after ``d`` (skips Sat/Sun)."""
    nd = d + timedelta(days=1)
    while nd.weekday() >= 5:  # 5=Sat, 6=Sun
        nd += timedelta(days=1)
    return nd


def resolve_plan_date(override: Optional[str] = None) -> str:
    """Compute the plan date (YYYY-MM-DD) as the next trading day from now.

    Logic:
      - If an explicit override is given (CLI --date, env MORNING_PLAN_DATE, or
        the module-level DATE_OVERRIDE constant), honor it verbatim.
      - Otherwise: if today is a weekday and it's before the market close, the
        plan is for TODAY. If it's a weekday at/after close, or a weekend, the
        plan is for the NEXT weekday (Fri-after-close / Sat / Sun -> Monday).

    Holidays are not modelled (no exchange-calendar dependency); a holiday will
    simply produce a plan dated to that weekday, which is acceptable for a
    plan-only artifact.
    """
    if override:
        return override
    # The 16:00 close is an Eastern-time concept; key the cutoff off ET, not the
    # host's local clock (this box runs Central) so an after-ET-close evening run
    # correctly rolls to the next session instead of re-dating to today.
    try:
        from zoneinfo import ZoneInfo
        now = datetime.now(ZoneInfo("America/New_York"))
    except Exception:
        now = datetime.now()
    today = now.date()
    if today.weekday() < 5 and now.time() < _MARKET_CLOSE:
        # Trading weekday, still before the close -> plan for today.
        return today.isoformat()
    # Weekend, or a weekday at/after the close -> next weekday.
    return _next_weekday(today).isoformat()


def _gen_note(date_str: str) -> str:
    """Human note describing when the plan was generated and its target session."""
    return (
        f"Generated {datetime.now().isoformat(timespec='minutes')} off close data; "
        f"plan is for the {date_str} session."
    )


# ===========================================================================
# Forex helpers
# ===========================================================================
def _ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False).mean()


def _atr(df: pd.DataFrame, period: int = 14) -> float:
    """Wilder-ish ATR on a candle DataFrame (columns: high, low, close)."""
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    close = df["close"].astype(float)
    prev_close = close.shift(1)
    tr = pd.concat(
        [(high - low), (high - prev_close).abs(), (low - prev_close).abs()],
        axis=1,
    ).max(axis=1)
    atr = tr.rolling(period).mean()
    val = float(atr.iloc[-1]) if len(atr) and np.isfinite(atr.iloc[-1]) else np.nan
    return val


def _trend_score(df: pd.DataFrame) -> Optional[int]:
    """+1 bullish EMA20>EMA50, -1 bearish EMA20<EMA50, 0 flat; None if insufficient."""
    if df is None or len(df) < 55:
        return None
    close = df["close"].astype(float)
    e20 = _ema(close, 20).iloc[-1]
    e50 = _ema(close, 50).iloc[-1]
    if not (np.isfinite(e20) and np.isfinite(e50)):
        return None
    if e20 > e50:
        return 1
    if e20 < e50:
        return -1
    return 0


def _quote_currency(instrument: str) -> str:
    return instrument.split("_")[-1] if "_" in instrument else "USD"


def _per_unit_usd_pnl(instrument: str, price_move: float, mid: float) -> float:
    """Approximate USD P&L per 1 unit for a given absolute price move.

    - USD quote (EUR_USD, GBP_USD, XAU_USD, XAG_USD): 1 unit moves $price_move.
    - JPY quote (USD_JPY): P&L in JPY = units*move; convert /mid (USD/JPY) -> USD.
    - CAD quote (USD_CAD): P&L in CAD = units*move; convert /mid (USD/CAD) -> USD.
    All approximate, for plan sizing only.
    """
    quote = _quote_currency(instrument)
    if quote == "USD":
        return price_move
    # quote is JPY or CAD: per-unit P&L is in quote ccy; divide by mid (USD/quote)
    if mid and mid > 0:
        return price_move / mid
    return price_move


def scan_forex(geo: dict) -> List[dict]:
    """Score the forex/metals instruments. Returns list of candidate dicts.

    Each candidate: instrument, direction, entry(+label), mid_or_close,
    atr (daily, proxy expected move), stop, target, score(confidence 0-1),
    expected_move(abs price), source_live(bool), notes(list).
    Degrades gracefully: if OANDA is unreachable, returns [] with a note via log.
    """
    candidates: List[dict] = []
    try:
        from forex_broker import OANDABroker, OANDAError  # noqa: F401
    except Exception as exc:  # import / dependency failure
        log.warning("forex layer unavailable (import): %s", exc)
        return candidates

    try:
        broker = OANDABroker(practice=True)
    except Exception as exc:
        log.warning("forex layer unavailable (broker init): %s", exc)
        return candidates

    if not getattr(broker, "connected", False):
        log.warning("OANDA broker constructed but not connected (practice API down?).")
        # We still try per-instrument; each call is wrapped.

    # Geo alignment: a closed Hormuz / active UKMTO advisory is a risk-on signal
    # for precious metals (XAU/XAG) -- bullish bias. Neutral for FX majors.
    hormuz_open = geo.get("hormuz_open", True)
    ukmto_active = geo.get("ukmto_advisory_active", False)
    metals_geo_bull = (hormuz_open is False) or bool(ukmto_active)

    for inst in FX_INSTRUMENTS:
        notes: List[str] = []
        try:
            daily = broker.get_candles(inst, granularity="D", count=120)
            h4 = broker.get_candles(inst, granularity="H4", count=200)
        except Exception as exc:
            log.warning("%s: candle fetch failed: %s", inst, exc)
            continue

        if daily is None or daily.empty or len(daily) < 55:
            log.warning("%s: insufficient daily candles", inst)
            continue

        d_trend = _trend_score(daily)
        h4_trend = _trend_score(h4)
        if d_trend is None:
            continue
        if h4_trend is None:
            h4_trend = 0
            notes.append("4H trend unavailable -> treated neutral")

        atr_daily = _atr(daily, 14)
        if not (atr_daily and np.isfinite(atr_daily) and atr_daily > 0):
            log.warning("%s: ATR unavailable", inst)
            continue

        last_close = float(daily["close"].iloc[-1])

        # Current mid (live) if reachable, else last daily close (labelled)
        mid = last_close
        source_live = False
        try:
            px = broker.get_price(inst)
            if px and px.get("mid"):
                mid = float(px["mid"])
                source_live = True
        except Exception as exc:
            notes.append("live mid unavailable -> using last daily close")
            log.info("%s: get_price failed, using close: %s", inst, exc)

        # Direction from daily trend; require 4H alignment for full confidence.
        if d_trend > 0:
            direction = "BUY"
        elif d_trend < 0:
            direction = "SELL"
        else:
            notes.append("daily EMA flat -> skipped")
            continue

        aligned_4h = (h4_trend > 0 and direction == "BUY") or (
            h4_trend < 0 and direction == "SELL"
        )

        # Composite confidence:
        #   base 0.4 for a daily trend direction
        #   +0.3 if 4H aligns with daily
        #   +0.15 ATR-quality (always present here)
        #   +/-0.15 geo alignment for metals
        conf = 0.40
        if aligned_4h:
            conf += 0.30
        else:
            notes.append("4H not aligned with daily -> lower confidence")
        conf += 0.15  # ATR present

        is_metal = inst in ("XAU_USD", "XAG_USD")
        if is_metal:
            if metals_geo_bull and direction == "BUY":
                conf += 0.15
                notes.append("geo risk-on (Hormuz closed / UKMTO advisory) supports metals long")
            elif metals_geo_bull and direction == "SELL":
                conf -= 0.15
                notes.append("geo risk-on conflicts with metals short")
        conf = max(0.0, min(conf, 1.0))

        # Stop = 1.5 x daily ATR (expected-move proxy); target = 2.5 x ATR
        stop_dist = 1.5 * atr_daily
        target_dist = 2.5 * atr_daily
        expected_move = target_dist  # abs price move used for sizing/P&L
        if direction == "BUY":
            stop = mid - stop_dist
            target = mid + target_dist
        else:
            stop = mid + stop_dist
            target = mid - target_dist

        candidates.append({
            "kind": "FOREX",
            "instrument": inst,
            "direction": direction,
            "entry": round(mid, 5),
            "entry_label": "live OANDA mid" if source_live else "last daily close",
            "source_live": source_live,
            "atr": atr_daily,
            "atr_label": "daily ATR(14) PROXY (no intraday FX bars used)",
            "stop": round(stop, 5),
            "target": round(target, 5),
            "stop_dist": stop_dist,
            "expected_move": expected_move,
            "score": round(conf, 3),
            "d_trend": d_trend,
            "h4_trend": h4_trend,
            "notes": notes,
        })

    return candidates, broker


# ===========================================================================
# Equity helpers (reuse morning_scan / backtester)
# ===========================================================================
def _alpaca_last_trade(symbol: str) -> Optional[float]:
    """Latest trade price from Alpaca's market-data API. None on any failure.

    Used to refresh equity entry prices off the live tape, because the Stooq
    daily CSVs can lag (observed ~3.5 weeks stale). Read-only.
    """
    try:
        import requests, config
        h = {"APCA-API-KEY-ID": getattr(config, "ALPACA_API_KEY", ""),
             "APCA-API-SECRET-KEY": getattr(config, "ALPACA_SECRET_KEY", "")}
        r = requests.get(
            f"https://data.alpaca.markets/v2/stocks/{symbol}/trades/latest",
            headers=h, timeout=10)
        if r.status_code >= 300:
            return None
        p = (r.json().get("trade") or {}).get("p")
        return float(p) if p else None
    except Exception:
        return None


def scan_equities() -> List[dict]:
    """Source SWING candidates via morning_scan internals. Returns candidate dicts.

    Degrades gracefully: any failure logs and returns whatever was collected.
    """
    candidates: List[dict] = []
    try:
        import morning_scan as ms
        from backtester import load_data, precompute, FOREX_SYMBOLS
    except Exception as exc:
        log.warning("equity layer unavailable (import): %s", exc)
        return candidates

    try:
        raw = load_data()
    except Exception as exc:
        log.warning("equity layer: load_data failed: %s", exc)
        return candidates

    # SPY regime gate (mirror morning_scan)
    spy_bull, spy_bear = None, None
    try:
        spy_raw = raw.get("SPY")
        if spy_raw is not None:
            spy_bull, spy_bear = ms._spy_regime(precompute(spy_raw))
            log.info("SPY regime: bull=%s bear=%s", spy_bull, spy_bear)
    except Exception as exc:
        log.warning("SPY regime computation failed: %s", exc)

    raw_candidates: List[dict] = []
    for sym, df in raw.items():
        if sym in FOREX_SYMBOLS or sym == "SPY":
            continue
        try:
            df_p = precompute(df)
        except Exception:
            continue
        swing = ms._check_swing_row(df_p, spy_bull=spy_bull, spy_bear=spy_bear)
        if swing:
            swing["symbol"] = sym
            raw_candidates.append(swing)

    log.info("Equity SWING raw candidates: %d", len(raw_candidates))

    # Structural filter (price, ATR%, R/R) -- fills expected_R
    try:
        filtered = ms.structural_filter(raw_candidates)
    except Exception as exc:
        log.warning("structural_filter failed: %s", exc)
        filtered = raw_candidates

    for c in filtered:
        entry = float(c["entry"])
        atr_pct = float(c.get("atr_pct", 0.0))
        atr_abs = atr_pct * entry if entry > 0 else 0.0
        # Expected move proxy = distance to SWING target (12% level)
        expected_move = abs(float(c["target"]) - entry)
        # Confidence: normalise SWING confluence score by its 7.80 entry threshold.
        score = float(c.get("score", 0.0))
        conf = max(0.0, min(score / 10.0, 1.0)) if score > 0 else 0.30
        candidates.append({
            "kind": "EQUITY",
            "instrument": c["symbol"],
            "direction": c["direction"],
            "entry": round(entry, 4),
            "entry_label": "last daily close (Stooq); NOT live pre-market",
            "source_live": False,
            "atr": atr_abs,
            "atr_pct": atr_pct,
            "atr_label": "daily ATR(14) PROXY (no intraday equity bars exist)",
            "stop": float(c["stop"]),
            "target": float(c["target"]),
            "stop_dist": abs(entry - float(c["stop"])),
            "expected_move": expected_move,
            "score": round(conf, 3),
            "confluence": score,
            "expected_R": c.get("expected_R"),
            "notes": [],
        })

    return candidates


# ===========================================================================
# INTRADAY / SWING classification
# ===========================================================================
def classify_pick(c: dict) -> None:
    """Tag a candidate dict in-place with INTRADAY/SWING and the intraday-move math.

    SWING  = genuine multi-day trend entry: (entry-stop)/entry > 3% AND the full
             SWING confluence is strong (>= 7.80). Held multi-day toward a 12% TP.
    INTRADAY = everything else (PRIMARY framework). Held only within the session,
             flattened by 15:30 ET via a trailing stop ~0.35 x ATR.

    Adds to ``c``:
      - klass: "INTRADAY" | "SWING"
      - atr_abs: absolute daily ATR in price units (already in c['atr'])
      - intraday_move: 0.35 x ATR (conservative expected directional move)
      - intraday_move_favor: 0.50 x ATR (favorable scenario)
      - intraday_trail: 0.35 x ATR (trailing-stop distance)
    """
    entry = float(c.get("entry", 0.0)) or 0.0
    stop = float(c.get("stop", 0.0)) or 0.0
    atr_abs = float(c.get("atr", 0.0)) or 0.0

    cushion = (abs(entry - stop) / entry) if entry > 0 else 0.0
    confluence = float(c.get("confluence", 0.0) or 0.0)

    is_swing = (cushion > SWING_MIN_STOP_CUSHION) and (confluence >= SWING_MIN_CONFLUENCE)
    c["klass"] = "SWING" if is_swing else "INTRADAY"
    c["stop_cushion_pct"] = cushion * 100.0

    # Intraday directional-move math (conservative + favorable scenarios).
    c["atr_abs"] = atr_abs
    c["intraday_move"] = INTRADAY_MOVE_FRAC * atr_abs
    c["intraday_move_favor"] = INTRADAY_FAVOR_FRAC * atr_abs
    c["intraday_trail"] = INTRADAY_MOVE_FRAC * atr_abs


def _is_high_vol(c: dict) -> bool:
    """Rough 30d-realized-vol > 60% annualized proxy from the daily ATR%.

    Project hard rule: a high-vol name (30d realized vol > 60% annualized, or
    IVR > 75) requires a hedge placed alongside any entry. We have no options
    chain here, so we approximate annualized realized vol from the daily ATR%
    (atr_pct * sqrt(252) ~= annualized true-range vol) as a conservative proxy.
    Plan-only flag.
    """
    atr_pct = float(c.get("atr_pct", 0.0) or 0.0)
    if atr_pct <= 0.0:
        entry = float(c.get("entry", 0.0)) or 0.0
        atr_abs = float(c.get("atr", 0.0)) or 0.0
        atr_pct = (atr_abs / entry) if entry > 0 else 0.0
    annualized = atr_pct * (252.0 ** 0.5)
    return annualized > 0.60


# ===========================================================================
# Sizing
# ===========================================================================
def size_equity(c: dict, equity: float) -> dict:
    """Size an equity/intraday pick per its classification.

    INTRADAY (primary): target_size = $500 / (0.35 x ATR), then MIN with a 2%
      per-trade risk cap (risk at the ~0.35*ATR trailing stop) AND a 20%
      notional/concentration cap. Exit = trailing stop, hard time-exit 15:30 ET
      (NO 12% TP).
    SWING: existing risk-based sizing toward the 12% TP, capped at 2% risk + 20%
      notional. High-vol names get a HEDGE REQUIRED note.

    Returns dict with qty, risk_dollars, risk_pct, gross_at_move (intraday) /
    gross_at_target (swing), notional, notional_pct, capped_by, shortfall_note.
    """
    entry = float(c["entry"])
    klass = c.get("klass", "INTRADAY")
    capped_by: List[str] = []

    if klass == "INTRADAY":
        move = float(c.get("intraday_move", 0.0))       # $/sh conservative directional capture
        move_favor = float(c.get("intraday_move_favor", 0.0))
        stop_dist = float(c.get("intraday_trail", 0.0)) or move  # trailing-stop $/sh
    else:  # SWING
        move = float(c["expected_move"])                # $/sh to the 12% TP
        move_favor = move
        stop_dist = float(c["stop_dist"])               # $/sh at the ATR-based stop

    # Shares to hit $500 gross at the relevant move (intraday: 0.35*ATR; swing: TP)
    qty_target = (TARGET_GROSS_PNL / move) if move > 0 else 0.0

    # Risk cap: risk_per_share * qty <= MAX_RISK_PCT * equity
    max_qty_risk = (MAX_RISK_PCT * equity / stop_dist) if stop_dist > 0 else qty_target
    # Notional / concentration cap
    max_qty_notional = (EQUITY_MAX_NOTIONAL_PCT * equity / entry) if entry > 0 else qty_target

    qty = qty_target
    if qty > max_qty_risk:
        qty = max_qty_risk
        capped_by.append("2% risk cap")
    if qty > max_qty_notional:
        qty = max_qty_notional
        capped_by.append("20% notional cap")

    qty = int(max(0, np.floor(qty)))
    risk_dollars = qty * stop_dist
    gross = qty * move
    gross_favor = qty * move_favor
    notional = qty * entry
    notional_pct = (notional / equity * 100.0) if equity > 0 else 0.0
    risk_pct = (risk_dollars / equity * 100.0) if equity > 0 else 0.0

    shortfall = ""
    if gross < TARGET_GROSS_PNL - 1:
        shortfall = (
            f"$500 NOT reachable within caps -- capped to {qty} shares "
            f"(gross ${gross:,.0f}, notional {notional_pct:.1f}% equity) "
            f"due to {', '.join(capped_by) or 'rounding'}"
        )

    return {
        "size_desc": f"{qty} shares",
        "qty": qty,
        "risk_dollars": risk_dollars,
        "risk_pct": risk_pct,
        "gross_at_target": gross,         # at conservative move (intraday) / TP (swing)
        "gross_at_favor": gross_favor,    # at favorable 0.5*ATR (intraday) / TP (swing)
        "notional": notional,
        "notional_pct": notional_pct,
        "capped_by": capped_by,
        "shortfall_note": shortfall,
    }


def size_forex(c: dict, nav: float, broker) -> dict:
    """Size a forex pick per its INTRADAY/SWING classification, capped at risk,
    lot, and a 20% notional/concentration cap.

    Uses approximate per-unit USD P&L; lots = units/100 via broker.units_to_lots.
    INTRADAY: $500 / (0.35 x ATR USD value), trailing stop ~0.35 x ATR, exit
      15:30 ET. SWING: risk-based toward the daily-ATR target geometry.
    """
    inst = c["instrument"]
    mid = c["entry"]
    klass = c.get("klass", "INTRADAY")
    capped_by: List[str] = []

    if klass == "INTRADAY":
        move = float(c.get("intraday_move", 0.0))        # price units (0.35*ATR)
        move_favor = float(c.get("intraday_move_favor", 0.0))
        stop_dist = float(c.get("intraday_trail", 0.0)) or move  # trailing-stop price units
    else:  # SWING
        move = float(c["expected_move"])
        move_favor = move
        stop_dist = float(c["stop_dist"])

    usd_per_unit_at_target = _per_unit_usd_pnl(inst, move, mid)
    usd_per_unit_at_favor = _per_unit_usd_pnl(inst, move_favor, mid)
    usd_per_unit_at_stop = _per_unit_usd_pnl(inst, stop_dist, mid)

    units_target = (TARGET_GROSS_PNL / usd_per_unit_at_target) if usd_per_unit_at_target > 0 else 0.0

    # Risk cap
    if usd_per_unit_at_stop > 0 and nav > 0:
        max_units_risk = (MAX_RISK_PCT * nav) / usd_per_unit_at_stop
    else:
        max_units_risk = units_target

    # Lot cap (FX_MAX_LOTS lots -> units)
    try:
        max_units_lot = float(broker.lots_to_units(FX_MAX_LOTS))
    except Exception:
        max_units_lot = FX_MAX_LOTS * 100.0

    # Notional / concentration cap: units * mid (USD-equiv per unit ~ mid for
    # USD-quote pairs/metals; for JPY/CAD-quote pairs notional in USD ~ units).
    quote = _quote_currency(inst)
    usd_per_unit_notional = mid if quote == "USD" else 1.0
    if usd_per_unit_notional > 0 and nav > 0:
        max_units_notional = (EQUITY_MAX_NOTIONAL_PCT * nav) / usd_per_unit_notional
    else:
        max_units_notional = units_target

    units = units_target
    if units > max_units_risk:
        units = max_units_risk
        capped_by.append("2% risk cap")
    if units > max_units_lot:
        units = max_units_lot
        capped_by.append(f"{FX_MAX_LOTS:g}-lot cap")
    if units > max_units_notional:
        units = max_units_notional
        capped_by.append("20% notional cap")

    units = int(max(0, np.floor(units)))
    try:
        lots = broker.units_to_lots(units)
    except Exception:
        lots = units / 100.0

    risk_dollars = units * usd_per_unit_at_stop
    gross = units * usd_per_unit_at_target
    gross_favor = units * usd_per_unit_at_favor
    notional = units * usd_per_unit_notional
    notional_pct = (notional / nav * 100.0) if nav > 0 else 0.0
    risk_pct = (risk_dollars / nav * 100.0) if nav > 0 else 0.0

    shortfall = ""
    if gross < TARGET_GROSS_PNL - 1:
        shortfall = (
            f"$500 NOT reachable within caps -- capped to {units} units "
            f"(gross ${gross:,.0f}, notional {notional_pct:.1f}% equity) "
            f"due to {', '.join(capped_by) or 'rounding'}"
        )

    return {
        "size_desc": f"{units} units ({lots:.2f} lot)",
        "qty": units,
        "lots": lots,
        "risk_dollars": risk_dollars,
        "risk_pct": risk_pct,
        "gross_at_target": gross,
        "gross_at_favor": gross_favor,
        "notional": notional,
        "notional_pct": notional_pct,
        "capped_by": capped_by,
        "shortfall_note": shortfall,
    }


# ===========================================================================
# Selection
# ===========================================================================
def select_picks(equities: List[dict], forex: List[dict]) -> List[dict]:
    """Top picks by (confidence x expected_move), with instrument-type diversity.

    expected_move is normalised to a fraction of entry (an expected-RETURN
    measure) so the ranking is comparable across a $4,300 gold contract and a
    $235 equity. Using raw price units would let high-priced instruments
    dominate purely on nominal price, not on edge.
    """
    all_c = list(equities) + list(forex)
    for c in all_c:
        entry = float(c.get("entry", 0.0)) or 1.0
        move_frac = abs(float(c["expected_move"])) / entry if entry else 0.0
        c["rank_key"] = float(c["score"]) * move_frac
    all_c.sort(key=lambda x: x["rank_key"], reverse=True)

    picks = all_c[:TOP_PICKS]

    # Diversify: if both top picks are equities, swap #2 for the top forex pick.
    if len(picks) >= 2 and all(p["kind"] == "EQUITY" for p in picks) and forex:
        top_fx = max(forex, key=lambda x: x["rank_key"])
        if top_fx not in picks:
            picks[-1] = top_fx
            picks.sort(key=lambda x: x["rank_key"], reverse=True)
    return picks


# ===========================================================================
# Thesis + rendering
# ===========================================================================
def _thesis(c: dict, geo: dict) -> str:
    inst = c["instrument"]
    d = c["direction"]
    klass = c.get("klass", "INTRADAY")
    if c["kind"] == "EQUITY":
        if klass == "SWING":
            return (
                f"SWING {d} on {inst}: EMA20>50>200 trend + rising MACD with "
                f"confluence {c.get('confluence', 0):.2f} and a "
                f"{c.get('stop_cushion_pct', 0):.1f}% stop cushion -- held multi-day "
                f"toward a 12% target (~{c['expected_move']:.2f}/sh)."
            )
        return (
            f"INTRADAY {d} on {inst}: trend bias (confluence {c.get('confluence', 0):.2f}) "
            f"but thin stop cushion ({c.get('stop_cushion_pct', 0):.1f}%) -- traded for "
            f"a single-session capture of ~0.35xATR ({c.get('intraday_move', 0):.2f}/sh), "
            f"flattened by {INTRADAY_TIME_EXIT_ET} via trailing stop."
        )
    # forex
    geo_bit = ""
    if inst in ("XAU_USD", "XAG_USD"):
        if (geo.get("hormuz_open") is False) or geo.get("ukmto_advisory_active"):
            geo_bit = " (geo risk-on backdrop: Hormuz closed / UKMTO advisory active)"
    align = "4H aligned" if (
        (c["h4_trend"] > 0 and d == "BUY") or (c["h4_trend"] < 0 and d == "SELL")
    ) else "4H not aligned"
    if klass == "SWING":
        return (
            f"SWING {d} on {inst}: daily + {align} EMA trend, "
            f"{c.get('stop_cushion_pct', 0):.1f}% stop cushion, held multi-day; "
            f"{c['atr_label']}{geo_bit}."
        )
    return (
        f"INTRADAY {d} on {inst}: daily + {align} EMA trend; single-session "
        f"capture ~0.35xATR ({c.get('intraday_move', 0):.5f}), flattened by "
        f"{INTRADAY_TIME_EXIT_ET} via trailing stop. {c['atr_label']}{geo_bit}."
    )


# ===========================================================================
# N-037 daily-plan sections: positions/stops, OANDA plan, risk snapshot
# ===========================================================================

# Rough sector tagging for the equity book. Plan-only heuristic; unknown
# tickers tally under "Other/Unknown". Kept intentionally small -- this is a
# concentration sanity check, not a GICS classifier.
_SECTOR_MAP: Dict[str, str] = {
    # Mega-cap tech / comms
    "AAPL": "Technology", "MSFT": "Technology", "NVDA": "Technology",
    "AVGO": "Technology", "AMD": "Technology", "ORCL": "Technology",
    "ADBE": "Technology", "CRM": "Technology", "CSCO": "Technology",
    "INTC": "Technology", "QCOM": "Technology", "TXN": "Technology",
    "GOOGL": "Communications", "GOOG": "Communications", "META": "Communications",
    "NFLX": "Communications", "DIS": "Communications", "T": "Communications",
    "VZ": "Communications",
    # Consumer
    "AMZN": "Consumer Disc", "TSLA": "Consumer Disc", "HD": "Consumer Disc",
    "MCD": "Consumer Disc", "NKE": "Consumer Disc", "LOW": "Consumer Disc",
    "SBUX": "Consumer Disc", "WMT": "Consumer Staples", "COST": "Consumer Staples",
    "PG": "Consumer Staples", "KO": "Consumer Staples", "PEP": "Consumer Staples",
    # Financials
    "JPM": "Financials", "BAC": "Financials", "WFC": "Financials",
    "GS": "Financials", "MS": "Financials", "C": "Financials",
    "BRK.B": "Financials", "V": "Financials", "MA": "Financials",
    "AXP": "Financials", "SCHW": "Financials",
    # Health care
    "UNH": "Health Care", "JNJ": "Health Care", "LLY": "Health Care",
    "PFE": "Health Care", "MRK": "Health Care", "ABBV": "Health Care",
    "TMO": "Health Care", "ABT": "Health Care",
    # Energy / industrials / materials
    "XOM": "Energy", "CVX": "Energy", "COP": "Energy", "SLB": "Energy",
    "CAT": "Industrials", "BA": "Industrials", "GE": "Industrials",
    "HON": "Industrials", "UPS": "Industrials", "LMT": "Industrials",
    "RTX": "Industrials", "DAL": "Industrials", "LUV": "Industrials",
    "FCX": "Materials", "LIN": "Materials",
    # Defense ETFs (per project memory: valid US-listed defense ETFs)
    "EUAD": "Defense ETF", "SHLD": "Defense ETF", "JEDI": "Defense ETF",
    "XAR": "Defense ETF",
    # Broad / leveraged ETFs commonly held by the HOLD/MOONSHOT layers
    "SPY": "Index ETF", "QQQ": "Index ETF", "IWM": "Index ETF",
    "SSO": "Leveraged ETF", "TQQQ": "Leveraged ETF", "SPXS": "Leveraged ETF",
    "GLD": "Gold ETF", "SLV": "Silver ETF",
}


def _sector_for(symbol: str) -> str:
    return _SECTOR_MAP.get((symbol or "").upper(), "Other/Unknown")


def _f(value, default: float = 0.0) -> float:
    """Defensive float() for raw broker JSON fields."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _extract_stops_tps(open_orders: List[dict]) -> Dict[str, dict]:
    """Map symbol -> {'stops':[px], 'tps':[px], 'protected':bool} from open orders.

    Alpaca's ``status=open`` filter returns the *active* leg of an OCO/bracket
    (typically the take-profit limit) but NOT the held sibling stop leg, which
    sits server-side until the position closes. So a bare "no stop_price field"
    does NOT mean the position is unprotected. We therefore flag a symbol as
    ``protected`` whenever it carries an OCO/bracket order (or an explicit stop
    order), and only report a missing stop when no protective structure exists
    at all. Read-only parsing only.
    """
    out: Dict[str, dict] = {}
    for o in open_orders or []:
        order_class = (o.get("order_class") or "").lower()
        protective_class = order_class in ("oco", "bracket", "otoco")
        # An order may carry child legs (bracket/OCO); flatten parent + legs.
        nodes = [o] + list(o.get("legs") or [])
        for node in nodes:
            sym = (node.get("symbol") or "").upper()
            if not sym:
                continue
            otype = (node.get("type") or node.get("order_type") or "").lower()
            entry = out.setdefault(sym, {"stops": [], "tps": [], "protected": False})
            if protective_class:
                # OCO/bracket carries an (often held, not-returned) stop leg.
                entry["protected"] = True
            if "stop" in otype:  # stop, stop_limit, trailing_stop
                px = node.get("stop_price") or node.get("hwm")
                if px is not None:
                    entry["stops"].append(_f(px))
                    entry["protected"] = True
            elif "limit" in otype:
                px = node.get("limit_price")
                if px is not None:
                    entry["tps"].append(_f(px))
    return out


def build_positions_section(unavailable: List[str]) -> str:
    """## Current positions & stops -- read Alpaca /v2/positions + open orders.

    Read-only. Reports symbol, qty, entry, current price, unrealized P&L, and
    the live stop / take-profit levels inferred from open OCO/bracket orders.
    Flags any position lacking a stop. Degrades to an "unavailable" note.
    """
    L = ["## Current positions & stops", ""]
    try:
        from broker import AlpacaBroker
        ab = AlpacaBroker()
    except Exception as exc:
        log.warning("positions section: broker init failed: %s", exc)
        unavailable.append("Alpaca positions/orders (broker init)")
        L.append("_UNAVAILABLE -- Alpaca broker init failed._")
        return "\n".join(L)

    try:
        positions = ab.get_positions()
    except Exception as exc:
        log.warning("positions section: get_positions failed: %s", exc)
        unavailable.append("Alpaca /v2/positions")
        L.append("_UNAVAILABLE -- could not read /v2/positions._")
        return "\n".join(L)

    try:
        open_orders = ab.get_open_orders()
    except Exception as exc:
        log.warning("positions section: get_open_orders failed: %s", exc)
        open_orders = []
        L.append("> Note: open orders unavailable -- stop/TP levels omitted.")
        unavailable.append("Alpaca open orders (stops/TPs)")

    stop_tp = _extract_stops_tps(open_orders)

    if not positions:
        L.append("_No open equity positions._")
        return "\n".join(L)

    no_stop: List[str] = []
    L.append("| Symbol | Qty | Side | Entry | Current | Unreal P&L | Stop | Take-profit |")
    L.append("|---|---|---|---|---|---|---|---|")
    for p in positions:
        sym = (p.get("symbol") or "").upper()
        qty = _f(p.get("qty"))
        side = p.get("side", "long")
        entry = _f(p.get("avg_entry_price"))
        cur = _f(p.get("current_price"))
        upl = _f(p.get("unrealized_pl"))
        legs = stop_tp.get(sym, {"stops": [], "tps": [], "protected": False})
        stops = legs["stops"]
        tps = legs["tps"]
        protected = legs.get("protected", False)
        if stops:
            stop_str = ", ".join(f"{s:g}" for s in stops)
        elif protected:
            # OCO/bracket protection exists but the stop leg is held server-side
            # and not returned by the open-orders filter.
            stop_str = "OCO (held)"
        else:
            stop_str = "NONE"
        tp_str = ", ".join(f"{t:g}" for t in tps) if tps else "-"
        if not stops and not protected:
            no_stop.append(sym)
        L.append(
            f"| {sym} | {qty:g} | {side} | {entry:.2f} | {cur:.2f} | "
            f"${upl:,.0f} | {stop_str} | {tp_str} |"
        )

    L.append("")
    L.append("> Note: \"OCO (held)\" = position carries an OCO/bracket whose stop "
             "leg is held server-side and not surfaced by the open-orders feed; "
             "the protective stop still exists.")
    if no_stop:
        L.append(f"- **WARNING: no stop OR protective OCO/bracket detected for: "
                 f"{', '.join(no_stop)}** (verify protective order before/at open).")
    else:
        L.append("- All open positions are protected by a stop or OCO/bracket order.")
    return "\n".join(L)


def build_oanda_section(geo: dict, fx_broker, unavailable: List[str]) -> str:
    """## OANDA plan -- current FX positions + USD_JPY next-session direction.

    Read-only. Reuses the broker the forex scan already constructed when
    available; otherwise constructs a fresh practice broker. Reports the
    current USD_JPY position and a recommended next-session direction with a
    one-line risk-on/off + trend rationale. PLAN ONLY -- no orders.
    """
    L = ["## OANDA plan", ""]
    broker = fx_broker
    if broker is None:
        try:
            from forex_broker import OANDABroker
            broker = OANDABroker(practice=True)
        except Exception as exc:
            log.warning("oanda section: broker init failed: %s", exc)
            unavailable.append("OANDA positions (broker init)")
            L.append("_UNAVAILABLE -- OANDA practice broker init failed._")
            return "\n".join(L)

    # Current positions
    positions = []
    try:
        positions = broker.get_positions() or []
    except Exception as exc:
        log.warning("oanda section: get_positions failed: %s", exc)
        unavailable.append("OANDA positions")
        L.append("> Note: OANDA positions unavailable.")

    usd_jpy = next((p for p in positions if (p.get("symbol") or "").upper()
                    in ("USD_JPY", "USDJPY")), None)
    if usd_jpy:
        units = _f(usd_jpy.get("qty"))
        side = usd_jpy.get("side", "long")
        upl = _f(usd_jpy.get("unrealized_pl"))
        entry = _f(usd_jpy.get("avg_entry_price"))
        L.append(f"- USD_JPY position: {units:g} units ({side}), "
                 f"avg entry {entry:g}, unrealized P&L ${upl:,.2f}")
    else:
        L.append("- USD_JPY position: FLAT (no open USD_JPY position).")

    if positions:
        others = [p for p in positions
                  if (p.get("symbol") or "").upper() not in ("USD_JPY", "USDJPY")]
        if others:
            L.append("- Other OANDA positions: "
                     + ", ".join(
                         f"{(p.get('symbol') or '').upper()} "
                         f"{_f(p.get('qty')):g}u ({p.get('side','?')}, "
                         f"${_f(p.get('unrealized_pl')):,.0f})"
                         for p in others))

    # Next-session direction recommendation for USD_JPY from daily EMA trend +
    # geo risk-on/off backdrop. Plan only.
    rec_dir = "FLAT/STAND-ASIDE"
    rationale = "trend data unavailable"
    try:
        daily = broker.get_candles("USD_JPY", granularity="D", count=120)
        d_trend = _trend_score(daily) if daily is not None else None
        # Geo: closed Hormuz / active UKMTO advisory = risk-OFF -> JPY (safe
        # haven) tends to strengthen -> USD_JPY down bias.
        risk_off = (geo.get("hormuz_open") is False) or bool(
            geo.get("ukmto_advisory_active"))
        if d_trend is None:
            rec_dir = "FLAT/STAND-ASIDE"
            rationale = "insufficient daily candles for an EMA20/50 read"
        elif d_trend > 0:
            if risk_off:
                rec_dir = "LONG (reduced conviction)"
                rationale = ("daily EMA20>50 uptrend, but geo risk-off favors "
                             "JPY safe-haven -- size down / wait for pullback")
            else:
                rec_dir = "LONG"
                rationale = "daily EMA20>50 uptrend + risk-on backdrop favors USD over JPY"
        elif d_trend < 0:
            if risk_off:
                rec_dir = "SHORT"
                rationale = ("daily EMA20<50 downtrend + geo risk-off both favor "
                             "JPY safe-haven -- aligned short")
            else:
                rec_dir = "SHORT (reduced conviction)"
                rationale = ("daily EMA20<50 downtrend, but risk-on backdrop "
                             "supports USD -- size down")
        else:
            rec_dir = "FLAT/STAND-ASIDE"
            rationale = "daily EMA20/50 flat -- no trend edge"
    except Exception as exc:
        log.warning("oanda section: USD_JPY trend read failed: %s", exc)
        rec_dir = "FLAT/STAND-ASIDE"
        rationale = "USD_JPY candle/trend read unavailable"

    L.append(f"- Recommended next-session direction (USD_JPY): **{rec_dir}** "
             f"-- {rationale}.")
    L.append("- PLAN ONLY: no OANDA order is placed by this tool.")
    return "\n".join(L)


def build_risk_section(alpaca_equity: Optional[float],
                       unavailable: List[str]) -> str:
    """## Risk snapshot -- long exposure, largest position %, sector tally.

    Read-only. Pulls equity + positions from Alpaca. Flags the largest single
    position if it exceeds 12% of equity. Degrades gracefully.
    """
    L = ["## Risk snapshot", ""]
    try:
        from broker import AlpacaBroker
        ab = AlpacaBroker()
        positions = ab.get_positions()
    except Exception as exc:
        log.warning("risk section: Alpaca read failed: %s", exc)
        unavailable.append("Alpaca positions (risk snapshot)")
        L.append("_UNAVAILABLE -- could not read Alpaca positions._")
        return "\n".join(L)

    equity = alpaca_equity
    if not equity:
        try:
            equity = float(ab.get_account().get("equity", 0.0)) or None
        except Exception:
            equity = None

    if not positions:
        L.append("- No open equity positions -- long exposure $0 (0% of equity).")
        if equity:
            L.append(f"- Account equity: ${equity:,.2f}")
        return "\n".join(L)

    long_notional = 0.0
    short_notional = 0.0
    largest = ("", 0.0)
    sector_tally: Dict[str, float] = {}
    for p in positions:
        sym = (p.get("symbol") or "").upper()
        mv = _f(p.get("market_value"))
        side = (p.get("side") or "long").lower()
        notional = abs(mv)
        if side == "long" or mv >= 0:
            long_notional += notional
        else:
            short_notional += notional
        if notional > largest[1]:
            largest = (sym, notional)
        sector_tally[_sector_for(sym)] = sector_tally.get(_sector_for(sym), 0.0) + notional

    eq = equity or 0.0
    long_pct = (long_notional / eq * 100.0) if eq else 0.0
    largest_pct = (largest[1] / eq * 100.0) if eq else 0.0

    L.append(f"- Account equity: ${eq:,.2f}" if eq else "- Account equity: UNAVAILABLE")
    L.append(f"- Total LONG exposure: ${long_notional:,.0f}"
             + (f" ({long_pct:.1f}% of equity)" if eq else ""))
    if short_notional:
        short_pct = (short_notional / eq * 100.0) if eq else 0.0
        L.append(f"- Total SHORT exposure: ${short_notional:,.0f}"
                 + (f" ({short_pct:.1f}% of equity)" if eq else ""))
    if largest[0]:
        flag = "  **>12% CONCENTRATION FLAG**" if largest_pct > 12.0 else ""
        L.append(f"- Largest single position: {largest[0]} ${largest[1]:,.0f}"
                 + (f" ({largest_pct:.1f}% of equity)" if eq else "") + flag)

    L.append("")
    L.append("Sector concentration (by |market value|):")
    for sector, notional in sorted(sector_tally.items(), key=lambda kv: kv[1],
                                    reverse=True):
        pct = (notional / eq * 100.0) if eq else 0.0
        L.append(f"- {sector}: ${notional:,.0f}"
                 + (f" ({pct:.1f}%)" if eq else ""))
    return "\n".join(L)


def render_plan(picks: List[dict], sizings: List[dict], geo: dict,
                alpaca_equity: Optional[float], oanda_nav: Optional[float],
                unavailable: List[str], date_str: str,
                positions_section: str = "", oanda_section: str = "",
                risk_section: str = "") -> str:
    L: List[str] = []
    L.append(f"# BattureBot Morning Conviction Plan -- {date_str}")
    L.append("")
    L.append("> **DRY-RUN.** No orders were placed, cancelled, or modified.")
    L.append(f"> Based on **{date_str} session**, computed off **close data**, "
             f"NOT live pre-market quotes.")
    L.append(f"> {_gen_note(date_str)}")
    L.append("")
    L.append("## Account state")
    L.append(f"- Alpaca paper equity: "
             f"{('$' + format(alpaca_equity, ',.2f')) if alpaca_equity else 'UNAVAILABLE'}")
    L.append(f"- OANDA practice NAV: "
             f"{('$' + format(oanda_nav, ',.2f')) if oanda_nav else 'UNAVAILABLE'}")
    L.append(f"- Risk discipline: gross target ${TARGET_GROSS_PNL:,.0f}/trade, "
             f"capped at <= {MAX_RISK_PCT*100:.0f}% equity risk at stop AND "
             f"<= {EQUITY_MAX_NOTIONAL_PCT*100:.0f}% notional/concentration (MIN of all).")
    L.append(f"- Framework: INTRADAY is primary (held intraday, flattened "
             f"{INTRADAY_TIME_EXIT_ET} via trailing stop ~0.35xATR, sized to $500 at "
             f"0.35xATR); SWING (>3% stop cushion + confluence >= "
             f"{SWING_MIN_CONFLUENCE:g}) held multi-day toward a 12% TP. "
             f"Expected intraday move = 0.35xATR (conservative), NOT full ATR/12% TP.")
    if unavailable:
        L.append(f"- Data sources unavailable: {', '.join(unavailable)}")
    L.append("")
    L.append("## Geo backdrop")
    L.append(f"- Hormuz: {geo.get('hormuz_verdict', 'unknown')} "
             f"(open={geo.get('hormuz_open')}), UKMTO advisory active="
             f"{geo.get('ukmto_advisory_active')}, AIS gaps={geo.get('ais_gaps')}")
    L.append("")
    L.append("## Picks")
    if not picks:
        L.append("_No qualifying setups._")
    for i, (c, s) in enumerate(zip(picks, sizings), 1):
        klass = c.get("klass", "INTRADAY")
        is_fx = c["kind"] != "EQUITY"
        atr_abs = float(c.get("atr_abs", c.get("atr", 0.0)) or 0.0)
        fmt = "{:.5f}" if is_fx else "{:.2f}"
        L.append("")
        L.append(f"### {i}. {c['instrument']} -- **{klass}** {c['direction']} ({c['kind']})")
        L.append(f"- Classification: **{klass}**"
                 + (f"  (stop cushion {c.get('stop_cushion_pct', 0):.1f}%, "
                    f"confluence {c.get('confluence'):.2f})"
                    if c.get("confluence") is not None else
                    f"  (stop cushion {c.get('stop_cushion_pct', 0):.1f}%)"))
        L.append(f"- Thesis: {_thesis(c, geo)}")
        L.append(f"- Direction: {c['direction']}")
        L.append(f"- Entry: {c['entry']}  ({c['entry_label']})")
        L.append(f"- Daily ATR(14): {fmt.format(atr_abs)}  -- {c['atr_label']}")
        L.append(f"- Position size: {s['size_desc']}")

        if klass == "INTRADAY":
            move = float(c.get("intraday_move", 0.0))
            move_favor = float(c.get("intraday_move_favor", 0.0))
            trail = float(c.get("intraday_trail", 0.0))
            L.append(f"- Expected intraday move (0.35xATR, conservative): "
                     f"{fmt.format(move)}  |  favorable (0.5xATR): {fmt.format(move_favor)}")
            L.append(f"- Primary exit: **TRAILING STOP** ~{fmt.format(trail)} (0.35xATR); "
                     f"hard time-exit **{INTRADAY_TIME_EXIT_ET}** -- NO 12% take-profit "
                     f"(capital not held overnight).")
            L.append(f"- Expected gross P&L: ${s['gross_at_target']:,.0f} at 0.35xATR  |  "
                     f"${s.get('gross_at_favor', 0):,.0f} at 0.5xATR (favorable)")
        else:  # SWING
            tp = float(c.get("target", 0.0))
            L.append(f"- Stop: {c['stop']} (ATR-based)   Target: {tp:g} (entry x 1.12, 12% TP)")
            L.append(f"- Primary exit: 12% take-profit (multi-day hold); ATR-based stop.")
            L.append(f"- Expected gross P&L at 12% target: ${s['gross_at_target']:,.0f}  |  "
                     f"at 0.5xATR intraday move: "
                     f"${(s['qty'] * float(c.get('intraday_move_favor', 0.0))):,.0f}")

        notional = s.get("notional", 0.0)
        notional_pct = s.get("notional_pct", 0.0)
        conc_flag = "  **>20% CONCENTRATION FLAG**" if notional_pct > 20.0 else ""
        L.append(f"- Risk at stop: ${s['risk_dollars']:,.0f}  "
                 f"({s['risk_pct']:.2f}% of equity)")
        L.append(f"- Notional: ${notional:,.0f}  ({notional_pct:.1f}% of equity){conc_flag}")
        if s.get("capped_by"):
            L.append(f"- Size capped by: {', '.join(s['capped_by'])}")
        if s.get("shortfall_note"):
            L.append(f"- **{s['shortfall_note']}**")
        else:
            L.append(f"- $500 gross target REACHED ({s['size_desc']}).")
        for n in c.get("notes", []):
            L.append(f"- Note: {n}")
    L.append("")

    # --- N-037 daily-plan sections (read-only state snapshots) -------------
    L.append(positions_section.rstrip() if positions_section else
             "## Current positions & stops\n\n_UNAVAILABLE._")
    L.append("")
    L.append(oanda_section.rstrip() if oanda_section else
             "## OANDA plan\n\n_UNAVAILABLE._")
    L.append("")
    L.append(risk_section.rstrip() if risk_section else
             "## Risk snapshot\n\n_UNAVAILABLE._")
    L.append("")

    L.append("---")
    L.append("_PLAN ONLY. This tool does not trade. Verify live quotes before any "
             "manual execution._")
    return "\n".join(L)


# ===========================================================================
# Main
# ===========================================================================
def main() -> int:
    parser = argparse.ArgumentParser(description="BattureBot morning conviction plan writer (no-trade).")
    parser.add_argument("--dry-run", action="store_true",
                        help="Compute and write the plan (the only supported mode; never trades).")
    parser.add_argument("--date", default=None,
                        help="Optional YYYY-MM-DD override for the plan date. "
                             "Default: next trading day computed dynamically.")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[logging.StreamHandler(sys.stderr)],
    )

    if not args.dry_run:
        print("This tool only runs in --dry-run mode (it never places orders). "
              "Re-run with --dry-run.")
        return 2

    # Resolve plan date: explicit override (CLI --date > env MORNING_PLAN_DATE >
    # module DATE_OVERRIDE constant) wins; otherwise compute the next trading day.
    override = args.date or os.environ.get("MORNING_PLAN_DATE") or DATE_OVERRIDE
    date_str = resolve_plan_date(override)
    log.info("Plan date resolved to %s (override=%s)", date_str, override or "none")
    unavailable: List[str] = []

    # --- Geo ---------------------------------------------------------------
    geo: dict = {}
    geo_path = _ROOT / "data" / "geo_status.json"
    try:
        import json
        geo = json.loads(geo_path.read_text(encoding="utf-8"))
    except Exception as exc:
        log.warning("geo_status.json unavailable: %s", exc)
        unavailable.append("data/geo_status.json (geo backdrop)")

    # --- Account state -----------------------------------------------------
    alpaca_equity: Optional[float] = None
    try:
        from broker import AlpacaBroker
        ab = AlpacaBroker()
        acct = ab.get_account()
        alpaca_equity = float(acct.get("equity", 0.0)) or None
    except Exception as exc:
        log.warning("Alpaca account unavailable: %s", exc)
        unavailable.append("Alpaca account (equity)")

    # --- Scans -------------------------------------------------------------
    equities = scan_equities()
    if not equities:
        unavailable.append("equity SWING scan (no candidates or data error)")

    forex: List[dict] = []
    fx_broker = None
    oanda_nav: Optional[float] = None
    try:
        result = scan_forex(geo)
        if isinstance(result, tuple):
            forex, fx_broker = result
        else:
            forex = result
    except Exception as exc:
        log.warning("forex scan failed: %s", exc)
    if fx_broker is not None:
        try:
            fa = fx_broker.get_account()
            oanda_nav = float(fa.get("equity", 0.0)) or None
        except Exception as exc:
            log.warning("OANDA NAV unavailable: %s", exc)
    if not forex:
        unavailable.append("OANDA forex scan (unreachable or no candidates)")

    # --- Select & size -----------------------------------------------------
    picks = select_picks(equities, forex)
    # Refresh EQUITY pick prices to the live Alpaca tape. Stooq daily closes can
    # lag badly (observed stuck at 2026-05-22), and the downstream consumer makes
    # execution decisions off these levels — so scale the SWING %-geometry to the
    # live print. Fully guarded: any failure leaves the Stooq close + honest label.
    for c in picks:
        if c.get("kind") != "EQUITY":
            continue
        try:
            stale = float(c.get("entry", 0.0))
            live = _alpaca_last_trade(c["instrument"])
            if live and stale > 0:
                f = live / stale
                for k in ("entry", "atr", "stop", "target", "stop_dist", "expected_move"):
                    if isinstance(c.get(k), (int, float)):
                        c[k] = round(float(c[k]) * f, 4)
                c["entry_label"] = "live Alpaca last trade"
                c["source_live"] = True
                c.setdefault("notes", []).append(
                    f"prices scaled x{f:.4f} (Stooq close {stale:g} -> live {live:g})")
            else:
                c.setdefault("notes", []).append(
                    "live trade unavailable -> Stooq daily close (may be stale)")
        except Exception as exc:
            log.info("%s live-trade refresh failed: %s", c.get("instrument"), exc)
            c.setdefault("notes", []).append(
                "live trade unavailable -> Stooq daily close (may be stale)")
    # Classify each pick INTRADAY vs SWING (must run AFTER the live-price scaling
    # above so stop_cushion is computed on the scaled geometry).
    for c in picks:
        classify_pick(c)
        if c.get("klass") == "SWING" and _is_high_vol(c):
            c.setdefault("notes", []).append(
                "HEDGE REQUIRED -- 30d realized vol > 60% annualized (ATR proxy); "
                "project hard rule mandates a protective put / defined-risk hedge "
                "or a 50%-capped lot placed alongside this SWING entry")

    sizings: List[dict] = []
    # Fallback equity figure for sizing if Alpaca is down (use a conservative
    # nominal so sizing never silently uses 0 -> qty 0; labelled in plan).
    eq_for_sizing = alpaca_equity if alpaca_equity else 100_000.0
    nav_for_sizing = oanda_nav if oanda_nav else 100_000.0
    for c in picks:
        if c["kind"] == "EQUITY":
            sizings.append(size_equity(c, eq_for_sizing))
        else:
            sizings.append(size_forex(c, nav_for_sizing, fx_broker))

    # --- N-037 sections (read-only state snapshots) ------------------------
    try:
        positions_section = build_positions_section(unavailable)
    except Exception as exc:
        log.warning("positions section build failed: %s", exc)
        positions_section = "## Current positions & stops\n\n_UNAVAILABLE (error)._"
    try:
        oanda_section = build_oanda_section(geo, fx_broker, unavailable)
    except Exception as exc:
        log.warning("oanda section build failed: %s", exc)
        oanda_section = "## OANDA plan\n\n_UNAVAILABLE (error)._"
    try:
        risk_section = build_risk_section(alpaca_equity, unavailable)
    except Exception as exc:
        log.warning("risk section build failed: %s", exc)
        risk_section = "## Risk snapshot\n\n_UNAVAILABLE (error)._"

    # --- Render & write ----------------------------------------------------
    plan = render_plan(picks, sizings, geo, alpaca_equity, oanda_nav,
                       unavailable, date_str,
                       positions_section=positions_section,
                       oanda_section=oanda_section,
                       risk_section=risk_section)

    plans_dir = _ROOT / "plans"
    plans_dir.mkdir(parents=True, exist_ok=True)
    out_path = plans_dir / f"trading_plan_{date_str}.md"
    out_path.write_text(plan, encoding="utf-8")

    # Summary log line
    logs_dir = _ROOT / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    summary_line = (
        f"{datetime.now().isoformat(timespec='seconds')} DRY-RUN plan {date_str}: "
        f"{len(picks)} pick(s): "
        + "; ".join(
            f"{c['instrument']}/{c.get('klass','?')}/{c['direction']}/{s['size_desc']}/"
            f"gross${s['gross_at_target']:,.0f}/risk{s['risk_pct']:.2f}%/"
            f"notl{s.get('notional_pct',0):.0f}%"
            for c, s in zip(picks, sizings)
        )
        + (f" | unavailable: {', '.join(unavailable)}" if unavailable else "")
        + "\n"
    )
    with (logs_dir / "morning_conviction.log").open("a", encoding="utf-8") as fh:
        fh.write(summary_line)

    print(plan)
    print()
    print(f"[plan written to {out_path}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
