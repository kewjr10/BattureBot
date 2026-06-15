"""
data_sources/kpler_blog_signal.py — Kpler blog commodity-flow signal scraper
=============================================================================
INTERIM SOURCE: Kpler publishes no public RSS feed. This module scrapes the
blog listing page (https://www.kpler.com/resources/blog), extracts recent
Market Update posts, filters by commodity-flow keywords, classifies each
article's directional lean (bullish disruption / bearish demand / informational),
and returns structured signals for the macro thesis pipeline.

Replace with the Kpler REST API (https://developers.kpler.com/) once a
subscription is in place — the public API returns real flow data, not just
editorial signals.

Signal confidence: 0.7 (editorial blog analysis, lower than operational data
like AIS or EIA, higher than social/Reddit). Hormuz/strait posts get +0.05
boost because they are directly actionable against the hormuz_structural thesis.

Public API
----------
    fetch_kpler_blog_signals(force_refresh=False) -> list[dict]

Each signal dict:
    {
      "source":     "kpler_blog",
      "signal":     "bullish_crude_disruption" | "bearish_crude_demand"
                    | "informational",
      "confidence": float (0.65-0.80),
      "headline":   str,
      "date":       str ("YYYY-MM-DD", or "" if unparseable),
      "url":        str,
      "fetched_at": str (ISO 8601 UTC),
    }

Design
------
  - Uses requests (consistent with macro_sentinel.py / crowdintel_fetcher.py)
  - Disk cache: data/kpler_blog_cache.json, 6-hour mtime TTL
    (matches AIS_TTL_SECONDS in macro_scorer.py)
  - Scrapes listing page; does NOT fetch individual article bodies
    (N extra HTTP calls not justified for an interim editorial source)
  - Lookback: 30 days (crisis-aligned; most hormuz posts span the last month)
  - Never raises into the caller — returns [] on any failure
  - Appends new signals to data/macro_signals.jsonl (one JSON per line)
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import requests

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────
# Paths & constants
# ─────────────────────────────────────────────

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CACHE_PATH = os.path.join(_REPO_ROOT, "data", "kpler_blog_cache.json")
_SIGNALS_LOG_PATH = os.path.join(_REPO_ROOT, "data", "macro_signals.jsonl")

BLOG_LISTING_URL = "https://www.kpler.com/resources/blog"
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/125.0.0.0 Safari/537.36"
)
_HTTP_HEADERS = {
    "User-Agent": _USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
    "Accept-Encoding": "gzip, deflate, br",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
}
_HTTP_TIMEOUT = 20

# 6 hours — blog updates ~daily; matches AIS_TTL_SECONDS in macro_scorer.py
CACHE_TTL = 6 * 3600

# Lookback window in days. 30 covers the full Hormuz crisis arc;
# daily runs capture new posts within the first cache cycle.
LOOKBACK_DAYS = 30

# Base confidence for blog-sourced signals (editorial, not operational data)
_BASE_CONFIDENCE = 0.70

# ─────────────────────────────────────────────
# Keyword filters (task-specified + oil/iran as direct Hormuz actors)
# ─────────────────────────────────────────────

FILTER_KEYWORDS: List[str] = [
    # Task-specified
    "hormuz", "strait", "china", "crude", "tanker", "lng",
    "floating storage", "inventory", "exports", "imports", "flows",
    # Extensions: direct Hormuz thesis actors / base commodity
    "iran", "oil",
]

# Disruption / supply-shock keywords → bullish_crude_disruption
_BULLISH_KW: List[str] = [
    "disruption", "crisis", "blockade", "closure", "attack",
    "shortage", "shortage", "surge", "spike", "tightening", "tight",
    "deficit", "drawdown", "sanctions", "restriction", "divert",
    "running out", "losses", "lost", "constrained", "limit",
    "hormuz", "strait",  # Hormuz mentions are inherently disruption signals
]

# Resolution / demand-weakness keywords → bearish_crude_demand
_BEARISH_KW: List[str] = [
    "deal", "agreement", "ceasefire", "truce", "reopen",
    "restore", "ease", "resolve", "resolved", "return",
    "demand fell", "demand drop", "weak demand", "oversupply",
    "surplus", "glut", "bearish", "decline", "inventory build",
]

# Months
_MONTHS: Dict[str, int] = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5,
    "june": 6, "july": 7, "august": 8, "september": 9, "october": 10,
    "november": 11, "december": 12,
}

# Category strings embedded in anchor text — noise to remove before title extraction
_CATEGORY_NOISE: frozenset = frozenset({
    "Market Update", "Shipping & Logistics", "Press", "Product",
    "Risk & Compliance", "Energy", "Maritime", "Government",
    "Financial", "Insurance", "Tech", "Life at Kpler", "Case Study",
    "read more",
})

# ─────────────────────────────────────────────
# Regex patterns
# ─────────────────────────────────────────────

_DATE_RE = re.compile(
    r"(January|February|March|April|May|June|July|August|September|"
    r"October|November|December)\s+(\d{1,2}),?\s+(\d{4})",
    re.IGNORECASE,
)

# Matches /blog/{slug} or /resources/blog/{slug} — handles both single and
# double-quoted href attributes. kpler.com migrated blog URLs to /resources/blog/
# in 2026; keep both patterns for backward compatibility.
_HREF_RE = re.compile(
    r'''href=["']((?:https?://(?:www\.)?kpler\.com)?(/(?:resources/)?blog/([a-z0-9][a-z0-9_-]{3,})))["']''',
    re.IGNORECASE,
)

# Match an anchor block: <a ...href="...blog/slug"...>...</a>
# Non-greedy, limited to avoid catastrophic backtracking on large HTML
# Handles both /blog/{slug} and /resources/blog/{slug} URL structures,
# and both single- and double-quoted href values.
_ANCHOR_RE = re.compile(
    r'''<a\s[^>]{0,800}href=["']((?:https?://(?:www\.)?kpler\.com)?/(?:resources/)?blog/([a-z0-9][a-z0-9_-]{3,}))["']'''
    r'[^>]{0,400}>((?:(?!</a>).){0,4000})</a>',
    re.DOTALL | re.IGNORECASE,
)


# ─────────────────────────────────────────────
# Cache helpers
# ─────────────────────────────────────────────

def _load_cache() -> Optional[dict]:
    """Return cached payload dict if within TTL, else None."""
    if not os.path.exists(_CACHE_PATH):
        return None
    try:
        if time.time() - os.path.getmtime(_CACHE_PATH) > CACHE_TTL:
            return None
        with open(_CACHE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None



def _load_stale_cache() -> "List[Dict[str, Any]]":
    """Return cached signals regardless of TTL.

    Used when a fresh scrape returns 0 posts (anomalous) to avoid
    poisoning downstream consumers with an empty signal list.
    """
    if not os.path.exists(_CACHE_PATH):
        return []
    try:
        with open(_CACHE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data.get("signals", [])
        return []
    except (OSError, json.JSONDecodeError):
        return []


def _write_alert(msg: str) -> None:
    """Append a WARNING line to logs/alerts.log."""
    try:
        alerts_path = os.path.normpath(
            os.path.join(_REPO_ROOT, "logs", "alerts.log")
        )
        os.makedirs(os.path.dirname(alerts_path), exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        with open(alerts_path, "a", encoding="utf-8") as fh:
            fh.write(f"{ts} [WARNING] {msg}\n")
    except OSError:
        pass


def _save_cache(data: dict) -> None:
    try:
        os.makedirs(os.path.dirname(_CACHE_PATH), exist_ok=True)
        with open(_CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, default=str)
    except OSError as e:
        logger.warning(f"kpler_blog: cache write failed: {e}")


def _append_signals_log(signals: List[dict]) -> None:
    """Append new signals to data/macro_signals.jsonl (one JSON object per line)."""
    if not signals:
        return
    try:
        os.makedirs(os.path.dirname(_SIGNALS_LOG_PATH), exist_ok=True)
        with open(_SIGNALS_LOG_PATH, "a", encoding="utf-8") as f:
            for sig in signals:
                f.write(json.dumps(sig, default=str) + "\n")
    except OSError as e:
        logger.warning(f"kpler_blog: macro_signals.jsonl write failed: {e}")


# ─────────────────────────────────────────────
# Parsing helpers
# ─────────────────────────────────────────────

def _strip_tags(html_fragment: str) -> str:
    """Remove HTML tags and decode common entities; collapse whitespace."""
    text = re.sub(r"<[^>]{0,500}>", " ", html_fragment)
    text = (
        text.replace("&amp;", "&")
            .replace("&lt;", "<")
            .replace("&gt;", ">")
            .replace("&nbsp;", " ")
            .replace("&#39;", "'")
    )
    text = re.sub(r"&[a-z]{2,8};", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _parse_date(text: str) -> str:
    """
    Extract the first Month DD, YYYY date from text.
    Returns 'YYYY-MM-DD' or '' on failure.
    """
    m = _DATE_RE.search(text)
    if not m:
        return ""
    try:
        month = _MONTHS.get(m.group(1).lower(), 0)
        day = int(m.group(2))
        year = int(m.group(3))
        if month and 1 <= day <= 31 and 2020 <= year <= 2030:
            return f"{year:04d}-{month:02d}-{day:02d}"
    except (ValueError, KeyError):
        pass
    return ""


def _is_within_days(date_str: str, days: int) -> bool:
    """True if date_str ('YYYY-MM-DD') is within `days` days of today UTC."""
    if not date_str:
        return True  # Unknown date: include rather than exclude
    try:
        post_dt = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        age_days = (datetime.now(timezone.utc) - post_dt).days
        return age_days <= days
    except ValueError:
        return True


def _extract_title(anchor_text: str, slug: str) -> str:
    """
    Extract a clean headline from the anchor plain text.

    The Kpler Webflow template repeats the title twice inside the anchor
    (before the date for the summary card, after the date for the detail card),
    and injects the category string between them. Strategy:
      1. Take the text that appears BEFORE the first date match.
      2. Strip category noise words.
      3. If nothing usable, fall back to the slug.
    """
    # Step 1: slice before the date
    date_m = _DATE_RE.search(anchor_text)
    if date_m:
        candidate = anchor_text[: date_m.start()].strip()
    else:
        candidate = anchor_text.strip()

    # Step 2: remove category noise (longer strings first to avoid partial removal)
    for noise in sorted(_CATEGORY_NOISE, key=len, reverse=True):
        candidate = candidate.replace(noise, " ")

    candidate = re.sub(r"\s+", " ", candidate).strip()

    # Step 3: if candidate looks valid return it, else fall back
    if len(candidate) >= 10:
        return candidate

    # Try the text after the date
    if date_m:
        after = anchor_text[date_m.end() :].strip()
        for noise in sorted(_CATEGORY_NOISE, key=len, reverse=True):
            after = after.replace(noise, " ")
        after = re.sub(r"\s+", " ", after).strip()
        if len(after) >= 10:
            return after

    # Last resort: humanize the slug
    return slug.replace("-", " ").title()


def _has_filter_keyword(text: str) -> bool:
    """True if text (case-insensitive) contains any FILTER_KEYWORDS entry."""
    lower = text.lower()
    return any(kw in lower for kw in FILTER_KEYWORDS)


def _classify_signal(text: str) -> str:
    """
    Return signal type from keyword presence in combined title+context text.

    Count hits in each bucket; majority wins. Ties → "informational".
    """
    lower = text.lower()
    bullish_hits = sum(1 for kw in _BULLISH_KW if kw in lower)
    bearish_hits = sum(1 for kw in _BEARISH_KW if kw in lower)
    if bullish_hits > bearish_hits:
        return "bullish_crude_disruption"
    if bearish_hits > bullish_hits:
        return "bearish_crude_demand"
    return "informational"


def _confidence_for(text: str) -> float:
    """Compute per-signal confidence, boosting hormuz/strait mentions."""
    lower = text.lower()
    boost = 0.05 if ("hormuz" in lower or "strait" in lower) else 0.0
    return round(min(0.85, _BASE_CONFIDENCE + boost), 2)


# ─────────────────────────────────────────────
# HTML scraper
# ─────────────────────────────────────────────

def _http_get(url: str) -> Optional[str]:
    """Fetch URL; return HTML text or None on any failure."""
    try:
        resp = requests.get(
            url,
            timeout=_HTTP_TIMEOUT,
            headers=_HTTP_HEADERS,
            allow_redirects=True,
        )
        if resp.status_code != 200:
            logger.warning(f"kpler_blog: HTTP {resp.status_code} fetching {url}")
            return None
        html = resp.text
        # Debug guard: if the page is suspiciously small (bot detection /
        # Cloudflare challenge page) log a warning and treat as failure.
        if len(html) < 2000:
            logger.warning(
                f"kpler_blog: response too small ({len(html)} chars) -- "
                "possible bot-detection page at %s", url
            )
            return None
        return html
    except Exception as e:
        logger.warning(f"kpler_blog: HTTP fetch failed for {url}: {e}")
        return None


def _extract_posts_from_html(html: str) -> List[Dict[str, str]]:
    """
    Parse the Kpler blog listing HTML for article records.

    Two-pass approach:
    Pass 1 — <a href="...blog/slug">...</a> anchor blocks (preferred: title in text).
    Pass 2 — bare href matches for any slugs not caught by pass 1 (fallback).

    Each returned dict: {url, slug, title, date, context}
    """
    posts: List[Dict[str, str]] = []
    seen_slugs: set = set()

    # --- Pass 1: anchor blocks ---
    for m in _ANCHOR_RE.finditer(html):
        href = m.group(1)
        slug = m.group(2)
        inner_html = m.group(3)

        if slug in seen_slugs or not slug:
            continue
        seen_slugs.add(slug)

        url = href if href.startswith("http") else f"https://www.kpler.com{href}"
        plain = _strip_tags(inner_html)
        date_str = _parse_date(plain)
        title = _extract_title(plain, slug)

        posts.append({
            "url": url,
            "slug": slug,
            "title": title,
            "date": date_str,
            "context": plain[:300],
        })

    # --- Pass 2: bare href fallback ---
    for m in _HREF_RE.finditer(html):
        href = m.group(1)
        slug = m.group(3)

        if slug in seen_slugs or not slug:
            continue
        seen_slugs.add(slug)

        url = href if href.startswith("http") else f"https://www.kpler.com{m.group(2)}"

        # Context window: 1500 chars after href position (catches date in card HTML)
        pos = m.start()
        window_html = html[pos : min(len(html), pos + 1500)]
        plain = _strip_tags(window_html)
        date_str = _parse_date(plain)
        title = _extract_title(plain, slug)

        posts.append({
            "url": url,
            "slug": slug,
            "title": title,
            "date": date_str,
            "context": plain[:300],
        })

    return posts


def _scrape_listing() -> List[Dict[str, str]]:
    """Fetch and parse the blog listing page. Returns raw post dicts."""
    html = _http_get(BLOG_LISTING_URL)
    if not html:
        logger.warning("kpler_blog: listing page returned no content")
        return []
    posts = _extract_posts_from_html(html)
    logger.info(f"kpler_blog: scraped {len(posts)} unique slugs from listing page")
    return posts


# ─────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────

def fetch_kpler_blog_signals(force_refresh: bool = False) -> List[Dict[str, Any]]:
    """
    Scrape the Kpler blog for recent commodity-flow posts and return signals.

    Parameters
    ----------
    force_refresh : bool
        Bypass the 6-hour cache and re-scrape now.

    Returns
    -------
    list[dict]
        Signal dicts (see module docstring). Empty list on any failure.
        Results are cached to data/kpler_blog_cache.json and appended to
        data/macro_signals.jsonl.
    """
    if not force_refresh:
        cached = _load_cache()
        if cached is not None:
            logger.debug("kpler_blog: cache hit")
            return cached.get("signals", [])

    fetched_at = datetime.now(timezone.utc).isoformat()

    try:
        posts = _scrape_listing()
    except Exception as e:
        logger.error(f"kpler_blog: unexpected error during scrape: {e}")
        return []

    if not posts:
        # 0 posts is anomalous — kpler.com always has recent blog content.
        # Guard: don't overwrite the cache with an empty payload.
        stale = _load_stale_cache()
        if stale:
            logger.warning(
                f"kpler_blog: scrape returned 0 posts — falling back to stale "
                f"cache ({len(stale)} signals). HTML structure may have changed "
                f"at {BLOG_LISTING_URL}. Manual inspection required."
            )
            _write_alert(
                f"kpler_blog: 0 posts scraped from {BLOG_LISTING_URL} — stale "
                f"cache fallback active ({len(stale)} signals). Inspect page HTML "
                f"and update _ANCHOR_RE / _HREF_RE in data_sources/kpler_blog_signal.py."
            )
            return stale
        logger.warning(
            "kpler_blog: 0 posts scraped and no stale cache available — returning []"
        )
        _write_alert(
            f"kpler_blog: 0 posts scraped from {BLOG_LISTING_URL} and no stale "
            f"cache. Signal source is DARK. Update regex patterns or check network."
        )
        return []

    signals: List[Dict[str, Any]] = []

    for post in posts:
        # Filter 1: keyword match in title+context
        combined = f"{post.get('title', '')} {post.get('context', '')}"
        if not _has_filter_keyword(combined):
            continue

        # Filter 2: recency — skip posts outside LOOKBACK_DAYS
        date_str = post.get("date", "")
        if date_str and not _is_within_days(date_str, LOOKBACK_DAYS):
            continue

        signal_type = _classify_signal(combined)
        confidence = _confidence_for(combined)

        signals.append({
            "source":     "kpler_blog",
            "signal":     signal_type,
            "confidence": confidence,
            # `or` (not dict-default): a dict default is always evaluated, so the
            # slug fallback ran on every post even when a title was present; and
            # it now also fires when the title is present-but-empty ("").
            "headline":   post.get("title") or slug_to_title(post.get("slug", "")),
            "date":       date_str,
            "url":        post.get("url", ""),
            "fetched_at": fetched_at,
        })

    _save_cache({"signals": signals, "fetched_at": fetched_at})
    _append_signals_log(signals)
    logger.info(
        f"kpler_blog: {len(signals)} signals from {len(posts)} scraped posts "
        f"(filter: {LOOKBACK_DAYS}d lookback, keywords: {len(FILTER_KEYWORDS)})"
    )
    return signals


def slug_to_title(slug: str) -> str:
    """Convert a URL slug to a human-readable title (fallback)."""
    return slug.replace("-", " ").title()


__all__ = [
    "fetch_kpler_blog_signals",
    "BLOG_LISTING_URL",
    "FILTER_KEYWORDS",
    "CACHE_TTL",
    "LOOKBACK_DAYS",
]
