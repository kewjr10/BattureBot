"""READ-ONLY SPY state diagnostic. GET only — places/cancels/modifies NOTHING."""
import json
import urllib.parse
import urllib.request

import config

BASE = "https://paper-api.alpaca.markets"
HDRS = {
    "APCA-API-KEY-ID": config.ALPACA_API_KEY,
    "APCA-API-SECRET-KEY": config.ALPACA_SECRET_KEY,
}


def _get(path):
    req = urllib.request.Request(BASE + path, headers=HDRS)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def is_spy(sym):
    s = (sym or "").upper()
    return s == "SPY" or s.startswith("SPY2") or s.startswith("SPY ")


print("=" * 78)
print("SPY POSITIONS (equity + options)")
print("=" * 78)
positions = _get("/v2/positions")
spy_pos = [p for p in positions if is_spy(p.get("symbol"))]
if not spy_pos:
    print("  (no SPY equity or option positions)")
for p in spy_pos:
    print(f"  {p.get('symbol')}  class={p.get('asset_class')}  side={p.get('side')}  "
          f"qty={p.get('qty')}  avg=${p.get('avg_entry_price')}  "
          f"mkt_val=${p.get('market_value')}  cur=${p.get('current_price')}  "
          f"uPL=${p.get('unrealized_pl')} ({p.get('unrealized_plpc')})")

print("\n" + "=" * 78)
print("ALL SPY ORDERS since 2026-06-04 00:00Z (timeline, oldest first)")
print("=" * 78)
params = urllib.parse.urlencode({
    "status": "all", "limit": 500, "nested": "true",
    "after": "2026-06-04T00:00:00Z", "direction": "asc",
})
allo = _get("/v2/orders?" + params)
spy_all = [o for o in allo if is_spy(o.get("symbol"))]
for o in spy_all:
    print(f"  {o.get('submitted_at')}  {o.get('symbol')}  {o.get('side')}  "
          f"qty={o.get('qty')}/filled={o.get('filled_qty')}  type={o.get('type')}  "
          f"status={o.get('status')}  filled_avg={o.get('filled_avg_price')}  "
          f"class={o.get('order_class')}  id={o.get('id')}")
    for leg in (o.get("legs") or []):
        print(f"      LEG {leg.get('symbol')} {leg.get('side')} {leg.get('type')} "
              f"qty={leg.get('qty')} status={leg.get('status')} "
              f"filled_avg={leg.get('filled_avg_price')} id={leg.get('id')}")

print("\n" + "=" * 78)
print(f"SUMMARY: {len(spy_pos)} SPY positions, {len(spy_all)} SPY orders today")
print("=" * 78)
