"""
_close_ambiguous_floor_gld.py — apply two new rules:

  R1: GLD stop floor = entry price $407.62. If the ATR-based formula would
      put the stop below entry, raise it to entry. A profitable position must
      not become a loss.

  R2: Any position whose live score is within +/-0.25 of the 8.0 conviction
      threshold (i.e. score in [7.75, 8.25]) is AMBIGUOUS. Tie goes to
      capital preservation -> close the position.

Current state going into this run (from prior CSV log):
  BAC short -636  @ $51.01 entry, +0.49% pnl, live score 8.0 -> AMBIGUOUS -> CLOSE
  FXY long    1   @ $57.57 entry, +0.10% pnl, live score 5.5 -> keep
  GLD long    1   @ $407.62 entry, +1.27% pnl, live score 4.0, stop $406 -> RAISE to $407.62
  JPM short -476  @ $297.92 entry, +0.41% pnl, live score 9.0 -> keep
  SMH long   39   @ $598.80 entry, +0.36% pnl, live score 9.0 -> keep
"""

import csv
import os
import time
from datetime import datetime

from broker import AlpacaBroker

LOG_CSV = "logs/stop_trail_log.csv"

CONVICTION_THRESHOLD = 8.0
AMBIGUITY_BAND       = 0.25

GLD_ENTRY_FLOOR = 407.62


def log(m): print(f"[close+floor] {m}", flush=True)


def append_log(row):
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
        log("Alpaca not connected. Abort.")
        return

    ts = datetime.now().isoformat(timespec="seconds")

    # ---- R2: close BAC (ambiguous score 8.0) -------------------------------
    positions = {p["symbol"]: p for p in b.get_positions()}
    bac = positions.get("BAC")
    if not bac:
        log("BAC position not found (already closed?). Skipping R2.")
    else:
        bac_qty   = abs(int(float(bac["qty"])))
        bac_side  = bac["side"]                    # short
        bac_entry = float(bac["avg_entry_price"])
        bac_curr  = float(bac["current_price"])
        bac_pnl   = float(bac["unrealized_pl"])
        bac_pnlpc = float(bac["unrealized_plpc"]) * 100
        log(f"R2 BAC ambiguous (score 8.0 in [{CONVICTION_THRESHOLD-AMBIGUITY_BAND}, "
            f"{CONVICTION_THRESHOLD+AMBIGUITY_BAND}]). Close {bac_side} {bac_qty} sh.")

        # cancel BAC TP first to free qty for close
        orders = b.get_open_orders()
        bac_tp_id = None
        for o in orders:
            if o["symbol"] == "BAC" and o["side"] == "buy" and o["type"] == "limit":
                bac_tp_id = o["id"]
                break
        if bac_tp_id:
            log(f"  cancel BAC TP id={bac_tp_id[:8]}")
            try:
                b.cancel_order_by_id(bac_tp_id)
            except Exception as e:
                log(f"  cancel BAC TP FAILED: {e}")
                append_log({
                    "timestamp": ts, "symbol": "BAC", "side": bac_side,
                    "entry_price": f"{bac_entry:.4f}", "current_price": f"{bac_curr:.4f}",
                    "unrealized_pct": f"{bac_pnlpc:.2f}",
                    "old_stop": "none", "new_stop": "none",
                    "atr": "", "multiplier": "",
                    "action_taken": f"R2 ambiguous-close FAILED cancel TP: {e}",
                })
                return

        ok = b.wait_for_qty_available("BAC", max_wait=8.0)
        log(f"  qty available: {ok}")

        # close short -> buy 636 market
        close_side_str = "buy" if bac_side == "short" else "sell"
        log(f"  market {close_side_str} {bac_qty} BAC to close short")
        try:
            r = b.place_order("BAC", qty=bac_qty, side=close_side_str, order_type="market")
            fill_qty = r.get("filled_qty", 0)
            fill_px  = r.get("filled_avg_price", 0.0)
            log(f"  order id={r.get('id','')[:8]} status={r.get('status')} "
                f"filled_qty={fill_qty} @ ${fill_px}")
            # Wait briefly for fill to settle
            time.sleep(1.5)
            # Re-check position to get realized state
            after = {p["symbol"]: p for p in b.get_positions()}
            still = after.get("BAC")
            if still is None:
                log(f"  BAC position closed. Approx realized P&L: ${bac_pnl:.2f} "
                    f"({bac_pnlpc:+.2f}%)")
                action = (f"R2 ambiguous-close: market {close_side_str} {bac_qty} BAC; "
                          f"approx realized ${bac_pnl:.2f} ({bac_pnlpc:+.2f}%); "
                          f"close_id={r.get('id','')[:8]}")
            else:
                rem = int(float(still.get("qty", 0)))
                log(f"  BAC still shows qty={rem} after close attempt")
                action = (f"R2 ambiguous-close partial: market {close_side_str} {bac_qty} BAC; "
                          f"residual qty={rem}; close_id={r.get('id','')[:8]}")

            append_log({
                "timestamp": ts, "symbol": "BAC", "side": bac_side,
                "entry_price": f"{bac_entry:.4f}", "current_price": f"{bac_curr:.4f}",
                "unrealized_pct": f"{bac_pnlpc:.2f}",
                "old_stop": "none", "new_stop": "CLOSED",
                "atr": "", "multiplier": "",
                "action_taken": action,
            })
        except Exception as e:
            log(f"  market close FAILED: {e}")
            append_log({
                "timestamp": ts, "symbol": "BAC", "side": bac_side,
                "entry_price": f"{bac_entry:.4f}", "current_price": f"{bac_curr:.4f}",
                "unrealized_pct": f"{bac_pnlpc:.2f}",
                "old_stop": "none", "new_stop": "none",
                "atr": "", "multiplier": "",
                "action_taken": f"R2 ambiguous-close FAILED submit: {e}",
            })

    # ---- R1: GLD stop floor -------------------------------------------------
    positions = {p["symbol"]: p for p in b.get_positions()}
    gld = positions.get("GLD")
    if not gld:
        log("GLD position missing. Skip R1.")
        return

    gld_qty   = abs(int(float(gld["qty"])))
    gld_entry = float(gld["avg_entry_price"])
    gld_curr  = float(gld["current_price"])
    gld_pnlpc = float(gld["unrealized_plpc"]) * 100

    # find current GLD stop
    orders = b.get_open_orders()
    gld_stop_id = None
    gld_stop_px = None
    for o in orders:
        if o["symbol"] == "GLD" and o["type"] == "stop":
            gld_stop_id = o["id"]
            gld_stop_px = float(o["stop_price"])
            break

    if gld_stop_id is None:
        log("R1 no existing GLD stop — placing entry-floor stop directly")
        ok = b.wait_for_qty_available("GLD", max_wait=8.0)
        try:
            r = b.submit_stop_order("GLD", qty=gld_qty, side="sell", stop_price=GLD_ENTRY_FLOOR)
            log(f"  placed entry-floor stop id={r.get('id','')[:8]} @ ${GLD_ENTRY_FLOOR:.2f}")
            append_log({
                "timestamp": ts, "symbol": "GLD", "side": "long",
                "entry_price": f"{gld_entry:.4f}", "current_price": f"{gld_curr:.4f}",
                "unrealized_pct": f"{gld_pnlpc:.2f}",
                "old_stop": "none", "new_stop": f"{GLD_ENTRY_FLOOR:.2f}",
                "atr": "", "multiplier": "floor",
                "action_taken": f"R1 entry-floor place: ${GLD_ENTRY_FLOOR:.2f} (no existing stop)",
            })
        except Exception as e:
            log(f"  FAILED: {e}")
        return

    if gld_stop_px >= GLD_ENTRY_FLOOR:
        log(f"R1 GLD stop ${gld_stop_px:.2f} already >= entry floor ${GLD_ENTRY_FLOOR:.2f}; no change")
        append_log({
            "timestamp": ts, "symbol": "GLD", "side": "long",
            "entry_price": f"{gld_entry:.4f}", "current_price": f"{gld_curr:.4f}",
            "unrealized_pct": f"{gld_pnlpc:.2f}",
            "old_stop": f"{gld_stop_px:.2f}", "new_stop": f"{gld_stop_px:.2f}",
            "atr": "", "multiplier": "floor",
            "action_taken": f"R1 entry-floor noop: stop ${gld_stop_px:.2f} already >= ${GLD_ENTRY_FLOOR:.2f}",
        })
        return

    log(f"R1 raise GLD stop ${gld_stop_px:.2f} -> ${GLD_ENTRY_FLOOR:.2f} (entry floor)")
    try:
        b.cancel_order_by_id(gld_stop_id)
    except Exception as e:
        log(f"  cancel old stop FAILED: {e}")
        append_log({
            "timestamp": ts, "symbol": "GLD", "side": "long",
            "entry_price": f"{gld_entry:.4f}", "current_price": f"{gld_curr:.4f}",
            "unrealized_pct": f"{gld_pnlpc:.2f}",
            "old_stop": f"{gld_stop_px:.2f}", "new_stop": f"{gld_stop_px:.2f}",
            "atr": "", "multiplier": "floor",
            "action_taken": f"R1 FAILED cancel: {e}",
        })
        return

    ok = b.wait_for_qty_available("GLD", max_wait=8.0)
    log(f"  GLD qty cleared: {ok}")
    try:
        r = b.submit_stop_order("GLD", qty=gld_qty, side="sell", stop_price=GLD_ENTRY_FLOOR)
        new_id = r.get("id", "")
        log(f"  placed new stop id={new_id[:8]} @ ${GLD_ENTRY_FLOOR:.2f}")
        append_log({
            "timestamp": ts, "symbol": "GLD", "side": "long",
            "entry_price": f"{gld_entry:.4f}", "current_price": f"{gld_curr:.4f}",
            "unrealized_pct": f"{gld_pnlpc:.2f}",
            "old_stop": f"{gld_stop_px:.2f}", "new_stop": f"{GLD_ENTRY_FLOOR:.2f}",
            "atr": "", "multiplier": "floor",
            "action_taken": f"R1 entry-floor raise: ${gld_stop_px:.2f} -> ${GLD_ENTRY_FLOOR:.2f}; new_id={new_id[:8]}",
        })
    except Exception as e:
        log(f"  submit new stop FAILED: {e}")
        append_log({
            "timestamp": ts, "symbol": "GLD", "side": "long",
            "entry_price": f"{gld_entry:.4f}", "current_price": f"{gld_curr:.4f}",
            "unrealized_pct": f"{gld_pnlpc:.2f}",
            "old_stop": f"{gld_stop_px:.2f}", "new_stop": "none",
            "atr": "", "multiplier": "floor",
            "action_taken": f"R1 FAILED submit ${GLD_ENTRY_FLOOR:.2f}: {e}",
        })

    log("Done.")


if __name__ == "__main__":
    main()
