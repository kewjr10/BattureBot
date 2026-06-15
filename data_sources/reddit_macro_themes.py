"""
data_sources/reddit_macro_themes.py — Reddit macro theme discovery
===================================================================
Scans thematic subreddits for emerging macro narratives that may warrant
watchlist consideration. Distinct from reddit_signal.py (ticker mentions)
— this module detects structural/regime signals like "solar overtakes coal"
before they become consensus.

Subreddits monitored
--------------------
  r/investing          macro narratives, structural shifts
  r/energy             energy transition, fuel mix, capacity data
  r/Economics          macro regime, GDP, inflation, policy
  r/stocks             earnings-linked macro signals
  r/climate            energy transition data (early signal source)
  r/wallstreetbets     high-velocity retail narrative detection

Theme taxonomy
--------------
Themes are defined as keyword clusters. A post matches a theme if its
title+body contains >= THEME_MIN_KEYWORDS distinct keywords from the cluster.
A theme is "active" when >= THEME_MIN_POSTS matching posts appear in the
24h window across monitored subreddits.

Output
------
  data/reddit_macro_themes_cache.json  — active themes, 30-min TTL
  Each theme entry:
    {
      "theme_id": str,
      "label": str,          # human-readable
      "posts": int,          # number of matching posts in 24h
      "avg_score": float,    # avg Reddit post score
      "top_post_title": str,
      "top_post_url": str,
      "top_post_score": int,
      "subreddits": list,    # which subreddits fired
      "keywords_hit": list,  # which keywords triggered
      "first_seen": str,     # ISO timestamp
      "signal_strength": float,  # posts * avg_score composite
      "watchlist_candidate": bool  # True if signal_strength >= WATCHLIST_THRESHOLD
    }

Signal health
-------------
  Calls update_signal_health("reddit_macro_themes", "ok"|"error") on each
  fetch attempt so the heartbeat registry stays current.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional

import requests

from data_sources.reddit_circuit_breaker import reddit_cb

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
_REPO_ROOT  = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CACHE_PATH = os.path.join(_REPO_ROOT, "data", "reddit_macro_themes_cache.json")
_ALERTS_LOG = os.path.join(_REPO_ROOT, "logs", "alerts.log")

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
_USER_AGENT       = "BattureBot/1.0 (macro-theme-discovery)"
_HTTP_TIMEOUT     = 15
_CACHE_TTL        = 1800        # 30-minute TTL
_MIN_REQUEST_GAP  = 2.0         # seconds between requests (Reddit guideline)
_MAX_POST_AGE_HRS = 48          # look back 48h for theme detection
_FETCH_LIMIT      = 50          # posts per API call
_THEME_MIN_KEYWORDS  = 2        # distinct keywords needed to match a theme
_THEME_MIN_POSTS     = 2        # posts needed before theme is "active"
_WATCHLIST_THRESHOLD = 8.0      # signal_strength to flag as watchlist_candidate

# ---------------------------------------------------------------------------
# Subreddits
# ---------------------------------------------------------------------------
_SUBREDDITS = {
    "investing":      {"sorts": ["hot", "new"], "weight": 1.0},
    "energy":         {"sorts": ["hot", "new"], "weight": 1.2},  # highest weight: domain-specific
    "Economics":      {"sorts": ["hot"],        "weight": 0.8},
    "stocks":         {"sorts": ["hot"],        "weight": 0.7},
    "climate":        {"sorts": ["hot", "new"], "weight": 1.0},
    "wallstreetbets": {"sorts": ["hot"],        "weight": 0.6},
}

# ---------------------------------------------------------------------------
# Theme definitions
# Each theme is a dict:
#   id        — unique slug
#   label     — human-readable name
#   keywords  — list of keyword groups; a post must hit >= THEME_MIN_KEYWORDS
#               A "group" is a list of synonyms — any synonym counts as one hit.
# ---------------------------------------------------------------------------
_THEMES = [
    {
        "id": "solar_coal_parity",
        "label": "Solar overtakes coal / energy regime shift",
        "keywords": [
            ["solar", "pv", "photovoltaic"],
            ["coal", "fossil", "carbon"],
            ["overtake", "surpass", "exceed", "record", "first time", "milestone"],
            ["electricity", "generation", "grid", "power"],
            ["ember", "eia", "irena", "nrel", "iea"],
        ],
    },
    {
        "id": "renewables_ahead_of_projections",
        "label": "Renewables ahead of government / analyst forecasts",
        "keywords": [
            ["renewables", "renewable", "clean energy", "wind", "solar"],
            ["ahead", "faster", "outpace", "ahead of schedule", "beat projections", "exceed forecast"],
            ["eia", "iea", "projection", "forecast", "model", "estimate"],
            ["deployment", "capacity", "installation", "buildout"],
        ],
    },
    {
        "id": "nat_gas_displacement",
        "label": "Natural gas displaced by renewables",
        "keywords": [
            ["natural gas", "natgas", "gas", "lng", "methane"],
            ["displace", "replace", "crowded out", "decline", "falling share"],
            ["renewable", "solar", "wind", "clean"],
            ["generation", "electricity", "grid", "baseload"],
        ],
    },
    {
        "id": "grid_infrastructure_shortage",
        "label": "Grid / transmission infrastructure bottleneck",
        "keywords": [
            ["grid", "transmission", "interconnection", "substation"],
            ["bottleneck", "backlog", "shortage", "constraint", "queue"],
            ["renewable", "solar", "wind", "offshore"],
            ["utilities", "pge", "nextera", "quanta", "pwr"],
        ],
    },
    {
        "id": "ira_clean_energy_credits",
        "label": "IRA clean energy tax credits / domestic content",
        "keywords": [
            ["ira", "inflation reduction act", "clean energy credit", "itc", "ptc", "tax credit"],
            ["domestic content", "made in usa", "first solar", "fslr"],
            ["solar", "wind", "renewable", "battery", "storage"],
        ],
    },
    {
        "id": "ai_power_demand",
        "label": "AI data center power demand surge",
        "keywords": [
            ["ai", "artificial intelligence", "data center", "hyperscaler", "llm"],
            ["power", "electricity", "energy demand", "megawatt", "gigawatt"],
            ["nuclear", "solar", "wind", "renewable", "natural gas"],
            ["ppa", "power purchase agreement", "microsoft", "google", "amazon", "meta"],
        ],
    },
    {
        "id": "oil_supply_disruption",
        "label": "Oil / crude supply disruption signal",
        "keywords": [
            ["oil", "crude", "brent", "wti", "opec"],
            ["disruption", "cut", "shortage", "sanction", "embargo", "conflict"],
            ["hormuz", "iran", "russia", "ukraine", "middle east", "venezuela"],
            ["price", "spike", "surge", "jump"],
        ],
    },
    {
        "id": "fed_rate_pivot",
        "label": "Fed rate cut / pivot signal",
        "keywords": [
            ["fed", "federal reserve", "fomc", "powell"],
            ["cut", "pivot", "easing", "rate cut", "lower rates"],
            ["inflation", "cpi", "pce", "unemployment", "jobs"],
        ],
    },
    {
        "id": "china_trade_escalation",
        "label": "China / US trade escalation",
        "keywords": [
            ["china", "chinese", "prc", "beijing"],
            ["tariff", "trade war", "sanction", "decoupling", "ban"],
            ["semiconductor", "chip", "rare earth", "export control"],
        ],
    },
]

# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------
_last_request_time: float = 0.0


def _rate_limit() -> None:
    global _last_request_time
    elapsed = time.monotonic() - _last_request_time
    if elapsed < _MIN_REQUEST_GAP:
        time.sleep(_MIN_REQUEST_GAP - elapsed)
    _last_request_time = time.monotonic()


def _get(url: str, params: Optional[dict] = None) -> Optional[dict]:
    if reddit_cb.is_open():
        return None
    _rate_limit()
    headers = {"User-Agent": _USER_AGENT}
    try:
        resp = requests.get(url, headers=headers, params=params or {}, timeout=_HTTP_TIMEOUT)
        if resp.status_code == 403:
            reddit_cb.record_403()
            return None
        if resp.status_code == 429:
            logger.warning("reddit_macro_themes: rate limited (429) on %s", url)
            return None
        if resp.status_code == 200:
            reddit_cb.record_success()
        resp.raise_for_status()
        return resp.json()
    except Exception as exc:
        logger.warning("reddit_macro_themes: GET %s failed: %s", url, exc)
        return None


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------
def _load_cache() -> Optional[dict]:
    try:
        with open(_CACHE_PATH, "r") as f:
            data = json.load(f)
        age = datetime.now(tz=timezone.utc).timestamp() - data.get("fetched_at", 0)
        if age < _CACHE_TTL:
            return data
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    return None


def _save_cache(data: dict) -> None:
    os.makedirs(os.path.dirname(_CACHE_PATH), exist_ok=True)
    data["fetched_at"] = datetime.now(tz=timezone.utc).timestamp()
    with open(_CACHE_PATH, "w") as f:
        json.dump(data, f, indent=2)


# ---------------------------------------------------------------------------
# Core logic
# ---------------------------------------------------------------------------
def _text_of(post: dict) -> str:
    """Concatenate title + selftext for keyword matching."""
    title = post.get("data", {}).get("title", "") or ""
    body  = post.get("data", {}).get("selftext", "") or ""
    return (title + " " + body).lower()


def _keywords_hit(text: str, keyword_groups: List[List[str]]) -> List[str]:
    """Return list of group representatives that matched."""
    hits = []
    for group in keyword_groups:
        for kw in group:
            if kw.lower() in text:
                hits.append(group[0])  # canonical representative
                break
    return hits


def _score_post(post: dict, subreddit_weight: float) -> float:
    """Compute a signal contribution score for one post."""
    d = post.get("data", {})
    upvote_ratio  = float(d.get("upvote_ratio", 0.5))
    score         = int(d.get("score", 0))
    comments      = int(d.get("num_comments", 0))
    return subreddit_weight * upvote_ratio * (1 + 0.1 * min(comments, 50)) * max(score, 1) / 100.0


def fetch_reddit_macro_themes(force: bool = False) -> dict:
    """
    Scan monitored subreddits for active macro themes.

    Returns:
        {
          "themes": { theme_id: {label, posts, avg_score, ...} },
          "active_themes": [theme_id, ...],   # themes with posts >= THEME_MIN_POSTS
          "watchlist_candidates": [theme_id, ...],
          "fetched_at": float
        }
    """
    try:
        from data_sources import signal_health
        sh_available = True
    except ImportError:
        sh_available = False

    if not force:
        cached = _load_cache()
        if cached:
            return cached

    cutoff_ts = (datetime.now(tz=timezone.utc) - timedelta(hours=_MAX_POST_AGE_HRS)).timestamp()

    # Collect posts per theme: theme_id -> list of (score_contribution, post_data)
    theme_hits: Dict[str, list] = defaultdict(list)

    for subreddit, cfg in _SUBREDDITS.items():
        for sort in cfg["sorts"]:
            url    = f"https://www.reddit.com/r/{subreddit}/{sort}.json"
            params = {"limit": _FETCH_LIMIT, "raw_json": 1}
            payload = _get(url, params)
            if not payload:
                continue

            posts = payload.get("data", {}).get("children", [])
            for post in posts:
                created = post.get("data", {}).get("created_utc", 0)
                if created < cutoff_ts:
                    continue
                text = _text_of(post)
                for theme in _THEMES:
                    hits = _keywords_hit(text, theme["keywords"])
                    if len(hits) >= _THEME_MIN_KEYWORDS:
                        contrib = _score_post(post, cfg["weight"])
                        theme_hits[theme["id"]].append({
                            "score_contrib": contrib,
                            "subreddit": subreddit,
                            "title": post.get("data", {}).get("title", "")[:200],
                            "url": "https://reddit.com" + (post.get("data", {}).get("permalink") or ""),
                            "score": post.get("data", {}).get("score", 0),
                            "keywords_hit": hits,
                            "created_utc": created,
                        })

    # Build output per theme
    result_themes: dict = {}
    active_themes: list = []
    watchlist_candidates: list = []

    for theme in _THEMES:
        tid   = theme["id"]
        posts = theme_hits.get(tid, [])
        if not posts:
            continue

        posts.sort(key=lambda x: x["score"], reverse=True)
        top  = posts[0]
        avg_score     = sum(p["score"] for p in posts) / len(posts)
        signal_strength = sum(p["score_contrib"] for p in posts)
        subreddits_hit  = list({p["subreddit"] for p in posts})
        all_kw_hits     = list({kw for p in posts for kw in p["keywords_hit"]})
        earliest        = min(p["created_utc"] for p in posts)

        entry = {
            "theme_id":          tid,
            "label":             theme["label"],
            "posts":             len(posts),
            "avg_score":         round(avg_score, 1),
            "top_post_title":    top["title"],
            "top_post_url":      top["url"],
            "top_post_score":    top["score"],
            "subreddits":        subreddits_hit,
            "keywords_hit":      all_kw_hits,
            "first_seen":        datetime.fromtimestamp(earliest, tz=timezone.utc).isoformat(),
            "signal_strength":   round(signal_strength, 2),
            "watchlist_candidate": signal_strength >= _WATCHLIST_THRESHOLD,
        }
        result_themes[tid] = entry

        if len(posts) >= _THEME_MIN_POSTS:
            active_themes.append(tid)
        if entry["watchlist_candidate"]:
            watchlist_candidates.append(tid)

    output = {
        "themes":               result_themes,
        "active_themes":        active_themes,
        "watchlist_candidates": watchlist_candidates,
    }
    _save_cache(output)

    # Signal health
    if sh_available:
        try:
            from data_sources.signal_health import update_signal_health
            update_signal_health(
                "reddit_macro_themes",
                "ok" if result_themes else "warn",
                f"{len(active_themes)} active themes, {len(watchlist_candidates)} watchlist candidates",
            )
        except Exception:
            pass

    if not result_themes:
        _write_alert("reddit_macro_themes: no themes detected (possible fetch failure)")

    return output


def _write_alert(msg: str) -> None:
    try:
        os.makedirs(os.path.dirname(_ALERTS_LOG), exist_ok=True)
        with open(_ALERTS_LOG, "a") as f:
            ts = datetime.now(tz=timezone.utc).isoformat()
            f.write(f"{ts} SIGNAL_SOURCE_STALE reddit_macro_themes: {msg}\n")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# CLI test harness
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    result = fetch_reddit_macro_themes(force=True)
    print(f"\nActive themes ({len(result['active_themes'])}):")
    for tid in result["active_themes"]:
        t = result["themes"][tid]
        flag = " *** WATCHLIST CANDIDATE ***" if t["watchlist_candidate"] else ""
        print(f"  [{tid}] {t['label']}")
        print(f"    posts={t['posts']}  signal_strength={t['signal_strength']}  subreddits={t['subreddits']}{flag}")
        print(f"    top: {t['top_post_title'][:80]}")
        print(f"    url: {t['top_post_url']}")
        print()
