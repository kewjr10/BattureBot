#!/usr/bin/env python3
"""
kaizen_hold_h004.py — KAIZEN H-004: ATH_BREAKOUT vol_ratio gate 1.8 -> 2.0.

Tests whether raising the ATH_BREAKOUT vol_ratio gate from 1.8 to 2.0
(matching BASE_SLEEPER) reduces low-conviction breakout entries that exit
via trail, improving HOLD_TRAIL win rate without significant CAGR sacrifice.

Strategy:
  BASELINE — ATH_BREAKOUT: vol_ratio >= 1.8  (production)
  TEST     — ATH_BREAKOUT: vol_ratio >= 2.0  (test)

Because the vol gate affects which signals enter hold_cal, we must do two
independent scans. Each scan drives its own hold_cal and swing_cal.
BASE_SLEEPER gate (vol_ratio >= 2.0) is unchanged in both runs.

Pre-check (2026-05-28): Known compounders all pass 2.0 gate:
  NVDA 1999-08-31: vol_ratio=2.148
  NFLX 2003-03-17: vol_ratio=2.103
  TSLA 2019-12-16: vol_ratio=2.316
  AMZN 1997-07-03: does not fire ATH_BREAKOUT at all (pct_ath=-2.39%) - moot
"""
from __future__ import annotations
import numpy as np
from collections import defaultdict
from datetime import date
import pandas as pd
from typing import Optional

import backtester as bt
bt.n = len  # reporter bug workaround (C-006 / C-002)


# ── Patched _check_hold_row with configurable ATH vol_ratio threshold ─────────

def _make_check_hold_row(ath_vol_min: float):
    """Return a _check_hold_row variant with the given ATH vol gate."""
    def _check(row: pd.Series) -> Optional[bt.HoldSignal]:
        required = ["ADX", "+DI", "-DI", "RSI", "VolRatio", "Pct52wH", "PctATH", "DaysSinceATH"]
        for col in required:
            if col not in row.index or not np.isfinite(row[col]):
                return None
        adx = float(row["ADX"]); pdi = float(row["+DI"]); ndi = float(row["-DI"])
        rsi = float(row["RSI"]); vol_ratio = float(row["VolRatio"])
        pct52wh = float(row["Pct52wH"]); pct_ath = float(row["PctATH"])
        days_ath = float(row["DaysSinceATH"])

        if adx < 25 or adx > 50: return None
        if (pdi - ndi) < 12:     return None
        if pct52wh < -4.0:       return None
        if rsi < 50 or rsi > 85: return None

        # KAIZEN TEST H-004: ath_vol_min is configurable (1.8 baseline vs 2.0 test)
        ath_breakout = (pct_ath >= -2.0 and rsi >= 60 and vol_ratio >= ath_vol_min)
        base_sleeper = (pct_ath < -10.0 and days_ath >= 400 and pct52wh >= -3.0
                        and vol_ratio >= 2.0 and rsi >= 52)
        if not (ath_breakout or base_sleeper):
            return None
        pattern = "ATH_BREAKOUT" if ath_breakout else "BASE_SLEEPER"

        s_adx  = min(2.0, (adx - 25) / 10)
        s_di   = min(2.0, (pdi - ndi - 12) / 14)
        s_rsi  = 2.0 - abs(rsi - 68) / 18
        s_vol  = min(2.0, (vol_ratio - 1.5) / 1.5)
        s_52wh = min(2.0, (pct52wh + 4.0) / 2.0)
        score  = min(10.0, max(0.0, s_adx) + max(0.0, s_di) + max(0.0, s_rsi)
                           + max(0.0, s_vol) + max(0.0, s_52wh))
        if base_sleeper and days_ath >= 800:
            score = min(10.0, score + 0.5)

        return bt.HoldSignal(pattern=pattern, adx=adx, plus_di=pdi, minus_di=ndi,
                             rsi=rsi, vol_ratio=vol_ratio, pct_from_52wh=pct52wh,
                             pct_from_ath=pct_ath, days_since_ath=days_ath, score=score)
    return _check


def _scan_with_gate(tradeable: dict, ath_vol_min: float) -> dict:
    """Scan hold signals with a specific ATH vol_ratio gate. Returns hold_cal."""
    orig = bt._check_hold_row
    bt._check_hold_row = _make_check_hold_row(ath_vol_min)
    try:
        hold_cal = defaultdict(list)
        for sym, df in tradeable.items():
            if sym == "SPY":
                continue
            for ts, sig in bt._scan_hold_signals(sym, df):
                hold_cal[ts].append((sym, sig.score))
    finally:
        bt._check_hold_row = orig
    return hold_cal


# ── Data load (shared) ────────────────────────────────────────────────────────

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

start_ts     = pd.Timestamp(bt.START_DATE)
trading_days = spy_df.index[spy_df.index >= start_ts]

# MOONSHOT calendar (shared — not affected by HOLD vol gate)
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


def build_prep(hold_cal: dict) -> dict:
    """Build full prep dict for a given hold_cal (re-derives swing_cal)."""
    hold_dates_set: dict = defaultdict(set)
    for ts, entries in hold_cal.items():
        for sym, _ in entries:
            hold_dates_set[sym].add(ts)
    swing_cal = bt._build_swing_calendar(
        tradeable, spy_bull_map, spy_bear_map, hold_dates_set,
        vol_filter=bt.SWING_VOL_FILTER,
    )
    div_cap_cal = bt._build_div_capture_calendar(
        tradeable, ts_idx, spy_bull_map, div_data, trading_days)
    return dict(
        tradeable=tradeable, ts_idx=ts_idx,
        spy_bull_map=spy_bull_map, spy_bear_map=spy_bear_map, spy_death=spy_death,
        hold_cal=hold_cal, moon_cal=moon_cal, swing_cal=swing_cal,
        div_cap_cal=div_cap_cal, div_data=div_data,
        trading_days=trading_days,
    )


# ── BASELINE scan (ATH vol_ratio >= 1.8) ─────────────────────────────────────

print("\nScanning HOLD signals — BASELINE (ATH vol_ratio >= 1.8)…")
hold_cal_base = _scan_with_gate(tradeable, ath_vol_min=1.8)
print(f"  BASELINE HOLD signal days: {len(hold_cal_base):,}")

# Count ATH_BREAKOUT vs BASE_SLEEPER signal days for baseline
base_ath_count = 0; base_bs_count = 0
orig_check = bt._check_hold_row
bt._check_hold_row = _make_check_hold_row(1.8)
for sym, df in tradeable.items():
    if sym == "SPY": continue
    for ts, sig in bt._scan_hold_signals(sym, df):
        if sig.pattern == "ATH_BREAKOUT": base_ath_count += 1
        else: base_bs_count += 1
bt._check_hold_row = orig_check
print(f"  ATH_BREAKOUT: {base_ath_count:,}  BASE_SLEEPER: {base_bs_count:,}")


# ── TEST scan (ATH vol_ratio >= 2.0) ─────────────────────────────────────────

print("\nScanning HOLD signals — TEST (ATH vol_ratio >= 2.0)…")
hold_cal_test = _scan_with_gate(tradeable, ath_vol_min=2.0)
print(f"  TEST HOLD signal days: {len(hold_cal_test):,}")

test_ath_count = 0; test_bs_count = 0
bt._check_hold_row = _make_check_hold_row(2.0)
for sym, df in tradeable.items():
    if sym == "SPY": continue
    for ts, sig in bt._scan_hold_signals(sym, df):
        if sig.pattern == "ATH_BREAKOUT": test_ath_count += 1
        else: test_bs_count += 1
bt._check_hold_row = orig_check
print(f"  ATH_BREAKOUT: {test_ath_count:,}  BASE_SLEEPER: {test_bs_count:,}")
print(f"  Filtered ATH signals: {base_ath_count - test_ath_count:,} (in 1.8-2.0 band)")


# ── Build prep dicts ──────────────────────────────────────────────────────────

print("\nBuilding BASELINE swing calendar…")
prep_base = build_prep(hold_cal_base)

print("Building TEST swing calendar…")
prep_test = build_prep(hold_cal_test)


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

    hold_trades  = [t for t in all_trades if t.layer == "HOLD"]
    hold_wins    = [t for t in hold_trades if t.pnl > 0]
    hold_wr      = len(hold_wins) / max(1, len(hold_trades)) * 100

    trail_exits  = [t for t in hold_trades if getattr(t, "exit_reason", "") == "HOLD_TRAIL"]
    trail_wins   = [t for t in trail_exits if t.pnl > 0]
    trail_wr     = len(trail_wins) / max(1, len(trail_exits)) * 100

    ath_trades   = [t for t in hold_trades if getattr(t, "score", 0) >= 0]  # all HOLD
    # Can't distinguish ATH_BREAKOUT from the Trade object easily; count by proxy
    macro_exits  = [t for t in hold_trades if getattr(t, "exit_reason", "") == "HOLD_SPY_MACRO"]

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

print("\n=== KAIZEN H-004 — BASELINE simulation (ATH vol_ratio >= 1.8) ===")
r_base = bt._simulate_one(STARTING_CAP, prep_base, flags=PROD_FLAGS)
base   = compute_kaizen_metrics(r_base, STARTING_CAP)

print("\n=== KAIZEN H-004 — TEST simulation (ATH vol_ratio >= 2.0) ===")
r_test = bt._simulate_one(STARTING_CAP, prep_test, flags=PROD_FLAGS)
test   = compute_kaizen_metrics(r_test, STARTING_CAP)


# ── Results table ─────────────────────────────────────────────────────────────

SEP  = "=" * 72
DASH = "─" * 72

def fmt_cagr(v: float) -> str:
    return f"{v:>12.2f}%" if np.isfinite(v) else f"{'∞ (overflow)':>13}"

print(f"\n{SEP}")
print("  KAIZEN H-004 — ATH_BREAKOUT vol_ratio Gate: 1.8 -> 2.0")
print(f"  Hypothesis: tighter vol gate reduces low-conviction ATH entries")
print(f"  Signal delta: {base_ath_count - test_ath_count:,} ATH signals filtered (in 1.8-2.0 band)")
print(SEP)
print(f"  {'Metric':<28} {'BASELINE':>12} {'TEST':>12} {'DELTA':>10}")
print(f"  {'-'*28} {'-'*12} {'-'*12} {'-'*10}")
print(f"  {'Sharpe (annual)':<28} {base['sharpe']:>12.4f} {test['sharpe']:>12.4f} {test['sharpe']-base['sharpe']:>+10.4f}")
print(f"  {'CAGR':<28} {fmt_cagr(base['cagr'])} {fmt_cagr(test['cagr'])}")
print(f"  {'Max Drawdown':<28} {base['max_dd']:>11.1f}% {test['max_dd']:>11.1f}% {test['max_dd']-base['max_dd']:>+9.1f}%")
print(f"  {'Win Rate (all)':<28} {base['win_rate']:>11.1f}% {test['win_rate']:>11.1f}% {test['win_rate']-base['win_rate']:>+9.1f}%")
print(f"  {'HOLD Win Rate':<28} {base['hold_win_rate']:>11.1f}% {test['hold_win_rate']:>11.1f}% {test['hold_win_rate']-base['hold_win_rate']:>+9.1f}%")
print(f"  {'HOLD_TRAIL Win Rate':<28} {base['trail_win_rate']:>11.1f}% {test['trail_win_rate']:>11.1f}% {test['trail_win_rate']-base['trail_win_rate']:>+9.1f}%")
print(f"  {'HOLD_TRAIL exits':<28} {base['trail_exits']:>12,} {test['trail_exits']:>12,} {test['trail_exits']-base['trail_exits']:>+10,}")
print(f"  {'HOLD_SPY_MACRO exits':<28} {base['macro_exits']:>12,} {test['macro_exits']:>12,}")
print(f"  {'HOLD trades':<28} {base['hold_trades']:>12,} {test['hold_trades']:>12,} {test['hold_trades']-base['hold_trades']:>+10,}")
print(f"  {'Total trades':<28} {base['total_trades']:>12,} {test['total_trades']:>12,}")
print()

# ── KAIZEN Gate Check ─────────────────────────────────────────────────────────

sharpe_ok = np.isfinite(test["sharpe"]) and test["sharpe"] >= base["sharpe"] * 1.05
dd_ok     = test["max_dd"] <= base["max_dd"]
cagr_ok   = (not np.isfinite(base["cagr"]) or
             not np.isfinite(test["cagr"]) or
             test["cagr"] >= base["cagr"] * 0.98)

print(f"  KAIZEN GATE CHECK:")
print(f"  Sharpe >= baseline * 1.05 : {'✓ PASS' if sharpe_ok else '✗ FAIL'}"
      f"  (need {base['sharpe']*1.05:.4f}, got {test['sharpe']:.4f})")
print(f"  Drawdown <= baseline      : {'✓ PASS' if dd_ok else '✗ FAIL'}"
      f"  (need <= {base['max_dd']:.1f}%, got {test['max_dd']:.1f}%)")
print(f"  CAGR >= baseline * 0.98   : {'✓ PASS' if cagr_ok else '✗ FAIL'}")
print()

all_pass = sharpe_ok and dd_ok and cagr_ok
print(f"  STATUS: {'READY_FOR_REVIEW' if all_pass else 'REJECTED'}")
print(SEP)
