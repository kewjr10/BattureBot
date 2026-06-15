"""
reddit_scanner.py — Public Reddit signal fetcher for BattureBot.

Fetches recent posts/comments mentioning a ticker symbol from the four
primary retail-sentiment subreddits (r/wallstreetbets, r/stocks,
r/investing, r/options) using Reddit's public JSON API.  No authentication
or PRAW is required; the endpoint is openly accessible.

Public surface
--------------
    fetch_reddit_signals(symbol, window_hours=24) -> dict

Return shape (compatible with hype_detector.assess_hype_risk()):
    {
        "symbol":                 str,
        "mention_24h":            int,   # total mentions across all subs in window
        "mention_6h":             int,   # mentions in trailing 6-hour window (velocity)
        "weighted_mention_count": float, # WSB posts count 2×, others 1×
        "velocity_ratio":         float, # mention_6h / max(mention_24h, 1) — spikes > 0.5
        "avg_upvote_ratio":       float, # 0.0–1.0 sentiment proxy
        "total_awards":           int,   # cumulative award count (virality signal)
        "subreddit_breakdown":    dict,  # {subreddit: mention_count}
        "top_posts":              list,  # up to 5 most-upvoted post stubs
        "fetched_at":             str,   # ISO-8601 UTC timestamp
        "error":                  str | None,
    }

On any network error or rate-limit the function returns a minimal safe dict
so callers never crash.

Platform rules (hard):
- Reddit ONLY.  No Twitter/X path.  Bluesky is handled by bluesky_reader.py.
- NEVER modify config.py.  NEVER place or cancel orders.
- This module is read-only research; it has no side effects.
"""

from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from data_sources.reddit_circuit_breaker import reddit_cb
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# ── constants ────────────────────────────────────────────────────────────────

_SUBREDDITS: List[str] = [
    "wallstreetbets",
    "stocks",
    "investing",
    "options",
]

# WSB posts are weighted 2× because they are historically the strongest
# leading indicator of retail-driven momentum / hype spikes.
_SUBREDDIT_WEIGHT: Dict[str, float] = {
    "wallstreetbets": 2.0,
    "stocks":         1.0,
    "investing":      1.0,
    "options":        1.0,
}

_BASE_URL = "https://www.reddit.com/r/{sub}/search.json"
_USER_AGENT = "BattureBot/1.0 research-scanner (no-auth public feed)"
_HTTP_TIMEOUT = 12   # seconds
_RATE_LIMIT_DELAY = 2.0  # seconds between subreddit requests (be polite)

# Simple in-process cache to avoid hammering Reddit on the same symbol
# within the same scan cycle.  Key: symbol; value: (fetched_at_epoch, result).
_CACHE: Dict[str, tuple] = {}
_CACHE_TTL = 1800  # 30 minutes


# ── helpers ──────────────────────────────────────────────────────────────────

def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _fetch_subreddit(sub: str, symbol: str, limit: int = 100) -> List[Dict[str, Any]]:
    """Fetch up to *limit* posts from one subreddit matching *symbol*.

    Uses the public /search.json endpoint (no auth).  Returns [] on error.
    """
    if reddit_cb.is_open():
        return []
    params = urllib.parse.urlencode({
        "q":       symbol,
        "sort":    "new",
        "t":       "day",
        "limit":   limit,
        "type":    "link",
        "restrict_sr": "true",
    })
    url = f"{_BASE_URL.format(sub=sub)}?{params}"
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
            raw = resp.read()
        reddit_cb.record_success()
        data = json.loads(raw)
        posts = data.get("data", {}).get("children", [])
        return [p.get("data", {}) for p in posts if isinstance(p, dict)]
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            reddit_cb.record_403()
        elif exc.code == 429:
            logger.warning(f"reddit_scanner: 429 rate-limit on r/{sub}")
        else:
            logger.debug(f"reddit_scanner: HTTP {exc.code} on r/{sub}: {exc}")
        return []
    except Exception as exc:
        logger.debug(f"reddit_scanner: error fetching r/{sub}: {exc}")
        return []


def _contains_symbol(text: str, symbol: str) -> bool:
    """True if *text* contains *symbol* as a standalone word (case-insensitive).

    Uses a simple whitespace/punctuation boundary check to avoid matching
    partial tickers (e.g. 'MA' inside 'AMAZ').
    """
    if not text or not symbol:
        return False
    # Look for the ticker surrounded by non-alphanumeric chars or string edges
    pattern = r"(?<![A-Z$])(?i:" + re.escape(symbol.upper()) + r")(?![A-Z])"
    return bool(re.search(pattern, text, re.IGNORECASE))


# ── public API ───────────────────────────────────────────────────────────────

def fetch_reddit_signals(
    symbol: str,
    window_hours: int = 24,
) -> Dict[str, Any]:
    """Fetch Reddit mention signals for *symbol* over *window_hours*.

    Returns a dict compatible with hype_detector.assess_hype_risk().
    Falls back gracefully if Reddit is unreachable.

    Parameters
    ----------
    symbol : str
        Ticker symbol to scan for (e.g. "NVDA").
    window_hours : int
        Look-back window in hours (default 24).  Posts older than this
        are ignored even if returned by the search endpoint.

    Returns
    -------
    dict
        See module docstring for full return shape.
    """
    symbol = (symbol or "").upper().strip()
    if not symbol:
        return _empty_result(symbol, error="empty symbol")

    # Cache hit?
    cached_epoch, cached_result = _CACHE.get(symbol, (0, None))
    if cached_result is not None and (time.time() - cached_epoch) < _CACHE_TTL:
        logger.debug(f"reddit_scanner: cache hit for {symbol}")
        return cached_result

    cutoff_epoch = _now_utc().timestamp() - window_hours * 3600
    cutoff_6h    = _now_utc().timestamp() - 6 * 3600

    all_posts: List[Dict[str, Any]] = []
    subreddit_counts: Dict[str, int] = {s: 0 for s in _SUBREDDITS}

    for sub in _SUBREDDITS:
        posts = _fetch_subreddit(sub, symbol)
        for post in posts:
            created = post.get("created_utc", 0)
            if created < cutoff_epoch:
                continue
            title = post.get("title", "")
            selftext = post.get("selftext", "")
            if not (_contains_symbol(title, symbol) or _contains_symbol(selftext, symbol)):
                continue
            post["_sub"] = sub
            all_posts.append(post)
            subreddit_counts[sub] = subreddit_counts.get(sub, 0) + 1
        time.sleep(_RATE_LIMIT_DELAY)

    # ── aggregate metrics ────────────────────────────────────────────────────
    mention_24h = len(all_posts)
    mention_6h  = sum(
        1 for p in all_posts if p.get("created_utc", 0) >= cutoff_6h
    )

    weighted_mention_count = sum(
        _SUBREDDIT_WEIGHT.get(p.get("_sub", ""), 1.0)
        for p in all_posts
    )

    velocity_ratio = mention_6h / max(mention_24h, 1)

    upvote_ratios = [
        float(p["upvote_ratio"])
        for p in all_posts
        if isinstance(p.get("upvote_ratio"), (int, float))
    ]
    avg_upvote_ratio = sum(upvote_ratios) / len(upvote_ratios) if upvote_ratios else 0.0

    total_awards = sum(
        int(p.get("total_awards_received", 0) or 0)
        for p in all_posts
    )

    # Top-5 posts by upvotes for audit trail
    sorted_posts = sorted(all_posts, key=lambda p: int(p.get("ups", 0) or 0), reverse=True)
    top_posts = [
        {
            "subreddit": p.get("_sub", ""),
            "title":     (p.get("title", "") or "")[:120],
            "ups":       int(p.get("ups", 0) or 0),
            "awards":    int(p.get("total_awards_received", 0) or 0),
            "url":       f"https://reddit.com{p.get('permalink', '')}",
            "created_utc": p.get("created_utc"),
        }
        for p in sorted_posts[:5]
    ]

    result: Dict[str, Any] = {
        "symbol":                 symbol,
        "mention_24h":            mention_24h,
        "mention_6h":             mention_6h,
        "weighted_mention_count": round(weighted_mention_count, 2),
        "velocity_ratio":         round(velocity_ratio, 3),
        "avg_upvote_ratio":       round(avg_upvote_ratio, 3),
        "total_awards":           total_awards,
        "subreddit_breakdown":    subreddit_counts,
        "top_posts":              top_posts,
        "fetched_at":             _now_utc().isoformat(),
        "error":                  None,
    }

    logger.info(
        f"reddit_scanner: {symbol} | 24h={mention_24h} 6h={mention_6h} "
        f"weighted={weighted_mention_count:.1f} velocity={velocity_ratio:.2f}"
    )

    _CACHE[symbol] = (time.time(), result)
    return result


def _empty_result(symbol: str, error: Optional[str] = None) -> Dict[str, Any]:
    """Return a safe zero-signal dict so callers never crash."""
    return {
        "symbol":                 symbol,
        "mention_24h":            0,
        "mention_6h":             0,
        "weighted_mention_count": 0.0,
        "velocity_ratio":         0.0,
        "avg_upvote_ratio":       0.0,
        "total_awards":           0,
        "subreddit_breakdown":    {s: 0 for s in _SUBREDDITS},
        "top_posts":              [],
        "fetched_at":             _now_utc().isoformat(),
        "error":                  error,
    }


# ── convenience alias for night-queue CLI usage ───────────────────────────────
# The agent_night_queue.md references `reddit_signals.symbol_scan(symbol)` and
# `reddit_signals.trend_scan(symbols)`.  These shims allow both module names to
# work without breaking the existing queue script.

def symbol_scan(symbol: str) -> Dict[str, Any]:
    """Alias for fetch_reddit_signals() — used by agent_night_queue CLI."""
    return fetch_reddit_signals(symbol)


def trend_scan(symbols: List[str]) -> Dict[str, Any]:
    """Scan a list of symbols and return a dict keyed by ticker.

    Used by agent_night_queue CLI:
        python -c "import reddit_scanner as r; ...; r.trend_scan(w)"
    """
    results: Dict[str, Any] = {}
    for sym in symbols:
        results[sym] = fetch_reddit_signals(sym)
        # Additional courtesy delay between symbols
        time.sleep(1.0)
    return results


if __name__ == "__main__":
    import sys
    sym = sys.argv[1] if len(sys.argv) > 1 else "NVDA"
    out = fetch_reddit_signals(sym)
    print(json.dumps(out, indent=2, default=str))
