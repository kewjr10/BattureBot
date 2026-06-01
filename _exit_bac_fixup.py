"""
Fix-up for the BAC leg of the coordinator-directed exit.

The main _exit_jpm_bac_coordinator.py run found all 636 BAC shares were
reserved against an existing GTC buy-to-close bracket-child limit at $44.89
(order 1be5bec0-dbd8-4186-8962-20ca846dff19). That price is ~12% below the
current ask and would not fill in the coordinator's exit window.

This script:
  1. Cancels the existing BAC reservation order.
  2. Submits a fresh buy-to-cover 636 BAC at ask + 0.10%, day TIF.
  3. Logs both actions to data/trade_log.jsonl with the same
     SIGNAL_EXIT_COORDINATOR_DIRECTED reason as the main script.
"""

from __future__ import annotations

import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockLatestQuoteRequest

import config
from broker import AlpacaBroker

TRADE_LOG = Path("data/trade_log.jsonl")
REASON = "SIGNAL_EXIT_COORDINATOR_DIRECTED"
STALE_BAC_ORDER_ID = "1be5bec0-dbd8-4186-8962-20ca846dff19"
BAC_QTY = 636


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def append_log(entry: dict) -> None:
    TRADE_LOG.parent.mkdir(parents=True, exist_ok=True)
    with TRADE_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def get_quote(symbol: str) -> tuple[float, float, float]:
    dc = StockHistoricalDataClient(
        api_key=config.ALPACA_API_KEY,
        secret_key=config.ALPACA_SECRET_KEY,
    )
    quotes = dc.get_stock_latest_quote(
        StockLatestQuoteRequest(symbol_or_symbols=[symbol])
    )
    q = quotes[symbol]
    ask = float(q.ask_price or 0)
    bid = float(q.bid_price or 0)
    last = (ask + bid) / 2 if (ask and bid) else (ask or bid)
    return ask, bid, last


def round_limit(price: float) -> float:
    return math.floor(price * 100 + 0.5) / 100


def main() -> int:
    broker = AlpacaBroker()
    acct = broker.get_account()
    print(f"Pre-fixup account: equity=${float(acct['equity']):,.2f}  "
          f"BP=${float(acct['buying_power']):,.2f}")

    # --- Step A: cancel stale BAC bracket-child ---
    print("\n" + "=" * 70)
    print(f"STEP A - Cancelling stale BAC order {STALE_BAC_ORDER_ID}")
    print("=" * 70)
    try:
        broker.cancel_order_by_id(STALE_BAC_ORDER_ID)
        cancel_status = "cancel_accepted"
        cancel_err = ""
    except Exception as e:
        cancel_status = "cancel_failed"
        cancel_err = str(e)
    print(f"  -> {STALE_BAC_ORDER_ID}: {cancel_status} {cancel_err}")

    append_log({
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "symbol": "BAC",
        "layer": "SWING",
        "action": "cancel_open_orders",
        "reason": REASON,
        "cancel_timestamp": now_iso(),
        "cancelled_orders": [{
            "order_id": STALE_BAC_ORDER_ID,
            "type": "limit",
            "side": "buy",
            "qty": str(BAC_QTY),
            "stop_or_limit": "44.89",
            "status": cancel_status,
            "error": cancel_err,
        }],
        "note": "Cancelling GTC take-profit bracket-child to free BAC shares "
                "for coordinator-directed market-following exit.",
    })

    if cancel_status != "cancel_accepted":
        print(f"\nCancel failed; aborting BAC cover submission. err={cancel_err}")
        return 1

    # --- Step B: submit BAC cover at ask + 0.10% ---
    print("\n" + "=" * 70)
    print(f"STEP B - Submitting BAC buy-to-cover {BAC_QTY} @ ask + 0.10%")
    print("=" * 70)
    ask, bid, last = get_quote("BAC")
    limit = round_limit(ask * 1.001)
    print(f"  Quote: ask=${ask:.2f}  bid=${bid:.2f}  mid=${last:.2f}  "
          f"limit=${limit:.2f}")

    try:
        result = broker.place_limit_order(
            symbol="BAC", qty=BAC_QTY, side="buy",
            limit_price=limit, time_in_force="day",
        )
        oid = result.get("id", "")
        status = result.get("status", "")
        err = ""
        print(f"  -> order_id={oid}  status={status}")
    except Exception as e:
        oid = ""
        status = "rejected"
        err = str(e)
        print(f"  -> REJECTED: {err}")

    append_log({
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "symbol": "BAC",
        "layer": "SWING",
        "action": "exit",
        "side": "BUY",
        "reason": REASON,
        "exit_date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "qty": BAC_QTY,
        "limit_price": limit,
        "order_type": "limit",
        "time_in_force": "day",
        "order_id": oid,
        "fill_status": status,
        "ref_quote": {"ask": ask, "bid": bid, "last": last, "ts": now_iso()},
        "rationale": (
            "Coordinator-directed unwind. Stale GTC bracket-child at $44.89 "
            "cancelled to free shares; replaced with day-limit at ask + 0.10%."
        ),
        "error": err,
    })

    acct2 = broker.get_account()
    print(f"\nPost-submit account: equity=${float(acct2['equity']):,.2f}  "
          f"BP=${float(acct2['buying_power']):,.2f}")

    print("\n" + "=" * 70)
    print("FIXUP SUMMARY")
    print("=" * 70)
    print(f"  Cancel  - {STALE_BAC_ORDER_ID}: {cancel_status}")
    print(f"  Submit  - BAC qty={BAC_QTY} order_id='{oid}' status='{status}' "
          f"err='{err}'")
    return 0 if status not in ("rejected",) else 2


if __name__ == "__main__":
    sys.exit(main())
