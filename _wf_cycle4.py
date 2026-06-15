"""Cycle 4 — measure the TRUE run_backtest production config (with score_sizing)
and isolate the cleanest single production change. run_backtest uses constants:
SWING_VOL_FILTER=True, PF_STAGED_EXITS=True, PF_ATR_STOP=True, PF_SCORE_SIZING=True.
The WF-comparison '0.64 baseline' instead used default (no-flag) exits, so it is
NOT the live config. This pins the real before/after."""
import _wf_sweep as H
import backtester as bt

PROD = dict(vol_filter=True,  rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL)
NOVF = dict(vol_filter=False, rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL)

FULL = {"staged_exits": True, "atr_stop": True, "score_sizing": True}   # run_backtest prod flags
def merge(d, **kw):
    x = dict(d); x.update(kw); return x

CONFIGS = [
    ("P  TRUE prod (volF=T staged+atr+ss)",  PROD, FULL, {}),
    ("Q1 drop-vol (volF=F staged+atr+ss)",   NOVF, FULL, {}),
    ("Q2 drop-vol+atr (volF=F staged+ss)",   NOVF, merge(FULL, atr_stop=False), {}),
    ("Q3 drop-vol+ss (volF=F staged+atr)",   NOVF, merge(FULL, score_sizing=False), {}),
    ("C1 pure (volF=F staged only)",         NOVF, {"staged_exits": True}, {}),
    ("C1+ss (volF=F staged+ss)",             NOVF, {"staged_exits": True, "score_sizing": True}, {}),
    ("P-noVF-noatr-noss == C1",              NOVF, {"staged_exits": True}, {}),
]

if __name__ == "__main__":
    H.main(CONFIGS)
