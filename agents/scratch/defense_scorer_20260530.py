"""
PENDING_REVIEW — Defense Primes Signal Scorer
=============================================
Task:   Score LMT, RTX, NOC, GD on the 6-signal composite stack used by
        swing_trading_bot_v2.py SignalScorer.score_trending().
Source: Stooq CSVs in data/; formulas copy-verified against bot source.
Date:   2026-05-30 (Stooq data as-of 2026-05-22 — 6 trading days lag).
Author: quant-analyst subagent, off-peak research, PENDING_REVIEW.

Signal weights (TRENDING regime, max = 11.0):
  1. EMA alignment 20>50>200           : 2.0  (gate — no signal = score 0)
  2. MACD bullish cross + rising hist  : 2.0
  3. Price above EMA50                 : 1.5
  4. ADX > 30                          : 1.0
  5. Volume >= 1.5x 20-bar avg         : 2.0
  6. RSI in [45, 70] for BUY           : 1.5
  7. 63-day ROC > 0                    : 1.0
  Total possible                       : 11.0

Entry threshold (live code MIN_SCORE_TREND): 7.5
Note: CLAUDE.md states 7.80 but the code value is 7.5; this script uses 7.5.
"""

import os
import numpy as np
import pandas as pd

DATA_DIR = r"C:\Users\kewjr\BattureBot\data"
MIN_HISTORY_FOR_EMA200 = 250
EMA200_ARTIFACT_TOLERANCE_PCT = 0.01
ENTRY_THRESHOLD = 7.5  # MIN_SCORE_TREND from swing_trading_bot_v2.py line 148


# ── Indicator helpers (copy-verified from TechnicalAnalysis in bot) ───────────

def ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False).mean()


def rsi(df: pd.DataFrame, period: int = 14) -> pd.Series:
    delta = df["close"].diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = (-delta.clip(upper=0)).rolling(period).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


def macd(df: pd.DataFrame, fast=12, slow=26, signal=9):
    ema_fast = df["close"].ewm(span=fast, adjust=False).mean()
    ema_slow = df["close"].ewm(span=slow, adjust=False).mean()
    macd_line = ema_fast - ema_slow
    signal_line = macd_line.ewm(span=signal, adjust=False).mean()
    histogram = macd_line - signal_line
    return macd_line, signal_line, histogram


def adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
    high, low, close = df["high"], df["low"], df["close"]
    plus_dm = high.diff().clip(lower=0)
    minus_dm = (-low.diff()).clip(lower=0)
    plus_dm[plus_dm < minus_dm] = 0
    minus_dm[minus_dm < plus_dm] = 0
    tr = pd.concat([
        high - low,
        (high - close.shift()).abs(),
        (low - close.shift()).abs()
    ], axis=1).max(axis=1)
    atr_s = tr.rolling(period).mean()
    plus_di = 100 * (plus_dm.rolling(period).mean() / atr_s)
    minus_di = 100 * (minus_dm.rolling(period).mean() / atr_s)
    dx = 100 * ((plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan))
    return dx.rolling(period).mean()


def volume_sma(df: pd.DataFrame, period: int = 20) -> pd.Series:
    return df["volume"].rolling(period).mean()


def bollinger_bands(df: pd.DataFrame, period=20, std_dev=2):
    sma = df["close"].rolling(period).mean()
    std = df["close"].rolling(period).std()
    return sma + std_dev * std, sma, sma - std_dev * std


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    high, low, close = df["high"], df["low"], df["close"]
    tr = pd.concat([
        high - low,
        (high - close.shift()).abs(),
        (low - close.shift()).abs()
    ], axis=1).max(axis=1)
    return tr.rolling(period).mean()


# ── Data loader ───────────────────────────────────────────────────────────────

def load_stooq(symbol: str) -> pd.DataFrame:
    path = os.path.join(DATA_DIR, f"{symbol}.csv")
    df = pd.read_csv(path, parse_dates=["Date"]).set_index("Date").sort_index()
    df.columns = [c.lower() for c in df.columns]
    needed = {"open", "high", "low", "close", "volume"}
    if not needed.issubset(df.columns):
        raise ValueError(f"{symbol}: missing columns {needed - set(df.columns)}")
    return df[["open", "high", "low", "close", "volume"]]


# ── Scorer (mirrors SignalScorer.score_trending) ──────────────────────────────

def score_trending(df: pd.DataFrame, symbol: str) -> dict:
    bars = len(df)
    as_of_date = df.index[-1].date()

    if bars < MIN_HISTORY_FOR_EMA200:
        return {"error": f"Only {bars} bars < {MIN_HISTORY_FOR_EMA200} required"}

    close = df["close"].iloc[-1]
    ema20_val  = ema(df["close"], 20).iloc[-1]
    ema50_val  = ema(df["close"], 50).iloc[-1]
    ema200_full = ema(df["close"], 200).iloc[-1]
    ema200_short = ema(df["close"].tail(min(bars, 250)), 200).iloc[-1]
    ema200_drift = abs(ema200_full - ema200_short) / max(abs(ema200_short), 1e-9)
    ema200_unstable = ema200_drift > EMA200_ARTIFACT_TOLERANCE_PCT

    score = 0.0
    signals = []
    component_scores = {}
    direction = None

    # Signal 1: EMA alignment (weight 2.0) — gate signal
    if ema20_val > ema50_val > ema200_full:
        score += 2.0
        direction = "BUY"
        signals.append("EMA bullish (20>50>200)")
        component_scores["ema_alignment"] = 2.0
    elif ema20_val < ema50_val < ema200_full:
        score += 2.0
        direction = "SELL"
        signals.append("EMA bearish (20<50<200)")
        component_scores["ema_alignment"] = 2.0
    else:
        component_scores["ema_alignment"] = 0.0

    if direction is None:
        # Compute remaining indicators for context even though score=0
        _macd_line, _sig_line, _hist = macd(df)
        _adx_val = adx(df).iloc[-1]
        _rsi_val = rsi(df).iloc[-1]
        _vol_sma = volume_sma(df).iloc[-1]
        _vol_ratio = df["volume"].iloc[-1] / _vol_sma if _vol_sma > 0 else 0.0
        _atr_val = atr(df).iloc[-1]
        _ub, _mb, _lb = bollinger_bands(df)
        _bb_pct = (close - _lb.iloc[-1]) / (_ub.iloc[-1] - _lb.iloc[-1]) if (_ub.iloc[-1] - _lb.iloc[-1]) > 0 else 0.5
        _roc63 = (df["close"].iloc[-1] - df["close"].iloc[-64]) / df["close"].iloc[-64] if len(df) >= 64 else None
        return {
            "symbol": symbol, "as_of": as_of_date,
            "close": round(close, 2), "score": 0.0, "direction": "NONE",
            "threshold": ENTRY_THRESHOLD, "distance": round(-ENTRY_THRESHOLD, 2),
            "triggered": False,
            "signals": ["EMA not aligned — gate failed"],
            "component_scores": component_scores,
            "ema20": round(ema20_val, 2), "ema50": round(ema50_val, 2), "ema200": round(ema200_full, 2),
            "ema200_unstable": ema200_unstable, "ema200_drift_pct": round(ema200_drift * 100, 3),
            "macd_line": round(_macd_line.iloc[-1], 4),
            "macd_signal": round(_sig_line.iloc[-1], 4),
            "macd_hist": round(_hist.iloc[-1], 4),
            "macd_hist_prev": round(_hist.iloc[-2], 4),
            "adx": round(_adx_val, 1),
            "rsi": round(_rsi_val, 1),
            "roc63": round(_roc63 * 100, 2) if _roc63 is not None else None,
            "vol_ratio": round(_vol_ratio, 2),
            "atr": round(_atr_val, 2),
            "bb_pct": round(_bb_pct * 100, 1),
            "lower_bb": round(_lb.iloc[-1], 2),
            "upper_bb": round(_ub.iloc[-1], 2),
        }

    # Signal 2: MACD cross + histogram (weight 2.0)
    macd_line, sig_line, hist = macd(df)
    prev_hist = hist.iloc[-2]
    curr_hist = hist.iloc[-1]
    macd_bullish = direction == "BUY" and macd_line.iloc[-1] > sig_line.iloc[-1] and curr_hist > prev_hist
    macd_bearish = direction == "SELL" and macd_line.iloc[-1] < sig_line.iloc[-1] and curr_hist < prev_hist
    if macd_bullish or macd_bearish:
        score += 2.0
        signals.append("MACD aligned + histogram improving")
        component_scores["macd"] = 2.0
    else:
        component_scores["macd"] = 0.0

    # Signal 3: Price vs EMA50 (weight 1.5)
    if direction == "BUY" and close > ema50_val:
        score += 1.5
        signals.append("Price above EMA50")
        component_scores["price_vs_ema50"] = 1.5
    elif direction == "SELL" and close < ema50_val:
        score += 1.5
        signals.append("Price below EMA50")
        component_scores["price_vs_ema50"] = 1.5
    else:
        component_scores["price_vs_ema50"] = 0.0

    # Signal 4: ADX > 30 (weight 1.0)
    adx_val = adx(df).iloc[-1]
    if adx_val > 30:
        score += 1.0
        signals.append(f"ADX strong ({adx_val:.1f} > 30)")
        component_scores["adx"] = 1.0
    else:
        component_scores["adx"] = 0.0

    # Signal 5: Volume >= 1.5x avg (weight 2.0)
    vol_sma_val = volume_sma(df).iloc[-1]
    curr_vol = df["volume"].iloc[-1]
    vol_ratio = curr_vol / vol_sma_val if vol_sma_val > 0 else 0.0
    if vol_ratio >= 1.5:
        score += 2.0
        signals.append(f"Volume confirmation ({vol_ratio:.1f}x)")
        component_scores["volume"] = 2.0
    else:
        component_scores["volume"] = 0.0

    # Signal 6: RSI in healthy zone (weight 1.5)
    rsi_val = rsi(df).iloc[-1]
    if direction == "BUY" and 45 <= rsi_val <= 70:
        score += 1.5
        signals.append(f"RSI healthy ({rsi_val:.1f} in [45,70])")
        component_scores["rsi"] = 1.5
    elif direction == "SELL" and 30 <= rsi_val <= 55:
        score += 1.5
        signals.append(f"RSI healthy ({rsi_val:.1f} in [30,55])")
        component_scores["rsi"] = 1.5
    else:
        component_scores["rsi"] = 0.0

    # Signal 7: 63-day ROC (weight 1.0)
    roc_63 = None
    if len(df) >= 64:
        roc_63 = (df["close"].iloc[-1] - df["close"].iloc[-64]) / df["close"].iloc[-64]
        if direction == "BUY" and roc_63 > 0:
            score += 1.0
            signals.append(f"ROC-63 positive ({roc_63:.1%})")
            component_scores["roc63"] = 1.0
        elif direction == "SELL" and roc_63 < 0:
            score += 1.0
            signals.append(f"ROC-63 negative ({roc_63:.1%})")
            component_scores["roc63"] = 1.0
        else:
            component_scores["roc63"] = 0.0

    # EMA200 instability cap at 7.0
    if ema200_unstable and score > 7.0:
        signals.append(f"EMA200 unstable: cap 7.0 (raw {score:.1f})")
        score = 7.0

    # Additional context
    atr_val = atr(df).iloc[-1]
    upper_bb, mid_bb, lower_bb = bollinger_bands(df)
    bb_pct = (close - lower_bb.iloc[-1]) / (upper_bb.iloc[-1] - lower_bb.iloc[-1]) if (upper_bb.iloc[-1] - lower_bb.iloc[-1]) > 0 else 0.5

    return {
        "symbol":          symbol,
        "as_of":           as_of_date,
        "close":           round(close, 2),
        "direction":       direction,
        "score":           round(score, 2),
        "threshold":       ENTRY_THRESHOLD,
        "distance":        round(score - ENTRY_THRESHOLD, 2),
        "triggered":       score >= ENTRY_THRESHOLD,
        "signals":         signals,
        "component_scores": component_scores,
        # Key indicators
        "ema20":           round(ema20_val, 2),
        "ema50":           round(ema50_val, 2),
        "ema200":          round(ema200_full, 2),
        "ema200_unstable": ema200_unstable,
        "ema200_drift_pct": round(ema200_drift * 100, 3),
        "macd_line":       round(macd_line.iloc[-1], 4),
        "macd_signal":     round(sig_line.iloc[-1], 4),
        "macd_hist":       round(curr_hist, 4),
        "macd_hist_prev":  round(prev_hist, 4),
        "adx":             round(adx_val, 1),
        "rsi":             round(rsi_val, 1),
        "roc63":           round(roc_63 * 100, 2) if roc_63 is not None else None,
        "vol_ratio":       round(vol_ratio, 2),
        "atr":             round(atr_val, 2),
        "bb_pct":          round(bb_pct * 100, 1),   # 0=at lower band, 100=at upper
        "lower_bb":        round(lower_bb.iloc[-1], 2),
        "upper_bb":        round(upper_bb.iloc[-1], 2),
    }


# ── Main ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    SYMBOLS = ["LMT", "RTX", "NOC", "GD"]
    results = []

    for sym in SYMBOLS:
        df = load_stooq(sym)
        # Use full history for stable EMA200 (same as load_daily_bars keeping last 750)
        keep_n = max(750, MIN_HISTORY_FOR_EMA200)
        df = df.tail(keep_n)
        result = score_trending(df, sym)
        results.append(result)

    # Sort by score descending
    results.sort(key=lambda r: r.get("score", 0), reverse=True)

    print("\n" + "="*80)
    print("DEFENSE PRIMES — 6-SIGNAL SCORE REPORT  [PENDING_REVIEW]")
    print(f"Source:    Stooq CSVs in data/ (as-of 2026-05-22; 6-day lag vs today 2026-05-30)")
    print(f"Threshold: {ENTRY_THRESHOLD} (MIN_SCORE_TREND, swing_trading_bot_v2.py line 148)")
    print("="*80)

    for r in results:
        print(f"\n{'-'*60}")
        print(f"  {r['symbol']}  |  Close: ${r['close']}  |  As-of: {r['as_of']}")
        print(f"  Score: {r['score']:.2f} / 11.0  |  Threshold: {r['threshold']}  |  "
              f"Distance: {r['distance']:+.2f}  |  TRIGGERED: {r.get('triggered', False)}")
        print(f"  Direction: {r['direction']}")
        print(f"\n  Per-signal breakdown:")
        cs = r.get("component_scores", {})
        print(f"    EMA alignment (20>50>200)  [max 2.0]: {cs.get('ema_alignment', 0.0):.1f}")
        print(f"    MACD cross + histogram     [max 2.0]: {cs.get('macd', 0.0):.1f}")
        print(f"    Price vs EMA50             [max 1.5]: {cs.get('price_vs_ema50', 0.0):.1f}")
        print(f"    ADX > 30                   [max 1.0]: {cs.get('adx', 0.0):.1f}")
        print(f"    Volume >= 1.5x avg         [max 2.0]: {cs.get('volume', 0.0):.1f}")
        print(f"    RSI healthy zone           [max 1.5]: {cs.get('rsi', 0.0):.1f}")
        print(f"    ROC-63                     [max 1.0]: {cs.get('roc63', 0.0):.1f}")
        print(f"\n  Key indicators:")
        print(f"    EMA20={r.get('ema20', 'n/a')}  EMA50={r.get('ema50', 'n/a')}  EMA200={r.get('ema200', 'n/a')}")
        print(f"    EMA200 drift={r.get('ema200_drift_pct', 'n/a')}%  Unstable={r.get('ema200_unstable', 'n/a')}")
        macd_l = r.get('macd_line', None)
        macd_s = r.get('macd_signal', None)
        macd_h = r.get('macd_hist', None)
        macd_hp = r.get('macd_hist_prev', None)
        if macd_l is not None:
            print(f"    MACD line={macd_l:.4f}  Signal={macd_s:.4f}  Hist={macd_h:.4f} (prev {macd_hp:.4f})")
        else:
            print(f"    MACD: n/a (EMA gate failed)")
        print(f"    ADX={r.get('adx', 'n/a')}  RSI={r.get('rsi', 'n/a')}  ROC-63={r.get('roc63', 'n/a')}%")
        print(f"    Vol ratio={r.get('vol_ratio', 'n/a')}x  ATR={r.get('atr', 'n/a')}  BB%={r.get('bb_pct', 'n/a')}")
        print(f"    BB lower={r.get('lower_bb', 'n/a')}  BB upper={r.get('upper_bb', 'n/a')}")
        print(f"\n  Signals triggered: {', '.join(r['signals']) if r['signals'] else 'none'}")

    print("\n" + "="*80)
    print("RANKING (by score, highest to lowest):")
    for i, r in enumerate(results, 1):
        trigger_str = "*** AT/ABOVE TRIGGER ***" if r.get("triggered") else f"need +{abs(r['distance']):.2f} more pts"
        print(f"  {i}. {r['symbol']}  score={r['score']:.2f}  {trigger_str}")
    print("="*80 + "\n")
