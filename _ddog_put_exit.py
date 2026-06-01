"""
_ddog_put_exit.py — Coordinator-directed DDOG put exit: STEP 2 of 2.

Places sell-to-close LIMIT $0.01 GTC orders on every long DDOG put position
that does NOT already have an open sell order. Idempotent: re-checks open
orders immediately before placing so re-runs never create duplicates.
"""

import re
import json
import requests

from config import ALPACA_API_KEY, ALPACA_SECRET_KEY, BROKER_MODE

BASE = "https://paper-api.alpaca.markets" if BROKER_MODE != "LIVE" else "https://api.alpaca.markets"
HEADERS = {
    "APCA-API-KEY-ID":     ALPACA_API_KEY,
    "APCA-API-SECRET-KEY": ALPACA_SECRET_KEY,
}
DDOG_PUT_RE = re.compile(r"^DDOG\d{6}P\d{8}$")


def get_json(path, **params):
    r = requests.get(f"{BASE}{path}", headers=HEADERS, params=params or None, timeout=30)
    r.raise_for_status()
    return r.json()


# --- 1. Long DDOG puts ------------------------------------------------------
positions = get_json("/v2/positions")
ddog_puts = [p for p in positions if DDOG_PUT_RE.match(p["symbol"]) and float(p["qty"]) > 0]

# --- 2. Fresh read of open sell orders (race/duplicate guard) ---------------
open_orders = get_json("/v2/orders", status="open", limit=500, nested="true")
covered = {
    od["symbol"] for od in open_orders
    if DDOG_PUT_RE.match(od.get("symbol", "")) and od.get("side") == "sell"
}

need_order = [p for p in ddog_puts if p["symbol"] not in covered]

print(f"Long DDOG puts: {len(ddog_puts)} | already covered: {len(covered)} | "
      f"to place: {len(need_order)}\n")

# --- 3. Place sell-to-close LIMIT 0.01 GTC ----------------------------------
placed = []
for p in need_order:
    body = {
        "symbol":        p["symbol"],
        "qty":           str(int(float(p["qty"]))),
        "side":          "sell",
        "type":          "limit",
        "limit_price":   "0.01",
        "time_in_force": "gtc",
    }
    resp = requests.post(f"{BASE}/v2/orders", headers=HEADERS, json=body, timeout=30)
    if resp.status_code in (200, 201):
        od = resp.json()
        placed.append(od)
        print(f"PLACED  {p['symbol']}  qty={body['qty']}  id={od['id']}  status={od['status']}")
    else:
        print(f"FAILED  {p['symbol']}  HTTP {resp.status_code}: {resp.text}")

print("\n--- SUMMARY ---")
print(f"DDOG puts found:      {len(ddog_puts)}")
print(f"Already had order:    {len(covered)}")
print(f"Orders placed now:    {len(placed)}")
print("Order IDs placed:     " + (", ".join(o["id"] for o in placed) if placed else "(none)"))
