"""
execution_score.py
Measures management execution credibility via SEC EDGAR 8-K filings.

For each ticker, pulls 8-K dates from EDGAR, measures stock-vs-SPY excess
return over the 90 days following each filing, and computes a recency-weighted
ratio of outperformance events. Poor execution raises the entry threshold.
"""

import json
import time
import logging
import requests
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd
import yfinance as yf

log = logging.getLogger(__name__)

_DIR       = Path(__file__).parent
CACHE_PATH = _DIR / "execution_scores.json"
HEADERS    = {"User-Agent": "swing-backtest-research kewjr10@gmail.com"}
_GAP       = 0.3   # seconds between SEC EDGAR requests

KNOWN_CIKS: Dict[str, str] = {
    "AAPL":  "0000320193",
    "MSFT":  "0000789019",
    "GOOGL": "0001652044",
    "GOOG":  "0001652044",
    "META":  "0001326801",
    "AMZN":  "0001018724",
    "NVDA":  "0001045810",
    "TSLA":  "0001318605",
    "NFLX":  "0001065280",
}

# {ticker: {str(year): float score 0-1}}
_cache: Dict[str, Dict[str, float]] = {}

# Tracks trades blocked per ticker this run
blocks: Dict[str, int] = {}


def load():
    global _cache
    if CACHE_PATH.exists():
        _cache = json.loads(CACHE_PATH.read_text("utf-8"))


def _save():
    CACHE_PATH.write_text(json.dumps(_cache, indent=2), "utf-8")


def _lookup_cik(ticker: str) -> Optional[str]:
    t = ticker.upper()
    if t in KNOWN_CIKS:
        return KNOWN_CIKS[t]
    try:
        r = requests.get(
            "https://www.sec.gov/cgi-bin/browse-edgar",
            params={"action": "getcompany", "CIK": t, "type": "10-K",
                    "owner": "include", "count": 1},
            headers=HEADERS, timeout=15,
        )
        import re
        m = re.search(r"CIK=0*(\d+)", r.url)
        return m.group(1).zfill(10) if m else None
    except Exception:
        return None


def _fetch_8k_dates(cik: str) -> List[str]:
    """Return all available 8-K filing dates (ISO) for the given CIK."""
    dates: List[str] = []
    try:
        r = requests.get(
            f"https://data.sec.gov/submissions/CIK{cik}.json",
            headers=HEADERS, timeout=20,
        )
        r.raise_for_status()
        data   = r.json()
        recent = data.get("filings", {}).get("recent", {})
        for form, fdate in zip(recent.get("form", []), recent.get("filingDate", [])):
            if form in ("8-K", "8-K/A"):
                dates.append(fdate)
        # Walk older filing archive pages
        for file_ref in data.get("filings", {}).get("files", []):
            name = file_ref.get("name", "")
            if not name:
                continue
            time.sleep(_GAP)
            try:
                r2 = requests.get(
                    f"https://data.sec.gov/submissions/{name}",
                    headers=HEADERS, timeout=15,
                )
                r2.raise_for_status()
                old = r2.json()
                for form, fdate in zip(old.get("form", []), old.get("filingDate", [])):
                    if form in ("8-K", "8-K/A"):
                        dates.append(fdate)
            except Exception:
                pass
    except Exception as e:
        log.warning(f"8-K fetch failed CIK {cik}: {e}")
    return sorted(set(dates))


def _compute_ticker_scores(ticker: str, cik: str) -> Dict[str, float]:
    """
    Batch-download price history once, then compute yearly execution scores.
    Returns {str(year): score} for all years with sufficient data.
    """
    today   = date.today()
    all_dates = _fetch_8k_dates(cik)
    # Only keep filings where the 90-day outcome window has closed
    usable  = [d for d in all_dates
               if date.fromisoformat(d) + timedelta(days=90) <= today]
    if not usable:
        log.info(f"  {ticker}: no usable 8-K dates (need 90-day window closed)")
        return {}

    earliest = min(usable)
    log.info(f"  {ticker}: {len(usable)} usable 8-Ks, earliest {earliest}")
    try:
        raw = yf.download(
            [ticker, "SPY"],
            start=earliest,
            end=(today + timedelta(days=5)).isoformat(),
            auto_adjust=True, progress=False,
        )
        closes = raw["Close"]
        if isinstance(closes, pd.Series):
            # Single-ticker edge case — shouldn't happen with list input
            return {}
        if ticker not in closes.columns or "SPY" not in closes.columns:
            log.warning(f"  {ticker}: price data missing columns")
            return {}
    except Exception as e:
        log.warning(f"  {ticker}: yfinance download failed: {e}")
        return {}

    outcomes: Dict[int, List[Tuple[float, float]]] = {}  # year -> [(excess, weight)]

    for fdate_str in usable:
        fdate    = date.fromisoformat(fdate_str)
        end_90   = fdate + timedelta(days=90)
        ts_start = pd.Timestamp(fdate)
        ts_end   = pd.Timestamp(end_90)
        try:
            t_col = closes[ticker].dropna()
            s_col = closes["SPY"].dropna()
            t0 = float(t_col.loc[t_col.index >= ts_start].iloc[0])
            t1 = float(t_col.loc[t_col.index <= ts_end].iloc[-1])
            s0 = float(s_col.loc[s_col.index >= ts_start].iloc[0])
            s1 = float(s_col.loc[s_col.index <= ts_end].iloc[-1])
            excess = (t1 / t0 - 1.0) - (s1 / s0 - 1.0)
            age_d  = (today - fdate).days
            rec_w  = max(0.1, 1.0 - age_d / (3 * 365))
            outcomes.setdefault(fdate.year, []).append((excess, rec_w))
        except (IndexError, ZeroDivisionError, KeyError):
            continue

    scores: Dict[str, float] = {}
    for yr, vals in outcomes.items():
        total_w = sum(w for _, w in vals)
        pos_w   = sum(w for exc, w in vals if exc > 0.05)
        if total_w > 0:
            scores[str(yr)] = round(pos_w / total_w, 4)
    return scores


def refresh(tickers: List[str]):
    """Compute and cache execution scores for given tickers (skips SPY)."""
    load()
    for ticker in tickers:
        if ticker == "SPY":
            continue
        cik = _lookup_cik(ticker)
        if not cik:
            log.warning(f"Execution score: no CIK for {ticker}")
            continue
        log.info(f"Execution score: computing {ticker} (CIK {cik})…")
        new_scores = _compute_ticker_scores(ticker, cik)
        if new_scores:
            _cache.setdefault(ticker, {}).update(new_scores)
            _save()
            log.info(f"  {ticker}: saved {len(new_scores)} year-scores "
                     f"({min(new_scores)}-{max(new_scores)})")
        else:
            log.info(f"  {ticker}: no scores computed")


def get_score(ticker: str, as_of: date) -> float:
    """Rolling 3-year execution score for ticker as of a given date. 0.5 = neutral."""
    if ticker == "SPY":
        return 0.5
    yr_scores = _cache.get(ticker, {})
    vals = [yr_scores[str(yr)] for yr in range(as_of.year - 3, as_of.year + 1)
            if str(yr) in yr_scores]
    return sum(vals) / len(vals) if vals else 0.5


def execution_threshold_bump(ticker: str, as_of: Optional[date] = None) -> float:
    """Returns threshold bump based on execution credibility."""
    if as_of is None:
        as_of = date.today()
    score = get_score(ticker, as_of)
    if score >= 0.6:
        return 0.0
    elif score >= 0.4:
        return 0.3
    else:
        return 0.75


def summary(as_of: Optional[date] = None) -> str:
    if as_of is None:
        as_of = date.today()
    lines = ["=== Execution Scores ==="]
    if not _cache:
        lines.append("  (no data — run refresh() first)")
        return "\n".join(lines)
    for ticker in sorted(_cache):
        sc   = get_score(ticker, as_of)
        bump = execution_threshold_bump(ticker, as_of)
        yr_range = f"{min(_cache[ticker])}-{max(_cache[ticker])}" if _cache[ticker] else "n/a"
        lines.append(f"  {ticker:<6}  score={sc:.3f}  bump=+{bump:.2f}  years={yr_range}")
    if blocks:
        lines.append("Trades blocked this run by execution filter:")
        for tk, n in sorted(blocks.items()):
            lines.append(f"    {tk}: {n}")
    return "\n".join(lines)


# Auto-load on import
load()
