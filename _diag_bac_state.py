"""READ-ONLY BAC state diagnostic. GET only — places/cancels/modifies NOTHING.

Pulls fresh from Alpaca paper:
  1. /v2/positions          -> BAC equity + any BAC option (put) positions
  2. /v2/orders?status=open -> open BAC equity + option orders
  3. /v2/orders (all, today) -> full BAC + BAC-option order timeline
Prints market value / unrealized P&L for orphaned options.
"""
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


def is_bac(sym):
    s = (sym or "").upper()
    return s == "BAC" or s.startswith("BAC2") or s.startswith("BAC ")


def main():
    print("=" * 78)
    print("POSITIONS (BAC equity + BAC options)")
    print("=" * 78)
    positions = _get("/v2/positions")
    bac_pos = [p for p in positions if is_bac(p.get("symbol"))]
    if not bac_pos:
        print("  (no BAC equity or option positions) -> BAC is FLAT")
    for p in bac_pos:
        print(f"  {p.get('symbol')}  class={p.get('asset_class')}  side={p.get('side')}  "
              f"qty={p.get('qty')}  avg=${p.get('avg_entry_price')}  "
              f"mkt_val=${p.get('market_value')}  cur=${p.get('current_price')}  "
              f"uPL=${p.get('unrealized_pl')} ({p.get('unrealized_plpc')})")

    print("\n" + "=" * 78)
    print("OPEN ORDERS (BAC, incl. options & legs)")
    print("=" * 78)
    open_orders = _get("/v2/orders?status=open&limit=500&nested=true")
    bac_open = [o for o in open_orders if is_bac(o.get("symbol"))]
    if not bac_open:
        print("  (no open BAC orders)")
    for o in bac_open:
        print(f"  {o.get('submitted_at')}  {o.get('symbol')}  {o.get('side')}  "
              f"qty={o.get('qty')}  type={o.get('type')}  "
              f"lmt={o.get('limit_price')} stp={o.get('stop_price')}  "
              f"status={o.get('status')}  class={o.get('order_class')}  id={o.get('id')}")
        for leg in (o.get("legs") or []):
            print(f"      LEG {leg.get('symbol')} {leg.get('side')} {leg.get('type')} "
                  f"qty={leg.get('qty')} status={leg.get('status')} id={leg.get('id')}")

    print("\n" + "=" * 78)
    print("ALL BAC ORDERS TODAY (timeline, oldest first)")
    print("=" * 78)
    params = urllib.parse.urlencode({
        "status": "all", "limit": 500, "nested": "true",
        "after": "2026-06-03T00:00:00Z", "direction": "asc",
    })
    allo = _get("/v2/orders?" + params)
    bac_all = [o for o in allo if is_bac(o.get("symbol"))]
    for o in bac_all:
        print(f"  {o.get('submitted_at')}  {o.get('symbol')}  {o.get('side')}  "
              f"qty={o.get('qty')}/filled={o.get('filled_qty')}  type={o.get('type')}  "
              f"status={o.get('status')}  filled_avg={o.get('filled_avg_price')}  "
              f"class={o.get('order_class')}  id={o.get('id')}")

    print("\n" + "=" * 78)
    print(f"SUMMARY: {len(bac_pos)} BAC positions, {len(bac_open)} open BAC orders, "
          f"{len(bac_all)} BAC orders today")
    print("=" * 78)


if __name__ == "__main__":
    main()
