#!/usr/bin/env python3
"""
kaizen_swing_s003_r1.py — KAIZEN S-003 Run 1: SWING_BAND_STOP 0.02 → 0.01

Hypothesis: SWING_BAND_STOP is the fallback stop-loss width used when ATR14 is
unavailable (atr14_entry == 0) OR when PF_ATR_STOP is False. In production
PF_ATR_STOP=True, so the band stop fires only for edge-case entries where ATR14=0
(new listings, early-history symbols, data gaps). Tightening from 2% to 1% below
the lower BB band cuts losses faster on these lower-quality/lower-data entries,
while leaving the vast majority of trades (which use ATR stop) unchanged.

Expected: DD flat or marginally reduced. Sharpe and CAGR flat or slightly improved.
Risk: if many trades use the band stop, a tighter stop may cause early exits on
volatile-but-recovering entries, reducing CAGR slightly.

Context (backtester.py lines 1009-1014):
    if atr14_entry > 0:
        stop = entry - 1.5 * atr14_entry  (ATR stop — primary path)
    else:
        stop = lb_entry * (1 - SWING_BAND_STOP)   ← this is what we're testing
    # also fires on else branch (atr_stop=False) at lines 1013-1014

Gate criteria (from S-002/S-003 confirmed baseline ~0.2008):
  Sharpe >= baseline * 1.05
  CAGR   >= baseline * 0.98
  DD     <= baseline
"""
from __future__ import annotations
import numpy as np
from collections import defaultdict
from datetime import date
import pandas as pd

import backtester as bt

# ── Smoke test (Step 6 — run first per KAIZEN.md) ────────────────────────────

from swing_trading_bot_v2 import SwingTradingBot
_b = SwingTradingBot('_SMOKE_', '_SMOKE_', '_SMOKE_')
_layers = {
    'moonshot': hasattr(_b, 'moonshot'),
    'wheel':    hasattr(_b, 'wheel'),
    'forex':    hasattr(_b, 'forex'),
    'futures':  hasattr(_b, 'futures'),
}
print('SMOKE TEST:', _layers)
assert all(_layers.values()), 'Layer missing — abort'
print('ALL SMOKE TESTS PASSED')
del _b, _layers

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

# ── Swing calendar — shared for both runs (SWING_BAND_STOP does not affect signals) ──

print("Scanning SWING signals (shared calendar — SWING_BAND_STOP is stop-only, not signal)…")
# Use production values for signal calendar
bt.SWING_RSI_BUY   = 45    # production
bt.SWING_ADX_BREAK = 25.0  # production
bt.SWING_TIME_STOP = 15    # production
swing_cal = bt._build_swing_calendar(
    tradeable, spy_bull_map, spy_bear_map, hold_dates_set,
    vol_filter=bt.SWING_VOL_FILTER,
    rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL,
)
print(f"  SWING signal days: {len(swing_cal):,}")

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

    swing_trades     = [t for t in all_trades if t.layer == "SWING"]
    swing_wins       = [t for t in swing_trades if t.pnl > 0]
    swing_wr         = len(swing_wins) / max(1, len(swing_trades)) * 100
    swing_avg_hold   = sum(t.hold_days for t in swing_trades) / max(1, len(swing_trades))
    swing_time_exits = [t for t in swing_trades
                        if getattr(t, "exit_reason", "") == "SWING_TIME"]
    swing_stop_exits = [t for t in swing_trades
                        if getattr(t, "exit_reason", "") in ("STOP", "SWING_STOP")]

    return dict(
        sharpe=sharpe,
        cagr=cagr,
        max_dd=max_dd * 100,
        win_rate=win_rate,
        swing_trades=len(swing_trades),
        swing_win_rate=swing_wr,
        swing_avg_hold=swing_avg_hold,
        swing_time_exits=len(swing_time_exits),
        swing_stop_exits=len(swing_stop_exits),
        total_trades=len(all_trades),
        final_equity=final_equity,
    )


STARTING_CAP = 25_000.0
PROD_FLAGS = dict(
    staged_exits    = bt.PF_STAGED_EXITS,
    atr_stop        = bt.PF_ATR_STOP,
    graduated_trail = bt.PF_GRAD_TRAIL,
    score_sizing    = bt.PF_SCORE_SIZING,
)

# ── Step 1 — Baseline: SWING_BAND_STOP = 0.02 (production) ──────────────────

print("\n=== KAIZEN S-003 Run 1 — BASELINE (SWING_BAND_STOP=0.02) ===")
bt.SWING_BAND_STOP = 0.02   # production value — explicit
r_base = bt._simulate_one(STARTING_CAP, prep, flags=PROD_FLAGS)
base   = compute_kaizen_metrics(r_base, STARTING_CAP)

# ── Step 3 — Test: SWING_BAND_STOP = 0.01 (KAIZEN TEST — agent_swing S-003 Run 1) ──

# KAIZEN TEST — agent_swing 2026-05-31
SWING_BAND_STOP_TEST = 0.01  # was 0.02

print(f"\n=== KAIZEN S-003 Run 1 — TEST (SWING_BAND_STOP={SWING_BAND_STOP_TEST}) ===")
bt.SWING_BAND_STOP = SWING_BAND_STOP_TEST
r_test = bt._simulate_one(STARTING_CAP, prep, flags=PROD_FLAGS)
test   = compute_kaizen_metrics(r_test, STARTING_CAP)

# ROLLBACK — restore production value
bt.SWING_BAND_STOP = 0.02
print("  SWING_BAND_STOP restored to 0.02 (production)")


# ── Results table ────────────────────────────────────────────────────────────

SEP = "=" * 72

def fmt_cagr(v: float) -> str:
    return f"{v:>12.2f}%" if np.isfinite(v) else f"{'inf (overflow)':>14}"

print(f"\n{SEP}")
print("  KAIZEN S-003 Run 1 — SWING_BAND_STOP Test Results")
print(f"  Hypothesis: SWING_BAND_STOP 0.02 -> 0.01 (tighter fallback stop)")
print(SEP)
print(f"  {'Metric':<28} {'BASELINE':>12} {'TEST':>12} {'DELTA':>10}")
print(f"  {'-'*28} {'-'*12} {'-'*12} {'-'*10}")
print(f"  {'Sharpe (annual)':<28} {base['sharpe']:>12.4f} {test['sharpe']:>12.4f} {test['sharpe']-base['sharpe']:>+10.4f}")
print(f"  {'CAGR':<28} {fmt_cagr(base['cagr'])} {fmt_cagr(test['cagr'])}")
print(f"  {'Max Drawdown':<28} {base['max_dd']:>11.1f}% {test['max_dd']:>11.1f}% {test['max_dd']-base['max_dd']:>+9.1f}%")
print(f"  {'Win Rate (all)':<28} {base['win_rate']:>11.1f}% {test['win_rate']:>11.1f}% {test['win_rate']-base['win_rate']:>+9.1f}%")
print(f"  {'SWING Win Rate':<28} {base['swing_win_rate']:>11.1f}% {test['swing_win_rate']:>11.1f}% {test['swing_win_rate']-base['swing_win_rate']:>+9.1f}%")
print(f"  {'SWING Avg Hold (days)':<28} {base['swing_avg_hold']:>11.1f}d {test['swing_avg_hold']:>11.1f}d {test['swing_avg_hold']-base['swing_avg_hold']:>+9.1f}d")
print(f"  {'SWING time-stop exits':<28} {base['swing_time_exits']:>12,} {test['swing_time_exits']:>12,} {test['swing_time_exits']-base['swing_time_exits']:>+10,}")
print(f"  {'SWING stop-loss exits':<28} {base['swing_stop_exits']:>12,} {test['swing_stop_exits']:>12,} {test['swing_stop_exits']-base['swing_stop_exits']:>+10,}")
print(f"  {'SWING trades':<28} {base['swing_trades']:>12,} {test['swing_trades']:>12,}")
print(f"  {'Total trades':<28} {base['total_trades']:>12,} {test['total_trades']:>12,}")
print(f"  {'SWING signal days':<28} {len(swing_cal):>12,}  (shared — not affected by BAND_STOP)")
print()

# ── KAIZEN Gate Check (Step 5) ───────────────────────────────────────────────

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
results_path = "kaizen_swing_s003_r1_results.txt"
with open(results_path, "w") as f:
    f.write(f"KAIZEN S-003 Run 1 — SWING_BAND_STOP 0.02 -> 0.01\n")
    f.write(f"Run date: {date.today()}\n")
    f.write(f"SWING signal days (shared): {len(swing_cal):,}\n")
    f.write(f"BASELINE: Sharpe={base['sharpe']:.4f}  CAGR={fmt_cagr(base['cagr']).strip()}  "
            f"DD={base['max_dd']:.1f}%  WR={base['win_rate']:.1f}%  "
            f"SWING_WR={base['swing_win_rate']:.1f}%  SWING_TRADES={base['swing_trades']:,}  "
            f"STOP_EXITS={base['swing_stop_exits']:,}\n")
    f.write(f"TEST:     Sharpe={test['sharpe']:.4f}  CAGR={fmt_cagr(test['cagr']).strip()}  "
            f"DD={test['max_dd']:.1f}%  WR={test['win_rate']:.1f}%  "
            f"SWING_WR={test['swing_win_rate']:.1f}%  SWING_TRADES={test['swing_trades']:,}  "
            f"STOP_EXITS={test['swing_stop_exits']:,}\n")
    f.write(f"GATE: Sharpe={'PASS' if sharpe_ok else 'FAIL'} / "
            f"DD={'PASS' if dd_ok else 'FAIL'} / "
            f"CAGR={'PASS' if cagr_ok else 'FAIL'}\n")
    f.write(f"STATUS: {'READY_FOR_REVIEW' if all_pass else 'REJECTED'}\n")
print(f"\nResults written to {results_path}")
