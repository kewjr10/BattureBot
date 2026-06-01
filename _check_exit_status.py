"""Quick status check for the coordinator-directed exit orders."""
from broker import AlpacaBroker

TARGET_IDS = {
    "abe78c1b-360c-4b94-a418-bf49da97be7b": "JPM cover 476",
    "1433f118-3c71-4e1b-a2f0-887ccbc4a6ab": "BAC cover 636",
}

b = AlpacaBroker()

# Use raw alpaca trading client (broker.client) to fetch by id
from alpaca.trading.client import TradingClient
import config
tc = TradingClient(config.ALPACA_API_KEY, config.ALPACA_SECRET_KEY, paper=True)

for oid, label in TARGET_IDS.items():
    try:
        o = tc.get_order_by_id(oid)
        print(f"{label}  id={oid}")
        print(f"    symbol={o.symbol} side={o.side} qty={o.qty} "
              f"limit={o.limit_price} tif={o.time_in_force}")
        print(f"    status={o.status}  filled_qty={o.filled_qty}  "
              f"filled_avg_price={o.filled_avg_price}")
    except Exception as e:
        print(f"{label}  id={oid}: error - {e}")

print()
print("Open orders for JPM/BAC:")
for o in b.get_open_orders():
    if o.get("symbol") in ("JPM", "BAC"):
        print(f"  {o.get('id')} {o.get('symbol')} {o.get('side')} "
              f"qty={o.get('qty')} status={o.get('status')} "
              f"limit={o.get('limit_price')}")

print()
acct = b.get_account()
print(f"Account: equity=${float(acct['equity']):,.2f}  "
      f"BP=${float(acct['buying_power']):,.2f}")

print()
print("Positions in JPM/BAC:")
for p in b.get_positions():
    sym = p.get("symbol") if isinstance(p, dict) else getattr(p, "symbol", None)
    if sym in ("JPM", "BAC"):
        qty = p.get("qty") if isinstance(p, dict) else getattr(p, "qty", None)
        ae = (p.get("avg_entry_price") if isinstance(p, dict)
              else getattr(p, "avg_entry_price", None))
        mv = (p.get("market_value") if isinstance(p, dict)
              else getattr(p, "market_value", None))
        side = (p.get("side") if isinstance(p, dict)
                else getattr(p, "side", None))
        print(f"  {sym}: qty={qty} side={side} avg_entry={ae} market_value={mv}")

# Market clock
try:
    clk = tc.get_clock()
    print()
    print(f"Market: is_open={clk.is_open}  next_open={clk.next_open}  "
          f"next_close={clk.next_close}")
except Exception as e:
    print(f"clock error: {e}")
