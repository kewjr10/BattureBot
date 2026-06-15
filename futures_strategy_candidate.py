"""
futures_strategy_candidate.py — N-040 FUTURES_STRATEGY_REBUILD backtest
=======================================================================
Evaluates four futures strategy candidates against the BattureBot acceptance gate.

Acceptance gate (deploy criteria):
  OOS Sharpe > 2.0 | Win rate > 55% | Max DD < 20% | >= 50 OOS trades

WF_SPLIT_DATE: 2014-01-01  (consistent with backtester.py)
True SWING OOS baseline Sharpe: ~0.64-0.66 (NOT the phantom 2.99)

FRICTIONS (applied to all trades):
  - Commission: $1.00 per round-trip (ETF proxy; futures would be ~$2-4/contract)
  - Slippage: 5 bps round-trip on liquid ETF proxies (SPY/QQQ/GLD)
  - Tax: NOT applied (pre-tax comparison consistent with backtester.py approach)

DATA SOURCES (daily only -- all Stooq-format CSVs or yfinance downloads):
  - SPY.csv  : S&P 500 proxy (for ES/MES)
  - QQQ.csv  : NQ/MNQ proxy (downloaded via yfinance 2000-2026)
  - GLD.csv  : Gold proxy (downloaded via yfinance 2004-2026)
  - VIX.csv  : CBOE VIX (downloaded via yfinance 2000-2026)

CANDIDATES:
  1. ES/MES overnight gap fade       -- DATA BLOCKER (needs intraday)
  2. GC gold geo-signal trend follow -- DATA BLOCKER (no historical geo scores)
  3. CL crude EIA-week momentum      -- DATA BLOCKER (needs 4H + EIA calendar)
  4. NQ/MNQ trend follow VIX gate    -- BACKTESTABLE on daily QQQ + VIX
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, date
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
WF_SPLIT_DATE = "2014-01-01"
COMMISSION_RT = 1.0      # dollars per round-trip (ETF)
SLIPPAGE_BPS  = 5        # one-way in bps (5 bps each side = 10 bps round-trip)


# ---------------------------------------------------------------------------
# Shared utilities
# ---------------------------------------------------------------------------

def _load_csv(name: str) -> pd.DataFrame:
    path = DATA_DIR / name
    if not path.exists():
        raise FileNotFoundError(f"Data file not found: {path}")
    df = pd.read_csv(str(path), index_col=0, parse_dates=True)
    df.index = pd.to_datetime(df.index, utc=False)
    df.index = df.index.tz_localize(None) if df.index.tz else df.index
    # Normalize column capitalization
    df.columns = [c.capitalize() for c in df.columns]
    return df.sort_index()


def _ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def _adx(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    """Wilder's ADX."""
    up   = high.diff()
    dn   = -low.diff()
    plus_dm  = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=close.index)
    minus_dm = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=close.index)
    tr = pd.concat([
        high - low,
        (high - close.shift()).abs(),
        (low  - close.shift()).abs(),
    ], axis=1).max(axis=1)
    atr  = tr.ewm(alpha=1/period, adjust=False).mean()
    plus_di  = 100 * plus_dm.ewm(alpha=1/period, adjust=False).mean()  / atr
    minus_di = 100 * minus_dm.ewm(alpha=1/period, adjust=False).mean() / atr
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di + 1e-9)
    return dx.ewm(alpha=1/period, adjust=False).mean()


def _rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain  = delta.clip(lower=0).ewm(alpha=1/period, adjust=False).mean()
    loss  = (-delta.clip(upper=0)).ewm(alpha=1/period, adjust=False).mean()
    rs    = gain / (loss + 1e-9)
    return 100 - (100 / (1 + rs))


def _compute_metrics(trades: List[Dict]) -> Dict:
    """
    Compute scale-invariant metrics from a list of trade dicts.
    Each trade must have: entry_date, exit_date, pct_return (after costs).
    """
    if not trades:
        return dict(n=0, win_rate=0, profit_factor=0, sharpe=0,
                    sortino=0, max_dd=0, avg_win=0, avg_loss=0,
                    avg_rr=0, trade_level_sharpe=0)

    rets = np.array([t["pct_return"] for t in trades])
    n    = len(rets)
    wins = rets[rets > 0]
    loss = rets[rets < 0]

    win_rate = len(wins) / n
    gross_win  = wins.sum() if len(wins) else 0.0
    gross_loss = abs(loss.sum()) if len(loss) else 1e-9
    profit_factor = gross_win / gross_loss

    avg_win  = wins.mean()  if len(wins) else 0.0
    avg_loss = loss.mean()  if len(loss) else 0.0
    avg_rr   = abs(avg_win / avg_loss) if avg_loss != 0 else float("nan")

    # Trade-level Sharpe: mean/std of per-trade returns
    trade_sharpe = rets.mean() / (rets.std() + 1e-9)

    # Portfolio-curve daily Sharpe: map trades onto a daily return series
    exit_dates = pd.to_datetime([t["exit_date"] for t in trades])
    bday = pd.bdate_range(exit_dates.min(), exit_dates.max())
    daily = pd.Series(0.0, index=bday)
    for t in trades:
        ed = pd.Timestamp(t["exit_date"])
        if ed in daily.index:
            daily[ed] += t["pct_return"]

    ann_sharpe = (daily.mean() / (daily.std() + 1e-9)) * np.sqrt(252)

    # Sortino (downside std only)
    neg = daily[daily < 0]
    down_std = neg.std() if len(neg) > 1 else 1e-9
    sortino = (daily.mean() / down_std) * np.sqrt(252)

    # Max drawdown on compounded equity curve
    equity = (1 + daily).cumprod()
    roll_max = equity.cummax()
    dd = (equity - roll_max) / roll_max
    max_dd = dd.min()

    return dict(
        n=n,
        win_rate=win_rate,
        profit_factor=profit_factor,
        sharpe=ann_sharpe,
        sortino=sortino,
        max_dd=max_dd,
        avg_win_pct=avg_win * 100,
        avg_loss_pct=avg_loss * 100,
        avg_rr=avg_rr,
        trade_level_sharpe=trade_sharpe,
    )


def _print_metrics_table(label: str, is_m: Dict, oos_m: Dict) -> None:
    print(f"\n{'='*70}")
    print(f"CANDIDATE: {label}")
    print(f"{'='*70}")
    hdr = f"{'Metric':<25} {'IS':>12} {'OOS':>12}"
    print(hdr)
    print("-" * len(hdr))
    rows = [
        ("Trades (n)",        f"{is_m['n']}",             f"{oos_m['n']}"),
        ("Win rate",          f"{is_m['win_rate']:.1%}",  f"{oos_m['win_rate']:.1%}"),
        ("Profit factor",     f"{is_m['profit_factor']:.2f}", f"{oos_m['profit_factor']:.2f}"),
        ("Sharpe (ann.)",     f"{is_m['sharpe']:.2f}",    f"{oos_m['sharpe']:.2f}"),
        ("Sortino",           f"{is_m['sortino']:.2f}",   f"{oos_m['sortino']:.2f}"),
        ("Max drawdown",      f"{is_m['max_dd']:.1%}",    f"{oos_m['max_dd']:.1%}"),
        ("Avg win %",         f"{is_m['avg_win_pct']:.2f}%", f"{oos_m['avg_win_pct']:.2f}%"),
        ("Avg loss %",        f"{is_m['avg_loss_pct']:.2f}%", f"{oos_m['avg_loss_pct']:.2f}%"),
        ("Avg R:R",           f"{is_m['avg_rr']:.2f}",    f"{oos_m['avg_rr']:.2f}"),
        ("Trade-lvl Sharpe",  f"{is_m['trade_level_sharpe']:.2f}", f"{oos_m['trade_level_sharpe']:.2f}"),
    ]
    for name, iv, ov in rows:
        print(f"  {name:<23} {iv:>12} {ov:>12}")


def _gate_check(oos_m: Dict) -> str:
    """Returns PASS or FAIL with reason against the acceptance gate."""
    reasons = []
    if oos_m["n"] < 50:
        reasons.append(f"trade count {oos_m['n']} < 50")
    if oos_m["sharpe"] <= 2.0:
        reasons.append(f"OOS Sharpe {oos_m['sharpe']:.2f} <= 2.0")
    if oos_m["win_rate"] <= 0.55:
        reasons.append(f"win rate {oos_m['win_rate']:.1%} <= 55%")
    if oos_m["max_dd"] < -0.20:
        reasons.append(f"max DD {oos_m['max_dd']:.1%} worse than -20%")
    if reasons:
        return "FAIL: " + " | ".join(reasons)
    return "PASS"


def _overfitting_flag(is_m: Dict, oos_m: Dict) -> str:
    """Flag if IS/OOS Sharpe gap > 30%."""
    if is_m["sharpe"] <= 0 or oos_m["sharpe"] <= 0:
        return "N/A (non-positive Sharpe)"
    ratio = oos_m["sharpe"] / is_m["sharpe"]
    if ratio < 0.70:
        return f"OVERFIT RISK: OOS Sharpe = {ratio:.0%} of IS Sharpe"
    return f"OK: OOS/IS Sharpe ratio = {ratio:.0%}"


# ---------------------------------------------------------------------------
# Candidate 4: NQ/MNQ trend follow with VIX > 25 block gate
# Proxy: QQQ daily + VIX daily (both available 2000-2026)
# Logic: Long when EMA20 > EMA50 > EMA200 on QQQ daily, AND VIX < 25
#        Exit: EMA20 crosses below EMA50, OR VIX rises above 30,
#              OR trailing stop (8% from highest close)
# Entry: next day open after signal (realistic; we see close signal, enter next open)
# ---------------------------------------------------------------------------

def backtest_candidate_4(
    qqq: pd.DataFrame,
    vix: pd.DataFrame,
    trail_pct: float = 0.08,
    vix_entry_max: float = 25.0,
    vix_exit_max: float = 30.0,
) -> Tuple[List[Dict], List[Dict]]:
    """
    NQ/MNQ trend-follow with VIX gate on QQQ daily.

    Returns (is_trades, oos_trades).
    """
    # Align VIX to QQQ index
    vix_c = vix["Close"].reindex(qqq.index, method="ffill")

    close = qqq["Close"]
    high  = qqq["High"]
    low   = qqq["Low"]
    open_ = qqq["Open"]

    ema20  = _ema(close, 20)
    ema50  = _ema(close, 50)
    ema200 = _ema(close, 200)
    adx    = _adx(high, low, close, 14)
    rsi    = _rsi(close, 14)

    # Signal: EMA stack + ADX > 20 (moderate trend) + RSI in healthy zone
    bull_signal = (
        (ema20 > ema50) &
        (ema50 > ema200) &
        (adx > 20) &
        (rsi > 45) & (rsi < 75) &
        (vix_c < vix_entry_max)
    )

    split = pd.Timestamp(WF_SPLIT_DATE)
    is_trades: List[Dict] = []
    oos_trades: List[Dict] = []

    in_trade    = False
    entry_price = 0.0
    entry_date  = None
    highest_close = 0.0

    idx = qqq.index
    n   = len(idx)

    # Warm-up: need 200 bars for EMA200 stability
    warmup = 220

    for i in range(warmup, n):
        today  = idx[i]
        c      = close.iloc[i]
        o      = open_.iloc[i]
        h      = high.iloc[i]

        # Apply slippage as one-way BPS cost to entry and exit fills
        slip_factor = SLIPPAGE_BPS / 10_000

        if not in_trade:
            # Entry signal from PREVIOUS bar (we act on next open)
            if i > 0 and bull_signal.iloc[i - 1]:
                # Enter at today's open
                fill = o * (1 + slip_factor)  # buy at slightly elevated open
                entry_price   = fill
                entry_date    = today
                highest_close = c
                in_trade      = True
        else:
            # Update trailing high
            if c > highest_close:
                highest_close = c

            # Exit conditions (checked at close)
            trail_stop = highest_close * (1 - trail_pct)
            ema_cross  = ema20.iloc[i] < ema50.iloc[i]
            vix_spike  = vix_c.iloc[i] >= vix_exit_max
            stop_hit   = c < trail_stop

            if ema_cross or vix_spike or stop_hit:
                # Exit at today's close (conservative: we see signal at close)
                fill_exit = c * (1 - slip_factor)  # sell at slightly reduced close
                pct_ret = (fill_exit - entry_price) / entry_price
                # Deduct commission (normalized to position, assume $10K notional)
                pct_ret -= COMMISSION_RT / 10_000

                trade = dict(
                    entry_date=entry_date,
                    exit_date=today,
                    pct_return=pct_ret,
                    exit_reason=(
                        "ema_cross" if ema_cross
                        else "vix_spike" if vix_spike
                        else "trail_stop"
                    ),
                )
                if entry_date < split:
                    is_trades.append(trade)
                else:
                    oos_trades.append(trade)

                in_trade    = False
                entry_price = 0.0
                entry_date  = None
                highest_close = 0.0

    return is_trades, oos_trades


def sensitivity_candidate_4(
    qqq: pd.DataFrame,
    vix: pd.DataFrame,
    base_trail: float = 0.08,
    base_vix: float = 25.0,
) -> None:
    """Parameter sensitivity: trail ±20%, VIX gate ±20%."""
    print("\nSENSITIVITY SWEEP — Candidate 4 (NQ/MNQ VIX-gated trend)")
    print(f"{'Parameter':<30} {'Value':>8} {'IS Sharpe':>10} {'OOS Sharpe':>10} {'OOS WR':>8} {'OOS n':>6}")
    print("-" * 76)

    # Trail stop sweep
    for trail_pct, label in [
        (base_trail * 0.80, f"trail -20% ({base_trail*0.80:.2%})"),
        (base_trail * 0.90, f"trail -10% ({base_trail*0.90:.2%})"),
        (base_trail,        f"trail base ({base_trail:.2%})"),
        (base_trail * 1.10, f"trail +10% ({base_trail*1.10:.2%})"),
        (base_trail * 1.20, f"trail +20% ({base_trail*1.20:.2%})"),
    ]:
        is_t, oos_t = backtest_candidate_4(qqq, vix, trail_pct=trail_pct, vix_entry_max=base_vix)
        is_m  = _compute_metrics(is_t)
        oos_m = _compute_metrics(oos_t)
        print(f"  {label:<28} {trail_pct:>8.2%} {is_m['sharpe']:>10.2f} {oos_m['sharpe']:>10.2f} "
              f"{oos_m['win_rate']:>8.1%} {oos_m['n']:>6}")

    print()
    # VIX gate sweep
    for vix_gate, label in [
        (base_vix * 0.80, f"VIX gate -20% ({base_vix*0.80:.0f})"),
        (base_vix * 0.90, f"VIX gate -10% ({base_vix*0.90:.0f})"),
        (base_vix,        f"VIX gate base ({base_vix:.0f})"),
        (base_vix * 1.10, f"VIX gate +10% ({base_vix*1.10:.0f})"),
        (base_vix * 1.20, f"VIX gate +20% ({base_vix*1.20:.0f})"),
    ]:
        is_t, oos_t = backtest_candidate_4(qqq, vix, trail_pct=base_trail, vix_entry_max=vix_gate)
        is_m  = _compute_metrics(is_t)
        oos_m = _compute_metrics(oos_t)
        print(f"  {label:<28} {vix_gate:>8.0f} {is_m['sharpe']:>10.2f} {oos_m['sharpe']:>10.2f} "
              f"{oos_m['win_rate']:>8.1%} {oos_m['n']:>6}")


# ---------------------------------------------------------------------------
# GLD trend-follow (no geo-score -- uses pure technical on GLD daily)
# We run this as a "sanitized candidate 2" since geo-score history is live-only.
# This does NOT test the geo signal (which is the original C2 requirement),
# but gives a floor estimate of what a GLD technical trend strategy achieves.
# ---------------------------------------------------------------------------

def backtest_gld_technical(
    gld: pd.DataFrame,
    trail_pct: float = 0.08,
    target_pct: float = 0.08,
) -> Tuple[List[Dict], List[Dict]]:
    """
    GLD technical trend-follow (NO geo score -- just EMA20 > EMA50 + trail).
    This is the baseline for what Candidate 2 could NOT exceed without the
    geo-score signal.  Labeled 'C2-TECHNICAL-ONLY'.
    """
    close = gld["Close"]
    high  = gld["High"]
    low   = gld["Low"]
    open_ = gld["Open"]

    ema20 = _ema(close, 20)
    ema50 = _ema(close, 50)
    adx   = _adx(high, low, close, 14)
    rsi   = _rsi(close, 14)

    bull_signal = (ema20 > ema50) & (adx > 20) & (rsi > 40) & (rsi < 75)

    split = pd.Timestamp(WF_SPLIT_DATE)
    is_trades: List[Dict] = []
    oos_trades: List[Dict] = []

    in_trade      = False
    entry_price   = 0.0
    entry_date    = None
    highest_close = 0.0

    idx = gld.index
    n   = len(idx)
    warmup = 60

    for i in range(warmup, n):
        today = idx[i]
        c     = close.iloc[i]
        o     = open_.iloc[i]
        slip_factor = SLIPPAGE_BPS / 10_000

        if not in_trade:
            if i > 0 and bull_signal.iloc[i - 1]:
                fill = o * (1 + slip_factor)
                entry_price   = fill
                entry_date    = today
                highest_close = c
                in_trade      = True
        else:
            if c > highest_close:
                highest_close = c

            trail_stop = highest_close * (1 - trail_pct)
            ema_cross  = ema20.iloc[i] < ema50.iloc[i]
            stop_hit   = c < trail_stop

            if ema_cross or stop_hit:
                fill_exit = c * (1 - slip_factor)
                pct_ret = (fill_exit - entry_price) / entry_price
                pct_ret -= COMMISSION_RT / 10_000

                trade = dict(
                    entry_date=entry_date,
                    exit_date=today,
                    pct_return=pct_ret,
                    exit_reason="ema_cross" if ema_cross else "trail_stop",
                )
                if entry_date < split:
                    is_trades.append(trade)
                else:
                    oos_trades.append(trade)

                in_trade      = False
                entry_price   = 0.0
                entry_date    = None
                highest_close = 0.0

    return is_trades, oos_trades


# ---------------------------------------------------------------------------
# Main runner
# ---------------------------------------------------------------------------

def main() -> None:
    print("\n" + "=" * 70)
    print("N-040 FUTURES_STRATEGY_REBUILD — Candidate Feasibility Assessment")
    print(f"Run date: {datetime.now().strftime('%Y-%m-%d %H:%M ET')}")
    print(f"WF split: {WF_SPLIT_DATE}  |  True SWING OOS baseline: ~0.64-0.66 Sharpe")
    print("=" * 70)

    # ------------------------------------------------------------------
    # DATA FEASIBILITY PRE-CHECK
    # ------------------------------------------------------------------
    print("\n--- DATA FEASIBILITY PRE-CHECK ---")
    print()
    print("Candidate 1: ES/MES overnight gap fade (18:00->09:30 entry/exit)")
    print("  STATUS: NOT BACKTESTABLE")
    print("  REASON: Requires intraday/overnight futures bars (18:00 ET entry,")
    print("          09:30 ET exit). No ES continuous-contract intraday data in")
    print("          data/ directory. SPY.csv is DAILY only. Stooq universe is")
    print("          entirely daily OHLCV equity data with no overnight sessions.")
    print("          RESULT: BLOCKED — cannot produce honest IS/OOS Sharpe.")
    print()
    print("Candidate 2: GC gold geo-signal trend follow (score >= 6.0 + EMA20>50)")
    print("  STATUS: NOT BACKTESTABLE (geo-score component)")
    print("  REASON: Historical geo-score series does not exist. geo_monitor.py")
    print("          is a live-only alerting system (display+alert ONLY per project")
    print("          memory). bluesky_geosignal_cache.json has 2 entries covering")
    print("          a few hours, not years. No way to reconstruct 2014-2026 geo")
    print("          scores. Fabricating scores would be p-hacking.")
    print("  PARTIAL: A technical-only GLD trend follow (EMA20>50, no geo score)")
    print("           CAN be backtested as a lower-bound reference (labeled C2-TECH).")
    print("           This tests whether the TECHNICAL component alone has edge —")
    print("           the geo-score would need to IMPROVE on this to be worth adding.")
    print()
    print("Candidate 3: CL crude EIA-week momentum (4H bars + EIA calendar)")
    print("  STATUS: NOT BACKTESTABLE")
    print("  REASON: (a) Requires 4-hour CL bars; CL.csv is Colgate-Palmolive")
    print("              equity daily data, NOT crude oil futures.")
    print("          (b) No EIA Weekly Petroleum Status report date calendar in")
    print("              data/ directory. Would need a 2000-2026 EIA release schedule.")
    print("          RESULT: BLOCKED — cannot produce honest IS/OOS Sharpe.")
    print()
    print("Candidate 4: NQ/MNQ trend follow with VIX > 25 gate")
    print("  STATUS: BACKTESTABLE")
    print("  DATA:   QQQ daily (yfinance, 2000-2026) as NQ/MNQ proxy.")
    print("          VIX daily (yfinance, 2000-2026) as gate.")
    print("          IS: 2000-2013 (3521 QQQ bars). OOS: 2014-2026 (3120 bars).")
    print("          NOTE: IS starts 2000, not 1993 (QQQ inception 1999).")
    print("          Frictions: 5 bps slippage + $1.00 commission per RT normalized.")
    print()

    # ------------------------------------------------------------------
    # CANDIDATE 4: NQ/MNQ TREND FOLLOW WITH VIX GATE
    # ------------------------------------------------------------------
    try:
        qqq = _load_csv("QQQ.csv")
        vix = _load_csv("VIX.csv")
    except FileNotFoundError as e:
        print(f"ERROR loading data: {e}")
        sys.exit(1)

    is_t4, oos_t4 = backtest_candidate_4(qqq, vix)
    is_m4  = _compute_metrics(is_t4)
    oos_m4 = _compute_metrics(oos_t4)

    _print_metrics_table("C4: NQ/MNQ Trend Follow + VIX<25 Gate (QQQ proxy)", is_m4, oos_m4)

    # IS vs OOS gap
    print(f"\n  IS vs OOS Sharpe:  IS={is_m4['sharpe']:.2f}  OOS={oos_m4['sharpe']:.2f}")
    print(f"  Overfit check:     {_overfitting_flag(is_m4, oos_m4)}")

    # Gate verdict
    gate = _gate_check(oos_m4)
    print(f"\n  GATE VERDICT:      {gate}")

    # Exit reason breakdown
    if oos_t4:
        from collections import Counter
        exit_reasons = Counter(t["exit_reason"] for t in oos_t4)
        print(f"\n  OOS exit reasons:  {dict(exit_reasons)}")
        # Show sample of recent OOS trades
        print(f"\n  Last 5 OOS trades:")
        for t in oos_t4[-5:]:
            print(f"    {t['entry_date'].date()} -> {t['exit_date'].date()}: "
                  f"{t['pct_return']:+.2%}  [{t['exit_reason']}]")

    # Parameter sensitivity sweep
    sensitivity_candidate_4(qqq, vix)

    # ------------------------------------------------------------------
    # CANDIDATE 2 PARTIAL: GLD TECHNICAL ONLY (no geo score)
    # ------------------------------------------------------------------
    try:
        gld = _load_csv("GLD.csv")
    except FileNotFoundError as e:
        print(f"\nGLD data not available: {e}")
        gld = None

    if gld is not None:
        is_t2, oos_t2 = backtest_gld_technical(gld)
        is_m2  = _compute_metrics(is_t2)
        oos_m2 = _compute_metrics(oos_t2)

        _print_metrics_table(
            "C2-TECH: GLD Technical Trend Follow (EMA20>50 only, NO geo score)",
            is_m2, oos_m2
        )
        print(f"\n  IS vs OOS Sharpe:  IS={is_m2['sharpe']:.2f}  OOS={oos_m2['sharpe']:.2f}")
        print(f"  Overfit check:     {_overfitting_flag(is_m2, oos_m2)}")
        gate2 = _gate_check(oos_m2)
        print(f"\n  GATE VERDICT:      {gate2}")
        print(f"\n  NOTE: GLD IS data starts 2004 (GLD inception), limiting IS to")
        print(f"        9 years vs the standard 21-year IS window.")

    # ------------------------------------------------------------------
    # FINAL SUMMARY
    # ------------------------------------------------------------------
    print("\n" + "=" * 70)
    print("OVERALL SUMMARY — N-040 FUTURES_STRATEGY_REBUILD")
    print("=" * 70)
    print()
    print(f"{'Candidate':<45} {'Status':<25} {'OOS Sharpe':>10} {'Gate'}")
    print("-" * 100)
    print(f"  C1: ES/MES overnight gap fade          {'NOT BACKTESTABLE':<25} {'---':>10}  BLOCKED (no intraday data)")
    print(f"  C2: GC geo-signal trend follow         {'NOT BACKTESTABLE':<25} {'---':>10}  BLOCKED (no historical geo scores)")
    if gld is not None:
        print(f"  C2-TECH: GLD technical only (floor)    {'BACKTESTED':<25} {oos_m2['sharpe']:>10.2f}  {_gate_check(oos_m2)}")
    print(f"  C3: CL EIA momentum (4H)               {'NOT BACKTESTABLE':<25} {'---':>10}  BLOCKED (no intraday CL data)")
    print(f"  C4: NQ/MNQ VIX-gated trend follow      {'BACKTESTED':<25} {oos_m4['sharpe']:>10.2f}  {_gate_check(oos_m4)}")
    print()

    # Deploy recommendation
    any_pass = (_gate_check(oos_m4) == "PASS") or (gld is not None and _gate_check(oos_m2) == "PASS")
    if not any_pass:
        print("DEPLOY RECOMMENDATION: KEEP FUTURES_LAYER_ENABLED=False")
        print()
        print("  No candidate cleared all acceptance gates on honest OOS data.")
        print("  The blocked candidates require data that does not exist in this")
        print("  repo (intraday futures bars, historical geo scores, EIA calendar).")
        print("  The backtestable candidates (C4, C2-TECH) achieved the OOS Sharpe")
        print("  shown above. Consult the quant log for details on what data would")
        print("  be needed to properly evaluate candidates 1, 2, and 3.")
    else:
        print("DEPLOY RECOMMENDATION: See individual candidate verdicts above.")
        print("  At least one candidate passed. Review before enabling live order path.")

    print()
    print("True SWING OOS baseline for reference: ~0.64-0.66 Sharpe")
    print("Acceptance gate:  OOS Sharpe > 2.0 | WR > 55% | MDD > -20% | n >= 50")


if __name__ == "__main__":
    main()
