"""
place_gld_breakeven_stop.py - One-shot: place GTC stop-sell on GLD at break-even.

Steps:
  1. List open orders, cancel any existing stop-sell orders on GLD.
  2. Wait for qty_available to clear (cancels are async on Alpaca).
  3. Submit a new GTC stop-sell at the computed break-even price.
  4. Log the result (ASCII-only).
"""

import logging
import sys

from broker import AlpacaBroker

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("gld_breakeven_stop")

SYMBOL = "GLD"
QTY = 1
SIDE = "sell"
STOP_PRICE = 407.63  # break-even floor (entry 407.62 + ~0.01145 fees per share)


def main() -> int:
    broker = AlpacaBroker()
    if not broker.connected:
        logger.error("Alpaca broker not connected. Aborting.")
        return 2

    # 1) Cancel any existing stop-sell orders on GLD.
    try:
        open_orders = broker.get_open_orders()
    except Exception as exc:
        logger.error("get_open_orders failed: %s", exc)
        return 3

    gld_stop_sells = [
        o for o in open_orders
        if (o.get("symbol") or "").upper() == SYMBOL
        and (o.get("side") or "").lower() == "sell"
        and (o.get("type") or "").lower() in ("stop", "stop_limit")
    ]
    logger.info(
        "Open orders on %s: total=%d, stop-sell candidates=%d",
        SYMBOL, sum(1 for o in open_orders if (o.get("symbol") or "").upper() == SYMBOL),
        len(gld_stop_sells),
    )

    for o in gld_stop_sells:
        oid = o.get("id", "")
        logger.info(
            "Cancelling existing GLD stop-sell id=%s type=%s stop_price=%s status=%s",
            oid, o.get("type"), o.get("stop_price"), o.get("status"),
        )
        try:
            broker.cancel_order_by_id(oid)
        except Exception as exc:
            logger.error("Cancel of %s failed: %s", oid, exc)
            return 4

    # 2) Wait for the position's reserved qty to clear.
    if not broker.wait_for_qty_available(SYMBOL, max_wait=10.0):
        logger.error("Timeout waiting for %s qty_available to clear.", SYMBOL)
        return 5
    logger.info("%s qty_available is clear; ready to submit new stop.", SYMBOL)

    # 3) Submit the new GTC stop-sell at the break-even price.
    try:
        result = broker.submit_stop_order(
            symbol=SYMBOL,
            qty=QTY,
            side=SIDE,
            stop_price=STOP_PRICE,
            time_in_force="gtc",
        )
    except Exception as exc:
        logger.error("submit_stop_order failed: %s", exc)
        return 6

    # 4) Log and confirm.
    logger.info(
        "Submitted GTC stop-sell: symbol=%s qty=%d side=%s stop_price=%.2f id=%s status=%s",
        SYMBOL, QTY, SIDE, STOP_PRICE, result.get("id"), result.get("status"),
    )

    status = (result.get("status") or "").lower()
    accepted_statuses = {"accepted", "new", "pending_new", "held", "accepted_for_bidding"}
    if status in accepted_statuses or status.startswith("accept"):
        logger.info("Order accepted by Alpaca (status=%s).", status)
        return 0
    if status in {"rejected", "canceled", "expired"}:
        logger.error("Order NOT accepted (status=%s).", status)
        return 7
    logger.info("Order submitted with status=%s (treating as accepted).", status)
    return 0


if __name__ == "__main__":
    sys.exit(main())
