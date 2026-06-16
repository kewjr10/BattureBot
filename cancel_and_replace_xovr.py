"""
Coordinator-directed execution: cancel order a6c8897e and replace with limit buy @ 1.65
XOVR260717P00019000 x20
"""
import requests
import json
import sys
from datetime import datetime, timezone

import config

# Credentials are loaded from config.py (gitignored) — never hardcode secrets here.
API_KEY    = config.ALPACA_API_KEY
SECRET_KEY = config.ALPACA_SECRET_KEY
BASE_URL   = "https://paper-api.alpaca.markets"
OLD_ORDER_ID = "a6c8897e-1b0d-41a1-8aa6-2734f6ae8331"

SYMBOL      = "XOVR260717P00019000"
QTY         = 20
LIMIT_PRICE = 1.65

headers = {
    "APCA-API-KEY-ID": API_KEY,
    "APCA-API-SECRET-KEY": SECRET_KEY,
    "Content-Type": "application/json",
}

results = []

def log(msg):
    print(msg)
    results.append(msg)

log(f"=== cancel_and_replace_xovr.py  {datetime.now(timezone.utc).isoformat()} ===")

# ── Step 1: verify old order ──────────────────────────────────────────────────
r = requests.get(f"{BASE_URL}/v2/orders/{OLD_ORDER_ID}", headers=headers, timeout=10)
log(f"[1] GET /v2/orders/{OLD_ORDER_ID} -> {r.status_code}")
if r.status_code == 200:
    o = r.json()
    log(f"    symbol={o.get('symbol')}  qty={o.get('qty')}  "
        f"limit={o.get('limit_price')}  status={o.get('status')}")
elif r.status_code == 404:
    log("    Order not found — may already be filled or cancelled. Aborting.")
    sys.exit(1)
else:
    log(f"    Unexpected response: {r.text}")
    sys.exit(1)

# ── Step 2: cancel old order ──────────────────────────────────────────────────
r2 = requests.delete(f"{BASE_URL}/v2/orders/{OLD_ORDER_ID}", headers=headers, timeout=10)
log(f"[2] DELETE /v2/orders/{OLD_ORDER_ID} -> {r2.status_code}")
if r2.status_code not in (200, 204):
    log(f"    Cancel failed: {r2.text}")
    sys.exit(1)
log("    Cancellation confirmed.")

# ── Step 3: place replacement order ──────────────────────────────────────────
payload = {
    "symbol":        SYMBOL,
    "qty":           str(QTY),
    "side":          "buy",
    "type":          "limit",
    "time_in_force": "day",
    "limit_price":   str(LIMIT_PRICE),
}
r3 = requests.post(f"{BASE_URL}/v2/orders", headers=headers, json=payload, timeout=10)
log(f"[3] POST /v2/orders -> {r3.status_code}")
if r3.status_code not in (200, 201):
    log(f"    Order placement failed: {r3.text}")
    sys.exit(1)

new_order = r3.json()
new_id     = new_order.get("id")
new_status = new_order.get("status")
new_sym    = new_order.get("symbol")
new_limit  = new_order.get("limit_price")
log(f"    New order_id : {new_id}")
log(f"    Symbol       : {new_sym}")
log(f"    Qty          : {new_order.get('qty')}")
log(f"    Limit price  : {new_limit}")
log(f"    Status       : {new_status}")

# ── Step 4: append to trade_log.jsonl ────────────────────────────────────────
trade_entry = {
    "ts":          datetime.now(timezone.utc).isoformat(),
    "action":      "cancel_and_replace",
    "cancelled_order_id": OLD_ORDER_ID,
    "new_order_id": new_id,
    "symbol":      new_sym,
    "qty":         QTY,
    "limit_price": LIMIT_PRICE,
    "status":      new_status,
    "note":        "Coordinator-directed: repriced XOVR260717P00019000 put from 1.00 to 1.65 (ask was 1.57)",
}

trade_log_path = r"C:\Users\kewjr\BattureBot\data\trade_log.jsonl"
try:
    with open(trade_log_path, "a") as f:
        f.write(json.dumps(trade_entry) + "\n")
    log(f"[4] Appended to {trade_log_path}")
except Exception as e:
    log(f"[4] WARNING: could not write trade_log.jsonl: {e}")

# ── Step 5: append to agent_codebase_log.md ───────────────────────────────────
log_path = r"C:\Users\kewjr\BattureBot\agents\agent_codebase_log.md"
note = (
    f"\n## {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} — Cancel & Replace XOVR put\n"
    f"- **Action**: coordinator-directed cancel & replace\n"
    f"- **Cancelled**: `{OLD_ORDER_ID}` (limit $1.00, unfilled — market was closed at placement)\n"
    f"- **New order**: `{new_id}`\n"
    f"- **Symbol**: {SYMBOL}, qty 20, limit $1.65 (ask was $1.57; rounded up $0.05)\n"
    f"- **Status**: {new_status}\n"
)
try:
    with open(log_path, "a") as f:
        f.write(note)
    log(f"[5] Appended to {log_path}")
except Exception as e:
    log(f"[5] WARNING: could not write agent_codebase_log.md: {e}")

# ── Write summary to output file for Claude to read ──────────────────────────
out_path = r"C:\Users\kewjr\BattureBot\cancel_and_replace_xovr_result.txt"
with open(out_path, "w") as f:
    f.write("\n".join(results))
log(f"\nResult written to {out_path}")
log("=== DONE ===")
