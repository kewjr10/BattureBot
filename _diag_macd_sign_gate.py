"""
MACD Sign-Gate Diagnostic
=========================
Quantifies the fraction of SWING entry signals that pass the current
backtester gate (mh > 0 for BUY, mh < 0 for SELL) vs. a relaxed gate
that only requires mh rising (any level), matching the original live bot.

Outputs:
  - Signal counts per gate version (IS and OOS)
  - Per-trade return stats for gated vs. ungated signals
  - OOS Sharpe comparison

No production files are modified.  Run as:
    python _diag_macd_sign_gate.py
"""
import sys
import os
sys.path.insert(0, os.path.dirname(__file__))

import numpy as np
import pandas as pd
from collections import defaultdict
from typing import Dict, List, Tuple

# ── Import backtester internals ────────────────────────────────────────────────
import backtester as bt

WF_SPLIT = pd.Timestamp(bt.WF_SPLIT_DATE)
START    = pd.Timestamp(bt.START_DATE)

SLIPPAGE_PCT  = 0.0005   # 5 bps round-trip
COMMISSION    = 1.00     # $1 per trade (representative)

print("Loading data and precomputing indicators...")
bt.contrarian_monitor.load()
bt.execution_score.load()
_, _ = bt.download_forex_data()
raw = bt.load_data()

all_data: Dict[str, pd.DataFrame] = {}
for sym, df in raw.items():
    try:
        all_data[sym] = bt.precompute(df, is_forex=(sym in bt.FOREX_SYMBOLS))
    except Exception as e:
        pass

# Filter to tradeable equities (mirror run_walkforward_comparison logic)
tradeable: Dict[str, pd.DataFrame] = {"SPY": all_data["SPY"]}
for sym, df in all_data.items():
    if sym == "SPY" or sym in bt.FOREX_SYMBOLS:
        continue
    dv = df["dv_ma20"].dropna()
    if dv.empty or dv.median() < bt.MIN_DOLLAR_VOL:
        continue
    tradeable[sym] = df

spy_df = tradeable["SPY"]
spy_bull_map, spy_bear_map = bt.compute_spy_regime(spy_df)

equity_syms = [s for s in tradeable if s != "SPY" and s not in bt.FOREX_SYMBOLS]
print(f"Tradeable equities: {len(equity_syms)}")

# ── Build signal calendars: gated (mh>0 for BUY) vs ungated (any mh) ─────────
def build_calendar_with_sign_gate(tradeable, spy_bull_map, spy_bear_map,
                                   require_sign: bool = True):
    """
    If require_sign=True  → mh > 0 for BUY  (backtester / corrected live bot)
    If require_sign=False → any mh for BUY   (original live bot — divergent)
    """
    swing_cal = defaultdict(list)
    for sym, df in tradeable.items():
        if sym == "SPY":
            continue
        cl   = df["Close"]
        mh   = df["macd_hist"]
        ml   = df["macd_line"]
        ms   = df["macd_sig"]
        e20  = df["ema20"]
        e50  = df["ema50"]
        e200 = df["ema200"]
        adx  = df["ADX"]
        rsi  = df["RSI"]
        vr   = df.get("VolRatio", pd.Series(2.0, index=df.index))

        prev_mh = mh.shift(1)

        bull_ema = (e20 > e50) & (e50 > e200)
        bear_ema = (e20 < e50) & (e50 < e200)

        base_valid = ml.notna() & ms.notna() & mh.notna() & prev_mh.notna()

        if require_sign:
            macd_bull = base_valid & (ml > ms) & (mh > 0) & (mh > prev_mh)
            macd_bear = base_valid & (ml < ms) & (mh < 0) & (mh < prev_mh)
        else:
            macd_bull = base_valid & (ml > ms) & (mh > prev_mh)
            macd_bear = base_valid & (ml < ms) & (mh < prev_mh)

        trending = adx.notna() & (adx > bt.SWING_ADX_BREAK)
        rsi_bull_ok = rsi.notna() & (rsi >= bt.SWING_RSI_BUY) & (rsi <= 70)
        rsi_bear_ok = rsi.notna() & (rsi >= 30) & (rsi <= bt.SWING_RSI_SELL)

        vol_ok = vr.notna() & (vr >= 1.5)

        buy_sig  = bull_ema & macd_bull & trending & rsi_bull_ok & vol_ok
        sell_sig = bear_ema & macd_bear & trending & rsi_bear_ok & vol_ok

        buy_sig.iloc[:252]  = False
        sell_sig.iloc[:252] = False

        for i, ts in enumerate(df.index):
            is_bull = spy_bull_map.get(ts, False)
            is_bear = spy_bear_map.get(ts, False)
            entry_px = float(cl.iloc[i])
            if buy_sig.iloc[i] and is_bull:
                swing_cal[ts].append((sym, "BUY", entry_px))
            elif sell_sig.iloc[i] and is_bear:
                swing_cal[ts].append((sym, "SELL", entry_px))

    return swing_cal


print("Building GATED calendar (mh > 0 for BUY)...")
cal_gated   = build_calendar_with_sign_gate(tradeable, spy_bull_map, spy_bear_map,
                                             require_sign=True)

print("Building UNGATED calendar (any mh rising — original live bot)...")
cal_ungated = build_calendar_with_sign_gate(tradeable, spy_bull_map, spy_bear_map,
                                             require_sign=False)

# ── Compute signal counts IS / OOS ────────────────────────────────────────────
def split_cal(cal):
    is_entries, oos_entries = 0, 0
    for ts, entries in cal.items():
        if ts < WF_SPLIT:
            is_entries += len(entries)
        else:
            oos_entries += len(entries)
    return is_entries, oos_entries

g_is,  g_oos  = split_cal(cal_gated)
ug_is, ug_oos = split_cal(cal_ungated)

print()
print("=" * 65)
print("  SIGNAL COUNT COMPARISON (entry signals, not trade outcomes)")
print("=" * 65)
print(f"  {'Period':<20} {'GATED (corr)':>15} {'UNGATED (orig)':>15} {'Reduction':>12}")
print(f"  {'-'*20} {'-'*15} {'-'*15} {'-'*12}")
print(f"  {'IS (1993–2014)':<20} {g_is:>15,} {ug_is:>15,} {(ug_is-g_is)/max(1,ug_is)*100:>+11.1f}%")
print(f"  {'OOS (2014–2026)':<20} {g_oos:>15,} {ug_oos:>15,} {(ug_oos-g_oos)/max(1,ug_oos)*100:>+11.1f}%")
print(f"  {'Total':<20} {g_is+g_oos:>15,} {ug_is+ug_oos:>15,} {(ug_is+ug_oos-g_is-g_oos)/max(1,ug_is+ug_oos)*100:>+11.1f}%")

# ── Compute per-trade returns for each signal set using forward returns ────────
# We use a fixed forward window (10 trading days) as a proxy for trade PnL.
# This is intentionally simple — we just want to compare distributions.
HOLD_DAYS = 10
STOP_PCT  = 0.03  # 3% stop
TARGET_PCT= 0.12  # 12% target

def compute_forward_returns(cal, tradeable):
    """Compute per-signal forward returns using a fixed exit rule."""
    results = []
    for ts, entries in cal.items():
        for sym, direction, entry_px in entries:
            if sym not in tradeable:
                continue
            df = tradeable[sym]
            try:
                idx = df.index.get_loc(ts)
            except KeyError:
                continue
            close_prices = df["Close"].values
            n = len(close_prices)
            stop   = entry_px * (1 - STOP_PCT)   if direction == "BUY" else entry_px * (1 + STOP_PCT)
            target = entry_px * (1 + TARGET_PCT) if direction == "BUY" else entry_px * (1 - TARGET_PCT)

            exit_px = close_prices[min(idx + HOLD_DAYS, n - 1)]
            exit_reason = "time"

            # Check for stop/target hit during holding period
            for j in range(idx + 1, min(idx + HOLD_DAYS + 1, n)):
                px = close_prices[j]
                if direction == "BUY":
                    if px <= stop:
                        exit_px = stop; exit_reason = "stop"; break
                    if px >= target:
                        exit_px = target; exit_reason = "target"; break
                else:
                    if px >= stop:
                        exit_px = stop; exit_reason = "stop"; break
                    if px <= target:
                        exit_px = target; exit_reason = "target"; break

            if direction == "BUY":
                ret_pct = (exit_px - entry_px) / entry_px - SLIPPAGE_PCT
            else:
                ret_pct = (entry_px - exit_px) / entry_px - SLIPPAGE_PCT

            results.append({
                "ts": ts,
                "sym": sym,
                "direction": direction,
                "ret_pct": ret_pct,
                "exit_reason": exit_reason,
                "period": "IS" if ts < WF_SPLIT else "OOS",
            })
    return pd.DataFrame(results)

print()
print("Computing forward returns (10-day fixed window, 3% stop / 12% target)...")
df_gated   = compute_forward_returns(cal_gated,   tradeable)
df_ungated = compute_forward_returns(cal_ungated, tradeable)

# Signals that are in ungated but NOT in gated (the incremental set)
def make_key(cal):
    keys = set()
    for ts, entries in cal.items():
        for sym, direction, _ in entries:
            keys.add((ts, sym, direction))
    return keys

keys_gated   = make_key(cal_gated)
keys_ungated = make_key(cal_ungated)
keys_incremental = keys_ungated - keys_gated

print(f"\n  Signals rejected by sign gate (incremental set): {len(keys_incremental):,}")
print(f"  As fraction of ungated total: {len(keys_incremental)/max(1,len(keys_ungated))*100:.1f}%")

# Filter df_ungated to just the incremental (rejected) signals
df_incremental = df_ungated[
    df_ungated.apply(lambda r: (r["ts"], r["sym"], r["direction"]) in keys_incremental, axis=1)
]

def metrics(df):
    if df.empty:
        return {"n": 0, "win_rate": 0, "avg_ret": 0, "sharpe": 0,
                "sortino": 0, "pf": 0, "mdd": 0}
    rets = df["ret_pct"].values
    wins = rets[rets > 0]
    loss = rets[rets < 0]
    ann  = np.sqrt(252 / 10)  # annualise from 10-day periods
    sr   = (rets.mean() / rets.std() * ann) if rets.std() > 0 else 0
    neg  = rets[rets < 0]
    so   = (rets.mean() / neg.std() * ann) if (len(neg) > 0 and neg.std() > 0) else 0
    pf   = abs(wins.sum() / loss.sum()) if loss.sum() != 0 else 999
    # Approximate MDD from cumulative returns
    cum  = (1 + rets).cumprod()
    roll_max = np.maximum.accumulate(cum)
    dd   = (cum - roll_max) / roll_max
    mdd  = dd.min() * 100
    return {
        "n":         len(rets),
        "win_rate":  len(wins) / len(rets) * 100,
        "avg_ret":   rets.mean() * 100,
        "sharpe":    sr,
        "sortino":   so,
        "pf":        pf,
        "mdd":       mdd,
    }

# Per-period metrics
for period in ["IS", "OOS"]:
    g   = metrics(df_gated[df_gated["period"] == period])
    ug  = metrics(df_ungated[df_ungated["period"] == period])
    inc = metrics(df_incremental[df_incremental["period"] == period])

    print()
    print("=" * 65)
    print(f"  {period} PERIOD TRADE METRICS")
    print("=" * 65)
    print(f"  {'Metric':<22} {'GATED':>10} {'UNGATED':>10} {'INCREMENTAL':>13}")
    print(f"  {'-'*22} {'-'*10} {'-'*10} {'-'*13}")
    for k, label in [
        ("n",        "Trades"),
        ("win_rate", "Win Rate (%)"),
        ("avg_ret",  "Avg Return (%)"),
        ("sharpe",   "Sharpe (ann.)"),
        ("sortino",  "Sortino (ann.)"),
        ("pf",       "Profit Factor"),
        ("mdd",      "Max Drawdown (%)"),
    ]:
        gv  = g[k]
        ugv = ug[k]
        iv  = inc[k]
        if k == "n":
            print(f"  {label:<22} {gv:>10,} {ugv:>10,} {iv:>13,}")
        elif k in ("win_rate", "avg_ret", "mdd"):
            print(f"  {label:<22} {gv:>9.1f}% {ugv:>9.1f}% {iv:>12.1f}%")
        else:
            print(f"  {label:<22} {gv:>10.2f} {ugv:>10.2f} {iv:>13.2f}")

# ── IS/OOS Sharpe gap (overfitting check) ─────────────────────────────────────
g_is_m   = metrics(df_gated[df_gated["period"] == "IS"])
g_oos_m  = metrics(df_gated[df_gated["period"] == "OOS"])
ug_is_m  = metrics(df_ungated[df_ungated["period"] == "IS"])
ug_oos_m = metrics(df_ungated[df_ungated["period"] == "OOS"])

print()
print("=" * 65)
print("  IS vs OOS SHARPE COMPARISON")
print("=" * 65)
g_gap  = (g_is_m["sharpe"] - g_oos_m["sharpe"]) / max(abs(g_is_m["sharpe"]), 1e-9) * 100
ug_gap = (ug_is_m["sharpe"] - ug_oos_m["sharpe"]) / max(abs(ug_is_m["sharpe"]), 1e-9) * 100
print(f"  GATED  : IS Sharpe={g_is_m['sharpe']:.2f}, OOS Sharpe={g_oos_m['sharpe']:.2f}, Gap={g_gap:+.1f}%")
print(f"  UNGATED: IS Sharpe={ug_is_m['sharpe']:.2f}, OOS Sharpe={ug_oos_m['sharpe']:.2f}, Gap={ug_gap:+.1f}%")
print(f"  Overfit flag (>30% gap): {'YES (GATED)' if abs(g_gap) > 30 else 'NO (GATED)'} | "
      f"{'YES (UNGATED)' if abs(ug_gap) > 30 else 'NO (UNGATED)'}")

print()
print("Done.")
