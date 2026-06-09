"""
pre_earnings_scanner.py — Pre-earnings watchlist surfacing signals for BattureBot.

Three independent detectors that *flag* a ticker as worth scoring before its
earnings print.  These are DETECTION signals only — they never trigger trades
and they never add to watchlist.json.  Output lands in agent_night_queue.md as
PENDING_REVIEW so the coordinator can decide whether to promote.

Detectors
---------
    detect_iv_spike(symbol)              -> dict
        Near-term IV vs a 52-week IV ceiling proxy (RV30 * 2.5).

    detect_analyst_cluster(symbol)       -> dict
        Cluster of analyst PT raises in the last 7 days, scraped from
        free news headlines.

    detect_sentiment_divergence(symbol)  -> dict
        Bearish/quiet Reddit sentiment despite strong YTD performance —
        the "everyone-hates-this-but-it-keeps-ripping" setup.

    scan_pre_earnings_signals(symbol)    -> dict
        Combined entry point.  Returns sub-results + any_flag + recommendation.

Hard rules (inherited from CLAUDE.md):
    - NEVER modify config.py or live order paths
    - NEVER place, cancel, or modify orders
    - NEVER add tickers to watchlist.json directly
    - All network calls are wrapped in try/except with graceful fallback so
      the overnight agent never crashes if a data source is down.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


# ── constants ────────────────────────────────────────────────────────────────

_IV_SPIKE_MULTIPLIER       = 1.50   # current IV must exceed 52w high * 1.50
_RV_TO_IV_CEILING_FACTOR   = 2.50   # 52-week IV-high proxy = RV30 * 2.50
_RV_LOOKBACK_DAYS          = 30
_OPTION_MIN_DTE            = 3      # skip 0–2 DTE chains (typically illiquid IV)
_OPTION_MAX_DTE            = 45     # search expiries up to ~6w out
_ATM_STRIKE_COUNT          = 5      # average IV across this many ATM strikes
_IV_NOISE_FLOOR            = 0.10   # ignore quoted IVs at/below this (yf stub data)
_IV_EXPIRY_RETRY_LIMIT     = 3      # walk forward up to N expiries to find liquid IV

_ANALYST_LOOKBACK_DAYS     = 7
_ANALYST_MIN_CLUSTER       = 2      # >=2 raises in window triggers flag
_ANALYST_PT_RAISE_PCT      = 30.0   # any single PT raise >=30% triggers flag

_SENTIMENT_YTD_THRESHOLD   = 0.75   # >+75% YTD = "strong perf"
_SENTIMENT_LOW_WMC         = 3.0    # weighted_mention_count < 3 = quiet
_SENTIMENT_NEGATIVE_UPVOTE = 0.55   # avg_upvote_ratio < 0.55 = bearish

_HTTP_TIMEOUT              = 12


# ── shared helpers ───────────────────────────────────────────────────────────

def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _safe_yf_ticker(symbol: str):
    """Return a yfinance.Ticker or None if yfinance is missing."""
    try:
        import yfinance as yf
        return yf.Ticker(symbol)
    except Exception as exc:
        logger.debug(f"pre_earnings: yfinance unavailable: {exc}")
        return None


# ── 1. IV spike detector ─────────────────────────────────────────────────────

def _extract_close_series(hist):
    """Return the Close column as a 1-D Series, handling MultiIndex columns.

    Modern yfinance returns a MultiIndex even for single-ticker downloads
    (e.g. ('Close', 'AAPL')).  This helper flattens that transparently.
    """
    if hist is None or hist.empty:
        return None
    try:
        import pandas as pd
        cols = hist.columns
        if isinstance(cols, pd.MultiIndex):
            # Try level 0 == 'Close'
            if "Close" in cols.get_level_values(0):
                sub = hist.xs("Close", axis=1, level=0)
                # If still a DataFrame (multiple tickers), take first col
                if hasattr(sub, "columns"):
                    return sub.iloc[:, 0].dropna()
                return sub.dropna()
            return None
        if "Close" in cols:
            return hist["Close"].dropna()
    except Exception:
        return None
    return None


def _realized_vol_30d_annualized(symbol: str) -> Optional[float]:
    """Annualized close-to-close volatility from the last 30 trading days.

    Returns a decimal (e.g. 0.42 = 42% annualized) or None on failure.
    """
    try:
        import yfinance as yf
        import math

        # Pull ~50 calendar days to be sure we get >=30 trading days.
        end   = _now_utc()
        start = end - timedelta(days=60)
        hist = yf.download(
            symbol,
            start=start.date().isoformat(),
            end=end.date().isoformat(),
            progress=False,
            auto_adjust=True,
            threads=False,
        )
        closes = _extract_close_series(hist)
        if closes is None or len(closes) < 10:
            return None
        closes = closes.tail(_RV_LOOKBACK_DAYS + 1)
        if len(closes) < 10:
            return None
        # daily log returns
        log_returns = (closes / closes.shift(1)).apply(lambda x: math.log(x) if x and x > 0 else 0).dropna()
        if log_returns.empty:
            return None
        std = float(log_returns.std())
        # annualize (252 trading days)
        return std * (252 ** 0.5)
    except Exception as exc:
        logger.debug(f"pre_earnings: realized vol failed for {symbol}: {exc}")
        return None


def _candidate_expiries(expirations: Tuple[str, ...]) -> List[str]:
    """Return ordered list of expiries within [MIN_DTE, MAX_DTE] days from now."""
    out: List[str] = []
    if not expirations:
        return out
    today = _now_utc().date()
    for exp in expirations:
        try:
            exp_date = datetime.strptime(exp, "%Y-%m-%d").date()
        except ValueError:
            continue
        dte = (exp_date - today).days
        if _OPTION_MIN_DTE <= dte <= _OPTION_MAX_DTE:
            out.append(exp)
    # Fall back to absolute-nearest expiry only if nothing matched the window.
    if not out and expirations:
        out.append(expirations[0])
    return out


def _atm_iv_from_chain(ticker, expiry: str, spot: float) -> Optional[float]:
    """Median IV of the ATM_STRIKE_COUNT strikes nearest spot, calls and puts.

    Filters out yfinance's IV-noise-floor stub values (~1e-5 and 0).
    Returns a decimal IV (e.g. 0.65) or None if nothing usable.
    """
    try:
        chain = ticker.option_chain(expiry)
    except Exception as exc:
        logger.debug(f"pre_earnings: option_chain({expiry}) failed: {exc}")
        return None

    ivs: List[float] = []
    for side in (chain.calls, chain.puts):
        if side is None or side.empty or "impliedVolatility" not in side.columns:
            continue
        # positional argsort (numpy) — robust to a non-RangeIndex options frame
        _near = (side["strike"] - spot).abs().to_numpy().argsort()[:_ATM_STRIKE_COUNT]
        side_sorted = side.iloc[_near]
        for iv in side_sorted["impliedVolatility"].tolist():
            try:
                iv_f = float(iv)
            except (TypeError, ValueError):
                continue
            if iv_f > _IV_NOISE_FLOOR:
                ivs.append(iv_f)

    if not ivs:
        return None
    ivs.sort()
    mid = len(ivs) // 2
    return ivs[mid] if len(ivs) % 2 == 1 else (ivs[mid - 1] + ivs[mid]) / 2.0


def detect_iv_spike(symbol: str) -> Dict[str, Any]:
    """Flag when near-term IV breaches the 52-week IV ceiling proxy.

    52-week IV ceiling proxy = RV30 (annualized) * 2.50.
    Flag fires when current ATM IV > proxy * 1.50 (i.e. >50% breach).

    Returns
    -------
    dict with keys: flag, iv_current, iv_52w_high, breach_pct, note
    """
    symbol = (symbol or "").upper().strip()
    base = {
        "flag":        False,
        "iv_current":  0.0,
        "iv_52w_high": 0.0,
        "breach_pct":  0.0,
        "note":        "",
    }
    if not symbol:
        base["note"] = "empty symbol"
        return base

    ticker = _safe_yf_ticker(symbol)
    if ticker is None:
        base["note"] = "options data unavailable"
        return base

    # Spot price for ATM detection
    try:
        spot = float(getattr(ticker, "fast_info", {}).last_price)
    except Exception:
        try:
            hist = ticker.history(period="2d", auto_adjust=False)
            spot = float(hist["Close"].iloc[-1])
        except Exception as exc:
            logger.debug(f"pre_earnings: spot price unavailable for {symbol}: {exc}")
            base["note"] = "options data unavailable"
            return base

    try:
        expirations = ticker.options
    except Exception as exc:
        logger.debug(f"pre_earnings: expirations unavailable for {symbol}: {exc}")
        base["note"] = "options data unavailable"
        return base

    candidates = _candidate_expiries(expirations) if expirations else []
    if not candidates:
        base["note"] = "options data unavailable"
        return base

    iv_current: Optional[float] = None
    expiry_used: Optional[str] = None
    for cand in candidates[:_IV_EXPIRY_RETRY_LIMIT]:
        iv_current = _atm_iv_from_chain(ticker, cand, spot)
        if iv_current is not None:
            expiry_used = cand
            break

    if iv_current is None:
        base["note"] = "options data unavailable"
        return base

    rv30 = _realized_vol_30d_annualized(symbol)
    if rv30 is None or rv30 <= 0:
        base["iv_current"] = round(iv_current, 4)
        base["note"]       = "realized vol unavailable; cannot compute breach"
        return base

    iv_ceiling = rv30 * _RV_TO_IV_CEILING_FACTOR
    breach_pct = (iv_current / iv_ceiling - 1.0) * 100.0 if iv_ceiling > 0 else 0.0
    flag = iv_current > iv_ceiling * _IV_SPIKE_MULTIPLIER

    return {
        "flag":        bool(flag),
        "iv_current":  round(iv_current, 4),
        "iv_52w_high": round(iv_ceiling, 4),
        "breach_pct":  round(breach_pct, 2),
        "note":        (
            f"expiry={expiry_used} rv30={rv30:.3f} "
            f"iv/proxy={iv_current/iv_ceiling:.2f}x"
        ),
    }


# ── 2. Analyst upgrade cluster detector ──────────────────────────────────────

# Headline keyword patterns that indicate an analyst PT raise / upgrade.
_ANALYST_RAISE_PATTERNS = [
    re.compile(r"\braise[sd]?\s+price\s+target", re.IGNORECASE),
    re.compile(r"\bhike[sd]?\s+price\s+target", re.IGNORECASE),
    re.compile(r"\bboost[sed]+\s+price\s+target", re.IGNORECASE),
    re.compile(r"\blift[sed]+\s+price\s+target", re.IGNORECASE),
    re.compile(r"\bprice\s+target\s+raised", re.IGNORECASE),
    re.compile(r"\bupgrad(?:e|ed|es)\b", re.IGNORECASE),
    re.compile(r"\bpt\s+(?:raised|hiked|lifted|to)\b", re.IGNORECASE),
]

# Extract numeric PT changes from a headline.  Captures the new and old PT.
# Matches patterns like "to $250 from $180" or "from $180 to $250".
_PT_TO_FROM_RE   = re.compile(
    r"to\s*\$?(\d+(?:\.\d+)?)\s*from\s*\$?(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_PT_FROM_TO_RE   = re.compile(
    r"from\s*\$?(\d+(?:\.\d+)?)\s*to\s*\$?(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)


def _headline_is_raise(text: str) -> bool:
    if not text:
        return False
    return any(p.search(text) for p in _ANALYST_RAISE_PATTERNS)


def _extract_pt_raise_pct(text: str) -> Optional[float]:
    """Return percentage change (new/old - 1)*100 if PT delta detectable."""
    if not text:
        return None
    for regex, new_idx, old_idx in (
        (_PT_TO_FROM_RE,   1, 2),
        (_PT_FROM_TO_RE,   2, 1),
    ):
        m = regex.search(text)
        if not m:
            continue
        try:
            new_pt = float(m.group(new_idx))
            old_pt = float(m.group(old_idx))
            if old_pt > 0 and new_pt > 0:
                return (new_pt / old_pt - 1.0) * 100.0
        except (TypeError, ValueError):
            continue
    return None


def _fetch_yf_news(symbol: str) -> List[Dict[str, Any]]:
    """Return normalized list of {title, url, pub_dt} from yfinance news.

    yfinance now wraps the payload under .news[i]['content'] with pubDate
    as ISO-8601.  This helper flattens whichever schema is present.
    """
    ticker = _safe_yf_ticker(symbol)
    if ticker is None:
        return []
    try:
        raw_news = ticker.news or []
    except Exception as exc:
        logger.debug(f"pre_earnings: yf news failed for {symbol}: {exc}")
        return []

    out: List[Dict[str, Any]] = []
    for item in raw_news:
        content = item.get("content") if isinstance(item, dict) else None
        title   = ""
        url     = ""
        pub_dt: Optional[datetime] = None

        if isinstance(content, dict):
            title = str(content.get("title", "") or "")
            url   = str(
                (content.get("canonicalUrl") or {}).get("url", "")
                or (content.get("clickThroughUrl") or {}).get("url", "")
                or ""
            )
            pub_raw = content.get("pubDate") or content.get("displayTime")
            if pub_raw:
                try:
                    pub_dt = datetime.fromisoformat(pub_raw.replace("Z", "+00:00"))
                except Exception:
                    pub_dt = None
        else:
            title = str(item.get("title", "") or "")
            url   = str(item.get("link", "") or "")
            ts    = item.get("providerPublishTime")
            if isinstance(ts, (int, float)):
                pub_dt = datetime.fromtimestamp(ts, tz=timezone.utc)

        out.append({"title": title, "url": url, "pub_dt": pub_dt})
    return out


def detect_analyst_cluster(symbol: str) -> Dict[str, Any]:
    """Flag clusters of analyst PT raises in the last ANALYST_LOOKBACK_DAYS.

    Uses yfinance.Ticker.news (free, no API key) as the headline source.
    Flag fires when upgrade_count >= 2 OR any single PT raise >= 30%.

    Returns
    -------
    dict with keys: flag, upgrade_count, max_pt_raise_pct, sources, note
    """
    symbol = (symbol or "").upper().strip()
    base = {
        "flag":              False,
        "upgrade_count":     0,
        "max_pt_raise_pct":  0.0,
        "sources":           [],
        "note":              "",
    }
    if not symbol:
        base["note"] = "empty symbol"
        return base

    news = _fetch_yf_news(symbol)
    if not news:
        base["note"] = "news data unavailable"
        return base

    cutoff = _now_utc() - timedelta(days=_ANALYST_LOOKBACK_DAYS)
    sources: List[str] = []
    max_pt_pct = 0.0
    upgrade_count = 0

    for item in news:
        pub_dt = item.get("pub_dt")
        if pub_dt is None or pub_dt < cutoff:
            continue
        title = item.get("title", "")
        if not _headline_is_raise(title):
            continue
        upgrade_count += 1
        url = item.get("url", "")
        if url:
            sources.append(url)
        pt_pct = _extract_pt_raise_pct(title)
        if pt_pct is not None and pt_pct > max_pt_pct:
            max_pt_pct = pt_pct

    flag = upgrade_count >= _ANALYST_MIN_CLUSTER or max_pt_pct >= _ANALYST_PT_RAISE_PCT

    return {
        "flag":              bool(flag),
        "upgrade_count":     upgrade_count,
        "max_pt_raise_pct":  round(max_pt_pct, 2),
        "sources":           sources[:10],
        "note":              f"window={_ANALYST_LOOKBACK_DAYS}d scanned={len(news)} headlines",
    }


# ── 3. Bearish-sentiment divergence detector ─────────────────────────────────

def _ytd_return(symbol: str) -> Optional[float]:
    """Return YTD price change (decimal) using yfinance, or None on failure."""
    try:
        import yfinance as yf
        year = _now_utc().year
        hist = yf.download(
            symbol,
            start=f"{year}-01-01",
            end=_now_utc().date().isoformat(),
            progress=False,
            auto_adjust=True,
            threads=False,
        )
        closes = _extract_close_series(hist)
        if closes is None or len(closes) < 2:
            return None
        first = float(closes.iloc[0])
        last  = float(closes.iloc[-1])
        if first <= 0:
            return None
        return last / first - 1.0
    except Exception as exc:
        logger.debug(f"pre_earnings: YTD return failed for {symbol}: {exc}")
        return None


def detect_sentiment_divergence(symbol: str) -> Dict[str, Any]:
    """Flag when Reddit is quiet/bearish but the stock is up >75% YTD.

    Returns
    -------
    dict with keys: flag, ytd_return, reddit_sentiment, note
    """
    symbol = (symbol or "").upper().strip()
    base = {
        "flag":             False,
        "ytd_return":       0.0,
        "reddit_sentiment": "unknown",
        "note":             "",
    }
    if not symbol:
        base["note"] = "empty symbol"
        return base

    # Reddit signal
    try:
        import reddit_scanner
        r = reddit_scanner.fetch_reddit_signals(symbol)
    except Exception as exc:
        logger.debug(f"pre_earnings: reddit_scanner failed for {symbol}: {exc}")
        r = None

    if not isinstance(r, dict):
        base["note"] = "reddit data unavailable"
        return base

    wmc          = float(r.get("weighted_mention_count", 0) or 0)
    upvote_ratio = float(r.get("avg_upvote_ratio", 0) or 0)

    if wmc == 0 and r.get("error"):
        sentiment_label = "no_data"
    elif wmc < _SENTIMENT_LOW_WMC and upvote_ratio < _SENTIMENT_NEGATIVE_UPVOTE:
        sentiment_label = "bearish_and_quiet"
    elif wmc < _SENTIMENT_LOW_WMC:
        sentiment_label = "quiet"
    elif upvote_ratio < _SENTIMENT_NEGATIVE_UPVOTE:
        sentiment_label = "bearish"
    else:
        sentiment_label = "neutral_or_bullish"

    ytd = _ytd_return(symbol)
    if ytd is None:
        base["reddit_sentiment"] = sentiment_label
        base["note"] = "ytd return unavailable"
        return base

    bearish_or_quiet = sentiment_label in ("bearish", "quiet", "bearish_and_quiet")
    flag = bearish_or_quiet and ytd > _SENTIMENT_YTD_THRESHOLD

    return {
        "flag":             bool(flag),
        "ytd_return":       round(ytd, 4),
        "reddit_sentiment": sentiment_label,
        "note":             (
            f"wmc={wmc:.1f} upvote_ratio={upvote_ratio:.2f} "
            f"ytd_thresh={_SENTIMENT_YTD_THRESHOLD:.0%}"
        ),
    }


# ── combined entry point ─────────────────────────────────────────────────────

def scan_pre_earnings_signals(symbol: str) -> Dict[str, Any]:
    """Run all three pre-earnings detectors and aggregate the result.

    Any single flag = True surfaces the symbol to the watchlist queue.
    Output is the source-of-truth that overnight_agent appends to
    agent_night_queue.md as PENDING_REVIEW.
    """
    symbol = (symbol or "").upper().strip()
    iv         = detect_iv_spike(symbol)
    analyst    = detect_analyst_cluster(symbol)
    sentiment  = detect_sentiment_divergence(symbol)

    any_flag = bool(iv.get("flag") or analyst.get("flag") or sentiment.get("flag"))

    return {
        "symbol":              symbol,
        "iv_spike":            iv,
        "analyst_cluster":     analyst,
        "sentiment_divergence": sentiment,
        "any_flag":            any_flag,
        "recommendation":      "SURFACE_TO_WATCHLIST" if any_flag else "NO_SIGNAL",
        "scanned_at":          _now_utc().isoformat(),
    }


# ── CLI ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    sym = sys.argv[1] if len(sys.argv) > 1 else "AAPL"
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    out = scan_pre_earnings_signals(sym)
    print(json.dumps(out, indent=2, default=str))
