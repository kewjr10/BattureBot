"""
data_sources/macro_research_fetcher.py — Institutional macro-research ingestion
================================================================================
Why this exists
---------------
The macro stack watches Bluesky geo-signals, ADS-B, prediction markets, EIA/AIS
flows and Reddit — but had **no systematic ingestion of institutional macro
research**. On 2026-05-06 LPL Financial published "Why Safe-Haven Gold Is Falling
Despite The War In Iran" — the primary thesis behind GLD's 14% monthly decline —
and it never surfaced. A 35-day lag is unacceptable for a live system. This
module closes that blind spot by pulling free, public institutional research
feeds daily, scoring each note for relevance to current positions/themes, caching
the relevant ones, and loudly alerting on high-relevance notes that touch the book.

Sources (free / public — researched for actual accessibility 2026-06-10)
------------------------------------------------------------------------
  * LPL Financial Research Blog — https://lplresearch.com/feed/
        Clean RSS 2.0 ("Macro Market Movers"). The exact source that would have
        surfaced the gold note. (lpl.com HTML pages sit behind a WAF and 403;
        the WordPress feed is openly reachable.)
  * FRED "On The Economy" — https://www.stlouisfed.org/on-the-economy/rss
        St. Louis Fed economists' macro commentary. Clean RSS 2.0.

Researched but NOT used:
  * Seeking Alpha — RSS endpoints 404 and the site is anti-bot / paywalled.
  * FRED /rss/synopses.xml — returns an HTML page, not a feed (Sitecore route);
    the On-The-Economy feed already covers St. Louis Fed research cleanly.

Design (mirrors the other data_sources/* fetchers — kpler_blog_signal,
polymarket_fetcher, spr_sour_signal):
  * requests + BeautifulSoup (xml/lxml) — feedparser is not installed; the
    project standard is requests + bs4.
  * Disk cache data/macro_research_cache.json, 24h mtime TTL (daily refresh).
  * Never raises into the caller — returns [] on any failure (CLAUDE.md hard
    rule: must never crash the overnight daemon). Updates signal_health.
  * Relevance scoring is deterministic and theme-driven: macro notes talk
    *themes* (gold, dollar, rates, energy, defense, solar…) more than tickers,
    so themes that map to held/watchlist tickers drive the score, with direct
    ticker tokens and company-name aliases adding on top.

Public API
----------
    fetch_macro_research(force_refresh=False, universe=None) -> list[dict]
    score_relevance(title, summary, universe) -> dict
    load_relevance_universe() -> set[str]

Each cached/returned entry:
    {ts, source, title, url, summary, relevance_score, tickers_mentioned}
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Dict, List, Optional, Set

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────
# Paths & constants
# ─────────────────────────────────────────────
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CACHE_PATH = os.path.join(_REPO_ROOT, "data", "macro_research_cache.json")
_ALERT_PATH = os.path.join(_REPO_ROOT, "agents", "human_action_required.md")
_WATCHLIST_PATH = os.path.join(_REPO_ROOT, "watchlist.json")

# Canonical signal_health source key (snake_case, consistent with the other 12).
SIGNAL_HEALTH_KEY = "macro_research"

_USER_AGENT = "BattureBot/1.0 (+macro research fetcher)"
_HTTP_TIMEOUT = 20

CACHE_TTL = 24 * 3600          # 24h — daily refresh is fine
LOOKBACK_DAYS = 30             # ignore notes older than this
RELEVANCE_THRESHOLD = 0.30     # cache entries scoring >= this
ALERT_THRESHOLD = 0.70         # alert (human_action_required) at/above this
_MAX_ENTRIES = 100             # rolling cap on cached relevant entries
_MAX_SEEN = 600                # rolling cap on de-dup URL memory

# Scoring weights (module constants so behaviour is transparent & testable)
_W_TITLE_THEME = 0.40          # a position-relevant theme word in the TITLE
_W_BODY_THEME = 0.15           # …in the body only
_W_DIRECT_TICKER = 0.30        # a direct ticker token / alias (capped at 2)
_W_GENERIC_THEME = 0.05        # a theme that maps to nothing in the universe
_MAX_DIRECT_TICKERS_SCORED = 2

# Feeds. Order matters only for display.
SOURCES: List[Dict[str, str]] = [
    {"name": "lpl",  "url": "https://lplresearch.com/feed/"},
    {"name": "fred", "url": "https://www.stlouisfed.org/on-the-economy/rss"},
]

# Macro proxies always worth tracking even if absent from watchlist.json — the
# canonical missed note was about GLD, which is held but not in the symbols list.
_ALWAYS_TRACK: Set[str] = {"GLD", "SLV", "SPY", "QQQ", "TLT", "USO", "UUP", "DXY"}

# ─────────────────────────────────────────────
# Theme model — keyword → theme, theme → relevant tickers
# ─────────────────────────────────────────────
# A note matching a theme whose tickers intersect the universe is "position
# relevant" and scored strongly; a theme that maps to nothing held is "generic".
THEME_KEYWORDS: Dict[str, List[str]] = {
    "gold":       ["gold", "bullion", "safe-haven", "safe haven", "precious metal"],
    "dollar":     ["dollar", "greenback", "dxy", "u.s. dollar", "us dollar", "real yield"],
    "rates":      ["interest rate", "rate cut", "rate hike", "fomc", "fed ",
                   "federal reserve", "treasury yield", "bond yield", "monetary policy",
                   "yields"],
    "inflation":  ["inflation", "cpi", "pce", "deflation", "disinflation"],
    "recession":  ["recession", "gdp", "unemployment", "jobs report", "labor market",
                   "soft landing", "hard landing"],
    "energy":     ["oil", "crude", "opec", "wti", "brent", "natural gas", "lng",
                   "refiner", "refining", "gasoline", "petroleum", "energy market"],
    "defense":    ["defense", "defence", "military", "war", "geopolit", "conflict",
                   "nato", "missile", "drone", "iran", "ukraine", "strait of hormuz"],
    "equities":   ["s&p 500", "s&p500", "equities", "stock market", "earnings",
                   "valuation", "record high"],
    "solar":      ["solar", "renewable", "clean energy", "photovoltaic"],
    "ai":         ["artificial intelligence", "data center", "data centre",
                   "semiconductor", "chips", "hyperscaler"],
}

THEME_TICKERS: Dict[str, List[str]] = {
    "gold":      ["GLD", "SLV"],
    "dollar":    ["UUP", "DXY", "GLD", "SPY"],
    "rates":     ["SPY", "QQQ", "TLT", "JPM", "BAC", "GS", "XLF", "NEE"],
    "inflation": ["GLD", "SPY", "TLT"],
    "recession": ["SPY", "IWM", "XLF", "JPM", "BAC"],
    "energy":    ["USO", "XOM", "CVX", "XLE", "VLO", "MPC", "PSX",
                  "CVE", "CNQ", "BTE", "OBE", "SLB", "EQT"],
    "defense":   ["EUAD", "SHLD", "LHX", "RTX", "NOC", "LDOS", "KTOS",
                  "AVAV", "RCAT", "XAR", "JEDI"],
    "equities":  ["SPY", "QQQ", "IWM"],
    "solar":     ["FSLR", "NEE", "PWR"],
    "ai":        ["NVDA", "AMD", "AVGO", "SMH", "MU", "PLTR", "SNOW", "DDOG",
                  "MRVL", "CRDO", "ORCL"],
}

# Company-name → ticker aliases (case-insensitive substring match). Kept small
# and high-value; theme matching handles the rest.
TICKER_ALIASES: Dict[str, List[str]] = {
    "GLD":  ["spdr gold", "gold etf"],
    "SPY":  ["s&p 500", "s&p500"],
    "JPM":  ["jpmorgan", "jp morgan", "j.p. morgan"],
    "BAC":  ["bank of america"],
    "GS":   ["goldman sachs", "goldman"],
    "USO":  ["us oil fund", "united states oil fund"],
    "XOM":  ["exxon"],
    "CVX":  ["chevron"],
    "NVDA": ["nvidia"],
    "TSLA": ["tesla"],
    "AAPL": ["apple inc"],
    "MSFT": ["microsoft"],
    "AMZN": ["amazon"],
    "META": ["meta platforms", "facebook"],
    "NEE":  ["nextera"],
    "FSLR": ["first solar"],
    "RTX":  ["raytheon"],
    "NOC":  ["northrop"],
    "LHX":  ["l3harris", "l3 harris"],
}

_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


# ─────────────────────────────────────────────
# signal_health helper (patchable in tests)
# ─────────────────────────────────────────────
def _update_health(status: str, error: Optional[str] = None) -> None:
    """Report fetch health to the signal_health registry. Best-effort."""
    try:
        import sys as _sys
        if _REPO_ROOT not in _sys.path:
            _sys.path.insert(0, _REPO_ROOT)
        import signal_health as _sh
        _sh.update_signal_health(SIGNAL_HEALTH_KEY, status, error)
    except Exception:  # never let health reporting break the fetch
        pass


# ─────────────────────────────────────────────
# Relevance universe
# ─────────────────────────────────────────────
def load_relevance_universe() -> Set[str]:
    """Tickers worth scoring against: watchlist.json symbols ∪ macro proxies."""
    universe: Set[str] = set(_ALWAYS_TRACK)
    try:
        with open(_WATCHLIST_PATH, "r", encoding="utf-8") as f:
            wl = json.load(f)
        for sym in wl.get("symbols", []):
            if isinstance(sym, str):
                universe.add(sym.upper())
    except (OSError, json.JSONDecodeError) as e:
        logger.warning("macro_research: watchlist load failed: %s", e)
    return universe


# ─────────────────────────────────────────────
# Relevance scoring
# ─────────────────────────────────────────────
def score_relevance(title: str, summary: str, universe: Set[str]) -> Dict[str, Any]:
    """
    Score an article 0.0–1.0 for relevance to held/watched positions and macro
    themes. Returns {relevance_score, tickers_mentioned, themes_matched}.

    Theme words that map to a universe ticker (position-relevant) dominate;
    direct ticker tokens / company aliases add on top.
    """
    title = title or ""
    summary = summary or ""
    title_l = title.lower()
    body_l = summary.lower()
    both = f"{title} {summary}"
    both_l = both.lower()

    themes_in_title = {t for t, kws in THEME_KEYWORDS.items()
                       if any(kw in title_l for kw in kws)}
    themes_in_body = {t for t, kws in THEME_KEYWORDS.items()
                      if any(kw in body_l for kw in kws)}
    themes_matched = themes_in_title | themes_in_body

    # Direct ticker detection: case-sensitive whole-word token for len>=3 (avoids
    # 2-letter false positives like "GS"/"US"); company-name aliases otherwise.
    direct: Set[str] = set()
    for tk in universe:
        if len(tk) >= 3 and re.search(rf"\b{re.escape(tk)}\b", both):
            direct.add(tk)
    for tk, aliases in TICKER_ALIASES.items():
        if tk in universe and any(a in both_l for a in aliases):
            direct.add(tk)

    # Position-relevant themes and their universe tickers
    position_themes: Set[str] = set()
    theme_tickers: Set[str] = set()
    for t in themes_matched:
        tks = set(THEME_TICKERS.get(t, [])) & universe
        if tks:
            position_themes.add(t)
            theme_tickers |= tks

    pos_title = position_themes & themes_in_title
    pos_body_only = (position_themes & themes_in_body) - themes_in_title
    generic = themes_matched - position_themes

    score = (
        _W_TITLE_THEME * len(pos_title)
        + _W_BODY_THEME * len(pos_body_only)
        + _W_DIRECT_TICKER * min(len(direct), _MAX_DIRECT_TICKERS_SCORED)
        + _W_GENERIC_THEME * len(generic)
    )
    score = round(min(1.0, score), 3)

    tickers_mentioned = sorted(direct | theme_tickers)[:15]
    return {
        "relevance_score": score,
        "tickers_mentioned": tickers_mentioned,
        "themes_matched": sorted(themes_matched),
    }


# ─────────────────────────────────────────────
# Feed parsing
# ─────────────────────────────────────────────
def _parse_pubdate(raw: str) -> str:
    """RFC-822 pubDate → 'YYYY-MM-DD'. '' on failure."""
    raw = (raw or "").strip()
    if not raw:
        return ""
    try:
        dt = parsedate_to_datetime(raw)
        if dt is not None:
            return dt.strftime("%Y-%m-%d")
    except (TypeError, ValueError, IndexError):
        pass
    # Fallback: "6 May 2026" style
    m = re.search(r"(\d{1,2})\s+([A-Za-z]{3})[a-z]*\s+(\d{4})", raw)
    if m:
        mon = _MONTHS.get(m.group(2).lower()[:3], 0)
        if mon:
            return f"{int(m.group(3)):04d}-{mon:02d}-{int(m.group(1)):02d}"
    return ""


def _parse_feed(xml_text: str, source_name: str) -> List[Dict[str, str]]:
    """Parse an RSS 2.0 feed into a list of {source, title, url, summary, date}."""
    if not xml_text or "<item" not in xml_text:
        return []
    try:
        soup = BeautifulSoup(xml_text, "xml")
    except Exception as e:
        logger.warning("macro_research: %s feed parse failed: %s", source_name, e)
        return []

    items: List[Dict[str, str]] = []
    for it in soup.find_all("item"):
        title_el = it.find("title")
        link_el = it.find("link")
        desc_el = it.find("description")
        date_el = it.find("pubDate")

        title = title_el.get_text(strip=True) if title_el else ""
        url = link_el.get_text(strip=True) if link_el else ""
        summary = desc_el.get_text(strip=True) if desc_el else ""
        date_str = _parse_pubdate(date_el.get_text(strip=True) if date_el else "")

        if not title or not url:
            continue
        items.append({
            "source": source_name,
            "title": title,
            "url": url,
            "summary": summary,
            "date": date_str,
        })
    return items


def _is_within_days(date_str: str, days: int) -> bool:
    """True if date_str ('YYYY-MM-DD') is within `days` of today UTC. Unknown → include."""
    if not date_str:
        return True
    try:
        post_dt = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - post_dt).days <= days
    except ValueError:
        return True


# ─────────────────────────────────────────────
# HTTP
# ─────────────────────────────────────────────
def _http_get(url: str) -> Optional[str]:
    """
    Fetch URL text; None on any failure.

    RSS feeds (e.g. LPL) often serve ``application/xml`` with no charset header,
    so requests' chardet guess mangles UTF-8 punctuation (em-dashes → U+FFFD).
    Decode the raw bytes with the header charset when present, else UTF-8 — the
    encoding every feed here declares in its XML prolog — rather than guessing.
    """
    try:
        resp = requests.get(
            url, timeout=_HTTP_TIMEOUT,
            headers={"User-Agent": _USER_AGENT}, allow_redirects=True,
        )
        if resp.status_code != 200:
            logger.warning("macro_research: HTTP %s fetching %s", resp.status_code, url)
            return None
        ctype = resp.headers.get("content-type", "").lower()
        if "charset=" in ctype and resp.encoding:
            enc = resp.encoding          # trust an explicit header charset
        else:
            enc = "utf-8"                # RSS/Atom default; feeds declare utf-8
        return resp.content.decode(enc, errors="replace")
    except Exception as e:
        logger.warning("macro_research: HTTP fetch failed for %s: %s", url, e)
        return None


# ─────────────────────────────────────────────
# Cache
# ─────────────────────────────────────────────
def _load_cache() -> Optional[dict]:
    if not os.path.exists(_CACHE_PATH):
        return None
    try:
        if time.time() - os.path.getmtime(_CACHE_PATH) > CACHE_TTL:
            return None
        with open(_CACHE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def _load_seen_urls() -> Set[str]:
    """URLs already seen (de-dup memory), TTL-independent."""
    if not os.path.exists(_CACHE_PATH):
        return set()
    try:
        with open(_CACHE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return set(data.get("seen_urls", []))
    except (OSError, json.JSONDecodeError):
        return set()


def _save_cache(entries: List[dict], seen_urls: Set[str]) -> None:
    try:
        os.makedirs(os.path.dirname(_CACHE_PATH), exist_ok=True)
        payload = {
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "entries": entries[:_MAX_ENTRIES],
            "seen_urls": list(seen_urls)[-_MAX_SEEN:],
        }
        with open(_CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, default=str)
    except OSError as e:
        logger.warning("macro_research: cache write failed: %s", e)


# ─────────────────────────────────────────────
# Alerting
# ─────────────────────────────────────────────
def _append_alert(entry: dict) -> None:
    """
    Append a structured block to agents/human_action_required.md for a
    high-relevance note touching the book. De-dupes by URL (won't re-append a
    note already present in the file).
    """
    try:
        if os.path.exists(_ALERT_PATH):
            with open(_ALERT_PATH, "r", encoding="utf-8") as f:
                existing = f.read()
            if entry["url"] in existing:
                return  # already alerted
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        tickers = ", ".join(entry.get("tickers_mentioned", [])) or "(none)"
        score = entry.get("relevance_score", 0.0)
        severity = "HIGH" if score >= 0.85 else "MEDIUM"
        block = (
            f"\n### MACRO RESEARCH — {entry['title']}\n"
            f"- **Status:** OPEN\n"
            f"- **Severity:** {severity}\n"
            f"- **Category:** decision\n"
            f"- **Discovered by:** macro_research_fetcher   "
            f"**First seen:** {today}   **Last seen:** {today}\n"
            f"- **Source:** {entry.get('source', '')}  "
            f"(relevance {score:.2f})\n"
            f"- **Tickers:** {tickers}\n"
            f"- **Summary:** {entry.get('summary', '')[:400]}\n"
            f"- **URL:** {entry['url']}\n"
            f"- **Action required (human):** review thesis impact on the named "
            f"positions; decide whether to adjust exposure.\n"
        )
        os.makedirs(os.path.dirname(_ALERT_PATH), exist_ok=True)
        with open(_ALERT_PATH, "a", encoding="utf-8") as f:
            f.write(block)
        logger.info("macro_research: ALERT appended for %r (score %.2f)",
                    entry["title"], score)
    except OSError as e:
        logger.warning("macro_research: alert append failed: %s", e)


# ─────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────
def fetch_macro_research(force_refresh: bool = False,
                         universe: Optional[Set[str]] = None) -> List[Dict[str, Any]]:
    """
    Pull institutional macro-research feeds, score for relevance, cache the
    relevant notes, and alert on high-relevance notes touching the book.

    Returns the list of relevant entries (score >= RELEVANCE_THRESHOLD), newest
    first. Empty list on any failure. Never raises.
    """
    if not force_refresh:
        cached = _load_cache()
        if cached is not None:
            return cached.get("entries", [])

    if universe is None:
        universe = load_relevance_universe()

    seen_urls = _load_seen_urls()
    now_iso = datetime.now(timezone.utc).isoformat()

    try:
        raw_items: List[Dict[str, str]] = []
        ok_sources = 0
        for src in SOURCES:
            xml = _http_get(src["url"])
            if xml is None:
                continue
            parsed = _parse_feed(xml, src["name"])
            if parsed:
                ok_sources += 1
                raw_items.extend(parsed)

        if ok_sources == 0:
            _update_health("error", "all research feeds unreachable or empty")
            logger.warning("macro_research: no feeds returned content")
            return []

        # Dedupe raw items by URL (a note can appear in only one feed here, but
        # guard anyway), score, filter by recency + relevance threshold.
        by_url: Dict[str, Dict[str, str]] = {}
        for it in raw_items:
            by_url.setdefault(it["url"], it)

        entries: List[Dict[str, Any]] = []
        new_alerts: List[dict] = []
        for it in by_url.values():
            if not _is_within_days(it.get("date", ""), LOOKBACK_DAYS):
                continue
            scored = score_relevance(it["title"], it["summary"], universe)
            if scored["relevance_score"] < RELEVANCE_THRESHOLD:
                continue
            entry = {
                "ts": now_iso,
                "source": it["source"],
                "title": it["title"],
                "url": it["url"],
                "summary": it["summary"],
                "relevance_score": scored["relevance_score"],
                "tickers_mentioned": scored["tickers_mentioned"],
                "date": it.get("date", ""),
                "themes_matched": scored["themes_matched"],
            }
            entries.append(entry)

            is_new = it["url"] not in seen_urls
            if (is_new
                    and scored["relevance_score"] >= ALERT_THRESHOLD
                    and scored["tickers_mentioned"]):
                new_alerts.append(entry)

        # Newest first
        entries.sort(key=lambda e: e.get("date", ""), reverse=True)

        for entry in new_alerts:
            _append_alert(entry)

        seen_urls |= {it["url"] for it in by_url.values()}
        _save_cache(entries, seen_urls)
        _update_health("ok")
        logger.info(
            "macro_research: %d relevant of %d notes from %d/%d feeds (%d new alerts)",
            len(entries), len(by_url), ok_sources, len(SOURCES), len(new_alerts),
        )
        return entries

    except Exception as e:  # CLAUDE.md: must never crash the overnight daemon
        logger.error("macro_research: unexpected error: %s", e)
        _update_health("error", str(e))
        return []


__all__ = [
    "fetch_macro_research",
    "score_relevance",
    "load_relevance_universe",
    "SOURCES",
    "RELEVANCE_THRESHOLD",
    "ALERT_THRESHOLD",
    "CACHE_TTL",
    "LOOKBACK_DAYS",
    "SIGNAL_HEALTH_KEY",
]


# ─────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    print("=== macro_research_fetcher — live run ===")
    results = fetch_macro_research(force_refresh=True)
    print(f"\n{len(results)} relevant notes:\n")
    for e in sorted(results, key=lambda x: x["relevance_score"], reverse=True):
        flag = "  ALERT" if e["relevance_score"] >= ALERT_THRESHOLD else ""
        print(f"{e['relevance_score']:.2f}{flag}  [{e['source']}] {e['title']}")
        print(f"        tickers={e['tickers_mentioned']} themes={e['themes_matched']}")
        print(f"        {e['url']}")
