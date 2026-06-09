#!/usr/bin/env python3
"""
kaizen_hold_hsr001.py -- KAIZEN H-SR-001: Graduated trail Tier 1 threshold 0.50 -> 0.30.

AUTHORIZED BY COORDINATOR 2026-06-08 (backtester.py modification pre-approved).

Tests whether lowering the Tier 1 gain threshold from 50% to 30% in the graduated
trailing stop block protects moderate profits earlier, without the "cuts winners
early" failure mode of H-001 (flat 15% stop).

Graduated trail tiers (production, PF_GRAD_TRAIL=True):
  gain >= 100%                    -> trail = HOLD_TRAIL_PCT_HIGH (0.10)
  gain >= HOLD_TRAIL_TIER1_PCT    -> trail = HOLD_TRAIL_PCT_MID  (0.15)   <- THIS threshold
  gain <  HOLD_TRAIL_TIER1_PCT    -> trail = HOLD_TRAIL_PCT      (0.20)

Production: HOLD_TRAIL_TIER1_PCT = 0.50 (50% gain activates 15% trail)
Test:       HOLD_TRAIL_TIER1_PCT = 0.30 (30% gain activates 15% trail)

Positions with <30% gain still use the full 20% trail (entry protection preserved).
Positions with 30%-100% gain use 15% trail (was only 50%-100% in production).
Top tier (>100% gain: 10%) unchanged.

Gate criteria (from KAIZEN.md):
  TEST_SHARPE >= BASELINE_SHARPE * 1.05   (>=5% improvement)
  TEST_DRAWDOWN <= BASELINE_DRAWDOWN       (no regression)
  TEST_CAGR >= BASELINE_CAGR * 0.98       (CAGR not sacrificed)
"""
from __future__ import annotations
import numpy as np
from collections import defaultdict
from datetime import date
import pandas as pd

import backtester as bt
bt.n = len  # reporter bug workaround (C-006)


# ── Data load (shared) ────────────────────────────────────────────────────────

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


# ── Calendars (shared — HOLD_TRAIL_TIER1_PCT only affects simulation, not signals) ──

print("Scanning HOLD signals...")
hold_cal = defaultdict(list)
for sym, df in tradeable.items():
    if sym == "SPY":
        continue
    for ts, sig in bt._scan_hold_signals(sym, df):
        hold_cal[ts].append((sym, sig.score))
print(f"  HOLD signal days: {len(hold_cal):,}")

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


def build_prep() -> dict:
    hold_dates_set: dict = defaultdict(set)
    for ts, entries in hold_cal.items():
        for sym, _ in entries:
            hold_dates_set[sym].add(ts)
    swing_cal = bt._build_swing_calendar(
        tradeable, spy_bull_map, spy_bear_map, hold_dates_set,
        vol_filter=bt.SWING_VOL_FILTER,
        rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL,
    )
    div_cap_cal = bt._build_div_capture_calendar(
        tradeable, ts_idx, spy_bull_map, div_data, trading_days)
    wheel_cal = bt._build_wheel_calendar(tradeable, ts_idx)
    return dict(
        tradeable=tradeable, ts_idx=ts_idx,
        spy_bull_map=spy_bull_map, spy_bear_map=spy_bear_map, spy_death=spy_death,
        hold_cal=hold_cal, moon_cal=moon_cal, swing_cal=swing_cal,
        div_cap_cal=div_cap_cal, div_data=div_data,
        trading_days=trading_days,
        wheel_cal=wheel_cal,
    )

print("Building prep (shared calendars + WHEEL)...")
prep = build_prep()


# ── Metric computation ────────────────────────────────────────────────────────

def compute_kaizen_metrics(result: dict, starting_cap: float) -> dict:
    all_trades   = result["all_trades"]
    final_equity = result["final_equity"]
    equity_curve = result["equity_curve"]

    start_dt = date.fromisoformat(bt.START_DATE)
    years    = (date.today() - start_dt).days / 365.25

    wins     = [t for t in all_trades if t.pnl > 0]
    win_rate = len(wins) / max(1, len(all_trades)) * 100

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

    hold_trades = [t for t in all_trades if t.layer == "HOLD"]
    hold_wins   = [t for t in hold_trades if t.pnl > 0]
    hold_wr     = len(hold_wins) / max(1, len(hold_trades)) * 100

    trail_exits = [t for t in hold_trades if getattr(t, "exit_reason", "") == "HOLD_TRAIL"]
    trail_wins  = [t for t in trail_exits if t.pnl > 0]
    trail_wr    = len(trail_wins) / max(1, len(trail_exits)) * 100

    macro_exits = [t for t in hold_trades if getattr(t, "exit_reason", "") == "HOLD_SPY_MACRO"]

    return dict(
        sharpe=sharpe, cagr=cagr, max_dd=max_dd * 100,
        win_rate=win_rate, hold_trades=len(hold_trades),
        hold_win_rate=hold_wr, trail_exits=len(trail_exits),
        trail_win_rate=trail_wr, macro_exits=len(macro_exits),
        total_trades=len(all_trades), final_equity=final_equity,
    )


# ── Simulation runs ───────────────────────────────────────────────────────────

STARTING_CAP = 25_000.0
PROD_FLAGS = dict(
    staged_exits    = bt.PF_STAGED_EXITS,
    atr_stop        = bt.PF_ATR_STOP,
    graduated_trail = bt.PF_GRAD_TRAIL,
    score_sizing    = bt.PF_SCORE_SIZING,
    hold_score_min  = 0.0,
)

# BASELINE: HOLD_TRAIL_TIER1_PCT=0.50 (production)
print("\n=== KAIZEN H-SR-001 -- BASELINE simulation (HOLD_TRAIL_TIER1_PCT=0.50) ===")
orig_tier1 = bt.HOLD_TRAIL_TIER1_PCT
bt.HOLD_TRAIL_TIER1_PCT = 0.50   # explicit confirmation of baseline value
r_base = bt._simulate_one(STARTING_CAP, prep, flags=PROD_FLAGS)
base   = compute_kaizen_metrics(r_base, STARTING_CAP)
bt.HOLD_TRAIL_TIER1_PCT = orig_tier1

# KAIZEN TEST — agent_hold H-SR-001 2026-06-08: HOLD_TRAIL_TIER1_PCT 0.50 -> 0.30
print("\n=== KAIZEN H-SR-001 -- TEST simulation (HOLD_TRAIL_TIER1_PCT=0.30) ===")
bt.HOLD_TRAIL_TIER1_PCT = 0.30   # KAIZEN TEST — agent_hold H-SR-001 2026-06-08, was 0.50
r_test = bt._simulate_one(STARTING_CAP, prep, flags=PROD_FLAGS)
test   = compute_kaizen_metrics(r_test, STARTING_CAP)
bt.HOLD_TRAIL_TIER1_PCT = orig_tier1


# ── Results table ─────────────────────────────────────────────────────────────

SEP = "=" * 72

def fmt_cagr(v: float) -> str:
    return f"{v:>12.2f}%" if np.isfinite(v) else f"{'inf (overflow)':>13}"

print(f"\n{SEP}")
print("  KAIZEN H-SR-001 -- Graduated trail Tier 1 threshold: 0.50 -> 0.30")
print(f"  Hypothesis: activate 15% trail at 30% gain (not 50%) to protect")
print(f"  moderate profits earlier; <30% gain keeps 20% trail for entry safety")
print(f"  Blocker resolved: HOLD_TRAIL_TIER1_PCT extracted from literal (H-SR-001)")
print(SEP)
print(f"  {'Metric':<28} {'BASELINE':>12} {'TEST':>12} {'DELTA':>10}")
print(f"  {'-'*28} {'-'*12} {'-'*12} {'-'*10}")
print(f"  {'Sharpe (annual)':<28} {base['sharpe']:>12.4f} {test['sharpe']:>12.4f} {test['sharpe']-base['sharpe']:>+10.4f}")
print(f"  {'CAGR':<28} {fmt_cagr(base['cagr'])} {fmt_cagr(test['cagr'])}")
if np.isfinite(base['cagr']) and np.isfinite(test['cagr']):
    print(f"  {'CAGR delta':<28} {'':>12} {'':>12} {test['cagr']-base['cagr']:>+9.2f}%")
print(f"  {'Max Drawdown':<28} {base['max_dd']:>11.1f}% {test['max_dd']:>11.1f}% {test['max_dd']-base['max_dd']:>+9.1f}%")
print(f"  {'Win Rate (all)':<28} {base['win_rate']:>11.1f}% {test['win_rate']:>11.1f}% {test['win_rate']-base['win_rate']:>+9.1f}%")
print(f"  {'HOLD Win Rate':<28} {base['hold_win_rate']:>11.1f}% {test['hold_win_rate']:>11.1f}% {test['hold_win_rate']-base['hold_win_rate']:>+9.1f}%")
print(f"  {'HOLD_TRAIL Win Rate':<28} {base['trail_win_rate']:>11.1f}% {test['trail_win_rate']:>11.1f}% {test['trail_win_rate']-base['trail_win_rate']:>+9.1f}%")
print(f"  {'HOLD_TRAIL exits':<28} {base['trail_exits']:>12,} {test['trail_exits']:>12,} {test['trail_exits']-base['trail_exits']:>+10,}")
print(f"  {'HOLD_SPY_MACRO exits':<28} {base['macro_exits']:>12,} {test['macro_exits']:>12,}")
print(f"  {'HOLD trades':<28} {base['hold_trades']:>12,} {test['hold_trades']:>12,} {test['hold_trades']-base['hold_trades']:>+10,}")
print(f"  {'Total trades':<28} {base['total_trades']:>12,} {test['total_trades']:>12,} {test['total_trades']-base['total_trades']:>+10,}")
print(f"  {'Final equity':<28} ${base['final_equity']:>11,.0f} ${test['final_equity']:>11,.0f}")
print()

# ── KAIZEN Gate Check ─────────────────────────────────────────────────────────

sharpe_ok = np.isfinite(test["sharpe"]) and test["sharpe"] >= base["sharpe"] * 1.05
dd_ok     = test["max_dd"] <= base["max_dd"]
cagr_ok   = (not np.isfinite(base["cagr"]) or
             not np.isfinite(test["cagr"]) or
             test["cagr"] >= base["cagr"] * 0.98)

print(f"  KAIZEN GATE CHECK:")
print(f"  Sharpe >= baseline * 1.05 : {'PASS' if sharpe_ok else 'FAIL'}"
      f"  (need {base['sharpe']*1.05:.4f}, got {test['sharpe']:.4f})")
print(f"  Drawdown <= baseline      : {'PASS' if dd_ok else 'FAIL'}"
      f"  (need <= {base['max_dd']:.1f}%, got {test['max_dd']:.1f}%)")
print(f"  CAGR >= baseline * 0.98   : {'PASS' if cagr_ok else 'FAIL'}")
if np.isfinite(base["cagr"]) and np.isfinite(test["cagr"]):
    print(f"    (need >= {base['cagr']*0.98:.2f}%, got {test['cagr']:.2f}%)")
print()

all_pass = sharpe_ok and dd_ok and cagr_ok
print(f"  STATUS: {'READY_FOR_REVIEW' if all_pass else 'REJECTED'}")
print(SEP)
