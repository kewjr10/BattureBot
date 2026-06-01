"""
STAGING DRIVER — ADX direction & MIN_SCORE sweep (does NOT modify production files).

Answers two coordinator decisions on out-of-sample (post-2014-01-01) walk-forward data:
  1. SWING ADX regime: trend-following (ADX>25) vs BB mean-reversion (ADX<20)
  2. SWING MIN_SCORE threshold: 9.0 (live) vs 8.0 vs 7.0

Method: reuse backtester.py's data prep, indicator precompute, HOLD/MOON calendars,
SPY regime, and _simulate_one engine. Only two things are overridden per run:
  - the SWING entry calendar (rebuilt with a configurable ADX condition), and
  - backtester.SWING_MIN_SCORE (the conf_score entry gate, read as a module global).

Run fully offline (yfinance disabled) for determinism. Dividend handling is therefore
identical ({}) across every combo, so the SWING-layer comparison is apples-to-apples.
"""
import sys
from collections import defaultdict
from datetime import date
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

import backtester as bt

# Dividends ENABLED (uses local _dividends.csv caches) so the equity path — and
# therefore SWING trade selection via the MAX_EQUITY_USE allocation gate — matches
# the production walk-forward (edge_expansion_results.txt). Forex is simply absent
# (no forex CSVs / not added to tradeable), matching the production equities run.

SPLIT = date.fromisoformat(bt.WF_SPLIT_DATE)   # 2014-01-01
START = date.fromisoformat(bt.START_DATE)

# Production PF flags (same as live run_backtest)
PF_FLAGS = dict(
    staged_exits    = bt.PF_STAGED_EXITS,
    atr_stop        = bt.PF_ATR_STOP,
    graduated_trail = bt.PF_GRAD_TRAIL,
    score_sizing    = bt.PF_SCORE_SIZING,
)


def build_swing_calendar(tradeable, spy_bull_map, spy_bear_map, hold_dates_set,
                         adx_thr, adx_above, vol_filter, rsi_buy, rsi_sell):
    """Faithful copy of bt._build_swing_calendar with a configurable ADX regime.

    adx_above=True  -> trending = ADX > adx_thr   (trend-following, production)
    adx_above=False -> trending = ADX < adx_thr   (BB mean-reversion regime)
    Every other gate (EMA alignment, MACD, RSI, volume, SPY regime, 252-bar warmup)
    is identical to production.
    """
    swing_cal: Dict[pd.Timestamp, List[Tuple[str, str, float, float, float]]] = defaultdict(list)
    for sym, df in tradeable.items():
        if sym == "SPY":
            continue
        cl   = df["Close"]; adx = df["ADX"]; rsi = df["RSI"]
        mh   = df["macd_hist"]; ml = df["macd_line"]; ms = df["macd_sig"]
        e20  = df["ema20"]; e50 = df["ema50"]; e200 = df["ema200"]
        prev_mh = mh.shift(1)

        bull_ema = (e20 > e50) & (e50 > e200)
        bear_ema = (e20 < e50) & (e50 < e200)
        macd_bull = ml.notna() & ms.notna() & mh.notna() & prev_mh.notna() & (ml > ms) & (mh > 0) & (mh > prev_mh)
        macd_bear = ml.notna() & ms.notna() & mh.notna() & prev_mh.notna() & (ml < ms) & (mh < 0) & (mh < prev_mh)

        if adx_above:
            trending = adx.notna() & (adx > adx_thr)
        else:
            trending = adx.notna() & (adx < adx_thr)

        rsi_bull_ok = rsi.notna() & (rsi >= rsi_buy) & (rsi <= 70)
        rsi_bear_ok = rsi.notna() & (rsi >= 30) & (rsi <= rsi_sell)

        if sym not in bt.FOREX_SYMBOLS and vol_filter:
            vr = df["VolRatio"]; vol_ok = vr.notna() & (vr >= 1.5)
        else:
            vol_ok = pd.Series(True, index=df.index)

        buy_sig  = bull_ema & macd_bull & trending & rsi_bull_ok & vol_ok
        sell_sig = bear_ema & macd_bear & trending & rsi_bear_ok & vol_ok
        buy_sig.iloc[:252]  = False
        sell_sig.iloc[:252] = False

        sym_hold_dates = hold_dates_set.get(sym, set())
        for i, ts in enumerate(df.index):
            if ts in sym_hold_dates:
                continue
            is_bull = spy_bull_map.get(ts, False)
            is_bear = spy_bear_map.get(ts, False)
            conf_val = (float(df["confluence"].iloc[i])
                        if "confluence" in df.columns and np.isfinite(df["confluence"].iloc[i])
                        else 0.0)
            entry_px = float(cl.iloc[i])
            if buy_sig.iloc[i] and is_bull:
                swing_cal[ts].append((sym, "BUY",  round(entry_px * 0.97, 4), round(entry_px * 1.12, 4), conf_val))
            elif sell_sig.iloc[i] and is_bear:
                swing_cal[ts].append((sym, "SELL", round(entry_px * 0.88, 4), round(entry_px * 1.03, 4), conf_val))
    return swing_cal


def build_prep_base():
    """One-time heavy prep shared by every combo (everything except swing_cal)."""
    raw = bt.load_data()
    assert "SPY" in raw, "SPY.csv missing"

    all_data = {}
    for sym, df in raw.items():
        try:
            all_data[sym] = bt.precompute(df, is_forex=(sym in bt.FOREX_SYMBOLS))
        except Exception:
            pass

    tradeable = {"SPY": all_data["SPY"]}
    for sym, df in all_data.items():
        if sym == "SPY" or sym in bt.FOREX_SYMBOLS:
            continue
        dv = df["dv_ma20"].dropna()
        if dv.empty or dv.median() < bt.MIN_DOLLAR_VOL:
            continue
        tradeable[sym] = df

    spy_df = tradeable["SPY"]
    spy_bull_map, spy_bear_map = bt.compute_spy_regime(spy_df)
    spy_e50  = spy_df["Close"].ewm(span=50,  adjust=False).mean()
    spy_e200 = spy_df["Close"].ewm(span=200, adjust=False).mean()
    spy_death = {ts: bool(spy_e50[ts] < spy_e200[ts])
                 for ts in spy_df.index
                 if np.isfinite(spy_e50[ts]) and np.isfinite(spy_e200[ts])}
    ts_idx = {sym: {ts: i for i, ts in enumerate(df.index)} for sym, df in tradeable.items()}

    equity_syms = [s for s in tradeable if s != "SPY" and s not in bt.FOREX_SYMBOLS]
    div_data = bt.load_all_dividends(equity_syms)   # cached _dividends.csv files

    hold_cal = defaultdict(list)
    for sym, df in tradeable.items():
        if sym == "SPY":
            continue
        for ts, sig in bt._scan_hold_signals(sym, df):
            hold_cal[ts].append((sym, sig.score))

    moon_cal = defaultdict(list)
    for sym, df in tradeable.items():
        if sym == "SPY" or sym in bt.FOREX_SYMBOLS:
            continue
        conf = df["confluence"]
        for i, ts in enumerate(df.index):
            v = conf.iloc[i]
            if np.isfinite(v) and v >= bt.MOON_SCORE_MIN:
                moon_cal[ts].append((float(v), sym))
    for ts in moon_cal:
        moon_cal[ts].sort(reverse=True)

    hold_dates_set = defaultdict(set)
    for ts, entries in hold_cal.items():
        for sym, _ in entries:
            hold_dates_set[sym].add(ts)

    trading_days = spy_df.index[spy_df.index >= pd.Timestamp(bt.START_DATE)]
    div_cap_cal = bt._build_div_capture_calendar(
        tradeable, ts_idx, spy_bull_map, div_data, trading_days)

    return dict(
        tradeable=tradeable, ts_idx=ts_idx,
        spy_bull_map=spy_bull_map, spy_bear_map=spy_bear_map, spy_death=spy_death,
        hold_cal=hold_cal, moon_cal=moon_cal,
        hold_dates_set=hold_dates_set, div_data=div_data, div_cap_cal=div_cap_cal,
        trading_days=trading_days,
    )


def oos_swing_metrics(all_trades):
    """Scale-invariant SWING metrics for OOS (entry_date >= split)."""
    sub = [t for t in all_trades
           if t.layer == "SWING" and t.entry_date and t.entry_date >= SPLIT]
    m = bt.compute_trade_metrics(sub)
    # compounded OOS total return from equal-weight per-trade % returns (scale-invariant)
    rets = sorted(
        [(t.exit_date or t.entry_date, t.pnl / t.position_dollar)
         for t in sub if t.position_dollar and t.position_dollar > 0],
        key=lambda x: x[0],
    )
    comp = 1.0
    for _, r in rets:
        comp *= (1.0 + r)
    m["oos_total_return_pct"] = (comp - 1.0) * 100.0
    return m


def is_swing_metrics(all_trades):
    sub = [t for t in all_trades
           if t.layer == "SWING" and t.entry_date and t.entry_date < SPLIT]
    return bt.compute_trade_metrics(sub)


def run():
    print("Building shared prep (offline, ~1000 symbols)…", flush=True)
    base = build_prep_base()
    tradeable     = base["tradeable"]
    spy_bull_map  = base["spy_bull_map"]
    spy_bear_map  = base["spy_bear_map"]
    hold_dates_set = base["hold_dates_set"]
    print(f"Tradeable equities: {len(tradeable)-1}", flush=True)

    # Combo definitions: (label, adx_thr, adx_above, min_score)
    combos = [
        ("BASELINE  ADX>25 / MIN 9.0 (live/trend)", 25.0, True,  9.0),
        ("BB        ADX<20 / MIN 9.0 (mean-rev)",   20.0, False, 9.0),
        ("TREND     ADX>25 / MIN 8.0",              25.0, True,  8.0),
        ("TREND     ADX>25 / MIN 7.0 (coord pref)", 25.0, True,  7.0),
    ]

    # Cache swing calendars keyed by (adx_thr, adx_above) so we don't rebuild
    cal_cache = {}
    results = []
    for label, adx_thr, adx_above, min_score in combos:
        key = (adx_thr, adx_above)
        if key not in cal_cache:
            print(f"Building SWING calendar for ADX {'>' if adx_above else '<'} {adx_thr}…", flush=True)
            cal_cache[key] = build_swing_calendar(
                tradeable, spy_bull_map, spy_bear_map, hold_dates_set,
                adx_thr=adx_thr, adx_above=adx_above,
                vol_filter=bt.SWING_VOL_FILTER,
                rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL,
            )
        swing_cal = cal_cache[key]
        n_sig_days = len(swing_cal)

        prep = dict(
            tradeable=tradeable, ts_idx=base["ts_idx"],
            spy_bull_map=spy_bull_map, spy_bear_map=spy_bear_map, spy_death=base["spy_death"],
            hold_cal=base["hold_cal"], moon_cal=base["moon_cal"], swing_cal=swing_cal,
            div_cap_cal=base["div_cap_cal"], div_data=base["div_data"],
            trading_days=base["trading_days"],
        )

        bt.SWING_MIN_SCORE = min_score   # monkeypatch the entry gate
        print(f"Running sim: {label}  (signal days={n_sig_days:,})…", flush=True)
        r = bt._simulate_one(1_000.0, prep, flags=PF_FLAGS)

        oos = oos_swing_metrics(r["all_trades"])
        iss = is_swing_metrics(r["all_trades"])
        results.append((label, adx_thr, adx_above, min_score, n_sig_days, iss, oos))

    # ── Report ──────────────────────────────────────────────────────────────
    out = []
    def w(s=""):
        out.append(s); print(s, flush=True)

    SEP = "=" * 100
    w(); w(SEP)
    w("  SWING ADX-DIRECTION & MIN_SCORE SWEEP — WALK-FORWARD OOS (post 2014-01-01)")
    w(f"  Engine : backtester.py _simulate_one  |  seed $1,000  |  PF flags = production (all on)")
    w(f"  Split  : {bt.WF_SPLIT_DATE}  |  dividends ON (cached)  |  SWING-layer scale-invariant metrics")
    w(SEP)
    w()
    hdr = f"  {'Combo':<42} {'SigDays':>8} {'OOS n':>7} {'OOS Sharpe':>11} {'OOS PF':>8} {'OOS Win%':>9} {'AvgWin%':>9} {'AvgLoss%':>9} {'OOS MaxDD%':>11}"
    w(hdr)
    w("  " + "-" * (len(hdr) - 2))
    for label, adx_thr, adx_above, min_score, nsig, iss, oos in results:
        pf = oos["profit_factor"]
        pf_s = f"{pf:>8.2f}" if pf < 999 else f"{'inf':>8}"
        w(f"  {label:<42} {nsig:>8,} {oos['n']:>7,} {oos['sharpe']:>11.3f} {pf_s} "
          f"{oos['win_rate']:>8.1f}% {oos['avg_win_pct']:>8.2f}% {oos['avg_loss_pct']:>8.2f}% {oos['max_drawdown_pct']:>10.1f}%")

    w()
    w("  In-sample (1993–2013) SWING Sharpe, for reference:")
    for label, adx_thr, adx_above, min_score, nsig, iss, oos in results:
        w(f"    {label:<42} IS n={iss['n']:>6,}  IS Sharpe={iss['sharpe']:>7.3f}  IS PF={iss['profit_factor']:>6.2f}")
    w()

    # ── Verdicts ──────────────────────────────────────────────────────────────
    base_sharpe = results[0][6]["sharpe"]
    bb_sharpe   = results[1][6]["sharpe"]
    s8          = results[2][6]["sharpe"]
    s7          = results[3][6]["sharpe"]

    w(SEP)
    w("  DECISION 1 — SWING ADX DIRECTION")
    w(SEP)
    trend_wins = base_sharpe >= bb_sharpe
    w(f"    Trend (ADX>25) OOS Sharpe : {base_sharpe:.3f}")
    w(f"    BB    (ADX<20) OOS Sharpe : {bb_sharpe:.3f}")
    w(f"    WINNER: {'TREND-FOLLOWING (ADX>25)' if trend_wins else 'BB MEAN-REVERSION (ADX<20)'}  "
      f"(delta = {base_sharpe - bb_sharpe:+.3f} in favor of {'trend' if trend_wins else 'BB'})")
    w()
    w(SEP)
    w("  DECISION 2 — MIN_SCORE THRESHOLD (ADX>25 trend regime)")
    w(SEP)
    w(f"    MIN 9.0 (baseline) OOS Sharpe : {base_sharpe:.3f}")
    w(f"    MIN 8.0            OOS Sharpe : {s8:.3f}   (delta vs base {s8 - base_sharpe:+.3f})")
    w(f"    MIN 7.0            OOS Sharpe : {s7:.3f}   (delta vs base {s7 - base_sharpe:+.3f})")
    best_label = max(
        [("9.0", base_sharpe), ("8.0", s8), ("7.0", s7)], key=lambda x: x[1]
    )
    go = (s7 > base_sharpe)
    w()
    w(f"    Best MIN_SCORE by OOS Sharpe : {best_label[0]} (Sharpe {best_label[1]:.3f})")
    w(f"    MIN_SCORE 7.0 recommendation : {'GO' if go else 'NO-GO'} "
      f"(7.0 Sharpe {s7:.3f} {'>' if go else '<='} baseline {base_sharpe:.3f})")
    w(SEP)

    with open("_adx_minscore_sweep_results.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(out))


if __name__ == "__main__":
    run()
