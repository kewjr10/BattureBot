#!/usr/bin/env python3
"""
kaizen_hold_h011.py -- KAIZEN H-011: Graduated trail Tier 2 threshold 100% -> 150%.

Hypothesis: The 10% trail activates too early at 100% gain.  Generational
compounders (NVDA, AMZN, NFLX) often correct 10-12% mid-run before continuing
upward.  With a 10% trail kicking in at 100% gain, these corrections stop
the position out unnecessarily.  Extending the 15%-trail zone to cover
50-150% gain (versus current 50-100%) preserves compounding runway for the
outlier winners without changing the base (20%) or high (10%) trail values.

Current Tier structure:
  <  50% gain  ->  20% trail  (HOLD_TRAIL_PCT)
  50-100% gain ->  15% trail  (HOLD_TRAIL_PCT_MID)
  >100% gain   ->  10% trail  (HOLD_TRAIL_PCT_HIGH)

Test Tier structure:
  <  50% gain  ->  20% trail  (unchanged)
  50-150% gain ->  15% trail  (extended mid-tier)
  >150% gain   ->  10% trail  (tightened to truly large gains)

Key structural difference from H-007 (widen 20%->25%): H-007 widened the
BASE trail, causing entry-level positions to stay alive through big corrections,
occupying capital slots and blocking new HOLD entries.  H-011 only affects
positions already at 100%+ gain -- these are already compounders that hold
their slot for years regardless; the slot is occupied either way.

Isolation: MOON_MAX=0 (no moonshot), no WHEEL (omit prep key).
Same method as H-SR-001 and H-010.

Gate (KAIZEN.md primary isolated gate):
  TEST_SHARPE   >= BASELINE_SHARPE   * 1.05
  TEST_DRAWDOWN <= BASELINE_DRAWDOWN
  TEST_CAGR     >= BASELINE_CAGR     * 0.98
"""
from __future__ import annotations
import numpy as np
from collections import defaultdict
from datetime import date
import pandas as pd

import backtester as bt

bt.n = len  # reporter bug workaround (C-006)

# ── Data load (shared across all runs) ───────────────────────────────────────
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

_ORIG_TIER2  = bt.HOLD_TRAIL_TIER2_PCT   # 1.00 (100%)
_ORIG_MOON   = bt.MOON_MAX

# ── Signal scan (shared -- Tier2 threshold doesn't affect entry signals) ────
print("Scanning HOLD signals...")
hold_cal: dict = defaultdict(list)
for sym, df in tradeable.items():
    if sym == "SPY":
        continue
    for ts, sig in bt._scan_hold_signals(sym, df):
        hold_cal[ts].append((sym, sig.score))
hold_cal = dict(hold_cal)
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

print("Building calendars (SWING / div-capture) ...")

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

prep_iso = dict(
    tradeable=tradeable, ts_idx=ts_idx,
    spy_bull_map=spy_bull_map, spy_bear_map=spy_bear_map, spy_death=spy_death,
    hold_cal=hold_cal, moon_cal=moon_cal, swing_cal=swing_cal,
    div_cap_cal=div_cap_cal, div_data=div_data, trading_days=trading_days,
    # no wheel_cal -> WHEEL off
)

prep_full = dict(prep_iso)
prep_full["wheel_cal"] = bt._build_wheel_calendar(tradeable, ts_idx)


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
    trail_wr    = len(trail_wins) / max(1, len(trail_exits)) * 100 if trail_exits else 0.0
    macro_exits = [t for t in hold_trades if getattr(t, "exit_reason", "") == "HOLD_SPY_MACRO"]

    # Extra: count exits specifically where _gain_pct was in 100-150% zone
    return dict(
        sharpe=sharpe, cagr=cagr, max_dd=max_dd * 100, win_rate=win_rate,
        hold_trades=len(hold_trades), hold_win_rate=hold_wr,
        trail_exits=len(trail_exits), trail_win_rate=trail_wr,
        macro_exits=len(macro_exits), total_trades=len(all_trades),
        final_equity=final_equity,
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


def run(prep: dict, tier2_pct: float, moon_max: int, label: str) -> dict:
    print(f"\n=== H-011 {label} (TIER2={tier2_pct*100:.0f}%, MOON_MAX={moon_max}, "
          f"WHEEL={'on' if prep.get('wheel_cal') else 'off'}) ===")
    bt.HOLD_TRAIL_TIER2_PCT = tier2_pct
    bt.MOON_MAX = moon_max
    r = bt._simulate_one(STARTING_CAP, prep, flags=PROD_FLAGS)
    bt.HOLD_TRAIL_TIER2_PCT = _ORIG_TIER2
    bt.MOON_MAX = _ORIG_MOON
    return compute_kaizen_metrics(r, STARTING_CAP)


base_iso  = run(prep_iso,  tier2_pct=1.00, moon_max=0, label="BASELINE isolated (TIER2=100%)")
test_iso  = run(prep_iso,  tier2_pct=1.50, moon_max=0, label="TEST isolated (TIER2=150%)")
base_full = run(prep_full, tier2_pct=1.00, moon_max=_ORIG_MOON, label="BASELINE full-system (TIER2=100%)")
test_full = run(prep_full, tier2_pct=1.50, moon_max=_ORIG_MOON, label="TEST full-system (TIER2=150%)")


# ── Results table ─────────────────────────────────────────────────────────────
SEP = "=" * 78


def fmt_cagr(v: float) -> str:
    return f"{v:>13.2f}%" if (np.isfinite(v) and abs(v) < 1e6) else f"{v:>13.3e}"


def table(title: str, base: dict, test: dict, gated: bool,
          label_b: str = "BASELINE(100%)", label_t: str = "TEST(150%)") -> bool:
    print(f"\n{SEP}\n  {title}\n{SEP}")
    print(f"  {'Metric':<24} {label_b:>16} {label_t:>16} {'DELTA':>10}")
    print(f"  {'-'*24} {'-'*16} {'-'*16} {'-'*10}")
    print(f"  {'Sharpe (annual)':<24} {base['sharpe']:>16.4f} {test['sharpe']:>16.4f} "
          f"{test['sharpe']-base['sharpe']:>+10.4f}")
    print(f"  {'CAGR':<24} {fmt_cagr(base['cagr'])} {fmt_cagr(test['cagr'])}")
    print(f"  {'Max Drawdown':<24} {base['max_dd']:>15.1f}% {test['max_dd']:>15.1f}% "
          f"{test['max_dd']-base['max_dd']:>+9.1f}%")
    print(f"  {'Win Rate (all)':<24} {base['win_rate']:>15.1f}% {test['win_rate']:>15.1f}% "
          f"{test['win_rate']-base['win_rate']:>+9.1f}%")
    print(f"  {'HOLD Win Rate':<24} {base['hold_win_rate']:>15.1f}% {test['hold_win_rate']:>15.1f}% "
          f"{test['hold_win_rate']-base['hold_win_rate']:>+9.1f}%")
    print(f"  {'HOLD_TRAIL Win Rate':<24} {base['trail_win_rate']:>15.1f}% {test['trail_win_rate']:>15.1f}% "
          f"{test['trail_win_rate']-base['trail_win_rate']:>+9.1f}%")
    print(f"  {'HOLD_TRAIL exits':<24} {base['trail_exits']:>16,} {test['trail_exits']:>16,} "
          f"{test['trail_exits']-base['trail_exits']:>+10,}")
    print(f"  {'HOLD_SPY_MACRO exits':<24} {base['macro_exits']:>16,} {test['macro_exits']:>16,}")
    print(f"  {'HOLD trades':<24} {base['hold_trades']:>16,} {test['hold_trades']:>16,} "
          f"{test['hold_trades']-base['hold_trades']:>+10,}")
    print(f"  {'Total trades':<24} {base['total_trades']:>16,} {test['total_trades']:>16,}")

    sharpe_ok = np.isfinite(test["sharpe"]) and test["sharpe"] >= base["sharpe"] * 1.05
    dd_ok     = test["max_dd"] <= base["max_dd"]
    cagr_ok   = (not np.isfinite(base["cagr"]) or not np.isfinite(test["cagr"])
                 or test["cagr"] >= base["cagr"] * 0.98)
    print(f"\n  GATE CHECK:")
    print(f"    Sharpe >= base*1.05 : {'PASS' if sharpe_ok else 'FAIL'}  "
          f"(need {base['sharpe']*1.05:.4f}, got {test['sharpe']:.4f})")
    print(f"    Drawdown <= base    : {'PASS' if dd_ok else 'FAIL'}  "
          f"(need <= {base['max_dd']:.1f}%, got {test['max_dd']:.1f}%)")
    print(f"    CAGR >= base*0.98   : {'PASS' if cagr_ok else 'FAIL'}  "
          f"(need >= {base['cagr']*0.98:.2f}%, got {test['cagr']:.2f}%)")
    all_pass = sharpe_ok and dd_ok and cagr_ok
    verdict = "READY_FOR_REVIEW" if all_pass else "REJECTED"
    gated_note = "" if gated else "   (reference only — not the gate)"
    print(f"  STATUS: {verdict}{gated_note}")
    return all_pass


iso_pass = table("H-011 PRIMARY GATE — ISOLATED (SWING+HOLD, no moonshot/WHEEL)",
                 base_iso, test_iso, gated=True)
table("H-011 REFERENCE — FULL SYSTEM (moonshot C-041-bounded + WHEEL)",
      base_full, test_full, gated=False)

print(f"\n{SEP}")
print(f"  H-011 VERDICT (primary/isolated gate): {'READY_FOR_REVIEW' if iso_pass else 'REJECTED'}")
print(f"  HOLD_TRAIL_TIER2_PCT production value: {_ORIG_TIER2} (unchanged)")
print(SEP)
