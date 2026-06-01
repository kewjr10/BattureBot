"""
_matrix_trail_2d.py — 2D-matrix trailing stop using live score AND unrealized P&L.

Matrix (multiplier of ATR(14) for the trail distance):

                       |  profitable (>=1%) |  flat/loss (<1%)
  -------------------- | ------------------ | --------------------
  high conviction (>=8)|  3.0x  (wide)      |  3.0x  (thesis valid,
                       |  let winner run    |  ratchet-gated)
  -------------------- | ------------------ | --------------------
  fading (<8)          |  1.0x  (lock gains)|  1.0x  (limit damage)
                       |  tight             |  tight

Direction-mismatch (live scorer's direction opposes the held side) is treated
as fading conviction for matrix purposes — the live signal disagrees with the
position thesis.

Rules retained from prior turns:
  - LONG  : new_stop = curr - ATR*mult ; update only if new_stop > existing_stop
  - SHORT : new_stop = curr + ATR*mult ; update only if new_stop < existing_stop
  - only adjust existing protective stops; do NOT create new ones on this run
  - 30-min cooldown is BYPASSED for this user-directed revision

Live scorer / ATR / data: same plumbing as _live_rescore_and_trail.py
"""

import csv
import os
import warnings
import logging
from datetime import datetime

import numpy as np
import pandas as pd
import yfinance as yf

warnings.filterwarnings("ignore")
logging.disable(logging.WARNING)

import swing_trading_bot_v2 as bot
from broker import AlpacaBroker

LOG_CSV = "logs/stop_trail_log.csv"

HIGH_CONVICTION_SCORE = 8.0
PROFITABLE_PCT        = 1.0


def matrix_mult(score: float, pnl_pct: float, dir_match: bool):
    """Return (multiplier, quadrant_label). Mismatched direction => fading."""
    high_conv = (score >= HIGH_CONVICTION_SCORE) and dir_match
    profitable = pnl_pct >= PROFITABLE_PCT

    if high_conv and profitable:
        return 3.0, "HIGH+PROFIT (wide 3x, let it run)"
    if high_conv and not profitable:
        return 3.0, "HIGH+FLAT (wide 3x, ratchet-gated)"
    if (not high_conv) and profitable:
        return 1.0, "FADE+PROFIT (tight 1x, lock gains)"
    return 1.0, "FADE+FLAT (tight 1x, limit damage)"


def fetch_df(symbol: str) -> pd.DataFrame:
    df = yf.download(symbol, period="6mo", interval="1d", progress=False, auto_adjust=False)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [c[0].lower() for c in df.columns]
    else:
        df.columns = [c.lower() for c in df.columns]
    return df.dropna()


def live_score(df: pd.DataFrame):
    regime = bot.RegimeDetector.detect(df)
    if regime == "TRENDING":
        s, d, sigs = bot.SignalScorer.score_trending(df)
    else:
        s, d, sigs = bot.SignalScorer.score_ranging(df)
    return regime, float(s), d, sigs


def log_msg(m):
    print(f"[matrix-2d] {m}", flush=True)


def append_log(row: dict):
    os.makedirs("logs", exist_ok=True)
    fields = ["timestamp", "symbol", "side", "entry_price", "current_price",
              "unrealized_pct", "old_stop", "new_stop", "atr", "multiplier", "action_taken"]
    write_header = not os.path.exists(LOG_CSV)
    with open(LOG_CSV, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        if write_header:
            w.writeheader()
        w.writerow({k: row.get(k, "") for k in fields})


def main():
    b = AlpacaBroker()
    if not b.connected:
        log_msg("Alpaca not connected. Abort.")
        return

    positions = b.get_positions()
    orders = b.get_open_orders()

    stop_by_sym = {}
    for o in orders:
        if (o.get("type") or "").lower() != "stop":
            continue
        sym = o["symbol"]
        cand = {
            "id":   o["id"],
            "px":   float(o["stop_price"]),
            "qty":  abs(int(float(o["qty"]))),
            "side": o["side"],
        }
        prev = stop_by_sym.get(sym)
        if prev is None or cand["qty"] > prev["qty"]:
            stop_by_sym[sym] = cand

    ts = datetime.now().isoformat(timespec="seconds")

    for p in positions:
        sym = p["symbol"]
        side = p["side"]
        qty = abs(int(float(p["qty"])))
        entry = float(p["avg_entry_price"])
        curr = float(p["current_price"])
        pnlpc = float(p["unrealized_plpc"]) * 100
        want_dir = "BUY" if side == "long" else "SELL"

        df = fetch_df(sym)
        regime, score, direction, signals = live_score(df)
        atr = float(bot.TechnicalAnalysis.atr(df, 14).iloc[-1])
        dir_match = (direction == want_dir)
        mult, quadrant = matrix_mult(score, pnlpc, dir_match)

        existing = stop_by_sym.get(sym)
        old_stop = existing["px"] if existing else None

        log_msg(f"{sym:4s} side={side:5s} pnl={pnlpc:+.2f}%  "
                f"regime={regime:8s} score={score:.1f}/{direction}  match={dir_match}  "
                f"atr=${atr:.2f}  -> quadrant={quadrant}  mult={mult:.1f}x  "
                f"old_stop={'$'+format(old_stop,'.2f') if old_stop is not None else 'NONE'}")

        # Decision tree
        action = ""
        new_stop_val = old_stop
        if existing is None:
            action = f"SKIP no existing stop (would have used {mult:.1f}x for {quadrant})"
        else:
            trail = atr * mult
            if side == "long":
                candidate = round(curr - trail, 2)
                ratchet_ok = candidate > old_stop
            else:
                candidate = round(curr + trail, 2)
                ratchet_ok = candidate < old_stop

            if not ratchet_ok:
                action = (f"SKIP ratchet-fail candidate ${candidate:.2f} not better than "
                          f"${old_stop:.2f} (quadrant={quadrant}, trail=${trail:.2f})")
            else:
                close_side = "sell" if side == "long" else "buy"
                log_msg(f"  -> UPDATE: cancel {existing['id'][:8]} ${old_stop:.2f} "
                        f"-> submit ${candidate:.2f} ({close_side} {existing['qty']})")
                try:
                    b.cancel_order_by_id(existing["id"])
                except Exception as e:
                    action = f"FAILED cancel old stop: {e}"
                    append_log({
                        "timestamp": ts, "symbol": sym, "side": side,
                        "entry_price": f"{entry:.4f}", "current_price": f"{curr:.4f}",
                        "unrealized_pct": f"{pnlpc:.2f}",
                        "old_stop": f"{old_stop:.2f}", "new_stop": f"{old_stop:.2f}",
                        "atr": f"{atr:.4f}", "multiplier": f"{mult:.1f}",
                        "action_taken": f"quadrant={quadrant}: {action}",
                    })
                    continue
                ok = b.wait_for_qty_available(sym, max_wait=8.0)
                if not ok:
                    log_msg(f"  WARNING qty_available did not clear in 8s; proceeding")
                try:
                    r = b.submit_stop_order(sym, qty=existing["qty"],
                                            side=close_side, stop_price=candidate)
                    new_id = r.get("id", "")
                    action = (f"UPDATE ${old_stop:.2f} -> ${candidate:.2f}  "
                              f"(quadrant={quadrant}, atr=${atr:.2f}, mult={mult:.1f}x, "
                              f"trail=${trail:.2f}); new_id={new_id[:8]}")
                    new_stop_val = candidate
                except Exception as e:
                    action = f"FAILED submit new ${candidate:.2f}: {e}"

        append_log({
            "timestamp":     ts,
            "symbol":        sym,
            "side":          side,
            "entry_price":   f"{entry:.4f}",
            "current_price": f"{curr:.4f}",
            "unrealized_pct": f"{pnlpc:.2f}",
            "old_stop":      f"{old_stop:.2f}" if old_stop is not None else "none",
            "new_stop":      f"{new_stop_val:.2f}" if new_stop_val is not None else "none",
            "atr":           f"{atr:.4f}",
            "multiplier":    f"{mult:.1f}",
            "action_taken":  f"2D-matrix score={score:.1f}/{direction} pnl={pnlpc:+.2f}%: {action}",
        })

    log_msg(f"All positions processed. Log: {LOG_CSV}")


if __name__ == "__main__":
    main()
