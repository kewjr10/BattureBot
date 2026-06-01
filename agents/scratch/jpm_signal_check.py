"""Quick JPM short signal validity check."""
import yfinance as yf
import pandas as pd
import numpy as np

df = yf.download("JPM", period="1y", interval="1d", auto_adjust=False, progress=False)
if isinstance(df.columns, pd.MultiIndex):
    df.columns = df.columns.get_level_values(0)

df = df.tail(260).copy()

# yfinance hasn't yet got 5/29 bar; user reports today's close at $304.83
# Append a synthetic bar so indicators reflect today's reality.
TODAY_CLOSE = 304.83
last_date = df.index[-1]
today_idx = last_date + pd.Timedelta(days=1)
# rough OHLC: assume open near yesterday close, high a touch above close, low at yesterday close
synth = pd.DataFrame({
    "Open":  [df["Close"].iloc[-1]],
    "High":  [max(TODAY_CLOSE, df["Close"].iloc[-1]) + 0.5],
    "Low":   [min(TODAY_CLOSE, df["Close"].iloc[-1]) - 0.5],
    "Close": [TODAY_CLOSE],
    "Volume":[df["Volume"].iloc[-1]],
}, index=[today_idx])
df = pd.concat([df, synth])
close = df["Close"]
high = df["High"]
low = df["Low"]

# EMAs
ema20 = close.ewm(span=20, adjust=False).mean()
ema50 = close.ewm(span=50, adjust=False).mean()
ema200 = close.ewm(span=200, adjust=False).mean()

# MACD (12/26/9)
ema12 = close.ewm(span=12, adjust=False).mean()
ema26 = close.ewm(span=26, adjust=False).mean()
macd_line = ema12 - ema26
signal_line = macd_line.ewm(span=9, adjust=False).mean()
macd_hist = macd_line - signal_line

# RSI(14) — Wilder
delta = close.diff()
gain = delta.clip(lower=0)
loss = -delta.clip(upper=0)
avg_gain = gain.ewm(alpha=1/14, adjust=False).mean()
avg_loss = loss.ewm(alpha=1/14, adjust=False).mean()
rs = avg_gain / avg_loss
rsi = 100 - (100 / (1 + rs))

# ADX(14) — Wilder
prev_close = close.shift(1)
tr = pd.concat([
    high - low,
    (high - prev_close).abs(),
    (low - prev_close).abs(),
], axis=1).max(axis=1)
up_move = high.diff()
down_move = -low.diff()
plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
plus_dm = pd.Series(plus_dm, index=df.index)
minus_dm = pd.Series(minus_dm, index=df.index)

atr14 = tr.ewm(alpha=1/14, adjust=False).mean()
plus_di = 100 * plus_dm.ewm(alpha=1/14, adjust=False).mean() / atr14
minus_di = 100 * minus_dm.ewm(alpha=1/14, adjust=False).mean() / atr14
dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di)
adx = dx.ewm(alpha=1/14, adjust=False).mean()

print("=== JPM Daily — last 60 sessions ===")
tail = pd.DataFrame({
    "Close": close,
    "EMA20": ema20,
    "EMA50": ema50,
    "EMA200": ema200,
    "MACD": macd_line,
    "Signal": signal_line,
    "Hist": macd_hist,
    "RSI14": rsi,
    "ADX14": adx,
    "+DI": plus_di,
    "-DI": minus_di,
}).tail(60).round(2)
print(tail.to_string())

# Latest snapshot
last = tail.iloc[-1]
print("\n=== LATEST SNAPSHOT ===")
print(last.to_string())

# Stack check
ema_stack = "BEARISH (20<50<200)" if (last["EMA20"] < last["EMA50"] < last["EMA200"]) else (
    "BULLISH (20>50>200)" if (last["EMA20"] > last["EMA50"] > last["EMA200"]) else "MIXED"
)
print(f"\nEMA stack: {ema_stack}")
print(f"Price vs EMA50: {'BELOW' if last['Close'] < last['EMA50'] else 'ABOVE'} (px {last['Close']:.2f} vs EMA50 {last['EMA50']:.2f})")
print(f"MACD vs Signal: {'BELOW' if last['MACD'] < last['Signal'] else 'ABOVE'} (hist {last['Hist']:+.3f})")
print(f"ADX14: {last['ADX14']:.2f} ({'STRONG' if last['ADX14'] > 30 else 'MODERATE' if last['ADX14'] > 20 else 'WEAK'})")
print(f"RSI14: {last['RSI14']:.2f}")
print(f"+DI vs -DI: +DI {last['+DI']:.2f} vs -DI {last['-DI']:.2f} — {'BEAR' if last['-DI'] > last['+DI'] else 'BULL'} dominant")
