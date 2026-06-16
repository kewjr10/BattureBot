"""
_pead_marginal.py — validate PEAD against the LIVE additive scorer.

The live bot (swing_trading_bot_v2.scan_symbol) gates on the ADDITIVE
score_trending sum >= 7.80 (not the backtester's conjunctive all-gates calendar),
so PEAD's real effect is to admit BUY setups that score [7.30, 7.80) without PEAD
and clear 7.80 with it. This reconstructs the live additive 7-component score
over history (from backtester.precompute columns), isolates exactly those
NEWLY-ADMITTED entries, and measures their forward returns. This is the test the
conjunctive backtester A/B (_pead_ab.py) structurally cannot perform.

Run: python _pead_marginal.py
"""
from __future__ import annotations
from datetime import date

import numpy as np
import pandas as pd

import backtester as B
import swing_signals as S

OOS = pd.Timestamp("2014-01-01")
THR = 7.80
PEAD_W = S.PEAD_BONUS


def live_additive_score(df: pd.DataFrame) -> tuple:
    """Vectorized reconstruction of SignalScorer.score_trending's BUY 7-component
    additive score (macro bonuses excluded — they are contextual). Returns
    (base_score_array, bull_mask)."""
    cl = df["Close"].astype(float)
    e20, e50, e200 = df["ema20"], df["ema50"], df["ema200"]
    adx, rsi = df["ADX"], df["RSI"]
    ml, ms, mh = df["macd_line"], df["macd_sig"], df["macd_hist"]
    volratio = df["VolRatio"] if "VolRatio" in df else (df["Volume"] / df["VolMA20"])
    prev_mh = mh.shift(1)

    bull = (e20 > e50) & (e50 > e200)
    scr = pd.Series(0.0, index=df.index)
    scr += np.where(bull, 2.0, 0.0)                                            # EMA stack
    scr += np.where(bull & (ml > ms) & (mh > 0) & (mh > prev_mh), 2.0, 0.0)    # MACD
    scr += np.where(bull & (cl > e50), 1.5, 0.0)                               # price>EMA50
    scr += np.where(bull & (adx > 30), 1.0, 0.0)                               # ADX
    scr += np.where(bull & (volratio >= 1.5), 2.0, 0.0)                        # volume
    scr += np.where(bull & (rsi >= 45) & (rsi <= 70), 1.5, 0.0)               # RSI
    roc63 = cl / cl.shift(63) - 1.0
    scr += np.where(bull & (roc63 > 0), 1.0, 0.0)                             # 63d ROC
    return scr, bull


def main():
    raw = B.load_data()
    spy_bull_map, _ = B.compute_spy_regime(B.precompute(raw["SPY"]))

    rows = {"adm_full": [], "adm_oos": [], "live_full": [], "live_oos": []}
    n_admitted = n_live = 0
    for sym, df0 in raw.items():
        if sym == "SPY" or sym in B.FOREX_SYMBOLS:
            continue
        try:
            df = B.precompute(df0)
        except Exception:
            continue
        if len(df) < 260 or "ADX" not in df:
            continue
        base, bull = live_additive_score(df)
        pead = S.pead_uptrend_series(df).reindex(df.index).fillna(False)
        spy_ok = pd.Series([bool(spy_bull_map.get(ts, False)) for ts in df.index], index=df.index)
        fwd = df["Close"].astype(float).shift(-5) / df["Close"].astype(float) - 1.0
        oos = df.index >= OOS

        # NEWLY ADMITTED: BUY in SPY-bull, base in [7.30,7.80), PEAD lifts >=7.80
        admitted = bull & spy_ok & pead & (base < THR) & (base + PEAD_W >= THR) & fwd.notna()
        # Existing live BUY population for context (base already >= 7.80)
        live = bull & spy_ok & (base >= THR) & fwd.notna()

        rows["adm_full"].append(fwd[admitted].to_numpy())
        rows["adm_oos"].append(fwd[admitted & oos].to_numpy())
        rows["live_full"].append(fwd[live].to_numpy())
        rows["live_oos"].append(fwd[live & oos].to_numpy())
        n_admitted += int(admitted.sum()); n_live += int(live.sum())

    def rep(tag, arr):
        a = np.concatenate(arr) if arr else np.array([])
        a = a[np.isfinite(a)]
        if a.size == 0:
            print(f"  {tag:28s} n=0"); return
        t = a.mean() / (a.std(ddof=1) / np.sqrt(a.size)) if a.size > 1 and a.std() > 0 else float("nan")
        print(f"  {tag:28s} n={a.size:>6d}  mean={a.mean()*100:+.3f}%  med={np.median(a)*100:+.3f}%  "
              f"hit={np.mean(a>0)*100:4.1f}%  t={t:+.2f}")

    print(f"\nPEAD marginal entries admitted (signal-days): {n_admitted}  |  existing live BUY-days: {n_live}\n")
    print("Forward 5d return of NEWLY-ADMITTED PEAD entries (score lifted [7.30,7.80)->>=7.80):")
    rep("newly-admitted FULL", rows["adm_full"])
    rep("newly-admitted OOS", rows["adm_oos"])
    print("\nContext — existing live BUY population (base score >= 7.80):")
    rep("live-pop FULL", rows["live_full"])
    rep("live-pop OOS", rows["live_oos"])


if __name__ == "__main__":
    main()
