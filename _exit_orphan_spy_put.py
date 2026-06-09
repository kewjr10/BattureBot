"""
Coordinator-directed execution (2026-06-04):
Close orphan hedge SPY260710P00715000 (1 contract, long). This put orphaned
after a swing break-even stop filled and the internal book never reconciled,
suppressing hedge-release. Pre-condition validated live: qty=1, side=long.

Defense-in-depth:
  1. Re-read /v2/positions immediately; abort if qty/side diverged.
  2. Cancel any resting open orders on the symbol (frees held qty).
  3. Submit MARKET DAY sell-to-close for the full broker qty.
  4. Poll for terminal fill and confirm the position closed.
"""
import time
import requests

import config
from broker import AlpacaBroker

BASE = "https://paper-api.alpaca.markets"
HEADERS = {
    "APCA-API-KEY-ID": config.ALPACA_API_KEY,
    "APCA-API-SECRET-KEY": config.ALPACA_SECRET_KEY,
}

SYMBOL = "SPY260710P00715000"
EXPECTED_QTY = 1

broker = AlpacaBroker()


def get_position(symbol):
    r = requests.get(f"{BASE}/v2/positions/{symbol}", headers=HEADERS, timeout=10)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


def cancel_open_orders_for(symbol):
    r = requests.get(f"{BASE}/v2/orders", headers=HEADERS,
                     params={"status": "open", "symbols": symbol, "limit": 500},
                     timeout=10)
    r.raise_for_status()
    orders = r.json()
    for o in orders:
        oid = o.get("id")
        dr = requests.delete(f"{BASE}/v2/orders/{oid}", headers=HEADERS, timeout=10)
        print(f"    cancelled resting order {oid} ({o.get('side')} {o.get('type')} "
              f"qty={o.get('qty')}) -> {dr.status_code}")
    return len(orders)


def get_order(oid):
    r = requests.get(f"{BASE}/v2/orders/{oid}", headers=HEADERS, timeout=10)
    r.raise_for_status()
    return r.json()


print("=" * 72)
print(f"CLOSING {SYMBOL}  (expected qty == {EXPECTED_QTY})")
print("=" * 72)

pos = get_position(SYMBOL)
if pos is None:
    print(f"  ABORT: no broker position for {SYMBOL} (already closed?).")
    raise SystemExit(0)

qty = abs(int(float(pos.get("qty", 0))))
side = pos.get("side")
print(f"  broker: qty={qty} side={side} mkt_val={pos.get('market_value')} "
      f"upl={pos.get('unrealized_pl')}")

if side != "long":
    print(f"  ABORT: expected long option position, got side={side}.")
    raise SystemExit(1)
if qty != EXPECTED_QTY:
    print(f"  ABORT: broker qty {qty} != expected {EXPECTED_QTY} -- diverged.")
    raise SystemExit(1)

n_cancelled = cancel_open_orders_for(SYMBOL)
if n_cancelled:
    time.sleep(1.5)

print(f"  submitting MARKET DAY sell-to-close qty={qty} ...")
res = broker.submit_options_order(
    occ_symbol=SYMBOL, qty=qty, side="sell",
    order_type="market", time_in_force="day",
)
oid = res.get("id")
print(f"  order id={oid} status={res.get('status')} "
      f"filled_qty={res.get('filled_qty')} avg={res.get('filled_avg_price')}")

terminal = {"filled", "canceled", "rejected", "expired", "done_for_day"}
final = res
for _ in range(20):
    if not oid:
        break
    time.sleep(1.0)
    final = get_order(oid)
    if final.get("status") in terminal:
        break
print(f"  FINAL: status={final.get('status')} filled_qty={final.get('filled_qty')} "
      f"filled_avg_price={final.get('filled_avg_price')}")

after = get_position(SYMBOL)
if after is None:
    print(f"  CONFIRMED: {SYMBOL} position fully closed.")
else:
    print(f"  REMAINING: {SYMBOL} qty={after.get('qty')} "
          f"(may settle shortly if order just filled).")
