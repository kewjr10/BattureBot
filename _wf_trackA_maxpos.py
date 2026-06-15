"""Track A — MAX_POSITIONS (backtester SWING_MAX) sweep on the LIVE-equivalent
config, judged on the ACCOUNT portfolio Sharpe (the honest metric for a
compounding $91K account). Live config = vol_filter=True + staged + atr +
score_sizing (matches swing_trading_bot_v2 sizing tiers + PF_* constants).
Live effective cap = max_positions=5 (ctor default); class MAX_POSITIONS=3 is dead.
"""
import backtester as bt
from _wf_sweep import build_shared_prep
from _wf_overnight import run

if __name__ == "__main__":
    PROD = dict(vol_filter=True, rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL)
    LIVE = {"staged_exits": True, "atr_stop": True, "score_sizing": True}  # mirrors live bot

    shared = build_shared_prep()
    rows = []
    for sm in (3, 5, 6, 8, 10, 12):
        rows.append(run(shared, f"SWING_MAX={sm}", PROD, LIVE, swing_max=sm))

    print("\n" + "=" * 104)
    print("TRACK A — MAX_POSITIONS sweep, LIVE-equiv config (OOS 2014-2026)")
    print("Decision metric = Acct_Shrp (full-account portfolio Sharpe)")
    print("=" * 104)
    print(f"{'CONFIG':<16} {'TL_Shrp':>8} {'WR%':>6} {'Slv_Shrp':>9} {'Slv_MDD':>8} "
          f"{'Acct_Shrp':>10} {'Acct_MDD':>9} {'Acct_CAGR':>10} {'n':>5}")
    print("-" * 104)
    for label, m_tl, m_slv, m_acct, n_fx in rows:
        print(f"{label:<16} {m_tl['sharpe']:>8.2f} {m_tl['win_rate']:>5.1f}% "
              f"{m_slv['sharpe']:>9.2f} {m_slv['max_drawdown_pct']:>7.1f}% "
              f"{m_acct['sharpe']:>10.2f} {m_acct['max_drawdown_pct']:>8.1f}% "
              f"{m_acct['cagr_pct']:>9.1f}% {m_tl['n']:>5}")
    print("=" * 104)
