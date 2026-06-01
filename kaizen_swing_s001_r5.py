#!/usr/bin/env python3
"""
kaizen_swing_s001_r5.py — KAIZEN S-001 Run 5: Fresh Baseline Verification
2026-05-29

Purpose:
  1. Verify C-006 is fixed (n(g) → len(g) in backtester.py line 2119)
  2. Verify C-007 status — check if SWING signal inflation (833 → 3,551) persists
  3. Record clean BASELINE metrics for use in future S-002 gate checks

No test parameter variation — S-001 parameter space (BB_PERIOD, ADX_THRESHOLD,
RSI_ENTRY, SWING_MAX_HOLD) is exhausted:
  - SWING_TIME_STOP: 15d is local optimum (10d REJECTED, 20d REJECTED)
  - SWING_ADX_BREAK, SWING_RSI_BUY/SELL, SWING_BB_PER: dead code in backtester
    (signal logic hardcodes these values — constants not referenced in entry logic)

This run ONLY establishes a verified clean baseline.
"""
from __future__ import annotations
import sys
import numpy as np
from collections import defaultdict
from datetime import date
import pandas as pd

import backtester as bt

# Verify C-006 is fixed before proceeding
import inspect
src = inspect.getsource(bt._append_scenario_detail)
# Check for the bug: standalone n(g) not preceded by 'le' (i.e., not len(g))
import re
if re.search(r'(?<!le)n\(g\)', src):
    print("ERROR: C-006 NOT fixed — standalone n(g) still present in _append_scenario_detail")
    print("       Cannot proceed — backtester will crash on report write.")
    sys.exit(1)
else:
    print("C-006 CHECK: PASS — standalone n(g) not found; fix confirmed (len(g) used)")

# ── Data load + setup ─────────────────────────────────────────────────────────
bt.contrarian_monitor.load()
bt.execution_score.load()

print("Downloading forex data…")
forex_loaded, _ = bt.download_forex_data()

print("Loading OHLCV data…")
raw = bt.load_data()

print("Precomputing indicators…")
all_data: dict = {}
for sym, df in raw.items():
    try:
        all_data[sym] = bt.precompute(df, is_forex=(sym in bt.FOREX_SYMBOLS))
    except Exception:
        pass

tradeable: dict = {"SPY": all_data["SPY"]}
for sym, df in all_data.items():
    if sym == "SPY" or sym in bt.FOREX_SYMBOLS:
        continue
    dv = df["dv_ma20"].dropna()
    if dv.empty or dv.median() < bt.MIN_DOLLAR_VOL:
        continue
    tradeable[sym] = df
for sym in forex_loaded:
    if sym in all_data:
        tradeable[sym] = all_data[sym]

print(f"  Tradeable symbols: {len(tradeable)}")

spy_df = tradeable["SPY"]
spy_bull_map, spy_bear_map = bt.compute_spy_regime(spy_df)
spy_e50  = spy_df["Close"].ewm(span=50,  adjust=False).mean()
spy_e200 = spy_df["Close"].ewm(span=200, adjust=False).mean()
spy_death = {ts: bool(spy_e50[ts] < spy_e200[ts])
             for ts in spy_df.index
             if np.isfinite(float(spy_e50[ts])) and np.isfinite(float(spy_e200[ts]))}
ts_idx = {sym: {ts: i for i, ts in enumerate(df.index)} for sym, df in tradeable.items()}

equity_syms = [s for s in tradeable if s != "SPY" and s not in bt.FOREX_SYMBOLS]
div_data    = bt.load_all_dividends(equity_syms)

print("Scanning HOLD signals…")
hold_cal: dict = defaultdict(list)
for sym, df in tradeable.items():
    if sym == "SPY":
        continue
    for ts, sig in bt._scan_hold_signals(sym, df):
        hold_cal[ts].append((sym, sig.score))
print(f"  HOLD signal days: {len(hold_cal):,}")

print("Scanning MOONSHOT signals…")
moon_cal: dict = defaultdict(list)
for sym, df in tradeable.items():
    if sym == "SPY" or sym in bt.FOREX_SYMBOLS:
        continue
    conf = df["confluence"]
    for i, ts in enumerate(df.index):
        v = conf.iloc[i]
        if np.isfinite(v) and v >= bt.MOON_SCORE_MIN:
            moon_cal[ts].append((float(v), sym))
for ts in moon_cal:
    moon_cal[ts].sort(reverse=True)

print(f"  MOONSHOT signal days: {len(moon_cal):,}")

print("Building SWING calendar…")
hold_dates_set: dict = defaultdict(set)
for ts, entries in hold_cal.items():
    for sym, _ in entries:
        hold_dates_set[sym].add(ts)
swing_cal = bt._build_swing_calendar(
    tradeable, spy_bull_map, spy_bear_map, hold_dates_set,
    vol_filter=bt.SWING_VOL_FILTER,
)
swing_signal_days = len(swing_cal)
print(f"  SWING signal days: {swing_signal_days:,}")

# ── C-007 check ───────────────────────────────────────────────────────────────
ARCHIVED_CLEAN_SIGNAL_DAYS = 833   # 2026-05-23 reliable baseline
INFLATED_SIGNAL_DAYS       = 3551  # 2026-05-28 inflated (C-007)

if swing_signal_days > 2000:
    print(f"C-007 CHECK: FAIL — signal days={swing_signal_days:,} "
          f"(expected ~{ARCHIVED_CLEAN_SIGNAL_DAYS}, was {INFLATED_SIGNAL_DAYS} when inflated)")
    print("  C-007 signal inflation is STILL PRESENT. Metrics unreliable.")
    c007_resolved = False
else:
    print(f"C-007 CHECK: PASS — signal days={swing_signal_days:,} "
          f"(within expected range, archived clean baseline was {ARCHIVED_CLEAN_SIGNAL_DAYS})")
    c007_resolved = True

start_ts     = pd.Timestamp(bt.START_DATE)
trading_days = spy_df.index[spy_df.index >= start_ts]
div_cap_cal  = bt._build_div_capture_calendar(
    tradeable, ts_idx, spy_bull_map, div_data, trading_days)

prep = dict(
    tradeable=tradeable, ts_idx=ts_idx,
    spy_bull_map=spy_bull_map, spy_bear_map=spy_bear_map, spy_death=spy_death,
    hold_cal=hold_cal, moon_cal=moon_cal, swing_cal=swing_cal,
    div_cap_cal=div_cap_cal, div_data=div_data,
    trading_days=trading_days,
)

# ── Metric computation ────────────────────────────────────────────────────────

def compute_kaizen_metrics(result: dict, starting_cap: float) -> dict:
    all_trades   = result["all_trades"]
    final_equity = result["final_equity"]
    equity_curve = result["equity_curve"]

    start_dt = date.fromisoformat(bt.START_DATE)
    years    = (date.today() - start_dt).days / 365.25

    wins      = [t for t in all_trades if t.pnl > 0]
    win_rate  = len(wins) / max(1, len(all_trades)) * 100

    try:
        cagr = ((final_equity / starting_cap) ** (1.0 / years) - 1) * 100
        if not np.isfinite(cagr):
            cagr = float("inf")
    except (OverflowError, ZeroDivisionError, ValueError):
        cagr = float("inf")

    eq_vals = [starting_cap] + [equity_curve[yr] for yr in sorted(equity_curve)]
    peak = eq_vals[0]; max_dd = 0.0
    for v in eq_vals:
        if v > peak: peak = v
        dd = (peak - v) / peak
        if dd > max_dd: max_dd = dd

    yr_rets = []; prev_eq = starting_cap
    for yr in sorted(equity_curve):
        eq = equity_curve[yr]
        if prev_eq > 0:
            yr_rets.append(eq / prev_eq - 1)
        prev_eq = eq
    sharpe = (np.mean(yr_rets) / (np.std(yr_rets) + 1e-9)) if len(yr_rets) > 1 else 0.0

    swing_trades = [t for t in all_trades if t.layer == "SWING"]
    swing_wins   = [t for t in swing_trades if t.pnl > 0]
    swing_wr     = len(swing_wins) / max(1, len(swing_trades)) * 100
    swing_avg_hold = (sum(t.hold_days for t in swing_trades) / max(1, len(swing_trades)))

    return dict(
        sharpe=sharpe,
        cagr=cagr,
        max_dd=max_dd * 100,
        win_rate=win_rate,
        swing_trades=len(swing_trades),
        swing_win_rate=swing_wr,
        swing_avg_hold=swing_avg_hold,
        total_trades=len(all_trades),
        final_equity=final_equity,
        swing_signal_days=swing_signal_days,
        c007_resolved=c007_resolved,
    )


# ── Baseline simulation ───────────────────────────────────────────────────────

STARTING_CAP = 25_000.0

PROD_FLAGS = dict(
    staged_exits    = bt.PF_STAGED_EXITS,
    atr_stop        = bt.PF_ATR_STOP,
    graduated_trail = bt.PF_GRAD_TRAIL,
    score_sizing    = bt.PF_SCORE_SIZING,
)

print(f"\n=== KAIZEN S-001 Run 5 — BASELINE simulation ===")
print(f"    SWING_BB_PER    = {bt.SWING_BB_PER}")
print(f"    SWING_TIME_STOP = {bt.SWING_TIME_STOP}")
print(f"    SWING_ADX_BREAK = {bt.SWING_ADX_BREAK}")
print(f"    SWING_RSI_BUY   = {bt.SWING_RSI_BUY}")
print(f"    SWING_RSI_SELL  = {bt.SWING_RSI_SELL}")
print(f"    SWING_VOL_FILTER= {bt.SWING_VOL_FILTER}")

r_base = bt._simulate_one(STARTING_CAP, prep, flags=PROD_FLAGS)
base   = compute_kaizen_metrics(r_base, STARTING_CAP)

# ── Results ───────────────────────────────────────────────────────────────────

SEP = "=" * 68

def fmt_cagr(v: float) -> str:
    return f"{v:.2f}%" if np.isfinite(v) else "∞ (overflow)"

print(f"\n{SEP}")
print("  KAIZEN S-001 Run 5 — Fresh Baseline Verification (2026-05-29)")
print(SEP)
print(f"  C-006 status       : FIXED (len(g) confirmed in _append_scenario_detail)")
print(f"  C-007 status       : {'RESOLVED' if c007_resolved else 'STILL PRESENT'}")
print(f"  SWING signal days  : {swing_signal_days:,}  (archived clean: {ARCHIVED_CLEAN_SIGNAL_DAYS:,})")
print()
print(f"  Starting capital   : ${STARTING_CAP:,.0f}")
print(f"  Sharpe (annual)    : {base['sharpe']:.4f}")
print(f"  CAGR               : {fmt_cagr(base['cagr'])}")
print(f"  Max Drawdown       : {base['max_dd']:.1f}%")
print(f"  Win Rate (all)     : {base['win_rate']:.1f}%")
print(f"  SWING Win Rate     : {base['swing_win_rate']:.1f}%")
print(f"  SWING Avg Hold     : {base['swing_avg_hold']:.1f}d")
print(f"  SWING trades       : {base['swing_trades']:,}")
print(f"  Total trades       : {base['total_trades']:,}")
print(f"  Final equity       : ${base['final_equity']:,.2f}")
print()

if c007_resolved:
    print("  STATUS: BASELINE ESTABLISHED — C-006 fixed, C-007 resolved.")
    print("          Metrics above are reliable for future KAIZEN gate checks.")
    print("          S-001 parameter space exhausted — awaiting S-002 or scope expansion.")
else:
    print("  STATUS: BLOCKED — C-007 signal inflation still present.")
    print(f"          Signal days {swing_signal_days:,} >> expected ~{ARCHIVED_CLEAN_SIGNAL_DAYS:,}.")
    print("          Metrics are unreliable for gate checks until C-007 is resolved.")

print(SEP)

# ── Persist result for log entry ──────────────────────────────────────────────
result_path = __file__.replace(".py", "_results.txt")
with open(result_path, "w") as f:
    f.write(f"KAIZEN S-001 Run 5 — Fresh Baseline Verification\n")
    f.write(f"Run date: 2026-05-29\n")
    f.write(f"C-006: FIXED\n")
    f.write(f"C-007: {'RESOLVED' if c007_resolved else 'STILL PRESENT'}\n")
    f.write(f"SWING signal days: {swing_signal_days:,}\n")
    f.write(f"BASELINE: Sharpe={base['sharpe']:.4f}  CAGR={fmt_cagr(base['cagr'])}  "
            f"DD={base['max_dd']:.1f}%  WR={base['win_rate']:.1f}%  "
            f"SWING_WR={base['swing_win_rate']:.1f}%  "
            f"SWING_AVG_HOLD={base['swing_avg_hold']:.1f}d\n")
    f.write(f"STATUS: {'BASELINE_ESTABLISHED' if c007_resolved else 'BLOCKED_C007'}\n")
print(f"\nResults written to {result_path}")
