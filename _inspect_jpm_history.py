"""Inspect JPM order history and position from Alpaca directly."""
from datetime import datetime, timedelta, timezone
from alpaca.trading.client import TradingClient
from alpaca.trading.requests import GetOrdersRequest
from alpaca.trading.enums import QueryOrderStatus
import config

tc = TradingClient(config.ALPACA_API_KEY, config.ALPACA_SECRET_KEY, paper=True)

# Pull recent JPM orders (all statuses), last 5 days
after = datetime.now(timezone.utc) - timedelta(days=5)
req = GetOrdersRequest(
    status=QueryOrderStatus.ALL,
    symbols=["JPM"],
    after=after,
    limit=100,
)
orders = tc.get_orders(filter=req)
print(f"JPM orders in last 5 days: {len(orders)}")
print()
for o in sorted(orders, key=lambda x: x.created_at):
    print(f"  {o.created_at}  id={o.id}")
    print(f"      side={o.side} qty={o.qty} type={o.type} "
          f"order_class={o.order_class} status={o.status}")
    print(f"      limit={o.limit_price} stop={o.stop_price} "
          f"tif={o.time_in_force} pos_intent={o.position_intent}")
    print(f"      filled_qty={o.filled_qty} filled_avg_price={o.filled_avg_price}")
    if o.legs:
        for leg in o.legs:
            print(f"        LEG side={leg.side} qty={leg.qty} type={leg.type} "
                  f"status={leg.status} filled_qty={leg.filled_qty} "
                  f"filled_avg_price={leg.filled_avg_price}")

# Current JPM position
print()
print("Current JPM position:")
try:
    p = tc.get_open_position("JPM")
    print(f"  symbol={p.symbol} side={p.side} qty={p.qty} "
          f"avg_entry={p.avg_entry_price} market_value={p.market_value} "
          f"cost_basis={p.cost_basis} unrealized_pl={p.unrealized_pl}")
except Exception as e:
    print(f"  no position or error: {e}")
