"""
data_sources/bluesky_sentinel.py - Overnight geopolitical signal reader (Bluesky).

Part of the N-027 overnight macro response system. Polls Bluesky's public AT
Protocol search for geopolitical / conflict signals during the 16:00-08:55 ET
window when the live swing bot is dark, scores each post for credibility, and
returns the ranked hits for `overnight_scanner.py` to correlate against ADS-B
military-flight anomalies and XAU_USD price action.

HOST NOTE: this module uses `api.bsky.app`, NOT `public.api.bsky.app`. As of
2026-06 the `public.` alias returns HTTP 403 (a WAF block page) on
`app.bsky.feed.searchPosts` while still serving other endpoints. The canonical
`api.bsky.app` AppView host serves search unauthenticated. See
`bluesky_reader.py` for the full write-up. Do NOT revert the host - search will
silently go dark again.

Read-only and unauthenticated - public search and getProfile need no
credentials. Strictly no X/Twitter as a source (architectural exclusion - see
`bluesky_reader.py`); there is no fallback to it here.

Public surface:
    fetch_bluesky_geosignals(max_posts=200) -> list[dict]

Return shape per signal (sorted by credibility descending):
    {
        "uri":          str,
        "author":       str,          # handle
        "text":         str,          # ASCII-normalised, truncated to 500 chars
        "created_at":   str,          # ISO8601 from the post record
        "credibility":  float,        # 0.0 - 1.0
        "geo_keywords": list[str],    # matched conflict-zone cities + "coordinates"
        "level":        str,          # "HIGH_CONFIDENCE" | "SIGNAL" | "NONE"
    }

Credibility scoring (capped at 1.0):
    follower_count >= 5000                      -> +0.4
    repost_count   >= 10                        -> +0.2
    like_count     >= 25                        -> +0.1
    text has lat/lon OR known conflict city     -> +0.2
    author.viewer.following is True             -> +0.1

Levels:  credibility >= 0.5 -> "SIGNAL";  >= 0.7 -> "HIGH_CONFIDENCE".

Failure model: every network helper returns its empty value on HTTP / parse /
timeout error. A full-failure cycle (all queries dark) falls back to the most
recent cached result regardless of TTL, so a transient outage does not blind
the overnight scanner.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CACHE_PATH = os.path.join(_REPO_ROOT, "data", "bluesky_geosignal_cache.json")
_ALERTS_LOG = os.path.join(_REPO_ROOT, "logs", "alerts.log")
_CACHE_TTL_SECONDS = 900  # 15 minutes


def _write_stale_alert(reason: str) -> None:
    """Append a SIGNAL_SOURCE_STALE WARNING to logs/alerts.log.

    A dark source must be observable within one scan cycle (CLAUDE.md standing
    rule). Without this, a total outage with a cold/missing cache returns an
    empty signal list that downstream cannot distinguish from a genuinely quiet
    night — a silent blind spot.
    """
    try:
        os.makedirs(os.path.dirname(_ALERTS_LOG), exist_ok=True)
        ts = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
        with open(_ALERTS_LOG, "a", encoding="utf-8") as fh:
            fh.write(
                f"{ts} [WARNING] SIGNAL_SOURCE_STALE: bluesky_sentinel ({reason})\n"
            )
    except OSError:
        pass

_BASE_URL = "https://api.bsky.app/xrpc"
_USER_AGENT = "BattureBot/1.0 (+overnight-macro)"
_HTTP_TIMEOUT = 15
_PER_QUERY_LIMIT = 25

# Credibility thresholds.
SIGNAL_THRESHOLD = 0.5
HIGH_CONFIDENCE_THRESHOLD = 0.7

# Max getProfile lookups per cycle (follower enrichment is bounded). Only posts
# that already score >= ENRICH_BASE_THRESHOLD without the follower component can
# possibly cross HIGH_CONFIDENCE once the +0.4 follower bonus is applied, so we
# only enrich those - this keeps quiet nights at near-zero extra HTTP traffic.
_MAX_PROFILE_LOOKUPS = 50
_ENRICH_BASE_THRESHOLD = 0.3

QUERIES: List[str] = [
    "airstrike OR missile OR explosion lang:en",
    "escalation Iran OR Israel OR Saudi OR Yemen lang:en",
    "gold spike OR oil spike",
    "military conflict breaking lang:en",
    "OSINT ukraine OR russia OR taiwan lang:en",
]

# Known conflict-zone cities / chokepoints. Lowercase; matched on word
# boundaries so short names (e.g. "aden") do not false-positive inside other
# words (e.g. "garden"). Multi-word entries are matched verbatim.
CONFLICT_LOCATIONS: List[str] = [
    "kyiv", "kharkiv", "odesa", "donetsk", "mariupol", "bakhmut", "zaporizhzhia",
    "tel aviv", "jerusalem", "gaza", "rafah", "haifa", "ashkelon",
    "beirut", "tehran", "isfahan", "natanz", "riyadh", "jeddah", "dhahran",
    "sanaa", "hodeidah", "aden", "damascus", "aleppo", "baghdad", "erbil",
    "taipei", "kaohsiung", "kinmen", "khartoum", "port sudan",
    "strait of hormuz", "hormuz", "red sea", "bab el-mandeb", "suez",
    "taiwan strait", "south china sea",
]

# Build a single alternation regex, longest-first so multi-word locations win.
_LOCATION_RE = re.compile(
    r"\b(?:" + "|".join(
        re.escape(loc) for loc in sorted(CONFLICT_LOCATIONS, key=len, reverse=True)
    ) + r")\b",
    re.IGNORECASE,
)

# Decimal lat/lon pair, e.g. "31.5, 34.45" or "50.45 / -30.52", optionally with
# N/S/E/W hemisphere suffixes.
_COORD_RE = re.compile(
    r"[-+]?\d{1,3}\.\d+\s*[NSns]?\s*[,/ ]\s*[-+]?\d{1,3}\.\d+\s*[EWew]?"
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _ascii(text: Optional[str]) -> str:
    """Normalise to ASCII so the JSON cache stays portable across the mount."""
    if not text:
        return ""
    try:
        return text.encode("ascii", "backslashreplace").decode("ascii")
    except Exception:
        return ""


def _http_get_json(url: str) -> Optional[Dict]:
    """GET a JSON payload. Returns the parsed dict on 200, else None."""
    req = urllib.request.Request(url, headers={
        "User-Agent": _USER_AGENT,
        "Accept": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
            body = resp.read()
    except urllib.error.HTTPError as e:
        logger.warning("bluesky_sentinel: HTTP %s on %s", e.code, url)
        return None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        logger.warning("bluesky_sentinel: network error on %s: %s", url, e)
        return None
    try:
        return json.loads(body.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as e:
        logger.warning("bluesky_sentinel: JSON parse error on %s: %s", url, e)
        return None


def _search(query: str, limit: int = _PER_QUERY_LIMIT) -> List[Dict]:
    """Return raw AT Protocol post objects for `query` ([] on any error)."""
    if not query:
        return []
    url = (
        f"{_BASE_URL}/app.bsky.feed.searchPosts"
        f"?q={urllib.parse.quote(query)}&limit={int(limit)}"
    )
    payload = _http_get_json(url)
    if not payload:
        return []
    posts = payload.get("posts") or []
    return [p for p in posts if isinstance(p, dict)]


def _get_followers(handle: str) -> Optional[int]:
    """Fetch followersCount for `handle` via getProfile. None on error."""
    if not handle:
        return None
    url = (
        f"{_BASE_URL}/app.bsky.actor.getProfile"
        f"?actor={urllib.parse.quote(handle)}"
    )
    payload = _http_get_json(url)
    if not payload:
        return None
    try:
        return int(payload.get("followersCount", 0) or 0)
    except (TypeError, ValueError):
        return None


def _geo_keywords(text: str) -> List[str]:
    """Return matched conflict-zone locations plus 'coordinates' if a lat/lon
    pair is present. Deduplicated, lowercase."""
    if not text:
        return []
    found = []
    for m in _LOCATION_RE.findall(text):
        loc = m.lower()
        if loc not in found:
            found.append(loc)
    if _COORD_RE.search(text):
        found.append("coordinates")
    return found


def _extract(post: Dict) -> Dict:
    """Flatten the raw post into the fields the scorer needs."""
    author = post.get("author") or {}
    record = post.get("record") or {}
    viewer = author.get("viewer") or {}
    text = record.get("text", "") or ""
    return {
        "uri":        post.get("uri", "") or "",
        "handle":     author.get("handle", "") or "",
        "text":       text,
        "created_at": record.get("createdAt") or post.get("indexedAt") or "",
        "reposts":    int(post.get("repostCount", 0) or 0),
        "likes":      int(post.get("likeCount", 0) or 0),
        "following":  bool(viewer.get("following")),
        # followersCount is rarely present on the search ProfileViewBasic; kept
        # as a defensive default and overridden by bounded getProfile lookups.
        "followers":  int(author.get("followersCount", 0) or 0),
        "geo":        _geo_keywords(text),
    }


def _base_score(item: Dict) -> float:
    """Credibility excluding the follower component (used to pick enrich set)."""
    score = 0.0
    if item["reposts"] >= 10:
        score += 0.2
    if item["likes"] >= 25:
        score += 0.1
    if item["geo"]:
        score += 0.2
    if item["following"]:
        score += 0.1
    return score


def _final_score(item: Dict) -> float:
    score = _base_score(item)
    if item["followers"] >= 5000:
        score += 0.4
    return round(min(score, 1.0), 3)


def _level(credibility: float) -> str:
    if credibility >= HIGH_CONFIDENCE_THRESHOLD:
        return "HIGH_CONFIDENCE"
    if credibility >= SIGNAL_THRESHOLD:
        return "SIGNAL"
    return "NONE"


def _enrich_followers(items: List[Dict]) -> None:
    """In-place: fetch followersCount for the highest-base-score posts so the
    +0.4 follower bonus can actually fire. Bounded by _MAX_PROFILE_LOOKUPS and
    deduplicated by handle within the cycle."""
    candidates = [it for it in items if _base_score(it) >= _ENRICH_BASE_THRESHOLD]
    candidates.sort(key=_base_score, reverse=True)

    resolved: Dict[str, int] = {}
    for it in candidates:
        if len(resolved) >= _MAX_PROFILE_LOOKUPS:
            break
        handle = it["handle"]
        if not handle:
            continue
        if handle not in resolved:
            followers = _get_followers(handle)
            if followers is None:
                continue
            resolved[handle] = followers
        it["followers"] = resolved[handle]


def _load_fresh_cache() -> Optional[List[Dict]]:
    """Return cached signals if the entry is within TTL, else None."""
    try:
        if not os.path.exists(_CACHE_PATH):
            return None
        with open(_CACHE_PATH, "r", encoding="utf-8") as f:
            cache = json.load(f)
        ts = float(cache.get("ts", 0))
        if time.time() - ts > _CACHE_TTL_SECONDS:
            return None
        signals = cache.get("signals")
        return signals if isinstance(signals, list) else None
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return None


def _load_stale_cache() -> List[Dict]:
    """Return the cached signals regardless of TTL (network-failure fallback)."""
    try:
        if not os.path.exists(_CACHE_PATH):
            return []
        with open(_CACHE_PATH, "r", encoding="utf-8") as f:
            cache = json.load(f)
        signals = cache.get("signals")
        return signals if isinstance(signals, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _save_cache(signals: List[Dict]) -> None:
    try:
        os.makedirs(os.path.dirname(_CACHE_PATH), exist_ok=True)
        with open(_CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump({"ts": time.time(), "signals": signals}, f)
    except OSError as e:
        logger.warning("bluesky_sentinel: cache write failed: %s", e)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def fetch_bluesky_geosignals(max_posts: int = 200) -> List[Dict]:
    """Search Bluesky for geopolitical signals, score credibility, and return
    the ranked hits (highest credibility first). See module docstring for the
    return shape and scoring rules."""
    cached = _load_fresh_cache()
    if cached is not None:
        logger.debug("bluesky_sentinel: serving %d cached signals", len(cached))
        return cached

    # Collect + dedupe raw posts by URI across the query set.
    raw_by_uri: Dict[str, Dict] = {}
    for query in QUERIES:
        for post in _search(query):
            uri = post.get("uri")
            if uri and uri not in raw_by_uri:
                raw_by_uri[uri] = post
                if len(raw_by_uri) >= max_posts:
                    break
        if len(raw_by_uri) >= max_posts:
            break

    if not raw_by_uri:
        # Total outage - fall back to last known result rather than going blind.
        stale = _load_stale_cache()
        if stale:
            logger.warning(
                "bluesky_sentinel: all queries empty - returning %d stale signals",
                len(stale),
            )
        else:
            # Cold/missing cache: surface the dark source instead of returning an
            # empty list that reads downstream as "no geopolitical signals".
            logger.error(
                "bluesky_sentinel: all queries empty and no cache - source is dark"
            )
            _write_stale_alert("all queries returned empty and no cache available")
        return stale

    items = [_extract(p) for p in raw_by_uri.values()]
    _enrich_followers(items)

    signals: List[Dict] = []
    for it in items:
        cred = _final_score(it)
        signals.append({
            "uri":          _ascii(it["uri"]),
            "author":       _ascii(it["handle"]),
            "text":         _ascii(it["text"])[:500],
            "created_at":   _ascii(it["created_at"]),
            "credibility":  cred,
            "geo_keywords": it["geo"],
            "level":        _level(cred),
        })

    signals.sort(key=lambda s: s["credibility"], reverse=True)

    high = sum(1 for s in signals if s["level"] == "HIGH_CONFIDENCE")
    top = signals[0]["credibility"] if signals else 0.0
    logger.info(
        "bluesky_sentinel: %d posts scored, %d HIGH_CONFIDENCE, top credibility %.2f",
        len(signals), high, top,
    )

    _save_cache(signals)
    return signals


__all__ = [
    "fetch_bluesky_geosignals",
    "QUERIES",
    "CONFLICT_LOCATIONS",
    "SIGNAL_THRESHOLD",
    "HIGH_CONFIDENCE_THRESHOLD",
]


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    results = fetch_bluesky_geosignals()
    print(f"Fetched {len(results)} geo-signals")
    for sig in results[:10]:
        print(f"  [{sig['level']:15s}] {sig['credibility']:.2f} @{sig['author']}: "
              f"{sig['text'][:80]} {sig['geo_keywords']}")
