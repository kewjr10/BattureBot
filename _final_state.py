"""Final state snapshot after coordinator-directed JPM/BAC exit."""
from alpaca.trading.client import TradingClient
import config

tc = TradingClient(config.ALPACA_API_KEY, config.ALPACA_SECRET_KEY, paper=True)

acct = tc.get_account()
print("ACCOUNT")
print(f"  equity        = ${float(acct.equity):,.2f}")
print(f"  buying_power  = ${float(acct.buying_power):,.2f}")
print(f"  cash          = ${float(acct.cash):,.2f}")
print(f"  long_mv       = ${float(acct.long_market_value):,.2f}")
print(f"  short_mv      = ${float(acct.short_market_value):,.2f}")
print()

print("POSITIONS (all)")
positions = tc.get_all_positions()
if not positions:
    print("  (none)")
for p in positions:
    print(f"  {p.symbol}: side={p.side} qty={p.qty} "
          f"avg_entry={p.avg_entry_price} market_value={p.market_value} "
          f"unrealized_pl={p.unrealized_pl}")
print()

for sym in ("JPM", "BAC"):
    try:
        p = tc.get_open_position(sym)
        print(f"{sym} position: side={p.side} qty={p.qty} avg_entry={p.avg_entry_price}")
    except Exception as e:
        if "does not exist" in str(e):
            print(f"{sym} position: FLAT")
        else:
            print(f"{sym} position lookup error: {e}")
