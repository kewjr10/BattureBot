#!/usr/bin/env python3
"""
kaizen_swing_s002_r3.py — KAIZEN S-002 Run 3: SWING_RSI_BUY 45 → 50

Hypothesis: Raising RSI lower bound from 45 to 50 requires stronger momentum on
SWING entries. RSI 45-49 entries are in the early-momentum zone — they have positive
trend but haven't yet confirmed strong participation. Filtering these out should
reduce lower-quality entries, improving per-trade win rate and potentially Sharpe.
Risk: fewer signals may reduce compounding velocity and fail the CAGR gate (≥937.16%).
Unlike ADX (macro regime filter), RSI filters individual entry timing — expected to
be less disruptive to portfolio diversification.

C-P-031 context: SWING_RSI_BUY is wired at backtester.py lines 1299, 1534, 1745, 1748
via rsi_buy=SWING_RSI_BUY argument to _build_swing_calendar. Changing bt.SWING_RSI_BUY
before calling _build_swing_calendar applies the test value cleanly.

Gate criteria (from S-002 confirmed baseline):
  Sharpe >= 0.2108  (baseline 0.2008 * 1.05)
  CAGR   >= 937.16% (baseline 956.08% * 0.98)
  DD     <= 28.7%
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


# ── Build calendars and run simulations ──────────────────────────────────────

STARTING_CAP = 25_000.0
PROD_FLAGS = dict(
    staged_exits    = bt.PF_STAGED_EXITS,
    atr_stop        = bt.PF_ATR_STOP,
    graduated_trail = bt.PF_GRAD_TRAIL,
    score_sizing    = bt.PF_SCORE_SIZING,
)

# Step 1 — Baseline: SWING_RSI_BUY = 45 (production)
print("\n=== KAIZEN S-002 Run 3 — BASELINE (SWING_RSI_BUY=45) ===")
bt.SWING_RSI_BUY   = 45    # production value — explicit
bt.SWING_ADX_BREAK = 25.0  # production value — explicit
bt.SWING_TIME_STOP = 15    # production value — explicit
swing_cal_base = bt._build_swing_calendar(
    tradeable, spy_bull_map, spy_bear_map, hold_dates_set,
    vol_filter=bt.SWING_VOL_FILTER,
    rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL,
)
print(f"  SWING signal days (baseline): {len(swing_cal_base):,}")

prep_base = dict(
    tradeable=tradeable, ts_idx=ts_idx,
    spy_bull_map=spy_bull_map, spy_bear_map=spy_bear_map, spy_death=spy_death,
    hold_cal=hold_cal, moon_cal=moon_cal, swing_cal=swing_cal_base,
    div_cap_cal=div_cap_cal, div_data=div_data,
    trading_days=trading_days,
)
r_base = bt._simulate_one(STARTING_CAP, prep_base, flags=PROD_FLAGS)
base   = compute_kaizen_metrics(r_base, STARTING_CAP)

# Step 3 — Test: SWING_RSI_BUY = 50 (KAIZEN TEST — agent_swing S-002 Run 3)
SWING_RSI_BUY_TEST = 50  # was 45
print(f"\n=== KAIZEN S-002 Run 3 — TEST (SWING_RSI_BUY={SWING_RSI_BUY_TEST}) ===")
bt.SWING_RSI_BUY = SWING_RSI_BUY_TEST
swing_cal_test = bt._build_swing_calendar(
    tradeable, spy_bull_map, spy_bear_map, hold_dates_set,
    vol_filter=bt.SWING_VOL_FILTER,
    rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL,
)
print(f"  SWING signal days (test):     {len(swing_cal_test):,}")

prep_test = dict(
    tradeable=tradeable, ts_idx=ts_idx,
    spy_bull_map=spy_bull_map, spy_bear_map=spy_bear_map, spy_death=spy_death,
    hold_cal=hold_cal, moon_cal=moon_cal, swing_cal=swing_cal_test,
    div_cap_cal=div_cap_cal, div_data=div_data,
    trading_days=trading_days,
)
r_test = bt._simulate_one(STARTING_CAP, prep_test, flags=PROD_FLAGS)
test   = compute_kaizen_metrics(r_test, STARTING_CAP)

# ROLLBACK — restore production value
bt.SWING_RSI_BUY = 45


# ── Results table ────────────────────────────────────────────────────────────

SEP = "=" * 68

def fmt_cagr(v: float) -> str:
    return f"{v:>12.2f}%" if np.isfinite(v) else f"{'inf (overflow)':>14}"

print(f"\n{SEP}")
print("  KAIZEN S-002 Run 3 — SWING_RSI_BUY Test Results")
print(f"  Hypothesis: SWING_RSI_BUY 45 -> 50 (require stronger momentum on entry)")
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
print(f"  {'SWING signal days (base)':<26} {len(swing_cal_base):>12,}")
print(f"  {'SWING signal days (test)':<26} {len(swing_cal_test):>12,}")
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
results_path = "kaizen_swing_s002_r3_results.txt"
with open(results_path, "w") as f:
    f.write(f"KAIZEN S-002 Run 3 — SWING_RSI_BUY 45 -> 50\n")
    f.write(f"Run date: {date.today()}\n")
    f.write(f"SWING signal days baseline: {len(swing_cal_base):,}\n")
    f.write(f"SWING signal days test:     {len(swing_cal_test):,}\n")
    f.write(f"BASELINE: Sharpe={base['sharpe']:.4f}  CAGR={fmt_cagr(base['cagr']).strip()}  "
            f"DD={base['max_dd']:.1f}%  WR={base['win_rate']:.1f}%  "
            f"SWING_WR={base['swing_win_rate']:.1f}%  SWING_TRADES={base['swing_trades']:,}\n")
    f.write(f"TEST:     Sharpe={test['sharpe']:.4f}  CAGR={fmt_cagr(test['cagr']).strip()}  "
            f"DD={test['max_dd']:.1f}%  WR={test['win_rate']:.1f}%  "
            f"SWING_WR={test['swing_win_rate']:.1f}%  SWING_TRADES={test['swing_trades']:,}\n")
    f.write(f"GATE: Sharpe={'PASS' if sharpe_ok else 'FAIL'} / "
            f"DD={'PASS' if dd_ok else 'FAIL'} / "
            f"CAGR={'PASS' if cagr_ok else 'FAIL'}\n")
    f.write(f"STATUS: {'READY_FOR_REVIEW' if all_pass else 'REJECTED'}\n")
print(f"\nResults written to {results_path}")
