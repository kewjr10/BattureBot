"""Verification + diagnostics for the C1 winner (noVF + staged, 6/12 TP).
Reports: forex vs equity SWING trade split, per-year OOS Sharpe stability,
equity-only vs pooled Sharpe, and a portfolio mark-to-exit-day Sharpe for
context. Confirms C1 robustness and that forex is not a diversifier here."""
import _wf_sweep as H
import backtester as bt
import numpy as np, pandas as pd
from datetime import date
from collections import defaultdict

NOVF = dict(vol_filter=False, rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL)
SPLIT = date.fromisoformat(bt.WF_SPLIT_DATE)
FOREX = bt.FOREX_SYMBOLS


def trade_sharpe(trades):
    return bt.compute_trade_metrics(trades)


def per_year_sharpe(trades):
    by_year = defaultdict(list)
    for t in trades:
        d = t.exit_date or t.entry_date
        if d:
            by_year[d.year].append(t)
    out = {}
    for y, ts in sorted(by_year.items()):
        m = bt.compute_trade_metrics(ts)
        out[y] = (m["n"], m["sharpe"], m["win_rate"], m["max_drawdown_pct"])
    return out


def main():
    shared = H.build_shared_prep()
    swing_cal = H.get_swing_cal(shared, NOVF)
    prep = dict(tradeable=shared["tradeable"], ts_idx=shared["ts_idx"],
                spy_bull_map=shared["spy_bull_map"], spy_bear_map=shared["spy_bear_map"],
                spy_death=shared["spy_death"], hold_cal=shared["hold_cal"],
                moon_cal=shared["moon_cal"], swing_cal=swing_cal,
                div_cap_cal=shared["div_cap_cal"], div_data=shared["div_data"],
                trading_days=shared["trading_days"], wheel_cal=shared["wheel_cal"])
    r = bt._simulate_one(1_000.0, prep, {"staged_exits": True})
    swing = [t for t in r["all_trades"] if t.layer == "SWING"]
    oos = [t for t in swing if t.entry_date and t.entry_date >= SPLIT]

    fx  = [t for t in oos if t.symbol in FOREX]
    eq  = [t for t in oos if t.symbol not in FOREX]

    print("\n" + "=" * 80)
    print("C1 VERIFICATION (noVF + staged, OOS 2014-2026)")
    print("=" * 80)
    print(f"OOS SWING total : {len(oos)} trades")
    print(f"  equity trades : {len(eq)}")
    print(f"  forex  trades : {len(fx)}   <-- diversification headroom check")
    print()
    print(f"POOLED   (eq+fx): {trade_sharpe(oos)['sharpe']:.3f} Sharpe  "
          f"WR {trade_sharpe(oos)['win_rate']:.1f}%  MDD {trade_sharpe(oos)['max_drawdown_pct']:.1f}%")
    print(f"EQUITY-ONLY     : {trade_sharpe(eq)['sharpe']:.3f} Sharpe  n={len(eq)}")
    if fx:
        print(f"FOREX-ONLY      : {trade_sharpe(fx)['sharpe']:.3f} Sharpe  n={len(fx)}")
    print()
    print("Per-year OOS stability (equity SWING):")
    print(f"  {'year':<6}{'n':>5}{'Sharpe':>9}{'WR%':>8}{'MDD%':>9}")
    for y, (n, sh, wr, mdd) in per_year_sharpe(eq).items():
        print(f"  {y:<6}{n:>5}{sh:>9.2f}{wr:>8.1f}{mdd:>9.1f}")

    # Portfolio mark-to-exit-day Sharpe: spread each trade's return across its
    # holding period (entry->exit business days) and AVERAGE concurrent positions
    # per day -> approximates a position-weighted daily portfolio return series.
    def portfolio_sharpe(trades):
        contrib = defaultdict(list)
        for t in trades:
            if not (t.entry_date and t.exit_date and t.position_dollar):
                continue
            r_tot = t.pnl / t.position_dollar
            days = pd.bdate_range(t.entry_date, t.exit_date)
            if len(days) == 0:
                continue
            per = r_tot / len(days)
            for d in days:
                contrib[d].append(per)
        if not contrib:
            return 0.0
        idx = pd.bdate_range(min(contrib), max(contrib))
        daily = pd.Series(0.0, index=idx)
        for d, lst in contrib.items():
            daily.loc[d] = float(np.mean(lst))   # equal-weight concurrent positions
        sd = daily.std(ddof=1)
        return float(daily.mean() / sd * np.sqrt(252)) if sd > 0 else 0.0

    print()
    print(f"PORTFOLIO mark-to-holding-period Sharpe (eq, context only): "
          f"{portfolio_sharpe(eq):.3f}")
    print(f"PORTFOLIO mark-to-holding-period Sharpe (eq+fx pooled)    : "
          f"{portfolio_sharpe(oos):.3f}")
    print("=" * 80)


if __name__ == "__main__":
    main()
