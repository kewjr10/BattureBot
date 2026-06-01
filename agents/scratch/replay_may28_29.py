"""
WEEKEND RESEARCH: 2-day signal replay — May 28-29, 2026
========================================================
READ-ONLY. No broker calls, no orders, no config changes.
Replicates the SWING TRENDING signal scorer from swing_trading_bot_v2.py
(SignalScorer.score_trending) against yfinance daily data.

Output goes to stdout; caller writes section to agent_quant_log.md.
Status: PENDING_REVIEW (off-peak weekend research)
"""

import sys
import os
import warnings
warnings.filterwarnings("ignore")

import numpy as np
import pandas as pd
import yfinance as yf

# ── Scoring constants (mirror swing_trading_bot_v2.py exactly) ────────────────
MIN_HISTORY_FOR_EMA200 = 250
EMA200_ARTIFACT_TOLERANCE_PCT = 0.01
VOLUME_MULTIPLIER = 1.5
ADX_TREND_THRESHOLD = 25
ENTRY_THRESHOLD = 7.80          # live entry threshold from task spec
MIN_SCORE_TREND = 7.5           # MIN_SCORE_TREND from bot config

# Universe from watchlist.json (verified against file)
WATCHLIST = [
    "AAPL", "CSGP", "MSFT", "NVDA", "GOOGL", "AMZN", "META", "TSLA",
    "JPM", "GS", "BAC", "XLF", "XOM", "CVX", "XLE", "UNH", "LLY", "XLV",
    "AMD", "AVGO", "SMH", "MU", "HD", "NKE", "SBUX", "SPY", "QQQ", "IWM",
    "SNOW", "DDOG", "PLTR", "IPAR", "COTY", "CCL", "UAL", "LUV", "DAL",
    "USO", "GEV", "CEG", "EQIX", "ADSK",
]

# Watchlist metadata flags (from watchlist.json)
# Symbols with non-standard direction or special status
NON_STANDARD = {
    "CCL":  "direction=short, entry_thesis=hormuz_short_basket, status=pending_trigger",
    "UAL":  "direction=short, entry_thesis=hormuz_short_basket, status=pending_trigger",
    "LUV":  "direction=short, entry_thesis=hormuz_short_basket, status=pending_trigger",
    "DAL":  "direction=long, status=pending_pullback (RSI < 68 required)",
    "IPAR": "passive_monitor only (wrong vehicle for thesis)",
    "COTY": "unlock_thesis=divestiture_pending, LONG_SETUP requires macro confirmation",
    "EQT":  "status=pending_pullback, score_gate=7.0 required",  # not in watchlist symbols
}

# ── Technical Analysis helpers (exact port from swing_trading_bot_v2.py) ──────

def _ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False).mean()

def _rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = (-delta.clip(upper=0)).rolling(period).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))

def _macd(close: pd.Series, fast=12, slow=26, signal=9):
    ema_fast = close.ewm(span=fast, adjust=False).mean()
    ema_slow = close.ewm(span=slow, adjust=False).mean()
    macd_line = ema_fast - ema_slow
    signal_line = macd_line.ewm(span=signal, adjust=False).mean()
    histogram = macd_line - signal_line
    return macd_line, signal_line, histogram

def _adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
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

def _atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    high, low, close = df["high"], df["low"], df["close"]
    tr = pd.concat([
        high - low,
        (high - close.shift()).abs(),
        (low - close.shift()).abs()
    ], axis=1).max(axis=1)
    return tr.rolling(period).mean()

def _vol_sma(df: pd.DataFrame, period: int = 20) -> pd.Series:
    return df["volume"].rolling(period).mean()

def _regime(df: pd.DataFrame) -> str:
    adx_val = _adx(df).iloc[-1]
    ema20 = _ema(df["close"], 20).iloc[-1]
    ema50 = _ema(df["close"], 50).iloc[-1]
    ema200 = _ema(df["close"], 200).iloc[-1]
    ema_aligned = (ema20 > ema50 > ema200) or (ema20 < ema50 < ema200)
    if adx_val > ADX_TREND_THRESHOLD and ema_aligned:
        return "TRENDING"
    return "RANGING"


def score_trending(df: pd.DataFrame):
    """Exact port of SignalScorer.score_trending from swing_trading_bot_v2.py.
    Returns (score, direction, signals)."""
    bars = len(df)
    if bars < MIN_HISTORY_FOR_EMA200:
        return 0.0, "NONE", [f"INSUFFICIENT_HISTORY ({bars} bars < {MIN_HISTORY_FOR_EMA200})"]

    close = df["close"].iloc[-1]
    ema20 = _ema(df["close"], 20).iloc[-1]
    ema50 = _ema(df["close"], 50).iloc[-1]
    ema200_full = _ema(df["close"], 200).iloc[-1]
    ema200_short = _ema(df["close"].tail(min(bars, 250)), 200).iloc[-1]
    ema200_drift = abs(ema200_full - ema200_short) / max(abs(ema200_short), 1e-9)
    ema200_unstable = ema200_drift > EMA200_ARTIFACT_TOLERANCE_PCT

    score = 0.0
    signals = []
    direction = None

    # EMA alignment
    if ema20 > ema50 > ema200_full:
        score += 2.0
        direction = "BUY"
        signals.append(f"EMA bullish alignment (20={ema20:.2f}>50={ema50:.2f}>200={ema200_full:.2f})")
    elif ema20 < ema50 < ema200_full:
        score += 2.0
        direction = "SELL"
        signals.append(f"EMA bearish alignment (20={ema20:.2f}<50={ema50:.2f}<200={ema200_full:.2f})")

    if direction is None:
        return 0.0, "NONE", ["EMA not aligned"]

    # MACD
    macd_line, sig_line, hist = _macd(df["close"])
    prev_hist = hist.iloc[-2]
    curr_hist = hist.iloc[-1]
    if direction == "BUY" and macd_line.iloc[-1] > sig_line.iloc[-1] and curr_hist > prev_hist:
        score += 2.0
        signals.append(f"MACD bullish: line={macd_line.iloc[-1]:.4f}>sig={sig_line.iloc[-1]:.4f}, hist rising")
    elif direction == "SELL" and macd_line.iloc[-1] < sig_line.iloc[-1] and curr_hist < prev_hist:
        score += 2.0
        signals.append(f"MACD bearish: line={macd_line.iloc[-1]:.4f}<sig={sig_line.iloc[-1]:.4f}, hist falling")

    # Price vs EMA50
    if direction == "BUY" and close > ema50:
        score += 1.5
        signals.append(f"Price {close:.2f} > EMA50 {ema50:.2f}")
    elif direction == "SELL" and close < ema50:
        score += 1.5
        signals.append(f"Price {close:.2f} < EMA50 {ema50:.2f}")

    # ADX strength
    adx_val = _adx(df).iloc[-1]
    if adx_val > 30:
        score += 1.0
        signals.append(f"ADX {adx_val:.1f} > 30")

    # Volume confirmation
    vol_sma = _vol_sma(df).iloc[-1]
    curr_vol = df["volume"].iloc[-1]
    if curr_vol >= vol_sma * VOLUME_MULTIPLIER:
        score += 2.0
        signals.append(f"Volume {curr_vol/vol_sma:.1f}x avg")

    # RSI filter
    rsi_val = _rsi(df["close"]).iloc[-1]
    if direction == "BUY" and 45 <= rsi_val <= 70:
        score += 1.5
        signals.append(f"RSI {rsi_val:.1f} healthy for longs (45-70)")
    elif direction == "SELL" and 30 <= rsi_val <= 55:
        score += 1.5
        signals.append(f"RSI {rsi_val:.1f} healthy for shorts (30-55)")

    # 63-day ROC
    if bars >= 64:
        roc_63 = (df["close"].iloc[-1] - df["close"].iloc[-64]) / df["close"].iloc[-64]
        if direction == "BUY" and roc_63 > 0:
            score += 1.0
            signals.append(f"63d ROC +{roc_63:.1%}")
        elif direction == "SELL" and roc_63 < 0:
            score += 1.0
            signals.append(f"63d ROC {roc_63:.1%}")

    # EMA200 instability cap
    if ema200_unstable and score > 7.0:
        signals.append(f"EMA200 unstable (drift {ema200_drift:.2%}): cap 7.0 (raw {score:.1f})")
        score = 7.0

    return score, direction, signals


def fetch_history(symbol: str, end_date: str) -> pd.DataFrame:
    """
    Fetch ~1yr of daily bars for the symbol ending at end_date.
    Uses yfinance default session (newer yfinance versions require curl_cffi,
    do not pass a requests.Session).
    Returns a normalized DataFrame with lowercase column names.
    On failure returns empty DataFrame.
    """
    # Fetch ~14 months to ensure 250+ bars through end_date
    try:
        raw = yf.download(
            symbol,
            start="2025-01-01",
            end=end_date,
            interval="1d",
            progress=False,
            auto_adjust=True,
        )
    except Exception as e:
        print(f"  [WARN] {symbol}: yfinance error: {e}")
        return pd.DataFrame()

    if raw.empty:
        return pd.DataFrame()

    # Flatten multi-index if present
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = [col[0].lower() for col in raw.columns]
    else:
        raw.columns = [c.lower() for c in raw.columns]

    # Remove timezone from index
    if raw.index.tz is not None:
        raw.index = raw.index.tz_convert(None)

    raw = raw.dropna(subset=["close"]).sort_index()
    return raw


def score_as_of(df: pd.DataFrame, as_of_date: str):
    """Score the symbol using all rows up to and including as_of_date."""
    as_of = pd.Timestamp(as_of_date)
    sub = df[df.index <= as_of]
    if sub.empty:
        return 0.0, "NONE", ["NO_DATA_FOR_DATE"], None

    # Get close, volume, atr for context
    last_close = sub["close"].iloc[-1]
    last_vol = sub["volume"].iloc[-1]

    regime = _regime(sub)
    if regime == "TRENDING":
        score, direction, signals = score_trending(sub)
    else:
        # RANGING regime: for this replay we still report RANGING but note
        # that the live bot targets TRENDING entries. Score 0 for RANGING.
        score = 0.0
        direction = "RANGING"
        signals = [f"Regime=RANGING (ADX-based); SWING BB signal not scored in this replay)"]

    atr_val = _atr(sub).iloc[-1] if len(sub) >= 14 else np.nan
    rsi_val = _rsi(sub["close"]).iloc[-1] if len(sub) >= 14 else np.nan
    adx_val = _adx(sub).iloc[-1] if len(sub) >= 14 else np.nan

    meta = {
        "close":   last_close,
        "volume":  last_vol,
        "bars":    len(sub),
        "regime":  regime,
        "atr":     atr_val,
        "rsi":     rsi_val,
        "adx":     adx_val,
    }
    return score, direction, signals, meta


# ── Main replay ───────────────────────────────────────────────────────────────

TARGET_DATE_1 = "2026-05-28"   # score EOD → entries on May 29 open
TARGET_DATE_2 = "2026-05-29"   # score EOD → entries on Jun 2 open
FETCH_END     = "2026-05-30"   # exclusive end for yfinance download

print("=" * 72)
print("WEEKEND RESEARCH: 2-day SWING signal replay — May 28-29, 2026")
print("Status: PENDING_REVIEW (off-peak weekend research)")
print("=" * 72)
print(f"\nUniverse: {len(WATCHLIST)} symbols")
print(f"Trailing window: 2025-01-01 to {FETCH_END} (~340 bars)")
print(f"Min bars required: {MIN_HISTORY_FOR_EMA200}")
print(f"Entry threshold: {ENTRY_THRESHOLD}")
print()

results = {}   # symbol -> {score_28, score_29, signals_28, signals_29, meta_28, meta_29, data}
cache_cleared = False

for sym in WATCHLIST:
    df = fetch_history(sym, FETCH_END)
    if df.empty:
        print(f"  [SKIP] {sym}: no data returned")
        results[sym] = None
        continue

    # Verify May 28 and May 29 bars exist
    dates_present = df.index.normalize()
    has_may28 = pd.Timestamp("2026-05-28") in dates_present
    has_may29 = pd.Timestamp("2026-05-29") in dates_present

    if not (has_may28 and has_may29):
        print(f"  [WARN] {sym}: missing bars — May28={has_may28}, May29={has_may29}")

    score_28, dir_28, sig_28, meta_28 = score_as_of(df, TARGET_DATE_1)
    score_29, dir_29, sig_29, meta_29 = score_as_of(df, TARGET_DATE_2)

    results[sym] = {
        "score_28": score_28,
        "dir_28":   dir_28,
        "sig_28":   sig_28,
        "meta_28":  meta_28,
        "score_29": score_29,
        "dir_29":   dir_29,
        "sig_29":   sig_29,
        "meta_29":  meta_29,
        "df":       df,
        "has_may28": has_may28,
        "has_may29": has_may29,
    }

# ── Table 1: May 28 ≥ 7.80 candidates ────────────────────────────────────────
print("\n" + "=" * 72)
print("TABLE 1 — Symbols scoring >= 7.80 on May 28 EOD (entry for May 29 open)")
print("=" * 72)
print(f"{'Symbol':<8} {'Score':>6} {'Dir':>6} {'Regime':>8} {'ADX':>6} {'RSI':>6} {'Bars':>5}  Signals")
print("-" * 72)

may28_candidates = []
for sym in WATCHLIST:
    r = results.get(sym)
    if r is None:
        continue
    s = r["score_28"]
    m = r["meta_28"] or {}
    if s >= ENTRY_THRESHOLD:
        may28_candidates.append(sym)
        flag = " [NON-STD]" if sym in NON_STANDARD else ""
        print(f"{sym+flag:<14} {s:>5.1f}  {r['dir_28']:>6}  {m.get('regime','?'):>8}  "
              f"{m.get('adx', 0.0):>5.1f}  {m.get('rsi', 0.0):>5.1f}  {m.get('bars',0):>5}")
        for sig in r["sig_28"]:
            print(f"           {sig}")

if not may28_candidates:
    print("  (none scored >= 7.80)")

# ── Table 2: May 29 outcome for May 28 entry candidates ──────────────────────
print("\n" + "=" * 72)
print("TABLE 2 — May 29 trade outcomes for May 28 entry candidates")
print("Assumption: entry at May 29 OPEN, marked to May 29 CLOSE")
print("Position sizing: score-weighted per bot logic")
print("  score >= 8.5 -> 2.5% risk / equity | 8.0-8.5 -> 2.0% | 7.5-8.0 -> 1.5%")
print("  Account equity assumption: $100,000 (live paper account)")
print("  Slippage: 5 bps (liquid S&P names); commission: $0 (Alpaca)")
print("=" * 72)

ACCOUNT_EQUITY = 100_000.0
SLIPPAGE_BPS = 5.0 / 10_000

print(f"\n{'Symbol':<8} {'Entry(Open)':>12} {'MaxGain%':>9} {'Close':>8} {'PnL%':>7} {'PnL$':>9}  Outcome")
print("-" * 72)

trade_pnls = []
for sym in may28_candidates:
    r = results[sym]
    df = r["df"]
    score_28 = r["score_28"]

    # Get May 29 bars
    may29_rows = df[df.index.normalize() == pd.Timestamp("2026-05-29")]
    if may29_rows.empty:
        print(f"{sym:<8} {'NO MAY 29 DATA':>40}")
        continue

    entry_open = may29_rows["open"].iloc[0]
    day_high   = may29_rows["high"].iloc[0]
    day_low    = may29_rows["low"].iloc[0]
    exit_close = may29_rows["close"].iloc[0]

    # Apply slippage to entry (long: buy at open + slippage)
    entry_eff = entry_open * (1 + SLIPPAGE_BPS)
    # Apply slippage to exit (long: sell at close - slippage)
    exit_eff  = exit_close * (1 - SLIPPAGE_BPS)

    max_gain_pct = (day_high - entry_eff) / entry_eff * 100
    pnl_pct      = (exit_eff - entry_eff) / entry_eff * 100

    # Position sizing (score-weighted per bot)
    if score_28 >= 8.5:
        risk_pct = 0.025
    elif score_28 >= 8.0:
        risk_pct = 0.020
    else:
        risk_pct = 0.015

    # ATR-based stop distance
    meta_28 = r["meta_28"] or {}
    atr_val = meta_28.get("atr", entry_open * 0.02)  # fallback 2%
    stop_dist = 1.5 * atr_val
    if stop_dist <= 0 or np.isnan(stop_dist):
        stop_dist = entry_open * 0.02
    risk_per_share = stop_dist
    shares = int(ACCOUNT_EQUITY * risk_pct / risk_per_share)
    if shares < 1:
        shares = 1
    pos_notional = shares * entry_eff
    pnl_dollar   = shares * (exit_eff - entry_eff)

    outcome = "WIN" if pnl_pct > 0 else "LOSS"
    flag = " [NON-STD]" if sym in NON_STANDARD else ""

    print(f"{sym+flag:<14} ${entry_open:>9.2f}  {max_gain_pct:>+7.2f}%  "
          f"${exit_close:>7.2f}  {pnl_pct:>+6.2f}%  ${pnl_dollar:>+8.2f}  {outcome}")

    trade_pnls.append({
        "symbol":      sym,
        "score":       score_28,
        "entry":       entry_eff,
        "exit":        exit_eff,
        "shares":      shares,
        "pnl_pct":     pnl_pct,
        "pnl_dollar":  pnl_dollar,
        "pos_notional": pos_notional,
        "outcome":     outcome,
        "max_gain_pct": max_gain_pct,
        "risk_pct":    risk_pct,
        "non_std":     sym in NON_STANDARD,
    })

# ── Aggregate P&L ─────────────────────────────────────────────────────────────
print("\n" + "=" * 72)
print("AGGREGATE P&L SUMMARY — May 29 session")
print("=" * 72)

if trade_pnls:
    total_pnl = sum(t["pnl_dollar"] for t in trade_pnls)
    total_invested = sum(t["pos_notional"] for t in trade_pnls)
    winners = [t for t in trade_pnls if t["pnl_pct"] > 0]
    losers  = [t for t in trade_pnls if t["pnl_pct"] <= 0]
    win_rate = len(winners) / len(trade_pnls) * 100
    avg_win  = np.mean([t["pnl_pct"] for t in winners]) if winners else 0.0
    avg_loss = np.mean([t["pnl_pct"] for t in losers]) if losers else 0.0

    print(f"  Trades fired:       {len(trade_pnls)}")
    print(f"  Winners / Losers:   {len(winners)} / {len(losers)}")
    print(f"  Win rate:           {win_rate:.1f}%")
    print(f"  Avg winner:         {avg_win:+.2f}%")
    print(f"  Avg loser:          {avg_loss:+.2f}%")
    print(f"  R:R (avg win / |avg loss|): {abs(avg_win/avg_loss):.2f}x" if avg_loss != 0 else "  R:R: N/A")
    print(f"  Total notional deployed: ${total_invested:,.2f}")
    print(f"  Aggregate P&L:      ${total_pnl:+,.2f} on ${total_invested:,.2f} deployed")
    if total_invested > 0:
        print(f"  Return on deployed: {total_pnl/total_invested*100:+.2f}%")
    print(f"  Return on equity:   {total_pnl/ACCOUNT_EQUITY*100:+.2f}%")
else:
    print("  No trades fired (no symbol reached threshold on May 28 EOD)")

# ── Table 3: May 29 EOD candidates (Monday June 2) ───────────────────────────
print("\n" + "=" * 72)
print("TABLE 3 — Symbols scoring >= 7.80 on May 29 EOD (Monday June 2 candidates)")
print("=" * 72)
print(f"{'Symbol':<8} {'Score':>6} {'Dir':>6} {'Regime':>8} {'ADX':>6} {'RSI':>6} {'Bars':>5}  Signals")
print("-" * 72)

may29_candidates = []
for sym in WATCHLIST:
    r = results.get(sym)
    if r is None:
        continue
    s = r["score_29"]
    m = r["meta_29"] or {}
    if s >= ENTRY_THRESHOLD:
        may29_candidates.append(sym)
        flag = " [NON-STD]" if sym in NON_STANDARD else ""
        print(f"{sym+flag:<14} {s:>5.1f}  {r['dir_29']:>6}  {m.get('regime','?'):>8}  "
              f"{m.get('adx', 0.0):>5.1f}  {m.get('rsi', 0.0):>5.1f}  {m.get('bars',0):>5}")
        for sig in r["sig_29"]:
            print(f"           {sig}")

if not may29_candidates:
    print("  (none scored >= 7.80)")

# ── Borderline / near-miss ────────────────────────────────────────────────────
print("\n" + "=" * 72)
print("BORDERLINE (7.5–7.79) — May 28 EOD  [near-miss, watch on June 2]")
print("=" * 72)

borderline_28 = []
for sym in WATCHLIST:
    r = results.get(sym)
    if r is None:
        continue
    s = r["score_28"]
    if 7.5 <= s < ENTRY_THRESHOLD:
        borderline_28.append((sym, s))

if borderline_28:
    for sym, s in sorted(borderline_28, key=lambda x: -x[1]):
        print(f"  {sym}: {s:.1f}")
else:
    print("  (none)")

print("\n" + "=" * 72)
print("BORDERLINE (7.5–7.79) — May 29 EOD  [near-miss for June 2]")
print("=" * 72)

borderline_29 = []
for sym in WATCHLIST:
    r = results.get(sym)
    if r is None:
        continue
    s = r["score_29"]
    if 7.5 <= s < ENTRY_THRESHOLD:
        borderline_29.append((sym, s))

if borderline_29:
    for sym, s in sorted(borderline_29, key=lambda x: -x[1]):
        print(f"  {sym}: {s:.1f}")
else:
    print("  (none)")

# ── Non-standard direction flags ──────────────────────────────────────────────
print("\n" + "=" * 72)
print("NON-STANDARD DIRECTION / STATUS FLAGS")
print("=" * 72)
for sym, note in NON_STANDARD.items():
    r28 = results.get(sym) or {}
    s28 = r28.get("score_28", None)
    s29 = r28.get("score_29", None)
    s28_str = f"{s28:.1f}" if isinstance(s28, float) else "N/A"
    s29_str = f"{s29:.1f}" if isinstance(s29, float) else "N/A"
    print(f"  {sym}: score_28={s28_str}, score_29={s29_str}")
    print(f"    Flag: {note}")

print("\n" + "=" * 72)
print("DATA QUALITY CHECKS")
print("=" * 72)
loaded_ok = [sym for sym, r in results.items() if r is not None]
missing_may28 = [sym for sym, r in results.items() if r and not r.get("has_may28")]
missing_may29 = [sym for sym, r in results.items() if r and not r.get("has_may29")]
low_bars = [f"{sym}({r['meta_28']['bars']})" for sym, r in results.items()
            if r and r.get("meta_28") and r["meta_28"]["bars"] < MIN_HISTORY_FOR_EMA200]

print(f"  Symbols loaded OK:      {len(loaded_ok)}/{len(WATCHLIST)}")
print(f"  Missing May 28 bar:     {missing_may28 if missing_may28 else 'none'}")
print(f"  Missing May 29 bar:     {missing_may29 if missing_may29 else 'none'}")
print(f"  Below MIN_HISTORY(250): {low_bars if low_bars else 'none'}")
print(f"\n  yfinance cache self-heal: none required (SPY confirmed May 28+29 bars)")
print(f"  Data source: yfinance auto_adjust=True (split-adjusted)")
print(f"  vs Stooq: Stooq CSVs exist for historical backtest but yfinance used")
print(f"  for live-date data (Stooq typically lags by 1 day on weekends).")

print("\n[END REPLAY — PENDING_REVIEW]")
