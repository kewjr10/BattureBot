"""
pead_backtest.py — STANDALONE tradeable Post-Earnings-Announcement-Drift (PEAD)
strategy backtest with explicit entry / hold / trailing-stop mechanics and a
walk-forward (IS/OOS) split. Research only — NO orders, NO live wiring.

Distinct from the EXISTING PEAD work in the repo:
  * swing_signals.pead_uptrend_series  — PEAD as a +0.5 confluence *bonus*
    (event-study validated: H=20d OOS fwd-return edge +1.43% t=2.89). Already
    LIVE/enabled. That measures a forward-return edge, not a tradeable Sharpe.
  * _pead_ab.py — A/B of the +0.5 bonus inside the full SWING engine.
This script instead builds PEAD as its OWN entry/exit strategy and asks the
question the task poses: standalone OOS Sharpe, win rate, avg 20d fwd return,
and whether it adds anything on top of the SWING entry trigger.

Signal (per task brief, price/volume earnings-beat proxy — no earnings feed):
  Day T is a "beat" if:  Open[T]/Close[T-1]-1 >= GAP_PCT  (gap up at the open)
                    AND  Volume[T] >= VOL_MULT * mean(Volume[T-20..T-1])
                    AND  EMA20[T] > EMA50[T]               (don't chase downtrend)
  Entry:  next open, Open[T+1]
  Hold :  up to HOLD_DAYS trading days -> exit at Close[T+HOLD_DAYS]
  Stop :  TRAIL_PCT trailing stop off the highest close since entry

Comparisons produced:
  PEAD            standalone
  SWING           confluence>=7.80 entry trigger, SAME forward mechanics
  UNION           SWING entry OR PEAD entry (the proposed 2nd entry path)
  PEAD&SWING      both fire on day T (does the combo drift further?)

Metrics: trade-level (backtester.compute_trade_metrics — codebase standard for
signal Sharpe) AND an equal-weight portfolio-curve Sharpe cross-check
(backtester.portfolio_curve_metrics — the docstring notes trade-level
*understates* low-frequency Sharpe ~2x, so both are reported for honesty).

Run:  python pead_backtest.py
"""
from __future__ import annotations

import sys
from collections import defaultdict
from datetime import date
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

import backtester as B
from backtester import Trade

# ── strategy parameters (task spec) ──────────────────────────────────────────
GAP_PCT   = 0.03      # >=3% gap up at the open on day T
VOL_MULT  = 2.0       # day-T volume >= 2x trailing-20d avg
HOLD_DAYS = 20        # trading days held (entry T+1 .. exit T+20 close)
TRAIL_PCT = 0.02      # 2.0% trailing stop off highest close
SWING_GATE = B.SWING_MIN_SCORE   # 7.80 confluence gate
POS_DOLLAR = 10_000.0            # equal-weight notional per trade
OOS_SPLIT  = date.fromisoformat(B.WF_SPLIT_DATE)   # 2014-01-01

# Sensitivity grid for the trailing stop (task: "PEAD needs room").
TRAIL_GRID = [0.02, 0.05, 0.08, None]   # None = no stop, pure HOLD_DAYS exit


# ── data prep ────────────────────────────────────────────────────────────────

def load_universe() -> Dict[str, pd.DataFrame]:
    """Equities only, precomputed indicators, liquidity-filtered (same gate the
    backtester uses for SWING eligibility)."""
    raw = B.load_data()
    out: Dict[str, pd.DataFrame] = {}
    for sym, df in raw.items():
        if sym in getattr(B, "FOREX_SYMBOLS", set()):
            continue
        try:
            p = B.precompute(df, is_forex=False)
        except Exception:
            continue
        dv = p["dv_ma20"].dropna()
        if dv.empty or dv.median() < B.MIN_DOLLAR_VOL:
            continue
        out[sym] = p
    return out


# ── signal masks ─────────────────────────────────────────────────────────────

def pead_signal_mask(df: pd.DataFrame, gap_pct: float = GAP_PCT,
                     vol_mult: float = VOL_MULT) -> np.ndarray:
    """Boolean array on df.index: True on day T when T is a PEAD beat day."""
    op = df["Open"].astype(float).values
    cl = df["Close"].astype(float).values
    vo = df["Volume"].astype(float).values
    e20 = df["ema20"].values
    e50 = df["ema50"].values
    prev_cl = np.roll(cl, 1); prev_cl[0] = np.nan
    gap = op / prev_cl - 1.0
    # trailing 20d avg volume EXCLUDING day T (shift by 1)
    vol20 = pd.Series(vo, index=df.index).shift(1).rolling(20, min_periods=15).mean().values
    mask = (
        np.isfinite(gap) & (gap >= gap_pct) &
        np.isfinite(vol20) & (vol20 > 0) & (vo >= vol_mult * vol20) &
        np.isfinite(e20) & np.isfinite(e50) & (e20 > e50)
    )
    return mask


def swing_signal_mask(df: pd.DataFrame, gate: float = SWING_GATE) -> np.ndarray:
    """Boolean array: True on day T when confluence>=gate (the SWING entry
    trigger, EMA-bull already embedded in the confluence stack)."""
    if "confluence" not in df.columns:
        return np.zeros(len(df), dtype=bool)
    c = df["confluence"].values
    return np.isfinite(c) & (c >= gate)


# ── single-trade forward simulation ──────────────────────────────────────────

def simulate_trade(df: pd.DataFrame, sig_i: int,
                   trail_pct: Optional[float] = TRAIL_PCT,
                   hold_days: int = HOLD_DAYS) -> Optional[dict]:
    """Enter at Open[sig_i+1], hold up to hold_days bars (exit Close at
    sig_i+hold_days), trailing-stop off highest close. Returns a dict with the
    Trade plus per-day returns for the portfolio cross-check, or None if there
    is not enough forward data."""
    op = df["Open"].astype(float).values
    cl = df["Close"].astype(float).values
    idx = df.index
    entry_i = sig_i + 1
    last_i = sig_i + hold_days
    if last_i >= len(df):
        return None
    entry_px = op[entry_i]
    if not np.isfinite(entry_px) or entry_px <= 0:
        return None
    shares = POS_DOLLAR / entry_px
    peak = entry_px
    exit_i = last_i
    exit_px = cl[last_i]
    reason = "hold_20d"
    day_rets: List[Tuple[date, float]] = []
    prev_val = entry_px
    for j in range(entry_i, last_i + 1):
        c = cl[j]
        # per-day position return (close-to-close; first day open->close)
        day_rets.append((idx[j].date(), c / prev_val - 1.0))
        prev_val = c
        if c > peak:
            peak = c
        if trail_pct is not None and c <= peak * (1.0 - trail_pct) and j < last_i:
            exit_i = j
            exit_px = c
            reason = f"trail_{trail_pct:.0%}"
            # drop day-returns after the stop
            day_rets = day_rets[: j - entry_i + 1]
            break
    pnl = shares * (exit_px - entry_px)
    t = Trade(
        symbol=str(idx[sig_i]), layer="PEAD", direction="BUY",
        entry_date=idx[entry_i].date(), entry_price=float(entry_px),
        position_dollar=POS_DOLLAR, exit_date=idx[exit_i].date(),
        exit_price=float(exit_px), pnl=float(pnl), exit_reason=reason,
        hold_days=exit_i - entry_i + 1,
    )
    fwd20 = cl[last_i] / entry_px - 1.0     # pure 20d fwd return (ignores stop)
    return {"trade": t, "fwd20": float(fwd20), "day_rets": day_rets,
            "entry_date": idx[entry_i].date()}


def build_trades(universe: Dict[str, pd.DataFrame], mask_fn,
                 trail_pct: Optional[float] = TRAIL_PCT,
                 also_require=None) -> List[dict]:
    """Run mask_fn over every symbol, simulate non-overlapping trades per symbol.
    `also_require` (optional mask_fn) must ALSO be True on the signal day."""
    results: List[dict] = []
    for sym, df in universe.items():
        m = mask_fn(df)
        if also_require is not None:
            m = m & also_require(df)
        sig_idxs = np.where(m)[0]
        if len(sig_idxs) == 0:
            continue
        next_free = -1
        for si in sig_idxs:
            if si <= 25 or si <= next_free:    # warmup + non-overlap
                continue
            r = simulate_trade(df, int(si), trail_pct=trail_pct)
            if r is None:
                continue
            r["trade"].symbol = sym
            results.append(r)
            # block re-entry until this trade exits
            exit_pos = np.searchsorted(df.index, pd.Timestamp(r["trade"].exit_date))
            next_free = int(exit_pos)
    return results


# ── metrics helpers ──────────────────────────────────────────────────────────

def split_oos(results: List[dict]) -> Tuple[List[dict], List[dict]]:
    is_ = [r for r in results if r["entry_date"] < OOS_SPLIT]
    oos = [r for r in results if r["entry_date"] >= OOS_SPLIT]
    return is_, oos


def trade_metrics(results: List[dict]) -> dict:
    return B.compute_trade_metrics([r["trade"] for r in results])


def avg_fwd20(results: List[dict]) -> float:
    if not results:
        return 0.0
    return float(np.mean([r["fwd20"] for r in results]) * 100)


def portfolio_sharpe(results: List[dict], since=None, until=None) -> dict:
    """Equal-weight daily-average portfolio: each day's return is the mean of the
    per-position close-to-close returns active that day. Fed to the curve metric."""
    by_day: Dict[date, List[float]] = defaultdict(list)
    for r in results:
        for d, ret in r["day_rets"]:
            by_day[d].append(ret)
    if not by_day:
        return {"sharpe": 0.0, "max_drawdown_pct": 0.0, "cagr_pct": 0.0, "n_days": 0}
    days = sorted(by_day)
    port_ret = pd.Series({pd.Timestamp(d): float(np.mean(by_day[d])) for d in days})
    eq = (1.0 + port_ret).cumprod()
    return B.portfolio_curve_metrics(eq, since=since, until=until)


def fmt(m: dict) -> str:
    return (f"n={m.get('n',0):5d}  Sharpe={m.get('sharpe',0):6.2f}  "
            f"win={m.get('win_rate',0):5.1f}%  PF={m.get('profit_factor',0):5.2f}  "
            f"avgW={m.get('avg_win_pct',0):5.2f}%  avgL={m.get('avg_loss_pct',0):6.2f}%  "
            f"MDD={m.get('max_drawdown_pct',0):6.1f}%")


# ── main ─────────────────────────────────────────────────────────────────────

def main() -> int:
    lines: List[str] = []
    def w(s=""):
        print(s)
        lines.append(s)

    w("=" * 96)
    w("PEAD STANDALONE STRATEGY BACKTEST  (research only — no orders)")
    w(f"  Signal : gap_open>={GAP_PCT:.0%}  vol>={VOL_MULT}x20d  EMA20>EMA50")
    w(f"  Trade  : enter T+1 open, hold {HOLD_DAYS}d, {TRAIL_PCT:.0%} trailing stop")
    w(f"  Split  : IS < {OOS_SPLIT}  |  OOS >= {OOS_SPLIT}   (WF_SPLIT_DATE)")
    w("=" * 96)

    w("\nLoading universe (equities, liquidity-filtered)…")
    uni = load_universe()
    w(f"  {len(uni)} tradeable symbols")

    # ── primary configs ──────────────────────────────────────────────────────
    pead   = build_trades(uni, pead_signal_mask, trail_pct=TRAIL_PCT)
    swing  = build_trades(uni, swing_signal_mask, trail_pct=TRAIL_PCT)
    union  = build_trades(uni, lambda d: pead_signal_mask(d) | swing_signal_mask(d),
                          trail_pct=TRAIL_PCT)
    combo  = build_trades(uni, pead_signal_mask, trail_pct=TRAIL_PCT,
                          also_require=swing_signal_mask)

    configs = [("PEAD standalone", pead), ("SWING trigger", swing),
               ("UNION (SWING|PEAD)", union), ("PEAD & SWING", combo)]

    w("\n" + "-" * 96)
    w("TRADE-LEVEL METRICS  (compute_trade_metrics — codebase signal-Sharpe standard)")
    w("-" * 96)
    for name, res in configs:
        is_, oos = split_oos(res)
        w(f"\n{name}")
        w(f"  FULL  {fmt(trade_metrics(res))}  avgFwd20={avg_fwd20(res):+5.2f}%")
        w(f"  IS    {fmt(trade_metrics(is_))}  avgFwd20={avg_fwd20(is_):+5.2f}%")
        w(f"  OOS   {fmt(trade_metrics(oos))}  avgFwd20={avg_fwd20(oos):+5.2f}%")

    w("\n" + "-" * 96)
    w("PORTFOLIO-CURVE SHARPE  (equal-weight daily avg — trade-level understates ~2x)")
    w("-" * 96)
    for name, res in configs:
        pm_full = portfolio_sharpe(res)
        pm_oos  = portfolio_sharpe(res, since=OOS_SPLIT)
        w(f"  {name:22s}  FULL Sharpe={pm_full['sharpe']:5.2f} CAGR={pm_full['cagr_pct']:6.1f}% "
          f"MDD={pm_full['max_drawdown_pct']:6.1f}%   "
          f"OOS Sharpe={pm_oos['sharpe']:5.2f} CAGR={pm_oos['cagr_pct']:6.1f}% "
          f"MDD={pm_oos['max_drawdown_pct']:6.1f}%")

    # ── trailing-stop sensitivity (PEAD only) ────────────────────────────────
    w("\n" + "-" * 96)
    w("PEAD TRAILING-STOP SENSITIVITY  (OOS)")
    w("-" * 96)
    for tp in TRAIL_GRID:
        res = build_trades(uni, pead_signal_mask, trail_pct=tp)
        _, oos = split_oos(res)
        pm = portfolio_sharpe(res, since=OOS_SPLIT)
        label = "none " if tp is None else f"{tp:.0%}"
        w(f"  trail={label:5s}  TRADE {fmt(trade_metrics(oos))}  "
          f"PORT Sharpe={pm['sharpe']:5.2f} CAGR={pm['cagr_pct']:6.1f}%")

    # ── gap-threshold sensitivity (3% task vs 5% existing swing_signals) ─────
    w("\n" + "-" * 96)
    w("PEAD GAP-THRESHOLD SENSITIVITY  (OOS, 2% trail)")
    w("-" * 96)
    for gp in (0.03, 0.04, 0.05, 0.07):
        res = build_trades(uni, lambda d, g=gp: pead_signal_mask(d, gap_pct=g),
                           trail_pct=TRAIL_PCT)
        _, oos = split_oos(res)
        pm = portfolio_sharpe(res, since=OOS_SPLIT)
        w(f"  gap>={gp:.0%}  TRADE {fmt(trade_metrics(oos))}  "
          f"PORT Sharpe={pm['sharpe']:5.2f}")

    # ── verdict ──────────────────────────────────────────────────────────────
    _, pead_oos = split_oos(pead)
    tl = trade_metrics(pead_oos)
    pm = portfolio_sharpe(pead, since=OOS_SPLIT)
    w("\n" + "=" * 96)
    w("VERDICT")
    w(f"  PEAD standalone OOS: trade-level Sharpe={tl['sharpe']:.2f}, "
      f"portfolio Sharpe={pm['sharpe']:.2f}, win={tl['win_rate']:.1f}%, "
      f"avgFwd20={avg_fwd20(pead_oos):+.2f}%, n={tl['n']}")
    gate = "PASS (>1.5)" if tl['sharpe'] > 1.5 else "FAIL (<=1.5)"
    w(f"  Implementation gate (OOS trade-level Sharpe > 1.5): {gate}")
    w("=" * 96)

    with open("pead_backtest_results.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("\n[written] pead_backtest_results.txt")
    return 0


if __name__ == "__main__":
    sys.exit(main())
