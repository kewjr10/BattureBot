"""
bluesky_reader.py — Read-only Bluesky AT Protocol client for the macro layer.

Used by the ceasefire-confirmation scoring algorithm to corroborate Tier 2/3
signals with social posts from credible journalist/outlet accounts. Strictly
read-only and unauthenticated — only the public `api.bsky.app` AppView
endpoints are touched, so no credentials live in the repo.

NOTE: host is `api.bsky.app`, NOT `public.api.bsky.app`. As of 2026-06 the
`public.` alias started returning a 403 WAF block page for
`app.bsky.feed.searchPosts` (while still serving getAuthorFeed). The canonical
`api.bsky.app` AppView host serves both endpoints unauthenticated. Do not
revert to the `public.` host — search will silently go dark again.

Bluesky is the ONLY social platform admitted into ceasefire scoring. X/Twitter
is excluded by architectural decision (see data/ceasefire_sources.json ->
_excluded_platforms) — its misinformation risk and verified-account collapse
make it unreliable as a confirmation signal. There is no X fallback path here;
do not add one.

Public surface:
    search_posts(query, limit=25, ttl_seconds=1800) -> list[dict]
    get_account_timeline(handle, limit=25, ttl_seconds=1800) -> list[dict]
    scan_accounts_for_keywords(handles, keywords, window_hours=6) -> dict
    check_ceasefire_bluesky(handles=None, window_hours=6) -> dict
    scan_curated_handles(sector, keywords, window_hours=6, ...) -> dict

Return shape per post:
    {text, author_handle, created_at, uri, likes, reposts}

Failure model: every fetch returns [] on HTTP error, JSON parse error, or
rate-limit (429). 429 also returns the cached payload if one exists. All
text is normalised to ASCII before being persisted to the JSON cache.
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
from datetime import datetime, timezone
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

_REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
_CACHE_DIR = os.path.join(_REPO_ROOT, "data")
_SEARCH_CACHE_PATH = os.path.join(_CACHE_DIR, "bluesky_search_cache.json")

_BASE_URL = "https://api.bsky.app/xrpc"
_USER_AGENT = "BattureBot/1.0 (+research)"
_HTTP_TIMEOUT = 15

DEFAULT_HANDLES: List[str] = ["bbc.com", "aljazeera.com", "reuters.com"]

CEASEFIRE_KEYWORDS: List[str] = [
    "ceasefire",
    "cease-fire",
    "peace deal",
    "agreement",
    "truce",
    "normalization",
    "strait reopened",
    "hormuz agreement",
]


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────
def _ascii(text: Optional[str]) -> str:
    if not text:
        return ""
    try:
        return text.encode("ascii", "backslashreplace").decode("ascii")
    except Exception:
        return ""


def _timeline_cache_path(handle: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", handle)
    return os.path.join(_CACHE_DIR, f"bluesky_timeline_{safe}.json")


def _load_cache(path: str, key: str, ttl_seconds: int) -> Optional[List[Dict]]:
    """
    Cache layout: {key: {ts: epoch, posts: [...]}}. Returns the posts list if
    the entry is fresh within ttl_seconds, else None.
    """
    try:
        if not os.path.exists(path):
            return None
        with open(path, "r", encoding="utf-8") as f:
            cache = json.load(f)
        if not isinstance(cache, dict):
            return None
        entry = cache.get(key)
        if not isinstance(entry, dict):
            return None
        ts = float(entry.get("ts", 0))
        if time.time() - ts > ttl_seconds:
            return None
        posts = entry.get("posts")
        if isinstance(posts, list):
            return posts
        return None
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return None


def _load_stale_cache(path: str, key: str) -> List[Dict]:
    """Return the cached posts list regardless of TTL — used on network failure."""
    try:
        if not os.path.exists(path):
            return []
        with open(path, "r", encoding="utf-8") as f:
            cache = json.load(f)
        entry = (cache or {}).get(key) or {}
        posts = entry.get("posts")
        return posts if isinstance(posts, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _save_cache(path: str, key: str, posts: List[Dict]) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        cache: Dict = {}
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    cache = json.load(f) or {}
                if not isinstance(cache, dict):
                    cache = {}
            except (OSError, json.JSONDecodeError):
                cache = {}
        cache[key] = {"ts": time.time(), "posts": posts}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cache, f)
    except OSError as e:
        logger.warning(f"bluesky_reader: cache write failed for {path}: {e}")


def _http_get_json(url: str) -> Optional[Dict]:
    """
    GET a JSON payload. Returns:
      - parsed dict on 200
      - {"_rate_limited": True} on 429 (caller substitutes cached payload)
      - None on any other failure
    """
    req = urllib.request.Request(url, headers={
        "User-Agent": _USER_AGENT,
        "Accept": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
            body = resp.read()
    except urllib.error.HTTPError as e:
        if e.code == 429:
            logger.warning(f"bluesky_reader: 429 rate-limited on {url}")
            return {"_rate_limited": True}
        logger.warning(f"bluesky_reader: HTTP {e.code} on {url}")
        try:
            import signal_health as _sh
            _sh.update_signal_health("bluesky", "error", f"HTTP {e.code}")
        except Exception:
            pass
        return None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        logger.warning(f"bluesky_reader: network error on {url}: {e}")
        try:
            import signal_health as _sh
            _sh.update_signal_health("bluesky", "error", str(e))
        except Exception:
            pass
        return None

    try:
        result = json.loads(body.decode("utf-8", errors="replace"))
        try:
            import signal_health as _sh
            _sh.update_signal_health("bluesky", "ok")
        except Exception:
            pass
        return result
    except json.JSONDecodeError as e:
        logger.warning(f"bluesky_reader: JSON parse error on {url}: {e}")
        try:
            import signal_health as _sh
            _sh.update_signal_health("bluesky", "error", f"JSON parse error: {e}")
        except Exception:
            pass
        return None


def _parse_created_at(raw: Optional[str]) -> Optional[float]:
    if not raw:
        return None
    try:
        candidate = raw.replace("Z", "+00:00")
        dt = datetime.fromisoformat(candidate)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except (ValueError, AttributeError):
        return None


def _normalise_post(post: Dict) -> Dict:
    """Flatten the AT Protocol post object into our canonical shape."""
    record = post.get("record") or {}
    author = post.get("author") or {}
    created_raw = record.get("createdAt") or post.get("indexedAt") or ""
    return {
        "text":          _ascii(record.get("text", ""))[:1000],
        "author_handle": _ascii(author.get("handle", "")),
        "created_at":    _ascii(created_raw),
        "created_ts":    _parse_created_at(created_raw),
        "uri":           _ascii(post.get("uri", "")),
        "likes":         int(post.get("likeCount", 0) or 0),
        "reposts":       int(post.get("repostCount", 0) or 0),
    }


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────
def search_posts(
    query: str,
    limit: int = 25,
    ttl_seconds: int = 1800,
) -> List[Dict]:
    """
    Search recent Bluesky posts for `query`. Empty list on any error.
    Cached at data/bluesky_search_cache.json with TTL.
    """
    if not query:
        return []
    cache_key = f"q={query}|limit={limit}"
    cached = _load_cache(_SEARCH_CACHE_PATH, cache_key, ttl_seconds)
    if cached is not None:
        return cached

    url = (
        f"{_BASE_URL}/app.bsky.feed.searchPosts"
        f"?q={urllib.parse.quote(query)}&limit={int(limit)}"
    )
    payload = _http_get_json(url)
    if payload is None:
        # Network / HTTP error -- serve stale cache rather than silent empty result.
        stale = _load_stale_cache(_SEARCH_CACHE_PATH, cache_key)
        if stale:
            logger.warning(
                f"bluesky_reader: search '{query}' network failure -- "
                f"returning {len(stale)} stale posts"
            )
        return stale
    if payload.get("_rate_limited"):
        return _load_stale_cache(_SEARCH_CACHE_PATH, cache_key)

    raw_posts = payload.get("posts") or []
    posts = [_normalise_post(p) for p in raw_posts if isinstance(p, dict)]
    _save_cache(_SEARCH_CACHE_PATH, cache_key, posts)
    logger.info(f"bluesky_reader: search '{query}' returned {len(posts)} posts")
    return posts


def get_account_timeline(
    handle: str,
    limit: int = 25,
    ttl_seconds: int = 1800,
) -> List[Dict]:
    """
    Fetch the most recent posts authored by `handle`. Empty list on error.
    Per-handle cache at data/bluesky_timeline_{handle}.json.
    """
    if not handle:
        return []
    cache_path = _timeline_cache_path(handle)
    cache_key = f"actor={handle}|limit={limit}"
    cached = _load_cache(cache_path, cache_key, ttl_seconds)
    if cached is not None:
        return cached

    url = (
        f"{_BASE_URL}/app.bsky.feed.getAuthorFeed"
        f"?actor={urllib.parse.quote(handle)}&limit={int(limit)}"
    )
    payload = _http_get_json(url)
    if payload is None:
        # Network / HTTP error -- serve stale cache rather than silent empty result.
        stale = _load_stale_cache(cache_path, cache_key)
        if stale:
            logger.warning(
                f"bluesky_reader: timeline @{handle} network failure -- "
                f"returning {len(stale)} stale posts"
            )
        return stale
    if payload.get("_rate_limited"):
        return _load_stale_cache(cache_path, cache_key)

    feed = payload.get("feed") or []
    posts: List[Dict] = []
    for item in feed:
        if not isinstance(item, dict):
            continue
        raw_post = item.get("post")
        if isinstance(raw_post, dict):
            posts.append(_normalise_post(raw_post))
    _save_cache(cache_path, cache_key, posts)
    logger.info(f"bluesky_reader: timeline @{handle} returned {len(posts)} posts")
    return posts


def scan_accounts_for_keywords(
    handles: List[str],
    keywords: List[str],
    window_hours: int = 6,
) -> Dict:
    """
    For each handle, fetch the timeline and filter for keyword matches whose
    created_at is within the last `window_hours`. Returns:
      {handle: [matched_posts...], total_matches: int}
    """
    if not handles or not keywords:
        return {"total_matches": 0}

    cutoff = time.time() - (window_hours * 3600)
    needles = [kw.lower() for kw in keywords if kw]
    result: Dict[str, List[Dict]] = {}
    total = 0

    for handle in handles:
        posts = get_account_timeline(handle)
        matches: List[Dict] = []
        for post in posts:
            ts = post.get("created_ts")
            if ts is None or ts < cutoff:
                continue
            text = post.get("text", "").lower()
            hit = [kw for kw in needles if kw in text]
            if hit:
                tagged = dict(post)
                tagged["matched_keywords"] = hit
                matches.append(tagged)
        result[handle] = matches
        total += len(matches)

    result["total_matches"] = total
    return result


def check_ceasefire_bluesky(
    handles: Optional[List[str]] = None,
    window_hours: int = 6,
) -> Dict:
    """
    Scan default + provided handles for ceasefire-related keywords. Returns
    the same shape as news_rss.check_ceasefire_mentions so the two results
    can be merged by the scoring layer.
    """
    merged: List[str] = list(DEFAULT_HANDLES)
    if handles:
        for h in handles:
            if h and h not in merged:
                merged.append(h)

    scan = scan_accounts_for_keywords(merged, CEASEFIRE_KEYWORDS, window_hours=window_hours)

    sources_confirming: List[str] = []
    by_handle: Dict[str, List[Dict]] = {}
    for handle in merged:
        matches = scan.get(handle, [])
        by_handle[handle] = matches
        if matches:
            sources_confirming.append(handle)

    result: Dict = dict(by_handle)
    result["total_count"] = int(scan.get("total_matches", 0))
    result["sources_confirming"] = sources_confirming
    result["fetched_at"] = datetime.now(timezone.utc).isoformat()
    return result


def scan_curated_handles(
    sector: str,
    keywords: List[str],
    window_hours: int = 6,
    *,
    min_credibility: float = 0.3,
    per_account_weight: float = 0.25,
    max_contribution: float = 0.5,
    accounts_path: Optional[str] = None,
) -> Dict:
    """
    Tier 3 ceasefire-confirmation scan using credibility-filtered Bluesky handles.
    """
    path = accounts_path or _social_accounts_path()
    accounts = _load_social_accounts(path)

    eligible: List[Dict] = []
    for acct in accounts:
        if not isinstance(acct, dict):
            continue
        if acct.get("platform") != "bluesky":
            continue
        handle = acct.get("handle")
        if not handle:
            continue
        scores = acct.get("credibility_scores") or {}
        try:
            cred = float(scores.get(sector, 0.0))
        except (TypeError, ValueError):
            cred = 0.0
        if cred > float(min_credibility):
            eligible.append({"handle": handle, "credibility": cred})

    per_handle_matches: Dict[str, List[Dict]] = {}
    sources_confirming: List[str] = []
    cutoff = time.time() - (window_hours * 3600)
    needles = [kw.lower() for kw in (keywords or []) if kw]
    total = 0

    for entry in eligible:
        handle = entry["handle"]
        posts = get_account_timeline(handle)
        matches: List[Dict] = []
        for post in posts:
            ts = post.get("created_ts")
            if ts is None or ts < cutoff:
                continue
            text = post.get("text", "").lower()
            hit = [kw for kw in needles if kw in text]
            if hit:
                tagged = dict(post)
                tagged["matched_keywords"] = hit
                tagged["account_credibility"] = entry["credibility"]
                matches.append(tagged)
        per_handle_matches[handle] = matches
        if matches:
            sources_confirming.append(handle)
            total += len(matches)

    raw_score = round(per_account_weight * len(sources_confirming), 4)
    tier3_score = round(min(raw_score, float(max_contribution)), 4)

    return {
        "sector":             sector,
        "eligible_handles":   eligible,
        "per_handle_matches": per_handle_matches,
        "sources_confirming": sources_confirming,
        "total_count":        total,
        "tier3_score":        tier3_score,
        "raw_score":          raw_score,
        "fetched_at":         datetime.now(timezone.utc).isoformat(),
        "excludes":           {"x_twitter": "X is not consulted -- Bluesky is the only social platform admitted to Tier 3."},
    }


def _default_strategic_queries(tier_filter: str = "critical") -> Dict[str, List[str]]:
    """
    Pull {location_id: [search_terms]} from the strategic-locations DB.
    Lazy import + fully defensive.
    """
    try:
        from data_sources.strategic_targets import get_all_search_terms
        return get_all_search_terms(tier_filter=tier_filter) or {}
    except Exception as e:
        logger.warning(f"bluesky_reader: strategic search terms unavailable ({e})")
        return {}


def scan_strategic_locations(
    queries: Optional[Dict[str, List[str]]] = None,
    *,
    limit: int = 25,
    window_hours: int = 24,
    tier_filter: str = "critical",
    max_terms_per_location: int = 3,
) -> Dict:
    """
    Search Bluesky for posts mentioning strategic locations and tag each hit to
    its location id.
    """
    if queries is None:
        queries = _default_strategic_queries(tier_filter)

    cutoff = time.time() - (window_hours * 3600)
    by_location: Dict[str, Dict] = {}
    locations_with_activity: List[str] = []
    total = 0

    for loc_id, terms in (queries or {}).items():
        clean_terms = [t for t in (terms or []) if t]
        if not clean_terms:
            continue
        used_terms = clean_terms[:max_terms_per_location]
        if len(clean_terms) > len(used_terms):
            logger.debug(
                f"bluesky_reader: {loc_id} has {len(clean_terms)} terms, "
                f"scanning first {len(used_terms)} (max_terms_per_location)"
            )

        seen_uris = set()
        matches: List[Dict] = []
        for term in used_terms:
            for post in search_posts(term, limit=limit):
                ts = post.get("created_ts")
                if ts is not None and ts < cutoff:
                    continue
                uri = post.get("uri")
                if uri and uri in seen_uris:
                    continue
                if uri:
                    seen_uris.add(uri)
                tagged = dict(post)
                tagged["location_id"] = loc_id
                tagged["matched_term"] = term
                matches.append(tagged)

        by_location[loc_id] = {
            "terms": used_terms,
            "posts": matches,
            "match_count": len(matches),
        }
        if matches:
            locations_with_activity.append(loc_id)
            total += len(matches)

    logger.info(
        f"bluesky_reader: strategic scan covered {len(by_location)} locations, "
        f"{len(locations_with_activity)} with activity ({total} posts)"
    )

    # Stamp a fresh success so signal_health staleness reflects this scan even
    # when the underlying search_posts calls were served entirely from cache
    # (the low-level _get_json "ok" stamp only fires on a fresh HTTP 200).
    try:
        import signal_health as _sh
        _sh.update_signal_health("bluesky", "ok")
    except Exception:
        pass

    result: Dict = dict(by_location)
    result["total_count"] = total
    result["locations_with_activity"] = locations_with_activity
    result["locations_scanned"] = len(by_location)
    result["fetched_at"] = datetime.now(timezone.utc).isoformat()
    return result


def _social_accounts_path() -> str:
    return os.path.join(_CACHE_DIR, "social_accounts.json")


def _load_social_accounts(path: str) -> List[Dict]:
    """
    Read data/social_accounts.json. Returns [] on missing file, malformed
    JSON, or non-list payload.
    """
    try:
        if not os.path.exists(path):
            return []
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return data
        return []
    except (OSError, json.JSONDecodeError) as e:
        logger.warning(f"bluesky_reader: social_accounts.json unreadable ({e})")
        return []


__all__ = [
    "DEFAULT_HANDLES",
    "CEASEFIRE_KEYWORDS",
    "search_posts",
    "get_account_timeline",
    "scan_accounts_for_keywords",
    "check_ceasefire_bluesky",
    "scan_curated_handles",
    "scan_strategic_locations",
]
