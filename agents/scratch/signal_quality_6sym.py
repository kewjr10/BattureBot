"""
WEEKEND RESEARCH: focused signal-quality check — 6 symbols, May 28 & 29 2026
============================================================================
READ-ONLY. No broker calls, no orders, no config changes.
Exact port of SignalScorer.score_trending from swing_trading_bot_v2.py.
Emits the full sub-signal component breakdown for each symbol/date.
Status: PENDING_REVIEW (off-peak weekend research)
"""

import warnings
warnings.filterwarnings("ignore")
import numpy as np
import pandas as pd
import yfinance as yf

# ── Constants (verified against swing_trading_bot_v2.py lines 941-1445) ──────
MIN_HISTORY_FOR_EMA200 = 250
EMA200_ARTIFACT_TOLERANCE_PCT = 0.01
VOLUME_MULTIPLIER = 1.5
ADX_TREND_THRESHOLD = 25

SYMBOLS = ["TSLA", "SMH", "NVDA", "AMD", "QQQ", "EQIX"]

# ── TA helpers (exact port) ──────────────────────────────────────────────────
def _ema(s, p):    return s.ewm(span=p, adjust=False).mean()

def _rsi(close, period=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = (-delta.clip(upper=0)).rolling(period).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))

def _macd(close, fast=12, slow=26, signal=9):
    ef = close.ewm(span=fast, adjust=False).mean()
    es = close.ewm(span=slow, adjust=False).mean()
    line = ef - es
    sig = line.ewm(span=signal, adjust=False).mean()
    return line, sig, line - sig

def _adx(df, period=14):
    high, low, close = df["high"], df["low"], df["close"]
    plus_dm = high.diff().clip(lower=0)
    minus_dm = (-low.diff()).clip(lower=0)
    plus_dm[plus_dm < minus_dm] = 0
    minus_dm[minus_dm < plus_dm] = 0
    tr = pd.concat([high - low, (high - close.shift()).abs(),
                    (low - close.shift()).abs()], axis=1).max(axis=1)
    atr_s = tr.rolling(period).mean()
    plus_di = 100 * (plus_dm.rolling(period).mean() / atr_s)
    minus_di = 100 * (minus_dm.rolling(period).mean() / atr_s)
    dx = 100 * ((plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan))
    return dx.rolling(period).mean()

def _vol_sma(df, period=20): return df["volume"].rolling(period).mean()

def _regime(df):
    adx = _adx(df).iloc[-1]
    e20, e50, e200 = _ema(df["close"],20).iloc[-1], _ema(df["close"],50).iloc[-1], _ema(df["close"],200).iloc[-1]
    aligned = (e20 > e50 > e200) or (e20 < e50 < e200)
    return "TRENDING" if (adx > ADX_TREND_THRESHOLD and aligned) else "RANGING"

def score_trending(df):
    """Exact port. Returns (score, direction, components dict)."""
    c = {}
    bars = len(df)
    if bars < MIN_HISTORY_FOR_EMA200:
        return 0.0, "NONE", {"note": f"INSUFFICIENT_HISTORY {bars}<250"}
    close = df["close"].iloc[-1]
    e20 = _ema(df["close"],20).iloc[-1]
    e50 = _ema(df["close"],50).iloc[-1]
    e200f = _ema(df["close"],200).iloc[-1]
    e200s = _ema(df["close"].tail(min(bars,250)),200).iloc[-1]
    drift = abs(e200f - e200s)/max(abs(e200s),1e-9)
    unstable = drift > EMA200_ARTIFACT_TOLERANCE_PCT

    score = 0.0; direction = None
    # EMA stack
    if e20 > e50 > e200f:
        score += 2.0; direction = "BUY"; c["ema_stack"] = "BULLISH (20>50>200)"
    elif e20 < e50 < e200f:
        score += 2.0; direction = "SELL"; c["ema_stack"] = "BEARISH (20<50<200)"
    else:
        c["ema_stack"] = f"NEUTRAL (20={e20:.1f} 50={e50:.1f} 200={e200f:.1f})"
    c["ema_vals"] = (e20, e50, e200f)

    # MACD (component reported regardless; points only if direction set & condition met)
    ml, sl, hist = _macd(df["close"])
    macd_pts = 0.0; macd_state = "no-trigger"
    if direction == "BUY" and ml.iloc[-1] > sl.iloc[-1] and hist.iloc[-1] > hist.iloc[-2]:
        score += 2.0; macd_pts = 2.0; macd_state = "BULLISH x-over + rising hist"
    elif direction == "SELL" and ml.iloc[-1] < sl.iloc[-1] and hist.iloc[-1] < hist.iloc[-2]:
        score += 2.0; macd_pts = 2.0; macd_state = "BEARISH x-over + falling hist"
    elif ml.iloc[-1] > sl.iloc[-1]:
        macd_state = f"line>{'sig'} but hist not rising" if hist.iloc[-1] <= hist.iloc[-2] else "line>sig"
    else:
        macd_state = "line<sig"
    c["macd"] = (macd_state, macd_pts, ml.iloc[-1], sl.iloc[-1], hist.iloc[-1]-hist.iloc[-2])

    if direction is None:
        c["score"] = 0.0
        c["adx"] = _adx(df).iloc[-1]
        c["rsi"] = _rsi(df["close"]).iloc[-1]
        return 0.0, "NONE", c

    # Price vs EMA50
    pricepts = 0.0
    if direction == "BUY" and close > e50: score += 1.5; pricepts = 1.5
    elif direction == "SELL" and close < e50: score += 1.5; pricepts = 1.5
    c["price_vs_ema50"] = (close, e50, pricepts)

    # ADX
    adx = _adx(df).iloc[-1]
    adx_pts = 1.0 if adx > 30 else 0.0
    if adx > 30: score += 1.0
    c["adx"] = adx; c["adx_pts"] = adx_pts

    # Volume confirmation (bot rule: current bar vs 20d SMA * 1.5)
    vsma = _vol_sma(df).iloc[-1]
    cvol = df["volume"].iloc[-1]
    vratio_bar = cvol / vsma
    vol_pts = 2.0 if cvol >= vsma * VOLUME_MULTIPLIER else 0.0
    if vol_pts: score += 2.0
    c["vol_bar_ratio"] = vratio_bar; c["vol_pts"] = vol_pts

    # User-requested informational metric: 20d avg vs 50d avg volume
    v20 = df["volume"].rolling(20).mean().iloc[-1]
    v50 = df["volume"].rolling(50).mean().iloc[-1]
    c["vol_20_50_ratio"] = v20 / v50

    # RSI
    rsi = _rsi(df["close"]).iloc[-1]
    rsi_pts = 0.0
    if direction == "BUY" and 45 <= rsi <= 70: score += 1.5; rsi_pts = 1.5
    elif direction == "SELL" and 30 <= rsi <= 55: score += 1.5; rsi_pts = 1.5
    c["rsi"] = rsi; c["rsi_pts"] = rsi_pts

    # 63d ROC
    roc = None; roc_pts = 0.0
    if bars >= 64:
        roc = (df["close"].iloc[-1] - df["close"].iloc[-64]) / df["close"].iloc[-64]
        if direction == "BUY" and roc > 0: score += 1.0; roc_pts = 1.0
        elif direction == "SELL" and roc < 0: score += 1.0; roc_pts = 1.0
    c["roc63"] = roc; c["roc_pts"] = roc_pts

    # EMA200 instability cap
    c["ema200_drift"] = drift; c["ema200_unstable"] = unstable
    c["raw_score"] = score
    if unstable and score > 7.0:
        score = 7.0; c["capped"] = True
    else:
        c["capped"] = False
    c["score"] = score
    return score, direction, c

def fetch(sym):
    raw = yf.download(sym, start="2025-01-01", end="2026-05-30",
                      interval="1d", progress=False, auto_adjust=True)
    if raw.empty: return pd.DataFrame()
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = [col[0].lower() for col in raw.columns]
    else:
        raw.columns = [c.lower() for c in raw.columns]
    if raw.index.tz is not None: raw.index = raw.index.tz_convert(None)
    return raw.dropna(subset=["close"]).sort_index()

def score_as_of(df, date):
    sub = df[df.index <= pd.Timestamp(date)]
    if sub.empty: return 0.0, "NONE", {"note": "NO_DATA"}, "?"
    reg = _regime(sub)
    sc, dr, comp = score_trending(sub)
    comp["regime"] = reg
    comp["bars"] = len(sub)
    # if RANGING, the bot would not score via trending path — flag it
    comp["trending_path"] = (reg == "TRENDING")
    return sc, dr, comp, reg

def fmt(comp, score, direction):
    if "ema_vals" not in comp:
        return f"  score={score:.1f} dir={direction} — {comp.get('note','(no direction / EMA not aligned)')}  regime={comp.get('regime')}"
    e20,e50,e200 = comp["ema_vals"]
    macd_state, macd_pts, ml, sl, dh = comp["macd"]
    lines = []
    lines.append(f"  TOTAL SCORE = {score:.1f}  | direction={direction} | regime={comp['regime']} | bars={comp['bars']}")
    lines.append(f"    EMA stack      : {comp['ema_stack']}  [+{2.0 if direction in ('BUY','SELL') else 0.0:.1f}]")
    lines.append(f"    MACD           : {macd_state}  (line={ml:.3f} sig={sl:.3f} dHist={dh:+.3f})  [+{macd_pts:.1f}]")
    if "price_vs_ema50" in comp:
        cl,e50v,pp = comp["price_vs_ema50"]
        lines.append(f"    Price vs EMA50 : close={cl:.2f} vs EMA50={e50v:.2f}  [+{pp:.1f}]")
    lines.append(f"    ADX            : {comp.get('adx',float('nan')):.1f}  (>30 needed)  [+{comp.get('adx_pts',0.0):.1f}]")
    if "rsi" in comp:
        rng = "45-70 longs" if direction=="BUY" else ("30-55 shorts" if direction=="SELL" else "n/a")
        lines.append(f"    RSI            : {comp['rsi']:.1f}  (healthy band {rng})  [+{comp.get('rsi_pts',0.0):.1f}]")
    if comp.get("roc63") is not None:
        lines.append(f"    ROC63          : {comp['roc63']:+.1%}  [+{comp.get('roc_pts',0.0):.1f}]")
    if "vol_bar_ratio" in comp:
        lines.append(f"    Volume (bot)   : last-bar {comp['vol_bar_ratio']:.2f}x 20d-SMA  (>=1.5x needed)  [+{comp.get('vol_pts',0.0):.1f}]")
        lines.append(f"    Volume 20d/50d : {comp['vol_20_50_ratio']:.2f}x  (informational, not scored)")
    if comp.get("ema200_unstable"):
        lines.append(f"    !! EMA200 UNSTABLE drift={comp['ema200_drift']:.2%}  raw={comp.get('raw_score'):.1f} capped={comp.get('capped')}")
    return "\n".join(lines)

print("="*78)
print("FOCUSED SIGNAL-QUALITY CHECK — 6 symbols — May 28 & 29 2026 EOD")
print("Exact port of SignalScorer.score_trending. Status: PENDING_REVIEW")
print("="*78)

summary = []
for sym in SYMBOLS:
    df = fetch(sym)
    if df.empty:
        print(f"\n### {sym}: NO DATA"); continue
    has28 = pd.Timestamp("2026-05-28") in df.index.normalize()
    has29 = pd.Timestamp("2026-05-29") in df.index.normalize()
    s28,d28,c28,r28 = score_as_of(df, "2026-05-28")
    s29,d29,c29,r29 = score_as_of(df, "2026-05-29")
    print(f"\n{'#'*78}\n### {sym}   (May28 bar={has28}, May29 bar={has29})\n{'#'*78}")
    print(f"\n--- {sym} as-of 2026-05-28 CLOSE ---")
    print(fmt(c28, s28, d28))
    print(f"\n--- {sym} as-of 2026-05-29 CLOSE ---")
    print(fmt(c29, s29, d29))
    summary.append((sym, s28, d28, c28, s29, d29, c29))

# ── Compact comparison table ─────────────────────────────────────────────────
print("\n\n"+"="*78)
print("COMPACT TABLE — May 29 EOD")
print("="*78)
hdr = f"{'Sym':<6}{'Score':>6}{'Dir':>5}{'Regime':>9}{'EMAstack':>10}{'MACD':>6}{'ADX':>6}{'RSI':>6}{'ROC63':>8}{'Vol20/50':>9}{'VolBar':>7}"
print(hdr); print("-"*len(hdr))
for sym,s28,d28,c28,s29,d29,c29 in summary:
    stack = "bull" if "BULLISH" in c29.get("ema_stack","") else ("bear" if "BEARISH" in c29.get("ema_stack","") else "neut")
    macd = "Y" if c29.get("macd",["",0])[1]>0 else "n"
    adx = c29.get("adx",float('nan'))
    rsi = c29.get("rsi",float('nan'))
    roc = c29.get("roc63")
    v2050 = c29.get("vol_20_50_ratio",float('nan'))
    vbar = c29.get("vol_bar_ratio",float('nan'))
    roc_s = f"{roc:+.1%}" if roc is not None else "n/a"
    print(f"{sym:<6}{s29:>6.1f}{d29:>5}{c29.get('regime','?'):>9}{stack:>10}{macd:>6}{adx:>6.1f}{rsi:>6.1f}{roc_s:>8}{v2050:>9.2f}{vbar:>7.2f}")

print("\n"+"="*78)
print("COMPACT TABLE — May 28 EOD")
print("="*78)
print(hdr); print("-"*len(hdr))
for sym,s28,d28,c28,s29,d29,c29 in summary:
    stack = "bull" if "BULLISH" in c28.get("ema_stack","") else ("bear" if "BEARISH" in c28.get("ema_stack","") else "neut")
    macd = "Y" if c28.get("macd",["",0])[1]>0 else "n"
    adx = c28.get("adx",float('nan'))
    rsi = c28.get("rsi",float('nan'))
    roc = c28.get("roc63")
    v2050 = c28.get("vol_20_50_ratio",float('nan'))
    vbar = c28.get("vol_bar_ratio",float('nan'))
    roc_s = f"{roc:+.1%}" if roc is not None else "n/a"
    print(f"{sym:<6}{s28:>6.1f}{d28:>5}{c28.get('regime','?'):>9}{stack:>10}{macd:>6}{adx:>6.1f}{rsi:>6.1f}{roc_s:>8}{v2050:>9.2f}{vbar:>7.2f}")

print("\n[END — PENDING_REVIEW]")
