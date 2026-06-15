"""Final cycle — optimize the ACCOUNT Sharpe (the honest portfolio metric).

P1 revealed A0 (vol_filter=True, no staged exits) has account Sharpe 0.72 vs C1's
0.29 — i.e. C1's staged-exit consistency engine harms account compounding. This
sweep stacks the account-helping levers (forex own-regime, VIX-proxy sizing) onto
BOTH A0 and C1 to find the best full-account Sharpe.

Usage: python _wf_final.py
"""
import backtester as bt
from _wf_sweep import build_shared_prep
from _wf_overnight import run

if __name__ == "__main__":
    PROD = dict(vol_filter=True,  rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL)
    NOVF = dict(vol_filter=False, rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL)
    def fx(d):  return dict(d, forex_own_regime=True)

    shared = build_shared_prep()
    rows = []
    rows.append(run(shared, "A0 baseline (volF=T)", PROD, {}))
    rows.append(run(shared, "A0 + FX own-regime TP=1.0", fx(PROD), {"forex_own_regime": True, "fx_tp_scale": 1.0}))
    rows.append(run(shared, "A0 + vol-target sizing", PROD, {"vol_target_sizing": True}))
    rows.append(run(shared, "A0 + FX + vol-target", fx(PROD), {"forex_own_regime": True, "fx_tp_scale": 1.0, "vol_target_sizing": True}))
    rows.append(run(shared, "A0 staged + FX + vol-target", fx(PROD), {"staged_exits": True, "forex_own_regime": True, "fx_tp_scale": 1.0, "vol_target_sizing": True}))
    rows.append(run(shared, "C1 + FX + vol-target", fx(NOVF), {"staged_exits": True, "forex_own_regime": True, "fx_tp_scale": 1.0, "vol_target_sizing": True}))

    print("\n" + "=" * 110)
    print("FINAL — ACCOUNT-SHARPE OPTIMIZATION (OOS 2014-2026); account Sharpe is the decision metric)")
    print("=" * 110)
    print(f"{'CONFIG':<32} {'TL_Shrp':>8} {'WR%':>6} {'Slv_Shrp':>9} "
          f"{'Acct_Shrp':>10} {'Acct_MDD':>9} {'n':>5} {'fx':>4}")
    print("-" * 110)
    for label, m_tl, m_slv, m_acct, n_fx in sorted(rows, key=lambda x: -x[3]['sharpe']):
        print(f"{label:<32} {m_tl['sharpe']:>8.2f} {m_tl['win_rate']:>5.1f}% "
              f"{m_slv['sharpe']:>9.2f} {m_acct['sharpe']:>10.2f} "
              f"{m_acct['max_drawdown_pct']:>8.1f}% {m_tl['n']:>5} {n_fx:>4}")
    print("=" * 110)
