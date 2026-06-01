"""
_revise_gld_stop_atr.py — replace the mechanical 50% GLD stop with an ATR-based trail.

Rule set (user-revised):
  - trail = ATR(14) * multiplier_by_score:
       score >= 9   -> 2.0x
       8 <= score<9 -> 2.5x
       score <  8   -> 3.0x
  - LONG  : new_stop = curr - trail; only update if new_stop > existing_stop
  - SHORT : new_stop = curr + trail; only update if new_stop < existing_stop
  - position must be > 1% in profit
  - one tighten per 30 min per symbol (we treat this as a correction, not a tighten)

GLD context:
  - signal_key gold_bull, confidence 0.67  -> score ~6.7  -> mult 3.0x
  - position +1.22% profitable
  - PRE-MISTAKE existing stop: $387.89 (treat this as the legitimate baseline)
  - CURRENT order book stop  : $410.07 (placed in error, will be cancelled)
"""

import csv
import os
import time
from datetime import datetime
import numpy as np
import pandas as pd
import yfinance as yf

from broker import AlpacaBroker

SYMBOL          = "GLD"
ENTRY_PRICE     = 407.62
SIDE            = "long"
QTY             = 1
GLD_OLD_BASELINE_STOP = 387.89          # the legitimate pre-mistake stop
CURRENT_STOP_ID = "22c0efb6-6596-4c7c-a6bc-c245ac28307e"  # the $410.07 we placed
CURRENT_STOP_PX = 410.07
CONFIDENCE      = 0.67                   # from data/trade_log.jsonl
SCORE_0_10      = CONFIDENCE * 10.0      # 6.7

LOG_CSV         = "logs/stop_trail_log.csv"


def log(msg):
    print(f"[atr-revise] {msg}", flush=True)


def multiplier_for_score(score: float) -> float:
    if score >= 9.0:
        return 2.0
    if score >= 8.0:
        return 2.5
    return 3.0


def compute_atr14(df: pd.DataFrame) -> float:
    """Wilder ATR(14) on daily bars. Matches hold_classifier._wilder() semantics."""
    hi = df["High"].astype(float).values
    lo = df["Low"].astype(float).values
    cl = df["Close"].astype(float).values
    prev_cl = np.concatenate([[cl[0]], cl[:-1]])
    tr = np.maximum.reduce([hi - lo, np.abs(hi - prev_cl), np.abs(lo - prev_cl)])

    period = 14
    if len(tr) < period:
        return float("nan")
    atr = np.full(len(tr), np.nan)
    atr[period - 1] = np.nanmean(tr[:period])
    for i in range(period, len(tr)):
        atr[i] = atr[i - 1] * (period - 1) / period + tr[i] / period
    return float(atr[-1])


def append_log_row(row: dict):
    os.makedirs("logs", exist_ok=True)
    fields = ["timestamp", "symbol", "side", "entry_price", "current_price",
              "unrealized_pct", "old_stop", "new_stop", "atr", "multiplier", "action_taken"]
    write_header = not os.path.exists(LOG_CSV)
    with open(LOG_CSV, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        if write_header:
            w.writeheader()
        w.writerow({k: row.get(k, "") for k in fields})
    log(f"appended row to {LOG_CSV}")


def main():
    b = AlpacaBroker()
    if not b.connected:
        log("Alpaca not connected. Abort.")
        return

    # ---- 1. fresh position snapshot ----------------------------------------
    positions = {p["symbol"]: p for p in b.get_positions()}
    pos = positions.get(SYMBOL)
    if not pos:
        log(f"No {SYMBOL} position. Abort.")
        return

    curr  = float(pos["current_price"])
    entry = float(pos["avg_entry_price"])
    pnlpc = float(pos["unrealized_plpc"]) * 100
    log(f"{SYMBOL} {SIDE} qty={QTY} entry=${entry:.2f} curr=${curr:.2f} ({pnlpc:+.2f}%)")

    if pnlpc < 1.0:
        log("Position <1% profit — per rules, leave stop alone. No action.")
        return

    # ---- 2. ATR(14) ---------------------------------------------------------
    df = yf.download(SYMBOL, period="40d", interval="1d", progress=False, auto_adjust=False)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df.dropna()
    atr = compute_atr14(df)
    log(f"{SYMBOL} ATR(14) on daily bars = ${atr:.2f}  (from {len(df)} bars, last close ${float(df['Close'].iloc[-1]):.2f})")

    # ---- 3. multiplier from score ------------------------------------------
    mult = multiplier_for_score(SCORE_0_10)
    log(f"{SYMBOL} score={SCORE_0_10:.1f} (confidence {CONFIDENCE:.2f}x10) -> multiplier {mult:.1f}x")

    trail = atr * mult
    if SIDE == "long":
        new_stop = round(curr - trail, 2)
        ratchet_ok = new_stop > GLD_OLD_BASELINE_STOP
    else:
        new_stop = round(curr + trail, 2)
        ratchet_ok = new_stop < GLD_OLD_BASELINE_STOP

    log(f"{SYMBOL} trail = ATR*mult = ${trail:.2f}; raw new_stop = ${new_stop:.2f}")
    log(f"{SYMBOL} ratchet vs original $387.89 baseline -> {'PASS' if ratchet_ok else 'FAIL'}")

    # ---- 4. plan action -----------------------------------------------------
    timestamp = datetime.now().isoformat(timespec="seconds")
    log_row = {
        "timestamp":     timestamp,
        "symbol":        SYMBOL,
        "side":          SIDE,
        "entry_price":   f"{entry:.4f}",
        "current_price": f"{curr:.4f}",
        "unrealized_pct": f"{pnlpc:.2f}",
        "old_stop":      f"{CURRENT_STOP_PX:.2f}",  # the wrong stop we just placed
        "atr":           f"{atr:.4f}",
        "multiplier":    f"{mult:.1f}",
    }

    if ratchet_ok:
        # Replace $410.07 with ATR-based new_stop
        log_row["new_stop"]     = f"{new_stop:.2f}"
        log_row["action_taken"] = f"REVISE: cancel mechanical ${CURRENT_STOP_PX:.2f}, place ATR-based ${new_stop:.2f}"

        log(f"Step A: cancel current stop id={CURRENT_STOP_ID} (${CURRENT_STOP_PX:.2f})")
        try:
            b.cancel_order_by_id(CURRENT_STOP_ID)
            log("  cancel accepted")
        except Exception as e:
            log(f"  cancel FAILED: {e}")
            append_log_row({**log_row, "action_taken": f"FAILED cancel: {e}"})
            return

        log("Step B: waiting for GLD qty to free...")
        ok = b.wait_for_qty_available(SYMBOL, max_wait=8.0)
        log(f"  qty_available cleared: {ok}")

        log(f"Step C: submit new stop sell qty={QTY} stop=${new_stop:.2f}")
        try:
            r = b.submit_stop_order(SYMBOL, qty=QTY, side="sell", stop_price=new_stop)
            log(f"  submitted id={r.get('id')} status={r.get('status')}")
            log_row["action_taken"] += f" (new id={r.get('id')})"
        except Exception as e:
            log(f"  submit FAILED: {e}")
            append_log_row({**log_row, "action_taken": f"FAILED submit ${new_stop:.2f}: {e}"})
            return
    else:
        # Restore original $387.89 baseline since ATR-based would be worse
        log_row["new_stop"]     = f"{GLD_OLD_BASELINE_STOP:.2f}"
        log_row["action_taken"] = f"REVERT: ATR-based ${new_stop:.2f} fails ratchet vs ${GLD_OLD_BASELINE_STOP:.2f}; restore baseline"

        log(f"Step A: cancel current stop id={CURRENT_STOP_ID} (${CURRENT_STOP_PX:.2f})")
        try:
            b.cancel_order_by_id(CURRENT_STOP_ID)
        except Exception as e:
            log(f"  cancel FAILED: {e}")
            append_log_row({**log_row, "action_taken": f"FAILED cancel: {e}"})
            return
        b.wait_for_qty_available(SYMBOL, max_wait=8.0)
        try:
            r = b.submit_stop_order(SYMBOL, qty=QTY, side="sell", stop_price=GLD_OLD_BASELINE_STOP)
            log(f"  restored baseline id={r.get('id')}")
            log_row["action_taken"] += f" (new id={r.get('id')})"
        except Exception as e:
            log(f"  submit FAILED: {e}")
            append_log_row({**log_row, "action_taken": f"FAILED restore: {e}"})
            return

    append_log_row(log_row)
    log("Done.")


if __name__ == "__main__":
    main()
