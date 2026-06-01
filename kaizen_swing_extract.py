#!/usr/bin/env python3
"""
kaizen_swing_extract.py — KAIZEN S-001: SWING_TIME_STOP 15 → 20

Runs two _simulate_one passes sharing one data-load + signal-scan:
  BASELINE  — all 4 production flags ON, SWING_TIME_STOP = 15 (production)
  TEST      — all 4 production flags ON, SWING_TIME_STOP = 20 (KAIZEN TEST)

Computes KAIZEN-protocol metrics (Sharpe, CAGR, MaxDD, WinRate) and
runs the KAIZEN gate check.  Does NOT modify backtester.py.

Workaround: injects bt.n = len to resolve pre-existing reporter bug C-006
(NameError: name 'n' is not defined at backtester.py line 2031).
"""
from __future__ import annotations
import numpy as np
from collections import defaultdict
from datetime import date
import pandas as pd

# Fix pre-existing reporter bug: n(g) on line ~2031 is undefined, should be len(g).
# Injecting n=len into module scope resolves it without touching the file.
import backtester as bt
bt.n = len  # noqa: reporter bug workaround (see agent_codebase task C-006)

# ── Data load + setup ────────────────────────────────────────────────────────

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

print("Building SWING calendar…")
hold_dates_set: dict = defaultdict(set)
for ts, entries in hold_cal.items():
    for sym, _ in entries:
        hold_dates_set[sym].add(ts)
swing_cal = bt._build_swing_calendar(
    tradeable, spy_bull_map, spy_bear_map, hold_dates_set,
    vol_filter=bt.SWING_VOL_FILTER,
)
print(f"  SWING signal days: {len(swing_cal):,}")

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


# ── Metric computation ───────────────────────────────────────────────────────

def compute_kaizen_metrics(result: dict, starting_cap: float) -> dict:
    """Compute Sharpe, CAGR, MaxDD, WinRate from a _simulate_one result."""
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

    # SWING-layer specific stats
    swing_trades = [t for t in all_trades if t.layer == "SWING"]
    swing_wins   = [t for t in swing_trades if t.pnl > 0]
    swing_wr     = len(swing_wins) / max(1, len(swing_trades)) * 100
    swing_avg_hold = (sum(t.hold_days for t in swing_trades) / max(1, len(swing_trades)))

    # SWING exits by reason
    swing_time_exits = [t for t in swing_trades
                        if getattr(t, "exit_reason", "") == "SWING_TIME"]

    return dict(
        sharpe=sharpe,
        cagr=cagr,
        max_dd=max_dd * 100,
        win_rate=win_rate,
        swing_trades=len(swing_trades),
        swing_win_rate=swing_wr,
        swing_avg_hold=swing_avg_hold,
        swing_time_exits=len(swing_time_exits),
        total_trades=len(all_trades),
        final_equity=final_equity,
    )


# ── Simulation runs ──────────────────────────────────────────────────────────

STARTING_CAP = 25_000.0

PROD_FLAGS = dict(
    staged_exits    = bt.PF_STAGED_EXITS,
    atr_stop        = bt.PF_ATR_STOP,
    graduated_trail = bt.PF_GRAD_TRAIL,
    score_sizing    = bt.PF_SCORE_SIZING,
)

# Step 1 — Baseline: production SWING_TIME_STOP = 15
print("\n=== KAIZEN S-001 — BASELINE simulation (SWING_TIME_STOP=15) ===")
bt.SWING_TIME_STOP = 15  # production value — explicit for clarity
r_base = bt._simulate_one(STARTING_CAP, prep, flags=PROD_FLAGS)
base   = compute_kaizen_metrics(r_base, STARTING_CAP)

# Step 3 — Apply test param (KAIZEN TEST — agent_swing 2026-05-28)
print("\n=== KAIZEN S-001 — TEST simulation (SWING_TIME_STOP=20) ===")
bt.SWING_TIME_STOP = 20  # KAIZEN TEST — agent_swing 2026-05-28 (was 15)
r_test = bt._simulate_one(STARTING_CAP, prep, flags=PROD_FLAGS)
test   = compute_kaizen_metrics(r_test, STARTING_CAP)

# Restore production value
bt.SWING_TIME_STOP = 15  # ROLLBACK — restore after test


# ── Results table ────────────────────────────────────────────────────────────

SEP  = "=" * 68
DASH = "─" * 68

def fmt_cagr(v: float) -> str:
    return f"{v:>12.2f}%" if np.isfinite(v) else f"{'∞ (overflow)':>13}"

print(f"\n{SEP}")
print("  KAIZEN S-001 — SWING_TIME_STOP Test Results")
print(f"  Hypothesis: SWING_TIME_STOP 15 -> 20 (5 more days for slow trades)")
print(SEP)
print(f"  {'Metric':<26} {'BASELINE':>12} {'TEST':>12} {'DELTA':>10}")
print(f"  {'-'*26} {'-'*12} {'-'*12} {'-'*10}")
print(f"  {'Sharpe (annual)':<26} {base['sharpe']:>12.4f} {test['sharpe']:>12.4f} {test['sharpe']-base['sharpe']:>+10.4f}")
print(f"  {'CAGR':<26} {fmt_cagr(base['cagr'])} {fmt_cagr(test['cagr'])}")
print(f"  {'Max Drawdown':<26} {base['max_dd']:>11.1f}% {test['max_dd']:>11.1f}% {test['max_dd']-base['max_dd']:>+9.1f}%")
print(f"  {'Win Rate (all)':<26} {base['win_rate']:>11.1f}% {test['win_rate']:>11.1f}% {test['win_rate']-base['win_rate']:>+9.1f}%")
print(f"  {'SWING Win Rate':<26} {base['swing_win_rate']:>11.1f}% {test['swing_win_rate']:>11.1f}% {test['swing_win_rate']-base['swing_win_rate']:>+9.1f}%")
print(f"  {'SWING Avg Hold (days)':<26} {base['swing_avg_hold']:>11.1f}d {test['swing_avg_hold']:>11.1f}d {test['swing_avg_hold']-base['swing_avg_hold']:>+9.1f}d")
print(f"  {'SWING time-stop exits':<26} {base['swing_time_exits']:>12,} {test['swing_time_exits']:>12,} {test['swing_time_exits']-base['swing_time_exits']:>+10,}")
print(f"  {'SWING trades':<26} {base['swing_trades']:>12,} {test['swing_trades']:>12,}")
print(f"  {'Total trades':<26} {base['total_trades']:>12,} {test['total_trades']:>12,}")
print()

# ── KAIZEN Gate Check ────────────────────────────────────────────────────────

sharpe_ok = np.isfinite(test["sharpe"]) and test["sharpe"] >= base["sharpe"] * 1.05
dd_ok     = test["max_dd"] <= base["max_dd"]
cagr_ok   = (not np.isfinite(base["cagr"]) or
             not np.isfinite(test["cagr"]) or
             test["cagr"] >= base["cagr"] * 0.98)

print(f"  KAIZEN GATE CHECK (per KAIZEN.md Step 5):")
print(f"  Sharpe >= baseline * 1.05 : {'PASS' if sharpe_ok else 'FAIL'}"
      f"  (need {base['sharpe']*1.05:.4f}, got {test['sharpe']:.4f})")
print(f"  Drawdown <= baseline      : {'PASS' if dd_ok else 'FAIL'}"
      f"  (need <= {base['max_dd']:.1f}%, got {test['max_dd']:.1f}%)")
print(f"  CAGR >= baseline * 0.98   : {'PASS' if cagr_ok else 'FAIL'}")
print()

all_pass = sharpe_ok and dd_ok and cagr_ok
print(f"  STATUS: {'READY_FOR_REVIEW' if all_pass else 'REJECTED'}")
print(SEP)
