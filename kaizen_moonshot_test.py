"""
kaizen_moonshot_test.py — KAIZEN TEST HARNESS
==============================================
agent_moonshot 2026-05-28 — Task M-001

Tests MOON_SCORE_MIN at 8.5 (baseline), 8.0, and 9.0.
Computes metrics directly from _simulate_one() to work around a
NameError bug in backtester._append_scenario_detail (n vs len).
Results written to:
  backtest_moon_8.5.txt  (baseline)
  backtest_moon_8.0.txt
  backtest_moon_9.0.txt

Usage:
  python kaizen_moonshot_test.py [8.5|8.0|9.0]
  (pass score as argv[1]; if omitted, runs all three)
"""

import sys
import importlib
import logging
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger(__name__)

BT_DIR = Path(__file__).parent
START_DATE = "1993-01-01"


def compute_metrics(r: dict) -> dict:
    """Compute Sharpe, CAGR, max-drawdown and win-rate from _simulate_one output.
    Uses same formulas as backtester._append_scenario_detail."""
    all_trades = r["all_trades"]
    final_equity = r["final_equity"]
    equity_curve = r["equity_curve"]
    starting_cap = r["starting_capital"]

    if not all_trades:
        return dict(sharpe=0.0, cagr=0.0, max_dd=0.0, win_rate=0.0,
                    n_trades=0, moon_trades=0, moon_win_rate=0.0,
                    moon_pnl=0.0, moon_avg_pnl=0.0)

    df = pd.DataFrame([
        dict(
            layer=t.layer,
            pnl=t.pnl,
            hold_days=t.hold_days if t.hold_days is not None else 0,
        )
        for t in all_trades
    ])

    start_dt = date.fromisoformat(START_DATE)
    years = (date.today() - start_dt).days / 365.25

    cagr = ((final_equity / starting_cap) ** (1 / years) - 1) * 100 if years > 0 else 0.0

    eq_vals = [starting_cap] + [equity_curve[yr] for yr in sorted(equity_curve)]
    peak = eq_vals[0]; max_dd = 0.0
    for v in eq_vals:
        if v > peak: peak = v
        dd = (peak - v) / peak
        if dd > max_dd: max_dd = dd

    yr_rets = []; prev_eq = starting_cap
    for yr in sorted(equity_curve):
        eq = equity_curve[yr]; yr_rets.append(eq / prev_eq - 1); prev_eq = eq
    sharpe = (np.mean(yr_rets) / (np.std(yr_rets) + 1e-9)) if len(yr_rets) > 1 else 0.0

    wins_all = df[df["pnl"] > 0]
    win_rate = len(wins_all) / len(df) * 100 if len(df) > 0 else 0.0

    moon = df[df["layer"] == "MOONSHOT"]
    moon_wins = moon[moon["pnl"] > 0]
    moon_win_rate = len(moon_wins) / len(moon) * 100 if len(moon) > 0 else 0.0

    return dict(
        sharpe=round(sharpe, 4),
        cagr=round(cagr, 4),
        max_dd=round(max_dd * 100, 2),
        win_rate=round(win_rate, 2),
        n_trades=len(df),
        moon_trades=len(moon),
        moon_win_rate=round(moon_win_rate, 2),
        moon_pnl=round(moon["pnl"].sum(), 2) if len(moon) > 0 else 0.0,
        moon_avg_pnl=round(moon["pnl"].mean(), 2) if len(moon) > 0 else 0.0,
    )


def run_with_score(score_min: float) -> dict:
    """Reload backtester, patch MOON_SCORE_MIN, run simulation, return metrics."""
    log.info("=" * 60)
    log.info(f"KAIZEN TEST: MOON_SCORE_MIN = {score_min}")
    log.info("=" * 60)

    import backtester
    importlib.reload(backtester)

    # KAIZEN TEST PATCH — agent_moonshot 2026-05-28
    backtester.MOON_SCORE_MIN = score_min

    import contrarian_monitor, execution_score
    contrarian_monitor.load()
    execution_score.load()

    forex_loaded, _ = backtester.download_forex_data()
    raw = backtester.load_data()

    log.info("Precomputing indicators...")
    all_data = {}
    for sym, df in raw.items():
        try:
            all_data[sym] = backtester.precompute(df, is_forex=(sym in backtester.FOREX_SYMBOLS))
        except Exception as e:
            pass

    tradeable = {"SPY": all_data["SPY"]}
    for sym, df in all_data.items():
        if sym == "SPY" or sym in backtester.FOREX_SYMBOLS:
            continue
        dv = df["dv_ma20"].dropna()
        if dv.empty or dv.median() < backtester.MIN_DOLLAR_VOL:
            continue
        tradeable[sym] = df
    for sym in forex_loaded:
        if sym in all_data:
            tradeable[sym] = all_data[sym]

    spy_df = tradeable["SPY"]
    spy_bull_map, spy_bear_map = backtester.compute_spy_regime(spy_df)
    spy_e50  = spy_df["Close"].ewm(span=50,  adjust=False).mean()
    spy_e200 = spy_df["Close"].ewm(span=200, adjust=False).mean()
    spy_death = {ts: bool(spy_e50[ts] < spy_e200[ts])
                 for ts in spy_df.index
                 if np.isfinite(spy_e50[ts]) and np.isfinite(spy_e200[ts])}

    ts_idx = {sym: {ts: i for i, ts in enumerate(df.index)}
              for sym, df in tradeable.items()}

    equity_syms = [s for s in tradeable if s != "SPY" and s not in backtester.FOREX_SYMBOLS]
    div_data = backtester.load_all_dividends(equity_syms)

    log.info("Scanning HOLD signals...")
    hold_cal = defaultdict(list)
    for sym, df in tradeable.items():
        if sym == "SPY": continue
        for ts, sig in backtester._scan_hold_signals(sym, df):
            hold_cal[ts].append((sym, sig.score))

    log.info(f"HOLD signal days: {len(hold_cal):,}")
    log.info("Scanning MOONSHOT signals...")
    moon_cal = defaultdict(list)
    for sym, df in tradeable.items():
        if sym == "SPY" or sym in backtester.FOREX_SYMBOLS: continue
        conf = df["confluence"]
        for i, ts in enumerate(df.index):
            v = conf.iloc[i]
            if np.isfinite(v) and v >= score_min:
                moon_cal[ts].append((float(v), sym))
    for ts in moon_cal:
        moon_cal[ts].sort(reverse=True)
    log.info(f"MOONSHOT signal days: {len(moon_cal):,}")

    log.info("Scanning SWING signals...")
    hold_dates_set = defaultdict(set)
    for ts, entries in hold_cal.items():
        for sym, _ in entries:
            hold_dates_set[sym].add(ts)
    swing_cal = backtester._build_swing_calendar(
        tradeable, spy_bull_map, spy_bear_map, hold_dates_set,
        vol_filter=backtester.SWING_VOL_FILTER,
    )
    log.info(f"SWING signal days: {len(swing_cal):,}")

    start_ts = pd.Timestamp(START_DATE)
    trading_days = spy_df.index[spy_df.index >= start_ts]
    div_cap_cal = backtester._build_div_capture_calendar(
        tradeable, ts_idx, spy_bull_map, div_data, trading_days)

    prep = dict(
        tradeable=tradeable, ts_idx=ts_idx,
        spy_bull_map=spy_bull_map, spy_bear_map=spy_bear_map, spy_death=spy_death,
        hold_cal=hold_cal, moon_cal=moon_cal, swing_cal=swing_cal,
        div_cap_cal=div_cap_cal, div_data=div_data,
        trading_days=trading_days,
    )

    pf_flags = dict(
        staged_exits=backtester.PF_STAGED_EXITS,
        atr_stop=backtester.PF_ATR_STOP,
        graduated_trail=backtester.PF_GRAD_TRAIL,
        score_sizing=backtester.PF_SCORE_SIZING,
    )

    # Run $1,000 scenario (canonical KAIZEN scenario)
    r = backtester._simulate_one(1_000.0, prep, flags=pf_flags)
    metrics = compute_metrics(r)
    metrics["moon_signal_days"] = len(moon_cal)

    out_path = BT_DIR / f"backtest_moon_{score_min:.1f}.txt"
    lines = [
        f"KAIZEN MOONSHOT TEST — MOON_SCORE_MIN={score_min} — {date.today()}",
        f"Scenario: $1,000 starting capital",
        f"",
        f"SHARPE    = {metrics['sharpe']:.4f}",
        f"CAGR      = {metrics['cagr']:.4f}%",
        f"MAX_DD    = {metrics['max_dd']:.2f}%",
        f"WIN_RATE  = {metrics['win_rate']:.2f}%",
        f"N_TRADES  = {metrics['n_trades']}",
        f"",
        f"MOONSHOT LAYER:",
        f"  MOON_TRADES    = {metrics['moon_trades']}",
        f"  MOON_WIN_RATE  = {metrics['moon_win_rate']:.2f}%",
        f"  MOON_TOTAL_PNL = ${metrics['moon_pnl']:,.2f}",
        f"  MOON_AVG_PNL   = ${metrics['moon_avg_pnl']:,.2f}",
        f"  MOON_SIGNAL_DAYS = {metrics['moon_signal_days']}",
        f"",
        f"FINAL_EQUITY = ${r['final_equity']:,.2f}",
    ]
    out_path.write_text("\n".join(lines), encoding="utf-8")
    log.info(f"Results written to {out_path}")
    log.info("\n" + "\n".join(lines))
    return metrics


if __name__ == "__main__":
    if len(sys.argv) > 1:
        scores = [float(sys.argv[1])]
    else:
        scores = [8.5, 8.0, 9.0]

    results = {}
    for s in scores:
        results[s] = run_with_score(s)

    if len(results) > 1:
        log.info("\n" + "=" * 60)
        log.info("KAIZEN COMPARISON SUMMARY")
        log.info("=" * 60)
        log.info(f"{'Score':<8} {'Sharpe':>8} {'CAGR%':>8} {'MaxDD%':>8} {'WinR%':>8} {'MoonT':>7} {'MoonWR%':>9}")
        for s in sorted(results):
            m = results[s]
            tag = " <-- BASELINE" if s == 8.5 else ""
            log.info(
                f"{s:<8.1f} {m['sharpe']:>8.4f} {m['cagr']:>8.4f} "
                f"{m['max_dd']:>8.2f} {m['win_rate']:>8.2f} "
                f"{m['moon_trades']:>7} {m['moon_win_rate']:>9.2f}{tag}"
            )
