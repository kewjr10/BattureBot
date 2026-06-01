import yfinance as yf
import pandas as pd
from datetime import datetime, date
import math

pd.set_option("display.width", 200)
pd.set_option("display.max_columns", 20)
pd.set_option("display.max_rows", 100)

TICKER = "EUAD"
t = yf.Ticker(TICKER)

# Spot
spot = None
try:
    fi = t.fast_info
    spot = float(fi.get("last_price") or fi.get("lastPrice") or 0) or None
except Exception as e:
    print("fast_info err:", e)
if not spot:
    try:
        spot = float(t.history(period="1d")["Close"].iloc[-1])
    except Exception as e:
        print("history err:", e)
print(f"=== {TICKER} spot: {spot} ===")
print(f"As of: {datetime.now().isoformat()}")

today = date.today()
expiries = t.options
print(f"Available expiries ({len(expiries)}):", expiries)
print()

rows = []
for e in expiries:
    try:
        chain = t.option_chain(e)
    except Exception as ex:
        print(f"  chain err {e}: {ex}")
        continue
    puts = chain.puts.copy()
    exp_date = datetime.strptime(e, "%Y-%m-%d").date()
    dte = (exp_date - today).days
    if dte <= 0:
        continue
    for _, r in puts.iterrows():
        strike = float(r["strike"])
        if spot is None:
            continue
        # 0-10% below spot, plus a little ITM allowance
        moneyness = (strike - spot) / spot  # negative = OTM put
        bid = float(r.get("bid") or 0)
        ask = float(r.get("ask") or 0)
        last = float(r.get("lastPrice") or 0)
        vol = r.get("volume")
        oi = r.get("openInterest")
        iv = r.get("impliedVolatility")
        mid = (bid + ask) / 2 if (bid > 0 and ask > 0) else (last if last > 0 else 0)
        spread = (ask - bid) if (bid > 0 and ask > 0) else None
        spread_pct = (spread / mid * 100) if (spread is not None and mid > 0) else None
        # annualized yield on the cash secured (strike) basis
        ann_yield = (mid / strike) * (365.0 / dte) * 100 if (mid > 0 and dte > 0) else None
        eff_price = strike - mid if mid > 0 else None
        eff_disc = (eff_price - spot) / spot * 100 if eff_price else None
        rows.append({
            "expiry": e, "dte": dte, "strike": strike,
            "mny%": round(moneyness*100,1),
            "bid": bid, "ask": ask, "mid": round(mid,2),
            "spr": round(spread,2) if spread is not None else None,
            "spr%": round(spread_pct,1) if spread_pct is not None else None,
            "vol": int(vol) if pd.notna(vol) else 0,
            "oi": int(oi) if pd.notna(oi) else 0,
            "iv%": round(float(iv)*100,1) if pd.notna(iv) else None,
            "annY%": round(ann_yield,1) if ann_yield is not None else None,
            "effPx": round(eff_price,2) if eff_price else None,
            "effDsc%": round(eff_disc,1) if eff_disc is not None else None,
        })

df = pd.DataFrame(rows)
if df.empty:
    print("NO ROWS")
else:
    # Full view per expiry, OTM-ish window (0 to -12%)
    for e in expiries:
        sub = df[df["expiry"] == e]
        if sub.empty:
            continue
        window = sub[(sub["mny%"] <= 2) & (sub["mny%"] >= -15)].sort_values("strike", ascending=False)
        if window.empty:
            continue
        print(f"\n----- {e}  (DTE={sub['dte'].iloc[0]}) | strikes 0 to -15% of spot -----")
        print(window.to_string(index=False))

    # Liquidity-ranked candidates: must have bid>0, OTM 0 to -10%
    print("\n\n===== TOP LIQUIDITY CANDIDATES (OTM 0 to -10%, bid>0) =====")
    cand = df[(df["bid"] > 0) & (df["mny%"] <= 0) & (df["mny%"] >= -10)].copy()
    cand["liq"] = cand["vol"] + cand["oi"]
    cand = cand.sort_values(["liq","annY%"], ascending=False)
    print(cand.head(25).to_string(index=False))
