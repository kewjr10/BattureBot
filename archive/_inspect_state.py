"""
_inspect_state.py - read-only snapshot of positions + open orders (full IDs).
"""
from broker import AlpacaBroker

b = AlpacaBroker()
positions = b.get_positions()
orders = b.get_open_orders()

print("=" * 100)
print("POSITIONS")
print("=" * 100)
for p in positions:
    sym = p.get("symbol", "?")
    side = p.get("side", "?")
    qty = p.get("qty", "?")
    avg = p.get("avg_entry_price", "?")
    curr = p.get("current_price", "?")
    upl = p.get("unrealized_pl", "?")
    uplpc = p.get("unrealized_plpc", "?")
    qa = p.get("qty_available", "?")
    try:
        uplpc_pct = float(uplpc) * 100
    except Exception:
        uplpc_pct = 0.0
    print(f"  {sym:6s} side={side:6s} qty={qty:>8s} avail={qa:>8s} avg=${avg} curr=${curr} upl=${upl} ({uplpc_pct:+.2f}%)")

print()
print("=" * 100)
print("OPEN ORDERS (full IDs)")
print("=" * 100)
for o in orders:
    sym = o.get("symbol", "?")
    side = o.get("side", "?")
    qty = o.get("qty", "?")
    typ = o.get("type", "?")
    lp = o.get("limit_price", None)
    sp = o.get("stop_price", None)
    oc = o.get("order_class", "")
    oid = o.get("id", "?")
    px = f"limit=${lp}" if lp else (f"stop=${sp}" if sp else "")
    print(f"  {sym:6s} {side:6s} {typ:8s} qty={qty:>6s} {px:24s} class={oc:8s}")
    print(f"     id={oid}")
