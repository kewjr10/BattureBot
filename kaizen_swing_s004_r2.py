#!/usr/bin/env python3
"""
kaizen_swing_s004_r2.py — KAIZEN S-004 Run 2: SWING_MIN_SCORE 7.5 → 8.0

Hypothesis: Raising the minimum conf_score entry gate from 7.5 to 8.0 will
filter out marginal SWING entries in the 7.5–7.99 tier (currently allocated
1.5% risk each). These entries score in the second-lowest bucket — high
enough to pass the gate but low enough that their edge may be thin. Removing
them should reduce noise trades, improve Sharpe from a cleaner trade set, and
potentially lower drawdown. CAGR impact is uncertain (fewer trades vs. higher
quality — may cancel out).

Notes:
- SWING_MIN_SCORE is module global used in _simulate_one (line 983 approx).
  Patching bt.SWING_MIN_SCORE before _simulate_one call is sufficient.
  No recompute of indicators or swing_cal required.
- Score tiers (score_sizing=True):
    conf_score >= 8.5 → 2.5% risk
    conf_score >= 8.0 → 2.0% risk
    conf_score >= 7.5 → 1.5% risk   ← TEST blocks this tier and below
    conf_score <  7.5 → 1.0% risk   ← already blocked by BASELINE gate
- Deployed by C-P-044 / C-021 on 2026-06-01. Previous baseline (Sharpe=0.2008)
  was from a run WITHOUT a min_score gate. This session establishes a fresh
  baseline with SWING_MIN_SCORE=7.5 to account for any entries in the sub-7.5
  bucket now being filtered.
"""
from __future__ import annotations
import numpy as np
from collections import defaultdict
from datetime import date
import pandas as pd

import backtester as bt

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

hold_dates_set: dict = defaultdict(set)
for ts, entries in hold_cal.items():
    for sym, _ in entries:
        hold_dates_set[sym].add(ts)

start_ts     = pd.Timestamp(bt.START_DATE)
trading_days = spy_df.index[spy_df.index >= start_ts]
div_cap_cal  = bt._build_div_capture_calendar(
    tradeable, ts_idx, spy_bull_map, div_data, trading_days)

# Build swing calendar — SHARED for baseline and test.
# SWING_MIN_SCORE only affects _simulate_one entry gate, not signal building.
print("Building SWING calendar (production params)…")
bt.SWING_ADX_BREAK = 25.0   # production value — explicit
bt.SWING_RSI_BUY   = 45     # production value — explicit
bt.SWING_RSI_SELL  = 55     # production value — explicit
swing_cal = bt._build_swing_calendar(
    tradeable, spy_bull_map, spy_bear_map, hold_dates_set,
    vol_filter=bt.SWING_VOL_FILTER,
    rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL,
)
print(f"  SWING signal days: {len(swing_cal):,}")

# Count entries by score tier to understand the test impact
tier_below_75 = tier_75_80 = tier_80_85 = tier_85_plus = 0
for ts, entries in swing_cal.items():
    for sym, direction, lb_entry, ub_entry, conf_score in entries:
        if conf_score < 7.5:
            tier_below_75 += 1
        elif conf_score < 8.0:
            tier_75_80 += 1
        elif conf_score < 8.5:
            tier_80_85 += 1
        else:
            tier_85_plus += 1
total_entries = tier_below_75 + tier_75_80 + tier_80_85 + tier_85_plus
print(f"  Score tier distribution across {total_entries:,} swing signal entries:")
print(f"    <7.5  (blocked by BASELINE gate): {tier_below_75:,} ({tier_below_75/max(1,total_entries)*100:.1f}%)")
print(f"    7.5–8.0 (blocked by TEST gate):   {tier_75_80:,} ({tier_75_80/max(1,total_entries)*100:.1f}%)")
print(f"    8.0–8.5:                          {tier_80_85:,} ({tier_80_85/max(1,total_entries)*100:.1f}%)")
print(f"    >=8.5:                            {tier_85_plus:,} ({tier_85_plus/max(1,total_entries)*100:.1f}%)")

prep = dict(
    tradeable=tradeable, ts_idx=ts_idx,
    spy_bull_map=spy_bull_map, spy_bear_map=spy_bear_map, spy_death=spy_death,
    hold_cal=hold_cal, moon_cal=moon_cal, swing_cal=swing_cal,
    div_cap_cal=div_cap_cal, div_data=div_data,
    trading_days=trading_days,
)


# ── Metric computation ───────────────────────────────────────────────────────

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

    swing_trades   = [t for t in all_trades if t.layer == "SWING"]
    swing_wins     = [t for t in swing_trades if t.pnl > 0]
    swing_wr       = len(swing_wins) / max(1, len(swing_trades)) * 100
    swing_avg_hold = sum(t.hold_days for t in swing_trades) / max(1, len(swing_trades))
    swing_score_exits = [t for t in swing_trades
                         if getattr(t, "exit_reason", "") == "SWING_TIME"]

    # Score tier breakdown of actual trades taken
    tier_75_80_trades  = [t for t in swing_trades if 7.5 <= getattr(t, "score", 0) < 8.0]
    tier_80_plus_trades = [t for t in swing_trades if getattr(t, "score", 0) >= 8.0]

    return dict(
        sharpe=sharpe,
        cagr=cagr,
        max_dd=max_dd * 100,
        win_rate=win_rate,
        swing_trades=len(swing_trades),
        swing_win_rate=swing_wr,
        swing_avg_hold=swing_avg_hold,
        swing_time_exits=len(swing_score_exits),
        total_trades=len(all_trades),
        final_equity=final_equity,
        tier_75_80_trades=len(tier_75_80_trades),
        tier_80_plus_trades=len(tier_80_plus_trades),
    )


# ── Run simulations ───────────────────────────────────────────────────────────

STARTING_CAP = 25_000.0
PROD_FLAGS = dict(
    staged_exits    = bt.PF_STAGED_EXITS,
    atr_stop        = bt.PF_ATR_STOP,
    graduated_trail = bt.PF_GRAD_TRAIL,
    score_sizing    = bt.PF_SCORE_SIZING,
)

# Step 1 — Baseline: SWING_MIN_SCORE = 7.5 (C-P-044 production value)
print("\n=== KAIZEN S-004 Run 2 — BASELINE (SWING_MIN_SCORE=7.5) ===")
bt.SWING_MIN_SCORE = 7.5  # production value — explicit
r_base = bt._simulate_one(STARTING_CAP, prep, flags=PROD_FLAGS)
base   = compute_kaizen_metrics(r_base, STARTING_CAP)
print(f"  Sharpe={base['sharpe']:.4f}  CAGR={base['cagr']:.2f}%  DD={base['max_dd']:.1f}%  WR={base['win_rate']:.1f}%")
print(f"  SWING trades={base['swing_trades']:,}  avg hold={base['swing_avg_hold']:.1f}d")
print(f"  SWING trades in 7.5-8.0 tier: {base['tier_75_80_trades']:,}")
print(f"  SWING trades in >=8.0 tier:   {base['tier_80_plus_trades']:,}")

# Step 3 — Test: SWING_MIN_SCORE = 8.0 (KAIZEN TEST — agent_swing S-004 Run 2)
SWING_MIN_SCORE_TEST = 8.0  # was 7.5
print(f"\n=== KAIZEN S-004 Run 2 — TEST (SWING_MIN_SCORE={SWING_MIN_SCORE_TEST}) ===")
bt.SWING_MIN_SCORE = SWING_MIN_SCORE_TEST
r_test = bt._simulate_one(STARTING_CAP, prep, flags=PROD_FLAGS)
test   = compute_kaizen_metrics(r_test, STARTING_CAP)
print(f"  Sharpe={test['sharpe']:.4f}  CAGR={test['cagr']:.2f}%  DD={test['max_dd']:.1f}%  WR={test['win_rate']:.1f}%")
print(f"  SWING trades={test['swing_trades']:,}  avg hold={test['swing_avg_hold']:.1f}d")
print(f"  SWING trades in 7.5-8.0 tier: {test['tier_75_80_trades']:,}  (should be 0)")
print(f"  SWING trades in >=8.0 tier:   {test['tier_80_plus_trades']:,}")

# ROLLBACK — restore production value
bt.SWING_MIN_SCORE = 7.5


# ── Results table ────────────────────────────────────────────────────────────

SEP = "=" * 68

def fmt_cagr(v: float) -> str:
    return f"{v:>12.2f}%" if np.isfinite(v) else f"{'inf (overflow)':>14}"

print(f"\n{SEP}")
print("  KAIZEN S-004 Run 2 — SWING_MIN_SCORE Test Results")
print(f"  Hypothesis: SWING_MIN_SCORE 7.5 -> 8.0 (filter 7.5-8.0 tier entries)")
print(SEP)
print(f"  {'Metric':<26} {'BASELINE':>12} {'TEST':>12} {'DELTA':>10}")
print(f"  {'-'*26} {'-'*12} {'-'*12} {'-'*10}")
print(f"  {'Sharpe (annual)':<26} {base['sharpe']:>12.4f} {test['sharpe']:>12.4f} {test['sharpe']-base['sharpe']:>+10.4f}")
print(f"  {'CAGR':<26} {fmt_cagr(base['cagr'])} {fmt_cagr(test['cagr'])}")
print(f"  {'Max Drawdown':<26} {base['max_dd']:>11.1f}% {test['max_dd']:>11.1f}% {test['max_dd']-base['max_dd']:>+9.1f}%")
print(f"  {'Win Rate (all)':<26} {base['win_rate']:>11.1f}% {test['win_rate']:>11.1f}% {test['win_rate']-base['win_rate']:>+9.1f}%")
print(f"  {'SWING Win Rate':<26} {base['swing_win_rate']:>11.1f}% {test['swing_win_rate']:>11.1f}% {test['swing_win_rate']-base['swing_win_rate']:>+9.1f}%")
print(f"  {'SWING Avg Hold (days)':<26} {base['swing_avg_hold']:>11.1f}d {test['swing_avg_hold']:>11.1f}d {test['swing_avg_hold']-base['swing_avg_hold']:>+9.1f}d")
print(f"  {'SWING trades':<26} {base['swing_trades']:>12,} {test['swing_trades']:>12,} {test['swing_trades']-base['swing_trades']:>+10,}")
print(f"  {'SWING 7.5-8.0 trades':<26} {base['tier_75_80_trades']:>12,} {test['tier_75_80_trades']:>12,} {test['tier_75_80_trades']-base['tier_75_80_trades']:>+10,}")
print(f"  {'Total trades':<26} {base['total_trades']:>12,} {test['total_trades']:>12,} {test['total_trades']-base['total_trades']:>+10,}")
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
print(f"  CAGR >= baseline * 0.98   : {'PASS' if cagr_ok else 'FAIL'}"
      f"  (need >= {base['cagr']*0.98:.2f}%, got {fmt_cagr(test['cagr']).strip()})")
print()

all_pass = sharpe_ok and dd_ok and cagr_ok
print(f"  STATUS: {'READY_FOR_REVIEW' if all_pass else 'REJECTED'}")
print(SEP)

# Write results to file
results_path = "kaizen_swing_s004_r2_results.txt"
with open(results_path, "w") as f:
    f.write(f"KAIZEN S-004 Run 2 — SWING_MIN_SCORE 7.5 -> 8.0\n")
    f.write(f"Run date: {date.today()}\n")
    f.write(f"SWING signal days: {len(swing_cal):,}\n")
    f.write(f"Score tier distribution: <7.5={tier_below_75:,}  7.5-8.0={tier_75_80:,}  "
            f"8.0-8.5={tier_80_85:,}  >=8.5={tier_85_plus:,}\n")
    f.write(f"BASELINE (SWING_MIN_SCORE=7.5): "
            f"Sharpe={base['sharpe']:.4f}  CAGR={fmt_cagr(base['cagr']).strip()}  "
            f"DD={base['max_dd']:.1f}%  WR={base['win_rate']:.1f}%  "
            f"SWING_WR={base['swing_win_rate']:.1f}%  SWING_TRADES={base['swing_trades']:,}  "
            f"TIER_75_80={base['tier_75_80_trades']:,}  AVG_HOLD={base['swing_avg_hold']:.1f}d\n")
    f.write(f"TEST (SWING_MIN_SCORE=8.0):     "
            f"Sharpe={test['sharpe']:.4f}  CAGR={fmt_cagr(test['cagr']).strip()}  "
            f"DD={test['max_dd']:.1f}%  WR={test['win_rate']:.1f}%  "
            f"SWING_WR={test['swing_win_rate']:.1f}%  SWING_TRADES={test['swing_trades']:,}  "
            f"TIER_75_80={test['tier_75_80_trades']:,}  AVG_HOLD={test['swing_avg_hold']:.1f}d\n")
    f.write(f"GATE: Sharpe={'PASS' if sharpe_ok else 'FAIL'} / "
            f"DD={'PASS' if dd_ok else 'FAIL'} / "
            f"CAGR={'PASS' if cagr_ok else 'FAIL'}\n")
    f.write(f"STATUS: {'READY_FOR_REVIEW' if all_pass else 'REJECTED'}\n")
print(f"\nResults written to {results_path}")
