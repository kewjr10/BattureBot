"""
swing_signals.py — production helpers for new BattureBot swing-scoring signals.

Currently ships ONE validated scoring addition plus one flag-gated, not-yet-
validated addition. Both are designed to plug into the existing 6-signal
confluence stack (``swing_trading_bot_v2.SignalScorer.score_trending`` and the
mirror in ``backtester`` / ``morning_scan``) exactly like the existing macro
``+0.5`` bonuses.

Signals
-------
PEAD (Post-Earnings-Announcement Drift) — VALIDATED, enabled.
    A strong positive earnings surprise produces multi-week upward drift while
    the stock stays in an uptrend. We detect the surprise from PRICE/VOLUME (a
    >=PEAD_JUMP single-session gain on >=PEAD_VOL_MULT average volume is the
    daily-bar signature of an earnings beat) rather than an external earnings
    feed — that is the variant that was event-study validated and it has ZERO
    network dependency, so it never goes dark when yfinance is down.

    Standalone event study (_signal_research_backtest.py, 525-symbol Stooq
    universe, forward return vs a plain-uptrend baseline):
        H= 5d  OOS edge +0.80%  t=+4.35   (FULL +0.54% t=+6.75)
        H=10d  OOS edge +0.98%  t=+5.18   (FULL +0.80% t=+9.28)
        H=20d  OOS edge +1.43%  t=+2.89   (FULL +1.24% t=+6.83)
    Robust across horizons and across full/OOS samples → earns the +0.5 weight.

    An OPTIONAL yfinance earnings-date corroborator (``earnings_beat_via_yf``)
    is provided per the research brief, but it is NOT used by the scoring path:
    yfinance.get_earnings_dates is network-fragile (currently timing out in the
    deployment environment) and exposes only dates, not surprise magnitude.

Analyst-upgrade cluster — flag-gated, DISABLED by default.
    Reuses ``pre_earnings_scanner.detect_analyst_cluster``. There is no local
    historical analyst-headline archive, so this signal cannot be standalone
    event-studied from the Stooq CSVs — it can only be forward-tested live.
    Per CLAUDE.md ("never implement an untested approach over a tested one") it
    ships DISABLED behind ANALYST_CLUSTER_BONUS_ENABLED and is queued for a live
    forward-test before activation.

Rejected here (negative edge — see agents/agent_night_queue.md):
    VPOC breakout (OOS 5d edge -0.12%, t=-2.65) and 5-day sector momentum
    (OOS edge -0.07%, t=-4.58). Their functions live in
    _signal_research_backtest.py for the record; they are NOT wired into scoring.
"""
from __future__ import annotations

import logging
import os
from typing import Optional

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

# ── PEAD parameters (event-study validated; do not tune without re-running) ──
PEAD_JUMP_PCT = 0.05      # single-session gain that flags a positive-surprise day
PEAD_VOL_MULT = 2.0       # that day's volume must be >= this * 20d average volume
PEAD_LOOKBACK = 10        # trading days the reaction stays "recent"
PEAD_BONUS = 0.5          # confluence points added on a BUY when PEAD is active
# Default ON (validated). BATTURE_PEAD_BONUS=0 forces it off — used by the
# backtester A/B driver to isolate PEAD's marginal contribution.
PEAD_BONUS_ENABLED = os.environ.get("BATTURE_PEAD_BONUS", "1").strip().lower() \
    not in ("0", "false", "no", "off")

# ── Analyst-cluster parameters (NOT validated — off by default) ──────────────
ANALYST_CLUSTER_BONUS = 0.5
ANALYST_CLUSTER_BONUS_ENABLED = False


def _col(df: pd.DataFrame, *names: str) -> Optional[pd.Series]:
    """Return the first present column among `names` (case-tolerant)."""
    for n in names:
        if n in df.columns:
            return df[n]
    return None


def pead_reaction_series(df: pd.DataFrame) -> pd.Series:
    """Boolean Series: True on each day that is *within PEAD_LOOKBACK trading
    days after* a positive earnings-reaction day (>=PEAD_JUMP gain on
    >=PEAD_VOL_MULT average volume). The reaction day itself is excluded from the
    eval day's own lookback (shift(1)) so there is no same-bar look-ahead.

    Column-tolerant: accepts live (close/volume) or backtester (Close/Volume)
    frames. Returns an all-False Series if required columns are missing.
    """
    close = _col(df, "close", "Close")
    volume = _col(df, "volume", "Volume")
    if close is None or volume is None:
        return pd.Series(False, index=df.index)
    close = close.astype(float)
    volume = volume.astype(float)
    daily_ret = close / close.shift(1) - 1.0
    vol20 = volume.rolling(20).mean()
    react = (daily_ret > PEAD_JUMP_PCT) & (volume >= PEAD_VOL_MULT * vol20)
    recent = react.shift(1).fillna(False).rolling(PEAD_LOOKBACK, min_periods=1).max()
    return recent.astype(bool).reindex(df.index).fillna(False)


def pead_uptrend_series(df: pd.DataFrame) -> pd.Series:
    """PEAD bonus mask: recent positive earnings reaction AND EMA20 > EMA50.

    Uses precomputed ema20/ema50 columns when present (backtester/live frames
    carry them); otherwise computes EMA20/50 from close on the fly.
    """
    recent = pead_reaction_series(df)
    e20 = _col(df, "ema20")
    e50 = _col(df, "ema50")
    if e20 is None or e50 is None:
        close = _col(df, "close", "Close")
        if close is None:
            return pd.Series(False, index=df.index)
        close = close.astype(float)
        e20 = close.ewm(span=20, adjust=False).mean()
        e50 = close.ewm(span=50, adjust=False).mean()
    uptrend = (e20.astype(float) > e50.astype(float)).reindex(df.index).fillna(False)
    return (recent & uptrend).astype(bool)


def pead_active(df: pd.DataFrame) -> bool:
    """True if the PEAD bonus applies on the LAST bar of `df` (live single-row
    use in score_trending). Always False when disabled or on insufficient data.
    """
    if not PEAD_BONUS_ENABLED or df is None or len(df) < 21:
        return False
    try:
        return bool(pead_uptrend_series(df).iloc[-1])
    except Exception as exc:  # pragma: no cover - defensive; never break scoring
        logger.debug(f"pead_active failed: {exc}")
        return False


def analyst_cluster_active(symbol: str) -> bool:
    """True if a recent analyst-upgrade cluster is detected for `symbol`.

    Flag-gated OFF by default (unvalidated). Reuses the existing detector in
    pre_earnings_scanner; any failure (no network, import error) → False so it
    can never break the scoring path.
    """
    if not ANALYST_CLUSTER_BONUS_ENABLED or not symbol:
        return False
    try:
        import pre_earnings_scanner
        res = pre_earnings_scanner.detect_analyst_cluster(symbol)
        return bool(res.get("flag"))
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug(f"analyst_cluster_active({symbol}) failed: {exc}")
        return False


# ── optional yfinance corroborator (NOT used by scoring; research-brief item) ─

def earnings_beat_via_yf(symbol: str, lookback_days: int = 14) -> Optional[bool]:
    """Best-effort check via yfinance whether `symbol` had an earnings event in
    the last `lookback_days` with a positive EPS surprise. Returns None when the
    data is unavailable (the common case in this environment — yfinance market
    data is currently timing out). Provided for completeness per the research
    brief; the production PEAD signal uses the price-based proxy instead.
    """
    try:
        import yfinance as yf
        ed = yf.Ticker(symbol).get_earnings_dates(limit=8)
        if ed is None or ed.empty:
            return None
        now = pd.Timestamp.now(tz=ed.index.tz)
        window = ed[(ed.index <= now) & (ed.index >= now - pd.Timedelta(days=lookback_days))]
        if window.empty:
            return False
        col = next((c for c in window.columns if "Surprise" in c and "%" in c), None)
        if col is None:
            return None
        return bool((window[col].dropna() > 5.0).any())
    except Exception as exc:
        logger.debug(f"earnings_beat_via_yf({symbol}) unavailable: {exc}")
        return None
