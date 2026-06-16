"""Quick Alpaca position/account snapshot — run once, writes positions_output.txt"""
import urllib.request
import json
import sys

import config

# Credentials are loaded from config.py (gitignored) — never hardcode secrets here.
API_KEY = config.ALPACA_API_KEY
SECRET_KEY = config.ALPACA_SECRET_KEY
BASE_URL = "https://paper-api.alpaca.markets"

headers = {
    "APCA-API-KEY-ID": API_KEY,
    "APCA-API-SECRET-KEY": SECRET_KEY,
}

def fetch(path):
    req = urllib.request.Request(BASE_URL + path, headers=headers)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())

account   = fetch("/v2/account")
positions = fetch("/v2/positions")

lines = []
lines.append("=== ACCOUNT ===")
equity     = float(account["equity"])
last_eq    = float(account["last_equity"])
cash       = float(account["cash"])
bp         = float(account["buying_power"])
day_pnl    = equity - last_eq
lines.append(f"Equity:        ${equity:>13,.2f}")
lines.append(f"Cash:          ${cash:>13,.2f}")
lines.append(f"Buying Power:  ${bp:>13,.2f}")
lines.append(f"Day P&L:       ${day_pnl:>+13,.2f}")

lines.append(f"\n=== OPEN POSITIONS ({len(positions)}) ===")
if not positions:
    lines.append("No open positions.")
else:
    hdr = f"{'Symbol':<8} {'Side':<5} {'Qty':>8} {'MktValue':>13} {'UnrealPnL':>13} {'UnrealPct':>10} {'AvgCost':>10} {'CurPrice':>10}"
    lines.append(hdr)
    lines.append("-" * 82)
    total_unreal = 0.0
    for p in sorted(positions, key=lambda x: abs(float(x["unrealized_pl"])), reverse=True):
        sym     = p["symbol"]
        side    = p["side"]
        qty     = float(p["qty"])
        mv      = float(p["market_value"])
        upl     = float(p["unrealized_pl"])
        uplpct  = float(p["unrealized_plpc"]) * 100
        avg     = float(p["avg_entry_price"])
        cur     = float(p["current_price"])
        total_unreal += upl
        lines.append(
            f"{sym:<8} {side:<5} {qty:>8.2f} ${mv:>12,.2f} ${upl:>+12,.2f} {uplpct:>+9.2f}% ${avg:>9.2f} ${cur:>9.2f}"
        )
    lines.append("-" * 82)
    lines.append(f"Total unrealized P&L: ${total_unreal:>+,.2f}")

output = "\n".join(lines)
print(output)

with open("positions_output.txt", "w") as f:
    f.write(output + "\n")
print("\nWrote positions_output.txt")
