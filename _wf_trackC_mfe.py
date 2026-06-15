"""Track C — MFE / peak-profit trailing stop sweep vs the fixed +12% full target.
Replaces the SWING full-target exit with a trail that gives back X% of max
favorable excursion. Baseline (mfe=0) = current fixed FULL_TARGET 12%.
Headline metric = avg per-trade return (net of sim fees) on the OOS SWING set;
also reports account portfolio Sharpe/CAGR. Live-equivalent config base."""
import time
from datetime import date
import numpy as np
import backtester as bt
from _wf_sweep import build_shared_prep, get_swing_cal, swing_subset
from _wf_portfolio import sleeve_metrics

t0 = time.time()
def log(m): print(f"[{time.time()-t0:6.1f}s] {m}", flush=True)
SPLIT = date.fromisoformat(bt.WF_SPLIT_DATE)
PROD = dict(vol_filter=True, rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL)
LIVE = {"staged_exits": True, "atr_stop": True, "score_sizing": True}


def run(shared, label, mfe):
    swing_cal = get_swing_cal(shared, PROD)
    prep = dict(tradeable=shared["tradeable"], ts_idx=shared["ts_idx"],
                spy_bull_map=shared["spy_bull_map"], spy_bear_map=shared["spy_bear_map"],
                spy_death=shared["spy_death"], hold_cal=shared["hold_cal"],
                moon_cal=shared["moon_cal"], swing_cal=swing_cal,
                div_cap_cal=shared["div_cap_cal"], div_data=shared["div_data"],
                trading_days=shared["trading_days"], wheel_cal=shared["wheel_cal"],
                spy_rvol_map=shared["spy_rvol_map"])
    flags = dict(LIVE, swing_mfe_trail=mfe)
    r = bt._simulate_one(1_000.0, prep, flags)
    tr = swing_subset(r["all_trades"], SPLIT, None)
    rets = [t.pnl / t.position_dollar for t in tr if t.position_dollar]
    avg_ret = float(np.mean(rets)) * 100 if rets else 0.0
    m_tl  = bt.compute_trade_metrics(tr)
    m_acct = bt.portfolio_curve_metrics(r["daily_equity"], since=SPLIT)
    # exit-reason mix to confirm the trail is actually firing
    reasons = {}
    for t in tr:
        reasons[t.exit_reason] = reasons.get(t.exit_reason, 0) + 1
    trail_n = reasons.get("SWING_MFE_TRAIL", 0)
    tgt_n   = reasons.get("SWING_TARGET", 0)
    log(f"DONE {label} (n={m_tl['n']} trail={trail_n} tgt={tgt_n})")
    return (label, m_tl, avg_ret, m_acct, trail_n, tgt_n)


if __name__ == "__main__":
    shared = build_shared_prep()
    rows = []
    rows.append(run(shared, "mfe=0 (fixed +12% target)", 0.0))
    for mfe in (0.10, 0.15, 0.20, 0.25):
        rows.append(run(shared, f"mfe trail {int(mfe*100)}%", mfe))

    print("\n" + "=" * 108)
    print("TRACK C — MFE TRAILING STOP vs FIXED +12% (OOS 2014-2026, live-equiv config)")
    print("Headline = AvgRet/trade; also account Sharpe/CAGR")
    print("=" * 108)
    print(f"{'CONFIG':<26} {'n':>5} {'WR%':>6} {'AvgRet/tr':>10} {'TL_Shrp':>8} "
          f"{'Acct_Shrp':>10} {'Acct_CAGR':>10} {'trail':>6} {'tgt':>5}")
    print("-" * 108)
    for label, m_tl, avg_ret, m_acct, trail_n, tgt_n in rows:
        print(f"{label:<26} {m_tl['n']:>5} {m_tl['win_rate']:>5.1f}% {avg_ret:>9.2f}% "
              f"{m_tl['sharpe']:>8.2f} {m_acct['sharpe']:>10.2f} {m_acct['cagr_pct']:>9.1f}% "
              f"{trail_n:>6} {tgt_n:>5}")
    print("=" * 108)
