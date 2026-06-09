"""
Coordinator-directed read-only diagnostic (2026-06-03):
  1. Validate fresh broker state (Alpaca /v2/positions + /v2/account + /v2/clock).
  2. Score AAPL and SPY for a BEARISH/PUT (SELL) thesis using the LIVE signal
     scorer (SignalScorer.score_trending) on current daily bars, exactly as
     swing_trading_bot_v2.analyze_symbol does.

Places NO orders. Pure read + score. Used to decide whether to hold or close
the open AAPL/SPY puts per MIN_SCORE_TREND = 7.80.
"""
import json
import requests

import config
from broker import AlpacaBroker
from swing_trading_bot_v2 import (
    load_daily_bars,
    SignalScorer,
    RegimeDetector,
    TechnicalAnalysis,
    MIN_SCORE_TREND,
    MIN_HISTORY_FOR_EMA200,
)

BASE = "https://paper-api.alpaca.markets"
HEADERS = {
    "APCA-API-KEY-ID": config.ALPACA_API_KEY,
    "APCA-API-SECRET-KEY": config.ALPACA_SECRET_KEY,
}

print("=" * 78)
print("STEP 0 — FRESH BROKER STATE (live Alpaca paper API)")
print("=" * 78)

clock = requests.get(f"{BASE}/v2/clock", headers=HEADERS, timeout=10).json()
print(f"Clock: is_open={clock.get('is_open')}  timestamp={clock.get('timestamp')}")
print(f"       next_open={clock.get('next_open')}  next_close={clock.get('next_close')}")

acct = requests.get(f"{BASE}/v2/account", headers=HEADERS, timeout=10).json()
print(f"Account: equity={acct.get('equity')}  buying_power={acct.get('buying_power')}  "
      f"status={acct.get('status')}")

positions = requests.get(f"{BASE}/v2/positions", headers=HEADERS, timeout=10).json()
print(f"\nOpen positions ({len(positions)}):")
for p in positions:
    print(f"  {p.get('symbol'):<24} qty={p.get('qty'):>6}  side={p.get('side'):<5} "
          f"avg_entry={p.get('avg_entry_price')}  mkt_val={p.get('market_value')}  "
          f"upl={p.get('unrealized_pl')}  asset_class={p.get('asset_class')}")

# Isolate the two target option positions.
targets = {
    "AAPL260717P00295000": None,
    "SPY260710P00722000": None,
}
for p in positions:
    sym = p.get("symbol")
    if sym in targets:
        targets[sym] = p
print("\nTarget option positions:")
for sym, p in targets.items():
    if p is None:
        print(f"  {sym}: NOT FOUND in broker positions")
    else:
        print(f"  {sym}: qty={p.get('qty')} side={p.get('side')} "
              f"mkt_val={p.get('market_value')} upl={p.get('unrealized_pl')}")

print()
print("=" * 78)
print(f"STEP 1 — BEARISH (SELL) SCORE  |  MIN_SCORE_TREND = {MIN_SCORE_TREND}")
print("=" * 78)


def score_symbol(symbol: str):
    raw_df = load_daily_bars(symbol)
    if raw_df is None or raw_df.empty:
        print(f"\n{symbol}: NO DATA from load_daily_bars")
        return
    df = TechnicalAnalysis.fetch_data(symbol, df=raw_df)
    if df is None or df.empty:
        print(f"\n{symbol}: fetch_data returned None/empty")
        return
    bars = len(df)
    last_close = df["close"].iloc[-1]
    last_date = df.index[-1]
    regime = RegimeDetector.detect(df)

    # Technical-only score (legacy live re-scoring path passes no macro block
    # for held-position re-scoring). Macro bonuses are bullish-leaning, so the
    # technical-only SELL score is the faithful bearish-thesis read.
    score, direction, signals = SignalScorer.score_trending(df, symbol=symbol)

    # Also compute the raw EMA stack for transparency.
    ta = TechnicalAnalysis
    ema20 = ta.ema(df["close"], 20).iloc[-1]
    ema50 = ta.ema(df["close"], 50).iloc[-1]
    ema200 = ta.ema(df["close"], 200).iloc[-1]
    rsi = ta.rsi(df).iloc[-1]
    adx = ta.adx(df).iloc[-1]

    print(f"\n{symbol}:")
    print(f"  bars={bars} (need >= {MIN_HISTORY_FOR_EMA200})  last_bar={last_date.date()}  "
          f"close={last_close:.2f}")
    print(f"  EMA20={ema20:.2f}  EMA50={ema50:.2f}  EMA200={ema200:.2f}  "
          f"-> stack {'20>50>200 BULL' if ema20>ema50>ema200 else ('20<50<200 BEAR' if ema20<ema50<ema200 else 'MIXED')}")
    print(f"  RSI={rsi:.1f}  ADX={adx:.1f}  regime={regime}")
    print(f"  scorer.direction={direction}  scorer.score={score:.2f}")
    print(f"  signals: {signals}")

    # Bearish thesis verdict: the SELL score must clear the threshold.
    if direction == "SELL":
        bear_score = score
        verdict = "VALID (>= 7.80)" if bear_score >= MIN_SCORE_TREND else "INVALID (< 7.80)"
        print(f"  >>> BEARISH SELL score = {bear_score:.2f}  -> {verdict}")
    else:
        print(f"  >>> Scorer emits {direction}, NOT SELL. The bearish/PUT thesis "
              f"scores 0 on the bearish side -> INVALID (< 7.80)")


for sym in ("AAPL", "SPY"):
    score_symbol(sym)

print("\n" + "=" * 78)
print("DONE — no orders placed.")
print("=" * 78)
