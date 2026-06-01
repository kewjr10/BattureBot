"""
Coordinator-directed exit sequence for JPM (476sh short) + BAC (636sh short).

STEP 1: Cancel all open JPM orders (frees 204-share reservation).
STEP 2: Limit buy-to-cover 636 BAC @ ask + 0.10%, day TIF (releases margin).
STEP 3: Limit buy-to-cover 476 JPM @ ask + 0.10%, day TIF.
        If insufficient BP, fall back to 272 + remainder later.

Logs each order to data/trade_log.jsonl with
reason=SIGNAL_EXIT_COORDINATOR_DIRECTED.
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


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def append_log(entry: dict) -> None:
    TRADE_LOG.parent.mkdir(parents=True, exist_ok=True)
    with TRADE_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def get_ask(symbol: str) -> tuple[float, float, float]:
    """Return (ask, bid, last) from Alpaca latest_quote."""
    dc = StockHistoricalDataClient(
        api_key=config.ALPACA_API_KEY,
        secret_key=config.ALPACA_SECRET_KEY,
    )
    req = StockLatestQuoteRequest(symbol_or_symbols=[symbol])
    quotes = dc.get_stock_latest_quote(req)
    q = quotes[symbol]
    ask = float(q.ask_price or 0)
    bid = float(q.bid_price or 0)
    last = (ask + bid) / 2 if ask and bid else (ask or bid)
    return ask, bid, last


def round_limit(price: float) -> float:
    """Round to 2 decimals (penny tick for prices >= $1)."""
    return math.floor(price * 100 + 0.5) / 100


def cancel_jpm_orders(broker: AlpacaBroker) -> list[dict]:
    """STEP 1: cancel every open JPM order. Returns list of cancellation results."""
    print("\n" + "=" * 70)
    print("STEP 1 — Cancelling open JPM orders")
    print("=" * 70)

    open_orders = broker.get_open_orders()
    jpm_orders = [o for o in open_orders if o.get("symbol") == "JPM"]
    # Also cancel any nested legs whose root is a JPM order_class entry
    print(f"Found {len(jpm_orders)} open JPM root orders out of "
          f"{len(open_orders)} total open orders.")

    results = []
    for o in jpm_orders:
        oid = o.get("id", "")
        otype = o.get("type", "")
        oside = o.get("side", "")
        oqty = o.get("qty", "")
        ostop = o.get("stop_price") or o.get("limit_price") or ""
        try:
            broker.cancel_order_by_id(oid)
            status = "cancel_accepted"
            err = ""
        except Exception as e:
            status = "cancel_failed"
            err = str(e)
        print(f"  → {oid} {oside} {oqty} {otype} stop/limit={ostop}: {status} {err}")
        results.append({
            "order_id": oid, "type": otype, "side": oside, "qty": oqty,
            "stop_or_limit": ostop, "status": status, "error": err,
        })

    # Log step 1 outcome
    append_log({
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "symbol": "JPM",
        "layer": "SWING",
        "action": "cancel_open_orders",
        "reason": REASON,
        "cancel_timestamp": now_iso(),
        "cancelled_orders": results,
        "note": "Freeing share reservation prior to coordinator-directed exit.",
    })
    return results


def place_cover(broker: AlpacaBroker, symbol: str, qty: int,
                ask: float, bid: float, last: float,
                limit: float) -> dict:
    """Place a limit BUY (buy-to-cover for a short) and log it."""
    print(f"\n  Submitting: BUY {qty} {symbol} @ limit ${limit:.2f}  "
          f"(ask=${ask:.2f}, bid=${bid:.2f}, mid=${last:.2f})  TIF=day")
    try:
        result = broker.place_limit_order(
            symbol=symbol, qty=qty, side="buy",
            limit_price=limit, time_in_force="day",
        )
        oid = result.get("id", "")
        status = result.get("status", "")
        err = ""
        print(f"  → order_id={oid}  status={status}")
    except Exception as e:
        result = {"id": "", "status": "rejected"}
        oid = ""
        status = "rejected"
        err = str(e)
        print(f"  → REJECTED: {err}")

    append_log({
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "symbol": symbol,
        "layer": "SWING",
        "action": "exit",
        "side": "BUY",
        "reason": REASON,
        "exit_date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "qty": qty,
        "limit_price": limit,
        "order_type": "limit",
        "time_in_force": "day",
        "order_id": oid,
        "fill_status": status,
        "ref_quote": {"ask": ask, "bid": bid, "last": last, "ts": now_iso()},
        "rationale": (
            "Coordinator-directed unwind. JPM short printing losses; "
            "BAC closed first to release short margin and improve buying power."
        ),
        "error": err,
    })
    return {"id": oid, "status": status, "error": err, "limit_price": limit, "qty": qty}


def close_bac(broker: AlpacaBroker) -> dict:
    """STEP 2: limit buy-to-cover all 636 BAC shares at ask + 0.10%."""
    print("\n" + "=" * 70)
    print("STEP 2 — Closing BAC short (636 shares)")
    print("=" * 70)

    qty = 636
    ask, bid, last = get_ask("BAC")
    if ask <= 0:
        print(f"  ! No ask available for BAC (ask={ask}). Aborting BAC leg.")
        return {"status": "rejected", "error": "no ask price"}
    limit = round_limit(ask * 1.001)
    return place_cover(broker, "BAC", qty, ask, bid, last, limit)


def close_jpm(broker: AlpacaBroker) -> list[dict]:
    """STEP 3: limit buy-to-cover 476 JPM at ask + 0.10%. Fall back to 272 + 204 if BP-rejected."""
    print("\n" + "=" * 70)
    print("STEP 3 — Closing JPM short (476 shares)")
    print("=" * 70)

    qty_full = 476
    qty_first = 272
    qty_remainder = 204

    ask, bid, last = get_ask("JPM")
    if ask <= 0:
        print(f"  ! No ask available for JPM (ask={ask}). Aborting JPM leg.")
        return [{"status": "rejected", "error": "no ask price"}]
    limit = round_limit(ask * 1.001)

    first_attempt = place_cover(broker, "JPM", qty_full, ask, bid, last, limit)
    if first_attempt["status"] != "rejected":
        return [first_attempt]

    err = (first_attempt.get("error") or "").lower()
    bp_keywords = ("buying power", "insufficient", "insufficient_balance",
                   "not enough", "40310000", "40310002", "bp")
    if not any(k in err for k in bp_keywords):
        print(f"  ! JPM 476 rejected for non-BP reason; NOT retrying with 272.")
        return [first_attempt]

    print(f"  ! 476-share order rejected (likely BP). Falling back to {qty_first} shares now.")
    second = place_cover(broker, "JPM", qty_first, ask, bid, last, limit)
    if second["status"] == "rejected":
        return [first_attempt, second]

    print(f"  ! Submitting remaining {qty_remainder} JPM as a second order "
          f"(may be queued / partially rejected until BAC fill releases BP).")
    third = place_cover(broker, "JPM", qty_remainder, ask, bid, last, limit)
    return [first_attempt, second, third]


def main() -> int:
    broker = AlpacaBroker()
    if not broker.connected:
        print("FATAL: Alpaca broker not connected. Aborting.")
        return 1

    acct_before = broker.get_account()
    print(f"\nPre-exit account: equity=${acct_before['equity']:,.2f}  "
          f"BP=${acct_before['buying_power']:,.2f}")

    # STEP 1
    cancel_results = cancel_jpm_orders(broker)

    # STEP 2
    bac_result = close_bac(broker)

    # STEP 3
    jpm_results = close_jpm(broker)

    acct_after = broker.get_account()
    print("\n" + "=" * 70)
    print("EXECUTION SUMMARY")
    print("=" * 70)
    print(f"  STEP 1 — JPM open orders cancelled: {len(cancel_results)}")
    print(f"  STEP 2 — BAC cover order_id={bac_result.get('id','')!r:36}  "
          f"status={bac_result.get('status','')}  err={bac_result.get('error','')}")
    for i, r in enumerate(jpm_results, 1):
        print(f"  STEP 3.{i} — JPM cover qty={r.get('qty','')} "
              f"order_id={r.get('id','')!r:36}  status={r.get('status','')}  "
              f"err={r.get('error','')}")
    print(f"\nPost-submit account: equity=${acct_after['equity']:,.2f}  "
          f"BP=${acct_after['buying_power']:,.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
