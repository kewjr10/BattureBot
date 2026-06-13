#!/usr/bin/env python3
"""
kaizen_wheel_w001.py -- KAIZEN W-001: CSP target delta 0.20 vs 0.25 (current) vs 0.30.

Blocker A (C-014) resolved: WHEEL simulation is now live in backtester.py (C-P-077).
This is the FIRST unblocked W-001 run.

Model internals (backtester.py lines 1094-1100):
  strike  = entry × (1 - WHEEL_SIM_DELTA × vol_1mo)
  premium = notional × PREM_BASE × (WHEEL_SIM_DELTA / 0.25) × (DTE / 30)

  Higher delta → lower strike (further OTM) → lower assignment risk
  Higher delta → proportionally more premium (PREM_BASE scales with delta/0.25)
  delta=0.20 → 0.8× premium, 80% of baseline strike distance
  delta=0.30 → 1.2× premium, 120% of baseline strike distance

Full-system run (WHEEL enabled) is the appropriate gate for W-001.
MOON_MAX left at production (1) — not isolated — since WHEEL optimization
operates on top of the full system, not in isolation.

Gate (KAIZEN.md):
  TEST_SHARPE   >= BASELINE_SHARPE   * 1.05
  TEST_DRAWDOWN <= BASELINE_DRAWDOWN
  TEST_CAGR     >= BASELINE_CAGR     * 0.98
  Baseline: WHEEL_SIM_DELTA = 0.25 (production)
"""
from __future__ import annotations
import numpy as np
from collections import defaultdict
from datetime import date
import pandas as pd

import backtester as bt

bt.n = len   # reporter bug workaround

# ── Data load ────────────────────────────────────────────────────────────────
bt.contrarian_monitor.load()
bt.execution_score.load()

print("Downloading forex data...")
forex_loaded, _ = bt.download_forex_data()

print("Loading OHLCV data...")
raw = bt.load_data()

print("Precomputing indicators...")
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

start_ts     = pd.Timestamp(bt.START_DATE)
trading_days = spy_df.index[spy_df.index >= start_ts]

_ORIG_DELTA = bt.WHEEL_SIM_DELTA  # 0.25

# ── Build shared calendars (WHEEL calendar is delta-independent) ─────────────
print("Scanning HOLD signals...")
hold_cal: dict = defaultdict(list)
for sym, df in tradeable.items():
    if sym == "SPY":
        continue
    for ts, sig in bt._scan_hold_signals(sym, df):
        hold_cal[ts].append((sym, sig.score))
hold_cal = dict(hold_cal)

print("Scanning MOONSHOT signals...")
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

print("Building SWING calendar...")
hd_set: dict = defaultdict(set)
for ts, entries in hold_cal.items():
    for sym, _ in entries:
        hd_set[sym].add(ts)
swing_cal = bt._build_swing_calendar(
    tradeable, spy_bull_map, spy_bear_map, hd_set,
    vol_filter=bt.SWING_VOL_FILTER,
    rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL,
)
div_cap_cal = bt._build_div_capture_calendar(
    tradeable, ts_idx, spy_bull_map, div_data, trading_days)

print("Building WHEEL calendar (shared across all delta tests)...")
wheel_cal = bt._build_wheel_calendar(tradeable, ts_idx)
print(f"  WHEEL signal days: {len(wheel_cal):,}")

prep = dict(
    tradeable=tradeable, ts_idx=ts_idx,
    spy_bull_map=spy_bull_map, spy_bear_map=spy_bear_map, spy_death=spy_death,
    hold_cal=hold_cal, moon_cal=moon_cal, swing_cal=swing_cal,
    div_cap_cal=div_cap_cal, div_data=div_data, trading_days=trading_days,
    wheel_cal=wheel_cal,
)

# ── Metrics ──────────────────────────────────────────────────────────────────
def compute_metrics(result: dict, starting_cap: float) -> dict:
    all_trades   = result["all_trades"]
    final_equity = result["final_equity"]
    equity_curve = result["equity_curve"]

    start_dt = date.fromisoformat(bt.START_DATE)
    years    = (date.today() - start_dt).days / 365.25

    wins     = [t for t in all_trades if t.pnl > 0]
    win_rate = len(wins) / max(1, len(all_trades)) * 100

    try:
        cagr = ((final_equity / starting_cap) ** (1.0 / years) - 1) * 100
    except Exception:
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

    wheel_trades = [t for t in all_trades if t.layer == "WHEEL"]
    wheel_wins   = [t for t in wheel_trades if t.pnl > 0]
    wheel_wr     = len(wheel_wins) / max(1, len(wheel_trades)) * 100

    win_exits    = [t for t in wheel_trades if getattr(t, "exit_reason", "") == "WHEEL_WIN"]
    assign_exits = [t for t in wheel_trades if getattr(t, "exit_reason", "") == "WHEEL_ASSIGN"]
    time_exits   = [t for t in wheel_trades if getattr(t, "exit_reason", "") == "WHEEL_TIME"]

    wheel_pnl    = sum(t.pnl for t in wheel_trades)

    return dict(
        sharpe=sharpe, cagr=cagr, max_dd=max_dd * 100, win_rate=win_rate,
        wheel_trades=len(wheel_trades), wheel_wr=wheel_wr,
        wheel_win_exits=len(win_exits), wheel_assign_exits=len(assign_exits),
        wheel_time_exits=len(time_exits), wheel_pnl=wheel_pnl,
        total_trades=len(all_trades), final_equity=final_equity,
    )


# ── Simulation ────────────────────────────────────────────────────────────────
STARTING_CAP = 25_000.0
PROD_FLAGS = dict(
    staged_exits    = bt.PF_STAGED_EXITS,
    atr_stop        = bt.PF_ATR_STOP,
    graduated_trail = bt.PF_GRAD_TRAIL,
    score_sizing    = bt.PF_SCORE_SIZING,
    hold_score_min  = 0.0,
)


def run(delta: float, label: str) -> dict:
    print(f"\n=== W-001 {label} (WHEEL_SIM_DELTA={delta}) ===")
    bt.WHEEL_SIM_DELTA = delta
    r = bt._simulate_one(STARTING_CAP, prep, flags=PROD_FLAGS)
    bt.WHEEL_SIM_DELTA = _ORIG_DELTA
    return compute_metrics(r, STARTING_CAP)


baseline  = run(0.25, "BASELINE (delta=0.25)")
test_020  = run(0.20, "TEST-A (delta=0.20)")
test_030  = run(0.30, "TEST-B (delta=0.30)")


# ── Results ───────────────────────────────────────────────────────────────────
SEP = "=" * 90


def fmt_cagr(v: float) -> str:
    return f"{v:>12.2f}%" if (np.isfinite(v) and abs(v) < 1e6) else f"{v:>12.3e}"


def gate(test: dict, base: dict) -> tuple[bool, bool, bool]:
    s = np.isfinite(test["sharpe"]) and test["sharpe"] >= base["sharpe"] * 1.05
    d = test["max_dd"] <= base["max_dd"]
    c = (not np.isfinite(base["cagr"]) or not np.isfinite(test["cagr"])
         or test["cagr"] >= base["cagr"] * 0.98)
    return s, d, c


print(f"\n{SEP}")
print(f"  W-001 RESULTS — CSP TARGET DELTA COMPARISON")
print(f"  Baseline: WHEEL_SIM_DELTA=0.25 (production)")
print(f"{SEP}")
print(f"  {'Metric':<26} {'BASELINE(0.25)':>15} {'TEST-A(0.20)':>15} {'TEST-B(0.30)':>15}")
print(f"  {'-'*26} {'-'*15} {'-'*15} {'-'*15}")

metrics = [
    ("Sharpe (annual)",    "sharpe",          ".4f",  False),
    ("CAGR",               "cagr",            "cagr", False),
    ("Max Drawdown",       "max_dd",          ".1f%", False),
    ("Win Rate (all)",     "win_rate",        ".1f%", False),
    ("WHEEL WR",           "wheel_wr",        ".1f%", False),
    ("WHEEL trades",       "wheel_trades",    "d",    False),
    ("WHEEL_WIN exits",    "wheel_win_exits", "d",    False),
    ("WHEEL_ASSIGN exits", "wheel_assign_exits","d",  False),
    ("WHEEL_TIME exits",   "wheel_time_exits","d",    False),
    ("WHEEL total P&L",    "wheel_pnl",       "$",    False),
    ("Total trades",       "total_trades",    "d",    False),
]


def fmt(v, fmt_spec):
    if fmt_spec == "cagr":
        return fmt_cagr(v)
    elif fmt_spec == "$":
        return f"${v:>11,.0f}"
    elif fmt_spec.endswith("%"):
        return f"{v:>14.1f}%"
    elif fmt_spec == "d":
        return f"{v:>15,}"
    else:
        return f"{v:>15{fmt_spec}}"


for label, key, fmt_spec, _ in metrics:
    bv = baseline[key]; av = test_020[key]; bv2 = test_030[key]
    print(f"  {label:<26} {fmt(bv, fmt_spec)} {fmt(av, fmt_spec)} {fmt(bv2, fmt_spec)}")

# Gate checks
s20, d20, c20 = gate(test_020, baseline)
s30, d30, c30 = gate(test_030, baseline)
pass_020 = s20 and d20 and c20
pass_030 = s30 and d30 and c30

print(f"\n  GATE CHECK (vs baseline delta=0.25):")
print(f"  {'':26} {'TEST-A(0.20)':>15} {'TEST-B(0.30)':>15}")
print(f"  Sharpe >= base*1.05   : {'PASS' if s20 else 'FAIL':>15} {'PASS' if s30 else 'FAIL':>15}")
print(f"  Drawdown <= base      : {'PASS' if d20 else 'FAIL':>15} {'PASS' if d30 else 'FAIL':>15}")
print(f"  CAGR >= base*0.98     : {'PASS' if c20 else 'FAIL':>15} {'PASS' if c30 else 'FAIL':>15}")
print(f"  STATUS                : {'READY' if pass_020 else 'REJECTED':>15} {'READY' if pass_030 else 'REJECTED':>15}")
print(f"\n  Need Sharpe >= {baseline['sharpe']*1.05:.4f}   CAGR >= {baseline['cagr']*0.98:.2f}%   DD <= {baseline['max_dd']:.1f}%")

print(f"\n{SEP}")
if pass_020 and not pass_030:
    verdict = "READY_FOR_REVIEW: delta=0.20"
elif pass_030 and not pass_020:
    verdict = "READY_FOR_REVIEW: delta=0.30"
elif pass_020 and pass_030:
    # Pick the higher Sharpe
    if test_030["sharpe"] >= test_020["sharpe"]:
        verdict = "READY_FOR_REVIEW: delta=0.30 (higher Sharpe between two passing tests)"
    else:
        verdict = "READY_FOR_REVIEW: delta=0.20 (higher Sharpe between two passing tests)"
else:
    verdict = "REJECTED (neither delta=0.20 nor delta=0.30 passes all gates)"
print(f"  W-001 VERDICT: {verdict}")
print(f"  WHEEL_SIM_DELTA production value: {_ORIG_DELTA} (unchanged)")
print(SEP)
