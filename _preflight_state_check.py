"""READ-ONLY pre-restart state check. GET requests only. No orders placed/canceled."""
import json
import requests
import config

BASE = "https://paper-api.alpaca.markets"
H = {
    "APCA-API-KEY-ID": getattr(config, "ALPACA_API_KEY", ""),
    "APCA-API-SECRET-KEY": getattr(config, "ALPACA_SECRET_KEY", ""),
}


def get(path, **params):
    r = requests.get(f"{BASE}{path}", headers=H, params=params or None, timeout=15)
    r.raise_for_status()
    return r.json()


acct = get("/v2/account")
positions = get("/v2/positions")
open_orders = get("/v2/orders", status="open", limit=500, nested="true")

print("=== ACCOUNT ===")
print(f"status={acct.get('status')} equity={acct.get('equity')} "
      f"cash={acct.get('cash')} buying_power={acct.get('buying_power')}")
print(f"trading_blocked={acct.get('trading_blocked')} "
      f"transfers_blocked={acct.get('transfers_blocked')} "
      f"account_blocked={acct.get('account_blocked')}")

print(f"\n=== OPEN POSITIONS ({len(positions)}) ===")
for p in positions:
    print(f"  {p['symbol']:8} qty={p['qty']:>6} side={p['side']:<5} "
          f"avg_entry={p['avg_entry_price']} mkt={p.get('current_price')} "
          f"unrl_pl={p.get('unrealized_pl')}")

# Classify open orders
STOP_TYPES = {"stop", "stop_limit", "trailing_stop"}


def legs(o):
    out = [o]
    out.extend(o.get("legs") or [])
    return out


stops_by_sym = {}
limits_by_sym = {}
other_active = []
for o in open_orders:
    for leg in legs(o):
        sym = leg.get("symbol")
        otype = leg.get("type")
        status = leg.get("status")
        if otype in STOP_TYPES:
            stops_by_sym.setdefault(sym, []).append(leg)
        elif otype == "limit":
            limits_by_sym.setdefault(sym, []).append(leg)
        # in-flight / mid-execution states
        if status in ("pending_new", "accepted", "new", "partially_filled",
                      "pending_cancel", "pending_replace", "calculated",
                      "accepted_for_bidding", "stopped"):
            if status in ("partially_filled", "pending_cancel",
                          "pending_replace", "pending_new"):
                other_active.append((sym, otype, status,
                                     leg.get("filled_qty"), leg.get("qty")))

print(f"\n=== OPEN ORDERS ({len(open_orders)} parent) ===")
for o in open_orders:
    for leg in legs(o):
        print(f"  {leg.get('symbol'):8} {leg.get('side'):<5} {leg.get('type'):<14} "
              f"status={leg.get('status'):<16} qty={leg.get('qty')} "
              f"filled={leg.get('filled_qty')} stop={leg.get('stop_price')} "
              f"limit={leg.get('limit_price')}")

print("\n=== STOP COVERAGE PER POSITION ===")
all_covered = True
for p in positions:
    sym = p["symbol"]
    has_stop = sym in stops_by_sym
    if not has_stop:
        all_covered = False
    print(f"  {sym:8} resting_stop={'YES' if has_stop else 'NO  <-- UNPROTECTED'} "
          f"(stops={len(stops_by_sym.get(sym, []))}, "
          f"limits={len(limits_by_sym.get(sym, []))})")

print("\n=== IN-FLIGHT / MID-EXECUTION ORDERS ===")
if other_active:
    for row in other_active:
        print(f"  {row}")
else:
    print("  none")

print("\n=== VERDICT ===")
print(f"positions={len(positions)} all_have_stops={all_covered} "
      f"in_flight={len(other_active)} "
      f"trading_blocked={acct.get('trading_blocked')}")
clean = (all_covered or len(positions) == 0) and not other_active \
    and not acct.get("trading_blocked")
print("RESTART_SAFE" if clean else "DO_NOT_RESTART")
