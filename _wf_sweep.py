"""Amortized walk-forward sweep harness.

Replicates run_walkforward_comparison() prep ONCE, then runs _simulate_one()
across many (flags, swing-calendar) configs, reporting SWING IS/OOS metrics for
each so we can iterate fast without re-precomputing indicators every cycle.

Source-of-truth metric: compute_trade_metrics over SWING trades, OOS = entry in
[WF_SPLIT_DATE, None). Identical to the official report (backtester.py:2038).

Usage: edit CONFIGS at bottom, then `python _wf_sweep.py`.
"""
import time, json, sys
from datetime import date
from collections import defaultdict
import numpy as np
import pandas as pd
import backtester as bt

t0 = time.time()
def log(m): print(f"[{time.time()-t0:6.1f}s] {m}", flush=True)

START_DATE   = bt.START_DATE
SPLIT        = date.fromisoformat(bt.WF_SPLIT_DATE)
START        = date.fromisoformat(START_DATE)
FOREX        = bt.FOREX_SYMBOLS


def build_shared_prep():
    """Everything that does NOT depend on the swing calendar / flags."""
    bt.contrarian_monitor.load()
    bt.execution_score.load()
    forex_loaded, _ = bt.download_forex_data()
    raw = bt.load_data()
    log(f"loaded {len(raw)} tickers")

    all_data = {}
    for sym, df in raw.items():
        try:
            all_data[sym] = bt.precompute(df, is_forex=(sym in FOREX))
        except Exception as e:
            pass
    log(f"precomputed {len(all_data)}")

    tradeable = {"SPY": all_data["SPY"]}
    for sym, df in all_data.items():
        if sym == "SPY" or sym in FOREX:
            continue
        dv = df["dv_ma20"].dropna()
        if dv.empty or dv.median() < bt.MIN_DOLLAR_VOL:
            continue
        tradeable[sym] = df
    for sym in forex_loaded:
        if sym in all_data:
            tradeable[sym] = all_data[sym]

    spy_df = tradeable["SPY"]
    spy_bull_map, spy_bear_map = bt.compute_spy_regime(spy_df)
    spy_e50  = spy_df["Close"].ewm(span=50,  adjust=False).mean()
    spy_e200 = spy_df["Close"].ewm(span=200, adjust=False).mean()
    spy_death = {ts: bool(spy_e50[ts] < spy_e200[ts]) for ts in spy_df.index
                 if np.isfinite(spy_e50[ts]) and np.isfinite(spy_e200[ts])}
    ts_idx = {sym: {ts: i for i, ts in enumerate(df.index)} for sym, df in tradeable.items()}

    equity_syms = [s for s in tradeable if s != "SPY" and s not in FOREX]
    div_data = bt.load_all_dividends(equity_syms)

    hold_cal = defaultdict(list)
    for sym, df in tradeable.items():
        if sym == "SPY":
            continue
        for ts, sig in bt._scan_hold_signals(sym, df):
            hold_cal[ts].append((sym, sig.score))

    moon_cal = defaultdict(list)
    for sym, df in tradeable.items():
        if sym == "SPY" or sym in FOREX:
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

    start_ts = pd.Timestamp(START_DATE)
    trading_days = spy_df.index[spy_df.index >= start_ts]
    div_cap_cal = bt._build_div_capture_calendar(tradeable, ts_idx, spy_bull_map, div_data, trading_days)
    wheel_cal = bt._build_wheel_calendar(tradeable, ts_idx)

    # SPY realized-vol regime maps (R-001 / R-002): proxy for VIX from Stooq SPY.
    spy_cl = spy_df["Close"]
    spy_logret = np.log(spy_cl / spy_cl.shift(1))
    spy_rvol20 = spy_logret.rolling(20, min_periods=15).std() * np.sqrt(252)
    spy_rvol_map = {ts: float(v) for ts, v in spy_rvol20.items() if np.isfinite(v)}
    spy_rvol_rank = spy_rvol20.rolling(252, min_periods=60).rank(pct=True)
    spy_rvol_rank_map = {ts: float(v) for ts, v in spy_rvol_rank.items() if np.isfinite(v)}
    log("shared prep complete")

    return dict(tradeable=tradeable, ts_idx=ts_idx, spy_bull_map=spy_bull_map,
                spy_bear_map=spy_bear_map, spy_death=spy_death, hold_cal=hold_cal,
                moon_cal=moon_cal, div_cap_cal=div_cap_cal, div_data=div_data,
                trading_days=trading_days, wheel_cal=wheel_cal,
                hold_dates_set=hold_dates_set,
                spy_rvol_map=spy_rvol_map, spy_rvol_rank_map=spy_rvol_rank_map)


_CAL_CACHE = {}
def get_swing_cal(shared, cal_kwargs, adx_break=None):
    key = json.dumps(cal_kwargs, sort_keys=True) + f"|adx={adx_break}"
    if key not in _CAL_CACHE:
        saved = bt.SWING_ADX_BREAK
        if adx_break is not None:
            bt.SWING_ADX_BREAK = adx_break
        try:
            _CAL_CACHE[key] = bt._build_swing_calendar(
                shared["tradeable"], shared["spy_bull_map"], shared["spy_bear_map"],
                shared["hold_dates_set"], **cal_kwargs)
        finally:
            bt.SWING_ADX_BREAK = saved
    return _CAL_CACHE[key]


def swing_subset(all_trades, since, until):
    return [t for t in all_trades if t.layer == "SWING"
            and (since is None or (t.entry_date and t.entry_date >= since))
            and (until is None or (t.entry_date and t.entry_date < until))]


def apply_rvol_gate(swing_cal, shared, rvol_gate=None, rvol_pct_gate=None):
    """Return a copy of swing_cal with signal dates removed when SPY realized-vol
    (absolute or rolling-percentile) is at/above the gate. Default-on-missing is
    permissive (assume low vol) so early history isn't blanket-dropped."""
    if rvol_gate is None and rvol_pct_gate is None:
        return swing_cal
    rmap = shared["spy_rvol_map"]
    pmap = shared["spy_rvol_rank_map"]
    out = {}
    for ts, sigs in swing_cal.items():
        if rvol_gate is not None and rmap.get(ts, 0.0) >= rvol_gate:
            continue
        if rvol_pct_gate is not None and pmap.get(ts, 0.0) >= rvol_pct_gate:
            continue
        out[ts] = sigs
    return out


def run_config(shared, cal_kwargs, flags, rvol_gate=None, rvol_pct_gate=None, adx_break=None):
    swing_cal = get_swing_cal(shared, cal_kwargs, adx_break)
    swing_cal = apply_rvol_gate(swing_cal, shared, rvol_gate, rvol_pct_gate)
    prep = dict(tradeable=shared["tradeable"], ts_idx=shared["ts_idx"],
                spy_bull_map=shared["spy_bull_map"], spy_bear_map=shared["spy_bear_map"],
                spy_death=shared["spy_death"], hold_cal=shared["hold_cal"],
                moon_cal=shared["moon_cal"], swing_cal=swing_cal,
                div_cap_cal=shared["div_cap_cal"], div_data=shared["div_data"],
                trading_days=shared["trading_days"], wheel_cal=shared["wheel_cal"])
    r = bt._simulate_one(1_000.0, prep, flags)
    m_is  = bt.compute_trade_metrics(swing_subset(r["all_trades"], START, SPLIT))
    m_oos = bt.compute_trade_metrics(swing_subset(r["all_trades"], SPLIT, None))
    return m_is, m_oos


def fmt(m):
    return (f"n={m['n']:>5} WR={m['win_rate']:>5.1f}% PF={min(m['profit_factor'],999):>6.2f} "
            f"AvgW={m['avg_win_pct']:>6.2f}% AvgL={m['avg_loss_pct']:>6.2f}% "
            f"Sharpe={m['sharpe']:>5.2f} MDD={m['max_drawdown_pct']:>6.1f}%")


def main(configs):
    shared = build_shared_prep()
    print("\n" + "=" * 100)
    print("WALK-FORWARD SWEEP — SWING layer, OOS = entry in [2014-01-01, end)")
    print("=" * 100)
    results = []
    for cfg in configs:
        label, cal_kwargs, flags = cfg[0], cfg[1], cfg[2]
        extra = cfg[3] if len(cfg) > 3 else {}
        m_is, m_oos = run_config(shared, cal_kwargs, flags,
                                 rvol_gate=extra.get("rvol_gate"),
                                 rvol_pct_gate=extra.get("rvol_pct_gate"),
                                 adx_break=extra.get("adx_break"))
        results.append((label, m_is, m_oos))
        log(f"DONE {label}")
        print(f"\n### {label}")
        print(f"  cal={cal_kwargs}  flags={flags}  extra={extra}")
        print(f"  IS  : {fmt(m_is)}")
        print(f"  OOS : {fmt(m_oos)}")
    print("\n" + "=" * 100)
    print(f"{'CONFIG':<40} {'OOS Sharpe':>11} {'OOS MDD':>9} {'OOS WR':>8} {'OOS n':>7} {'IS Sharpe':>10}")
    print("-" * 100)
    for label, m_is, m_oos in sorted(results, key=lambda x: -x[2]['sharpe']):
        print(f"{label:<40} {m_oos['sharpe']:>11.2f} {m_oos['max_drawdown_pct']:>8.1f}% "
              f"{m_oos['win_rate']:>7.1f}% {m_oos['n']:>7} {m_is['sharpe']:>10.2f}")
    print("=" * 100)
    return results


if __name__ == "__main__":
    PROD = dict(vol_filter=True,  rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL)
    NOVF = dict(vol_filter=False, rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL)
    CONFIGS = [
        # --- reference points ---
        ("A0 baseline prod (volF=T)",       PROD, {}),
        ("A1 no-volfilter (volF=F)",        NOVF, {}),
        # --- flag levers on prod ---
        ("B1 prod+staged",                  PROD, {"staged_exits": True}),
        ("B2 prod+atr",                     PROD, {"atr_stop": True}),
        ("B3 prod+staged+atr",              PROD, {"staged_exits": True, "atr_stop": True}),
        # --- flag levers on no-volfilter ---
        ("C1 noVF+staged",                  NOVF, {"staged_exits": True}),
        ("C2 noVF+atr",                     NOVF, {"atr_stop": True}),
        ("C3 noVF+staged+atr",              NOVF, {"staged_exits": True, "atr_stop": True}),
        # --- RVOL regime gate on no-volfilter (cut drawdown) ---
        ("D1 noVF rvol<0.25",               NOVF, {}, {"rvol_gate": 0.25}),
        ("D2 noVF rvol<0.20",               NOVF, {}, {"rvol_gate": 0.20}),
        ("D3 noVF rvol_pct<0.70",           NOVF, {}, {"rvol_pct_gate": 0.70}),
        ("D4 noVF+staged rvol<0.25",        NOVF, {"staged_exits": True}, {"rvol_gate": 0.25}),
        ("D5 noVF+staged+atr rvol<0.25",    NOVF, {"staged_exits": True, "atr_stop": True}, {"rvol_gate": 0.25}),
    ]
    main(CONFIGS)
