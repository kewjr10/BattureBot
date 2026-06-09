# -*- coding: utf-8 -*-
"""
hold_classifier.py
==================
is_hold_candidate(): identifies generational winner inflection points.

Two sub-patterns detected from inflection analysis:
  A) ATH Breakout  — price within 2% of ATH (no days_ath restriction), RSI 60-85,
                     vol_ratio >= 1.8x
  B) Base Sleeper  — long consolidation (400+ days from ATH), still > 10% below ATH,
                     reclaiming 52wH (within 3%), vol_ratio >= 2.0x, RSI 52-85

Both require: ADX 25-50, +DI > -DI by 12+, within 4% of 52-week high, RSI 50-85.
"""

import numpy as np
import pandas as pd
from dataclasses import dataclass
from typing import Optional


@dataclass
class HoldSignal:
    pattern:         str       # "ATH_BREAKOUT" | "BASE_SLEEPER"
    adx:             float
    plus_di:         float
    minus_di:        float
    rsi:             float
    vol_ratio:       float
    pct_from_52wh:   float
    pct_from_ath:    float
    days_since_ath:  float
    score:           float     # 0-10 composite


def _wilder(series: pd.Series, period: int) -> pd.Series:
    result = np.full(len(series), np.nan)
    arr = series.values.astype(float)
    valid = np.where(~np.isnan(arr))[0]
    if len(valid) < period:
        return pd.Series(result, index=series.index)
    s = valid[0]
    seed_end = s + period
    if seed_end > len(arr):
        return pd.Series(result, index=series.index)
    result[seed_end - 1] = np.nanmean(arr[s:seed_end])
    for i in range(seed_end, len(arr)):
        if np.isnan(arr[i]):
            result[i] = result[i - 1]
        else:
            result[i] = result[i - 1] * (period - 1) / period + arr[i] / period
    return pd.Series(result, index=series.index)


def _compute_indicators(df: pd.DataFrame, period: int = 14) -> pd.DataFrame:
    """Add RSI, ADX, +DI, -DI, ATR, volume ratios, 52wH, ATH cols to df."""
    out = df.copy()

    # RSI
    delta = out["Close"].diff()
    out["RSI"] = 100 - (100 / (
        1 + _wilder(delta.clip(lower=0), period) /
            _wilder(-delta.clip(upper=0), period).replace(0, np.nan)
    ))

    # ATR / DMI / ADX
    hi, lo, cl = out["High"], out["Low"], out["Close"]
    prev_cl = cl.shift(1)
    tr  = pd.concat([hi - lo, (hi - prev_cl).abs(), (lo - prev_cl).abs()], axis=1).max(axis=1)
    up  = hi - hi.shift(1)
    dn  = lo.shift(1) - lo
    pdm = up.where((up > dn) & (up > 0), 0.0)
    ndm = dn.where((dn > up) & (dn > 0), 0.0)

    atr_s = _wilder(tr,  period)
    pdi   = 100 * _wilder(pdm, period) / atr_s.replace(0, np.nan)
    ndi   = 100 * _wilder(ndm, period) / atr_s.replace(0, np.nan)
    dx    = 100 * (pdi - ndi).abs() / (pdi + ndi).replace(0, np.nan)

    out["ATR"]  = atr_s
    out["+DI"]  = pdi
    out["-DI"]  = ndi
    out["ADX"]  = _wilder(dx, period)

    # Volume
    out["VolMA20"]  = out["Volume"].rolling(20, min_periods=10).mean()
    out["VolRatio"] = out["Volume"] / out["VolMA20"].replace(0, np.nan)

    # 52-week high (rolling 252 bars, min 50)
    out["High52w"]       = out["Close"].rolling(252, min_periods=50).max()
    out["Pct52wH"]       = (out["Close"] - out["High52w"]) / out["High52w"] * 100

    # ATH (cumulative max up to each row)
    out["ATH"]    = out["Close"].cummax()
    out["PctATH"] = (out["Close"] - out["ATH"]) / out["ATH"] * 100

    # Days since ATH was set
    days_list = []
    last_ath_date = None
    for dt, row in out.iterrows():
        if row["PctATH"] >= -0.5:
            last_ath_date = dt
        days_list.append(
            (dt - last_ath_date).days if last_ath_date is not None else np.nan
        )
    out["DaysSinceATH"] = days_list

    # EMAs
    out["EMA20"]  = out["Close"].ewm(span=20,  adjust=False).mean()
    out["EMA50"]  = out["Close"].ewm(span=50,  adjust=False).mean()
    out["EMA200"] = out["Close"].ewm(span=200, adjust=False).mean()

    return out


def is_hold_candidate(
    symbol: str,
    df: pd.DataFrame,
    as_of_date: pd.Timestamp,
    indicators_precomputed: bool = False,
) -> Optional[HoldSignal]:
    """
    Check whether `symbol` meets generational-winner inflection criteria on `as_of_date`.

    Parameters
    ----------
    symbol               : ticker string (used only for logging)
    df                   : OHLCV DataFrame indexed by date, covering at least 300 bars
                           before as_of_date. Columns: Open, High, Low, Close, Volume.
    as_of_date           : the bar to evaluate (must exist in df.index)
    indicators_precomputed: if True, df already contains RSI/ADX/+DI/-DI/etc. columns

    Returns
    -------
    HoldSignal if criteria met, None otherwise.
    """
    # Need at least 30 bars to seed indicators (AMZN had only ~34 bars at its 1997 inflection)
    past = df[df.index <= as_of_date]
    if len(past) < 30:
        return None

    if not indicators_precomputed:
        past = _compute_indicators(past)

    row = past.iloc[-1]

    # Require valid indicator values
    for col in ["ADX", "+DI", "-DI", "RSI", "VolRatio", "Pct52wH", "PctATH", "DaysSinceATH"]:
        if col not in past.columns or np.isnan(row[col]):
            return None

    adx          = float(row["ADX"])
    pdi          = float(row["+DI"])
    ndi          = float(row["-DI"])
    rsi          = float(row["RSI"])
    vol_ratio    = float(row["VolRatio"])
    pct52wh      = float(row["Pct52wH"])
    pct_ath      = float(row["PctATH"])
    days_ath     = float(row["DaysSinceATH"])

    # ── Hard gates (must pass for either pattern) ─────────────────────────────
    if adx < 25 or adx > 50:          return None   # no trend or exhausted
    if (pdi - ndi) < 12:              return None   # not clearly bullish
    if pct52wh < -4.0:                return None   # too far from 52w high
    if rsi < 50 or rsi > 85:          return None   # outside momentum window

    # ── Pattern A: ATH Breakout ───────────────────────────────────────────────
    # Price at/near all-time high — either fresh ATH or reclaiming old ATH after
    # long consolidation (TSLA 2019: 819 days since ATH but still -0.9% from it)
    ath_breakout = (
        pct_ath    >= -2.0   and   # at or within 2% of ATH (no time restriction)
        rsi        >= 60     and
        vol_ratio  >= 1.8
    )

    # ── Pattern B: Base Sleeper ───────────────────────────────────────────────
    # Stock is far from ATH (>15% below) but reclaiming its 52-week high —
    # signals the end of a multi-year base (MNST 2002: -36% ATH, 1247 days base)
    base_sleeper = (
        pct_ath    < -10.0   and   # significantly below ATH
        days_ath   >= 400    and   # long base (400+ days since near ATH)
        pct52wh    >= -3.0   and   # but now reclaiming 52-week high
        vol_ratio  >= 2.0    and   # volume surge on breakout (lowered from 2.5)
        rsi        >= 52
    )

    if not (ath_breakout or base_sleeper):
        return None

    pattern = "ATH_BREAKOUT" if ath_breakout else "BASE_SLEEPER"

    # ── Composite score (0-10) ────────────────────────────────────────────────
    # Each component scaled to 0-2 pts
    s_adx    = min(2.0, (adx - 25) / 10)           # 25->0, 35->2
    s_di     = min(2.0, (pdi - ndi - 12) / 14)     # 12->0, 26->2
    s_rsi    = 2.0 - abs(rsi - 68) / 18            # peak at RSI=68
    s_vol    = min(2.0, (vol_ratio - 1.5) / 1.5)   # 1.5->0, 3.0->2
    s_52wh   = min(2.0, (pct52wh + 4.0) / 2.0)     # -4%->0, -2%->1, 0%->2

    score = max(0.0, s_adx) + max(0.0, s_di) + max(0.0, s_rsi) + max(0.0, s_vol) + max(0.0, s_52wh)
    score = min(10.0, score)

    # Pattern B bonus for very long base (MNST had 1247 days)
    if base_sleeper and days_ath >= 800:
        score = min(10.0, score + 0.5)

    return HoldSignal(
        pattern        = pattern,
        adx            = adx,
        plus_di        = pdi,
        minus_di       = ndi,
        rsi            = rsi,
        vol_ratio      = vol_ratio,
        pct_from_52wh  = pct52wh,
        pct_from_ath   = pct_ath,
        days_since_ath = days_ath,
        score          = score,
    )


# ── Validation: replay the 5 known inflection dates ──────────────────────────

if __name__ == "__main__":
    import yfinance as yf
    from pathlib import Path

    CACHE = Path("ia_cache")
    TESTS = [
        ("NVDA", "1999-08-31"),
        ("MNST", "2002-01-10"),
        ("AMZN", "1997-07-03"),
        ("NFLX", "2003-03-17"),
        ("TSLA", "2019-12-16"),
    ]

    print("\nHold Classifier — Validation against known inflection dates\n")
    print(f"{'Ticker':<6}  {'Date':<12}  {'Result':<14}  {'Pattern':<14}  {'Score':>5}  "
          f"{'ADX':>5}  {'+DI-DI':>7}  {'RSI':>5}  {'VolR':>5}  {'vs52H':>6}")
    print("-" * 90)

    for ticker, date_str in TESTS:
        cache = CACHE / f"{ticker}_ohlcv.csv"
        if cache.exists():
            df = pd.read_csv(cache, index_col=0, parse_dates=True)
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = [c[0] for c in df.columns]
            df.index = pd.to_datetime(df.index).tz_localize(None)
        else:
            df = yf.download(ticker, start="1990-01-01", end="2026-01-01",
                             auto_adjust=True, progress=False)
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = [c[0] for c in df.columns]
            if df.index.tz is not None:
                df.index = df.index.tz_convert(None)

        as_of = pd.Timestamp(date_str)
        sig = is_hold_candidate(ticker, df, as_of)

        if sig:
            print(f"  {ticker:<6}  {date_str:<12}  {'HOLD SIGNAL':<14}  {sig.pattern:<14}  "
                  f"{sig.score:>5.1f}  {sig.adx:>5.1f}  {sig.plus_di - sig.minus_di:>7.1f}  "
                  f"{sig.rsi:>5.1f}  {sig.vol_ratio:>5.2f}  {sig.pct_from_52wh:>5.1f}%")
        else:
            print(f"  {ticker:<6}  {date_str:<12}  {'MISS':<14}")

    # Spot-check: same dates -30 days should NOT fire
    print("\nSpot-check: T-30 days (should NOT fire — pre-inflection noise)")
    print("-" * 60)
    for ticker, date_str in TESTS:
        cache = CACHE / f"{ticker}_ohlcv.csv"
        if cache.exists():
            df = pd.read_csv(cache, index_col=0, parse_dates=True)
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = [c[0] for c in df.columns]
            df.index = pd.to_datetime(df.index).tz_localize(None)
        else:
            df = yf.download(ticker, start="1990-01-01", end="2026-01-01",
                             auto_adjust=True, progress=False)
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = [c[0] for c in df.columns]
            if df.index.tz is not None:
                df.index = df.index.tz_convert(None)

        t30 = pd.Timestamp(date_str) - pd.Timedelta(days=30)
        # find nearest available date
        avail = df.index[df.index <= t30]
        if avail.empty:
            continue
        as_of = avail[-1]
        sig = is_hold_candidate(ticker, df, as_of)
        status = f"HOLD SIGNAL ({sig.pattern}, score={sig.score:.1f})" if sig else "no signal"
        print(f"  {ticker:<6}  {str(as_of.date()):<12}  {status}")

    print()
