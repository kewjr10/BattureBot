"""N-016 / N-017 / N-018 — SPY-RVOL volatility gates on SWING entries.

Measured on the REAL metrics (trade-level + SWING-sleeve + full-account portfolio
Sharpe) vs the reproducible A0 baseline (run_walkforward_comparison reference,
vol_filter=True). The mission-brief baseline "OOS Sharpe 2.99 / WR 71.8% / 440 trades"
is the known PHANTOM (real source-of-truth trade-level OOS Sharpe ~0.64) — acceptance
thresholds anchored to 2.99 are unmeetable; we report against the true baseline.

  N-016 hard gate     : block entries when SPY 20d rvol >= gate  (0.20/0.25/0.30)
  N-017 percentile    : block when SPY rvol 252d-rank >= gate    (0.60/0.70/0.80)
  N-018 RSI widening  : on high-vol days widen RSI band, don't block

Usage: python _wf_rvol.py
"""
import time
from datetime import date
import pandas as pd
import backtester as bt
from _wf_sweep import build_shared_prep, get_swing_cal, apply_rvol_gate, swing_subset
from _wf_portfolio import sleeve_metrics

t0 = time.time()
def log(m): print(f"[{time.time()-t0:6.1f}s] {m}", flush=True)
SPLIT = date.fromisoformat(bt.WF_SPLIT_DATE)
PROD = dict(vol_filter=True, rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL)


def metrics(shared, label, swing_cal, flags):
    prep = dict(tradeable=shared["tradeable"], ts_idx=shared["ts_idx"],
                spy_bull_map=shared["spy_bull_map"], spy_bear_map=shared["spy_bear_map"],
                spy_death=shared["spy_death"], hold_cal=shared["hold_cal"],
                moon_cal=shared["moon_cal"], swing_cal=swing_cal,
                div_cap_cal=shared["div_cap_cal"], div_data=shared["div_data"],
                trading_days=shared["trading_days"], wheel_cal=shared["wheel_cal"],
                spy_rvol_map=shared["spy_rvol_map"])
    r = bt._simulate_one(1_000.0, prep, flags)
    tr = swing_subset(r["all_trades"], SPLIT, None)
    n2022 = sum(1 for t in tr if t.entry_date and t.entry_date.year == 2022)
    m_tl  = bt.compute_trade_metrics(tr)
    m_slv = sleeve_metrics(r, SPLIT)
    m_acct = bt.portfolio_curve_metrics(r["daily_equity"], since=SPLIT)
    log(f"DONE {label} (n={m_tl['n']} n2022={n2022})")
    return (label, m_tl, m_slv, m_acct, n2022)


if __name__ == "__main__":
    shared = build_shared_prep()
    base_cal = get_swing_cal(shared, PROD)
    rows = []
    rows.append(metrics(shared, "BASELINE A0 (volF=T, no gate)", base_cal, {}))

    # N-016 hard rvol gate
    for g in (0.20, 0.25, 0.30):
        cal = apply_rvol_gate(base_cal, shared, rvol_gate=g)
        rows.append(metrics(shared, f"N-016 rvol<{g:.2f}", cal, {}))
    # N-017 percentile gate
    for g in (0.60, 0.70, 0.80):
        cal = apply_rvol_gate(base_cal, shared, rvol_pct_gate=g)
        rows.append(metrics(shared, f"N-017 rvol_pct<{g:.2f}", cal, {}))
    # N-018 regime-conditional RSI widening (custom calendar)
    cal_n018 = bt._build_swing_calendar(
        shared["tradeable"], shared["spy_bull_map"], shared["spy_bear_map"],
        shared["hold_dates_set"], vol_filter=True,
        rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL,
        rvol_widen_rsi=True, spy_rvol_map=shared["spy_rvol_map"], rvol_high_threshold=0.22)
    rows.append(metrics(shared, "N-018 RSI-widen hi-vol", cal_n018, {}))

    print("\n" + "=" * 112)
    print("N-016/17/18 SPY-RVOL GATES — OOS 2014-2026  vs REAL baseline (2.99 is phantom; ignore)")
    print("=" * 112)
    print(f"{'CONFIG':<30} {'TL_Shrp':>8} {'WR%':>6} {'Slv_Shrp':>9} "
          f"{'Acct_Shrp':>10} {'Acct_MDD':>9} {'n':>5} {'n2022':>6}")
    print("-" * 112)
    for label, m_tl, m_slv, m_acct, n2022 in rows:
        print(f"{label:<30} {m_tl['sharpe']:>8.2f} {m_tl['win_rate']:>5.1f}% "
              f"{m_slv['sharpe']:>9.2f} {m_acct['sharpe']:>10.2f} "
              f"{m_acct['max_drawdown_pct']:>8.1f}% {m_tl['n']:>5} {n2022:>6}")
    print("=" * 112)
