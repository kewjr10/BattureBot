"""
_adjust_protective_orders.py - one-shot adjustment per user instructions.

Plan (after state inspection at 2026-05-28):
  - BAC (-636 short, +0.49%)  : SKIP (below 1% threshold)
  - FXY (+1 long,  +0.14%)    : SKIP (below 1% threshold)
  - GLD (+1 long,  +1.22%)    : tighten stop $387.89 -> ~$410.13 (lock 50% of $4.99 gain)
  - JPM (-476 short, +0.43%)  : SKIP stop/TP adjust (below 1%); CANCEL duplicate TP $263.39
  - SMH (+39 long, +0.12%)    : SKIP (below 1% threshold)

Order ids (captured at 12:38 local):
  GLD stop $387.89 : 492c567f-f8c7-470f-b559-37ea5cfcc3db
  JPM dup  $263.39 : 30b5580e-4c6e-4224-b012-bf5c6f48794e
"""

import time
from broker import AlpacaBroker

GLD_OLD_STOP_ID = "492c567f-f8c7-470f-b559-37ea5cfcc3db"
JPM_DUP_TP_ID   = "30b5580e-4c6e-4224-b012-bf5c6f48794e"

LOCK_FRACTION = 0.50

def log(msg):
    print(f"[adjust] {msg}", flush=True)

def main():
    b = AlpacaBroker()
    if not b.connected:
        log("Alpaca not connected. Abort.")
        return

    # ---- snapshot positions for math ------------------------------------------
    positions = {p["symbol"]: p for p in b.get_positions()}
    gld = positions.get("GLD")
    if not gld:
        log("No GLD position found. Abort GLD adjustment.")
        return

    entry = float(gld["avg_entry_price"])
    curr  = float(gld["current_price"])
    qty   = abs(int(float(gld["qty"])))
    side  = gld["side"]  # 'long'
    pnl   = float(gld["unrealized_pl"])
    pnlpc = float(gld["unrealized_plpc"]) * 100
    log(f"GLD {side} qty={qty} entry=${entry:.2f} curr=${curr:.2f} upl=${pnl:.2f} ({pnlpc:+.2f}%)")

    # 50%-of-gain trailing stop for a long: stop = entry + frac * (curr - entry)
    gain_per_share = curr - entry
    new_stop = round(entry + LOCK_FRACTION * gain_per_share, 2)
    log(f"GLD new stop target: ${new_stop:.2f} (locks ${new_stop - entry:.2f}/sh = {LOCK_FRACTION*100:.0f}% of ${gain_per_share:.2f} gain)")

    # ---- step A: cancel JPM duplicate TP --------------------------------------
    log(f"Step A: cancel JPM duplicate TP id={JPM_DUP_TP_ID} (limit $263.39, 136 sh)")
    try:
        b.cancel_order_by_id(JPM_DUP_TP_ID)
        log("Step A: cancel request accepted (async).")
    except Exception as e:
        log(f"Step A FAILED: {e}")

    # ---- step B: cancel old GLD stop ------------------------------------------
    log(f"Step B: cancel GLD old stop id={GLD_OLD_STOP_ID} (stop $387.89, 1 sh)")
    try:
        b.cancel_order_by_id(GLD_OLD_STOP_ID)
        log("Step B: cancel request accepted (async).")
    except Exception as e:
        log(f"Step B FAILED: {e}")
        return

    # ---- step C: wait for GLD qty to free ------------------------------------
    log("Step C: waiting up to 8s for GLD qty_available to clear...")
    ok = b.wait_for_qty_available("GLD", max_wait=8.0, poll_interval=0.4)
    if not ok:
        log("Step C: WARNING qty not freed in 8s. Proceeding anyway.")
    else:
        log("Step C: GLD qty available.")

    # ---- step D: submit new GLD stop ------------------------------------------
    log(f"Step D: submit new GLD stop sell qty=1 stop=${new_stop:.2f}")
    try:
        r = b.submit_stop_order("GLD", qty=1, side="sell", stop_price=new_stop)
        log(f"Step D: submitted id={r.get('id')} status={r.get('status')}")
    except Exception as e:
        log(f"Step D FAILED: {e}")
        return

    log("Done. Re-inspect to verify.")

if __name__ == "__main__":
    main()
