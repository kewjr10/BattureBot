"""
positions_monitor.py — Live Alpaca paper positions dashboard.
Run: python positions_monitor.py [--watch SECONDS]
"""

import sys
import time
from datetime import datetime

try:
    from alpaca.trading.client import TradingClient
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.requests import StockLatestQuoteRequest
except ImportError:
    print("alpaca-py not installed. Run: pip install alpaca-py")
    sys.exit(1)

import config

_W = 98  # table width


def _clients():
    tc = TradingClient(
        api_key=config.ALPACA_API_KEY,
        secret_key=config.ALPACA_SECRET_KEY,
        paper=True,
    )
    dc = StockHistoricalDataClient(
        api_key=config.ALPACA_API_KEY,
        secret_key=config.ALPACA_SECRET_KEY,
    )
    return tc, dc


def _latest_prices(dc: StockHistoricalDataClient, symbols: list) -> dict:
    if not symbols:
        return {}
    try:
        req = StockLatestQuoteRequest(symbol_or_symbols=symbols)
        quotes = dc.get_stock_latest_quote(req)
        prices = {}
        for sym, q in quotes.items():
            ask = float(q.ask_price or 0)
            bid = float(q.bid_price or 0)
            prices[sym] = (ask + bid) / 2 if ask and bid else (ask or bid)
        return prices
    except Exception:
        return {}


def _sign(v: float) -> str:
    return "+" if v >= 0 else ""


def run_once(tc: TradingClient, dc: StockHistoricalDataClient) -> None:
    acct = tc.get_account()
    equity = float(acct.equity)
    cash = float(acct.cash)
    buying_power = float(acct.buying_power)
    last_equity = float(acct.last_equity)
    daily_pnl = equity - last_equity

    positions = tc.get_all_positions()
    symbols = [p.symbol for p in positions]
    prices = _latest_prices(dc, symbols)

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    print(f"\n{'='*_W}")
    print(f"  BattureBot — Alpaca Paper Positions   [{now}]")
    print(f"{'='*_W}")
    print(
        f"  Equity: ${equity:>12,.2f}   "
        f"Cash: ${cash:>12,.2f}   "
        f"Buying Power: ${buying_power:>12,.2f}   "
        f"Daily P&L: {_sign(daily_pnl)}${daily_pnl:,.2f}"
    )
    print(f"{'='*_W}")
    print(
        f"  {'SYMBOL':<8} {'SIDE':<6} {'QTY':>6} {'AVG ENTRY':>10} "
        f"{'CURR PRICE':>11} {'UNRLZD P&L%':>12} {'UNRLZD $':>12} "
        f"{'STOP':>8} {'TARGET':>8}"
    )
    print(f"  {'-'*8} {'-'*6} {'-'*6} {'-'*10} {'-'*11} {'-'*12} {'-'*12} {'-'*8} {'-'*8}")

    if not positions:
        print("  (no open positions)")
    else:
        for p in positions:
            sym = p.symbol
            side = str(p.side).split(".")[-1].lower()
            qty = int(float(p.qty))
            avg = float(p.avg_entry_price)
            curr_fallback = float(p.current_price) if p.current_price else avg
            curr = prices.get(sym, curr_fallback)
            upl = float(p.unrealized_pl)
            # unrealized_plpc is a fraction (e.g. 0.031 = 3.1%)
            uplpc = float(p.unrealized_plpc) * 100
            pnl_pct_str = f"{_sign(uplpc)}{uplpc:.2f}%"
            upl_str = f"{_sign(upl)}${upl:,.2f}"
            print(
                f"  {sym:<8} {side:<6} {qty:>6} {avg:>10.2f} {curr:>11.2f} "
                f"{pnl_pct_str:>12} {upl_str:>12} "
                f"{'—':>8} {'—':>8}"
            )

    print(f"{'='*_W}")
    print(f"  Note: Stop/Target columns require bot state — run the bot to populate.")
    print(f"{'='*_W}\n")


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Alpaca paper position monitor")
    parser.add_argument(
        "--watch", type=int, default=0, metavar="SECONDS",
        help="Auto-refresh every N seconds (0 = one-shot, default)",
    )
    args = parser.parse_args()

    tc, dc = _clients()

    if args.watch > 0:
        while True:
            try:
                run_once(tc, dc)
            except KeyboardInterrupt:
                print("\nExiting.")
                break
            except Exception as e:
                print(f"[error] {e}")
            time.sleep(args.watch)
    else:
        run_once(tc, dc)


if __name__ == "__main__":
    main()
