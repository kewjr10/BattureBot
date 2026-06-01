"""Quick one-shot scorer for QQQ — runs both trending and ranging scorers."""
import os
import tempfile

# Point yfinance at a fresh, project-local cache so the malformed user-level
# tz cache (AppData/Local/py-yfinance/tkr-tz.db) is bypassed without modifying
# the system cache files.
_fresh_cache = os.path.join(tempfile.gettempdir(), "batturebot_yf_cache")
os.makedirs(_fresh_cache, exist_ok=True)
import yfinance as yf
try:
    yf.set_tz_cache_location(_fresh_cache)
except Exception as e:
    print(f"warn: could not set tz cache: {e}")

from swing_trading_bot_v2 import load_daily_bars, SignalScorer, MIN_SCORE_TREND

df = load_daily_bars("QQQ")
if df is None:
    raise SystemExit("load_daily_bars returned None for QQQ")
print(f"Loaded {len(df)} daily bars for QQQ (last close {df['close'].iloc[-1]:.2f} on {df.index[-1].date()})")
print(f"Entry threshold: {MIN_SCORE_TREND}")
print()

print("--- score_trending ---")
score_t, dir_t, sigs_t = SignalScorer.score_trending(df)
print(f"score={score_t}  direction={dir_t}")
for s in sigs_t:
    print(f"  + {s}")

print()
print("--- score_ranging ---")
score_r, dir_r, sigs_r = SignalScorer.score_ranging(df)
print(f"score={score_r}  direction={dir_r}")
for s in sigs_r:
    print(f"  + {s}")

print()
best_score = max(score_t, score_r)
print(f"BEST SCORE: {best_score}  vs threshold {MIN_SCORE_TREND}  => "
      f"{'ABOVE' if best_score >= MIN_SCORE_TREND else 'BELOW'} entry threshold")
