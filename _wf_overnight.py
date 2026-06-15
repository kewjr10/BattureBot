"""Overnight P2+P3 sweep on the portfolio metric (2026-06-15).

P2 forex sleeve own-regime gate: C1 + forex_own_regime, FX TP scaled to FX vol.
P3 frequency: SWING_MAX (concurrency) and SWING_MIN_SCORE (2nd-tier proxy) levers,
   re-judged on the corrected SWING-sleeve + full-account portfolio Sharpe.

Reuses _wf_sweep prep (load+precompute once) and _wf_portfolio metrics.
Usage: python _wf_overnight.py
"""
import time
from datetime import date
import pandas as pd
import backtester as bt
from _wf_sweep import build_shared_prep, get_swing_cal, swing_subset
from _wf_portfolio import sleeve_metrics

t0 = time.time()
def log(m): print(f"[{time.time()-t0:6.1f}s] {m}", flush=True)
SPLIT = date.fromisoformat(bt.WF_SPLIT_DATE)


def run(shared, label, cal_kwargs, flags, swing_max=None, min_score=None):
    swing_cal = get_swing_cal(shared, cal_kwargs)
    prep = dict(tradeable=shared["tradeable"], ts_idx=shared["ts_idx"],
                spy_bull_map=shared["spy_bull_map"], spy_bear_map=shared["spy_bear_map"],
                spy_death=shared["spy_death"], hold_cal=shared["hold_cal"],
                moon_cal=shared["moon_cal"], swing_cal=swing_cal,
                div_cap_cal=shared["div_cap_cal"], div_data=shared["div_data"],
                trading_days=shared["trading_days"], wheel_cal=shared["wheel_cal"],
                spy_rvol_map=shared["spy_rvol_map"])
    sv_max, sv_min = bt.SWING_MAX, bt.SWING_MIN_SCORE
    try:
        if swing_max is not None: bt.SWING_MAX = swing_max
        if min_score is not None: bt.SWING_MIN_SCORE = min_score
        r = bt._simulate_one(1_000.0, prep, flags)
    finally:
        bt.SWING_MAX, bt.SWING_MIN_SCORE = sv_max, sv_min
    swing_tr = swing_subset(r["all_trades"], SPLIT, None)
    n_fx = sum(1 for t in swing_tr if t.symbol in bt.FOREX_SYMBOLS)
    m_tl   = bt.compute_trade_metrics(swing_tr)
    m_slv  = sleeve_metrics(r, SPLIT)
    m_acct = bt.portfolio_curve_metrics(r["daily_equity"], since=SPLIT)
    log(f"DONE {label}  (n={m_tl['n']} fx={n_fx})")
    return (label, m_tl, m_slv, m_acct, n_fx)


if __name__ == "__main__":
    NOVF = dict(vol_filter=False, rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL)
    C1   = {"staged_exits": True}
    # forex_own_regime must be in BOTH the calendar kwargs and the sim flags.
    def novf_fx(): return dict(NOVF, forex_own_regime=True)

    shared = build_shared_prep()
    rows = []
    # ---- baseline ----
    rows.append(run(shared, "C1 baseline (noVF+staged)", NOVF, C1))
    # ---- P2: forex own-regime, FX TP scale sweep ----
    rows.append(run(shared, "P2 C1+FX own-regime TP=1.0", novf_fx(), dict(C1, forex_own_regime=True, fx_tp_scale=1.0)))
    rows.append(run(shared, "P2 C1+FX own-regime TP=0.5", novf_fx(), dict(C1, forex_own_regime=True, fx_tp_scale=0.5)))
    rows.append(run(shared, "P2 C1+FX own-regime TP=0.25", novf_fx(), dict(C1, forex_own_regime=True, fx_tp_scale=0.25)))
    # ---- P3: concurrency ----
    rows.append(run(shared, "P3 C1 SWING_MAX=4", NOVF, C1, swing_max=4))
    rows.append(run(shared, "P3 C1 SWING_MAX=5", NOVF, C1, swing_max=5))
    # ---- P3: lower score threshold (2nd-tier proxy) ----
    rows.append(run(shared, "P3 C1 MIN_SCORE=7.0", NOVF, C1, min_score=7.0))
    rows.append(run(shared, "P3 C1 MIN_SCORE=6.5", NOVF, C1, min_score=6.5))
    # ---- P5: regime-adaptive (VIX-proxy) sizing on top of C1 ----
    rows.append(run(shared, "P5 C1 vol-target sizing", NOVF, dict(C1, vol_target_sizing=True)))
    rows.append(run(shared, "P5 C1 vol-target [0.5,2.0]", NOVF, dict(C1, vol_target_sizing=True, vol_size_hi=2.0)))

    print("\n" + "=" * 110)
    print("OVERNIGHT P2+P3 — OOS 2014-2026  (sleeve & account portfolio Sharpe are the decision metrics)")
    print("=" * 110)
    print(f"{'CONFIG':<32} {'TL_Shrp':>8} {'WR%':>6} {'Slv_Shrp':>9} {'Slv_MDD':>8} "
          f"{'Acct_Shrp':>10} {'Acct_MDD':>9} {'n':>5} {'fx':>4}")
    print("-" * 110)
    for label, m_tl, m_slv, m_acct, n_fx in rows:
        print(f"{label:<32} {m_tl['sharpe']:>8.2f} {m_tl['win_rate']:>5.1f}% "
              f"{m_slv['sharpe']:>9.2f} {m_slv['max_drawdown_pct']:>7.1f}% "
              f"{m_acct['sharpe']:>10.2f} {m_acct['max_drawdown_pct']:>8.1f}% "
              f"{m_tl['n']:>5} {n_fx:>4}")
    print("=" * 110)
