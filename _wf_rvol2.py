"""N-016/N-017/N-018 (VOLUME-participation + ADX-RSI variants, 2026-06-15 re-issue).

These are DIFFERENT mechanics from the realized-vol gates already committed:
  N-016b: SPY relative-VOLUME gate — enter SWING only when SPY VolRatio > threshold.
  N-017b: per-SYMBOL relative-volume percentile — signal only when the name's VolRatio
          is in the top X% of its own trailing 60d distribution.
  N-018b: ADX-conditional RSI band — ADX>35 → RSI[30,70]; mid → [40,65]; ADX<25 → [45,60].

Run AFTER market close (stable data). Measured on the corrected metrics (trade-level +
SWING-sleeve + full-account portfolio Sharpe) vs the reproducible A0 baseline. The cited
2.99 baseline is the known phantom (real trade-level OOS ~0.64) — reported against the
real baseline. Usage: python _wf_rvol2.py
"""
import time
from datetime import date
import numpy as np
import pandas as pd
import backtester as bt
from _wf_sweep import build_shared_prep, get_swing_cal, swing_subset
from _wf_portfolio import sleeve_metrics

t0 = time.time()
def log(m): print(f"[{time.time()-t0:6.1f}s] {m}", flush=True)
SPLIT = date.fromisoformat(bt.WF_SPLIT_DATE)
PRODK = dict(vol_filter=True, rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL)


def build_cal(shared, **extra):
    return bt._build_swing_calendar(
        shared["tradeable"], shared["spy_bull_map"], shared["spy_bear_map"],
        shared["hold_dates_set"], vol_filter=True,
        rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL, **extra)


def metrics(shared, label, swing_cal, flags):
    prep = dict(tradeable=shared["tradeable"], ts_idx=shared["ts_idx"],
                spy_bull_map=shared["spy_bull_map"], spy_bear_map=shared["spy_bear_map"],
                spy_death=shared["spy_death"], hold_cal=shared["hold_cal"],
                moon_cal=shared["moon_cal"], swing_cal=swing_cal,
                div_cap_cal=shared["div_cap_cal"], div_data=shared["div_data"],
                trading_days=shared["trading_days"], wheel_cal=shared["wheel_cal"],
                spy_rvol_map=shared["spy_rvol_map"],
                spy_volratio_map=shared["spy_volratio_map"])
    r = bt._simulate_one(1_000.0, prep, flags)
    tr = swing_subset(r["all_trades"], SPLIT, None)
    avg_hold = float(np.mean([t.hold_days for t in tr])) if tr else 0.0
    m_tl  = bt.compute_trade_metrics(tr)
    m_slv = sleeve_metrics(r, SPLIT)
    m_acct = bt.portfolio_curve_metrics(r["daily_equity"], since=SPLIT)
    log(f"DONE {label} (n={m_tl['n']})")
    return (label, m_tl, m_slv, m_acct, avg_hold)


if __name__ == "__main__":
    shared = build_shared_prep()
    shared["spy_volratio_map"] = {
        ts: float(v) for ts, v in shared["tradeable"]["SPY"]["VolRatio"].items() if np.isfinite(v)}

    base_cal = get_swing_cal(shared, PRODK)
    rows = [metrics(shared, "BASELINE A0 (volF=T)", base_cal, {})]
    # N-016b SPY participation gate
    for g in (0.20, 0.25, 0.30):
        rows.append(metrics(shared, f"N-016 SPY vol>{g:.2f}", base_cal, {"spy_vol_gate": g}))
    # N-017b per-symbol volume percentile (custom calendars)
    for g in (0.60, 0.70, 0.80):
        cal = build_cal(shared, rvol_pctile_gate=g)
        rows.append(metrics(shared, f"N-017 sym volpct>={g:.2f}", cal, {}))
    # N-018b ADX-conditional RSI
    cal_adx = build_cal(shared, adx_cond_rsi=True)
    rows.append(metrics(shared, "N-018 ADX-cond RSI", cal_adx, {}))

    print("\n" + "=" * 104)
    print("N-016/17/18 VOLUME+ADX VARIANTS — OOS 2014-2026 vs REAL baseline (2.99=phantom)")
    print("=" * 104)
    print(f"{'CONFIG':<26} {'TL_Shrp':>8} {'WR%':>6} {'AvgHold':>8} {'Slv_Shrp':>9} "
          f"{'Acct_Shrp':>10} {'Acct_MDD':>9} {'n':>5}")
    print("-" * 104)
    for label, m_tl, m_slv, m_acct, avg_hold in rows:
        print(f"{label:<26} {m_tl['sharpe']:>8.2f} {m_tl['win_rate']:>5.1f}% {avg_hold:>7.1f}d "
              f"{m_slv['sharpe']:>9.2f} {m_acct['sharpe']:>10.2f} "
              f"{m_acct['max_drawdown_pct']:>8.1f}% {m_tl['n']:>5}")
    print("=" * 104)
