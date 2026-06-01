"""Status check: both orders + current QQQ position."""
from __future__ import annotations
import json, re
from pathlib import Path
from urllib import request as urlrequest
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parent
BASE = "https://paper-api.alpaca.markets"
text = (ROOT / "config.py").read_text(encoding="utf-8", errors="replace")
KEY = re.search(r'ALPACA_API_KEY\s*=\s*"([^"]+)"', text).group(1)
SEC = re.search(r'ALPACA_SECRET_KEY\s*=\s*"([^"]+)"', text).group(1)

def get(path):
    req = urlrequest.Request(BASE + path)
    req.add_header("APCA-API-KEY-ID", KEY)
    req.add_header("APCA-API-SECRET-KEY", SEC)
    try:
        with urlrequest.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode())
    except HTTPError as e:
        return e.code, json.loads(e.read().decode()) if e.fp else {"err": str(e)}

print("=== ORDER: equity buy 1ac6d1c1 ===")
s, r = get("/v2/orders/1ac6d1c1-8e49-434f-ab5f-c91d92855f4d")
print(json.dumps(r, indent=2))

print("\n=== ORDER: put hedge 32a17eaa ===")
s, r = get("/v2/orders/32a17eaa-b74a-4bc7-814d-6cbf45f7622d")
print(json.dumps(r, indent=2))

print("\n=== POSITION: QQQ ===")
s, r = get("/v2/positions/QQQ")
print(json.dumps(r, indent=2))

print("\n=== POSITION: QQQ260630P00720000 ===")
s, r = get("/v2/positions/QQQ260630P00720000")
print(s, json.dumps(r, indent=2))

print("\n=== Recent orders (last 10) ===")
s, r = get("/v2/orders?status=all&limit=10&direction=desc")
for o in (r if isinstance(r, list) else []):
    print(f"  {o.get('submitted_at','')} {o.get('symbol','')} {o.get('side','')} qty={o.get('qty','')} status={o.get('status','')} filled_qty={o.get('filled_qty','')} avg={o.get('filled_avg_price','')} id={o.get('id','')[:8]}")
