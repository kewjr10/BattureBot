"""Refresh + re-score: pull yfinance data through today for USO, XOM, CCL,
UAL, LUV (and DAL for context). Score with the live bot's stack and report
the post-dip technicals.

Strictly read-only — no orders, no config, no watchlist edits.
"""
from __future__ import annotations

import sys
from pathlib import Path
from datetime import date

import numpy as np
import pandas as pd
import yfinance as yf

sys.path.insert(0, str(Path(__file__).parent))
from swing_trading_bot_v2 import TechnicalAnalysis, RegimeDetector  # noqa: E402

TICKERS = ["USO", "XOM", "CCL", "UAL", "LUV", "DAL"]


def fetch(sym: str) -> pd.DataFrame | None:
    df = yf.download(sym, period="1y", interval="1d", progress=False, auto_adjust=False)
    if df is None or df.empty:
        return None
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [c[0].lower() for c in df.columns]
    else:
        df.columns = [c.lower() for c in df.columns]
    df = df.rename(columns={"adj close": "adj_close"}).sort_index()
    return df


def score_dir(df: pd.DataFrame, want: str) -> tuple[float, list[str]]:
    ta = TechnicalAnalysis
    score = 0.0; sigs: list[str] = []
    close = df["close"].iloc[-1]
    ema20 = ta.ema(df["close"], 20).iloc[-1]
    ema50 = ta.ema(df["close"], 50).iloc[-1]
    ema200 = ta.ema(df["close"], 200).iloc[-1]

    if want == "BUY" and ema20 > ema50 > ema200:
        score += 2.0; sigs.append(f"EMA bull stack [{ema20:.2f}>{ema50:.2f}>{ema200:.2f}]")
    elif want == "SELL" and ema20 < ema50 < ema200:
        score += 2.0; sigs.append(f"EMA bear stack [{ema20:.2f}<{ema50:.2f}<{ema200:.2f}]")
    else:
        sigs.append(f"EMA NOT aligned for {want} [{ema20:.2f}/{ema50:.2f}/{ema200:.2f}]")

    macd_line, sig_line, hist = ta.macd(df)
    if want == "BUY" and macd_line.iloc[-1] > sig_line.iloc[-1] and hist.iloc[-1] > hist.iloc[-2]:
        score += 2.0; sigs.append(f"MACD bull + rising hist={hist.iloc[-1]:.3f}")
    elif want == "SELL" and macd_line.iloc[-1] < sig_line.iloc[-1] and hist.iloc[-1] < hist.iloc[-2]:
        score += 2.0; sigs.append(f"MACD bear + falling hist={hist.iloc[-1]:.3f}")
    else:
        sigs.append(f"MACD NOT confirming {want} (hist={hist.iloc[-1]:.3f} prev={hist.iloc[-2]:.3f})")

    if want == "BUY" and close > ema50:
        score += 1.5; sigs.append(f"Close {close:.2f} > EMA50 {ema50:.2f}")
    elif want == "SELL" and close < ema50:
        score += 1.5; sigs.append(f"Close {close:.2f} < EMA50 {ema50:.2f}")
    else:
        sigs.append(f"Close {close:.2f} wrong side of EMA50 {ema50:.2f}")

    adx_val = ta.adx(df).iloc[-1]
    if adx_val > 30:
        score += 1.0; sigs.append(f"ADX {adx_val:.1f}>30")
    else:
        sigs.append(f"ADX weak {adx_val:.1f}")

    vol_sma = ta.volume_sma(df).iloc[-1]
    vr = df["volume"].iloc[-1] / vol_sma if vol_sma else np.nan
    if vr >= 1.5:
        score += 2.0; sigs.append(f"Volume {vr:.2f}x")
    else:
        sigs.append(f"Volume {vr:.2f}x (need >=1.5x)")

    rsi_val = ta.rsi(df).iloc[-1]
    if want == "BUY" and 45 <= rsi_val <= 70:
        score += 1.5; sigs.append(f"RSI {rsi_val:.1f} healthy long")
    elif want == "SELL" and 30 <= rsi_val <= 55:
        score += 1.5; sigs.append(f"RSI {rsi_val:.1f} healthy short")
    else:
        sigs.append(f"RSI {rsi_val:.1f} outside {want} band")

    if len(df) >= 64:
        roc63 = (df["close"].iloc[-1] - df["close"].iloc[-64]) / df["close"].iloc[-64]
        if want == "BUY" and roc63 > 0:
            score += 1.0; sigs.append(f"ROC-63 {roc63:+.1%}")
        elif want == "SELL" and roc63 < 0:
            score += 1.0; sigs.append(f"ROC-63 {roc63:+.1%}")
        else:
            sigs.append(f"ROC-63 {roc63:+.1%} not confirming")

    return round(score, 2), sigs


def main():
    print(f"System date: {date.today()}\n")
    rows = []
    for sym in TICKERS:
        df = fetch(sym)
        if df is None or len(df) < 200:
            print(f"{sym:<6} FETCH FAILED / insufficient")
            continue
        last_date = df.index[-1].strftime("%Y-%m-%d")
        close = float(df["close"].iloc[-1])
        chg5d = (df["close"].iloc[-1] - df["close"].iloc[-6]) / df["close"].iloc[-6]
        chg20d = (df["close"].iloc[-1] - df["close"].iloc[-21]) / df["close"].iloc[-21]
        regime = RegimeDetector.detect(df)
        adx_val = float(TechnicalAnalysis.adx(df).iloc[-1])
        rsi_val = float(TechnicalAnalysis.rsi(df).iloc[-1])
        atr_val = float(TechnicalAnalysis.atr(df).iloc[-1])

        buy_s, buy_sigs = score_dir(df, "BUY")
        sell_s, sell_sigs = score_dir(df, "SELL")

        print(f"{sym:<6} {last_date} close={close:<8.2f} 5d={chg5d:+.1%} 20d={chg20d:+.1%} "
              f"regime={regime:<8} ADX={adx_val:<5.1f} RSI={rsi_val:<5.1f} "
              f"ATR={atr_val:<6.2f} BUY={buy_s} SELL={sell_s}")
        rows.append({
            "symbol": sym, "date": last_date, "close": round(close, 2),
            "5d_pct": round(chg5d, 4), "20d_pct": round(chg20d, 4),
            "regime": regime, "adx": round(adx_val, 1), "rsi": round(rsi_val, 1),
            "atr14": round(atr_val, 2),
            "ema20": round(float(TechnicalAnalysis.ema(df["close"], 20).iloc[-1]), 2),
            "ema50": round(float(TechnicalAnalysis.ema(df["close"], 50).iloc[-1]), 2),
            "ema200": round(float(TechnicalAnalysis.ema(df["close"], 200).iloc[-1]), 2),
            "buy_score": buy_s, "sell_score": sell_s,
            "buy_signals": buy_sigs, "sell_signals": sell_sigs,
        })

    print("\n--- Detail ---")
    for r in rows:
        print(f"\n[{r['symbol']}] EMA20={r['ema20']} EMA50={r['ema50']} EMA200={r['ema200']} ATR14={r['atr14']}")
        print(f"  LONG ({r['buy_score']}):")
        for s in r["buy_signals"]: print(f"    {s}")
        print(f"  SHORT ({r['sell_score']}):")
        for s in r["sell_signals"]: print(f"    {s}")

    # Persist
    out = Path(__file__).parent / "logs" / "_hormuz_refresh.csv"
    out.parent.mkdir(exist_ok=True)
    pd.DataFrame([{k: v for k, v in r.items() if k not in ("buy_signals", "sell_signals")} for r in rows]).to_csv(out, index=False)
    print(f"\nWritten {out}")


if __name__ == "__main__":
    main()
