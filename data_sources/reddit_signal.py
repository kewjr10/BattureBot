"""
data_sources/reddit_signal.py — Reddit/WSB ticker mention signal source
========================================================================
Fetches ticker-mention signals from three subreddits and monitored user
profiles via Reddit's public JSON API.  No OAuth, no PRAW, no API keys
required.

Subreddits and weights
----------------------
  r/wallstreetbets  hot + new  weight 1.0   (primary; arXiv:2301.00170)
  r/investing       hot        weight 0.5   (secondary)
  r/stocks          hot        weight 0.5   (secondary)

Monitored user profiles
-----------------------
  u/Themarketanalyst  submitted  weight 0.5  (equity; feeds ticker aggregation)
  u/THEOPERATOR_01    submitted  forex account (currency pairs, OANDA format)
    Endpoint: https://www.reddit.com/user/{username}/submitted.json
    Gracefully handles 404 (private/banned/deleted user) without crashing.

  New posts from monitored users are logged per post, deduplicated against
  data/reddit_user_seen.json so each post is recorded once.  Routing by
  asset_class:
    - equity users -> logs/reddit_signals.log (title, body[:500], subreddit,
      timestamp, equity ticker mentions) AND feed the ticker aggregation below.
    - forex users  -> logs/forex_reddit_signals.log (title, body[:500],
      subreddit, timestamp, currency pairs mapped to OANDA notation e.g.
      EUR_USD / XAU_USD). Forex users do NOT feed the equity aggregation.
  This per-post capture runs on every scan cycle via _aggregate_posts.

Flair multipliers (applied to per-post signal contribution)
-----------------------------------------------------------
  DD / Due Diligence   -> 2.0x  (high-conviction research posts)
  News                 -> 1.5x
  Technical Analysis   -> 1.3x
  Options              -> 1.2x
  YOLO / Gain / Loss   -> 1.0x (default)
  Shitpost / Meme      -> 0.5x (noise discount)

Per-ticker output dict
----------------------
  {
    ticker: {
      "mentions":        int,    # weighted mention count (subreddit weight x flair mult)
      "raw_mentions":    int,    # unweighted count (number of posts referencing this ticker)
      "avg_sentiment":   float,  # upvote_ratio x log-vol composite, 0-1
      "top_post_score":  int,    # highest Reddit score (upvotes-downvotes) among matching posts
      "has_dd":          bool,   # >= 1 post with DD flair mentions this ticker
      "signal_strength": float,  # mentions x avg_sentiment  (primary sort key)
      "sources": {
        "wallstreetbets":    int,
        "investing":         int,
        "stocks":            int,
        "user_themarketanalyst": int,
      },
    }
  }

The returned dict is sorted by signal_strength descending.

Disk cache
----------
  data/reddit_wsb_cache.json   - 15-minute TTL; served on rate-limit or error
  reports/reddit_signals_<date>.json - daily snapshot written on each fetch

Rate limiting
-------------
  Minimum 2 s between HTTP requests (Reddit guideline for unauthenticated bots).

Error handling
--------------
  HTTP 429 / 503 -> exponential backoff (up to 3 retries), then return stale
  cache and write SIGNAL_SOURCE_STALE to logs/alerts.log.
  HTTP 404 for user profiles -> silently skipped (user may be private/banned).

Signal health
-------------
  Calls update_signal_health("reddit_wsb", "ok" | "error", ...) on every fetch
  attempt so the heartbeat registry stays current.

Ticker universe
---------------
  Built at import time from:
    1. CSV filenames in data/  (S&P 500 universe; excludes *_dividends.csv)
    2. symbols list in watchlist.json  (live watchlist additions)
  Single-letter tickers (e.g. "A") are excluded to cut false positives.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import time
from datetime import date, datetime, timezone
from typing import Dict, List, Optional, Tuple

import requests

from data_sources.reddit_circuit_breaker import reddit_cb

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
_REPO_ROOT   = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CACHE_PATH  = os.path.join(_REPO_ROOT, "data",    "reddit_wsb_cache.json")
_REPORTS_DIR = os.path.join(_REPO_ROOT, "reports")
_DATA_DIR    = os.path.join(_REPO_ROOT, "data")
_WATCHLIST   = os.path.join(_REPO_ROOT, "watchlist.json")
_ALERTS_LOG  = os.path.join(_REPO_ROOT, "logs",    "alerts.log")
# Per-post capture for monitored user profiles
_USER_SEEN_PATH = os.path.join(_REPO_ROOT, "data", "reddit_user_seen.json")
_USER_POST_LOG  = os.path.join(_REPO_ROOT, "logs", "reddit_signals.log")
# Forex/OANDA monitored-user posts route here (parallel to the equity reddit log,
# inside the forex log namespace) rather than polluting the bot's forex_bot.log.
_FOREX_REDDIT_LOG = os.path.join(_REPO_ROOT, "logs", "forex_reddit_signals.log")
_USER_SEEN_MAX  = 500   # per-user ring of recently-logged post ids (bounds growth)
_USER_BODY_CHARS = 500  # max chars of post body captured per spec

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
_USER_AGENT         = "BattureBot/1.0 (research signal; arXiv:2301.00170)"
_HTTP_TIMEOUT       = 15      # seconds per request
_CACHE_TTL          = 900     # 15-minute cache TTL
_MIN_REQUEST_GAP    = 2.0     # minimum seconds between requests (Reddit guideline)
_MAX_POST_AGE_HOURS = 24      # discard posts older than this
_FETCH_LIMIT        = 50      # posts per Reddit API call

# Source subreddits: sort endpoints and weighting coefficients
_SUBREDDITS: Dict[str, Dict] = {
    "wallstreetbets": {"sorts": ["hot", "new"], "weight": 1.0},
    "investing":      {"sorts": ["hot"],        "weight": 0.5},
    "stocks":         {"sorts": ["hot"],        "weight": 0.5},
}

# Monitored Reddit user profiles: username -> config
# Endpoint: https://www.reddit.com/user/{username}/submitted.json
# weight mirrors the "investing" subreddit weight (0.5).
# 404 responses are silently skipped — the user may be private or banned.
# Monitored Reddit user profiles: username -> config.
#   asset_class "equity" (default) -> feeds the equity ticker aggregation and
#       logs to logs/reddit_signals.log (requires weight + source_key).
#   asset_class "forex"            -> currency-pair extraction in OANDA format,
#       logged to logs/forex_reddit_signals.log. Does NOT feed equity signals.
_USER_PROFILES: Dict[str, Dict] = {
    "Themarketanalyst": {"weight": 0.5, "source_key": "user_themarketanalyst"},
    "THEOPERATOR_01":   {"asset_class": "forex"},
}

# Flair -> score multiplier (partial, case-insensitive substring match)
# Ordered most-specific first to avoid early-exit on shorter matches.
_FLAIR_WEIGHTS: List[Tuple[str, float]] = [
    ("due diligence",      2.0),
    ("dd",                 2.0),
    ("fundamentals",       1.5),
    ("news",               1.5),
    ("technical analysis", 1.3),
    ("technical",          1.3),
    ("options",            1.2),
    ("yolo",               1.0),
    ("gain",               1.0),
    ("loss",               1.0),
    ("shitpost",           0.5),
    ("meme",               0.5),
    ("satire",             0.5),
]
_FLAIR_DEFAULT = 1.0

# Regex to match $TICKER (explicit) and bare UPPERCASE tokens (2-5 letters)
_EXPLICIT_RE = re.compile(r'\$([A-Z]{1,5})\b')
_BARE_RE     = re.compile(r'\b([A-Z]{2,5})\b')

# Common English words and Reddit-specific terms that collide with ticker symbols.
# Always excluded from bare-uppercase matches to prevent false positives.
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

# ---------------------------------------------------------------------------
# Ticker universe (built once at import time, refreshable via reload)
# ---------------------------------------------------------------------------
def _build_ticker_universe() -> frozenset:
    """
    Build the valid ticker set from:
      1. CSV filenames in data/  (main S&P 500 universe)
      2. symbols list in watchlist.json
    Single-letter tickers are excluded to cut false positives.
    """
    tickers: set = set()

    # Source 1: CSV files
    try:
        for fname in os.listdir(_DATA_DIR):
            if fname.endswith(".csv") and not fname.endswith("_dividends.csv"):
                sym = fname[:-4].upper()
                if len(sym) >= 2:
                    tickers.add(sym)
    except OSError as exc:
        logger.warning("reddit_signal: data/ scan failed: %s", exc)

    # Source 2: watchlist.json
    try:
        if os.path.exists(_WATCHLIST):
            with open(_WATCHLIST, "r", encoding="utf-8") as fh:
                wl = json.load(fh)
            for sym in wl.get("symbols", []):
                if isinstance(sym, str) and len(sym) >= 2:
                    tickers.add(sym.upper())
    except Exception as exc:
        logger.warning("reddit_signal: watchlist.json read failed: %s", exc)

    logger.debug("reddit_signal: ticker universe = %d symbols", len(tickers))
    return frozenset(tickers)


# Eagerly build universe at import time.
_UNIVERSE: frozenset = _build_ticker_universe()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _flair_multiplier(flair_text: Optional[str]) -> float:
    """Return the flair weight for a post's link_flair_text."""
    if not flair_text:
        return _FLAIR_DEFAULT
    lower = flair_text.lower()
    for keyword, weight in _FLAIR_WEIGHTS:
        # keyword is already lowercase in _FLAIR_WEIGHTS
        if keyword in lower:
            return weight
    return _FLAIR_DEFAULT


def _post_sentiment(upvote_ratio: float, score: int) -> float:
    """
    Composite 0-1 score combining community directional approval (upvote_ratio)
    with log-normalised vote volume.  A post with ratio=0.95 and score=5000
    returns ~0.95; a post with ratio=0.80 and score=10 returns ~0.40.
    """
    ratio = max(0.0, min(1.0, float(upvote_ratio or 0.0)))
    vol   = min(1.0, math.log10(max(abs(int(score or 0)), 1) + 1) / 3.0)
    return round(ratio * vol, 4)


def _extract_tickers(title: str, selftext: str, universe: frozenset) -> List[str]:
    """
    Extract ticker symbols mentioned in a post's title + body.
    Returns deduplicated list of valid tickers.
    """
    combined = f"{title} {selftext}"
    found: set = set()

    # Explicit $TICKER mentions - accept any 1-5 letter token after $
    for m in _EXPLICIT_RE.finditer(combined):
        sym = m.group(1)
        if sym in universe:
            found.add(sym)

    # Bare uppercase tokens against the known universe
    for m in _BARE_RE.finditer(combined):
        sym = m.group(1)
        if sym in _STOP_WORDS:
            continue
        if sym in universe:
            found.add(sym)

    return sorted(found)


def _age_hours(created_utc: float) -> float:
    """Return the age of a post in hours from now."""
    return (time.time() - float(created_utc)) / 3600.0


# ---------------------------------------------------------------------------
# Disk cache
# ---------------------------------------------------------------------------
def _load_cache() -> Optional[dict]:
    """Return cached result if fresher than _CACHE_TTL, else None."""
    try:
        if os.path.exists(_CACHE_PATH):
            if time.time() - os.path.getmtime(_CACHE_PATH) < _CACHE_TTL:
                with open(_CACHE_PATH, "r", encoding="utf-8") as fh:
                    return json.load(fh)
    except Exception as exc:
        logger.debug("reddit_signal: cache read failed: %s", exc)
    return None


def _load_stale_cache() -> Optional[dict]:
    """Return cached result regardless of TTL (fallback on error)."""
    try:
        if os.path.exists(_CACHE_PATH):
            with open(_CACHE_PATH, "r", encoding="utf-8") as fh:
                return json.load(fh)
    except Exception:
        pass
    return None


def _save_cache(data: dict) -> None:
    try:
        os.makedirs(os.path.dirname(_CACHE_PATH), exist_ok=True)
        with open(_CACHE_PATH, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, default=str)
    except Exception as exc:
        logger.warning("reddit_signal: cache write failed: %s", exc)


# ---------------------------------------------------------------------------
# Alerts log helper
# ---------------------------------------------------------------------------
def _write_stale_alert(source: str, reason: str) -> None:
    """Write a SIGNAL_SOURCE_STALE line to logs/alerts.log."""
    try:
        os.makedirs(os.path.dirname(_ALERTS_LOG), exist_ok=True)
        ts   = datetime.now(timezone.utc).isoformat()
        line = (
            f"{ts} [WARNING] SIGNAL_SOURCE_STALE: {source} "
            f"reason={reason}\n"
        )
        with open(_ALERTS_LOG, "a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError as exc:
        logger.error("reddit_signal: could not write alerts.log: %s", exc)


# ---------------------------------------------------------------------------
# HTTP fetch with rate-limiting and backoff
# ---------------------------------------------------------------------------
_last_request_time: float = 0.0


def _fetch_reddit_json(
    subreddit: str,
    sort: str,
    limit: int = _FETCH_LIMIT,
) -> Optional[List[dict]]:
    """
    Fetch up to `limit` posts from r/{subreddit}/{sort}.json.

    Returns list of Reddit post dicts (the "data" children), or None on
    unrecoverable failure.  Respects _MIN_REQUEST_GAP and performs up to 3
    retries with exponential backoff on 429/503.
    """
    global _last_request_time

    if reddit_cb.is_open():
        return None

    # Rate-limit gate
    elapsed = time.time() - _last_request_time
    if elapsed < _MIN_REQUEST_GAP:
        time.sleep(_MIN_REQUEST_GAP - elapsed)

    url = (
        f"https://www.reddit.com/r/{subreddit}/{sort}.json"
        f"?limit={limit}&raw_json=1"
    )
    headers = {
        "User-Agent": _USER_AGENT,
        "Accept":     "application/json",
    }

    backoff = 4.0  # initial backoff seconds for 429/503
    for attempt in range(3):
        try:
            _last_request_time = time.time()
            resp = requests.get(url, headers=headers, timeout=_HTTP_TIMEOUT)

            if resp.status_code == 200:
                reddit_cb.record_success()
                payload = resp.json()
                posts   = payload.get("data", {}).get("children", [])
                return [c["data"] for c in posts if c.get("kind") == "t3"]

            if resp.status_code == 403:
                reddit_cb.record_403()
                _update_health("error", "HTTP 403")
                return None

            if resp.status_code in (429, 503):
                msg = f"HTTP {resp.status_code} r/{subreddit}/{sort} (attempt {attempt + 1}/3)"
                logger.warning("reddit_signal: %s -- backing off %.0fs", msg, backoff)
                _write_stale_alert(
                    "reddit_wsb",
                    f"HTTP {resp.status_code} r/{subreddit}/{sort}",
                )
                _update_health("error", f"HTTP {resp.status_code}")
                time.sleep(backoff)
                backoff *= 2
                continue

            logger.warning(
                "reddit_signal: HTTP %d for r/%s/%s",
                resp.status_code, subreddit, sort,
            )
            _update_health("error", f"HTTP {resp.status_code}")
            return None

        except requests.RequestException as exc:
            logger.warning(
                "reddit_signal: network error r/%s/%s (attempt %d/3): %s",
                subreddit, sort, attempt + 1, exc,
            )
            _update_health("error", str(exc))
            if attempt < 2:
                time.sleep(backoff)
                backoff *= 2
            else:
                return None

    return None  # exhausted retries


# ---------------------------------------------------------------------------
# User-profile fetch (submitted posts)
# ---------------------------------------------------------------------------

def _fetch_user_submitted(
    username: str,
    limit: int = _FETCH_LIMIT,
) -> Optional[List[dict]]:
    """
    Fetch up to `limit` most-recent submitted posts for a Reddit user.

    URL: https://www.reddit.com/user/{username}/submitted.json

    Returns list of Reddit post dicts, or None on failure.  A 404 response
    (private/banned/deleted user) is treated as a graceful skip — logs a
    warning and returns None without writing a SIGNAL_SOURCE_STALE alert.
    All other error paths (429, 503, network errors) follow the same backoff
    logic as _fetch_reddit_json.
    """
    global _last_request_time

    if reddit_cb.is_open():
        return None

    elapsed = time.time() - _last_request_time
    if elapsed < _MIN_REQUEST_GAP:
        time.sleep(_MIN_REQUEST_GAP - elapsed)

    url = (
        f"https://www.reddit.com/user/{username}/submitted.json"
        f"?limit={limit}&raw_json=1&sort=new"
    )
    headers = {
        "User-Agent": _USER_AGENT,
        "Accept":     "application/json",
    }

    backoff = 4.0
    for attempt in range(3):
        try:
            _last_request_time = time.time()
            resp = requests.get(url, headers=headers, timeout=_HTTP_TIMEOUT)

            if resp.status_code == 200:
                reddit_cb.record_success()
                payload = resp.json()
                posts   = payload.get("data", {}).get("children", [])
                return [c["data"] for c in posts if c.get("kind") == "t3"]

            if resp.status_code == 403:
                reddit_cb.record_403()
                _update_health("error", "HTTP 403")
                return None

            if resp.status_code == 404:
                logger.warning(
                    "reddit_signal: u/%s returned 404 (private/banned/deleted) -- skipping",
                    username,
                )
                return None

            if resp.status_code in (429, 503):
                msg = f"HTTP {resp.status_code} u/{username}/submitted (attempt {attempt + 1}/3)"
                logger.warning("reddit_signal: %s -- backing off %.0fs", msg, backoff)
                _write_stale_alert(
                    "reddit_wsb",
                    f"HTTP {resp.status_code} u/{username}/submitted",
                )
                _update_health("error", f"HTTP {resp.status_code}")
                time.sleep(backoff)
                backoff *= 2
                continue

            logger.warning(
                "reddit_signal: HTTP %d for u/%s/submitted",
                resp.status_code, username,
            )
            _update_health("error", f"HTTP {resp.status_code}")
            return None

        except requests.RequestException as exc:
            logger.warning(
                "reddit_signal: network error u/%s/submitted (attempt %d/3): %s",
                username, attempt + 1, exc,
            )
            _update_health("error", str(exc))
            if attempt < 2:
                time.sleep(backoff)
                backoff *= 2
            else:
                return None

    return None  # exhausted retries


# ---------------------------------------------------------------------------
# Signal health wrapper
# ---------------------------------------------------------------------------
def _update_health(status: str, error: Optional[str] = None) -> None:
    """Thin wrapper around signal_health.update_signal_health -- never raises."""
    try:
        from signal_health import update_signal_health  # local import avoids circular
        update_signal_health("reddit_wsb", status, error)
    except Exception as exc:
        logger.debug("reddit_signal: signal_health update failed: %s", exc)


# ---------------------------------------------------------------------------
# Per-ticker source template
# ---------------------------------------------------------------------------
def _new_sources_template() -> Dict[str, int]:
    """Per-ticker source-count template covering every configured subreddit and
    every EQUITY monitored user profile.  Built dynamically from _SUBREDDITS and
    _USER_PROFILES so adding a subreddit or an equity user profile automatically
    gets its own source counter -- no hardcoded keys to fall out of sync.
    Forex users do not feed the equity aggregation, so they are excluded."""
    tmpl: Dict[str, int] = {sub: 0 for sub in _SUBREDDITS}
    for _cfg in _USER_PROFILES.values():
        if _cfg.get("asset_class", "equity") == "forex":
            continue
        tmpl[_cfg["source_key"]] = 0
    return tmpl


# ---------------------------------------------------------------------------
# Forex currency-pair extraction (OANDA notation)
# ---------------------------------------------------------------------------
# Currency / metal codes recognised in posts. Pair detection requires BOTH
# halves to be in this set, which keeps false positives near zero (a bare
# 3-letter uppercase token never emits a pair on its own).
_FX_CCY = frozenset({
    "USD", "EUR", "GBP", "JPY", "AUD", "CAD", "CHF", "NZD",   # majors
    "XAU", "XAG",                                             # precious metals
    "CNH", "CNY", "HKD", "SGD", "SEK", "NOK", "DKK", "MXN",   # common crosses
    "ZAR", "TRY", "PLN", "HUF", "CZK", "INR", "KRW", "THB",
})

# Instruments actually tradable on our live OANDA account. Mirrors
# forex_bot.INSTRUMENTS (majors + metals). Used to normalise a detected pair to
# its canonical OANDA direction (e.g. USD/EUR -> EUR_USD). Kept as a local copy
# to avoid importing forex_bot (which pulls in the broker); a drift test asserts
# the two stay in sync.
_OANDA_TRADABLE = frozenset({
    "XAU_USD", "EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD",
    "USD_CAD", "USD_CHF", "NZD_USD", "XAG_USD",
})

# Separator form on an uppercased copy: EUR/USD, eur-usd, XAU_USD, GBP / JPY.
_FX_SEP_RE    = re.compile(r"\b([A-Z]{3})\s*[/\-_]\s*([A-Z]{3})\b")
# Concatenated 6-letter form on the original text (uppercase only): EURUSD.
_FX_CONCAT_RE = re.compile(r"\b([A-Z]{3})([A-Z]{3})\b")
# Metal aliases / lone metal codes -> USD-quoted metal instruments.
_GOLD_RE   = re.compile(r"\bGOLD\b", re.IGNORECASE)
_SILVER_RE = re.compile(r"\bSILVER\b", re.IGNORECASE)
_XAU_RE    = re.compile(r"\bXAU\b")
_XAG_RE    = re.compile(r"\bXAG\b")


def _normalize_oanda(base: str, quote: str) -> Optional[str]:
    """Map a detected (base, quote) pair to OANDA notation, normalising to the
    tradable direction when the inverse is the listed instrument. Returns None
    if either leg is not a recognised currency/metal code or the pair is
    degenerate (same code both sides)."""
    base, quote = base.upper(), quote.upper()
    if base == quote or base not in _FX_CCY or quote not in _FX_CCY:
        return None
    inst = f"{base}_{quote}"
    if inst in _OANDA_TRADABLE:
        return inst
    inverse = f"{quote}_{base}"
    if inverse in _OANDA_TRADABLE:
        return inverse           # normalise USD/EUR -> EUR_USD
    return inst                  # valid pair, just not on our account


def _extract_forex_pairs(title: str, selftext: str) -> List[str]:
    """Extract currency pairs from a post and return them in OANDA notation
    (e.g. ['EUR_USD', 'GBP_JPY', 'XAU_USD']), deduplicated and sorted.

    Recognises EUR/USD, eur-usd, XAU_USD, EURUSD, lone XAU/XAG, and the words
    gold/silver. Bare lone currency codes (e.g. a stray "USD") do not emit a
    pair on their own."""
    text  = f"{title} {selftext}"
    upper = text.upper()
    found: set = set()

    # Separator form (case-insensitive via the uppercased copy).
    for base, quote in _FX_SEP_RE.findall(upper):
        inst = _normalize_oanda(base, quote)
        if inst:
            found.add(inst)

    # Concatenated 6-letter form -- run on the ORIGINAL text so only deliberate
    # uppercase cashtag-style tokens (EURUSD) match, not lowercased prose.
    for base, quote in _FX_CONCAT_RE.findall(text):
        inst = _normalize_oanda(base, quote)
        if inst:
            found.add(inst)

    # Metals: words and lone metal codes both map to the USD-quoted instrument.
    if _GOLD_RE.search(text) or _XAU_RE.search(upper):
        found.add("XAU_USD")
    if _SILVER_RE.search(text) or _XAG_RE.search(upper):
        found.add("XAG_USD")

    return sorted(found)


# ---------------------------------------------------------------------------
# Monitored-user new-post capture (logs/reddit_signals.log)
# ---------------------------------------------------------------------------
def _load_user_seen() -> Dict[str, List[str]]:
    """Return the per-user seen-post-id cache (username -> list of post ids).
    Empty dict if the file is missing or unreadable."""
    try:
        if os.path.exists(_USER_SEEN_PATH):
            with open(_USER_SEEN_PATH, "r", encoding="utf-8") as fh:
                doc = json.load(fh)
            if isinstance(doc, dict):
                return {k: list(v) for k, v in doc.items() if isinstance(v, list)}
    except Exception as exc:
        logger.debug("reddit_signal: user-seen cache read failed: %s", exc)
    return {}


def _save_user_seen(seen: Dict[str, List[str]]) -> None:
    try:
        os.makedirs(os.path.dirname(_USER_SEEN_PATH), exist_ok=True)
        with open(_USER_SEEN_PATH, "w", encoding="utf-8") as fh:
            json.dump(seen, fh, indent=2)
    except OSError as exc:
        logger.warning("reddit_signal: user-seen cache write failed: %s", exc)


def _write_user_post_log(
    username: str,
    subreddit: str,
    created_utc: float,
    symbols: List[str],
    title: str,
    body: str,
    log_path: str,
    label: str = "symbols",
) -> None:
    """Append one human-readable, greppable line per new monitored-user post to
    `log_path`.  `label` names the symbol field ("tickers" for equity, "pairs"
    for forex).  Never raises."""
    try:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        ts = datetime.now(timezone.utc).isoformat()
        try:
            created_iso = datetime.fromtimestamp(
                float(created_utc), timezone.utc
            ).isoformat() if created_utc else "?"
        except (OverflowError, OSError, ValueError):
            created_iso = "?"
        syms = ",".join(symbols) if symbols else "-"
        clean_title = " ".join(title.split())[:200]
        clean_body  = " ".join(body.split())[:_USER_BODY_CHARS]
        line = (
            f"{ts} [reddit-user] u/{username} r/{subreddit} "
            f"posted={created_iso} {label}=[{syms}] "
            f'title="{clean_title}" body="{clean_body}"\n'
        )
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError as exc:
        logger.warning("reddit_signal: user-post log write failed: %s", exc)


def _log_new_user_posts(
    username: str,
    posts: List[dict],
    extract_fn,
    seen: Dict[str, List[str]],
    log_path: str = _USER_POST_LOG,
    label: str = "symbols",
) -> int:
    """Log monitored-user posts not previously recorded.

    For each not-yet-seen post within the _MAX_POST_AGE_HOURS window, write a
    line to `log_path` capturing title, body[:500], subreddit, timestamp, and
    the symbols returned by ``extract_fn(title, selftext)`` (equity tickers or
    OANDA forex pairs).  Mutates `seen[username]` so each post is recorded once
    (bounded to the most-recent _USER_SEEN_MAX ids).

    Returns the number of post ids newly added to the seen cache (0 means
    nothing changed and the caller can skip persisting the cache).  Posts older
    than the age window are still marked seen so they are not re-evaluated, but
    they are not written to the log.
    """
    prior = seen.get(username, [])
    user_seen = set(prior)
    newly: List[str] = []
    for post in posts:
        pid = post.get("id") or post.get("name")
        if not pid or pid in user_seen:
            continue
        created_utc = float(post.get("created_utc") or 0)
        within_window = _age_hours(created_utc) <= _MAX_POST_AGE_HOURS
        if within_window:
            title     = str(post.get("title", "") or "")
            selftext  = str(post.get("selftext", "") or "")
            subreddit = str(post.get("subreddit", "") or "")
            symbols   = extract_fn(title, selftext)
            _write_user_post_log(
                username, subreddit, created_utc, symbols, title, selftext,
                log_path, label,
            )
        user_seen.add(pid)
        newly.append(pid)
    if newly:
        # Keep the most-recent ids; `prior` is oldest-first and `posts` arrive
        # newest-first, so appending newly preserves a rough recency order.
        seen[username] = (prior + newly)[-_USER_SEEN_MAX:]
    return len(newly)


# ---------------------------------------------------------------------------
# Core aggregation
# ---------------------------------------------------------------------------
def _aggregate_posts(universe: frozenset) -> Tuple[dict, bool]:
    """
    Fetch and aggregate posts from all configured subreddits.
    Returns the completed ticker_signals dict (unsorted).
    """
    accum: Dict[str, dict] = {}
    any_success = False
    # Per-post capture cache for monitored user profiles (new-post logging).
    seen = _load_user_seen()
    user_seen_dirty = 0

    for sub_name, sub_cfg in _SUBREDDITS.items():
        sub_weight = sub_cfg["weight"]
        for sort_endpoint in sub_cfg["sorts"]:
            posts = _fetch_reddit_json(sub_name, sort_endpoint)
            if posts is None:
                logger.warning(
                    "reddit_signal: r/%s/%s fetch failed -- skipping",
                    sub_name, sort_endpoint,
                )
                continue

            any_success = True
            logger.info(
                "reddit_signal: r/%s/%s returned %d posts",
                sub_name, sort_endpoint, len(posts),
            )

            for post in posts:
                created_utc = float(post.get("created_utc") or 0)
                if _age_hours(created_utc) > _MAX_POST_AGE_HOURS:
                    continue

                title    = str(post.get("title",    "") or "")
                selftext = str(post.get("selftext",  "") or "")
                score    = int(post.get("score",     0)  or 0)
                up_ratio = float(post.get("upvote_ratio", 0.5) or 0.5)
                flair    = str(post.get("link_flair_text", "") or "")
                is_dd    = "dd" in flair.lower() or "due diligence" in flair.lower()

                flair_mult = _flair_multiplier(flair)
                sentiment  = _post_sentiment(up_ratio, score)
                tickers    = _extract_tickers(title, selftext, universe)

                for ticker in tickers:
                    if ticker not in accum:
                        accum[ticker] = {
                            "mentions":         0.0,
                            "raw_mentions":     0,
                            "_sentiment_sum":   0.0,
                            "_sentiment_count": 0,
                            "top_post_score":   0,
                            "has_dd":           False,
                            "sources": _new_sources_template(),
                        }

                    entry = accum[ticker]
                    entry["mentions"]         += sub_weight * flair_mult
                    entry["raw_mentions"]     += 1
                    entry["_sentiment_sum"]   += sentiment
                    entry["_sentiment_count"] += 1
                    entry["top_post_score"]    = max(entry["top_post_score"], score)
                    if is_dd:
                        entry["has_dd"] = True
                    if sub_name in entry["sources"]:
                        entry["sources"][sub_name] += 1

    # ------------------------------------------------------------------
    # User-profile sources
    # ------------------------------------------------------------------
    for username, user_cfg in _USER_PROFILES.items():
        asset_class = user_cfg.get("asset_class", "equity")
        posts = _fetch_user_submitted(username)
        if posts is None:
            logger.warning(
                "reddit_signal: u/%s fetch returned None -- skipping user profile",
                username,
            )
            continue

        any_success = True
        logger.info(
            "reddit_signal: u/%s/submitted returned %d posts (%s)",
            username, len(posts), asset_class,
        )

        # --- Forex account: currency-pair capture only --------------------
        # Extract pairs in OANDA notation and log to the forex signal path.
        # Forex users do NOT feed the equity ticker aggregation.
        if asset_class == "forex":
            try:
                user_seen_dirty += _log_new_user_posts(
                    username, posts, _extract_forex_pairs, seen,
                    log_path=user_cfg.get("log_path", _FOREX_REDDIT_LOG),
                    label="pairs",
                )
            except Exception as exc:
                logger.debug(
                    "reddit_signal: forex user-post logging failed for u/%s: %s",
                    username, exc,
                )
            continue

        # --- Equity account: log to reddit_signals.log + feed aggregation -
        user_weight = user_cfg["weight"]
        source_key  = user_cfg["source_key"]
        try:
            user_seen_dirty += _log_new_user_posts(
                username, posts,
                lambda t, b: _extract_tickers(t, b, universe), seen,
                log_path=_USER_POST_LOG, label="tickers",
            )
        except Exception as exc:
            logger.debug(
                "reddit_signal: user-post logging failed for u/%s: %s", username, exc
            )

        for post in posts:
            created_utc = float(post.get("created_utc") or 0)
            if _age_hours(created_utc) > _MAX_POST_AGE_HOURS:
                continue

            title    = str(post.get("title",    "") or "")
            selftext = str(post.get("selftext",  "") or "")
            score    = int(post.get("score",     0)  or 0)
            up_ratio = float(post.get("upvote_ratio", 0.5) or 0.5)
            flair    = str(post.get("link_flair_text", "") or "")
            is_dd    = "dd" in flair.lower() or "due diligence" in flair.lower()

            flair_mult = _flair_multiplier(flair)
            sentiment  = _post_sentiment(up_ratio, score)
            tickers    = _extract_tickers(title, selftext, universe)

            for ticker in tickers:
                if ticker not in accum:
                    accum[ticker] = {
                        "mentions":         0.0,
                        "raw_mentions":     0,
                        "_sentiment_sum":   0.0,
                        "_sentiment_count": 0,
                        "top_post_score":   0,
                        "has_dd":           False,
                        "sources":          _new_sources_template(),
                    }

                entry = accum[ticker]
                entry["mentions"]         += user_weight * flair_mult
                entry["raw_mentions"]     += 1
                entry["_sentiment_sum"]   += sentiment
                entry["_sentiment_count"] += 1
                entry["top_post_score"]    = max(entry["top_post_score"], score)
                if is_dd:
                    entry["has_dd"] = True
                if source_key in entry["sources"]:
                    entry["sources"][source_key] += 1

    if user_seen_dirty:
        _save_user_seen(seen)

    if any_success:
        _update_health("ok")

    result: dict = {}
    for ticker, entry in accum.items():
        n        = entry["_sentiment_count"]
        avg_sent = round(entry["_sentiment_sum"] / n, 4) if n > 0 else 0.0
        mentions = round(entry["mentions"], 2)
        result[ticker] = {
            "mentions":        mentions,
            "raw_mentions":    entry["raw_mentions"],
            "avg_sentiment":   avg_sent,
            "top_post_score":  entry["top_post_score"],
            "has_dd":          entry["has_dd"],
            "signal_strength": round(mentions * avg_sent, 4),
            "sources":         entry["sources"],
        }

    # Return any_success so the caller can distinguish a genuine total outage
    # (no source responded) from a legitimately quiet result (sources responded
    # but no watchlist ticker was mentioned). Conflating the two made a quiet
    # night fall back to stale cache and suppressed the outage alert.
    return result, any_success


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def get_reddit_signals(
    *,
    force_refresh: bool = False,
    universe: Optional[frozenset] = None,
) -> dict:
    """
    Return ticker mention signals from Reddit/WSB.

    Served from 15-minute disk cache unless force_refresh=True.
    On fetch failure, returns the most recent stale cache (or {} if none).

    Also writes:
      - data/reddit_wsb_cache.json          (updated cache)
      - reports/reddit_signals_<date>.json  (daily snapshot)

    Parameters
    ----------
    force_refresh : bool
        Bypass the TTL cache and re-fetch from Reddit.
    universe : frozenset | None
        Ticker set to match against.  Defaults to module-level _UNIVERSE.

    Returns
    -------
    dict
        {ticker: {mentions, raw_mentions, avg_sentiment, top_post_score,
                  has_dd, signal_strength, sources}}
        Sorted by signal_strength descending.
    """
    if not force_refresh:
        cached = _load_cache()
        if cached is not None:
            logger.debug("reddit_signal: returning cached result (%d tickers)", len(cached))
            return cached

    live_universe = universe if universe is not None else _UNIVERSE
    raw, any_success = _aggregate_posts(live_universe)

    if not any_success:
        # Genuine total outage: no source responded. Surface it and fall back to
        # the last known result rather than masquerading as "no signals".
        logger.warning("reddit_signal: all subreddit/user fetches failed -- returning stale cache")
        _write_stale_alert("reddit_wsb", "all sources failed (no successful fetch)")
        stale = _load_stale_cache()
        if stale:
            return stale
        return {}

    if not raw:
        # Sources responded but no watchlist ticker was mentioned — a valid quiet
        # result, NOT a failure. Cache it so the heartbeat stays fresh.
        logger.info("reddit_signal: fetch ok, no watchlist mentions this cycle")
        _save_cache({})
        return {}

    sorted_result = dict(
        sorted(raw.items(), key=lambda kv: kv[1]["signal_strength"], reverse=True)
    )

    _save_cache(sorted_result)
    _save_daily_report(sorted_result)

    logger.info(
        "reddit_signal: fetch complete -- %d tickers found, top: %s",
        len(sorted_result),
        list(sorted_result.keys())[:5],
    )
    return sorted_result


def _save_daily_report(signals: dict) -> None:
    """Save a timestamped JSON snapshot to reports/reddit_signals_<date>.json."""
    try:
        os.makedirs(_REPORTS_DIR, exist_ok=True)
        today_str = date.today().isoformat()
        path      = os.path.join(_REPORTS_DIR, f"reddit_signals_{today_str}.json")
        report    = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "ticker_count":  len(signals),
            "signals":       signals,
        }
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2, default=str)
        logger.info("reddit_signal: daily report -> %s", path)
    except OSError as exc:
        logger.warning("reddit_signal: daily report write failed: %s", exc)


# ---------------------------------------------------------------------------
# CLI helper
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import sys
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )
    signals = get_reddit_signals(force_refresh=True)
    if not signals:
        print("No Reddit signals retrieved.")
        sys.exit(1)

    print(f"\nReddit/WSB signals -- top 20 (of {len(signals)} tickers)\n")
    print(f"  {'TICKER':<8}  {'STRENGTH':>8}  {'MENTIONS':>8}  {'RAW':>4}  "
          f"{'SENTIMENT':>9}  {'TOP_SCORE':>9}  {'DD':>3}  SOURCES")
    print(f"  {'-'*8}  {'-'*8}  {'-'*8}  {'-'*4}  {'-'*9}  {'-'*9}  {'-'*3}  {'-'*25}")
    for ticker, sig in list(signals.items())[:20]:
        srcs    = sig["sources"]
        src_str = (
            f"wsb={srcs.get('wallstreetbets', 0)} "
            f"inv={srcs.get('investing', 0)} "
            f"stk={srcs.get('stocks', 0)} "
            f"tma={srcs.get('user_themarketanalyst', 0)}"
        )
        dd_flag = "Y" if sig["has_dd"] else " "
        print(
            f"  {ticker:<8}  {sig['signal_strength']:>8.4f}  "
            f"{sig['mentions']:>8.2f}  {sig['raw_mentions']:>4}  "
            f"{sig['avg_sentiment']:>9.4f}  {sig['top_post_score']:>9}  "
            f"{dd_flag:>3}  {src_str}"
        )
    sys.exit(0)


__all__ = ["get_reddit_signals", "_build_ticker_universe", "_UNIVERSE"]
