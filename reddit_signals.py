"""
reddit_signals.py - Targeted Reddit signal fetcher for BattureBot.

Two modes:
- symbol_scan(symbol):  given a ticker, return 24h mention count, sentiment
                        score, top post, and DD posts across the 5 tracked
                        subreddits.
- trend_scan(watchlist): scan /new for the last 2 hours across the 5 subs and
                         return posts mentioning any watchlist symbol. Catches
                         breaking sentiment before it goes mainstream.

Subreddits monitored:
    wallstreetbets   - sentiment / momentum, high noise but early signal
    investing        - more measured analysis
    stocks           - general, good for watchlist mentions
    options          - flow speculation
    SecurityAnalysis - deep fundamental work

Quality filter:
    data/reddit_trusted_authors.json holds a list of usernames known to
    make quality calls. Posts from trusted authors get their signal weight
    doubled (mention_weight, score_weight).

Implementation notes:
- Uses Reddit's public .json endpoint (no OAuth). User-Agent: BattureBot/1.0
- 15-minute cache per scan. 429 / network errors return empty results and
  log a warning rather than raising.
- ASCII-only, stdlib + requests only.
"""

import json
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

import requests

from data_sources.reddit_circuit_breaker import reddit_cb

logger = logging.getLogger(__name__)


# Five target subreddits per spec
SUBREDDITS = [
    "wallstreetbets",
    "investing",
    "stocks",
    "options",
    "SecurityAnalysis",
]

# Additional subs scanned by trend_scan for turnaround / defense / small-cap setups.
# Per agent_night_queue.md N-006, pennystocks is required coverage.
TURNAROUND_SUBREDDITS = [
    "pennystocks",
]

# Keyword filter applied to turnaround subs -- a post in pennystocks counts as a
# trend hit if EITHER a watchlist ticker is mentioned OR any of these keywords
# show up. Keeps the universe focused on the turnaround/defense thesis space.
TURNAROUND_KEYWORDS = frozenset({
    "new ceo", "ceo change", "ceo appointed", "ceo named",
    "track record", "turnaround", "pivot",
    "defense contract", "defense", "advanced manufacturing",
    "ai pivot", "energy transition",
    "strategic review", "spinoff", "exploring alternatives", "divestiture",
})

_REDDIT_HEADERS = {"User-Agent": "BattureBot/1.0"}

CACHE_DIR = "data"
SYMBOL_CACHE_PREFIX = "reddit_symbol_"
TREND_CACHE_PATH = os.path.join(CACHE_DIR, "reddit_trend_cache.json")
TRUSTED_AUTHORS_PATH = os.path.join(CACHE_DIR, "reddit_trusted_authors.json")

CACHE_TTL_SECONDS = 15 * 60         # 15 minutes
TREND_WINDOW_SECONDS = 2 * 3600     # 2 hours
SYMBOL_WINDOW_SECONDS = 24 * 3600   # 24 hours

# Author boost
TRUSTED_AUTHOR_MULTIPLIER = 2.0

# DD detection: flair OR title keyword
_DD_FLAIRS = frozenset({"dd", "discussion", "analysis", "fundamentals", "due diligence"})
_DD_TITLE_KW = frozenset({"dd", "deep dive", "analysis", "thesis"})

# Sentiment lexicon -- intentionally small + frozen.
_BULLISH = frozenset({
    "bullish", "calls", "long", "buy", "moon", "rip", "squeeze", "breakout",
    "rocket", "yolo", "ath", "all time high", "buy the dip", "gamma squeeze",
})
_BEARISH = frozenset({
    "bearish", "puts", "short", "sell", "crash", "dump", "tank", "puke",
    "rug", "iv crush", "theta decay", "overvalued", "bag", "bagholder",
})

# Match $TICKER and bare TICKER. We require word boundaries.
# $-form accepts 1-5 caps (an explicit cashtag is unambiguous).
# Bare form requires >=2 caps — single uppercase letters ("A", "I") are almost
# always sentence words, not cashtags, and produce overwhelming noise.
_TICKER_DOLLAR_RE = re.compile(r"\$([A-Z]{1,5})\b")
_TICKER_BARE_RE = re.compile(r"\b([A-Z]{2,5})\b")

# Common English words / Reddit-finance jargon that collide with real tickers
# (ALL, IT, ON, SO, DD, CEO, ETF...). Bare-form matches in this set are dropped
# so a sentence like "IT IS ON" doesn't inflate IT/ON mentions. Mirrors the
# canonical set in data_sources/reddit_signal.py. The $-cashtag form is exempt
# (an explicit "$IT" is a deliberate ticker reference).
_STOP_WORDS = frozenset({
    "AM", "AN", "AS", "AT", "BE", "BY", "DO", "GO", "IF", "IN", "IS", "IT",
    "ME", "MY", "NO", "OF", "OH", "OK", "ON", "OR", "RE", "SO", "UP", "US",
    "WE", "ALL", "ANY", "ONE", "TWO", "TEN", "WAY", "DAY", "MAN", "BIG",
    "AND", "ARE", "BUT", "CAN", "DID", "GET", "GOT", "HAS", "HAD",
    "HIM", "HIS", "HOW", "ITS", "LET", "MAY", "NOT", "NOW", "OUR", "OWN",
    "SEE", "SET", "SHE", "THE", "USE", "VIA", "WAS", "WHO", "WHY", "YOU",
    "YET", "FOR", "OUT", "OLD",
    "ALSO", "BACK", "BEEN", "BEST", "BOTH", "CALL", "CAME", "COME", "DOES",
    "DOWN", "EACH", "ELSE", "EVEN", "EVER", "FACT", "FEEL", "FIVE", "FOUR",
    "FROM", "FULL", "GAVE", "GIVE", "GOES", "GOOD", "GREW", "GROW", "HALF",
    "HAVE", "HELP", "HERE", "HIGH", "HOLD", "HOME", "HOPE", "HUGE", "JUST",
    "KEEP", "KIND", "KNEW", "KNOW", "LAST", "LATE", "LEAD", "LEFT", "LESS",
    "LIKE", "LINE", "LIST", "LIVE", "LONG", "LOOK", "LOST", "LOVE", "MADE",
    "MAIN", "MAKE", "MANY", "MARK", "MEAN", "MEET", "MIND", "MORE", "MOST",
    "MOVE", "MUCH", "MUST", "NEAR", "NEED", "NEXT", "NONE", "NOTE", "ONLY",
    "OPEN", "OVER", "PART", "PAST", "PLAN", "PLAY", "POST", "PULL", "PUSH",
    "PUTS", "READ", "REAL", "RELY", "RISE", "RISK", "ROLE", "RULE", "SAME",
    "SAYS", "SEEM", "SELF", "SELL", "SEND", "SHOW", "SIDE", "SIZE", "SLOW",
    "SOME", "SOON", "STAY", "STEP", "STOP", "SUCH", "SURE", "TAKE", "TALK",
    "TELL", "THAN", "THAT", "THEM", "THEN", "THEY", "THIN", "THIS", "THUS",
    "TILL", "TIME", "TOLD", "TOOK", "TORN", "TURN", "UPON", "USED", "VERY",
    "VIEW", "WAIT", "WALK", "WANT", "WAYS", "WEEK", "WENT", "WERE", "WHAT",
    "WHEN", "WHOM", "WITH", "WORK", "YEAR", "YOUR",
    "ABOVE", "ABOUT", "AFTER", "AGAIN", "ALONG", "BASED", "BELOW", "BREAK",
    "BRING", "BROKE", "BUILD", "CALLS", "CAUSE", "CHART", "CHEAP", "CLOSE",
    "COULD", "CRASH", "DOING", "EARLY", "EVERY", "FIRST", "FUNDS", "GAINS",
    "GOING", "GREAT", "HYPED", "INDEX", "THEIR", "THESE", "THOSE", "THREE",
    "TODAY", "UNDER", "UNTIL", "WHERE", "WHICH", "WHILE", "WORLD", "WOULD",
    "WRONG", "YIELD",
    # Reddit / finance-specific uppercase non-tickers
    "WSB", "DD", "ATH", "HODL", "FOMO", "FUD", "CEO", "CFO", "CTO", "IPO",
    "ETF", "NYSE", "SEC", "IRS", "GDP", "CPI", "PPI", "PMI", "ECB", "BOJ",
    "FED", "FOMC", "QE", "QT", "USD", "EUR", "JPY", "GBP", "AUD", "CAD",
    "EDIT", "TLDR", "TL", "DR", "OP", "OC", "OT", "RIP", "ATM", "OTM",
    "ITM", "DTE", "IV", "VIX", "ROI", "ROE", "EPS", "PE", "PEG", "FCF",
    "TA", "FA", "IMO", "IMHO", "FWIW", "AFAIK", "YMMV", "LMAO", "LOL",
    "NGL", "YOLO",
})


# ----------------------------------------------------------------------
# Cache + trusted-authors I/O
# ----------------------------------------------------------------------
def _ensure_cache_dir() -> None:
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
    except Exception:
        pass


def _load_cache(path: str, ttl_seconds: int) -> Optional[dict]:
    """
    Returns the cached dict if the file exists and is younger than ttl_seconds,
    else None. Logs HIT / MISS / EXPIRED / READ_ERROR at INFO level so the
    overnight agent can verify cache effectiveness.
    """
    name = os.path.basename(path)
    try:
        if os.path.exists(path):
            age = time.time() - os.path.getmtime(path)
            if age < ttl_seconds:
                with open(path, "r", encoding="utf-8") as f:
                    logger.info(f"reddit_signals: cache HIT  {name} (age={int(age)}s, ttl={ttl_seconds}s)")
                    return json.load(f)
            else:
                logger.info(f"reddit_signals: cache EXPIRED {name} (age={int(age)}s, ttl={ttl_seconds}s)")
        else:
            logger.info(f"reddit_signals: cache MISS {name} (no file)")
    except Exception as e:
        logger.warning(f"reddit_signals: cache read error ({path}): {e}")
    return None


def _save_cache(path: str, data) -> None:
    try:
        _ensure_cache_dir()
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except Exception as e:
        logger.warning(f"reddit_signals: cache write error ({path}): {e}")


def _load_trusted_authors() -> set:
    """Return the set of trusted usernames. Empty if file missing or unreadable."""
    if not os.path.exists(TRUSTED_AUTHORS_PATH):
        return set()
    try:
        with open(TRUSTED_AUTHORS_PATH, "r", encoding="utf-8") as f:
            doc = json.load(f)
        authors = doc.get("trusted_authors") if isinstance(doc, dict) else doc
        if isinstance(authors, list):
            return {str(a).lower() for a in authors if a}
    except Exception as e:
        logger.warning(f"reddit_signals: trusted_authors read error: {e}")
    return set()


def ensure_trusted_authors_file() -> None:
    """Create data/reddit_trusted_authors.json with an empty list if missing.
    Safe to call repeatedly -- never overwrites an existing file."""
    if os.path.exists(TRUSTED_AUTHORS_PATH):
        return
    _ensure_cache_dir()
    try:
        with open(TRUSTED_AUTHORS_PATH, "w", encoding="utf-8") as f:
            json.dump({
                "_comment": "Usernames whose posts get 2x signal weight. The macro agent may append over time.",
                "trusted_authors": [],
            }, f, indent=2)
    except Exception as e:
        logger.warning(f"reddit_signals: trusted_authors init error: {e}")


# ----------------------------------------------------------------------
# Reddit fetch helpers
# ----------------------------------------------------------------------
def _fetch_new(subreddit: str, limit: int = 100) -> List[dict]:
    """Pull /new.json for one subreddit. Returns raw 'data' dicts. Empty on error."""
    if reddit_cb.is_open():
        return []
    url = f"https://www.reddit.com/r/{subreddit}/new.json"
    try:
        resp = requests.get(
            url,
            headers=_REDDIT_HEADERS,
            params={"limit": min(limit, 100)},
            timeout=10,
        )
        if resp.status_code == 403:
            reddit_cb.record_403()
            return []
        if resp.status_code == 200:
            reddit_cb.record_success()
            children = resp.json().get("data", {}).get("children", [])
            return [c.get("data", {}) for c in children if c.get("data")]
        if resp.status_code == 429:
            logger.warning(f"reddit_signals: 429 on /r/{subreddit} -- backing off")
            return []
        logger.warning(f"reddit_signals: /r/{subreddit} HTTP {resp.status_code}")
        return []
    except Exception as e:
        logger.warning(f"reddit_signals: /r/{subreddit} fetch error: {e}")
        return []


# ----------------------------------------------------------------------
# Text analysis
# ----------------------------------------------------------------------
def _mentions_symbol(text: str, symbol: str) -> bool:
    """True if the symbol is mentioned with $ prefix OR as a bare uppercase
    word boundary. Case-sensitive on the bare form by design (Reddit DD posts
    tend to capitalize tickers)."""
    if not text or not symbol:
        return False
    sym = symbol.upper()
    if f"${sym}" in text:
        return True
    # Use a word-boundary regex on the uppercase form
    return re.search(rf"\b{re.escape(sym)}\b", text) is not None


def _sentiment_score(text: str) -> int:
    """Return +1 / 0 / -1 for a single post or comment.
    +1 if bullish keywords outnumber bearish, -1 reversed, 0 if tied or empty.
    """
    if not text:
        return 0
    lower = text.lower()
    bull = sum(1 for kw in _BULLISH if kw in lower)
    bear = sum(1 for kw in _BEARISH if kw in lower)
    if bull > bear:
        return 1
    if bear > bull:
        return -1
    return 0


def _is_dd(post: dict) -> bool:
    flair = (post.get("link_flair_text") or "").lower()
    if flair and any(f in flair for f in _DD_FLAIRS):
        return True
    title_lower = (post.get("title") or "").lower()
    return any(kw in title_lower for kw in _DD_TITLE_KW)


# ----------------------------------------------------------------------
# symbol_scan
# ----------------------------------------------------------------------
def symbol_scan(symbol: str) -> dict:
    """
    Scan the 5 target subreddits for posts in the last 24h mentioning `symbol`.

    Returns a dict:
        {
          "symbol": "JPM",
          "mention_count": 12,
          "weighted_mention_count": 18.0,   # trusted authors count 2x
          "sentiment_score": 0.42,           # average of per-post sentiment in [-1, 1]
          "top_post": {title, score, subreddit, url, author, trusted},
          "dd_posts": [ {...}, {...} ],
          "trusted_author_hits": 2,
          "subreddit_breakdown": {sub: count, ...},
          "fetched_at": "<iso>",
          "from_cache": false
        }

    Empty result on network errors (logged as warnings, never raises).
    """
    if not symbol:
        return _empty_symbol_result(symbol)

    symbol = symbol.upper().strip()
    cache_path = os.path.join(CACHE_DIR, f"{SYMBOL_CACHE_PREFIX}{symbol}.json")
    cached = _load_cache(cache_path, CACHE_TTL_SECONDS)
    if cached is not None:
        cached["from_cache"] = True
        return cached

    trusted = _load_trusted_authors()
    cutoff = time.time() - SYMBOL_WINDOW_SECONDS

    mention_count = 0
    weighted_count = 0.0
    sentiment_values: List[int] = []
    dd_posts: List[dict] = []
    top_post: Optional[dict] = None
    top_score = float("-inf")
    trusted_hits = 0
    breakdown: Dict[str, int] = {sub: 0 for sub in SUBREDDITS}

    for sub in SUBREDDITS:
        posts = _fetch_new(sub, limit=100)
        for p in posts:
            # Stickied/pinned posts are returned at the top of /new regardless of
            # age; an old pinned post would otherwise trip the chronological break
            # and abort the whole scan. Skip them without stopping.
            if p.get("stickied") or p.get("pinned"):
                continue
            created = p.get("created_utc", 0)
            if created < cutoff:
                # /new is reverse-chronological; safe to stop scanning this sub
                break
            title = p.get("title") or ""
            selftext = p.get("selftext") or ""
            combined = f"{title}\n{selftext}"
            if not _mentions_symbol(combined, symbol):
                continue

            author = (p.get("author") or "").lower()
            is_trusted = author in trusted
            weight = TRUSTED_AUTHOR_MULTIPLIER if is_trusted else 1.0

            mention_count += 1
            weighted_count += weight
            if is_trusted:
                trusted_hits += 1
            breakdown[sub] = breakdown.get(sub, 0) + 1

            sentiment_values.append(_sentiment_score(combined))

            score = p.get("score", 0) or 0
            weighted_score = score * weight
            if weighted_score > top_score:
                top_score = weighted_score
                top_post = {
                    "title":      title,
                    "score":      score,
                    "subreddit":  sub,
                    "url":        f"https://reddit.com{p.get('permalink', '')}",
                    "author":     p.get("author") or "",
                    "trusted":    is_trusted,
                    "created_utc": created,
                }

            if _is_dd(p):
                dd_posts.append({
                    "title":      title,
                    "score":      score,
                    "subreddit":  sub,
                    "url":        f"https://reddit.com{p.get('permalink', '')}",
                    "author":     p.get("author") or "",
                    "trusted":    is_trusted,
                    "flair":      p.get("link_flair_text") or "",
                    "created_utc": created,
                })
        # Gentle pause between subs to avoid hammering
        time.sleep(0.5)

    avg_sentiment = (sum(sentiment_values) / len(sentiment_values)) if sentiment_values else 0.0

    result = {
        "symbol":                  symbol,
        "mention_count":           mention_count,
        "weighted_mention_count":  round(weighted_count, 2),
        "sentiment_score":         round(avg_sentiment, 3),
        "top_post":                top_post,
        "dd_posts":                dd_posts[:10],
        "trusted_author_hits":     trusted_hits,
        "subreddit_breakdown":     breakdown,
        "fetched_at":              datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z",
        "from_cache":              False,
    }
    _save_cache(cache_path, result)
    logger.info(
        f"reddit_signals.symbol_scan({symbol}): {mention_count} mentions, "
        f"sentiment={avg_sentiment:.2f}, dd={len(dd_posts)}, trusted={trusted_hits}"
    )
    return result


def _empty_symbol_result(symbol: str) -> dict:
    return {
        "symbol":                  (symbol or "").upper().strip(),
        "mention_count":           0,
        "weighted_mention_count":  0.0,
        "sentiment_score":         0.0,
        "top_post":                None,
        "dd_posts":                [],
        "trusted_author_hits":     0,
        "subreddit_breakdown":     {sub: 0 for sub in SUBREDDITS},
        "fetched_at":              datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z",
        "from_cache":              False,
    }


# ----------------------------------------------------------------------
# trend_scan
# ----------------------------------------------------------------------
def trend_scan(watchlist: List[str]) -> dict:
    """
    Scan /new across the 5 target subreddits for posts in the last 2 hours
    that mention any symbol in `watchlist`. Catches breaking sentiment
    before it goes mainstream.

    Returns:
        {
          "window_seconds": 7200,
          "watchlist_size": N,
          "posts": [ {symbol, title, score, subreddit, url, author, trusted,
                      sentiment, created_utc, weight}, ... ],
          "symbol_mention_counts": {symbol: weighted_count, ...},
          "trusted_author_hits": N,
          "fetched_at": "<iso>",
          "from_cache": false
        }
    """
    if not watchlist:
        return {
            "window_seconds":         TREND_WINDOW_SECONDS,
            "watchlist_size":         0,
            "posts":                  [],
            "symbol_mention_counts":  {},
            "trusted_author_hits":    0,
            "fetched_at":             datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z",
            "from_cache":             False,
        }

    # Cache key depends on the watchlist set, so include a hash in the path.
    wl_key = "-".join(sorted({s.upper() for s in watchlist}))
    # Filename-safe: clamp to a fixed cache file (watchlist rarely changes mid-day,
    # and we want a single 15-min cache window for trend scans).
    cached = _load_cache(TREND_CACHE_PATH, CACHE_TTL_SECONDS)
    if cached is not None and cached.get("_watchlist_key") == wl_key:
        cached["from_cache"] = True
        return cached

    trusted = _load_trusted_authors()
    cutoff = time.time() - TREND_WINDOW_SECONDS
    universe = {s.upper().strip() for s in watchlist if s}

    posts_out: List[dict] = []
    mention_counts: Dict[str, float] = {}
    trusted_hits = 0
    turnaround_hits = 0

    # Scan main subs (ticker-mention gated) and turnaround subs (ticker OR
    # turnaround-keyword gated) in a single pass.
    scan_plan = [(sub, False) for sub in SUBREDDITS] + \
                [(sub, True)  for sub in TURNAROUND_SUBREDDITS]

    for sub, is_turnaround_sub in scan_plan:
        posts = _fetch_new(sub, limit=100)
        for p in posts:
            # Skip stickied/pinned posts before the chronological break (an old
            # pinned post at the top of /new would otherwise abort the scan).
            if p.get("stickied") or p.get("pinned"):
                continue
            created = p.get("created_utc", 0)
            if created < cutoff:
                break  # /new is reverse-chronological
            title = p.get("title") or ""
            selftext = p.get("selftext") or ""
            combined = f"{title}\n{selftext}"

            # Find any watchlist symbol mentioned
            hits = set()
            # $TICKER form -- safe to take all
            for m in _TICKER_DOLLAR_RE.findall(combined):
                if m in universe:
                    hits.add(m)
            # bare TICKER form -- only if also in universe and not a stop-word
            for m in _TICKER_BARE_RE.findall(combined):
                if m in _STOP_WORDS:
                    continue
                if m in universe:
                    hits.add(m)

            # Turnaround-sub posts: also accept on keyword match (no ticker required)
            matched_turnaround_kw: List[str] = []
            if is_turnaround_sub:
                lower = combined.lower()
                matched_turnaround_kw = [kw for kw in TURNAROUND_KEYWORDS if kw in lower]
                if not hits and not matched_turnaround_kw:
                    continue
                if matched_turnaround_kw:
                    turnaround_hits += 1
            else:
                if not hits:
                    continue

            author = (p.get("author") or "").lower()
            is_trusted = author in trusted
            weight = TRUSTED_AUTHOR_MULTIPLIER if is_trusted else 1.0
            if is_trusted:
                trusted_hits += 1

            sentiment = _sentiment_score(combined)

            for sym in hits:
                mention_counts[sym] = mention_counts.get(sym, 0.0) + weight

            posts_out.append({
                "symbols":             sorted(hits),
                "title":               title,
                "score":               p.get("score", 0) or 0,
                "subreddit":           sub,
                "url":                 f"https://reddit.com{p.get('permalink', '')}",
                "author":              p.get("author") or "",
                "trusted":             is_trusted,
                "sentiment":           sentiment,
                "weight":              weight,
                "created_utc":         created,
                "is_dd":               _is_dd(p),
                "is_turnaround_sub":   is_turnaround_sub,
                "turnaround_keywords": matched_turnaround_kw,
            })
        time.sleep(0.5)

    # Sort posts by created_utc desc (most recent first)
    posts_out.sort(key=lambda x: x["created_utc"], reverse=True)
    mention_counts_sorted = dict(
        sorted(mention_counts.items(), key=lambda kv: kv[1], reverse=True)
    )

    result = {
        "_watchlist_key":         wl_key,
        "window_seconds":         TREND_WINDOW_SECONDS,
        "watchlist_size":         len(universe),
        "posts":                  posts_out,
        "symbol_mention_counts":  {k: round(v, 2) for k, v in mention_counts_sorted.items()},
        "trusted_author_hits":    trusted_hits,
        "turnaround_hits":        turnaround_hits,
        "subreddits_scanned":     list(SUBREDDITS) + list(TURNAROUND_SUBREDDITS),
        "fetched_at":             datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z",
        "from_cache":             False,
    }
    _save_cache(TREND_CACHE_PATH, result)
    logger.info(
        f"reddit_signals.trend_scan: {len(posts_out)} posts, "
        f"{len(mention_counts_sorted)} symbols, trusted={trusted_hits}, "
        f"turnaround={turnaround_hits}"
    )
    return result


# ----------------------------------------------------------------------
# get_reddit_sentiment_block -- convenience wrapper for macro_sentinel
# ----------------------------------------------------------------------
def get_reddit_sentiment_block(symbols: List[str]) -> dict:
    """
    Top-level helper for the macro_sentinel signal block. Combines
    trend_scan over the watchlist with symbol_scan summaries for the
    most-mentioned symbols. Always returns a dict -- never raises.
    """
    ensure_trusted_authors_file()
    try:
        trend = trend_scan(symbols)
    except Exception as e:
        logger.warning(f"reddit_signals.get_reddit_sentiment_block trend error: {e}")
        trend = {}

    top_symbols: List[str] = list((trend.get("symbol_mention_counts") or {}).keys())[:5]
    symbol_summaries: Dict[str, dict] = {}
    for sym in top_symbols:
        try:
            symbol_summaries[sym] = symbol_scan(sym)
        except Exception as e:
            logger.warning(f"reddit_signals.get_reddit_sentiment_block symbol_scan({sym}) error: {e}")

    return {
        "trend":              trend,
        "top_symbol_scans":   symbol_summaries,
        "subreddits_covered": list(SUBREDDITS),
        "fetched_at":         datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z",
    }


# ----------------------------------------------------------------------
# CLI smoke test
# ----------------------------------------------------------------------
if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ensure_trusted_authors_file()

    if len(sys.argv) >= 3 and sys.argv[1] == "symbol":
        print(json.dumps(symbol_scan(sys.argv[2]), indent=2))
    elif len(sys.argv) >= 2 and sys.argv[1] == "trend":
        wl = sys.argv[2:] or ["AAPL", "MSFT", "NVDA", "JPM", "TSLA"]
        print(json.dumps(trend_scan(wl), indent=2))
    else:
        print("usage:")
        print("  python reddit_signals.py symbol JPM")
        print("  python reddit_signals.py trend AAPL MSFT JPM ...")
