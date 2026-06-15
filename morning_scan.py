import os
"""
morning_scan.py — Pre-Market Morning Scan
==========================================
Runs at 9:15 AM ET on weekdays before the open.
Scores all CSV symbols against SWING and HOLD entry criteria,
applies structural filter, and outputs top-10 ranked candidates.
"""

import logging
import sys
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

try:
    import yfinance as yf
    _YF_AVAILABLE = True
except ImportError:
    _YF_AVAILABLE = False

import macro_sentinel
from data_sources.reddit_signal import get_reddit_signals
from backtester import (
    DATA_DIR,
    load_data,
    precompute,
    _check_hold_row,
    SWING_VOL_FILTER,
    SWING_RSI_BUY,
    SWING_RSI_SELL,
    FOREX_SYMBOLS,
    MIN_BARS,
    HOLD_TRAIL_PCT,
    SWING_ADX_BREAK,
)

log = logging.getLogger(__name__)

REPORTS_DIR = Path(os.path.dirname(os.path.abspath(__file__))) / "reports"

TOP_N               = 10
EARNINGS_WARN_DAYS  = 3
MIN_PRICE           = 5.0
MAX_ATR_PCT         = 0.05    # reject if ATR > 5% of price
MIN_RR              = 1.5     # minimum risk/reward to survive structural filter
HOLD_APPROX_TARGET  = 1.50    # 50% gain target proxy for HOLD layer R calculation


# ── Macro risk level ─────────────────────────────────────────────────────────

def _compute_risk_level(signal_block: dict) -> Tuple[int, str]:
    """Derive 0-100 risk score + LOW/MEDIUM/HIGH/EXTREME label from signal_block."""
    events = signal_block.get("geopolitical_events", [])
    if not events:
        return 0, "LOW"
    scores = sorted([float(e.get("score", 0)) for e in events], reverse=True)
    weighted = sum(s * (0.8 ** i) for i, s in enumerate(scores))
    risk_score = min(int(weighted * 10), 100)
    if risk_score < 26:
        level = "LOW"
    elif risk_score < 51:
        level = "MEDIUM"
    elif risk_score < 76:
        level = "HIGH"
    else:
        level = "EXTREME"
    return risk_score, level


# ── Structural filter ─────────────────────────────────────────────────────────

def structural_filter(candidates: List[dict]) -> List[dict]:
    """
    Remove candidates that fail basic viability checks.
    Surviving entries get expected_R filled in.
    """
    filtered = []
    for c in candidates:
        entry   = c.get("entry",   0.0)
        stop    = c.get("stop",    0.0)
        target  = c.get("target",  0.0)
        atr_pct = c.get("atr_pct", 0.0)

        if entry < MIN_PRICE:
            continue
        if atr_pct > MAX_ATR_PCT:
            continue
        if stop <= 0 or target <= 0:
            continue

        risk   = abs(entry - stop)
        reward = abs(target - entry)
        if risk == 0:
            continue

        rr = reward / risk
        if rr < MIN_RR:
            continue

        c["expected_R"] = round(rr, 2)
        filtered.append(c)
    return filtered


# ── SPY market-regime (mirror backtester.compute_spy_regime) ─────────────────

def _spy_regime(spy_df_precomputed: pd.DataFrame) -> tuple[Optional[bool], Optional[bool]]:
    """Bull/bear flags for the latest SPY bar.

    Mirrors backtester.compute_spy_regime: bull = Close>EMA200 & EMA20>EMA50;
    bear = Close<EMA200. Returns (None, None) if SPY data/indicators are
    unavailable so the SWING gate degrades to "regime unknown" rather than
    silently suppressing every candidate.
    """
    if spy_df_precomputed is None or len(spy_df_precomputed) == 0:
        return None, None
    row = spy_df_precomputed.iloc[-1]
    close = float(row.get("Close",  np.nan))
    e20   = float(row.get("ema20",  np.nan))
    e50   = float(row.get("ema50",  np.nan))
    e200  = float(row.get("ema200", np.nan))
    if not all(np.isfinite(v) for v in [close, e20, e50, e200]):
        return None, None
    bull = (close > e200) and (e20 > e50)
    bear = close < e200
    return bull, bear


# ── SWING signal — most recent two bars ──────────────────────────────────────

def _check_swing_row(
    df: pd.DataFrame,
    spy_bull: Optional[bool] = None,
    spy_bear: Optional[bool] = None,
) -> Optional[dict]:
    """
    Detects a SWING entry on the last completed daily bar.

    Mirrors _build_swing_calendar (TREND: EMA20>50>200 + MACD positive & rising)
    from backtester.py. The TREND entry was confirmed better than BB band-bounce
    on the walk-forward OOS A/B (2026-06-01): OOS Sharpe 2.99 vs 2.42. The
    backtester and this live scan now share identical SWING entry logic.

    SPY market-regime gate (matches backtester._build_swing_calendar lines
    1341/1346): a BUY is only valid when SPY is in a bull regime and a SELL only
    in a bear regime. ``spy_bull``/``spy_bear`` come from ``_spy_regime`` on the
    SPY frame; when both are None (regime unknown) the gate is skipped so a
    direct/unit call still works.
    """
    # Warm-up: backtester sets buy_sig.iloc[:252]=False, so the first valid
    # signal is at index 252 (the 253rd bar). Require len > MIN_BARS to match
    # (the previous `< MIN_BARS` admitted a signal one bar too early).
    if len(df) <= MIN_BARS:
        return None

    row  = df.iloc[-1]
    prev = df.iloc[-2]

    adx_val = float(row.get("ADX",       np.nan))
    rsi_val = float(row.get("RSI",       np.nan))
    e20     = float(row.get("ema20",     np.nan))
    e50     = float(row.get("ema50",     np.nan))
    e200    = float(row.get("ema200",    np.nan))
    ml      = float(row.get("macd_line", np.nan))
    ms      = float(row.get("macd_sig",  np.nan))
    mh      = float(row.get("macd_hist", np.nan))
    prev_mh = float(prev.get("macd_hist", np.nan))

    if not all(np.isfinite(v) for v in
               [adx_val, rsi_val, e20, e50, e200, ml, ms, mh, prev_mh]):
        return None

    # Shared regime gate (aligned with backtester): ADX > 25
    if adx_val <= SWING_ADX_BREAK:
        return None

    if SWING_VOL_FILTER:
        vr = float(row.get("VolRatio", 0.0))
        if not np.isfinite(vr) or vr < 1.5:    # equity vol confirmation (matches _build_swing_calendar)
            return None

    # ── TREND entry trigger (mirror backtester._build_swing_calendar) ──────────
    bull_ema  = e20 > e50 > e200
    bear_ema  = e20 < e50 < e200
    macd_bull = (ml > ms) and (mh > 0) and (mh > prev_mh)
    macd_bear = (ml < ms) and (mh < 0) and (mh < prev_mh)
    rsi_bull  = SWING_RSI_BUY <= rsi_val <= 70   # inner bound patchable; outer cap fixed
    rsi_bear  = 30 <= rsi_val <= SWING_RSI_SELL

    direction = None
    if bull_ema and macd_bull and rsi_bull:
        direction = "BUY"
    elif bear_ema and macd_bear and rsi_bear:
        direction = "SELL"

    if direction is None:
        return None

    # SPY market-regime gate (mirror backtester._build_swing_calendar): the
    # validated strategy only takes longs in a SPY bull regime and shorts in a
    # bear regime. Without this the scan surfaced setups the backtest would
    # never trade (e.g. longs in a non-bull tape). Skipped when regime unknown.
    if spy_bull is not None or spy_bear is not None:
        if direction == "BUY" and not spy_bull:
            return None
        if direction == "SELL" and not spy_bear:
            return None

    close   = float(row["Close"])
    atr_val = float(row.get("atr14", np.nan))
    if not np.isfinite(atr_val) or close <= 0:
        return None

    # 1.5x ATR hard stop (matches live TradeCalculator + backtester ATR stop);
    # 12% full target (matches _build_swing_calendar level).
    stop_dist = 1.5 * atr_val
    if direction == "BUY":
        stop   = round(close - stop_dist, 4)
        target = round(close * 1.12, 4)
    else:
        stop   = round(close + stop_dist, 4)
        target = round(close * 0.88, 4)

    return {
        "layer":     "SWING",
        "direction": direction,
        "entry":     round(close, 4),
        "stop":      stop,
        "target":    target,
        "score":     round(float(row.get("confluence", 0.0)), 2),
        "atr_pct":   round(atr_val / close, 4) if close > 0 else 0.0,
    }


# ── HOLD signal — most recent bar ────────────────────────────────────────────

def _check_hold_latest(df: pd.DataFrame) -> Optional[dict]:
    """
    Detects a HOLD entry on the last completed daily bar.
    Uses _check_hold_row from backtester (expects precomputed indicators).
    """
    if len(df) < MIN_BARS:
        return None

    row = df.iloc[-1]
    sig = _check_hold_row(row)
    if sig is None:
        return None

    close   = float(row["Close"])
    atr_val = float(row.get("atr14", np.nan))
    stop    = round(close * (1 - HOLD_TRAIL_PCT), 4)          # 20% trail from entry
    target  = round(close * HOLD_APPROX_TARGET, 4)             # 50% proxy target

    return {
        "layer":     "HOLD",
        "pattern":   sig.pattern,
        "direction": "BUY",
        "entry":     round(close, 4),
        "stop":      stop,
        "target":    target,
        "score":     round(sig.score, 2),
        "atr_pct":   round(atr_val / close, 4) if close > 0 and np.isfinite(atr_val) else 0.0,
    }


# ── Earnings check ────────────────────────────────────────────────────────────

def _earnings_within_days(symbol: str, days: int = EARNINGS_WARN_DAYS) -> Optional[date]:
    """Return the nearest earnings date if within `days` calendar days, else None."""
    if not _YF_AVAILABLE:
        return None
    try:
        ticker = yf.Ticker(symbol)
        cal = ticker.calendar
        if cal is None:
            return None

        # yfinance calendar API varies across versions
        if isinstance(cal, dict):
            dates = cal.get("Earnings Date", [])
            earnings_date = dates[0] if isinstance(dates, list) and dates else dates
        elif isinstance(cal, pd.DataFrame):
            if cal.empty:
                return None
            earnings_date = (
                cal.iloc[0].get("Earnings Date")
                if "Earnings Date" in cal.columns else None
            )
        else:
            return None

        if earnings_date is None:
            return None

        ed = pd.Timestamp(earnings_date).date()
        if abs((ed - date.today()).days) <= days:
            return ed
    except Exception:
        pass
    return None


# ── Report formatter ──────────────────────────────────────────────────────────

def _format_report(
    today_str:      str,
    risk_score:     int,
    risk_level:     str,
    signal_block:   dict,
    candidates:     List[dict],
    reddit_signals: Optional[dict] = None,
) -> str:
    SEP  = "=" * 80
    DASH = "─" * 80
    lines: List[str] = []

    def w(s: str = "") -> None:
        lines.append(s)

    w(SEP)
    w(f"  BATTURE BOT — MORNING SCAN   {today_str}   (Pre-Market 9:15 ET)")
    w(SEP)
    w()

    # ── Macro environment ──────────────────────────────────────────────────────
    w("MACRO ENVIRONMENT")
    w(DASH)
    w(f"  Risk Level : {risk_level}  ({risk_score}/100)")

    events = signal_block.get("geopolitical_events", [])
    if events:
        w(f"  Top geo events ({min(3, len(events))}):")
        for ev in events[:3]:
            desc = (ev.get("description") or "")[:78]
            w(f"    [{ev.get('score', 0):.1f}] {ev.get('source', '')} — {desc}")

    fred = signal_block.get("fred_indicators", {})
    if fred:
        yc = fred.get("yield_curve")
        ur = fred.get("unemployment")
        ff = fred.get("fed_funds")
        yc_str = f"{yc}" if yc is not None else "N/A"
        ur_str = f"{ur}%" if ur is not None else "N/A"
        ff_str = f"{ff}%" if ff is not None else "N/A"
        inv_flag = "  *** INVERTED ***" if (yc is not None and yc < 0) else ""
        w(f"  FRED  |  T10Y2Y: {yc_str}{inv_flag}  |  UNRATE: {ur_str}  |  FedFunds: {ff_str}")

    eia = signal_block.get("eia_energy", {})
    if eia.get("signals"):
        w(f"  EIA Signals  : {', '.join(eia['signals'])}")

    rt = signal_block.get("reddit_trading_sentiment", {})
    if rt.get("wsb_extreme_bullish"):
        w("  Reddit/WSB   : EXTREME BULLISH — contrarian caution flag raised")

    # Reddit/WSB first-party ticker signals (data_sources/reddit_signal.py)
    if reddit_signals:
        top_items = list(reddit_signals.items())[:8]
        dd_flags  = [t for t, sig in top_items if sig.get("has_dd")]
        ticker_summary = "  ".join(
            f"{t}({sig['raw_mentions']})"
            for t, sig in top_items
        )
        dd_note = f"  DD posts: {', '.join(dd_flags)}" if dd_flags else ""
        w(f"  Reddit tickers: {ticker_summary}{dd_note}")
        w(f"    (coordinator: see reports/reddit_signals_{today_str}.json for full detail)")

    hv = (signal_block.get("news_sentiment") or {}).get("high_velocity_topics", [])
    if hv:
        topics = ", ".join(t["topic"] for t in hv[:4])
        w(f"  News velocity: {len(hv)} high-velocity topic(s) — {topics}")

    gps = signal_block.get("gps_jamming_zones", [])
    if gps:
        regions = list({z.get("region", "?") for z in gps})
        w(f"  GPS Jamming  : {len(gps)} zone(s) — {', '.join(regions[:4])}")

    adsb = signal_block.get("aviation_anomalies", [])
    ais  = signal_block.get("maritime_anomalies", [])
    if adsb or ais:
        w(f"  ADS-B / AIS  : {len(adsb)} military aircraft | {len(ais)} vessels at chokepoints")

    cf = signal_block.get("cloudflare_outages", [])
    if cf:
        w(f"  Cloudflare   : {len(cf)} network anomaly/anomalies detected")

    w()

    # ── Candidate table ────────────────────────────────────────────────────────
    w("TOP CANDIDATES")
    w(DASH)
    if not candidates:
        w("  No qualifying candidates today.")
    else:
        hdr = (
            f"  {'SYM':<8} {'LAYER':<6} {'DIR':<5} {'SCORE':>6} "
            f"{'ENTRY':>8} {'STOP':>8} {'TARGET':>9} {'R':>6}  FLAGS"
        )
        sep_row = (
            f"  {'-'*8} {'-'*6} {'-'*5} {'-'*6} "
            f"{'-'*8} {'-'*8} {'-'*9} {'-'*6}  {'-'*25}"
        )
        w(hdr)
        w(sep_row)
        for c in candidates:
            flags = c.get("earnings_flag", "")
            if c.get("pattern"):
                pat = f"[{c['pattern']}]"
                flags = f"{pat}  {flags}".strip()
            w(
                f"  {c['symbol']:<8} {c['layer']:<6} {c.get('direction','BUY'):<5} "
                f"{c['score']:>6.2f} {c['entry']:>8.2f} {c['stop']:>8.2f} "
                f"{c['target']:>9.2f} {c.get('expected_R', 0.0):>6.2f}  {flags}"
            )

    w()
    w(DASH)
    w(f"  Scan run  : {today_str}  |  Symbols evaluated : see log")
    w(SEP)

    return "\n".join(lines)


# ── Main entry point ──────────────────────────────────────────────────────────

def run_morning_scan() -> str:
    """
    Full pre-market morning scan.
    Returns the formatted report string and saves it to reports/.
    """
    today_str = date.today().isoformat()
    log.info("═══ Morning Scan %s Starting ═══", today_str)

    # 0. Signal source heartbeat — check freshness before anything else
    try:
        import signal_health as _sh
        stale = _sh.check_signal_health()
        if stale:
            log.warning("Signal health: %d stale source(s): %s",
                        len(stale), [s["source"] for s in stale])
        else:
            log.debug("Signal health: all sources fresh")
    except Exception as _exc:
        log.warning("Signal health check failed: %s", _exc)

    # 1. Macro signal block (global risk picture — symbols list is advisory for EDGAR)
    signal_block: dict = {}
    risk_score, risk_level = 0, "LOW"
    try:
        log.info("Fetching macro signal block...")
        signal_block = macro_sentinel.get_signal_block([])
        risk_score, risk_level = _compute_risk_level(signal_block)
        log.info("Macro risk: %s (%d/100)", risk_level, risk_score)
    except Exception as exc:
        log.warning("Macro signal block failed: %s", exc)

    # 1b. Reddit/WSB ticker signals (first-party public JSON API)
    reddit_signals: dict = {}
    try:
        log.info("Fetching Reddit/WSB ticker signals...")
        reddit_signals = get_reddit_signals()
        log.info(
            "Reddit signals: %d tickers — top: %s",
            len(reddit_signals),
            list(reddit_signals.keys())[:5],
        )
    except Exception as exc:
        log.warning("Reddit signal fetch failed: %s", exc)

    # 2. Load CSVs and precompute indicators
    log.info("Loading CSV data from %s...", DATA_DIR)
    raw: Dict[str, pd.DataFrame] = {}
    try:
        raw = load_data()
    except Exception as exc:
        log.error("load_data() failed: %s", exc)

    # 2b. SPY market regime (gates SWING entries to mirror the backtester)
    spy_bull, spy_bear = None, None
    try:
        spy_raw = raw.get("SPY")
        if spy_raw is not None:
            spy_bull, spy_bear = _spy_regime(precompute(spy_raw))
            log.info("SPY regime: bull=%s bear=%s", spy_bull, spy_bear)
        else:
            log.warning("SPY not in data — SWING regime gate disabled this scan")
    except Exception as exc:
        log.warning("SPY regime computation failed: %s — gate disabled", exc)

    # 3. Scan for SWING and HOLD signals
    candidates: List[dict] = []
    precompute_errors = 0
    for sym, df in raw.items():
        if sym in FOREX_SYMBOLS:
            continue
        try:
            df_p = precompute(df)
        except Exception as exc:
            precompute_errors += 1
            log.debug("%s: precompute failed: %s", sym, exc)
            continue

        swing_cand = _check_swing_row(df_p, spy_bull=spy_bull, spy_bear=spy_bear)
        if swing_cand:
            swing_cand["symbol"] = sym
            candidates.append(swing_cand)

        hold_cand = _check_hold_latest(df_p)
        if hold_cand:
            hold_cand["symbol"] = sym
            candidates.append(hold_cand)

    log.info(
        "Scan complete: %d symbols, %d raw candidates (%d precompute errors)",
        len(raw), len(candidates), precompute_errors,
    )

    # 4. Structural filter (price, ATR%, R/R gates)
    candidates = structural_filter(candidates)
    log.info("After structural_filter: %d candidates", len(candidates))

    # 5. Rank by score, take top N
    candidates.sort(key=lambda x: x["score"], reverse=True)
    top = candidates[:TOP_N]

    # 6. Earnings flags (only for top candidates — each call hits yfinance)
    for c in top:
        sym = c["symbol"]
        try:
            ed = _earnings_within_days(sym)
            c["earnings_flag"] = f"AVOID — earnings {ed}" if ed else ""
        except Exception:
            c["earnings_flag"] = ""

    # 7. Build and save report
    report = _format_report(
        today_str, risk_score, risk_level, signal_block, top, reddit_signals
    )

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = REPORTS_DIR / f"morning_scan_{today_str}.txt"
    out_path.write_text(report, encoding="utf-8")
    log.info("Report saved → %s", out_path)

    print(report)
    return report


if __name__ == "__main__":
    # Log messages contain box-drawing chars (═) and en-dashes. On a Windows
    # console the default stdout codec is cp1252, which raises UnicodeEncodeError
    # in the StreamHandler ("--- Logging error ---") and drops the line. Force
    # the stream to UTF-8 (3.7+: reconfigure); fall back to a replace-on-error
    # handler if reconfigure is unavailable.
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    _stream = logging.StreamHandler(sys.stdout)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[_stream],
    )
    run_morning_scan()
