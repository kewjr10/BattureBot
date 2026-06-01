"""Read-only: list current open orders and positions on paper account."""
from __future__ import annotations
import sys, json
from pathlib import Path
import requests

sys.path.insert(0, str(Path(__file__).parent))
import config

URL = "https://paper-api.alpaca.markets"
H = {"APCA-API-KEY-ID": config.ALPACA_API_KEY,
     "APCA-API-SECRET-KEY": config.ALPACA_SECRET_KEY,
     "Content-Type": "application/json"}

def main():
    r = requests.get(f"{URL}/v2/orders",
                     headers=H, params={"status": "open", "limit": 100},
                     timeout=10)
    r.raise_for_status()
    orders = r.json()
    def s(v): return "-" if v is None else str(v)
    print(f"OPEN ORDERS: {len(orders)}")
    for o in orders:
        print(f"  sym={s(o.get('symbol')):<6} side={s(o.get('side')):<5} "
              f"qty={s(o.get('qty')):<5} type={s(o.get('type')):<8} "
              f"class={s(o.get('order_class') or 'single'):<8} "
              f"limit={s(o.get('limit_price')):<8} stop={s(o.get('stop_price')):<8} "
              f"status={s(o.get('status'))} id={s(o.get('id'))[:8]}")
        for leg in (o.get('legs') or []):
            print(f"     leg: {s(leg.get('type')):<6} "
                  f"limit={s(leg.get('limit_price'))} stop={s(leg.get('stop_price'))} "
                  f"status={s(leg.get('status'))} id={s(leg.get('id'))[:8]}")

    r = requests.get(f"{URL}/v2/positions", headers=H, timeout=10)
    r.raise_for_status()
    positions = r.json()
    print(f"\nPOSITIONS: {len(positions)}")
    for p in positions:
        print(f"  {p.get('symbol','?'):<6} qty={p.get('qty','?'):<6} "
              f"avg_entry={p.get('avg_entry_price','?'):<8} "
              f"mkt_val={p.get('market_value','?')} upl={p.get('unrealized_pl','?')}")

if __name__ == "__main__":
    main()
