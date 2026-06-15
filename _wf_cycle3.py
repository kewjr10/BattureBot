"""Cycle 3 — SWING take-profit structure sweep on the C1 base (noVF + staged).
Tighter TPs raise per-trade consistency (mu/RMS) and recycle capital faster
(more trades). Defaults (0.06/0.12) reproduce C1=2.13."""
import _wf_sweep as H
import backtester as bt

NOVF = dict(vol_filter=False, rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL)
def st(partial, full):
    return {"staged_exits": True, "swing_partial_pct": partial, "swing_full_pct": full}

CONFIGS = [
    ("F0 ref 6/12 (=C1)",   NOVF, st(0.06, 0.12), {}),
    ("F1 4/8",              NOVF, st(0.04, 0.08), {}),
    ("F2 5/10",             NOVF, st(0.05, 0.10), {}),
    ("F3 6/10 cap-runner",  NOVF, st(0.06, 0.10), {}),
    ("F4 4/6",              NOVF, st(0.04, 0.06), {}),
    ("F5 3/6 ultra-tight",  NOVF, st(0.03, 0.06), {}),
    ("F6 5/8",              NOVF, st(0.05, 0.08), {}),
    ("F7 8/12 late-partial",NOVF, st(0.08, 0.12), {}),
    ("F8 4/10",             NOVF, st(0.04, 0.10), {}),
]

if __name__ == "__main__":
    H.main(CONFIGS)
