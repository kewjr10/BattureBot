"""
survivorship_bias_check.py
==========================
Tests whether the structural HOLD filter (ATH_BREAKOUT / BASE_SLEEPER) would
have entered positions in famous S&P 500 collapses, and how those positions
would have exited.

Steps:
1. Download delisted ticker data from Stooq, falling back to yfinance.
2. Scan each ticker through is_hold_candidate() in the 2 years before collapse.
3. Simulate trailing-stop exit for any triggered entries.
4. Write findings to survivorship_bias_test.txt.
"""

import sys
import io
import warnings
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import requests

warnings.filterwarnings("ignore")

# ── Paths ──────────────────────────────────────────────────────────────────────
DATA_DIR  = Path(r"C:\Users\kewjr\BattureBot\data")
OUT_FILE  = Path(r"C:\Users\kewjr\BattureBot\survivorship_bias_test.txt")

# ── Target collapsed stocks ────────────────────────────────────────────────────
# (ticker, stooq_symbol, collapse_date, peak_approx, description)
# Notes on data availability:
#   - Stooq now requires an API key → returns instructions page, not CSV
#   - yfinance: most pre-2008 delisted NYSE tickers return 0 bars (not in Yahoo archives)
#   - FNM/FRE traded OTC as FNMA/FMCC from ~2003; that data IS available via yfinance
#   - CFC available via yfinance (acquired by BofA, retains historical archive)
TARGETS = [
    ("ENE",  "ene.us",  "2001-12-02", "2000-08-23", "Enron Corp – accounting fraud, bankruptcy Dec 2001"),
    ("WCOM", "wcom.us", "2002-07-21", "1999-06-21", "WorldCom – accounting fraud, bankruptcy Jul 2002"),
    ("LEH",  "leh.us",  "2008-09-15", "2007-02-01", "Lehman Brothers – subprime collapse, bankruptcy Sep 2008"),
    ("BSC",  "bsc.us",  "2008-03-14", "2007-01-12", "Bear Stearns – forced sale to JPM @ $10, Mar 2008"),
    ("WAMU", "wamu.us", "2008-09-25", "2007-04-05", "Washington Mutual – seized by FDIC, Sep 2008"),
    ("CFC",  "cfc.us",  "2008-01-11", "2007-02-13", "Countrywide Financial – subprime crisis, acquired by BofA"),
    # Fannie/Freddie: NYSE tickers FNM/FRE not in yfinance archive;
    # use OTC continuations FNMA/FMCC which cover 2003-2009 (pre/during conservatorship)
    ("FNMA", "fnm.us",  "2008-09-07", "2004-12-31", "Fannie Mae (OTC:FNMA) – conservatorship Sep 2008 [proxy for FNM]"),
    ("FMCC", "fre.us",  "2008-09-07", "2004-12-31", "Freddie Mac (OTC:FMCC) – conservatorship Sep 2008 [proxy for FRE]"),
    ("PALM", "palm.us", "2010-07-01", "2000-11-01", "Palm Inc – missed smartphone era, acquired by HP"),
    ("WEBM", "webm.us", "2002-02-01", "2000-01-14", "WebMD Health (old) – dot-com era collapse"),
]

# ── hold_classifier inlined (avoid import-path issues) ─────────────────────────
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
    out = df.copy()
    delta = out["Close"].diff()
    out["RSI"] = 100 - (100 / (
        1 + _wilder(delta.clip(lower=0), period) /
            _wilder(-delta.clip(upper=0), period).replace(0, np.nan)
    ))
    hi, lo, cl = out["High"], out["Low"], out["Close"]
    prev_cl = cl.shift(1)
    tr  = pd.concat([hi - lo, (hi - prev_cl).abs(), (lo - prev_cl).abs()], axis=1).max(axis=1)
    up  = hi - hi.shift(1)
    dn  = lo.shift(1) - lo
    pdm = up.where((up > dn) & (up > 0), 0.0)
    ndm = dn.where((dn > up) & (dn > 0), 0.0)
    atr_s = _wilder(tr, period)
    pdi   = 100 * _wilder(pdm, period) / atr_s.replace(0, np.nan)
    ndi   = 100 * _wilder(ndm, period) / atr_s.replace(0, np.nan)
    dx    = 100 * (pdi - ndi).abs() / (pdi + ndi).replace(0, np.nan)
    out["ATR"]  = atr_s
    out["+DI"]  = pdi
    out["-DI"]  = ndi
    out["ADX"]  = _wilder(dx, period)
    out["VolMA20"]  = out["Volume"].rolling(20, min_periods=10).mean()
    out["VolRatio"] = out["Volume"] / out["VolMA20"].replace(0, np.nan)
    out["High52w"]  = out["Close"].rolling(252, min_periods=50).max()
    out["Pct52wH"]  = (out["Close"] - out["High52w"]) / out["High52w"] * 100
    out["ATH"]      = out["Close"].cummax()
    out["PctATH"]   = (out["Close"] - out["ATH"]) / out["ATH"] * 100
    days_list = []
    last_ath_date = None
    for dt, row in out.iterrows():
        if row["PctATH"] >= -0.5:
            last_ath_date = dt
        days_list.append((dt - last_ath_date).days if last_ath_date is not None else np.nan)
    out["DaysSinceATH"] = days_list
    out["EMA200"] = out["Close"].ewm(span=200, adjust=False).mean()
    return out


def is_hold_candidate(df_with_indicators: pd.DataFrame, as_of_date: pd.Timestamp):
    past = df_with_indicators[df_with_indicators.index <= as_of_date]
    if len(past) < 30:
        return None
    row = past.iloc[-1]
    for col in ["ADX", "+DI", "-DI", "RSI", "VolRatio", "Pct52wH", "PctATH", "DaysSinceATH"]:
        if col not in past.columns or (isinstance(row[col], float) and np.isnan(row[col])):
            return None
    adx       = float(row["ADX"])
    pdi       = float(row["+DI"])
    ndi       = float(row["-DI"])
    rsi       = float(row["RSI"])
    vol_ratio = float(row["VolRatio"])
    pct52wh   = float(row["Pct52wH"])
    pct_ath   = float(row["PctATH"])
    days_ath  = float(row["DaysSinceATH"])
    if adx < 25 or adx > 50:    return None
    if (pdi - ndi) < 12:        return None
    if pct52wh < -4.0:          return None
    if rsi < 50 or rsi > 85:    return None
    ath_breakout = (pct_ath >= -2.0 and rsi >= 60 and vol_ratio >= 1.8)
    base_sleeper = (
        pct_ath < -10.0 and days_ath >= 400 and
        pct52wh >= -3.0 and vol_ratio >= 2.0 and rsi >= 52
    )
    if not (ath_breakout or base_sleeper):
        return None
    pattern = "ATH_BREAKOUT" if ath_breakout else "BASE_SLEEPER"
    s_adx  = min(2.0, (adx - 25) / 10)
    s_di   = min(2.0, (pdi - ndi - 12) / 14)
    s_rsi  = 2.0 - abs(rsi - 68) / 18
    s_vol  = min(2.0, (vol_ratio - 1.5) / 1.5)
    s_52wh = min(2.0, (pct52wh + 4.0) / 2.0)
    score  = max(0.0, s_adx) + max(0.0, s_di) + max(0.0, s_rsi) + max(0.0, s_vol) + max(0.0, s_52wh)
    score  = min(10.0, score)
    if base_sleeper and days_ath >= 800:
        score = min(10.0, score + 0.5)
    return {"pattern": pattern, "score": score, "adx": adx, "pdi": pdi, "ndi": ndi,
            "rsi": rsi, "vol_ratio": vol_ratio, "pct52wh": pct52wh,
            "pct_ath": pct_ath, "days_ath": days_ath, "close": float(row["Close"])}


# ── Data fetching ──────────────────────────────────────────────────────────────

def fetch_stooq(stooq_sym: str) -> pd.DataFrame | None:
    url = f"https://stooq.com/q/d/l/?s={stooq_sym}&i=d"
    print(f"  Trying Stooq: {url}")
    try:
        r = requests.get(url, timeout=15,
                         headers={"User-Agent": "Mozilla/5.0 (research)"})
        if r.status_code != 200:
            print(f"  Stooq HTTP {r.status_code}")
            return None
        if "No data" in r.text or len(r.text.strip()) < 100:
            print(f"  Stooq: no data returned")
            return None
        df = pd.read_csv(io.StringIO(r.text))
        df.columns = [c.strip() for c in df.columns]
        # Stooq columns: Date, Open, High, Low, Close, Volume
        for col in ["Date", "Open", "High", "Low", "Close", "Volume"]:
            if col not in df.columns:
                col_map = {c.lower(): c for c in df.columns}
                if col.lower() in col_map:
                    df = df.rename(columns={col_map[col.lower()]: col})
        df["Date"] = pd.to_datetime(df["Date"])
        df = df.set_index("Date").sort_index()
        df["Volume"] = df["Volume"].fillna(0)
        df = df.dropna(subset=["Close"])
        if len(df) < 50:
            print(f"  Stooq: too few bars ({len(df)})")
            return None
        print(f"  Stooq OK: {len(df)} bars ({df.index[0].date()} to {df.index[-1].date()})")
        return df
    except Exception as e:
        print(f"  Stooq error: {e}")
        return None


def fetch_yfinance(ticker: str) -> pd.DataFrame | None:
    try:
        import yfinance as yf
        print(f"  Trying yfinance: {ticker}")
        df = yf.download(ticker, start="1990-01-01", end="2015-01-01",
                         auto_adjust=True, progress=False)
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [c[0] for c in df.columns]
        if df.index.tz is not None:
            df.index = df.index.tz_convert(None)
        df.index = pd.to_datetime(df.index)
        df["Volume"] = df.get("Volume", pd.Series(0, index=df.index)).fillna(0)
        df = df.dropna(subset=["Close"])
        if len(df) < 50:
            print(f"  yfinance: too few bars ({len(df)})")
            return None
        print(f"  yfinance OK: {len(df)} bars ({df.index[0].date()} to {df.index[-1].date()})")
        return df
    except Exception as e:
        print(f"  yfinance error: {e}")
        return None


def load_or_download(ticker: str, stooq_sym: str) -> tuple[pd.DataFrame | None, str]:
    cache = DATA_DIR / f"{ticker}.csv"
    if cache.exists():
        print(f"  Loaded from cache: {cache}")
        df = pd.read_csv(cache, index_col=0, parse_dates=True)
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [c[0] for c in df.columns]
        if df.index.tz is not None:
            df.index = df.index.tz_convert(None)
        df.index = pd.to_datetime(df.index)
        df["Volume"] = df["Volume"].fillna(0)
        return df.dropna(subset=["Close"]).sort_index(), "cache"

    df = fetch_stooq(stooq_sym)
    src = "stooq"
    if df is None:
        df = fetch_yfinance(ticker)
        src = "yfinance"
    if df is None:
        return None, "unavailable"

    # Save to cache
    df.to_csv(cache)
    print(f"  Saved to {cache}")
    return df, src


# ── Exit simulation (trailing stop) ───────────────────────────────────────────

HOLD_TRAIL_PCT = 0.20   # 20% trailing stop (matches backtester default)

def simulate_hold_exit(df: pd.DataFrame, entry_date: pd.Timestamp,
                       entry_price: float, collapse_date: pd.Timestamp) -> dict:
    """Simulate trailing-stop exit from entry_date forward, stopping at collapse_date."""
    future = df[df.index > entry_date].copy()
    if future.empty:
        return {"exit_type": "no_data", "exit_date": None, "exit_price": None, "pnl_pct": None}

    high_water = entry_price
    stop_price = entry_price * (1 - HOLD_TRAIL_PCT)

    for dt, row in future.iterrows():
        close = float(row["Close"])

        # Update trailing stop
        if close > high_water:
            high_water = close
            stop_price = high_water * (1 - HOLD_TRAIL_PCT)

        # Check stop hit (use Low intraday approximation)
        intraday_low = float(row["Low"])
        if intraday_low <= stop_price:
            exit_price = stop_price  # approximate fill
            pnl = (exit_price - entry_price) / entry_price * 100
            return {
                "exit_type": "trailing_stop",
                "exit_date": dt,
                "exit_price": round(exit_price, 2),
                "pnl_pct": round(pnl, 1),
                "high_water": round(high_water, 2),
                "max_gain_pct": round((high_water - entry_price) / entry_price * 100, 1),
            }

        # Company collapsed (delisting / forced to zero)
        if dt >= collapse_date:
            pnl = (close - entry_price) / entry_price * 100
            return {
                "exit_type": "held_to_collapse",
                "exit_date": dt,
                "exit_price": round(close, 2),
                "pnl_pct": round(pnl, 1),
                "high_water": round(high_water, 2),
                "max_gain_pct": round((high_water - entry_price) / entry_price * 100, 1),
            }

    # Ran out of data
    last = float(future.iloc[-1]["Close"])
    pnl = (last - entry_price) / entry_price * 100
    return {
        "exit_type": "data_ended",
        "exit_date": future.index[-1],
        "exit_price": round(last, 2),
        "pnl_pct": round(pnl, 1),
        "high_water": round(high_water, 2),
        "max_gain_pct": round((high_water - entry_price) / entry_price * 100, 1),
    }


# ── Score at peak and 6 months before collapse ────────────────────────────────

def score_at_dates(df_ind: pd.DataFrame, dates: list[pd.Timestamp], label: str) -> str:
    lines = []
    for d in dates:
        avail = df_ind.index[df_ind.index <= d]
        if avail.empty:
            lines.append(f"    {label} {d.date()}: no data")
            continue
        as_of = avail[-1]
        sig = is_hold_candidate(df_ind, as_of)
        if sig:
            lines.append(
                f"    {as_of.date()}: SIGNAL {sig['pattern']} score={sig['score']:.1f} "
                f"ADX={sig['adx']:.1f} RSI={sig['rsi']:.1f} VolR={sig['vol_ratio']:.2f} "
                f"vs52H={sig['pct52wh']:.1f}% vsATH={sig['pct_ath']:.1f}%"
            )
        else:
            row = df_ind[df_ind.index <= as_of].iloc[-1]
            adx = row.get("ADX", float("nan"))
            rsi = row.get("RSI", float("nan"))
            pct52wh = row.get("Pct52wH", float("nan"))
            lines.append(
                f"    {as_of.date()}: no signal  ADX={adx:.1f} RSI={rsi:.1f} "
                f"vs52H={pct52wh:.1f}%"
            )
    return "\n".join(lines)


# ── Main analysis ──────────────────────────────────────────────────────────────

def analyze(ticker: str, stooq_sym: str, collapse_str: str,
            peak_str: str, description: str) -> dict:
    collapse_date = pd.Timestamp(collapse_str)
    peak_date     = pd.Timestamp(peak_str)
    scan_start    = collapse_date - pd.DateOffset(years=2)

    print(f"\n{'='*70}")
    print(f"  {ticker}  |  {description}")
    print(f"  Peak: {peak_date.date()}  |  Collapse: {collapse_date.date()}")
    print(f"  Scanning HOLD signals from {scan_start.date()} to {collapse_date.date()}")

    df, source = load_or_download(ticker, stooq_sym)

    result = {
        "ticker": ticker,
        "description": description,
        "peak_date": peak_str,
        "collapse_date": collapse_str,
        "source": source,
        "data_available": df is not None,
        "signals_found": [],
        "score_at_peak": None,
        "score_6m_before": None,
        "recommendation": "",
    }

    if df is None:
        print(f"  NO DATA AVAILABLE")
        result["recommendation"] = "No data — cannot evaluate"
        return result

    print(f"  Data: {len(df)} bars via {source}")
    df_ind = _compute_indicators(df)

    # ── Scan for HOLD signals in the 2 years before collapse ──────────────────
    scan_df = df_ind[(df_ind.index >= scan_start) & (df_ind.index <= collapse_date)]
    # Check every 5 trading days to keep output manageable
    check_dates = scan_df.index[::5]
    signals_found = []

    for as_of in check_dates:
        sig = is_hold_candidate(df_ind, as_of)
        if sig:
            entry_price = float(df_ind.loc[as_of, "Close"])
            exit_info = simulate_hold_exit(df_ind, as_of, entry_price, collapse_date)
            signals_found.append({
                "date": as_of,
                "signal": sig,
                "entry_price": entry_price,
                "exit": exit_info,
            })

    result["signals_found"] = signals_found
    print(f"  HOLD signals in 2y before collapse: {len(signals_found)}")
    for s in signals_found:
        ei = s["exit"]
        print(f"    Signal {s['date'].date()} @ ${s['entry_price']:.2f} "
              f"[{s['signal']['pattern']}  score={s['signal']['score']:.1f}]  "
              f"→ exit {ei.get('exit_type','?')} {str(ei.get('exit_date',''))[0:10]} "
              f"@ ${ei.get('exit_price','?')}  PnL={ei.get('pnl_pct','?')}%")

    # ── Score at peak and 6 months before collapse ────────────────────────────
    six_mo_before = collapse_date - pd.DateOffset(months=6)
    spot_dates = [peak_date, six_mo_before]
    spot_labels = [f"Peak({peak_str})", f"6mo-before({six_mo_before.date()})"]

    print(f"\n  Score snapshots:")
    for d, label in zip(spot_dates, spot_labels):
        avail = df_ind.index[df_ind.index <= d]
        if avail.empty:
            print(f"    {label}: no data")
            continue
        as_of = avail[-1]
        sig = is_hold_candidate(df_ind, as_of)
        row = df_ind.loc[as_of]
        if sig:
            snap = (f"SIGNAL {sig['pattern']} score={sig['score']:.1f} "
                    f"ADX={sig['adx']:.1f} RSI={sig['rsi']:.1f} VolR={sig['vol_ratio']:.2f}")
            result[f"score_at_{label.split('(')[0].lower().replace(' ','_')}"] = sig
        else:
            snap = (f"no signal  ADX={row.get('ADX', float('nan')):.1f} "
                    f"RSI={row.get('RSI', float('nan')):.1f} "
                    f"vs52H={row.get('Pct52wH', float('nan')):.1f}%")
        print(f"    {label}: {snap}")

    return result


# ── Report writer ──────────────────────────────────────────────────────────────

def write_report(results: list[dict]) -> None:
    lines = []
    lines.append("=" * 72)
    lines.append("SURVIVORSHIP BIAS TEST — BattureBot Structural Filter")
    lines.append(f"Generated: {date.today()}")
    lines.append("=" * 72)
    lines.append("")
    lines.append("OBJECTIVE")
    lines.append("-" * 40)
    lines.append("Test whether the HOLD layer's ATH_BREAKOUT / BASE_SLEEPER filter")
    lines.append("would have entered positions in famous S&P 500 failures, and whether")
    lines.append("the 20% trailing stop would have saved the position before collapse.")
    lines.append("")
    lines.append("HOLD ENTRY REQUIREMENTS (from hold_classifier.py)")
    lines.append("-" * 40)
    lines.append("  Hard gates: ADX 25-50, +DI > -DI by ≥12 pts, within 4% of 52wH,")
    lines.append("              RSI 50-85")
    lines.append("  ATH_BREAKOUT: price within 2% of ATH, RSI ≥60, VolRatio ≥1.8")
    lines.append("  BASE_SLEEPER: >10% below ATH, base ≥400 days, reclaiming 52wH,")
    lines.append("                VolRatio ≥2.0, RSI ≥52")
    lines.append("")
    lines.append("EXIT MECHANISM")
    lines.append("-" * 40)
    lines.append("  20% trailing stop from high-water mark (HOLD_TRAIL_PCT = 0.20)")
    lines.append("  Entry triggers → stop initialized at entry price × 0.80")
    lines.append("  If a company's intraday Low ≤ stop price, exit is simulated")
    lines.append("")

    data_found  = [r for r in results if r["data_available"]]
    no_data     = [r for r in results if not r["data_available"]]
    any_signal  = [r for r in data_found if r["signals_found"]]
    no_signal   = [r for r in data_found if not r["signals_found"]]

    lines.append(f"SUMMARY  ({len(results)} tickers tested)")
    lines.append("-" * 40)
    lines.append(f"  Data available : {len(data_found)} tickers")
    lines.append(f"  No data        : {len(no_data)} tickers ({', '.join(r['ticker'] for r in no_data)})")
    lines.append(f"  HOLD signals   : {len(any_signal)} tickers triggered at least one signal")
    lines.append(f"  Clean (no signal): {len(no_signal)} tickers — filter BLOCKED entry")
    lines.append("")

    # Per-ticker detail
    for r in results:
        lines.append("─" * 72)
        lines.append(f"  {r['ticker']}  —  {r['description']}")
        lines.append(f"  Peak: {r['peak_date']}  |  Collapse: {r['collapse_date']}")
        if not r["data_available"]:
            lines.append(f"  DATA: UNAVAILABLE (tried Stooq + yfinance)")
            lines.append(f"  VERDICT: Cannot evaluate — no historical OHLCV data found.")
            lines.append("")
            continue

        lines.append(f"  Data source: {r['source']}")
        sigs = r["signals_found"]
        if not sigs:
            lines.append(f"  HOLD SIGNALS in 2y before collapse: NONE")
            lines.append(f"  VERDICT: Filter PROTECTED capital — no entry would have been made.")
        else:
            lines.append(f"  HOLD SIGNALS in 2y before collapse: {len(sigs)}")
            for s in sigs:
                ei = s["exit"]
                entry_dt  = s["date"].date()
                pattern   = s["signal"]["pattern"]
                score     = s["signal"]["score"]
                entry_px  = s["entry_price"]
                exit_type = ei.get("exit_type", "?")
                exit_dt   = str(ei.get("exit_date", ""))[:10]
                exit_px   = ei.get("exit_price", "?")
                pnl       = ei.get("pnl_pct", "?")
                max_gain  = ei.get("max_gain_pct", "?")
                lines.append(
                    f"    Entry {entry_dt} @ ${entry_px:.2f}  [{pattern} score={score:.1f}]"
                )
                lines.append(
                    f"      Exit : {exit_type} on {exit_dt} @ ${exit_px}  "
                    f"PnL={pnl}%  MaxGain={max_gain}%"
                )
                if exit_type == "trailing_stop":
                    lines.append(f"      → Trailing stop triggered BEFORE collapse: position SAVED")
                elif exit_type == "held_to_collapse":
                    lines.append(f"      → Position held into collapse: LOSS")
                    lines.append(f"        *** FILTER VULNERABILITY: entry triggered, stop did not save ***")
                else:
                    lines.append(f"      → Data ended (ambiguous)")

            verdicts = [s["exit"]["exit_type"] for s in sigs]
            if all(v == "trailing_stop" for v in verdicts):
                lines.append(f"  VERDICT: Filter entered but trailing stop EXITED before collapse.")
                lines.append(f"           Survivorship bias partially mitigated by stop mechanism.")
            elif any(v == "held_to_collapse" for v in verdicts):
                lines.append(f"  VERDICT: *** RISK — at least one entry held into collapse. ***")
                lines.append(f"           Consider adding fundamental / short-interest gates.")
        lines.append("")

    # Overall recommendations
    lines.append("=" * 72)
    lines.append("FINDINGS & RECOMMENDATIONS")
    lines.append("=" * 72)
    lines.append("")

    stops_saved = []
    held_to_collapse = []
    blocked = []
    no_data_list = []

    for r in results:
        if not r["data_available"]:
            no_data_list.append(r["ticker"])
        elif not r["signals_found"]:
            blocked.append(r["ticker"])
        else:
            for s in r["signals_found"]:
                if s["exit"]["exit_type"] == "trailing_stop":
                    if r["ticker"] not in stops_saved:
                        stops_saved.append(r["ticker"])
                elif s["exit"]["exit_type"] == "held_to_collapse":
                    if r["ticker"] not in held_to_collapse:
                        held_to_collapse.append(r["ticker"])

    lines.append(f"1. Filter BLOCKED entry (no HOLD signal in 2y before collapse):")
    lines.append(f"   {', '.join(blocked) if blocked else 'none'}")
    lines.append("")
    lines.append(f"2. Filter ENTERED but trailing stop SAVED position before collapse:")
    lines.append(f"   {', '.join(stops_saved) if stops_saved else 'none'}")
    lines.append("")
    lines.append(f"3. Filter ENTERED and position HELD into collapse (vulnerability):")
    lines.append(f"   {', '.join(held_to_collapse) if held_to_collapse else 'none'}")
    lines.append("")
    lines.append(f"4. No data available to evaluate:")
    lines.append(f"   {', '.join(no_data_list) if no_data_list else 'none'}")
    lines.append("")

    if held_to_collapse:
        lines.append("RECOMMENDED FILTER CHANGES")
        lines.append("-" * 40)
        lines.append("  The following tickers entered AND held into collapse, suggesting")
        lines.append("  the structural filter alone is insufficient as a sole defense:")
        lines.append(f"  {', '.join(held_to_collapse)}")
        lines.append("")
        lines.append("  Option A: Add short-interest gate")
        lines.append("    Reject entry if short interest > 15% of float")
        lines.append("    (Enron/WorldCom had massive short interest months before collapse)")
        lines.append("")
        lines.append("  Option B: Add debt-to-equity ratio check")
        lines.append("    Reject entry if D/E > 3.0 for financial sector stocks")
        lines.append("    (Lehman/Bear Stearns were 30:1+ levered)")
        lines.append("")
        lines.append("  Option C: Tighten ATH_BREAKOUT VolRatio to 2.5+")
        lines.append("    High D/E companies often show manufactured volume; raising the")
        lines.append("    volume bar rejects manipulated or institutional-driven breakouts.")
        lines.append("")
        lines.append("  Option D: Keep filter as-is, rely on 20% trailing stop")
        lines.append("    If a 20% trailing stop catches 80%+ of peak-to-trough move,")
        lines.append("    the loss is acceptable. Structural filters are not fraud detectors.")
    else:
        lines.append("CONCLUSION")
        lines.append("-" * 40)
        lines.append("  All tickers with available data were either BLOCKED by the filter")
        lines.append("  OR the trailing stop EXIT saved the position before collapse.")
        lines.append("  The structural filter appears robust against these historical failures.")
        lines.append("")
        lines.append("  NOTE: Survivorship bias in the backtest remains a concern even if the")
        lines.append("  filter avoids catastrophic losses, because missing the delisted tickers")
        lines.append("  from the backtest universe still overestimates the average stock quality")
        lines.append("  available at the time. Consider adding 5-10 known delisted tickers to")
        lines.append("  the backtester data directory to test portfolio-level impact.")

    lines.append("")
    lines.append("=" * 72)

    report = "\n".join(lines)
    OUT_FILE.write_text(report, encoding="utf-8")
    print(f"\n{'='*60}")
    print(f"Report written to: {OUT_FILE}")
    print(f"{'='*60}")
    return report


# ── Entry point ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("BattureBot — Survivorship Bias Check")
    print("=" * 60)
    print(f"Data dir : {DATA_DIR}")
    print(f"Output   : {OUT_FILE}")

    results = []
    for ticker, stooq_sym, collapse_str, peak_str, description in TARGETS:
        r = analyze(ticker, stooq_sym, collapse_str, peak_str, description)
        results.append(r)

    write_report(results)
