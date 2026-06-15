"""Cycle 2 — frequency/consistency levers on the C1 winner (noVF + staged_exits).
Goal: raise OOS Sharpe from 2.13 toward 3.0 by adding trade frequency (ADX/RSI
loosening) without collapsing per-trade consistency. Reuses _wf_sweep harness."""
import _wf_sweep as H
import backtester as bt

NOVF = dict(vol_filter=False, rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL)
def novf_rsi(buy, sell):
    return dict(vol_filter=False, rsi_buy=buy, rsi_sell=sell)

STAGED = {"staged_exits": True}

CONFIGS = [
    ("E0 C1 ref (adx25 rsi45/55)",        NOVF,             STAGED, {}),
    ("E1 adx22",                          NOVF,             STAGED, {"adx_break": 22.0}),
    ("E2 adx20",                          NOVF,             STAGED, {"adx_break": 20.0}),
    ("E3 adx18",                          NOVF,             STAGED, {"adx_break": 18.0}),
    ("E4 rsi40/60",                       novf_rsi(40, 60), STAGED, {}),
    ("E5 adx20 rsi40/60",                 novf_rsi(40, 60), STAGED, {"adx_break": 20.0}),
    ("E6 adx18 rsi40/60",                 novf_rsi(40, 60), STAGED, {"adx_break": 18.0}),
    ("E7 adx30 (tighten)",                NOVF,             STAGED, {"adx_break": 30.0}),
    ("E8 adx20 rvol<0.25",                NOVF,             STAGED, {"adx_break": 20.0, "rvol_gate": 0.25}),
    ("E9 adx20 rsi40/60 rvol<0.25",       novf_rsi(40, 60), STAGED, {"adx_break": 20.0, "rvol_gate": 0.25}),
]

if __name__ == "__main__":
    H.main(CONFIGS)
