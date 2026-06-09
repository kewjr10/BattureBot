"""READ-ONLY: all option positions + latest quotes for orphan triage. GET only."""
import json
import urllib.parse
import urllib.request

import config

HDRS = {
    "APCA-API-KEY-ID": config.ALPACA_API_KEY,
    "APCA-API-SECRET-KEY": config.ALPACA_SECRET_KEY,
}


def _get(url):
    req = urllib.request.Request(url, headers=HDRS)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def main():
    positions = _get("https://paper-api.alpaca.markets/v2/positions")
    opts = [p for p in positions if (p.get("asset_class") or "") == "us_option"]
    print(f"=== {len(opts)} OPTION POSITIONS (broker truth) ===")
    syms = []
    for p in opts:
        syms.append(p["symbol"])
        print(f"  {p['symbol']}  side={p.get('side')} qty={p.get('qty')} "
              f"avg=${p.get('avg_entry_price')} cur=${p.get('current_price')} "
              f"mkt_val=${p.get('market_value')} uPL=${p.get('unrealized_pl')} "
              f"({p.get('unrealized_plpc')})")

    if syms:
        q = urllib.parse.urlencode({"symbols": ",".join(syms)})
        try:
            quotes = _get("https://data.alpaca.markets/v1beta1/options/quotes/latest?" + q)
            print("\n=== LATEST OPTION QUOTES ===")
            for s, qd in (quotes.get("quotes") or {}).items():
                print(f"  {s}  bid=${qd.get('bp')} x{qd.get('bs')}  "
                      f"ask=${qd.get('ap')} x{qd.get('as')}  ts={qd.get('t')}")
        except Exception as e:
            print(f"\n(quote fetch failed: {e})")


if __name__ == "__main__":
    main()
