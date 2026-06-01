"""
STAGING DRIVER — SWING entry-logic A/B (does NOT modify production files).

Resolves the confirmed SWING entry mismatch between the backtester and the live
morning scan, on out-of-sample walk-forward data (post WF_SPLIT_DATE = 2014-01-01).

Both approaches share the SAME post-gate inputs the task fixes constant:
  - MIN_SCORE = 9.0  (confluence entry gate inside _simulate_one)
  - ADX > 25         (SWING_ADX_BREAK — the aligned regime gate)
  - ATR-based hard stop (PF_ATR_STOP) + all production PF flags
  - offline mode (dividends ON via local caches, forex absent) — same as the
    production equities walk-forward, identical across both approaches.

The ONLY thing that differs is the entry trigger AFTER the shared ADX>25 gate:

  Approach A — TREND (current backtester._build_swing_calendar):
    EMA20>50>200 + MACD histogram positive & rising + RSI band + vol.

  Approach B — BB BOUNCE (current live morning_scan._check_swing_row):
    bb_width < SWING_BB_W_EQ, pct52_range in [0.30,0.70], >=2 upper & lower
    band touches in 60 bars, vol filter, and the re-entry trigger:
      BUY : prev close < prev lower band, prev RSI < 40, close back > lower band
      SELL: prev close > prev upper band, prev RSI > 60, close back < upper band

Engine, sizing, exits, SPY regime, hold-date dedup, 252-bar warmup and the
confluence MIN_SCORE gate are byte-for-byte identical across A and B because both
calendars are fed to the same bt._simulate_one. Only buy_sig/sell_sig differ.

We reuse _adx_minscore_sweep.build_prep_base (heavy one-time prep), its trend
calendar builder (Approach A), and its OOS/IS SWING metric helpers.
"""
import sys
from collections import defaultdict
from datetime import date
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

import backtester as bt
import _adx_minscore_sweep as sweep   # reuse prep + trend calendar + metrics

SPLIT = date.fromisoformat(bt.WF_SPLIT_DATE)

PF_FLAGS = dict(
    staged_exits    = bt.PF_STAGED_EXITS,
    atr_stop        = bt.PF_ATR_STOP,
    graduated_trail = bt.PF_GRAD_TRAIL,
    score_sizing    = bt.PF_SCORE_SIZING,
)

MIN_SCORE_PRIMARY = 9.0                  # task-specified decision threshold
MIN_SCORE_DIAG    = bt.SWING_MIN_SCORE   # production value (7.5) — diagnostic context


def build_swing_calendar_bb(tradeable, spy_bull_map, spy_bear_map, hold_dates_set):
    """Faithful vectorised copy of morning_scan._check_swing_row (Approach B).

    Mirrors every gate in _check_swing_row, including the shared ADX>25 gate, then
    the BB band-bounce + RSI re-entry trigger. Emits the SAME tuple shape as
    bt._build_swing_calendar so bt._simulate_one treats both approaches identically
    (ATR stop, score-weighted sizing, staged exits, SPY-bull master gate).

    Fallback (lb_entry, ub_entry) levels match Approach A exactly so that, in the
    rare event ATR is unavailable, the fallback stop/target are not a confound.
    """
    swing_cal: Dict[pd.Timestamp, List[Tuple[str, str, float, float, float]]] = defaultdict(list)

    for sym, df in tradeable.items():
        if sym == "SPY":
            continue

        cl    = df["Close"]
        adx   = df["ADX"]
        rsi   = df["RSI"]
        bw    = df["bb_width"]
        pr    = df["pct52_range"]
        ut    = df["upper_touches_60"]
        lt    = df["lower_touches_60"]
        lb    = df["bb_lower"]
        ub    = df["bb_upper"]

        prev_cl  = cl.shift(1)
        prev_lb  = lb.shift(1)
        prev_ub  = ub.shift(1)
        prev_rsi = rsi.shift(1)

        # ── Shared / pre-trigger gates (mirror _check_swing_row, lines 126-140) ──
        finite_core = adx.notna() & bw.notna() & pr.notna()
        gate_adx = adx > bt.SWING_ADX_BREAK              # > 25  (shared aligned gate)
        gate_bw  = bw  < bt.SWING_BB_W_EQ                # tight bands
        gate_pr  = (pr >= 0.30) & (pr <= 0.70)           # mid 52w range (range-bound)
        gate_tch = (ut >= 2) & (lt >= 2)                 # oscillates between bands

        if bt.SWING_VOL_FILTER:
            vr = df["VolRatio"]
            gate_vol = vr.notna() & (vr >= 1.0)          # live uses >= 1.0 (not 1.5)
        else:
            gate_vol = pd.Series(True, index=df.index)

        base_gate = finite_core & gate_adx & gate_bw & gate_pr & gate_tch & gate_vol

        # ── Band-bounce re-entry trigger (mirror _check_swing_row, lines 154-161) ──
        finite_trig = (lb.notna() & ub.notna() & prev_cl.notna() &
                       prev_lb.notna() & prev_ub.notna() & prev_rsi.notna())

        buy_sig  = base_gate & finite_trig & (prev_cl < prev_lb) & (prev_rsi < 40) & (cl > lb)
        sell_sig = base_gate & finite_trig & (prev_cl > prev_ub) & (prev_rsi > 60) & (cl < ub)

        # Same 252-bar warmup as Approach A (confluence is 0 there anyway).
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
                swing_cal[ts].append((sym, "BUY",
                                      round(entry_px * 0.97, 4),
                                      round(entry_px * 1.12, 4),
                                      conf_val))
            elif sell_sig.iloc[i] and is_bear:
                swing_cal[ts].append((sym, "SELL",
                                      round(entry_px * 0.88, 4),
                                      round(entry_px * 1.03, 4),
                                      conf_val))
    return swing_cal


def run_one(label, swing_cal, base, min_score):
    prep = dict(
        tradeable=base["tradeable"], ts_idx=base["ts_idx"],
        spy_bull_map=base["spy_bull_map"], spy_bear_map=base["spy_bear_map"],
        spy_death=base["spy_death"],
        hold_cal=base["hold_cal"], moon_cal=base["moon_cal"], swing_cal=swing_cal,
        div_cap_cal=base["div_cap_cal"], div_data=base["div_data"],
        trading_days=base["trading_days"],
    )
    bt.SWING_MIN_SCORE = min_score
    n_sig_days = len(swing_cal)
    print(f"Running sim: {label}  (signal days={n_sig_days:,}, MIN_SCORE={min_score})…", flush=True)
    r = bt._simulate_one(1_000.0, prep, flags=PF_FLAGS)
    oos = sweep.oos_swing_metrics(r["all_trades"])
    iss = sweep.is_swing_metrics(r["all_trades"])
    return n_sig_days, iss, oos


def run():
    print("Building shared prep (offline, ~1000 symbols)…", flush=True)
    base = sweep.build_prep_base()
    tradeable      = base["tradeable"]
    spy_bull_map   = base["spy_bull_map"]
    spy_bear_map   = base["spy_bear_map"]
    hold_dates_set = base["hold_dates_set"]
    print(f"Tradeable equities: {len(tradeable)-1}", flush=True)

    # Approach A — TREND (production backtester logic), ADX>25
    print("Building Approach A calendar (TREND: EMA+MACD, ADX>25)…", flush=True)
    cal_trend = sweep.build_swing_calendar(
        tradeable, spy_bull_map, spy_bear_map, hold_dates_set,
        adx_thr=bt.SWING_ADX_BREAK, adx_above=True,
        vol_filter=bt.SWING_VOL_FILTER,
        rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL,
    )

    # Approach B — BB BOUNCE (live morning_scan logic), ADX>25
    print("Building Approach B calendar (BB BOUNCE: band re-entry + RSI, ADX>25)…", flush=True)
    cal_bb = build_swing_calendar_bb(
        tradeable, spy_bull_map, spy_bear_map, hold_dates_set)

    runs = []
    # Primary decision: both at MIN_SCORE = 9.0 (task-specified)
    runs.append(("A TREND  (EMA+MACD)  MIN 9.0", *run_one(
        "A TREND  MIN 9.0", cal_trend, base, MIN_SCORE_PRIMARY), MIN_SCORE_PRIMARY))
    runs.append(("B BBOUNCE (band+RSI)  MIN 9.0", *run_one(
        "B BBOUNCE MIN 9.0", cal_bb, base, MIN_SCORE_PRIMARY), MIN_SCORE_PRIMARY))
    # Diagnostic context: both at production MIN_SCORE (7.5) — symmetric, still fair
    runs.append((f"A TREND  (EMA+MACD)  MIN {MIN_SCORE_DIAG}", *run_one(
        f"A TREND  MIN {MIN_SCORE_DIAG}", cal_trend, base, MIN_SCORE_DIAG), MIN_SCORE_DIAG))
    runs.append((f"B BBOUNCE (band+RSI)  MIN {MIN_SCORE_DIAG}", *run_one(
        f"B BBOUNCE MIN {MIN_SCORE_DIAG}", cal_bb, base, MIN_SCORE_DIAG), MIN_SCORE_DIAG))

    # ── Report ────────────────────────────────────────────────────────────────
    out = []
    def w(s=""):
        out.append(s); print(s, flush=True)

    SEP = "=" * 104
    w(); w(SEP)
    w("  SWING ENTRY-LOGIC A/B — WALK-FORWARD OOS (post 2014-01-01)")
    w("  A = TREND (backtester EMA+MACD)   vs   B = BB BOUNCE (live morning_scan band re-entry + RSI)")
    w(f"  Engine: bt._simulate_one | seed $1,000 | PF flags=production(all on) | ATR stop=1.5x (PF_ATR_STOP)")
    w(f"  Shared gates: ADX>{bt.SWING_ADX_BREAK:g} | dividends ON (cached) | SPY-bull master gate | 252-bar warmup")
    w(f"  Split: {bt.WF_SPLIT_DATE} | SWING-layer scale-invariant metrics")
    w(SEP); w()

    hdr = (f"  {'Approach':<32} {'SigDays':>8} {'OOS n':>7} {'OOS Sharpe':>11} "
           f"{'OOS PF':>8} {'OOS Win%':>9} {'AvgWin%':>9} {'AvgLoss%':>9} {'OOS MaxDD%':>11}")
    w(hdr); w("  " + "-" * (len(hdr) - 2))
    for label, nsig, iss, oos, ms in runs:
        pf = oos["profit_factor"]
        pf_s = f"{pf:>8.2f}" if pf < 999 else f"{'inf':>8}"
        w(f"  {label:<32} {nsig:>8,} {oos['n']:>7,} {oos['sharpe']:>11.3f} {pf_s} "
          f"{oos['win_rate']:>8.1f}% {oos['avg_win_pct']:>8.2f}% {oos['avg_loss_pct']:>8.2f}% "
          f"{oos['max_drawdown_pct']:>10.1f}%")
    w()
    w("  In-sample (1993–2013) SWING reference:")
    for label, nsig, iss, oos, ms in runs:
        w(f"    {label:<32} IS n={iss['n']:>6,}  IS Sharpe={iss['sharpe']:>7.3f}  IS PF={iss['profit_factor']:>6.2f}")
    w()

    # ── Verdict (primary = MIN 9.0) ─────────────────────────────────────────────
    a = runs[0][3]   # A @ 9.0 oos
    b = runs[1][3]   # B @ 9.0 oos
    w(SEP)
    w("  DECISION — SWING ENTRY LOGIC (primary: MIN_SCORE 9.0)")
    w(SEP)
    w(f"    A TREND   OOS: n={a['n']:>5,}  Sharpe={a['sharpe']:>7.3f}  PF={a['profit_factor']:>6.2f}  Win={a['win_rate']:>5.1f}%")
    w(f"    B BBOUNCE OOS: n={b['n']:>5,}  Sharpe={b['sharpe']:>7.3f}  PF={b['profit_factor']:>6.2f}  Win={b['win_rate']:>5.1f}%")
    a_wins = a["sharpe"] >= b["sharpe"]
    winner = "A — TREND (EMA+MACD)" if a_wins else "B — BB BOUNCE (band re-entry + RSI)"
    w()
    w(f"    WINNER: {winner}")
    w(f"      OOS Sharpe delta = {a['sharpe'] - b['sharpe']:+.3f} in favor of {'A (trend)' if a_wins else 'B (BB bounce)'}")
    if a_wins:
        w("      ACTION: align live morning_scan._check_swing_row -> EMA+MACD trend entry (match backtester).")
    else:
        w("      ACTION: align backtester._build_swing_calendar -> BB band-bounce entry (match live scan).")
    w(SEP)

    with open("_swing_entry_logic_sweep_results.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(out))


if __name__ == "__main__":
    run()
