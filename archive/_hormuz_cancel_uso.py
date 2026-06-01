"""Cancel the USO bracket order (id=c5201ef6...). Verify cancellation and
append an audit row to data/trade_log.jsonl.

XOM order 62c4aa42 must remain untouched.
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
import config

assert getattr(config, "BROKER_MODE", "") == "PAPER", "BROKER_MODE must be PAPER"

TRADING_URL = "https://paper-api.alpaca.markets"
HEADERS = {
    "APCA-API-KEY-ID":     config.ALPACA_API_KEY,
    "APCA-API-SECRET-KEY": config.ALPACA_SECRET_KEY,
    "Content-Type":        "application/json",
}

USO_ORDER_ID = "c5201ef6-b631-4ea1-ac45-8e4014a3c394"
XOM_ORDER_ID = "62c4aa42-e3e6-4f15-9c2f-446b1432d51c"


def get_order(order_id: str) -> dict:
    r = requests.get(
        f"{TRADING_URL}/v2/orders/{order_id}",
        headers=HEADERS,
        params={"nested": "true"},
        timeout=10,
    )
    r.raise_for_status()
    return r.json()


def main() -> int:
    print("=" * 70)
    print("Cancel USO bracket order")
    print("=" * 70)

    # 1. Sanity: confirm USO order belongs to USO and XOM is still live and untouched.
    uso_before = get_order(USO_ORDER_ID)
    print(f"\nUSO order {USO_ORDER_ID[:8]} BEFORE cancel:")
    print(f"  symbol={uso_before.get('symbol')}  side={uso_before.get('side')}  "
          f"qty={uso_before.get('qty')}  status={uso_before.get('status')}  "
          f"limit={uso_before.get('limit_price')}")
    assert uso_before.get("symbol") == "USO", "id does not point to USO!"
    assert uso_before.get("side") == "buy", "id is not a buy order!"

    xom_before = get_order(XOM_ORDER_ID)
    print(f"XOM order {XOM_ORDER_ID[:8]} BEFORE cancel (must remain live):")
    print(f"  symbol={xom_before.get('symbol')}  side={xom_before.get('side')}  "
          f"qty={xom_before.get('qty')}  status={xom_before.get('status')}  "
          f"limit={xom_before.get('limit_price')}")
    assert xom_before.get("symbol") == "XOM", "XOM id mismatch!"

    # 2. DELETE the USO order.
    print(f"\nDELETE /v2/orders/{USO_ORDER_ID[:8]}...")
    r = requests.delete(
        f"{TRADING_URL}/v2/orders/{USO_ORDER_ID}",
        headers=HEADERS,
        timeout=10,
    )
    print(f"  HTTP {r.status_code}")
    if r.status_code not in (200, 204, 207):
        print(f"  body: {r.text[:500]}")
        return 2

    # 3. Poll until canceled/expired/done. Alpaca cancels are async.
    print("\nPolling USO order status (cancel is async)...")
    final = None
    for i in range(15):
        time.sleep(0.5)
        uso_after = get_order(USO_ORDER_ID)
        status = uso_after.get("status", "?")
        legs = uso_after.get("legs") or []
        leg_status = [(leg.get("type"), leg.get("status")) for leg in legs]
        print(f"  poll #{i+1}: status={status}  legs={leg_status}")
        if status in ("canceled", "expired", "filled", "rejected", "done_for_day"):
            final = uso_after
            break
    if final is None:
        final = uso_after  # last seen
        print("  WARNING: did not reach terminal status in 15 polls; last status used")

    # 4. Re-verify XOM untouched.
    xom_after = get_order(XOM_ORDER_ID)
    print(f"\nXOM order AFTER USO cancel (sanity):")
    print(f"  status={xom_after.get('status')}  limit={xom_after.get('limit_price')}  "
          f"qty={xom_after.get('qty')}")
    assert xom_after.get("status") in ("accepted", "new", "partially_filled", "filled"), \
        "XOM order changed unexpectedly!"

    # 5. Append audit row to trade_log.jsonl.
    cancel_entry = {
        "date":           datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "symbol":         "USO",
        "layer":          "SWING",
        "action":         "cancel",
        "side":           "BUY",
        "cancel_date":    datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "original_order_id":  USO_ORDER_ID,
        "original_entry_price": float(uso_before.get("limit_price") or 0.0),
        "qty":            int(float(uso_before.get("qty") or 0)),
        "fill_status":    final.get("status", "unknown"),
        "filled_qty":     int(float(final.get("filled_qty") or 0)),
        "reason":         "user_decision_no_uso",
        "rationale":      (
            "User cancelled USO leg pre-fill. USO is a futures-roll ETF whose "
            "price action distorts the underlying Brent move in contango (negative "
            "roll yield drags returns; structural carry costs compound over the "
            "expected 6+ month thesis horizon). XOM equity leg retained as the "
            "vehicle for Hormuz structural long exposure."
        ),
        "thesis_at_cancel": "hormuz_structural_long",
        "tier":             "tranche_1_half_size",
        "manually_initiated": True,
        "macro_state_at_cancel": {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "source":    "manual_coordinator_approved",
        },
        "xom_retained_order_id": XOM_ORDER_ID,
    }
    log_path = Path(__file__).parent / "data" / "trade_log.jsonl"
    with log_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(cancel_entry) + "\n")
    print(f"\ntrade_log.jsonl: appended cancel entry for USO order {USO_ORDER_ID[:8]}.")

    print("\n" + "=" * 70)
    print(f"DONE. USO final status: {final.get('status','?')}.  XOM left untouched.")
    print("=" * 70)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
