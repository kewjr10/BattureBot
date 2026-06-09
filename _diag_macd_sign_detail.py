"""
MACD Sign-Gate Detail Analysis
================================
Tests whether MACD line > signal line (ml > ms) logically implies
histogram > 0, and quantifies how many signals exist at each filter
stage without and with vol_filter.

The diagnostic removes vol_filter to expose raw MACD gate impact.
"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))
import numpy as np
import pandas as pd
from collections import defaultdict
import backtester as bt

WF_SPLIT = pd.Timestamp(bt.WF_SPLIT_DATE)

print("Loading data...")
bt.contrarian_monitor.load()
bt.execution_score.load()
bt.download_forex_data()
raw = bt.load_data()

all_data = {}
for sym, df in raw.items():
    try:
        all_data[sym] = bt.precompute(df, is_forex=(sym in bt.FOREX_SYMBOLS))
    except Exception:
        pass

tradeable = {"SPY": all_data["SPY"]}
for sym, df in all_data.items():
    if sym == "SPY" or sym in bt.FOREX_SYMBOLS:
        continue
    dv = df["dv_ma20"].dropna()
    if dv.empty or dv.median() < bt.MIN_DOLLAR_VOL:
        continue
    tradeable[sym] = df

print(f"Tradeable equities: {len(tradeable) - 1}")

spy_df = tradeable["SPY"]
spy_bull_map, spy_bear_map = bt.compute_spy_regime(spy_df)

# ── Check at each filter stage ─────────────────────────────────────────────────
# Stage 0: EMA bull stack + SPY regime
# Stage 1: + ml > ms (MACD line above signal)
# Stage 2a: + mh > 0 (sign gate)  [backtester]
# Stage 2b: (no sign gate)        [original live bot]
# Stage 3: + mh > prev_mh (rising)
# Stage 4: + ADX > 25
# Stage 5: + RSI [45, 70]
# Stage 6: + vol >= 1.5x

counts = {
    "ema_regime": {"is": 0, "oos": 0},
    "macd_line_above_sig": {"is": 0, "oos": 0},
    "sign_gated": {"is": 0, "oos": 0},
    "sign_ungated": {"is": 0, "oos": 0},
    "rising_hist_gated": {"is": 0, "oos": 0},
    "rising_hist_ungated": {"is": 0, "oos": 0},
    "adx_gated": {"is": 0, "oos": 0},
    "adx_ungated": {"is": 0, "oos": 0},
    "rsi_gated": {"is": 0, "oos": 0},
    "rsi_ungated": {"is": 0, "oos": 0},
    "vol_gated": {"is": 0, "oos": 0},
    "vol_ungated": {"is": 0, "oos": 0},
}

for sym, df in tradeable.items():
    if sym == "SPY":
        continue
    cl   = df["Close"]
    mh   = df["macd_hist"]
    ml   = df["macd_line"]
    ms_  = df["macd_sig"]
    e20  = df["ema20"]
    e50  = df["ema50"]
    e200 = df["ema200"]
    adx  = df["ADX"]
    rsi  = df["RSI"]
    vr   = df.get("VolRatio", pd.Series(2.0, index=df.index))
    prev_mh = mh.shift(1)

    bull_ema = (e20 > e50) & (e50 > e200)

    is_bull_mask = pd.Series([spy_bull_map.get(ts, False) for ts in df.index], index=df.index)
    regime_mask  = bull_ema & is_bull_mask
    regime_mask.iloc[:252] = False

    valid_macd = ml.notna() & ms_.notna() & mh.notna() & prev_mh.notna()

    ml_above = regime_mask & valid_macd & (ml > ms_)
    sign_gate   = ml_above & (mh > 0)
    sign_ungate = ml_above  # no sign check

    rising_gated   = sign_gate   & (mh > prev_mh)
    rising_ungated = sign_ungate & (mh > prev_mh)

    adx_ok = adx.notna() & (adx > bt.SWING_ADX_BREAK)
    adx_g  = rising_gated   & adx_ok
    adx_u  = rising_ungated & adx_ok

    rsi_ok = rsi.notna() & (rsi >= bt.SWING_RSI_BUY) & (rsi <= 70)
    rsi_g  = adx_g & rsi_ok
    rsi_u  = adx_u & rsi_ok

    vol_ok = vr.notna() & (vr >= 1.5)
    vol_g  = rsi_g & vol_ok
    vol_u  = rsi_u & vol_ok

    for ts, val in regime_mask.items():
        period = "is" if ts < WF_SPLIT else "oos"
        if val:                   counts["ema_regime"][period] += 1
        if ml_above[ts]:          counts["macd_line_above_sig"][period] += 1
        if sign_gate[ts]:         counts["sign_gated"][period] += 1
        if sign_ungate[ts]:       counts["sign_ungated"][period] += 1
        if rising_gated[ts]:      counts["rising_hist_gated"][period] += 1
        if rising_ungated[ts]:    counts["rising_hist_ungated"][period] += 1
        if adx_g[ts]:             counts["adx_gated"][period] += 1
        if adx_u[ts]:             counts["adx_ungated"][period] += 1
        if rsi_g[ts]:             counts["rsi_gated"][period] += 1
        if rsi_u[ts]:             counts["rsi_ungated"][period] += 1
        if vol_g[ts]:             counts["vol_gated"][period] += 1
        if vol_u[ts]:             counts["vol_ungated"][period] += 1

print()
print("=" * 72)
print("  SIGNAL FUNNEL — GATED (mh>0) vs UNGATED, BUY signals only")
print("=" * 72)
print(f"  {'Stage':<28} {'IS GATED':>10} {'IS UNGATE':>10} {'OOS GATED':>10} {'OOS UNGATE':>11}")
print(f"  {'-'*28} {'-'*10} {'-'*10} {'-'*10} {'-'*11}")

stages = [
    ("ema_regime",           "EMA bull + regime"),
    ("macd_line_above_sig",  "  + ml > ms"),
    ("sign_gated",           "  + mh > 0 (gate)"),
    ("sign_ungated",         "  (ungated at mh>0)"),
    ("rising_hist_gated",    "  + mh rising (gated)"),
    ("rising_hist_ungated",  "  + mh rising (ungate)"),
    ("adx_gated",            "  + ADX>25 (gated)"),
    ("adx_ungated",          "  + ADX>25 (ungate)"),
    ("rsi_gated",            "  + RSI[45,70] (gated)"),
    ("rsi_ungated",          "  + RSI[45,70] (ungate)"),
    ("vol_gated",            "  + vol>=1.5 (gated)"),
    ("vol_ungated",          "  + vol>=1.5 (ungate)"),
]

for key, label in stages:
    c = counts[key]
    print(f"  {label:<28} {c['is']:>10,}            {c['oos']:>10,}")

# ── KEY: At the ml > ms stage, how often is mh > 0? ──────────────────────────
print()
is_ml  = counts["macd_line_above_sig"]["is"]
is_sg  = counts["sign_gated"]["is"]
oos_ml = counts["macd_line_above_sig"]["oos"]
oos_sg = counts["sign_gated"]["oos"]

print(f"  KEY FINDING: ml>ms implies mh>0?")
print(f"    IS:  ml>ms rows={is_ml:,}, mh>0 rows={is_sg:,}, pct={is_sg/max(1,is_ml)*100:.1f}%")
print(f"    OOS: ml>ms rows={oos_ml:,}, mh>0 rows={oos_sg:,}, pct={oos_sg/max(1,oos_ml)*100:.1f}%")
print()

# ── Also check: at ml>ms AND mh rising, how often is mh > 0? ─────────────────
is_rg   = counts["rising_hist_gated"]["is"]
is_ru   = counts["rising_hist_ungated"]["is"]
oos_rg  = counts["rising_hist_gated"]["oos"]
oos_ru  = counts["rising_hist_ungated"]["oos"]
print(f"  At ml>ms + mh rising stage:")
print(f"    IS:  gated={is_rg:,}, ungated={is_ru:,}, "
      f"incremental={is_ru-is_rg:,} ({(is_ru-is_rg)/max(1,is_ru)*100:.1f}%)")
print(f"    OOS: gated={oos_rg:,}, ungated={oos_ru:,}, "
      f"incremental={oos_ru-oos_rg:,} ({(oos_ru-oos_rg)/max(1,oos_ru)*100:.1f}%)")

print()
print("Done.")
