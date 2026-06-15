"""Portfolio equity-curve Sharpe — re-run C1 vs prod on the NEW metric.

Priority 1 of the 2026-06-15 overnight agenda. Reuses _wf_sweep's amortized prep
(load+precompute once) and runs each config through _simulate_one, then reports
three metrics side by side for OOS (entry/return in [WF_SPLIT_DATE, end)):

  1. trade-level Sharpe  — legacy compute_trade_metrics (exit-day-sum, ~2x low)
  2. SWING-sleeve Sharpe — portfolio_curve_metrics on the in-sim SWING value
                            curve (realized+unrealized), normalized by total
                            equity. Directly comparable to (1) but holding-period
                            / concurrency aware. THIS is the corrected SWING number.
  3. full-account Sharpe — portfolio_curve_metrics on the whole-account daily MTM
                            curve (all sleeves + cash drag). The real account Sharpe.

Usage: python _wf_portfolio.py
"""
import time
from datetime import date
import numpy as np
import pandas as pd
import backtester as bt
from _wf_sweep import build_shared_prep, get_swing_cal, swing_subset

t0 = time.time()
def log(m): print(f"[{time.time()-t0:6.1f}s] {m}", flush=True)

SPLIT = date.fromisoformat(bt.WF_SPLIT_DATE)
START = date.fromisoformat(bt.START_DATE)


def sleeve_metrics(r, since):
    """Sharpe/MDD for the SWING sleeve: daily sleeve $-value change normalized by
    prior-day total account equity (Sharpe is invariant to the base choice)."""
    sv = pd.Series(r["swing_value"]); eq = pd.Series(r["daily_equity"])
    sv.index = pd.to_datetime(sv.index); eq.index = pd.to_datetime(eq.index)
    sv = sv[~sv.index.duplicated(keep="last")].sort_index()
    eq = eq[~eq.index.duplicated(keep="last")].sort_index()
    common = sv.index.intersection(eq.index)
    sv, eq = sv[common], eq[common]
    ret = (sv.diff() / eq.shift(1)).dropna()
    ret = ret[ret.index >= pd.Timestamp(since)]
    if len(ret) < 2:
        return bt.portfolio_curve_metrics({})
    pseudo = (1.0 + ret).cumprod()
    return bt.portfolio_curve_metrics(pseudo)


def run(shared, label, cal_kwargs, flags):
    swing_cal = get_swing_cal(shared, cal_kwargs)
    prep = dict(tradeable=shared["tradeable"], ts_idx=shared["ts_idx"],
                spy_bull_map=shared["spy_bull_map"], spy_bear_map=shared["spy_bear_map"],
                spy_death=shared["spy_death"], hold_cal=shared["hold_cal"],
                moon_cal=shared["moon_cal"], swing_cal=swing_cal,
                div_cap_cal=shared["div_cap_cal"], div_data=shared["div_data"],
                trading_days=shared["trading_days"], wheel_cal=shared["wheel_cal"])
    r = bt._simulate_one(1_000.0, prep, flags)
    m_tl   = bt.compute_trade_metrics(swing_subset(r["all_trades"], SPLIT, None))
    m_slv  = sleeve_metrics(r, SPLIT)
    m_acct = bt.portfolio_curve_metrics(r["daily_equity"], since=SPLIT)
    log(f"DONE {label}")
    return label, m_tl, m_slv, m_acct


if __name__ == "__main__":
    PROD = dict(vol_filter=True,  rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL)
    NOVF = dict(vol_filter=False, rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL)
    shared = build_shared_prep()

    configs = [
        ("A0 official baseline (volF=T)",          PROD, {}),
        ("TRUE prod (volF=T staged+atr+sizing)",   PROD, {"staged_exits": True, "atr_stop": True, "score_sizing": True}),
        ("C1 (noVF + staged only)",                NOVF, {"staged_exits": True}),
    ]
    rows = [run(shared, *c) for c in configs]

    print("\n" + "=" * 104)
    print("PORTFOLIO EQUITY-CURVE SHARPE — OOS 2014-2026  (trade-level vs SWING-sleeve vs full-account)")
    print("=" * 104)
    hdr = (f"{'CONFIG':<38} {'TL_Shrp':>8} {'Slv_Shrp':>9} {'Slv_MDD':>8} "
           f"{'Acct_Shrp':>10} {'Acct_MDD':>9} {'Acct_CAGR':>10} {'n':>5}")
    print(hdr); print("-" * 104)
    for label, m_tl, m_slv, m_acct in rows:
        print(f"{label:<38} {m_tl['sharpe']:>8.2f} {m_slv['sharpe']:>9.2f} "
              f"{m_slv['max_drawdown_pct']:>7.1f}% {m_acct['sharpe']:>10.2f} "
              f"{m_acct['max_drawdown_pct']:>8.1f}% {m_acct['cagr_pct']:>9.1f}% {m_tl['n']:>5}")
    print("=" * 104)
