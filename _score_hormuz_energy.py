"""Read-only one-shot scorer for the Hormuz energy basket (XOM, CVX, USO, XLE).

Mirrors _score_qqq.py: uses a project-local yfinance tz cache to bypass the
malformed user-level cache, then runs the live SignalScorer on each ticker.
No orders, no config changes, no watchlist edits.
"""
import os
import tempfile

_fresh_cache = os.path.join(tempfile.gettempdir(), "batturebot_yf_cache")
os.makedirs(_fresh_cache, exist_ok=True)
import yfinance as yf
try:
    yf.set_tz_cache_location(_fresh_cache)
except Exception as e:
    print(f"warn: could not set tz cache: {e}")

from swing_trading_bot_v2 import load_daily_bars, SignalScorer, MIN_SCORE_TREND

print(f"Entry threshold (LONG): {MIN_SCORE_TREND}\n")

for sym in ["XOM", "CVX", "USO", "XLE"]:
    try:
        df = load_daily_bars(sym)
    except Exception as e:
        print(f"{sym}: load error: {e}")
        continue
    if df is None or len(df) == 0:
        print(f"{sym}: no bars")
        continue
    last_close = df["close"].iloc[-1]
    last_date = df.index[-1].date()
    score_t, dir_t, sigs_t = SignalScorer.score_trending(df)
    score_r, dir_r, sigs_r = SignalScorer.score_ranging(df)
    best = max(score_t, score_r)
    flag = "ABOVE" if best >= MIN_SCORE_TREND else "below"
    print(f"{sym}: close {last_close:.2f} ({last_date}) | "
          f"trending {score_t} ({dir_t}) | ranging {score_r} ({dir_r}) | "
          f"best {best} => {flag} {MIN_SCORE_TREND}")
    print(f"    trending signals: {sigs_t}")
