"""
_live_rescore_and_trail.py — re-score every open position right now and use the
LIVE score (not the entry score) to pick the ATR multiplier for trailing stops.

Rules (recap):
  - mult by live score:  score >= 9 -> 2.0x ;  8 <= score < 9 -> 2.5x ; else 3.0x
  - LONG  : new_stop = curr - ATR*mult ; update only if new_stop > existing_stop
  - SHORT : new_stop = curr + ATR*mult ; update only if new_stop < existing_stop
  - skip if position P&L < 1%
  - skip if live signal direction conflicts with position side
  - skip if no existing stop to ratchet from
  - 30-min cooldown: this is a user-directed revision, so cooldown is bypassed
    once for the symbols re-scored in this run; flagged in the log

Scorer used: swing_trading_bot_v2.SignalScorer (the same 0-11 confluence model
used at entry by the SWING layer; works for both longs and shorts via direction).
ATR used:    swing_trading_bot_v2.TechnicalAnalysis.atr() (rolling-mean, period 14).
Data source: yfinance daily bars, 6mo lookback.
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
logging.disable(logging.WARNING)  # mute swing_trading_bot_v2 import-time chatter

import swing_trading_bot_v2 as bot
from broker import AlpacaBroker

LOG_CSV = "logs/stop_trail_log.csv"


def mult_for_score(score: float) -> float:
    if score >= 9.0:
        return 2.0
    if score >= 8.0:
        return 2.5
    return 3.0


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
    print(f"[live-rescore] {m}", flush=True)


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

    # Build a per-symbol map of the current protective stop (single stop per side).
    # For shorts, the stop is a BUY stop; for longs, a SELL stop.
    stop_by_sym = {}
    for o in orders:
        if (o.get("type") or "").lower() != "stop":
            continue
        sym = o["symbol"]
        # If multiple stops per symbol exist (e.g. JPM has one standalone stop
        # for the 102-share lot), pick the one with the largest qty as the
        # primary protective stop for the position-level ratchet.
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
        side = p["side"]                              # 'long' / 'short'
        qty_signed = int(float(p["qty"]))
        qty = abs(qty_signed)
        entry = float(p["avg_entry_price"])
        curr = float(p["current_price"])
        pnlpc = float(p["unrealized_plpc"]) * 100
        want_dir = "BUY" if side == "long" else "SELL"

        df = fetch_df(sym)
        regime, score, direction, signals = live_score(df)
        atr_series = bot.TechnicalAnalysis.atr(df, 14)
        atr = float(atr_series.iloc[-1])
        mult = mult_for_score(score)

        existing = stop_by_sym.get(sym)
        old_stop = existing["px"] if existing else None

        log_msg(f"{sym:4s} side={side:5s} pnl={pnlpc:+.2f}%  "
                f"regime={regime:8s} live_score={score:.1f} dir={direction:5s} "
                f"atr=${atr:.2f} mult={mult:.1f}x  old_stop="
                f"{'$'+format(old_stop,'.2f') if old_stop is not None else 'none'}")

        # --- decide action ---
        if pnlpc < 1.0:
            action = f"SKIP <1% profit ({pnlpc:+.2f}%); live score={score:.1f} {direction} (logged only)"
            new_stop_val = old_stop
        elif direction != want_dir:
            action = (f"SKIP direction-conflict: live={direction} vs position {want_dir} "
                      f"(score={score:.1f}); leave stop")
            new_stop_val = old_stop
        elif existing is None:
            action = f"SKIP no existing protective stop to ratchet from"
            new_stop_val = None
        else:
            trail = atr * mult
            if side == "long":
                candidate = round(curr - trail, 2)
                ratchet_ok = candidate > old_stop
            else:
                candidate = round(curr + trail, 2)
                ratchet_ok = candidate < old_stop

            if not ratchet_ok:
                action = (f"SKIP ratchet-fail candidate ${candidate:.2f} vs existing "
                          f"${old_stop:.2f} (trail=${trail:.2f}, mult={mult:.1f}x)")
                new_stop_val = old_stop
            else:
                # Update: cancel existing stop, wait, submit new at candidate.
                close_side = "sell" if side == "long" else "buy"
                log_msg(f"  -> updating: cancel id={existing['id'][:8]} ${old_stop:.2f} "
                        f"-> submit ${candidate:.2f} ({close_side} {existing['qty']} sh)")
                try:
                    b.cancel_order_by_id(existing["id"])
                except Exception as e:
                    action = f"FAILED cancel old stop: {e}"
                    new_stop_val = old_stop
                    append_log({
                        "timestamp": ts, "symbol": sym, "side": side,
                        "entry_price": f"{entry:.4f}", "current_price": f"{curr:.4f}",
                        "unrealized_pct": f"{pnlpc:.2f}",
                        "old_stop": f"{old_stop:.2f}", "new_stop": f"{old_stop:.2f}",
                        "atr": f"{atr:.4f}", "multiplier": f"{mult:.1f}",
                        "action_taken": action,
                    })
                    continue
                ok = b.wait_for_qty_available(sym, max_wait=8.0)
                if not ok:
                    log_msg(f"  WARNING qty_available did not clear in 8s; proceeding anyway")
                try:
                    r = b.submit_stop_order(sym, qty=existing["qty"],
                                            side=close_side, stop_price=candidate)
                    new_id = r.get("id", "")
                    action = (f"UPDATE ${old_stop:.2f} -> ${candidate:.2f} "
                              f"(score={score:.1f}, mult={mult:.1f}x, atr=${atr:.2f}, "
                              f"trail=${trail:.2f}); new_id={new_id[:8]}")
                    new_stop_val = candidate
                except Exception as e:
                    action = f"FAILED submit new ${candidate:.2f}: {e}"
                    new_stop_val = old_stop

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
            "action_taken":  f"regime={regime} score={score:.1f}/{direction}: {action}",
        })

    log_msg(f"All positions processed. Log: {LOG_CSV}")


if __name__ == "__main__":
    main()
