"""One-off: snapshot Alpaca open orders, focus on BAC stop-buy presence."""
import json
from datetime import datetime
from pathlib import Path

from broker import AlpacaBroker

SNAPSHOT_PATH = Path(__file__).parent / "logs" / "open_orders_snapshot.txt"


def fmt_order(o: dict) -> str:
    parts = [
        f"id={o.get('id','')[:8]}",
        f"sym={o.get('symbol','')}",
        f"side={o.get('side','')}",
        f"type={o.get('type','')}",
        f"qty={o.get('qty','')}",
        f"status={o.get('status','')}",
        f"tif={o.get('time_in_force','')}",
    ]
    if o.get("limit_price"):
        parts.append(f"limit={o['limit_price']}")
    if o.get("stop_price"):
        parts.append(f"stop={o['stop_price']}")
    if o.get("order_class"):
        parts.append(f"class={o['order_class']}")
    if o.get("legs"):
        leg_count = len(o["legs"])
        parts.append(f"legs={leg_count}")
    return " ".join(parts)


def main():
    broker = AlpacaBroker()
    if not broker.connected:
        print("ERROR: Alpaca not connected — check credentials in config.py")
        return

    orders = broker.get_open_orders()
    # Include child legs by walking any bracket/oco parents.
    all_with_legs = []
    for o in orders:
        all_with_legs.append(o)
        for leg in (o.get("legs") or []):
            all_with_legs.append(leg)

    bac_orders = [o for o in all_with_legs if (o.get("symbol") or "").upper() == "BAC"]
    bac_stop_buys = [
        o for o in bac_orders
        if (o.get("side") or "").lower() == "buy"
        and (o.get("type") or "").lower() in ("stop", "stop_limit")
    ]

    lines = []
    lines.append(f"Open orders snapshot — {datetime.utcnow().isoformat()}Z")
    lines.append(f"Source: Alpaca paper ({broker.BASE_URL})")
    lines.append("")
    lines.append("=== BAC check ===")
    if bac_stop_buys:
        lines.append(f"BAC stop-buy: PRESENT ({len(bac_stop_buys)} order(s))")
        for o in bac_stop_buys:
            lines.append(f"  - {fmt_order(o)}")
    else:
        lines.append("BAC stop-buy: NOT PRESENT")
        lines.append("  (Live bot will handle BAC at tomorrow's open — no action taken.)")
    if bac_orders and not bac_stop_buys:
        lines.append("Other open BAC orders:")
        for o in bac_orders:
            lines.append(f"  - {fmt_order(o)}")
    lines.append("")
    lines.append(f"=== All open orders ({len(orders)} parent / {len(all_with_legs)} incl. legs) ===")
    if not orders:
        lines.append("(none)")
    else:
        # Group by symbol for readability.
        by_sym = {}
        for o in all_with_legs:
            by_sym.setdefault((o.get("symbol") or "").upper(), []).append(o)
        for sym in sorted(by_sym):
            lines.append(f"-- {sym} ({len(by_sym[sym])}) --")
            for o in by_sym[sym]:
                lines.append(f"  {fmt_order(o)}")

    out = "\n".join(lines) + "\n"
    SNAPSHOT_PATH.parent.mkdir(exist_ok=True)
    SNAPSHOT_PATH.write_text(out, encoding="utf-8")
    print(out)
    print(f"Wrote: {SNAPSHOT_PATH}")


if __name__ == "__main__":
    main()
