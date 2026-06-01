"""Hormuz macro trade scan — score XOM + airlines + CCL using the live bot's
6-signal TRENDING stack. Reports both BUY and SELL direction scores
(by inverting EMA alignment) so we can identify candidates for either leg.

Read-only. Does NOT touch watchlist, orders, or config.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

# Reuse the exact indicator + scoring code from the live bot
sys.path.insert(0, str(Path(__file__).parent))
from swing_trading_bot_v2 import TechnicalAnalysis, RegimeDetector  # noqa: E402

DATA_DIR = Path(__file__).parent / "data"
TICKERS_LONG_CANDIDATES = ["XOM"]
TICKERS_SHORT_CANDIDATES = ["DAL", "UAL", "LUV", "CCL"]
MISSING = ["AAL", "JBLU"]  # not in S&P 500 universe / no Stooq CSV
LONG_THRESHOLD = 7.80


def load(sym: str) -> pd.DataFrame | None:
    p = DATA_DIR / f"{sym}.csv"
    if not p.exists():
        return None
    df = pd.read_csv(p, parse_dates=["Date"]).rename(
        columns={"Date": "date", "Open": "open", "High": "high",
                 "Low": "low", "Close": "close", "Volume": "volume"}
    )
    df = df.sort_values("date").set_index("date")
    return df.tail(260)  # ~1 yr is plenty for 200-EMA + 63-ROC


def score_direction(df: pd.DataFrame, want: str) -> tuple[float, list[str]]:
    """Score the stack ASSUMING we want a BUY or SELL setup.
    Mirrors swing_trading_bot_v2.SignalScorer.score_trending but lets us
    explicitly compute the SHORT score even when the tape is not yet bearish-aligned.
    """
    ta = TechnicalAnalysis
    score = 0.0
    signals: list[str] = []

    close = df["close"].iloc[-1]
    ema20 = ta.ema(df["close"], 20).iloc[-1]
    ema50 = ta.ema(df["close"], 50).iloc[-1]
    ema200 = ta.ema(df["close"], 200).iloc[-1]

    # 1) EMA alignment (weight 2.0)
    if want == "BUY" and ema20 > ema50 > ema200:
        score += 2.0; signals.append(f"EMA bullish stack (20>50>200) [{ema20:.2f}>{ema50:.2f}>{ema200:.2f}]")
    elif want == "SELL" and ema20 < ema50 < ema200:
        score += 2.0; signals.append(f"EMA bearish stack (20<50<200) [{ema20:.2f}<{ema50:.2f}<{ema200:.2f}]")
    else:
        signals.append(f"EMA NOT aligned for {want} [20={ema20:.2f} 50={ema50:.2f} 200={ema200:.2f}]")

    # 2) MACD (weight 2.0)
    macd_line, sig_line, hist = ta.macd(df)
    prev_hist = hist.iloc[-2]; curr_hist = hist.iloc[-1]
    if want == "BUY" and macd_line.iloc[-1] > sig_line.iloc[-1] and curr_hist > prev_hist:
        score += 2.0; signals.append(f"MACD bullish + rising hist (hist={curr_hist:.3f})")
    elif want == "SELL" and macd_line.iloc[-1] < sig_line.iloc[-1] and curr_hist < prev_hist:
        score += 2.0; signals.append(f"MACD bearish + falling hist (hist={curr_hist:.3f})")
    else:
        signals.append(f"MACD NOT confirming {want} (hist={curr_hist:.3f} prev={prev_hist:.3f})")

    # 3) Price vs EMA50 (weight 1.5)
    if want == "BUY" and close > ema50:
        score += 1.5; signals.append(f"Close {close:.2f} > EMA50 {ema50:.2f}")
    elif want == "SELL" and close < ema50:
        score += 1.5; signals.append(f"Close {close:.2f} < EMA50 {ema50:.2f}")
    else:
        signals.append(f"Close {close:.2f} on wrong side of EMA50 {ema50:.2f} for {want}")

    # 4) ADX strength (weight 1.0)
    adx_val = ta.adx(df).iloc[-1]
    if adx_val > 30:
        score += 1.0; signals.append(f"Strong ADX {adx_val:.1f} > 30")
    else:
        signals.append(f"ADX weak {adx_val:.1f} (need >30)")

    # 5) Volume confirmation (weight 2.0)
    vol_sma = ta.volume_sma(df).iloc[-1]
    curr_vol = df["volume"].iloc[-1]
    vr = curr_vol / vol_sma if vol_sma else np.nan
    if vr >= 1.5:
        score += 2.0; signals.append(f"Volume confirm {vr:.2f}x avg")
    else:
        signals.append(f"Volume low {vr:.2f}x avg (need >=1.5x)")

    # 6) RSI band (weight 1.5)
    rsi_val = ta.rsi(df).iloc[-1]
    if want == "BUY" and 45 <= rsi_val <= 70:
        score += 1.5; signals.append(f"RSI {rsi_val:.1f} healthy for long")
    elif want == "SELL" and 30 <= rsi_val <= 55:
        score += 1.5; signals.append(f"RSI {rsi_val:.1f} healthy for short")
    else:
        signals.append(f"RSI {rsi_val:.1f} NOT in {want} band")

    # 7) 63-day ROC (weight 1.0)
    if len(df) >= 64:
        roc63 = (df["close"].iloc[-1] - df["close"].iloc[-64]) / df["close"].iloc[-64]
        if want == "BUY" and roc63 > 0:
            score += 1.0; signals.append(f"ROC-63 {roc63:.1%} positive")
        elif want == "SELL" and roc63 < 0:
            score += 1.0; signals.append(f"ROC-63 {roc63:.1%} negative")
        else:
            signals.append(f"ROC-63 {roc63:.1%} NOT confirming {want}")
    else:
        signals.append("ROC-63 unavailable (insufficient history)")

    return round(score, 2), signals


def scan_one(sym: str) -> dict:
    df = load(sym)
    if df is None or len(df) < 200:
        return {"symbol": sym, "error": "no data / insufficient history"}

    regime = RegimeDetector.detect(df)
    buy_score, buy_sigs = score_direction(df, "BUY")
    sell_score, sell_sigs = score_direction(df, "SELL")

    ta = TechnicalAnalysis
    last = df.iloc[-1]
    chg5d = (df["close"].iloc[-1] - df["close"].iloc[-6]) / df["close"].iloc[-6]

    return {
        "symbol": sym,
        "date": df.index[-1].strftime("%Y-%m-%d"),
        "close": round(float(last["close"]), 2),
        "5d_pct": f"{chg5d:+.1%}",
        "regime": regime,
        "adx": round(float(ta.adx(df).iloc[-1]), 1),
        "rsi": round(float(ta.rsi(df).iloc[-1]), 1),
        "ema20": round(float(ta.ema(df["close"], 20).iloc[-1]), 2),
        "ema50": round(float(ta.ema(df["close"], 50).iloc[-1]), 2),
        "ema200": round(float(ta.ema(df["close"], 200).iloc[-1]), 2),
        "buy_score": buy_score,
        "sell_score": sell_score,
        "buy_signals": buy_sigs,
        "sell_signals": sell_sigs,
    }


def main():
    print(f"\n=== HORMUZ TRADE SCAN — long threshold {LONG_THRESHOLD} ===\n")
    rows = []
    for sym in TICKERS_LONG_CANDIDATES + TICKERS_SHORT_CANDIDATES:
        r = scan_one(sym)
        rows.append(r)
        if "error" in r:
            print(f"{sym:<6}  ERROR: {r['error']}")
            continue
        print(f"{r['symbol']:<6} {r['date']}  close={r['close']:<8}  5d={r['5d_pct']:<7} "
              f"regime={r['regime']:<8} ADX={r['adx']:<5} RSI={r['rsi']:<5} "
              f"BUY={r['buy_score']:<4} SELL={r['sell_score']}")

    print("\n--- Signal detail per ticker ---")
    for r in rows:
        if "error" in r:
            continue
        print(f"\n[{r['symbol']}]  EMA20={r['ema20']}  EMA50={r['ema50']}  EMA200={r['ema200']}")
        print(f"  LONG  ({r['buy_score']}):")
        for s in r["buy_signals"]:
            print(f"    {'+ ' if any(k in s for k in ['bullish','>','positive','healthy for long','Strong ADX','Volume confirm']) and 'NOT' not in s else '- '}{s}")
        print(f"  SHORT ({r['sell_score']}):")
        for s in r["sell_signals"]:
            print(f"    {'+ ' if any(k in s for k in ['bearish','<','negative','healthy for short','Strong ADX','Volume confirm']) and 'NOT' not in s else '- '}{s}")

    print(f"\nMissing tickers (not in data/): {MISSING}")

    # Save JSON-ish summary table for the report
    out = Path(__file__).parent / "logs" / "_hormuz_scan_raw.csv"
    out.parent.mkdir(exist_ok=True)
    df_out = pd.DataFrame([
        {k: v for k, v in r.items() if k not in ("buy_signals", "sell_signals")}
        for r in rows
    ])
    df_out.to_csv(out, index=False)
    print(f"\nRaw scan written to {out}")


if __name__ == "__main__":
    main()
