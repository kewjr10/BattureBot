"""
_ddog_put_inventory.py — READ-ONLY pre-execution inventory.
Coordinator-directed DDOG put exit: STEP 1 of 2 (no orders placed here).

Lists all long DDOG put option positions and any currently-open sell orders
against them, so account state can be verified before any sell-to-close orders
are placed.
"""

import re
import requests

from config import ALPACA_API_KEY, ALPACA_SECRET_KEY, BROKER_MODE
from alpaca_endpoint import resolve_alpaca_base

# Read-only inventory. Double-guard endpoint resolution so a misconfigured
# BROKER_MODE can never point this at the live account: live requires BOTH
# BROKER_MODE == "LIVE" AND TRADING_MODE == "LIVE".
BASE = resolve_alpaca_base()
HEADERS = {
    "APCA-API-KEY-ID":     ALPACA_API_KEY,
    "APCA-API-SECRET-KEY": ALPACA_SECRET_KEY,
}

# OCC symbol for a DDOG put: underlying + YYMMDD + 'P' + 8-digit strike
DDOG_PUT_RE = re.compile(r"^DDOG\d{6}P\d{8}$")

print(f"BROKER_MODE={BROKER_MODE}  BASE={BASE}\n")

# --- Account snapshot -------------------------------------------------------
acct = requests.get(f"{BASE}/v2/account", headers=HEADERS, timeout=30)
acct.raise_for_status()
a = acct.json()
print(f"ACCOUNT {a.get('account_number')}  status={a.get('status')}  "
      f"equity={a.get('equity')}  options_buying_power={a.get('options_buying_power')}\n")

# --- Positions --------------------------------------------------------------
r = requests.get(f"{BASE}/v2/positions", headers=HEADERS, timeout=30)
r.raise_for_status()
positions = r.json()
print(f"Total positions: {len(positions)}")

ddog_puts = [
    p for p in positions
    if DDOG_PUT_RE.match(p["symbol"]) and float(p["qty"]) > 0
]
print(f"Long DDOG put positions: {len(ddog_puts)}\n")
for p in ddog_puts:
    print(f"  {p['symbol']}  qty={p['qty']}  side={p['side']}  "
          f"avg_entry={p.get('avg_entry_price')}  mkt_val={p.get('market_value')}  "
          f"cur_price={p.get('current_price')}")

# --- Open orders ------------------------------------------------------------
o = requests.get(f"{BASE}/v2/orders",
                 headers=HEADERS,
                 params={"status": "open", "limit": 500, "nested": "true"},
                 timeout=30)
o.raise_for_status()
open_orders = o.json()
print(f"\nTotal open orders: {len(open_orders)}")

ddog_put_open_sells = [
    od for od in open_orders
    if DDOG_PUT_RE.match(od.get("symbol", "")) and od.get("side") == "sell"
]
print(f"Open SELL orders on DDOG puts: {len(ddog_put_open_sells)}")
for od in ddog_put_open_sells:
    print(f"  {od['symbol']}  id={od['id']}  side={od['side']}  qty={od['qty']}  "
          f"type={od['type']}  limit={od.get('limit_price')}  tif={od['time_in_force']}  "
          f"status={od['status']}")

# --- Reconciliation: which puts still need a sell order ---------------------
covered = {od["symbol"] for od in ddog_put_open_sells}
need_order = [p for p in ddog_puts if p["symbol"] not in covered]
print(f"\nDDOG puts already covered by an open sell order: {len(covered)}")
print(f"DDOG puts that still need a sell-to-close order: {len(need_order)}")
for p in need_order:
    print(f"  NEEDS ORDER -> {p['symbol']}  qty={p['qty']}")
