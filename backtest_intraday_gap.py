"""
backtest_intraday_gap.py — Intraday gap-continuation backtest (PENDING_REVIEW).

Validates the gap threshold / exit logic in `intraday_gap.py` against real
5-minute bars. Drives the ACTUAL module math (should_enter / calculate_stop /
calculate_target) so the backtest and the live scanner can never drift.

DATA REALITY (verified, not assumed):
  Yahoo/yfinance serves 5-minute bars for the **last 60 calendar days only**
  ("The requested range must be within the last 60 days."). A 6-month 5m
  backtest is therefore not obtainable from this source. We use the full ~60d
  window and report the sample size honestly. ~60 trading days, after the gap +
  first-bar-confirmation filters, yields a SMALL sample — treat results as
  directional, not statistically conclusive.

SCORE GATE: the live module also requires a swing signal score >= 7.0. That
per-(symbol, day) historical score is not reconstructed here, so this backtest
measures the *pure gap-continuation mechanics* (gap size + first-bar
continuation + stop/target/time-exit). Live trade frequency will be LOWER than
what this reports, because the score gate removes setups.

Intrabar convention: if stop and target are both touched in the same 5m bar,
the STOP is assumed hit first (conservative).
"""

from __future__ import annotations

import json
import os
import sys
import warnings
from datetime import time as dtime
from typing import Dict, List, Optional

warnings.filterwarnings("ignore")

import pandas as pd
import yfinance as yf

_REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from intraday_gap import IntradayGapScanner

ET = "America/New_York"
SESSION_OPEN = dtime(9, 30)
SESSION_CLOSE = dtime(16, 0)
FIRST_BAR_START = dtime(9, 30)   # the 09:30-09:35 bar; scanner fires at 09:35


def load_watchlist() -> List[str]:
    with open(os.path.join(_REPO_ROOT, "watchlist.json")) as f:
        return json.load(f)["symbols"]


def fetch_5m(symbols: List[str]) -> Dict[str, pd.DataFrame]:
    """Download 60d of 5m bars per symbol, indexed in ET, regular session only."""
    out: Dict[str, pd.DataFrame] = {}
    for sym in symbols:
        try:
            df = yf.download(sym, period="60d", interval="5m",
                             progress=False, auto_adjust=False)
        except Exception as e:
            print(f"  [skip] {sym}: download error {e}")
            continue
        if df is None or len(df) == 0:
            print(f"  [skip] {sym}: no 5m data")
            continue
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df = df.tz_convert(ET)
        # regular session only
        t = df.index.time
        df = df[(t >= SESSION_OPEN) & (t < SESSION_CLOSE)]
        out[sym] = df
    return out


def daily_closes(df: pd.DataFrame) -> Dict:
    """Map trading date -> last regular-session close that day (~daily close)."""
    closes: Dict = {}
    for d, day_df in df.groupby(df.index.date):
        if len(day_df):
            closes[d] = float(day_df["Close"].iloc[-1])
    return closes


def simulate_day(day_df: pd.DataFrame, side: str, entry: float, stop: float,
                 target: float, exit_time: dtime) -> Optional[float]:
    """Walk the 5m bars after the first bar to the exit deadline.

    Returns the realised R multiple (pnl / per-share risk). Positive = profit.
    """
    risk = abs(entry - stop)
    if risk <= 0:
        return None
    # bars strictly after the first (09:30) bar, up to the exit deadline
    sim = day_df[(day_df.index.time > FIRST_BAR_START) & (day_df.index.time <= exit_time)]
    if len(sim) == 0:
        return None
    for _, bar in sim.iterrows():
        hi, lo = float(bar["High"]), float(bar["Low"])
        if side == "SELL":  # short: stop above, target below
            if hi >= stop:                       # stop checked first (conservative)
                return -(stop - entry) / risk    # = -1.0
            if lo <= target:
                return (entry - target) / risk
        else:               # long: stop below, target above
            if lo <= stop:
                return -(entry - stop) / risk    # = -1.0
            if hi >= target:
                return (target - entry) / risk
    # time exit at the last simulated bar's close
    exit_px = float(sim["Close"].iloc[-1])
    return (exit_px - entry) / risk if side == "BUY" else (entry - exit_px) / risk


def run_backtest(data: Dict[str, pd.DataFrame], gap_threshold: float,
                 exit_time: dtime, min_rr: float) -> List[Dict]:
    """Replay every trading day for every symbol; return the trade list."""
    scanner = IntradayGapScanner(
        watchlist=[], data_provider=lambda s: None,
        score_provider=lambda s: 9.0,   # score gate NOT modelled (see header)
        equity_provider=lambda: 100_000.0,
    )
    scanner.GAP_THRESHOLD = gap_threshold
    trades: List[Dict] = []

    for sym, df in data.items():
        closes = daily_closes(df)
        dates = sorted(closes.keys())
        prev_close_by_date = {dates[i]: closes[dates[i - 1]] for i in range(1, len(dates))}

        for d, day_df in df.groupby(df.index.date):
            prev_close = prev_close_by_date.get(d)
            if prev_close is None or prev_close <= 0:
                continue
            first = day_df[day_df.index.time == FIRST_BAR_START]
            if len(first) == 0:
                continue
            fb = first.iloc[0]
            today_open = float(fb["Open"])
            fb_open, fb_close = float(fb["Open"]), float(fb["Close"])
            gap_pct = (today_open - prev_close) / prev_close

            if gap_pct <= -gap_threshold:
                side, direction = "SELL", "down"
                confirms = fb_close < fb_open
            elif gap_pct >= gap_threshold:
                side, direction = "BUY", "up"
                confirms = fb_close > fb_open
            else:
                continue
            if not scanner.should_enter(sym, gap_pct, confirms):
                continue

            entry = fb_close
            stop = scanner.calculate_stop(entry, direction, prev_close)
            target = scanner.calculate_target(entry, stop, min_rr)
            r = simulate_day(day_df, side, entry, stop, target, exit_time)
            if r is None:
                continue
            trades.append({"symbol": sym, "date": str(d), "side": side,
                           "gap_pct": gap_pct, "R": r})
    return trades


def summarise(trades: List[Dict], label: str) -> Dict:
    n = len(trades)
    if n == 0:
        print(f"{label}: 0 trades")
        return {"label": label, "trades": 0}
    wins = [t for t in trades if t["R"] > 0]
    losses = [t for t in trades if t["R"] <= 0]
    win_rate = len(wins) / n
    avg_win = sum(t["R"] for t in wins) / len(wins) if wins else 0.0
    avg_loss = sum(t["R"] for t in losses) / len(losses) if losses else 0.0
    rr = (avg_win / abs(avg_loss)) if avg_loss != 0 else float("inf")
    expectancy = sum(t["R"] for t in trades) / n
    print(f"{label}: trades={n}  win_rate={win_rate:.1%}  "
          f"avg_win={avg_win:+.2f}R  avg_loss={avg_loss:+.2f}R  "
          f"R:R={rr:.2f}  expectancy={expectancy:+.2f}R/trade")
    return {"label": label, "trades": n, "win_rate": win_rate, "avg_win": avg_win,
            "avg_loss": avg_loss, "rr": rr, "expectancy": expectancy}


if __name__ == "__main__":
    print("Fetching 60d of 5m bars for the watchlist (yfinance)...")
    syms = load_watchlist()
    data = fetch_5m(syms)
    span = ""
    for df in data.values():
        if len(df):
            span = f"{df.index[0].date()} -> {df.index[-1].date()}"
            break
    print(f"Loaded {len(data)}/{len(syms)} symbols. Window: {span}\n")

    # --- Baseline: the module's shipped parameters ---
    print("=== BASELINE (gap=0.5%, exit=10:30, R:R=1.5) ===")
    base = run_backtest(data, 0.005, dtime(10, 30), 1.5)
    summarise(base, "baseline")

    # --- Parameter sweep (local; transparent) ---
    print("\n=== PARAMETER SWEEP ===")
    results = []
    for gap in (0.003, 0.005, 0.0075):
        for ex in (dtime(10, 0), dtime(10, 30), dtime(11, 0)):
            for rr in (1.0, 1.5, 2.0):
                tr = run_backtest(data, gap, ex, rr)
                lbl = f"gap={gap:.3%} exit={ex.strftime('%H:%M')} rr={rr}"
                results.append(summarise(tr, lbl))

    ranked = [r for r in results if r.get("trades", 0) >= 10]
    ranked.sort(key=lambda r: r.get("expectancy", -99), reverse=True)
    print("\n=== TOP BY EXPECTANCY (>=10 trades only) ===")
    for r in ranked[:5]:
        print(f"  {r['label']}: exp={r['expectancy']:+.2f}R "
              f"win={r['win_rate']:.1%} rr={r['rr']:.2f} n={r['trades']}")
