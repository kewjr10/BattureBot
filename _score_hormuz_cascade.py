"""Read-only rescore of the full Hormuz-cascade basket on freshest data.

For each ticker: load_daily_bars (Stooq CSV + yfinance gap-fill, or 5y yfinance
fallback when no CSV exists — same path the live bot uses for ADR/ETF names),
then run the live SignalScorer.score_trending plus a full 6-signal indicator
breakdown. Also pulls live Alpaca paper positions for the energy watchlist names.

No orders, no config changes, no watchlist edits.
"""
import os
import tempfile
from datetime import datetime

_fresh_cache = os.path.join(tempfile.gettempdir(), "batturebot_yf_cache")
os.makedirs(_fresh_cache, exist_ok=True)
import yfinance as yf
try:
    yf.set_tz_cache_location(_fresh_cache)
except Exception as e:
    print(f"warn: could not set tz cache: {e}")

from swing_trading_bot_v2 import (
    load_daily_bars,
    SignalScorer,
    TechnicalAnalysis as TA,
    MIN_SCORE_TREND,
)

BASKET = {
    "Refiners":          ["MPC", "VLO", "PSX"],
    "Integrated energy": ["XOM", "CVX"],
    "Fertilizer":        ["CF", "NTR"],
    "Food (short cand.)":["CAG", "GIS", "MCD", "YUM"],
    "Energy transition": ["FSLR", "ALB", "NEE"],
    "Shipping":          ["FRO"],
}
STOOQ_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


def stooq_exists(sym: str) -> bool:
    return os.path.exists(os.path.join(STOOQ_DIR, f"{sym}.csv"))


def breakdown(df):
    close = df["close"].iloc[-1]
    ema20 = TA.ema(df["close"], 20).iloc[-1]
    ema50 = TA.ema(df["close"], 50).iloc[-1]
    ema200 = TA.ema(df["close"], 200).iloc[-1]
    macd_line, sig_line, hist = TA.macd(df)
    adx = TA.adx(df).iloc[-1]
    rsi = TA.rsi(df).iloc[-1]
    vol_sma = TA.volume_sma(df).iloc[-1]
    curr_vol = df["volume"].iloc[-1]
    vol_ratio = curr_vol / vol_sma if vol_sma else float("nan")
    if ema20 > ema50 > ema200:
        stack = "BULL 20>50>200"
    elif ema20 < ema50 < ema200:
        stack = "BEAR 20<50<200"
    else:
        stack = "mixed"
    roc63 = ((close - df["close"].iloc[-64]) / df["close"].iloc[-64]) if len(df) >= 64 else float("nan")
    return {
        "close": close, "date": df.index[-1].date(),
        "stack": stack, "ema20": ema20, "ema50": ema50, "ema200": ema200,
        "macd_hist": hist.iloc[-1], "macd_hist_prev": hist.iloc[-2],
        "macd_cross_up": macd_line.iloc[-1] > sig_line.iloc[-1],
        "adx": adx, "rsi": rsi, "vol_ratio": vol_ratio, "roc63": roc63,
        "bars": len(df),
    }


print(f"=== Hormuz cascade rescore @ {datetime.now():%Y-%m-%d %H:%M} ===")
print(f"LONG entry threshold (MIN_SCORE_TREND): {MIN_SCORE_TREND}\n")

rows = []
for group, syms in BASKET.items():
    for sym in syms:
        src = "Stooq+yf gap" if stooq_exists(sym) else "yfinance 5y (no CSV)"
        try:
            df = load_daily_bars(sym)
        except Exception as e:
            print(f"{sym:5s} [{group}] LOAD ERROR: {e}")
            continue
        if df is None or len(df) == 0:
            print(f"{sym:5s} [{group}] no bars ({src})")
            continue
        try:
            score, direction, sigs = SignalScorer.score_trending(df)
        except Exception as e:
            print(f"{sym:5s} [{group}] SCORE ERROR: {e}")
            continue
        b = breakdown(df)
        rows.append((sym, group, src, score, direction, sigs, b))

rows.sort(key=lambda r: r[3], reverse=True)

print("\n================= RESULTS (score desc) =================\n")
for sym, group, src, score, direction, sigs, b in rows:
    flag = ">>> ENTRY CANDIDATE" if score >= MIN_SCORE_TREND else "below 7.80"
    print(f"{sym:5s} {group:18s} score {score:5.2f} {direction:4s}  close {b['close']:8.2f} "
          f"({b['date']})  [{flag}]")
    print(f"      EMA: {b['stack']:14s} (20={b['ema20']:.2f} 50={b['ema50']:.2f} 200={b['ema200']:.2f})")
    print(f"      MACD hist {b['macd_hist']:+.3f} (prev {b['macd_hist_prev']:+.3f}, "
          f"line>{'sig' if b['macd_cross_up'] else 'below sig'})  "
          f"ADX {b['adx']:.1f}  RSI {b['rsi']:.1f}  VolRatio {b['vol_ratio']:.2f}x  "
          f"ROC63 {b['roc63']:+.1%}")
    print(f"      source: {src} | bars={b['bars']} | signals: {sigs}")
    print()

# ── Live Alpaca positions for the energy watchlist ───────────────────────────
print("\n================= LIVE ALPACA POSITIONS =================\n")
try:
    from alpaca.trading.client import TradingClient
    import config
    tc = TradingClient(api_key=config.ALPACA_API_KEY,
                       secret_key=config.ALPACA_SECRET_KEY, paper=True)
    positions = tc.get_all_positions()
    watch = {"XOM", "CVX", "XLE", "USO"}
    held = {p.symbol: p for p in positions}
    print(f"Total open positions: {len(positions)}")
    for w in sorted(watch):
        if w in held:
            p = held[w]
            print(f"  HELD  {w}: qty {p.qty} side {p.side} avg {p.avg_entry_price} "
                  f"mkt {p.market_value} uPL {p.unrealized_pl}")
        else:
            print(f"  none  {w}: not held")
    others = [p.symbol for p in positions if p.symbol not in watch]
    if others:
        print(f"\n  (other open positions: {', '.join(sorted(others))})")
except Exception as e:
    print(f"Alpaca position fetch failed: {e}")
