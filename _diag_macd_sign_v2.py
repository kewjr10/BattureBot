"""
MACD Sign-Gate v2: Correct Divergence Analysis
================================================
The original live bot awarded +2.0 for `curr_hist > prev_hist` (rising histogram)
WITHOUT requiring `macd_line > sig_line`.

The backtester requires BOTH `ml > ms` AND `mh > 0` (which are equivalent).

The true incremental signals are those where:
  - EMA bull stack + regime
  - mh > prev_mh (rising histogram)
  - BUT ml < ms (MACD line BELOW signal — pre-crossover phase)

These would score +2.0 in the original live bot but 0 in the backtester.

This script quantifies this specific incremental set.
"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))
import numpy as np
import pandas as pd
from collections import defaultdict
import backtester as bt

WF_SPLIT = pd.Timestamp(bt.WF_SPLIT_DATE)

print("Loading data...")
bt.contrarian_monitor.load()
bt.execution_score.load()
bt.download_forex_data()
raw = bt.load_data()

all_data = {}
for sym, df in raw.items():
    try:
        all_data[sym] = bt.precompute(df, is_forex=(sym in bt.FOREX_SYMBOLS))
    except Exception:
        pass

tradeable = {"SPY": all_data["SPY"]}
for sym, df in all_data.items():
    if sym == "SPY" or sym in bt.FOREX_SYMBOLS:
        continue
    dv = df["dv_ma20"].dropna()
    if dv.empty or dv.median() < bt.MIN_DOLLAR_VOL:
        continue
    tradeable[sym] = df

spy_df = tradeable["SPY"]
spy_bull_map, spy_bear_map = bt.compute_spy_regime(spy_df)

print(f"Tradeable equities: {len(tradeable) - 1}")

# ── Count the "live-bot-only" incremental signals ─────────────────────────────
# Incremental = EMA bull + is_bull + mh rising + (ml < ms) — rising from negative

incremental_is  = 0
incremental_oos = 0
total_rising_is  = 0
total_rising_oos = 0

# Per-trade return for incremental signals
HOLD_DAYS   = 10
STOP_PCT    = 0.03
TARGET_PCT  = 0.12
SLIPPAGE    = 0.0005

incremental_rets_is  = []
incremental_rets_oos = []
gated_rets_is  = []
gated_rets_oos = []

for sym, df in tradeable.items():
    if sym == "SPY":
        continue
    cl   = df["Close"]
    mh   = df["macd_hist"]
    ml   = df["macd_line"]
    ms_  = df["macd_sig"]
    e20  = df["ema20"]
    e50  = df["ema50"]
    e200 = df["ema200"]

    prev_mh = mh.shift(1)
    is_bull_mask = pd.Series([spy_bull_map.get(ts, False) for ts in df.index], index=df.index)

    bull_ema = (e20 > e50) & (e50 > e200)
    valid_m  = ml.notna() & ms_.notna() & mh.notna() & prev_mh.notna()

    # Regime + EMA stack
    regime = bull_ema & is_bull_mask
    regime.iloc[:252] = False

    # Rising histogram (original live bot condition)
    mh_rising = valid_m & (mh > prev_mh)

    # Backtester gated (ml > ms, which equals mh > 0)
    ml_above = valid_m & (ml > ms_)

    # Incremental: rising but NOT above signal line (mh rising from negative)
    ml_below_rising = mh_rising & (ml <= ms_)

    # Final signals
    gated_signal      = regime & ml_above & mh_rising   # backtester
    incremental_signal = regime & ml_below_rising        # live-bot-only

    close_vals = cl.values

    for i, ts in enumerate(df.index):
        if not regime.iloc[i]:
            continue
        period = "is" if ts < WF_SPLIT else "oos"

        if mh_rising.iloc[i]:
            if period == "is":  total_rising_is  += 1
            else:               total_rising_oos += 1

        if incremental_signal.iloc[i]:
            if period == "is":  incremental_is  += 1
            else:               incremental_oos += 1

        def get_ret(sig):
            if not sig:
                return None
            entry_px = float(close_vals[i])
            stop   = entry_px * (1 - STOP_PCT)
            target = entry_px * (1 + TARGET_PCT)
            exit_px = float(close_vals[min(i + HOLD_DAYS, len(close_vals) - 1)])
            for j in range(i + 1, min(i + HOLD_DAYS + 1, len(close_vals))):
                px = float(close_vals[j])
                if px <= stop:   exit_px = stop;   break
                if px >= target: exit_px = target; break
            return (exit_px - entry_px) / entry_px - SLIPPAGE

        r_gate = get_ret(gated_signal.iloc[i])
        r_incr = get_ret(incremental_signal.iloc[i])
        if r_gate is not None:
            if period == "is":  gated_rets_is.append(r_gate)
            else:               gated_rets_oos.append(r_gate)
        if r_incr is not None:
            if period == "is":  incremental_rets_is.append(r_incr)
            else:               incremental_rets_oos.append(r_incr)

print()
print("=" * 70)
print("  INCREMENTAL SIGNAL ANALYSIS (mh rising from negative territory)")
print("=" * 70)
print(f"  Signals where mh rising AND ml < ms (live-bot-only, no vol gate):")
print(f"    IS  (1993-2014): {incremental_is:>8,} of {total_rising_is:>8,} rising signals "
      f"= {incremental_is/max(1,total_rising_is)*100:.1f}%")
print(f"    OOS (2014-2026): {incremental_oos:>8,} of {total_rising_oos:>8,} rising signals "
      f"= {incremental_oos/max(1,total_rising_oos)*100:.1f}%")

def summarize(rets, label):
    if not rets:
        print(f"  {label}: no data")
        return
    r = np.array(rets)
    ann = np.sqrt(252 / 10)
    wins = r[r > 0]
    loss = r[r < 0]
    sr   = r.mean() / r.std() * ann if r.std() > 0 else 0
    pf   = abs(wins.sum() / loss.sum()) if loss.sum() != 0 else 999
    print(f"  {label}:")
    print(f"    n={len(r):,}  win_rate={len(wins)/len(r)*100:.1f}%  "
          f"avg_ret={r.mean()*100:.2f}%  sharpe={sr:.2f}  pf={pf:.2f}")

print()
print("Return quality (gated signals = backtester definition):")
summarize(gated_rets_is,        "  IS  gated")
summarize(gated_rets_oos,       "  OOS gated")
print()
print("Return quality (incremental signals = live-bot-only):")
summarize(incremental_rets_is,  "  IS  incremental")
summarize(incremental_rets_oos, "  OOS incremental")

print()
print("Done.")
