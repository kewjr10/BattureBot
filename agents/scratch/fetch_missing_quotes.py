"""
Fetch price + ATR(14) for watchlist symbols that have no local data/*.csv,
plus the EUAD/SHLD wheel-core names and the ETF proxies. Research only -- no orders.
Writes agents/scratch/quotes_supplement.json = {sym: {"price": float, "atr": float}}.

Tries yfinance; if unavailable/blocked, leaves the symbol out (model flags it).
"""
import json, os
import numpy as np

WANT = ["EUAD", "SHLD", "SMH", "QQQ", "XLF", "XLE", "XLV", "IWM", "USO",
        "SNOW", "COTY", "IPAR", "SOXX", "XLK"]

def wilder_atr(h, l, c, n=14):
    h, l, c = np.asarray(h, float), np.asarray(l, float), np.asarray(c, float)
    prev = np.roll(c, 1)
    tr = np.maximum(h - l, np.maximum(np.abs(h - prev), np.abs(l - prev)))
    tr[0] = h[0] - l[0]
    if len(tr) < n + 1:
        return float(np.nanmean(tr))
    a = tr[:n].mean()
    for i in range(n, len(tr)):
        a = (a * (n - 1) + tr[i]) / n
    return float(a)

out = {}
src = None
try:
    import yfinance as yf
    df = yf.download(WANT, period="3mo", interval="1d",
                     progress=False, group_by="ticker", threads=True)
    src = "yfinance"
    for s in WANT:
        try:
            sub = df[s].dropna()
            if len(sub) < 16:
                continue
            price = float(sub["Close"].iloc[-1])
            atr = wilder_atr(sub["High"].values, sub["Low"].values, sub["Close"].values)
            out[s] = {"price": round(price, 2), "atr": round(atr, 2)}
        except Exception:
            pass
except Exception as e:
    print("yfinance path failed:", repr(e)[:160])

with open("agents/scratch/quotes_supplement.json", "w", encoding="utf-8") as f:
    json.dump(out, f, indent=2)
print(f"source={src} fetched={len(out)}/{len(WANT)}")
for s in WANT:
    print(f"  {s}: {out.get(s)}")
