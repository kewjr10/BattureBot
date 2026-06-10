"""
news_rss.py — RSS feed aggregator for the ceasefire confirmation algorithm.

Pulls headlines + summaries from a hardcoded set of free, no-auth RSS sources
(BBC, Al Jazeera, Reuters, IRNA, PressTV, Tasnim) and scores them against
configurable keyword sets. Used by macro_scorer.check_ceasefire_score to
corroborate the GDELT and social signals before the macro layer accepts that a
ceasefire is real.

Public surface:
    fetch_feed(url, source_name, ttl_seconds=3600) -> list[dict]
    scan_for_keywords(items, keywords, window_hours=6) -> list[dict]
    check_ceasefire_mentions(window_hours=6) -> dict
    score_source_confirmations(confirmation_result, source_weights) -> float

Design notes:
  - stdlib only (urllib + xml.etree.ElementTree). No `requests`, no `feedparser`.
  - All output is ASCII-safe (titles/summaries are encoded to ASCII with
    backslash-replace before persisting to cache so the JSON cache survives
    a `json.load` even when feeds contain stray UTF-8 control chars).
  - Every network or parse failure logs a warning and returns an empty list.
    A failing source must never raise into the caller — the ceasefire scorer
    treats absence as "no confirmation" rather than "error".
  - Per-source disk cache at data/rss_cache_{source}.json with mtime-based TTL.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

_REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
_CACHE_DIR = os.path.join(_REPO_ROOT, "data")

# Sources for the ceasefire confirmation scan. Order matters only for logging;
# every source is fetched independently and a failure of one does not affect
# the others.
RSS_SOURCES: List[Dict[str, str]] = [
    {"name": "BBC",        "url": "http://feeds.bbci.co.uk/news/world/rss.xml"},
    {"name": "AlJazeera",  "url": "https://www.aljazeera.com/xml/rss/all.xml"},
    # Reuters discontinued its public RSS (feeds.reuters.com no longer resolves).
    # Use a Google News query scoped to reuters.com as a live, ET-parseable
    # proxy so the "Reuters" source (credibility weight 0.5) stays alive.
    {"name": "Reuters",    "url": "https://news.google.com/rss/search?q=site:reuters.com+when:1d&hl=en-US&gl=US&ceid=US:en"},
    {"name": "IRNA",       "url": "https://en.irna.ir/rss",
                            "fallback_url": "https://www.irna.ir/rss"},
    {"name": "PressTV",    "url": "https://www.presstv.ir/rss",
                            "fallback_url": "https://www.presstv.com/rss"},
    {"name": "Tasnim",     "url": "https://www.tasnimnews.com/en/rss"},
]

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

# Macro/financial keywords for surfacing market-moving stories from the SAME
# trusted wire sources (BBC, Reuters, Al Jazeera, ...). Deliberately a separate
# set from CEASEFIRE_KEYWORDS so financial scanning never contaminates the
# ceasefire confirmation score. Consumed via check_financial_mentions().
FINANCIAL_KEYWORDS: List[str] = [
    "gold", "silver", "precious metals", "safe haven", "safe-haven",
    "dollar", "treasury", "yield", "bond",
    "fed", "federal reserve", "rate cut", "rate hike", "interest rate",
    "inflation", "cpi", "recession", "gdp",
    "oil", "crude", "opec", "energy", "natural gas",
    "stocks", "equities", "s&p 500", "market selloff", "rally",
    "bank", "credit", "default", "sanction",
]

# Default per-source weights when data/ceasefire_sources.json is missing or
# does not contain an explicit entry. Aligns with the build spec.
DEFAULT_SOURCE_WEIGHTS: Dict[str, float] = {
    "BBC":        0.5,
    "AlJazeera":  0.5,
    "Reuters":    0.5,
    "IRNA":       1.0,
    "PressTV":    0.5,
    "Tasnim":     0.25,
}

_USER_AGENT = "BattureBot/1.0 (+research)"
_HTTP_TIMEOUT = 15


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────
def _cache_path(source_name: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", source_name)
    return os.path.join(_CACHE_DIR, f"rss_cache_{safe}.json")


def _ascii(text: Optional[str]) -> str:
    """Return an ASCII-safe representation of text (None -> empty string)."""
    if not text:
        return ""
    try:
        return text.encode("ascii", "backslashreplace").decode("ascii")
    except Exception:
        return ""


def _load_cache(path: str, ttl_seconds: int) -> Optional[List[dict]]:
    """Return cached payload if within ttl_seconds, else None."""
    try:
        if not os.path.exists(path):
            return None
        if time.time() - os.path.getmtime(path) > ttl_seconds:
            return None
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return data
        return None
    except (OSError, json.JSONDecodeError):
        return None


def _save_cache(path: str, items: List[dict]) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(items, f)
    except OSError as e:
        logger.warning(f"news_rss: cache write failed for {path}: {e}")


def _parse_pub_date(raw: Optional[str]) -> Optional[float]:
    """Return a UTC epoch timestamp or None on parse failure."""
    if not raw:
        return None
    raw = raw.strip()
    # Try RFC 2822 (common for RSS pubDate).
    try:
        dt = parsedate_to_datetime(raw)
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
    except (TypeError, ValueError):
        pass
    # Try ISO 8601 (Atom and some RSS variants).
    try:
        # Strip trailing Z which fromisoformat does not accept on <3.11.
        candidate = raw.replace("Z", "+00:00")
        dt = datetime.fromisoformat(candidate)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def _strip_namespace(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def _findtext_local(element: ET.Element, local_name: str) -> str:
    """Find direct child whose stripped tag matches local_name; return its text."""
    for child in element:
        if _strip_namespace(child.tag).lower() == local_name.lower():
            return (child.text or "").strip()
    return ""


def _findall_local(root: ET.Element, local_name: str) -> List[ET.Element]:
    out: List[ET.Element] = []
    for elem in root.iter():
        if _strip_namespace(elem.tag).lower() == local_name.lower():
            out.append(elem)
    return out


def _http_get(url: str) -> Optional[bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
            return resp.read()
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as e:
        logger.warning(f"news_rss: HTTP fetch failed for {url}: {e}")
        return None


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────
def fetch_feed(
    url: str,
    source_name: str,
    ttl_seconds: int = 3600,
    fallback_url: Optional[str] = None,
) -> List[Dict[str, str]]:
    """
    Fetch and parse an RSS/Atom XML feed. Returns a list of
        {title, summary, pub_date, url, source}
    dicts. Empty list on any error. Result is cached at
    data/rss_cache_{source}.json with the given TTL.

    If fallback_url is provided and the primary URL returns 404, retry once
    against the fallback and log a warning.
    """
    cache_path = _cache_path(source_name)
    cached = _load_cache(cache_path, ttl_seconds)
    if cached is not None:
        logger.debug(f"news_rss: cache hit for {source_name}")
        return cached

    body = _http_get(url)
    if body is None and fallback_url:
        logger.warning(f"news_rss: {source_name} primary {url} failed; trying fallback {fallback_url}")
        body = _http_get(fallback_url)

    if body is None:
        try:
            import signal_health as _sh
            _sh.update_signal_health("news_rss", "error", f"{source_name}: all URLs failed")
        except Exception:
            pass
        _save_cache(cache_path, [])
        return []

    # Successful HTTP fetch — mark source healthy
    try:
        import signal_health as _sh
        _sh.update_signal_health("news_rss", "ok")
    except Exception:
        pass

    try:
        root = ET.fromstring(body)
    except ET.ParseError as e:
        logger.warning(f"news_rss: XML parse failed for {source_name}: {e}")
        _save_cache(cache_path, [])
        return []

    items: List[Dict[str, str]] = []

    # RSS 2.0 — <item> elements.
    rss_items = _findall_local(root, "item")
    if rss_items:
        for item in rss_items:
            title = _findtext_local(item, "title")
            link = _findtext_local(item, "link")
            summary = _findtext_local(item, "description") or _findtext_local(item, "summary")
            pub_raw = _findtext_local(item, "pubDate") or _findtext_local(item, "date")
            pub_ts = _parse_pub_date(pub_raw)
            items.append({
                "title":    _ascii(title)[:500],
                "summary":  _ascii(summary)[:1000],
                "pub_date": pub_raw,
                "pub_ts":   pub_ts,
                "url":      _ascii(link),
                "source":   source_name,
            })
    else:
        # Atom — <entry> elements.
        for entry in _findall_local(root, "entry"):
            title = _findtext_local(entry, "title")
            summary = _findtext_local(entry, "summary") or _findtext_local(entry, "content")
            pub_raw = _findtext_local(entry, "updated") or _findtext_local(entry, "published")
            pub_ts = _parse_pub_date(pub_raw)
            link = ""
            for child in entry:
                if _strip_namespace(child.tag).lower() == "link":
                    link = child.attrib.get("href", "") or (child.text or "")
                    if link:
                        break
            items.append({
                "title":    _ascii(title)[:500],
                "summary":  _ascii(summary)[:1000],
                "pub_date": pub_raw,
                "pub_ts":   pub_ts,
                "url":      _ascii(link),
                "source":   source_name,
            })

    _save_cache(cache_path, items)
    logger.info(f"news_rss: fetched {len(items)} items from {source_name}")
    return items


def scan_for_keywords(
    items: List[Dict],
    keywords: List[str],
    window_hours: int = 6,
) -> List[Dict]:
    """
    Filter `items` to those published within `window_hours` whose title or
    summary contains any keyword (case-insensitive). Items without a
    parseable pub_ts are excluded from the window check (treated as out of
    window) so undated noise items cannot pollute the confirmation score.
    """
    if not items or not keywords:
        return []

    cutoff = time.time() - (window_hours * 3600)
    needles = [kw.lower() for kw in keywords if kw]
    matches: List[Dict] = []

    for item in items:
        pub_ts = item.get("pub_ts")
        if pub_ts is None or pub_ts < cutoff:
            continue
        haystack = f"{item.get('title', '')} {item.get('summary', '')}".lower()
        hit = [kw for kw in needles if kw in haystack]
        if not hit:
            continue
        matches.append({
            "title":            item.get("title", ""),
            "url":              item.get("url", ""),
            "source":           item.get("source", ""),
            "pub_date":         item.get("pub_date", ""),
            "pub_ts":           pub_ts,
            "matched_keywords": hit,
        })

    return matches


def check_ceasefire_mentions(window_hours: int = 6) -> Dict:
    """
    Scan every configured RSS source for ceasefire-related keywords in the
    given window. Returns:
      {
        source_name1: [matched_items...],
        ...,
        total_count:        int,
        sources_confirming: [source_name, ...],
        fetched_at:         ISO-8601 UTC timestamp,
      }

    A source whose fetch fails contributes an empty list — never raises.
    """
    by_source: Dict[str, List[Dict]] = {}
    sources_confirming: List[str] = []
    total = 0

    for source in RSS_SOURCES:
        name = source["name"]
        items = fetch_feed(
            url=source["url"],
            source_name=name,
            fallback_url=source.get("fallback_url"),
        )
        matches = scan_for_keywords(items, CEASEFIRE_KEYWORDS, window_hours=window_hours)
        by_source[name] = matches
        if matches:
            sources_confirming.append(name)
            total += len(matches)

    result: Dict = dict(by_source)
    result["total_count"] = total
    result["sources_confirming"] = sources_confirming
    result["fetched_at"] = datetime.now(timezone.utc).isoformat()
    return result


def check_financial_mentions(window_hours: int = 6) -> Dict:
    """
    Scan every configured RSS source for macro/financial keywords in the given
    window and return a per-source breakdown, mirroring the shape of
    check_ceasefire_mentions:
      {
        source_name1: [matched_items...],
        ...,
        total_count:        int,
        sources_confirming: [source_name, ...],
        fetched_at:         ISO-8601 UTC timestamp,
      }

    Reuses fetch_feed + scan_for_keywords; uses FINANCIAL_KEYWORDS (NOT the
    ceasefire set) so the two scans stay fully independent. Never raises — a
    failing source contributes an empty list.
    """
    by_source: Dict[str, List[Dict]] = {}
    sources_confirming: List[str] = []
    total = 0

    for source in RSS_SOURCES:
        name = source["name"]
        items = fetch_feed(
            url=source["url"],
            source_name=name,
            fallback_url=source.get("fallback_url"),
        )
        matches = scan_for_keywords(items, FINANCIAL_KEYWORDS, window_hours=window_hours)
        by_source[name] = matches
        if matches:
            sources_confirming.append(name)
            total += len(matches)

    result: Dict = dict(by_source)
    result["total_count"] = total
    result["sources_confirming"] = sources_confirming
    result["fetched_at"] = datetime.now(timezone.utc).isoformat()
    return result


def _load_source_weights() -> Dict[str, float]:
    """
    Read data/ceasefire_sources.json and extract a {source_name: weight} map
    for the hormuz_structural thesis. Falls back to DEFAULT_SOURCE_WEIGHTS
    when the file is missing, malformed, or the thesis is absent.
    """
    path = os.path.join(_CACHE_DIR, "ceasefire_sources.json")
    if not os.path.exists(path):
        return dict(DEFAULT_SOURCE_WEIGHTS)
    try:
        with open(path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        logger.warning(f"news_rss: ceasefire_sources.json unreadable ({e}); using defaults")
        return dict(DEFAULT_SOURCE_WEIGHTS)

    thesis = cfg.get("hormuz_structural", {})
    sources = thesis.get("sources", [])
    weights: Dict[str, float] = {}
    for s in sources:
        name = s.get("name")
        if not name:
            continue
        try:
            weights[name] = float(s.get("weight", 0.0))
        except (TypeError, ValueError):
            weights[name] = 0.0
    # Merge defaults for any source not present in the file.
    for name, w in DEFAULT_SOURCE_WEIGHTS.items():
        weights.setdefault(name, w)
    return weights


def score_source_confirmations(
    confirmation_result: Dict,
    source_weights: Optional[Dict[str, float]] = None,
) -> float:
    """
    Apply per-source credibility weighting to a check_ceasefire_mentions
    result. A source contributes its full weight once if it has any matches
    in the window — additional matches from the same source do not stack
    (a single outlet should not be able to monopolise the confirmation
    score by repeating the same story).

    Returns a float on the 0.0-2.0+ scale used by the ceasefire algorithm
    (confirmation_threshold = 2.0 in data/ceasefire_sources.json).
    """
    if not isinstance(confirmation_result, dict):
        return 0.0
    if source_weights is None:
        source_weights = _load_source_weights()

    total = 0.0
    for source_name in confirmation_result.get("sources_confirming", []):
        weight = float(source_weights.get(source_name, 0.0))
        total += weight
    return round(total, 4)


__all__ = [
    "RSS_SOURCES",
    "CEASEFIRE_KEYWORDS",
    "FINANCIAL_KEYWORDS",
    "DEFAULT_SOURCE_WEIGHTS",
    "fetch_feed",
    "scan_for_keywords",
    "check_ceasefire_mentions",
    "check_financial_mentions",
    "score_source_confirmations",
]
