"""
Coordinator-directed execution (2026-06-03):
Both AAPL and SPY bearish (SELL) scores are 0.00 (scorer emits BUY on the
bullish EMA stack) -- far below MIN_SCORE_TREND = 7.80. Per the decision rule,
close all 18 AAPL260717P00295000 puts AND the 1 SPY260710P00722000 put via
market sell-to-close.

Defense-in-depth before each order:
  1. Re-read /v2/positions immediately; abort a symbol if qty/side diverged.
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

# (symbol, expected_min_qty) — the pre-conditions we validated in step 0.
TARGETS = [
    ("AAPL260717P00295000", 18),
    ("SPY260710P00722000", 1),
]

broker = AlpacaBroker()


def get_position(symbol):
    r = requests.get(f"{BASE}/v2/positions/{symbol}", headers=HEADERS, timeout=10)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


def cancel_open_orders_for(symbol):
    r = requests.get(f"{BASE}/v2/orders",
                     headers=HEADERS,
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


for symbol, expected_qty in TARGETS:
    print("=" * 72)
    print(f"CLOSING {symbol}  (expected qty >= {expected_qty})")
    print("=" * 72)

    pos = get_position(symbol)
    if pos is None:
        print(f"  ABORT: no broker position for {symbol} (already closed?). Skipping.")
        continue

    qty = abs(int(float(pos.get("qty", 0))))
    side = pos.get("side")
    print(f"  broker: qty={qty} side={side} mkt_val={pos.get('market_value')} "
          f"upl={pos.get('unrealized_pl')}")

    if side != "long":
        print(f"  ABORT: expected long option position, got side={side}. Skipping for safety.")
        continue
    if qty < expected_qty:
        print(f"  ABORT: broker qty {qty} < expected {expected_qty} -- diverged. Skipping.")
        continue

    n_cancelled = cancel_open_orders_for(symbol)
    if n_cancelled:
        # Let async cancels settle so qty_available frees up.
        time.sleep(1.5)

    print(f"  submitting MARKET DAY sell-to-close qty={qty} ...")
    res = broker.submit_options_order(
        occ_symbol=symbol, qty=qty, side="sell",
        order_type="market", time_in_force="day",
    )
    oid = res.get("id")
    print(f"  order id={oid} status={res.get('status')} "
          f"filled_qty={res.get('filled_qty')} avg={res.get('filled_avg_price')}")

    # Poll for terminal state.
    terminal = {"filled", "canceled", "rejected", "expired", "done_for_day"}
    final = res
    for _ in range(20):
        if not oid:
            break
        time.sleep(1.0)
        final = get_order(oid)
        st = final.get("status")
        if st in terminal:
            break
    print(f"  FINAL: status={final.get('status')} filled_qty={final.get('filled_qty')} "
          f"filled_avg_price={final.get('filled_avg_price')}")

    after = get_position(symbol)
    if after is None:
        print(f"  CONFIRMED: {symbol} position fully closed.")
    else:
        print(f"  REMAINING: {symbol} qty={after.get('qty')} "
              f"(may settle shortly if order just filled).")

print("\n" + "=" * 72)
print("Execution complete. Final position snapshot:")
print("=" * 72)
positions = requests.get(f"{BASE}/v2/positions", headers=HEADERS, timeout=10).json()
for p in positions:
    print(f"  {p.get('symbol'):<24} qty={p.get('qty'):>6} side={p.get('side')} "
          f"mkt_val={p.get('market_value')}")
