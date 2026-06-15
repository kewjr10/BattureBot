"""
macro_sentinel.py — Alternative Data Collection & Macro Event Detection
========================================================================
Data sources (all free tier):
- GDELT: geopolitical tension scoring across 100+ languages
- NASA FIRMS: satellite fire/conflict detection
- Reddit: topic velocity and sentiment across key subreddits
- ADS-B Exchange: private aviation anomalies (M&A signal)
- GPS Jamming: NACp degradation clusters from ADS-B data (Osiris-inspired)
- Finnhub: news velocity and sentiment
- SEC EDGAR: insider selling clusters
- FRED: macro economic indicators
"""

import math
import requests
import logging
import time
import json
import os
import re
import concurrent.futures
import threading
import xml.etree.ElementTree as ET
import yfinance as yf

from collections import defaultdict
from datetime import datetime, timedelta, date, timezone
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass, field
import pandas as pd
from config import (
    FINNHUB_API_KEY, REDDIT_CLIENT_ID,
    REDDIT_CLIENT_SECRET, REDDIT_USER_AGENT,
    REDDIT_SUBREDDITS, MACRO_RISK_HALT, MACRO_RISK_CLOSE,
    AIS_API_KEY, ADSB_API_KEY,
    ACLED_EMAIL, ACLED_PASSWORD,
    EIA_API_KEY, FRED_API_KEY,
    CLOUDFLARE_API_TOKEN,
    UNUSUAL_WHALES_API_KEY,
)
from notifier import SlackAlerter
from data_sources.reddit_circuit_breaker import reddit_cb

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────
# yfinance cache self-heal
# ─────────────────────────────────────────────
_YF_CACHE_CHECKED = False


def _ensure_yf_cache() -> None:
    """
    yfinance keeps a small sqlite cache (timezone + cookies). When it corrupts
    it raises 'database disk image is malformed' on EVERY call, silently killing
    all yfinance-backed fetchers (options flow, earnings, analyst ratings,
    credit regime, IV rank). Probe once per process; on corruption wipe the
    cache dir so yfinance rebuilds it cleanly. Best-effort, never raises.
    """
    global _YF_CACHE_CHECKED
    if _YF_CACHE_CHECKED:
        return
    _YF_CACHE_CHECKED = True
    try:
        yf.Ticker("SPY").history(period="1d")
        return  # cache healthy
    except Exception as e:
        if "malformed" not in str(e).lower() and "database" not in str(e).lower():
            return  # not a cache-corruption error — leave it alone
    try:
        import shutil
        import platformdirs
        # platformdirs.user_cache_dir('py-yfinance') -> .../py-yfinance/py-yfinance/Cache
        # Walk up to the 'py-yfinance' root and remove the whole tree.
        cache_dir = platformdirs.user_cache_dir("py-yfinance")
        root = cache_dir
        while os.path.basename(root) != "py-yfinance" and os.path.dirname(root) != root:
            root = os.path.dirname(root)
        shutil.rmtree(root, ignore_errors=True)
        logger.warning(f"yfinance cache corrupt - wiped {root}; will rebuild")
    except Exception as e2:
        logger.warning(f"yfinance cache self-heal failed: {e2}")


# ─────────────────────────────────────────────
# Data Classes
# ─────────────────────────────────────────────
@dataclass
class MacroEvent:
    source:       str
    description:  str
    score:        float        # 0-10 contribution to risk
    region:       str
    sectors:      List[str]    # Affected sectors
    opportunity:  str          # What to trade
    raw_data:     Dict = field(default_factory=dict)
    detected_at:  datetime = field(default_factory=datetime.now)


@dataclass
class MacroState:
    risk_score:   int          # 0-100 aggregated
    events:       List[MacroEvent] = field(default_factory=list)
    halt_trading: bool = False
    close_all:    bool = False
    timestamp:    datetime = field(default_factory=datetime.now)


# ─────────────────────────────────────────────
# GDELT — Geopolitical Tension
# ─────────────────────────────────────────────
_GDELT_CACHE: dict = {}
_GDELT_CACHE_TTL = 14400  # 4 hours — GDELT rate-limits aggressively; no need for sub-hour freshness
_GDELT_RATE_LIMIT_UNTIL: float = 0.0  # epoch seconds; if set, all GDELT calls are skipped until then


class GDELTMonitor:
    """
    GDELT monitors news in 100+ languages globally.
    We query for tone (negative = tension) and volume spikes.
    Free, no API key required.
    """
    BASE_URL = "https://api.gdeltproject.org/api/v2/doc/doc"

    CONFLICT_KEYWORDS = [
        "military", "attack", "invasion", "conflict", "war",
        "sanctions", "blockade", "missile", "nuclear", "coup",
        "protest", "riot", "outbreak", "pandemic", "famine",
        "earthquake", "tsunami", "explosion", "assassination"
    ]

    @staticmethod
    def fetch_tension_score(query: str = "conflict OR war OR attack OR sanctions",
                            hours_back: int = 24) -> Tuple[float, List[Dict]]:
        """
        Returns (tension_score 0-10, list of events).
        Higher score = more geopolitical tension detected.
        Caches results for _GDELT_CACHE_TTL seconds. Retries on 429 with
        exponential backoff (5s, 10s, 20s) before giving up.
        """
        global _GDELT_RATE_LIMIT_UNTIL
        cache_key = f"{query}|{hours_back}"
        now = time.time()

        # Global cooldown — skip all GDELT calls until rate-limit window clears
        if now < _GDELT_RATE_LIMIT_UNTIL:
            wait_min = int((_GDELT_RATE_LIMIT_UNTIL - now) / 60)
            logger.debug(f"GDELT global cooldown active ({wait_min}m remaining) - returning cached/empty")
            if cache_key in _GDELT_CACHE:
                return _GDELT_CACHE[cache_key]["score"], _GDELT_CACHE[cache_key]["events"]
            return 0.0, []

        if cache_key in _GDELT_CACHE:
            entry = _GDELT_CACHE[cache_key]
            if now - entry["ts"] < _GDELT_CACHE_TTL:
                logger.debug(f"GDELT cache hit for '{query}'")
                return entry["score"], entry["events"]

        try:
            params = {
                "query":      query,
                "mode":       "artlist",
                "maxrecords": 50,
                "format":     "json",
                "timespan":   f"{hours_back}h",
                "sort":       "toneasc",  # Most negative tone first
            }

            resp = None
            for attempt in range(3):
                resp = requests.get(GDELTMonitor.BASE_URL, params=params, timeout=20)
                if resp.status_code == 429:
                    backoff = 15 * (2 ** attempt)  # 15s, 30s, 60s
                    if attempt < 2:
                        logger.warning(f"GDELT 429 rate limit, retrying in {backoff}s (attempt {attempt + 1}/3)")
                        time.sleep(backoff)
                    else:
                        # Set global cooldown for 2 hours to protect subsequent region queries
                        _GDELT_RATE_LIMIT_UNTIL = now + 7200
                        logger.warning("GDELT 429 - all retries exhausted; global cooldown 2h")
                        return 0.0, []
                else:
                    break  # Success or non-429 error — handle below

            if resp is None or resp.status_code != 200:
                logger.warning(f"GDELT returned {resp.status_code if resp else 'no response'}")
                return 0.0, []

            raw_text = (resp.text or "").strip()
            if not raw_text:
                logger.warning("GDELT returned empty body - skipping")
                return 0.0, []

            try:
                data = resp.json()
            except (ValueError, Exception) as _je:
                logger.debug(f"GDELT non-JSON response (len={len(raw_text)}): {_je} - skipping")
                # Set global cooldown — server is clearly not serving data right now
                _GDELT_RATE_LIMIT_UNTIL = time.time() + 7200
                return 0.0, []

            articles = data.get("articles", [])
            if not articles:
                return 0.0, []

            # Score based on volume and average tone (negative = bad)
            tones = [float(a.get("tone", 0)) for a in articles if a.get("tone")]
            avg_tone = sum(tones) / len(tones) if tones else 0
            volume_score = min(len(articles) / 50 * 5, 5)  # 0-5 based on article count
            tone_score   = min(abs(min(avg_tone, 0)) / 10 * 5, 5)  # 0-5 based on negativity
            total_score  = volume_score + tone_score

            events = [{
                "title":  a.get("title", ""),
                "source": a.get("domain", ""),
                "tone":   a.get("tone", 0),
                "url":    a.get("url", ""),
            } for a in articles[:5]]

            logger.info(f"GDELT: {len(articles)} articles | avg tone {avg_tone:.1f} | score {total_score:.1f}")
            result_score = round(total_score, 1)
            _GDELT_CACHE[cache_key] = {"ts": now, "score": result_score, "events": events}
            return result_score, events

        except Exception as e:
            logger.error(f"GDELT error: {e}")
            return 0.0, []

    @staticmethod
    def detect_regional_crisis() -> List[MacroEvent]:
        """Scan for regional crises that could move specific sectors."""
        macro_events = []

        regional_queries = {
            "Middle East":    ("Israel OR Iran OR Saudi OR Gaza OR Yemen", ["OIL", "DEFENSE", "SHIPPING"]),
            "East Asia":      ("China OR Taiwan OR North Korea OR semiconductor", ["TECH", "SEMICONDUCTOR", "SHIPPING"]),
            "Eastern Europe": ("Russia OR Ukraine OR NATO OR Poland", ["ENERGY", "DEFENSE", "AGRICULTURE"]),
            "Global Supply":  ("supply chain OR port OR shipping OR container", ["SHIPPING", "RETAIL", "MANUFACTURING"]),
        }

        for region, (query, sectors) in regional_queries.items():
            score, events = GDELTMonitor.fetch_tension_score(query, hours_back=48)
            if score >= 4.0:
                opportunity = GDELTMonitor._map_opportunity(region, sectors)
                macro_events.append(MacroEvent(
                    source=f"GDELT/{region}",
                    description=f"Elevated tension in {region}: {events[0]['title'][:100] if events else 'Multiple reports'}",
                    score=score,
                    region=region,
                    sectors=sectors,
                    opportunity=opportunity,
                    raw_data={"articles": events}
                ))
            time.sleep(1)  # Rate limiting

        return macro_events

    @staticmethod
    def _map_opportunity(region: str, sectors: List[str]) -> str:
        """Map regional crisis to non-obvious trading opportunities."""
        mappings = {
            "Middle East":    "Long: oil producers, defense contractors (small arms/ammunition), tanker stocks. Short: airlines, tourism",
            "East Asia":      "Long: domestic semiconductor fabs, defense electronics, rare earth alternatives. Short: companies with China supply chain exposure",
            "Eastern Europe": "Long: LNG exporters, European defense, grain traders, cybersecurity. Short: European auto, luxury goods",
            "Global Supply":  "Long: domestic manufacturers, air freight, 3PL logistics. Short: just-in-time retailers, auto assembly",
        }
        return mappings.get(region, f"Review exposure to: {', '.join(sectors)}")


# ─────────────────────────────────────────────
# NASA FIRMS — Satellite Fire/Conflict Detection
# ─────────────────────────────────────────────
class FIRMSMonitor:
    """
    NASA FIRMS detects fires globally via satellite.
    Anomalous fire clusters in non-wildfire regions = conflict indicator.
    Free, no API key required for basic CSV data.
    """
    BASE_URL = "https://firms.modaps.eosdis.nasa.gov/data/active_fire/modis-c6.1/csv"

    # Regions of economic significance to monitor
    WATCH_REGIONS = {
        "Middle East":  {"lat": (20, 40), "lon": (35, 65)},
        "Ukraine":      {"lat": (44, 52), "lon": (22, 40)},
        "Taiwan Strait":{"lat": (22, 27), "lon": (118, 123)},
        "Venezuela":    {"lat": (1,  12), "lon": (-73, -60)},
        "West Africa":  {"lat": (4,  20), "lon": (-18, 15)},
    }

    @staticmethod
    def detect_anomalies() -> List[MacroEvent]:
        """
        Detect unusual fire clusters in geopolitically sensitive regions.
        Compares current 24h to 7-day average — spike = anomaly.

        Cached to data/firms_events_cache.json (3600s TTL): the MODIS 7-day
        CSV is multi-MB and fire clusters don't shift sub-hourly. Caching here
        (not only in get_signal_block) also spares run_scan() the re-download.
        """
        _CACHE = "data/firms_events_cache.json"
        _c = _load_cache(_CACHE, 3600)
        if _c is not None:
            try:
                return [MacroEvent(**e) for e in _c]
            except Exception:
                pass
        events = []
        try:
            # Fetch last 7 days of global fire data
            url = f"{FIRMSMonitor.BASE_URL}/MODIS_C6_1_Global_7d.csv"
            resp = requests.get(url, timeout=30)
            if resp.status_code != 200:
                logger.warning(f"FIRMS data unavailable: {resp.status_code}")
                return []

            from io import StringIO
            df = pd.read_csv(StringIO(resp.text))
            df["acq_date"] = pd.to_datetime(df["acq_date"])
            today = pd.Timestamp.now().normalize()
            yesterday = today - timedelta(days=1)

            for region, bounds in FIRMSMonitor.WATCH_REGIONS.items():
                mask = (
                    (df["latitude"]  >= bounds["lat"][0]) &
                    (df["latitude"]  <= bounds["lat"][1]) &
                    (df["longitude"] >= bounds["lon"][0]) &
                    (df["longitude"] <= bounds["lon"][1])
                )
                region_df = df[mask]

                recent  = len(region_df[region_df["acq_date"] >= yesterday])
                baseline = len(region_df) / 7  # Daily average over 7 days

                if baseline > 0 and recent > baseline * 2.5 and recent > 10:
                    spike_factor = recent / baseline
                    score = min(spike_factor * 2, 10)
                    events.append(MacroEvent(
                        source=f"NASA FIRMS/{region}",
                        description=f"Fire anomaly in {region}: {recent} detections vs {baseline:.0f} daily avg ({spike_factor:.1f}x spike)",
                        score=round(score, 1),
                        region=region,
                        sectors=["DEFENSE", "OIL", "AGRICULTURE"],
                        opportunity=f"Investigate conflict indicators in {region} — check GDELT and Reddit for confirmation",
                        raw_data={"recent": recent, "baseline": baseline}
                    ))
                    logger.info(f"FIRMS anomaly: {region} - {spike_factor:.1f}x spike")

            # Only reached on a successful download+parse — never cache a failed
            # fetch (an empty cache from a dark feed would read as 'no anomaly').
            _save_cache(_CACHE, [
                {"source": e.source, "description": e.description, "score": e.score,
                 "region": e.region, "sectors": e.sectors, "opportunity": e.opportunity,
                 "raw_data": e.raw_data}
                for e in events
            ])
        except Exception as e:
            logger.error(f"FIRMS error: {e}")

        return events


# ─────────────────────────────────────────────
# Reddit Monitor
# ─────────────────────────────────────────────
_REDDIT_HEADERS = {"User-Agent": "BattureBot/1.0 (personal trading bot)"}


class RedditMonitor:
    """
    Monitors Reddit for velocity spikes and sentiment on
    geopolitical events and individual stocks.
    Uses Reddit's public .json endpoints — no OAuth required.
    """

    def get_hot_posts(self, subreddit: str, limit: int = 25) -> List[Dict]:
        if reddit_cb.is_open():
            return []
        try:
            resp = requests.get(
                f"https://www.reddit.com/r/{subreddit}/hot.json",
                headers=_REDDIT_HEADERS,
                params={"limit": limit},
                timeout=10
            )
            if resp.status_code == 403:
                reddit_cb.record_403()
                return []
            if resp.status_code == 200:
                reddit_cb.record_success()
                posts = resp.json()["data"]["children"]
                return [{
                    "title":       p["data"]["title"],
                    "score":       p["data"]["score"],
                    "comments":    p["data"]["num_comments"],
                    "upvote_ratio": p["data"]["upvote_ratio"],
                    "created":     datetime.fromtimestamp(p["data"]["created_utc"]),
                    "url":         p["data"]["url"],
                } for p in posts]
        except Exception as e:
            logger.error(f"Reddit fetch error ({subreddit}): {e}")
        return []

    def scan_for_events(self) -> List[MacroEvent]:
        """
        Detect velocity spikes — posts gaining unusual traction
        on geopolitical or market-moving topics.
        """
        events = []
        geo_keywords = [
            "war", "invasion", "attack", "sanctions", "conflict",
            "outbreak", "crisis", "collapse", "coup", "explosion",
            "pandemic", "shortage", "blockade", "nuclear"
        ]
        market_keywords = [
            "squeeze", "short", "bankruptcy", "fraud", "recall",
            "FDA", "SEC", "investigation", "acquisition", "merger"
        ]

        for subreddit in REDDIT_SUBREDDITS:
            posts = self.get_hot_posts(subreddit)
            if not posts:
                continue

            for post in posts:
                title_lower = post["title"].lower()
                geo_hits    = sum(1 for k in geo_keywords    if k in title_lower)
                mkt_hits    = sum(1 for k in market_keywords if k in title_lower)

                # High engagement + keyword hit = signal
                engagement = post["score"] + (post["comments"] * 3)
                if engagement > 1000 and (geo_hits >= 2 or mkt_hits >= 2):
                    score = min((geo_hits + mkt_hits) * 1.5 + (engagement / 5000), 10)
                    events.append(MacroEvent(
                        source=f"Reddit/r/{subreddit}",
                        description=post["title"][:200],
                        score=round(score, 1),
                        region="Global",
                        sectors=self._infer_sectors(title_lower),
                        opportunity=self._infer_opportunity(title_lower),
                        raw_data=post
                    ))

            time.sleep(1)

        return events

    @staticmethod
    def _infer_sectors(text: str) -> List[str]:
        sector_map = {
            "oil": "ENERGY", "gas": "ENERGY", "pipeline": "ENERGY",
            "chip": "SEMICONDUCTOR", "semiconductor": "SEMICONDUCTOR",
            "bank": "FINANCIALS", "fed": "FINANCIALS", "rate": "FINANCIALS",
            "pharma": "HEALTHCARE", "drug": "HEALTHCARE", "fda": "HEALTHCARE",
            "defense": "DEFENSE", "military": "DEFENSE", "weapon": "DEFENSE",
            "ship": "SHIPPING", "port": "SHIPPING", "freight": "SHIPPING",
            "food": "AGRICULTURE", "grain": "AGRICULTURE", "wheat": "AGRICULTURE",
        }
        return list(set(v for k, v in sector_map.items() if k in text)) or ["BROAD MARKET"]

    @staticmethod
    def _infer_opportunity(text: str) -> str:
        if any(w in text for w in ["war", "invasion", "attack", "conflict"]):
            return "Review defense, energy, and safe-haven assets"
        if any(w in text for w in ["pandemic", "outbreak", "virus"]):
            return "Review medical supplies, oxygen, pharma supply chain — not just biotech"
        if any(w in text for w in ["sanction", "blockade"]):
            return "Review commodity producers, alternative suppliers"
        if any(w in text for w in ["merger", "acquisition"]):
            return "Review target sector for sympathy moves"
        return "Monitor for developing situation"


# ─────────────────────────────────────────────
# SEC EDGAR — Insider Selling Clusters
# ─────────────────────────────────────────────
class EDGARMonitor:
    """
    Monitors Form 4 filings for unusual insider selling clusters.
    Multiple insiders selling at once = early warning signal.
    """
    BASE_URL = "https://efts.sec.gov/LATEST/search-index"

    @staticmethod
    def get_recent_form4(days_back: int = 3) -> List[Dict]:
        """Fetch recent Form 4 insider filings."""
        try:
            resp = requests.get(
                "https://efts.sec.gov/LATEST/search-index?q=%22form+4%22&dateRange=custom"
                f"&startdt={(datetime.now()-timedelta(days=days_back)).strftime('%Y-%m-%d')}"
                "&enddt=" + datetime.now().strftime('%Y-%m-%d') +
                "&forms=4",
                headers={"User-Agent": "TradingBot research@example.com"},
                timeout=15
            )
            if resp.status_code == 200:
                return resp.json().get("hits", {}).get("hits", [])
        except Exception as e:
            logger.error(f"EDGAR error: {e}")
        return []

    @staticmethod
    def detect_cluster_selling(symbol: str) -> Optional[MacroEvent]:
        """
        Detect if multiple insiders are selling the same stock
        within a short window — a strong negative signal.
        """
        try:
            resp = requests.get(
                f"https://efts.sec.gov/LATEST/search-index?q=%22{symbol}%22&forms=4"
                f"&dateRange=custom&startdt={(datetime.now()-timedelta(days=14)).strftime('%Y-%m-%d')}"
                f"&enddt={datetime.now().strftime('%Y-%m-%d')}",
                headers={"User-Agent": "TradingBot research@example.com"},
                timeout=15
            )
            if resp.status_code != 200:
                return None

            filings = resp.json().get("hits", {}).get("hits", [])
            # Count unique filers (insiders)
            filers = set(f.get("_source", {}).get("period_of_report", "") for f in filings)
            if len(filings) >= 3 and len(filers) >= 2:
                return MacroEvent(
                    source=f"SEC EDGAR/{symbol}",
                    description=f"Cluster insider activity: {len(filings)} Form 4 filings from {len(filers)} insiders in 14 days",
                    score=min(len(filings) * 1.5, 10),
                    region="Company-specific",
                    sectors=["SINGLE STOCK"],
                    opportunity=f"Review {symbol} for short entry or exit of long position",
                    raw_data={"filings": len(filings), "filers": len(filers)}
                )
        except Exception as e:
            logger.error(f"EDGAR symbol check error: {e}")
        return None


# ─────────────────────────────────────────────
# Finnhub — News Velocity & Sentiment
# ─────────────────────────────────────────────
class FinnhubMonitor:
    BASE_URL = "https://finnhub.io/api/v1"

    @staticmethod
    def get_market_news(category: str = "general") -> List[Dict]:
        try:
            resp = requests.get(
                f"{FinnhubMonitor.BASE_URL}/news",
                params={"category": category, "token": FINNHUB_API_KEY},
                timeout=10
            )
            if resp.status_code == 200:
                return resp.json()[:20]
        except Exception as e:
            logger.error(f"Finnhub news error: {e}")
        return []

    @staticmethod
    def get_symbol_sentiment(symbol: str) -> Optional[Dict]:
        try:
            resp = requests.get(
                f"{FinnhubMonitor.BASE_URL}/news-sentiment",
                params={"symbol": symbol, "token": FINNHUB_API_KEY},
                timeout=10
            )
            if resp.status_code == 200:
                return resp.json()
        except Exception as e:
            logger.error(f"Finnhub sentiment error: {e}")
        return None

    @staticmethod
    def detect_news_velocity_spike() -> List[MacroEvent]:
        """Detect unusual news volume — precedes market moves."""
        events = []
        news = FinnhubMonitor.get_market_news("general")
        if not news:
            return []

        # Group by category and count
        categories: Dict[str, int] = {}
        for article in news:
            cat = article.get("category", "general")
            categories[cat] = categories.get(cat, 0) + 1

        for cat, count in categories.items():
            if count >= 5:  # Unusual concentration
                score = min(count / 2, 10)
                events.append(MacroEvent(
                    source="Finnhub/NewsVelocity",
                    description=f"Elevated news volume in '{cat}': {count} articles in last fetch",
                    score=round(score, 1),
                    region="Global",
                    sectors=[cat.upper()],
                    opportunity="Monitor affected sector for entry/exit signals",
                    raw_data={"category": cat, "count": count}
                ))

        return events


# ─────────────────────────────────────────────
# ADS-B Exchange — Private Aviation Anomalies
# ─────────────────────────────────────────────
class AircraftMonitor:
    """
    Unusual private jet clusters = M&A activity, executive movements.
    Uses free ADS-B Exchange API.
    """
    BASE_URL = "https://adsbexchange-com1.p.rapidapi.com/v2"

    @staticmethod
    def detect_unusual_movements() -> List[MacroEvent]:
        """
        Detect clusters of private jets flying to unusual destinations.
        Known M&A signal — bankers and executives traveling together.
        """
        # Note: Full ADS-B Exchange API requires RapidAPI key
        # Free tier limited — this scaffolds the logic for when key is available
        logger.info("ADS-B Monitor: Requires RapidAPI key for full functionality")
        return []


# ─────────────────────────────────────────────
# SPR Sour Runway Monitor
# ─────────────────────────────────────────────
def detect_spr_sour_runway() -> List[MacroEvent]:
    """
    Fetch DOE SPR sour crude runway from data_sources/spr_sour_signal.py and
    emit MacroEvents when the runway falls below alert/warning thresholds.
    Returns an empty list on any failure (non-blocking).
    """
    try:
        import importlib.util, os as _os
        _repo = _os.path.dirname(_os.path.abspath(__file__))
        spec = importlib.util.spec_from_file_location(
            "spr_sour_signal",
            _os.path.join(_repo, "data_sources", "spr_sour_signal.py"),
        )
        if spec is None or spec.loader is None:
            raise ImportError("Cannot locate data_sources/spr_sour_signal.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        signal = mod.get_spr_signal()
    except Exception as exc:
        logger.warning(f"detect_spr_sour_runway failed: {exc}")
        return []

    events: List[MacroEvent] = []
    direction = signal.get("direction", "NEUTRAL")
    runway = signal.get("runway_days")
    exhaustion = signal.get("exhaustion_date", "unknown")
    # runway_days may be absent/non-numeric on a partial signal — format defensively
    runway_str = f"{runway:.0f}" if isinstance(runway, (int, float)) else "?"

    if direction == "BEARISH_ENERGY":
        events.append(MacroEvent(
            source="DOE/EIA SPR sour runway tracker",
            description=(
                f"SPR sour crude runway CRITICAL: {runway_str} days to exhaustion "
                f"(est. {exhaustion}). Gulf Coast sour refinery disruption risk."
            ),
            score=8.0,  # high severity (confidence 0.80 × 10)
            region="US Gulf Coast",
            sectors=["ENERGY", "REFINERS"],
            opportunity="Sour-crude refiner exposure: VLO, MPC, VG, FANG, LNG",
            raw_data={**signal, "confidence": 0.80,
                      "affected_symbols": ["VLO", "MPC", "VG", "FANG", "LNG"]},
        ))
    elif direction == "WARNING_ENERGY":
        events.append(MacroEvent(
            source="DOE/EIA SPR sour runway tracker",
            description=(
                f"SPR sour crude runway WARNING: {runway_str} days (est. exhaustion {exhaustion}). "
                f"Monitor Gulf Coast refinery margins and crude grade spreads."
            ),
            score=7.0,  # medium severity (confidence 0.70 × 10)
            region="US Gulf Coast",
            sectors=["ENERGY", "REFINERS"],
            opportunity="Monitor sour-crude refiners: VLO, MPC, VG, FANG, LNG",
            raw_data={**signal, "confidence": 0.70,
                      "affected_symbols": ["VLO", "MPC", "VG", "FANG", "LNG"]},
        ))

    return events


# ─────────────────────────────────────────────
# Macro Sentinel — Aggregator
# ─────────────────────────────────────────────
class MacroSentinel:
    """
    Runs all monitors, aggregates into a single risk score,
    and triggers alerts when thresholds are crossed.
    """

    def __init__(self):
        self.gdelt   = GDELTMonitor()
        self.firms   = FIRMSMonitor()
        self.reddit  = RedditMonitor()
        self.edgar   = EDGARMonitor()
        self.finnhub = FinnhubMonitor()
        self.last_state: Optional[MacroState] = None

    def run_scan(self, watchlist: List[str] = None) -> MacroState:
        """
        Run full alternative data scan.
        Returns MacroState with risk score and all detected events.
        """
        logger.info("=== Macro Sentinel Scan Starting ===")
        all_events: List[MacroEvent] = []

        # GDELT regional crisis scan
        logger.info("Scanning GDELT...")
        all_events.extend(GDELTMonitor.detect_regional_crisis())

        # NASA FIRMS fire anomalies
        logger.info("Scanning NASA FIRMS...")
        all_events.extend(FIRMSMonitor.detect_anomalies())

        # Reddit velocity
        logger.info("Scanning Reddit...")
        all_events.extend(self.reddit.scan_for_events())

        # Finnhub news velocity
        logger.info("Scanning Finnhub...")
        all_events.extend(FinnhubMonitor.detect_news_velocity_spike())

        # EDGAR insider selling for watchlist symbols
        if watchlist:
            logger.info("Scanning SEC EDGAR insider filings...")
            for symbol in watchlist[:10]:  # Limit to avoid rate limiting
                event = EDGARMonitor.detect_cluster_selling(symbol)
                if event:
                    all_events.append(event)
                time.sleep(0.5)

        # SPR sour crude runway — DOE physical shortage tracker
        logger.info("Scanning SPR sour runway...")
        all_events.extend(detect_spr_sour_runway())

        risk_score = _compute_risk_score(all_events)

        state = MacroState(
            risk_score   = risk_score,
            events       = all_events,
            halt_trading = risk_score >= MACRO_RISK_HALT,
            close_all    = risk_score >= MACRO_RISK_CLOSE,
        )

        self._handle_alerts(state)
        self.last_state = state

        logger.info(f"=== Macro Scan Complete | Risk Score: {risk_score}/100 | Events: {len(all_events)} ===")
        return state

    def _handle_alerts(self, state: MacroState):
        """Send Slack alerts for significant events."""
        # Alert on high-risk events individually
        for event in state.events:
            if event.score >= 6.0:
                SlackAlerter.macro_event(
                    event=event.description,
                    risk_score=int(event.score * 10),
                    affected_sectors=event.sectors,
                    opportunity=event.opportunity
                )

        # Black swan warning
        if state.close_all:
            SlackAlerter.black_swan_warning(
                source="Macro Sentinel",
                description=f"Aggregate risk score {state.risk_score}/100 — all position closure recommended",
                risk_score=state.risk_score,
                recommended_action="Close all positions, halt new entries, review macro events"
            )
        elif state.halt_trading:
            SlackAlerter.send(
                f"Risk score {state.risk_score}/100 — new entries halted. Monitoring existing positions closely.",
                alert_type="warning"
            )

    def get_sector_exposure_risk(self, symbol: str, sector: str) -> float:
        """
        Returns 0-1 risk multiplier for a symbol given current macro events.
        Used by trade_decider to adjust position sizing.
        """
        if not self.last_state:
            return 0.0
        affected = [e for e in self.last_state.events if sector in e.sectors]
        if not affected:
            return 0.0
        return min(sum(e.score for e in affected) / 10, 1.0)


# ─────────────────────────────────────────────
# Cache Helpers
# ─────────────────────────────────────────────
def _load_cache(path: str, ttl_seconds: int) -> Optional[dict]:
    try:
        if os.path.exists(path):
            if time.time() - os.path.getmtime(path) < ttl_seconds:
                with open(path) as f:
                    return json.load(f)
    except Exception:
        pass
    return None


def _save_cache(path: str, data) -> None:
    try:
        dir_name = os.path.dirname(path)
        if dir_name:
            os.makedirs(dir_name, exist_ok=True)
        with open(path, "w") as f:
            json.dump(data, f)
    except Exception:
        pass


# ─────────────────────────────────────────────
# Region Classifier (shared by ADS-B and AIS)
# ─────────────────────────────────────────────
def _classify_region(lat: float, lon: float) -> str:
    if 26.0 <= lat <= 27.5 and 56.0 <= lon <= 57.5:
        return "Strait of Hormuz"
    if 11.5 <= lat <= 13.0 and 43.0 <= lon <= 45.0:
        return "Bab el-Mandeb"
    if 29.5 <= lat <= 31.5 and 32.0 <= lon <= 33.0:
        return "Suez Canal"
    if 22.0 <= lat <= 26.0 and 119.0 <= lon <= 121.5:
        return "Taiwan Strait"
    # Persian Gulf sub-region (before broad Middle East catch)
    if 23.0 <= lat <= 27.0 and 50.0 <= lon <= 56.0:
        return "Persian Gulf"
    if 20.0 <= lat <= 40.0 and 35.0 <= lon <= 65.0:
        return "Middle East"
    if 44.0 <= lat <= 52.0 and 22.0 <= lon <= 40.0:
        return "Eastern Europe"
    if 22.0 <= lat <= 53.0 and 73.0 <= lon <= 135.0:
        return "East Asia"
    # CONUS — North Carolina / Fort Liberty corridor
    if 33.0 <= lat <= 37.0 and -82.0 <= lon <= -76.0:
        return "CONUS East (NC)"
    return "Other"


# ─────────────────────────────────────────────
# ADS-B Flight Tracking (adsb.lol + OpenSky)
# ─────────────────────────────────────────────
_MILITARY_PREFIXES = ("RCH", "REACH", "VENUS", "IRON", "JAKE", "TOPAZ", "DOOM", "GHOST")

# Shared raw ADS-B military feed (dedup). Three consumers — fetch_adsb_anomalies,
# fetch_gps_jamming, fetch_military_departure_surges — previously each made their
# own GET to adsb.lol/v2/mil every scan, so the same payload was pulled up to 3x
# per cycle. They now share one cached raw fetch.
_ADSB_MIL_RAW_CACHE = "data/adsb_mil_raw_cache.json"
_ADSB_MIL_LOCK = threading.Lock()


def _fetch_adsb_mil_raw():
    """Fetch adsb.lol's military aircraft feed once and share it across all
    consumers. Returns the raw ``ac`` aircraft list on success (possibly empty),
    or ``None`` if the feed could not be reached.

    Cache: data/adsb_mil_raw_cache.json, 300s TTL. Only successful responses are
    cached — a failed fetch never writes, so a dark feed can never masquerade as
    'zero military aircraft' (fail-open guard). A double-checked lock collapses
    the concurrent ThreadPoolExecutor callers in get_signal_block to a single GET
    and prevents concurrent (non-atomic) cache writes.
    """
    cached = _load_cache(_ADSB_MIL_RAW_CACHE, 300)
    if cached is not None:
        return cached
    with _ADSB_MIL_LOCK:
        # Re-check inside the lock: a sibling thread may have populated it.
        cached = _load_cache(_ADSB_MIL_RAW_CACHE, 300)
        if cached is not None:
            return cached
        try:
            resp = requests.get("https://api.adsb.lol/v2/mil", timeout=15)
            if resp.status_code != 200:
                logger.warning(f"adsb.lol/v2/mil returned {resp.status_code}")
                return None
            ac = resp.json().get("ac", [])
        except Exception as e:
            logger.warning(f"adsb.lol/v2/mil fetch failed: {e}")
            return None
        _save_cache(_ADSB_MIL_RAW_CACHE, ac)
        return ac


def fetch_adsb_anomalies() -> list:
    """
    Pull military/unusual aircraft from adsb.lol public API and OpenSky Network.
    Returns list of flagged aircraft with callsign, position, and anomaly_type.
    Cache: data/adsb_cache.json, 5-minute TTL.
    """
    CACHE_PATH = "data/adsb_cache.json"
    cached = _load_cache(CACHE_PATH, 300)
    if cached is not None:
        return cached

    flagged = []

    # adsb.lol — military aircraft endpoint (shared raw fetch, no key required)
    ac_list = _fetch_adsb_mil_raw()
    if ac_list is None:
        try:
            import signal_health as _sh
            _sh.update_signal_health("adsb", "error", "adsb.lol/v2/mil unavailable")
        except Exception:
            pass
    else:
        for ac in ac_list:
            callsign = (ac.get("flight") or "").strip()
            lat, lon  = ac.get("lat"), ac.get("lon")
            if not (lat and lon):
                continue
            anomaly = (
                "high_value_transport"
                if any(callsign.upper().startswith(p) for p in _MILITARY_PREFIXES)
                else "military_tracked"
            )
            flagged.append({
                "callsign": callsign,
                "lat": lat,
                "lon": lon,
                "altitude": ac.get("alt_baro"),
                "speed": ac.get("gs"),
                "region": _classify_region(lat, lon),
                "anomaly_type": anomaly,
                "source": "adsb.lol",
            })

    # OpenSky Network — cross-check with military callsigns
    try:
        resp = requests.get(
            "https://opensky-network.org/api/states/all",
            timeout=15,
        )
        if resp.status_code == 200:
            for state in (resp.json().get("states") or []):
                callsign = (state[1] or "").strip()
                if not any(callsign.upper().startswith(p) for p in _MILITARY_PREFIXES):
                    continue
                lat, lon = state[6], state[5]
                if lat and lon:
                    flagged.append({
                        "callsign": callsign,
                        "lat": lat,
                        "lon": lon,
                        "altitude": state[7],
                        "speed": state[9],
                        "region": _classify_region(lat, lon),
                        "anomaly_type": "military_callsign",
                        "source": "opensky",
                    })
    except Exception as e:
        logger.warning(f"OpenSky fetch failed: {e}")

    _save_cache(CACHE_PATH, flagged)
    logger.info(f"ADS-B: {len(flagged)} military/unusual aircraft flagged")
    try:
        import signal_health as _sh
        _sh.update_signal_health("adsb", "ok")
    except Exception:
        pass
    return flagged


# ─────────────────────────────────────────────
# GPS Jamming Detection (adsb.lol NACp analysis)
# ─────────────────────────────────────────────
def fetch_gps_jamming() -> list:
    """
    Detect GPS jamming zones by analyzing NACp (Navigation Accuracy Category
    for Position) values from ADS-B data. Low NACp (0-6) indicates poor GPS
    accuracy — consistent clusters of low-NACp aircraft suggest active jamming
    or spoofing, as observed in conflict zones (Eastern Mediterranean, Baltic).

    Inspired by the Osiris OSINT platform methodology. Aircraft are grouped into
    1-degree lat/lon grid cells; cells with 3+ low-NACp aircraft are flagged as
    jamming zones. Uses adsb.lol military endpoint (same source as fetch_adsb_anomalies).
    Cache: data/gps_jamming_cache.json, 5-minute TTL.

    Returns list of dicts:
        {"lat": float, "lon": float, "region": str, "aircraft_count": int, "avg_nacp": float}
    """
    CACHE_PATH = "data/gps_jamming_cache.json"
    cached = _load_cache(CACHE_PATH, 300)
    if cached is not None:
        return cached

    jamming_zones: list = []
    low_nacp_count: int = 0

    try:
        aircraft = _fetch_adsb_mil_raw()  # shared raw feed (dedup)
        if aircraft is not None:
            # Filter for aircraft with low NACp (NACp < 7 = poor GPS accuracy)
            low_nacp = []
            for ac in aircraft:
                nacp = ac.get("nacp")
                lat  = ac.get("lat")
                lon  = ac.get("lon")
                if nacp is None or lat is None or lon is None:
                    continue
                try:
                    nacp_val = int(nacp)
                    lat_val  = float(lat)
                    lon_val  = float(lon)
                except (ValueError, TypeError):
                    continue
                if nacp_val < 7:
                    low_nacp.append({"lat": lat_val, "lon": lon_val, "nacp": nacp_val})

            low_nacp_count = len(low_nacp)

            # Group into 1-degree lat/lon grid cells
            grid: dict = defaultdict(list)
            for ac in low_nacp:
                cell_lat = int(ac["lat"])
                cell_lon = int(ac["lon"])
                grid[(cell_lat, cell_lon)].append(ac["nacp"])

            # Flag grid cells with 3+ low-NACp aircraft as jamming zones
            for (cell_lat, cell_lon), nacps in grid.items():
                if len(nacps) >= 3:
                    center_lat = cell_lat + 0.5
                    center_lon = cell_lon + 0.5
                    jamming_zones.append({
                        "lat":            center_lat,
                        "lon":            center_lon,
                        "region":         _classify_region(center_lat, center_lon),
                        "aircraft_count": len(nacps),
                        "avg_nacp":       round(sum(nacps) / len(nacps), 2),
                    })
        else:
            logger.warning("GPS jamming fetch: adsb.lol/v2/mil unavailable")

    except Exception as e:
        logger.warning(f"GPS jamming fetch failed: {e}")

    _save_cache(CACHE_PATH, jamming_zones)
    logger.info(f"GPS jamming: {len(jamming_zones)} zones from {low_nacp_count} low-NACp aircraft")
    return jamming_zones


# ─────────────────────────────────────────────
# AIS Maritime Tracking (AISstream.io)
# ─────────────────────────────────────────────
_CHOKEPOINTS = {
    "Strait of Hormuz": {"lat": (26.0, 27.5), "lon": (56.0, 57.5)},
    "Bab el-Mandeb":    {"lat": (11.5, 13.0), "lon": (43.0, 45.0)},
    "Suez Canal":       {"lat": (29.5, 31.5), "lon": (32.0, 33.0)},
    "Taiwan Strait":    {"lat": (22.0, 26.0), "lon": (119.0, 121.5)},
}


def _ais_unavailable(reason: str) -> list:
    """C-003: degrade maritime intel to a DATA_UNAVAILABLE sentinel (not an empty
    list) when the AIS feed cannot be reached. An empty list means "connected, zero
    vessels at chokepoints"; this sentinel means "could not collect data at all".
    A dark feed during a Strait-of-Hormuz crisis must never read as 'all clear'."""
    return [{"status": "DATA_UNAVAILABLE", "source": "ais", "reason": reason}]


# ─────────────────────────────────────────────
# Military Base Departure Surge Detector (MAC-ADSB-001)
# ─────────────────────────────────────────────

def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in km between two (lat, lon) points."""
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2
         + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2))
         * math.sin(dlon / 2) ** 2)
    return R * 2 * math.asin(min(1.0, a ** 0.5))


_MONITORED_BASES_CACHE: list | None = None

def _load_monitored_bases() -> list:
    """Load strategic_locations.json entries with adsb_monitoring field. Module-level cache."""
    global _MONITORED_BASES_CACHE
    if _MONITORED_BASES_CACHE is not None:
        return _MONITORED_BASES_CACHE
    try:
        with open("data/strategic_locations.json") as f:
            data = json.load(f)
        _MONITORED_BASES_CACHE = [
            loc for loc in data.get("locations", [])
            if loc.get("adsb_monitoring")
        ]
        logger.info(f"MAC-ADSB: loaded {len(_MONITORED_BASES_CACHE)} monitored bases from strategic_locations.json")
    except Exception as e:
        logger.warning(f"MAC-ADSB: failed to load strategic_locations.json: {e}")
        _MONITORED_BASES_CACHE = []
    return _MONITORED_BASES_CACHE


# Proximity radius for "near a base" in km
_BASE_PROXIMITY_KM = 75


def fetch_military_departure_surges() -> list:
    """
    Detect coordinated military aircraft surges near monitored airbases by
    cross-referencing live ADS-B positions against strategic_locations.json
    entries with adsb_monitoring=True.

    For each monitored base:
      - Count military-prefix aircraft currently within _BASE_PROXIMITY_KM
      - Compare against per-base baseline_daily_movements
      - Fire a surge event when count >= baseline * surge_threshold

    Baseline comparison uses the static baseline_daily_movements calibrated in
    strategic_locations.json.  A rolling window in data/adsb_base_baseline.json
    accumulates per-base counts across scan cycles for trend context.

    Event types:
      GEO_EVACUATION_GULF   — Gulf bases (Al Udeid, Al Dhafra, PSAB)
      GEO_STAGING_CONUS     — CONUS staging (Fort Liberty = 82nd Airborne)
      GEO_SURGE             — All other monitored bases (Ramstein, Incirlik, etc.)

    Returns list of dicts (empty if no surge detected or API down).
    Cache: data/adsb_surge_cache.json, 5-minute TTL.
    """
    CACHE_PATH    = "data/adsb_surge_cache.json"
    BASELINE_PATH = "data/adsb_base_baseline.json"

    cached = _load_cache(CACHE_PATH, 300)
    if cached is not None:
        return cached

    bases = _load_monitored_bases()
    if not bases:
        return []

    # Pull live military aircraft (shared raw feed, dedup)
    aircraft = _fetch_adsb_mil_raw()
    if aircraft is None:
        logger.warning("MAC-ADSB: adsb.lol/v2/mil unavailable")
        return []

    # Filter to military-prefix aircraft with valid positions
    mil_aircraft = []
    for ac in aircraft:
        callsign = (ac.get("flight") or "").strip().upper()
        lat, lon = ac.get("lat"), ac.get("lon")
        if not (lat and lon):
            continue
        if any(callsign.startswith(p) for p in _MILITARY_PREFIXES):
            mil_aircraft.append({
                "callsign": callsign,
                "lat": float(lat),
                "lon": float(lon),
                "alt": ac.get("alt_baro"),
                "speed": ac.get("gs"),
            })

    # Load / update rolling baseline
    try:
        with open(BASELINE_PATH) as f:
            baseline_data: dict = json.load(f)
    except Exception:
        baseline_data = {}

    now_ts = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    surges = []

    for base in bases:
        base_id   = base["id"]
        base_lat  = float(base["lat"])
        base_lon  = float(base["lon"])
        mon       = base["adsb_monitoring"]
        static_bl = mon.get("baseline_daily_movements", 10)
        thresh    = mon.get("surge_threshold", 2.0)

        # Count military aircraft within proximity radius
        nearby = [
            ac for ac in mil_aircraft
            if _haversine_km(base_lat, base_lon, ac["lat"], ac["lon"]) <= _BASE_PROXIMITY_KM
        ]
        current_count = len(nearby)

        # Update rolling baseline (simple list of recent counts)
        base_history: list = baseline_data.get(base_id, [])
        base_history.append({"ts": now_ts, "count": current_count})
        # Keep last 288 entries (~24h at 5-min intervals)
        baseline_data[base_id] = base_history[-288:]

        # Use rolling mean if we have enough history, else use static baseline
        if len(base_history) >= 6:
            rolling_mean = sum(h["count"] for h in base_history[-72:]) / min(len(base_history), 72)
            effective_bl = max(static_bl, rolling_mean)
        else:
            effective_bl = static_bl

        surge_ratio = current_count / effective_bl if effective_bl > 0 else 0.0

        if surge_ratio >= thresh and current_count >= 2:
            # Classify event type by base tier and region
            country = base.get("country", "")
            if country in ("QA", "AE", "SA") and base.get("tier") in ("critical", "high"):
                event_type = "GEO_EVACUATION_GULF"
            elif country == "US" and "deployment" in base.get("type", ""):
                event_type = "GEO_STAGING_CONUS"
            else:
                event_type = "GEO_SURGE"

            surges.append({
                "event_type":        event_type,
                "base_id":           base_id,
                "base_name":         base["name"],
                "country":           country,
                "lat":               base_lat,
                "lon":               base_lon,
                "region":            _classify_region(base_lat, base_lon),
                "current_count":     current_count,
                "effective_baseline": round(effective_bl, 1),
                "surge_ratio":       round(surge_ratio, 2),
                "surge_threshold":   thresh,
                "nearby_callsigns":  [ac["callsign"] for ac in nearby],
                "watch_for":         mon.get("watch_for", []),
                "interpretation":    mon.get("interpretation", ""),
                "timestamp":         now_ts,
                "source":            "adsb.lol",
            })
            logger.warning(
                f"MAC-ADSB SURGE [{event_type}] {base['name']}: "
                f"{current_count} aircraft (ratio {surge_ratio:.2f}x, thresh {thresh}x) — "
                f"{mon.get('interpretation', '')}"
            )

    # Persist rolling baseline
    try:
        with open(BASELINE_PATH, "w") as f:
            json.dump(baseline_data, f)
    except Exception as e:
        logger.warning(f"MAC-ADSB: failed to write baseline: {e}")

    _save_cache(CACHE_PATH, surges)
    logger.info(
        f"MAC-ADSB: checked {len(bases)} bases, {len(mil_aircraft)} military aircraft — "
        f"{len(surges)} surges detected"
    )
    return surges


def fetch_ais_anomalies() -> list:
    """
    Pull vessel positions from AISstream.io WebSocket API at strategic chokepoints.

    Tanker-aware upgrade (MAC-AIS-002, 2026-06-11):
      - Subscribes to ShipStaticData in addition to PositionReport to classify vessel types.
      - Persists MMSI→ship_type map across sessions (data/ais_vessel_types.json).
      - Tracks tanker count per chokepoint with rolling 72-scan (~6h) baseline.
      - Fires GEO_TANKER_DIVERSION when tanker count drops >35% below baseline:
        tanker operators divert BEFORE public announcements — this is the leading
        signal for crude supply disruption / Hormuz or Bab el-Mandeb closure risk.

    Tanker detection: IMO ship type 80–89 (crude oil, product, chemical, gas, LNG).
    A dark AIS feed (no key, no connection) returns DATA_UNAVAILABLE sentinel, not
    empty list, so the scorer can distinguish "feed dark" from "no vessels flagged" (C-003).

    AISstream.io is WebSocket-only: wss://stream.aisstream.io/v0/stream
    Requires AIS_API_KEY in config.py.
    Cache: data/ais_cache.json, 10-minute TTL.
    """
    CACHE_PATH        = "data/ais_cache.json"
    TYPE_CACHE_PATH   = "data/ais_vessel_types.json"
    TANKER_BL_PATH    = "data/ais_tanker_baseline.json"
    TANKER_SHIP_TYPES = set(range(80, 90))   # IMO: crude, product, chemical, gas, LNG tankers
    AVOIDANCE_THRESH  = 0.35                 # 35% below baseline = diversion alert
    # Per-chokepoint static floor (tankers per 15s scan window) used before history builds
    STATIC_TANKER_BL  = {
        "Strait of Hormuz": 4,
        "Bab el-Mandeb":    2,
        "Suez Canal":       2,
        "Taiwan Strait":    1,
    }

    cached = _load_cache(CACHE_PATH, 600)
    if cached is not None:
        return cached

    if not AIS_API_KEY:
        logger.warning("AIS_API_KEY not configured - maritime intel DATA_UNAVAILABLE")
        try:
            import signal_health as _sh
            _sh.update_signal_health("ais", "error", "AIS_API_KEY not configured")
        except Exception:
            pass
        return _ais_unavailable("no_api_key")

    try:
        import websocket as _ws_lib
    except ImportError:
        logger.warning("websocket-client not installed - pip install websocket-client")
        return _ais_unavailable("websocket_client_missing")

    # ── Load persistent vessel-type cache (MMSI → ship_type int) ─────────────
    try:
        with open(TYPE_CACHE_PATH) as f:
            vessel_types: dict = json.load(f)
    except Exception:
        vessel_types = {}

    # ── Load tanker rolling baseline ──────────────────────────────────────────
    try:
        with open(TANKER_BL_PATH) as f:
            tanker_bl: dict = json.load(f)
    except Exception:
        tanker_bl = {}

    # Build bounding boxes from all chokepoints in one subscription
    bounding_boxes = [
        [[bounds["lat"][0], bounds["lon"][0]], [bounds["lat"][1], bounds["lon"][1]]]
        for bounds in _CHOKEPOINTS.values()
    ]

    flagged = []
    seen_mmsi: set = set()
    tanker_counts: dict = {cp: 0 for cp in _CHOKEPOINTS}

    try:
        ws = _ws_lib.create_connection(
            "wss://stream.aisstream.io/v0/stream",
            timeout=20,
        )
        ws.send(json.dumps({
            "APIKey":             AIS_API_KEY,
            "BoundingBoxes":      bounding_boxes,
            "FilterMessageTypes": ["PositionReport", "ShipStaticData"],
        }))

        # Collect for 15 seconds (extra 3s vs. v1 to capture ShipStaticData messages)
        ws.settimeout(3)
        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                raw = ws.recv()
            except _ws_lib.WebSocketTimeoutException:
                break
            try:
                data = json.loads(raw)
            except Exception:
                continue

            msg_type = data.get("MessageType")
            meta     = data.get("MetaData", {})
            mmsi     = meta.get("MMSI")
            if not mmsi:
                continue

            # ── ShipStaticData: update vessel-type cache ───────────────────
            if msg_type == "ShipStaticData":
                ssd       = data.get("Message", {}).get("ShipStaticData", {})
                ship_type = ssd.get("Type")
                if ship_type is not None:
                    vessel_types[str(mmsi)] = int(ship_type)
                continue

            if msg_type != "PositionReport":
                continue
            if mmsi in seen_mmsi:
                continue
            seen_mmsi.add(mmsi)

            pos   = data.get("Message", {}).get("PositionReport", {})
            lat   = pos.get("Latitude")
            lon   = pos.get("Longitude")
            speed = pos.get("Sog", 0)

            # Map back to chokepoint name
            chokepoint_name = "Unknown"
            for cp, bounds in _CHOKEPOINTS.items():
                if (lat is not None and lon is not None and
                        bounds["lat"][0] <= lat <= bounds["lat"][1] and
                        bounds["lon"][0] <= lon <= bounds["lon"][1]):
                    chokepoint_name = cp
                    break

            ship_type_id = vessel_types.get(str(mmsi))
            is_tanker    = (ship_type_id is not None
                            and int(ship_type_id) in TANKER_SHIP_TYPES)

            if is_tanker and chokepoint_name in tanker_counts:
                tanker_counts[chokepoint_name] += 1

            flagged.append({
                "mmsi":         mmsi,
                "name":         meta.get("ShipName", "Unknown").strip(),
                "type":         ship_type_id,
                "is_tanker":    is_tanker,
                "lat":          lat,
                "lon":          lon,
                "chokepoint":   chokepoint_name,
                "anomaly_type": "vessel_stopped" if speed < 1 else "chokepoint_presence",
            })

        ws.close()

    except Exception as e:
        # C-003: classify DNS/name-resolution failures distinctly from other
        # connection errors. Do NOT cache the failure — retry fresh next scan so a
        # transient outage on this crisis-zone source self-heals on the next cycle.
        msg = str(e).lower()
        if any(s in msg for s in ("resolve", "getaddrinfo", "name or service", "nodename")):
            reason = "dns_resolution_failed"
        else:
            reason = "connection_failed"
        logger.warning(f"AIS WebSocket error ({reason}): {e}")
        try:
            import signal_health as _sh
            _sh.update_signal_health("ais", "error", f"{reason}: {e}")
        except Exception:
            pass
        return _ais_unavailable(reason)

    # ── Persist updated vessel-type cache ─────────────────────────────────────
    try:
        with open(TYPE_CACHE_PATH, "w") as f:
            json.dump(vessel_types, f)
    except Exception as e:
        logger.warning(f"AIS: failed to write vessel type cache: {e}")

    # ── Update tanker baseline and check for avoidance events ─────────────────
    now_ts = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    diversion_count = 0
    for cp, count in tanker_counts.items():
        history: list = tanker_bl.get(cp, [])
        history.append({"ts": now_ts, "count": count})
        tanker_bl[cp] = history[-288:]   # ~24h at 5-min scan cycles

        if len(history) >= 6:
            rolling_mean = sum(h["count"] for h in history[-72:]) / min(len(history), 72)
            floor        = STATIC_TANKER_BL.get(cp, 1)
            effective_bl = max(floor, rolling_mean)
            avoidance    = 1.0 - (count / effective_bl) if effective_bl > 0 else 0.0

            if avoidance >= AVOIDANCE_THRESH and effective_bl >= floor:
                cp_bounds = _CHOKEPOINTS[cp]
                mid_lat   = (cp_bounds["lat"][0] + cp_bounds["lat"][1]) / 2
                mid_lon   = (cp_bounds["lon"][0] + cp_bounds["lon"][1]) / 2
                event = {
                    "event_type":    "GEO_TANKER_DIVERSION",
                    "chokepoint":    cp,
                    "tanker_count":  count,
                    "baseline_mean": round(rolling_mean, 1),
                    "avoidance_pct": round(avoidance * 100, 1),
                    "threshold_pct": AVOIDANCE_THRESH * 100,
                    "region":        _classify_region(mid_lat, mid_lon),
                    "interpretation": (
                        f"Tanker traffic through {cp} is {avoidance*100:.0f}% below "
                        f"rolling baseline ({count} vs {rolling_mean:.1f} expected). "
                        f"Operators routing around chokepoint — leading indicator of "
                        f"crude supply disruption. Cape of Good Hope re-route adds "
                        f"~14 days transit time."
                    ),
                    "timestamp": now_ts,
                    "source":    "aisstream.io",
                }
                flagged.append(event)
                diversion_count += 1
                logger.warning(
                    f"AIS GEO_TANKER_DIVERSION [{cp}]: {count} tankers vs "
                    f"baseline {rolling_mean:.1f} ({avoidance*100:.0f}% below) — "
                    f"CRUDE SUPPLY DISRUPTION RISK"
                )

    # Persist tanker baseline
    try:
        with open(TANKER_BL_PATH, "w") as f:
            json.dump(tanker_bl, f)
    except Exception as e:
        logger.warning(f"AIS: failed to write tanker baseline: {e}")

    total_tankers = sum(tanker_counts.values())
    _save_cache(CACHE_PATH, flagged)
    logger.info(
        f"AIS: {len(flagged)} vessels at chokepoints ({total_tankers} tankers classified); "
        f"{diversion_count} tanker diversion events"
    )
    try:
        import signal_health as _sh
        _sh.update_signal_health("ais", "ok")
    except Exception:
        pass
    return flagged


# ─────────────────────────────────────────────
# Satellite Positioning (CelesTrak)
# ─────────────────────────────────────────────
_MILITARY_SAT_MARKERS = ("USA", "NROL", "MILSTAR", "WGS", "AEHF", "SBIRS", "DSP")


def fetch_satellite_positioning() -> dict:
    """
    Pull TLE catalog from CelesTrak and count military/ISR satellites.
    Returns summary dict; uses sgp4 if available for ground track computation.
    Cache: data/satellite_cache.json, 1-hour TTL.
    """
    CACHE_PATH = "data/satellite_cache.json"
    cached = _load_cache(CACHE_PATH, 3600)
    if cached is not None:
        return cached

    result: dict = {
        "total_military_sats": 0,
        "total_tracked": 0,
        "new_launches_7d": 0,
        "coverage_anomalies": [],
    }

    try:
        resp = requests.get(
            "https://celestrak.org/pub/TLE/catalog.txt",
            timeout=15,
        )
        if resp.status_code == 200:
            lines = [l for l in resp.text.splitlines() if l.strip()]
            result["total_tracked"] = len(lines) // 3
            result["total_military_sats"] = sum(
                1 for l in lines if any(m in l for m in _MILITARY_SAT_MARKERS)
            )
    except Exception as e:
        logger.warning(f"CelesTrak catalog fetch failed: {e}")

    try:
        resp = requests.get(
            "https://celestrak.org/SOCRATES/query.php",
            params={
                "NAME": "ISS (ZARYA)", "TYPE": "e",
                "RANGE": "5", "DAYS": "3", "LIMIT": "10", "FORMAT": "json",
            },
            timeout=15,
        )
        if resp.status_code == 200:
            try:
                data = resp.json()
                result["coverage_anomalies"] = data if isinstance(data, list) else []
            except Exception:
                pass
    except Exception as e:
        logger.warning(f"CelesTrak SOCRATES fetch failed: {e}")

    _save_cache(CACHE_PATH, result)
    logger.info(
        f"Satellite: {result['total_military_sats']} military / "
        f"{result['total_tracked']} total tracked"
    )
    return result


# ─────────────────────────────────────────────
# Infrastructure & Conflict Mapping
# ─────────────────────────────────────────────
_ENERGY_INFRA = [
    (26.0, 50.5, "Ras Tanura Refinery"),
    (29.9, 48.2, "Kuwait Oil Fields"),
    (22.7, 59.5, "Oman LNG"),
    (25.6, 56.4, "Strait of Hormuz Terminal"),
    (51.5, 0.5,  "UK North Sea Hub"),
    (29.1, 48.1, "Ahmadi Oil Terminal"),
]


def fetch_conflict_infrastructure() -> dict:
    """
    Combine USGS significant earthquakes and GDACS RED/ORANGE alerts.
    Flags events within ~100 km of known energy infrastructure.
    Cache: data/infrastructure_cache.json, 30-minute TTL.
    """
    CACHE_PATH = "data/infrastructure_cache.json"
    cached = _load_cache(CACHE_PATH, 1800)
    if cached is not None:
        return cached

    result: dict = {
        "seismic_alerts": [],
        "gdacs_alerts": [],
        "infrastructure_at_risk": [],
    }

    # USGS significant earthquakes — past 7 days
    try:
        resp = requests.get(
            "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/significant_week.geojson",
            timeout=15,
        )
        if resp.status_code == 200:
            for feature in resp.json().get("features", []):
                props  = feature.get("properties", {})
                coords = feature.get("geometry", {}).get("coordinates", [])
                if len(coords) < 2:
                    continue
                q_lon, q_lat = coords[0], coords[1]
                mag = props.get("mag", 0)
                if mag < 5.5:
                    continue
                alert = {
                    "magnitude": mag,
                    "location":  props.get("place", "Unknown"),
                    "lat": q_lat,
                    "lon": q_lon,
                    "time": props.get("time"),
                }
                result["seismic_alerts"].append(alert)
                for i_lat, i_lon, i_name in _ENERGY_INFRA:
                    dist = ((q_lat - i_lat) ** 2 + (q_lon - i_lon) ** 2) ** 0.5
                    if dist < 0.9:  # ~100 km approximation in degrees
                        result["infrastructure_at_risk"].append({
                            "infrastructure": i_name,
                            "event":          f"M{mag} earthquake near {alert['location']}",
                            "distance_deg":   round(dist, 2),
                        })
    except Exception as e:
        logger.warning(f"USGS fetch failed: {e}")

    # GDACS — global disaster alerts
    try:
        resp = requests.get("https://www.gdacs.org/xml/rss.xml", timeout=15)
        if resp.status_code == 200:
            try:
                root = ET.fromstring(resp.text)
                for item in root.iter("item"):
                    title_el = item.find("title")
                    desc_el  = item.find("description")
                    title = (title_el.text or "") if title_el is not None else ""
                    desc  = (desc_el.text  or "") if desc_el  is not None else ""
                    if "RED" in title or "ORANGE" in title:
                        result["gdacs_alerts"].append({
                            "title":       title,
                            "description": desc[:200],
                        })
            except ET.ParseError as e:
                logger.warning(f"GDACS XML parse failed: {e}")
    except Exception as e:
        logger.warning(f"GDACS fetch failed: {e}")

    _save_cache(CACHE_PATH, result)
    logger.info(
        f"Infrastructure: {len(result['seismic_alerts'])} seismic, "
        f"{len(result['gdacs_alerts'])} GDACS alerts, "
        f"{len(result['infrastructure_at_risk'])} assets at risk"
    )
    return result


# ─────────────────────────────────────────────
# Enhanced News Sentiment (multi-source RSS)
# ─────────────────────────────────────────────
_RSS_SOURCES = [
    # Geopolitical / defense
    ("Al Jazeera",       "https://www.aljazeera.com/xml/rss/all.xml"),
    ("NHK World",        "https://www3.nhk.or.jp/rss/news/cat0.xml"),
    ("GDACS",            "https://www.gdacs.org/xml/rss.xml"),
    ("Defense One",      "https://www.defenseone.com/rss/all/"),
    ("Breaking Defense", "https://breakingdefense.com/feed/"),
    # Financial / macro (free public RSS, verified reachable + ET-parseable
    # 2026-06-10). Reuters intentionally omitted — feeds.reuters.com was
    # discontinued and no longer resolves. CNBC requires a browser UA (see
    # _NEWS_UA below), which is why fetch_news_sentiment no longer sends the
    # "TradingBot/1.0" UA that CNBC's CDN rejects with 503/403.
    ("MarketWatch",      "https://feeds.marketwatch.com/marketwatch/topstories/"),
    ("MarketWatch Mkts", "https://feeds.marketwatch.com/marketwatch/marketpulse/"),
    ("Yahoo Finance",    "https://finance.yahoo.com/news/rssindex"),
    ("CNBC Finance",     "https://www.cnbc.com/id/100003114/device/rss/rss.html"),
    ("CNBC Markets",     "https://www.cnbc.com/id/20910258/device/rss/rss.html"),
    ("Investing.com",    "https://www.investing.com/rss/news.rss"),
]

# Browser UA — several financial CDNs (CNBC, Nasdaq) reject non-browser agents
# with 503/403; the geopolitical feeds accept it too (verified no regression).
_NEWS_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

_CONFLICT_KW   = frozenset({"war", "attack", "invasion", "conflict", "strike", "military", "missile", "sanction", "coup"})
_COMMODITY_KW  = frozenset({"oil", "gas", "wheat", "grain", "shipping", "supply chain", "refinery", "pipeline", "lng",
                            "gold", "silver", "precious metals", "safe haven"})
_FINANCIAL_KW  = frozenset({"market", "stock", "bond", "dollar", "fed", "rate", "recession", "inflation", "bank"})
# Financial keywords ARE tracked for high-velocity detection (previously omitted
# — financial stories never registered as velocity topics).
_ALL_TRACKED   = _CONFLICT_KW | _COMMODITY_KW | _FINANCIAL_KW

# Cap how many headlines any single feed contributes to the surfaced list, so a
# high-volume feed (e.g. GDACS emits ~100 disaster alerts) cannot crowd the
# financial/geopolitical headlines out of the 50-item context window. Velocity
# detection still sees every item regardless of this cap.
_MAX_HEADLINES_PER_SOURCE = 15


def fetch_news_sentiment() -> dict:
    """
    Multi-source RSS sentiment from defense, geopolitical, and global outlets.
    Extends BBC/Reuters baseline with Al Jazeera, NHK, GDACS, Defense One, Breaking Defense.
    Detects HIGH_VELOCITY topics: same keyword in 3+ sources within 30 minutes.
    """
    # C-P-067: 900s TTL cache — 5 RSS feeds × ~2s each = ~10s per uncached call
    _NEWS_CACHE = "data/news_sentiment_cache.json"
    _cached = _load_cache(_NEWS_CACHE, 900)
    if _cached is not None:
        return _cached

    from email.utils import parsedate_to_datetime

    headlines: list = []
    topic_timestamps: dict = defaultdict(list)

    for source_name, url in _RSS_SOURCES:
        try:
            resp = requests.get(url, timeout=15, headers={"User-Agent": _NEWS_UA})
            if resp.status_code != 200:
                continue
            try:
                root = ET.fromstring(resp.text)
            except ET.ParseError:
                logger.warning(f"RSS parse failed for {source_name}")
                continue

            source_appended = 0
            for item in root.iter("item"):
                title_el = item.find("title")
                pub_el   = item.find("pubDate")
                title    = (title_el.text or "").strip() if title_el is not None else ""
                if not title:
                    continue

                lower = title.lower()
                pub_ts = None
                try:
                    raw = pub_el.text if pub_el is not None else ""
                    if raw:
                        pub_ts = parsedate_to_datetime(raw).timestamp()
                except Exception:
                    pass

                # Velocity tracking sees every item (not subject to the cap).
                if pub_ts:
                    for kw in _ALL_TRACKED:
                        if kw in lower:
                            topic_timestamps[kw].append((pub_ts, source_name))

                # Per-source cap so one high-volume feed can't flood the list.
                if source_appended >= _MAX_HEADLINES_PER_SOURCE:
                    continue
                source_appended += 1

                headlines.append({
                    "source":               source_name,
                    "title":                title,
                    "conflict_relevance":   round(sum(1 for k in _CONFLICT_KW  if k in lower) / len(_CONFLICT_KW),  2),
                    "commodity_relevance":  round(sum(1 for k in _COMMODITY_KW if k in lower) / len(_COMMODITY_KW), 2),
                    "financial_relevance":  round(sum(1 for k in _FINANCIAL_KW if k in lower) / len(_FINANCIAL_KW), 2),
                    "pub_ts":               pub_ts,
                })

        except Exception as e:
            logger.warning(f"News fetch failed ({source_name}): {e}")

    # HIGH_VELOCITY: same keyword, 3+ distinct sources, within 30 min
    now = time.time()
    high_velocity_topics = []
    for topic, entries in topic_timestamps.items():
        recent  = [(ts, src) for ts, src in entries if now - ts < 1800]
        sources = {src for _, src in recent}
        if len(sources) >= 3:
            high_velocity_topics.append({"topic": topic, "count": len(recent), "sources": list(sources)})

    def _avg_conf(src: str) -> float:
        subset = [h["conflict_relevance"] for h in headlines if h["source"] == src]
        return round(sum(subset) / len(subset), 3) if subset else 0.0

    sentiment_by_region = {
        "Middle East":    _avg_conf("Al Jazeera"),
        "East Asia":      _avg_conf("NHK World"),
        "Global Defense": round(
            (_avg_conf("Defense One") + _avg_conf("Breaking Defense")) / 2, 3
        ),
    }

    logger.info(
        f"News sentiment: {len(headlines)} headlines, "
        f"{len(high_velocity_topics)} high-velocity topics"
    )
    # Surface the most trading-relevant headlines first (ordering only — the
    # per-headline relevance values are unchanged). Without this, the financial
    # feeds (last in _RSS_SOURCES) get truncated by the 50-item cap behind
    # zero-relevance geopolitical/disaster items, so financial news never
    # reaches the scoring context. Tie-break on recency.
    headlines.sort(
        key=lambda h: (
            max(h["conflict_relevance"], h["commodity_relevance"], h["financial_relevance"]),
            h.get("pub_ts") or 0.0,
        ),
        reverse=True,
    )
    result = {
        "headlines":             headlines[:50],
        "high_velocity_topics":  high_velocity_topics,
        "sentiment_by_region":   sentiment_by_region,
    }
    if headlines:  # C-P-067: don't cache empty result from transient full-fetch failure
        _save_cache(_NEWS_CACHE, result)
        try:
            import signal_health as _sh
            _sh.update_signal_health("news_sentiment", "ok")
        except Exception:
            pass
    else:
        try:
            import signal_health as _sh
            _sh.update_signal_health("news_sentiment", "error", "no headlines fetched from any RSS source")
        except Exception:
            pass
    return result


# ─────────────────────────────────────────────
# ACLED — Armed Conflict Event Data
# ─────────────────────────────────────────────

_ACLED_TOKEN_CACHE: dict = {
    "access_token":       None,
    "expires_at":         0.0,
    "refresh_token":      None,
    "refresh_expires_at": 0.0,
}

_ACLED_TOKEN_URL = "https://acleddata.com/oauth/token"


def _get_acled_token() -> Optional[str]:
    """
    Return a valid ACLED Bearer token, refreshing or re-authenticating as needed.
    Returns None if credentials are not configured.
    """
    if not ACLED_EMAIL or not ACLED_PASSWORD:
        logger.warning("ACLED_EMAIL or ACLED_PASSWORD not configured - skipping ACLED fetch")
        return None

    now = time.time()
    cache = _ACLED_TOKEN_CACHE

    # Return cached access token if still valid (with 60s buffer)
    if cache["access_token"] and now < cache["expires_at"] - 60:
        return cache["access_token"]

    # Try refresh token if it's still valid
    if cache["refresh_token"] and now < cache["refresh_expires_at"] - 60:
        try:
            resp = requests.post(
                _ACLED_TOKEN_URL,
                data={
                    "grant_type":    "refresh_token",
                    "refresh_token": cache["refresh_token"],
                    "client_id":     "acled",
                    "scope":         "authenticated",
                },
                timeout=15,
            )
            if resp.status_code == 200:
                payload = resp.json()
                cache["access_token"]       = payload["access_token"]
                cache["expires_at"]         = now + payload.get("expires_in", 86400)
                cache["refresh_token"]      = payload.get("refresh_token", cache["refresh_token"])
                cache["refresh_expires_at"] = now + payload.get("refresh_expires_in", 1209600)
                logger.info("ACLED: access token refreshed via refresh_token")
                return cache["access_token"]
            else:
                logger.warning(f"ACLED refresh_token flow failed ({resp.status_code}) - falling back to password auth")
        except Exception as e:
            logger.warning(f"ACLED refresh_token request error: {e} - falling back to password auth")

    # Fall back to username/password auth
    try:
        resp = requests.post(
            _ACLED_TOKEN_URL,
            data={
                "grant_type": "password",
                "username":   ACLED_EMAIL,
                "password":   ACLED_PASSWORD,
                "client_id":  "acled",
                "scope":      "authenticated",
            },
            timeout=15,
        )
        if resp.status_code == 200:
            payload = resp.json()
            cache["access_token"]       = payload["access_token"]
            cache["expires_at"]         = now + payload.get("expires_in", 86400)
            cache["refresh_token"]      = payload.get("refresh_token")
            cache["refresh_expires_at"] = now + payload.get("refresh_expires_in", 1209600)
            logger.info("ACLED: authenticated via username/password")
            return cache["access_token"]
        else:
            logger.warning(f"ACLED password auth failed ({resp.status_code})")
            return None
    except Exception as e:
        logger.error(f"ACLED authentication error: {e}")
        return None


def fetch_acled_conflicts() -> list:
    """
    Fetch ACLED armed conflict events from the past 7 days via CSV API.
    Returns list of dicts: {event_date, event_type, country, location, lat, lon, fatalities}
    Cache: data/acled_cache.json, 30-minute TTL.
    """
    CACHE_PATH = "data/acled_cache.json"
    cached = _load_cache(CACHE_PATH, 1800)
    if cached:  # only return cache if non-empty
        return cached

    token = _get_acled_token()
    if token is None:
        return []

    today          = date.today().strftime("%Y-%m-%d")
    seven_days_ago = (date.today() - timedelta(days=7)).strftime("%Y-%m-%d")

    events = []
    try:
        resp = requests.get(
            "https://acleddata.com/api/acled/read",
            params={
                "event_date":       f"{seven_days_ago}|{today}",
                "event_date_where": "BETWEEN",
                "limit":            500,
                "fields":           "event_date|event_type|country|location|latitude|longitude|fatalities",
            },
            headers={"Authorization": f"Bearer {token}"},
            timeout=15,
        )
        if resp.status_code != 200:
            logger.warning(f"ACLED returned {resp.status_code}: {resp.text[:200]}")
            _save_cache(CACHE_PATH, events)
            return events

        data = resp.json()
        for row in data.get("data", []):
            events.append({
                "event_date": row.get("event_date", ""),
                "event_type": row.get("event_type", ""),
                "country":    row.get("country", ""),
                "location":   row.get("location", ""),
                "lat":        float(row["latitude"])  if row.get("latitude")  else None,
                "lon":        float(row["longitude"]) if row.get("longitude") else None,
                "fatalities": int(row["fatalities"])  if row.get("fatalities") else 0,
            })
    except Exception as e:
        logger.error(f"ACLED fetch error: {e}")

    if events:
        _save_cache(CACHE_PATH, events)
    logger.info(f"ACLED: {len(events)} conflict events fetched")
    return events


# ─────────────────────────────────────────────
# EIA — Energy Inventory
# ─────────────────────────────────────────────
def fetch_eia_energy() -> dict:
    """
    Fetch EIA weekly petroleum and natural gas inventory data.
    Flags BEARISH_OIL/BULLISH_OIL if crude change > 3M bbl, BEARISH_GAS/BULLISH_GAS if > 50 Bcf.
    Cache: data/eia_cache.json, 1-hour TTL.
    """
    CACHE_PATH = "data/eia_cache.json"
    cached = _load_cache(CACHE_PATH, 3600)
    if cached is not None:
        return cached

    if not EIA_API_KEY:
        logger.warning("EIA_API_KEY not configured - skipping EIA fetch")
        try:
            import signal_health as _sh
            _sh.update_signal_health("eia_energy", "error", "EIA_API_KEY not configured")
        except Exception:
            pass
        return {}

    result: dict = {"crude_change_mb": None, "gas_change_bcf": None, "signals": []}

    # Petroleum (Cushing, OK crude stocks — WCRSTUS1, unit: thousands of barrels)
    try:
        resp = requests.get(
            "https://api.eia.gov/v2/petroleum/stoc/wstk/data/",
            params=[
                ("api_key",            EIA_API_KEY),
                ("frequency",          "weekly"),
                ("data[0]",            "value"),
                ("facets[series][]",   "WCRSTUS1"),
                ("sort[0][column]",    "period"),
                ("sort[0][direction]", "desc"),
                ("length",             2),
            ],
            timeout=15,
        )
        if resp.status_code == 200:
            rows = resp.json().get("response", {}).get("data", [])
            if len(rows) >= 2:
                change_kb = float(rows[0]["value"]) - float(rows[1]["value"])
                change_mb = change_kb / 1_000  # thousands → millions of barrels
                result["crude_change_mb"] = round(change_mb, 2)
                if change_mb > 3:
                    result["signals"].append("BEARISH_OIL")
                elif change_mb < -3:
                    result["signals"].append("BULLISH_OIL")
        else:
            logger.warning(f"EIA petroleum returned {resp.status_code}")
    except Exception as e:
        logger.error(f"EIA petroleum fetch error: {e}")

    # Natural gas weekly storage (unit: Bcf)
    try:
        resp = requests.get(
            "https://api.eia.gov/v2/natural-gas/stor/wkly/data/",
            params=[
                ("api_key",            EIA_API_KEY),
                ("frequency",          "weekly"),
                ("data[0]",            "value"),
                ("sort[0][column]",    "period"),
                ("sort[0][direction]", "desc"),
                ("length",             2),
            ],
            timeout=15,
        )
        if resp.status_code == 200:
            rows = resp.json().get("response", {}).get("data", [])
            if len(rows) >= 2:
                change_bcf = float(rows[0]["value"]) - float(rows[1]["value"])
                result["gas_change_bcf"] = round(change_bcf, 2)
                if change_bcf > 50:
                    result["signals"].append("BEARISH_GAS")
                elif change_bcf < -50:
                    result["signals"].append("BULLISH_GAS")
        else:
            logger.warning(f"EIA natural gas returned {resp.status_code}")
    except Exception as e:
        logger.error(f"EIA natural gas fetch error: {e}")

    _save_cache(CACHE_PATH, result)
    logger.info(
        f"EIA: crude chg {result['crude_change_mb']} Mbbl | "
        f"gas chg {result['gas_change_bcf']} Bcf | signals {result['signals']}"
    )
    try:
        import signal_health as _sh
        _sh.update_signal_health("eia_energy", "ok")
    except Exception:
        pass
    return result


# ─────────────────────────────────────────────
# FRED — Macro Economic Indicators
# ─────────────────────────────────────────────
def fetch_fred_indicators() -> dict:
    """
    Fetch FRED series: T10Y2Y (yield curve), UNRATE, CPIAUCSL, FEDFUNDS.
    Flags YIELD_CURVE_INVERTED if T10Y2Y < 0.
    Cache: data/fred_cache.json, 4-hour TTL.
    """
    CACHE_PATH = "data/fred_cache.json"
    cached = _load_cache(CACHE_PATH, 14400)
    if cached is not None:
        return cached

    if not FRED_API_KEY:
        logger.warning("FRED_API_KEY not configured - skipping FRED fetch")
        try:
            import signal_health as _sh
            _sh.update_signal_health("fred", "error", "FRED_API_KEY not configured")
        except Exception:
            pass
        return {}

    _FRED_SERIES = {
        "T10Y2Y":   "yield_curve",
        "UNRATE":   "unemployment",
        "CPIAUCSL": "cpi",
        "FEDFUNDS": "fed_funds",
    }

    result: dict = {}
    for series_id, key in _FRED_SERIES.items():
        try:
            resp = requests.get(
                "https://api.stlouisfed.org/fred/series/observations",
                params={
                    "series_id":  series_id,
                    "api_key":    FRED_API_KEY,
                    "sort_order": "desc",
                    "limit":      2,
                    "file_type":  "json",
                },
                timeout=15,
            )
            if resp.status_code == 200:
                obs = resp.json().get("observations", [])
                if obs:
                    raw_val = obs[0].get("value", ".")
                    result[key] = float(raw_val) if raw_val not in (".", "") else None
            else:
                logger.warning(f"FRED {series_id} returned {resp.status_code}")
        except Exception as e:
            logger.error(f"FRED {series_id} fetch error: {e}")

    result["signals"] = []
    t10y2y = result.get("yield_curve")
    if t10y2y is not None and t10y2y < 0:
        result["signals"].append("YIELD_CURVE_INVERTED")

    _save_cache(CACHE_PATH, result)
    logger.info(
        f"FRED: T10Y2Y={result.get('yield_curve')} | "
        f"UNRATE={result.get('unemployment')} | "
        f"CPI={result.get('cpi')} | signals={result.get('signals', [])}"
    )
    try:
        import signal_health as _sh
        _sh.update_signal_health("fred", "ok")
    except Exception:
        pass
    return result


# ─────────────────────────────────────────────
# Reddit PRAW Fetchers — Trading Sentiment & Conflict Signals
# ─────────────────────────────────────────────
_TRADING_SUBS = ["ThetaGang", "dividends", "OptionsWheel", "wallstreetbets", "stocks", "investing"]
_CONFLICT_SUBS = ["CombatFootage", "syriancivilwar", "ukraine", "geopolitics", "worldnews"]

_BULLISH_KW = frozenset({
    "bullish", "calls", "squeeze", "moon", "breakout", "buy", "long",
    "gamma squeeze", "buy the dip", "all time high", "ath", "yolo", "rip",
})
_BEARISH_KW = frozenset({
    "bearish", "puts", "short", "crash", "dump", "recession", "bear",
    "sell", "iv crush", "theta decay", "top signal", "overvalued", "puts printing",
})
_TICKER_RE = re.compile(r'\$([A-Z]{1,5})\b')
_CONFLICT_ALERT_KW = [
    "missile", "airstrike", "air strike", "offensive", "ceasefire", "cease fire",
    "escalat", "bombing", "troops", "artillery", "attack", "invasion", "strike",
    "shelling", "drone strike",
    # MAC-DAYTIME-003, deployed 2026-06-03: Gulf/Hormuz regional terms
    "strait of hormuz", "hormuz blockade", "hormuz closure", "bahrain", "kuwait",
    "gulf attack", "gulf escalat",
]


# C-007: directional-sentiment subreddit set. WSB stays on hot+new (highest-volume
# retail equity flow); every other sub uses hot.json ONLY to keep the per-cycle
# request count manageable (1s sleep between each). Every post is tagged with its
# source `subreddit` so downstream scoring can weight subs differently.
_WSB_ENDPOINTS = (
    ("wallstreetbets", "https://www.reddit.com/r/wallstreetbets/hot.json"),
    ("wallstreetbets", "https://www.reddit.com/r/wallstreetbets/new.json"),
)
# Non-WSB subs scanned hot-only. Canonical case used for the label (Reddit URLs
# are case-insensitive). Spans forex/futures/algo, options-income, broad equity,
# dividend/income, and macro/geopolitical (news drives oil & FX safe-haven flow).
_DIRECTIONAL_SUBS = (
    # forex / futures / algo / day-trading
    "ForexStrategy", "Forex", "FuturesTrading", "algotrading", "Daytrading",
    # options income
    "ThetaGang", "OptionsWheel",
    # broad equity
    "stocks", "investing", "TheWallStreet",
    # dividend / income
    "Dividends", "DividendInvesting", "DividendGang",
    # macro / geopolitical / commodity
    "worldnews", "ukraine", "Oil", "energy",
)
# (subreddit_label, endpoint_url)
_DIRECTIONAL_SUBREDDIT_ENDPOINTS = _WSB_ENDPOINTS + tuple(
    (sub, f"https://www.reddit.com/r/{sub}/hot.json") for sub in _DIRECTIONAL_SUBS
)


def _score_reddit_post(d: dict, subreddit: str) -> tuple:
    """
    Classify a single Reddit post-data dict against _BULLISH_KW / _BEARISH_KW.

    Returns (post_dict, sentiment) where post_dict carries the standard keys
    (title, score, comments, tickers, sentiment, subreddit). Shared by the
    subreddit fetch and the user-feed fetch so scoring stays identical.
    """
    title = d.get("title", "")
    flair = (d.get("link_flair_text") or "").lower()
    lower = title.lower() + " " + flair

    bull_hits = sum(1 for kw in _BULLISH_KW if kw in lower)
    bear_hits = sum(1 for kw in _BEARISH_KW if kw in lower)

    if bull_hits > bear_hits:
        sentiment = "bullish"
    elif bear_hits > bull_hits:
        sentiment = "bearish"
    else:
        sentiment = "neutral"

    post = {
        "title":     title,
        "score":     d.get("score", 0),
        "comments":  d.get("num_comments", 0),
        "tickers":   _TICKER_RE.findall(title),
        "sentiment": sentiment,
        "subreddit": subreddit,
    }
    return post, sentiment


def _fetch_reddit_trading_directional() -> dict:
    """
    Pull directional trading posts via Reddit's public .json endpoints across the
    trading subreddit set (_DIRECTIONAL_SUBREDDIT_ENDPOINTS): r/wallstreetbets on
    hot + new, plus the _DIRECTIONAL_SUBS set on hot.json only — forex/futures/algo
    (ForexStrategy, Forex, FuturesTrading, algotrading, Daytrading), options income
    (ThetaGang, OptionsWheel), broad equity (stocks, investing, TheWallStreet),
    dividend/income (Dividends, DividendInvesting, DividendGang), and macro/geopolitical
    /commodity (worldnews, ukraine, Oil, energy). No OAuth credentials required — same
    transport as fetch_reddit_conflict_signals(), proven working in production.
    Replaces the dead Tradestie API (C-006) and broadens equity-only WSB coverage to
    the full cross-asset retail flow (C-007).

    Applies _BULLISH_KW / _BEARISH_KW keyword analysis on each post title + flair
    to classify posts as bullish / bearish / neutral. Every post is tagged with its
    source `subreddit` so downstream scoring can weight subs differently.

    Returns:
        {
            "posts":         list of {title, score, comments, tickers, sentiment, subreddit},
            "bullish_count": int,
            "bearish_count": int,
            "total":         int,
            "source":        "reddit_public",
        }
    """
    posts_out: list = []
    bullish_count = 0
    bearish_count = 0

    if reddit_cb.is_open():
        return {
            "posts": [], "bullish_count": 0, "bearish_count": 0,
            "total": 0, "source": "reddit_public",
        }

    for subreddit, endpoint in _DIRECTIONAL_SUBREDDIT_ENDPOINTS:
        if reddit_cb.is_open():
            break
        try:
            resp = requests.get(
                endpoint,
                headers=_REDDIT_HEADERS,
                params={"limit": 50},
                timeout=10,
            )
            if resp.status_code == 403:
                reddit_cb.record_403()
                continue
            if resp.status_code != 200:
                logger.warning(f"Reddit public .json {endpoint}: HTTP {resp.status_code}")
                continue
            reddit_cb.record_success()
            children = resp.json().get("data", {}).get("children", [])
            for child in children:
                post, sentiment = _score_reddit_post(child.get("data", {}), subreddit)
                if sentiment == "bullish":
                    bullish_count += 1
                elif sentiment == "bearish":
                    bearish_count += 1
                posts_out.append(post)
            time.sleep(1)
        except Exception as e:
            logger.warning(f"Reddit public .json fetch error ({endpoint}): {e}")

    return {
        "posts":         posts_out,
        "bullish_count": bullish_count,
        "bearish_count": bearish_count,
        "total":         len(posts_out),
        "source":        "reddit_public",
    }


def _fetch_user_trading_signals(username: str) -> list:
    """
    Pull a Reddit user's recent submissions via the public
    user/{username}/submitted.json endpoint (limit=25, no OAuth) and score each
    post directionally, identical to the subreddit fetch (_score_reddit_post).

    Used to track high-signal individual posters (e.g. u/frankzforexflips) whose
    flips are not surfaced by the subreddit hot/new firehose.

    Returns:
        list of {title, score, comments, tickers, sentiment, subreddit, username}
        where subreddit is "u/{username}". Returns [] on any error / non-200.
    """
    posts_out: list = []
    if reddit_cb.is_open():
        return posts_out
    url = f"https://www.reddit.com/user/{username}/submitted.json"
    label = f"u/{username}"
    try:
        resp = requests.get(
            url,
            headers=_REDDIT_HEADERS,
            params={"limit": 25},
            timeout=10,
        )
        if resp.status_code == 403:
            reddit_cb.record_403()
            return posts_out
        if resp.status_code == 200:
            reddit_cb.record_success()
        if resp.status_code != 200:
            logger.warning(f"Reddit user feed {label}: HTTP {resp.status_code}")
            return posts_out
        children = resp.json().get("data", {}).get("children", [])
        for child in children:
            post, _ = _score_reddit_post(child.get("data", {}), label)
            post["username"] = username
            posts_out.append(post)
    except Exception as e:
        logger.warning(f"Reddit user feed fetch error ({label}): {e}")

    return posts_out


def fetch_reddit_trading_sentiment() -> dict:
    """
    Fetches Reddit trading sentiment from two no-auth sources:
    - Reddit public .json (r/wallstreetbets) with keyword-based bull/bear scoring
      [C-006: replaced dead Tradestie TLS-EOF endpoint with proven-live transport]
    - ApeWisdom: https://apewisdom.io/api/v1.0/filter/all-stocks/page/1
    Merges mention counts from both sources to build top_tickers.
    wsb_extreme_bullish = True if WSB bullish ratio >= 0.7.
    Cache: data/reddit_trading_cache.json, 5-minute TTL.
    """
    CACHE_PATH = "data/reddit_trading_cache.json"
    cached = _load_cache(CACHE_PATH, 300)
    if cached is not None:
        return cached

    result: dict = {
        "subreddits": {},
        "top_tickers": {},
        "wsb_extreme_bullish": False,
        "sentiment_summary": {"bullish": 0, "bearish": 0, "neutral": 0},
        # C-004: True only when Tradestie (the sole bullish/bearish source) returns
        # directional data. ApeWisdom contributes mention volume but no direction, so
        # when this is False a bullish=0/bearish=0 reading means "directional data
        # missing", NOT "balanced market". Lets the scorer avoid reading a dark
        # source as confirmed neutrality.
        "directional_sentiment_available": False,
    }

    ticker_mentions: dict = {}

    # ── Source 1: Reddit public .json — WSB keyword-based directional sentiment ──
    # C-006: Tradestie API permanently dead (TLS EOF confirmed 2026-06-10).
    # Replaced with Reddit's public .json endpoint — same transport already proven
    # working in fetch_reddit_conflict_signals(). No OAuth credentials required.
    # Keyword scoring via _BULLISH_KW / _BEARISH_KW (already defined in this module).
    _wsb_error: Optional[str] = None
    try:
        wsb_data = _fetch_reddit_trading_directional()
        wsb_posts = wsb_data["posts"]
        wsb_bullish = wsb_data["bullish_count"]
        wsb_total = wsb_data["total"]

        for post in wsb_posts:
            result["sentiment_summary"][post["sentiment"]] += 1
            for ticker in post.get("tickers", []):
                ticker_mentions[ticker] = ticker_mentions.get(ticker, 0) + post.get("score", 0)

        result["subreddits"]["wsb_public"] = wsb_posts

        if wsb_total > 0:
            result["directional_sentiment_available"] = True
            if wsb_bullish / wsb_total >= 0.7:
                result["wsb_extreme_bullish"] = True
        else:
            _wsb_error = "Reddit public .json returned 0 posts"
    except Exception as e:
        _wsb_error = str(e)[:120]
        logger.warning(f"Reddit trading directional fetch error: {e}")

    # ── Source 1b: individual high-signal poster feed (C-007) ──────────────
    # u/frankzforexflips publishes directional forex flips that the subreddit
    # hot/new firehose does not surface. Merge into the same sentiment/ticker
    # aggregates and let the user feed count toward directional availability.
    try:
        user_posts = _fetch_user_trading_signals("frankzforexflips")
        for post in user_posts:
            result["sentiment_summary"][post["sentiment"]] += 1
            for ticker in post.get("tickers", []):
                ticker_mentions[ticker] = ticker_mentions.get(ticker, 0) + post.get("score", 0)
        result["subreddits"]["u_frankzforexflips"] = user_posts
        if user_posts:
            result["directional_sentiment_available"] = True
    except Exception as e:
        logger.warning(f"Reddit user feed (frankzforexflips) fetch error: {e}")

    # Surface directional-sentiment health on the SignalHealth dashboard.
    # directional_sentiment_available is the source of truth.
    try:
        import signal_health as _sh
        if result["directional_sentiment_available"]:
            _sh.update_signal_health("reddit_directional", "ok")
        else:
            _sh.update_signal_health(
                "reddit_directional", "error",
                _wsb_error or "Reddit public .json returned no directional data",
            )
    except Exception:
        pass

    # ── Source 2: ApeWisdom ──────────────────────────────────────────────
    try:
        resp = requests.get(
            "https://apewisdom.io/api/v1.0/filter/all-stocks/page/1",
            headers=_REDDIT_HEADERS,
            timeout=10,
        )
        if resp.status_code == 200:
            ape_data = resp.json().get("results", [])
            ape_posts = []
            for item in ape_data:
                ticker = item.get("ticker", "")
                mentions = int(item.get("mentions") or 0)
                if ticker:
                    ticker_mentions[ticker] = ticker_mentions.get(ticker, 0) + mentions
                result["sentiment_summary"]["neutral"] += 1  # C-P-016: ApeWisdom has no sentiment field; neutral is correct default
                ape_posts.append({
                    "title":        ticker,
                    "score":        mentions,
                    "comments":     mentions,
                    "tickers":      [ticker] if ticker else [],
                    "sentiment":    "neutral",
                    "upvotes":      item.get("upvotes", 0),
                    "rank":         item.get("rank", 0),
                    "mentions_24h": item.get("mentions_24h_ago", 0),
                })
            result["subreddits"]["apewisdom"] = ape_posts
    except Exception as e:
        logger.warning(f"ApeWisdom fetch error: {e}")

    result["top_tickers"] = dict(
        sorted(ticker_mentions.items(), key=lambda x: x[1], reverse=True)
    )

    _save_cache(CACHE_PATH, result)
    logger.info(
        f"Reddit trading: {len(result['top_tickers'])} tickers, "
        f"wsb_extreme_bullish={result['wsb_extreme_bullish']}, "
        f"directional_available={result['directional_sentiment_available']}, "
        f"sentiment={result['sentiment_summary']}"
    )
    return result


def fetch_reddit_conflict_signals() -> list:
    """
    Pull new posts (last 2 hours) from conflict/geopolitical subreddits
    (CombatFootage, syriancivilwar, ukraine, geopolitics, worldnews).
    Uses Reddit's public .json endpoint — no OAuth required.
    Flags posts matching escalation keywords (missile, airstrike, offensive, etc.).
    Returns list of dicts: {subreddit, title, score, url, created_utc, matched_keywords}.
    Cache: data/reddit_conflict_cache.json, 5-minute TTL.
    """
    CACHE_PATH = "data/reddit_conflict_cache.json"
    cached = _load_cache(CACHE_PATH, 300)
    if cached is not None:
        return cached

    # NOTE: must be timezone-aware. datetime.utcnow() returns a *naive* datetime;
    # calling .timestamp() on it interprets the value as LOCAL time, which on any
    # non-UTC host shifts the cutoff by the UTC offset. Reddit's created_utc is a
    # true UTC epoch, so a naive cutoff lands in the future and the loop breaks on
    # the first (newest) post — flagging zero conflict posts. Use an aware UTC now.
    cutoff_ts = (datetime.now(timezone.utc) - timedelta(hours=2)).timestamp()
    flagged: list = []

    if reddit_cb.is_open():
        _save_cache(CACHE_PATH, flagged)
        return flagged

    for sub_name in _CONFLICT_SUBS:
        if reddit_cb.is_open():
            break
        try:
            resp = requests.get(
                f"https://www.reddit.com/r/{sub_name}/new.json",
                headers=_REDDIT_HEADERS,
                params={"limit": 50},
                timeout=10,
            )
            if resp.status_code == 403:
                reddit_cb.record_403()
                continue
            if resp.status_code == 200:
                reddit_cb.record_success()
            if resp.status_code != 200:
                logger.warning(f"Reddit conflict fetch ({sub_name}): HTTP {resp.status_code}")
                continue
            posts = resp.json()["data"]["children"]
            for p in posts:
                d = p["data"]
                created_utc = d.get("created_utc", 0)
                if created_utc < cutoff_ts:
                    break  # new.json is reverse-chronological; safe to stop
                title_lower = d.get("title", "").lower()
                matched = [kw for kw in _CONFLICT_ALERT_KW if kw in title_lower]
                if matched:
                    flagged.append({
                        "subreddit":        sub_name,
                        "title":            d.get("title", ""),
                        "score":            d.get("score", 0),
                        "url":              f"https://reddit.com{d.get('permalink', '')}",
                        "created_utc":      created_utc,
                        "matched_keywords": matched,
                    })
            time.sleep(1)
        except Exception as e:
            logger.warning(f"Reddit conflict fetch ({sub_name}): {e}")

    _save_cache(CACHE_PATH, flagged)
    logger.info(f"Reddit conflict signals: {len(flagged)} flagged posts in last 2h")
    return flagged


# ─────────────────────────────────────────────
# Cloudflare Radar — Network Outages / BGP Anomalies
# ─────────────────────────────────────────────
def fetch_cloudflare_outages() -> list:
    """
    Fetch Cloudflare Radar layer-3 attack summary; falls back to BGP MOAS anomalies.
    Returns list of affected regions/ASNs where anomaly detected.
    Cache: data/cloudflare_cache.json, 15-minute TTL.
    """
    CACHE_PATH = "data/cloudflare_cache.json"
    cached = _load_cache(CACHE_PATH, 900)
    if cached is not None:
        return cached

    if not CLOUDFLARE_API_TOKEN:
        logger.warning("CLOUDFLARE_API_TOKEN not configured - skipping Cloudflare fetch")
        return []

    affected = []
    _headers = {"Authorization": f"Bearer {CLOUDFLARE_API_TOKEN}"}

    # Primary: layer-3 attack summary — returns protocol share breakdown (udp/tcp/icmp/gre)
    # Token requires Account → Radar → Read permission.
    try:
        resp = requests.get(
            "https://api.cloudflare.com/client/v4/radar/attacks/layer3/summary/protocol",
            headers=_headers,
            params={"dateRange": "1d", "format": "json"},
            timeout=15,
        )
        if resp.status_code == 200:
            result = resp.json().get("result", {})
            # Response structure: {"global": {"udp": "50.0", "tcp": "49.0", ...}, "meta": {...}}
            # Find the first non-"meta" key (the named result bucket).
            proto_data = next(
                (v for k, v in result.items() if k != "meta" and isinstance(v, dict)),
                None,
            )
            if proto_data:
                for protocol, share in proto_data.items():
                    try:
                        if float(share) > 0:
                            affected.append({"type": "layer3_attack", "protocol": protocol, "share": share})
                    except (TypeError, ValueError):
                        pass
        else:
            body = resp.json() if resp.content else {}
            logger.warning(f"Cloudflare Radar layer3 returned {resp.status_code}: {body.get('errors', body)}")
    except Exception as e:
        logger.error(f"Cloudflare layer3 fetch error: {e}")

    # Fallback: BGP hijack events — route hijack indicator
    # Endpoint: /radar/bgp/hijacks/events  (the former /radar/bgp/routes/moas is not a valid endpoint)
    if not affected:
        try:
            resp = requests.get(
                "https://api.cloudflare.com/client/v4/radar/bgp/hijacks/events",
                headers=_headers,
                params={"per_page": 20, "format": "json"},
                timeout=15,
            )
            if resp.status_code == 200:
                for entry in resp.json().get("result", {}).get("events", []):
                    affected.append({
                        "type":      "bgp_hijack",
                        "prefixes":  entry.get("prefixes", []),
                        "hijacker":  entry.get("hijacker_asn"),
                        "victims":   entry.get("victim_asns", []),
                        "confidence": entry.get("confidence_score"),
                    })
            else:
                body = resp.json() if resp.content else {}
                logger.warning(f"Cloudflare BGP hijacks returned {resp.status_code}: {body.get('errors', body)}")
        except Exception as e:
            logger.error(f"Cloudflare BGP fetch error: {e}")

    _save_cache(CACHE_PATH, affected)
    logger.info(f"Cloudflare: {len(affected)} network anomalies detected")
    return affected


# ─────────────────────────────────────────────
# Unusual Options Flow (yfinance + optional Unusual Whales)
# ─────────────────────────────────────────────
def fetch_unusual_options_flow(symbols: list) -> dict:
    """
    Scan options chains for unusual activity:
      - volume > 3x open interest on any single contract
      - put/call ratio skew (> 2.0 = bearish, < 0.3 = bullish)

    Uses yfinance for all tickers. If UNUSUAL_WHALES_API_KEY is set it can be
    used to augment results in a future extension (stub: key presence logged only).
    Cache: data/options_flow_cache.json, 5-minute TTL.
    """
    CACHE_PATH = "data/options_flow_cache.json"
    cached = _load_cache(CACHE_PATH, 300)
    if cached is not None:
        return cached

    if UNUSUAL_WHALES_API_KEY:
        logger.info("UNUSUAL_WHALES_API_KEY configured - yfinance baseline used; Unusual Whales augmentation available.")

    result: dict = {
        "unusual_activity": [],
        "put_call_ratios": {},
        "high_skew_tickers": [],
    }

    for sym in symbols[:25]:  # cap to avoid excessive yfinance rate-limiting
        try:
            ticker = yf.Ticker(sym)
            expirations = ticker.options
            if not expirations:
                continue

            # Nearest expiration carries the most actionable signal
            exp = expirations[0]
            chain = ticker.option_chain(exp)
            calls = chain.calls
            puts = chain.puts

            if calls.empty and puts.empty:
                continue

            total_call_vol = float(calls["volume"].fillna(0).sum())
            total_put_vol  = float(puts["volume"].fillna(0).sum())

            if total_call_vol > 0:
                pc_ratio = round(total_put_vol / total_call_vol, 2)
                result["put_call_ratios"][sym] = pc_ratio
                if pc_ratio > 2.0:
                    result["high_skew_tickers"].append(
                        {"symbol": sym, "pc_ratio": pc_ratio, "signal": "BEARISH_SKEW"}
                    )
                elif pc_ratio < 0.3:
                    result["high_skew_tickers"].append(
                        {"symbol": sym, "pc_ratio": pc_ratio, "signal": "BULLISH_SKEW"}
                    )

            # Flag contracts where volume > 3x OI
            for df_opts, opt_type in [(calls, "CALL"), (puts, "PUT")]:
                if df_opts.empty:
                    continue
                df_opts = df_opts.copy()
                df_opts["volume"]        = df_opts["volume"].fillna(0)
                df_opts["openInterest"]  = df_opts["openInterest"].fillna(1)
                unusual = df_opts[df_opts["volume"] > df_opts["openInterest"] * 3]
                for _, row in unusual.iterrows():
                    oi = max(float(row["openInterest"]), 1)
                    result["unusual_activity"].append({
                        "symbol":            sym,
                        "type":              opt_type,
                        "strike":            float(row.get("strike", 0)),
                        "expiration":        exp,
                        "volume":            int(row["volume"]),
                        "open_interest":     int(row["openInterest"]),
                        "vol_oi_ratio":      round(float(row["volume"]) / oi, 1),
                        "impliedVolatility": round(float(row.get("impliedVolatility", 0)), 3),
                    })

            time.sleep(0.3)  # yfinance rate limiting
        except Exception as e:
            logger.warning(f"Options flow fetch error ({sym}): {e}")

    result["unusual_activity"].sort(key=lambda x: x.get("vol_oi_ratio", 0), reverse=True)
    result["unusual_activity"] = result["unusual_activity"][:50]

    # Only cache a result that actually carries data — a fully-empty result means
    # every yfinance call failed (e.g. rate-limited), so caching it would serve an
    # empty signal for the full TTL instead of retrying next cycle.
    if result["put_call_ratios"] or result["unusual_activity"]:
        _save_cache(CACHE_PATH, result)
    else:
        logger.warning("Options flow: no data this cycle (upstream empty/throttled) — not caching empty result")
    logger.info(
        f"Options flow: {len(result['unusual_activity'])} unusual contracts, "
        f"{len(result['high_skew_tickers'])} high-skew tickers"
    )
    return result


# ─────────────────────────────────────────────
# Earnings Calendar (yfinance)
# ─────────────────────────────────────────────
def fetch_earnings_calendar(symbols: list) -> dict:
    """
    Return tickers that have earnings within the next 3 days.
    earnings_in_3_days is the key read by trade_decider for the blackout rule.
    Cache: data/earnings_cache.json, 4-hour TTL.
    """
    CACHE_PATH = "data/earnings_cache.json"
    cached = _load_cache(CACHE_PATH, 14400)
    if cached is not None:
        return cached

    result: dict = {
        "earnings_in_3_days": [],
        "earnings_schedule":  {},
    }
    today = date.today()

    for sym in symbols:
        try:
            ticker = yf.Ticker(sym)
            cal = ticker.calendar
            if cal is None:
                continue

            earnings_date = None
            if isinstance(cal, pd.DataFrame):
                if not cal.empty:
                    earnings_date = cal.iloc[0].get("Earnings Date")
            elif isinstance(cal, dict):
                raw = cal.get("Earnings Date")
                earnings_date = raw[0] if isinstance(raw, list) and raw else raw

            if earnings_date is None:
                continue

            earnings_dt = pd.Timestamp(earnings_date).date()
            days_away   = (earnings_dt - today).days
            result["earnings_schedule"][sym] = earnings_dt.isoformat()

            if 0 <= days_away <= 3:
                result["earnings_in_3_days"].append({
                    "symbol":        sym,
                    "days_away":     days_away,
                    "earnings_date": earnings_dt.isoformat(),
                })

            time.sleep(0.2)
        except Exception as e:
            logger.warning(f"Earnings calendar fetch error ({sym}): {e}")

    _save_cache(CACHE_PATH, result)
    blackout_syms = [e["symbol"] for e in result["earnings_in_3_days"]]
    logger.info(
        f"Earnings calendar: {len(blackout_syms)} tickers in 3-day blackout: {blackout_syms}"
    )
    return result


# ─────────────────────────────────────────────
# Google Trends — Civilian Behavior Signals
# ─────────────────────────────────────────────

# Watchlist: region -> keywords that signal fear/mobilization/disruption
# Focus: searches unrelated to stocks that precede market-moving events.
_TRENDS_WATCHLIST = {
    "RU": {
        "keywords": ["draft", "mobilization", "how to leave russia", "border", "military service"],
        "sectors":  ["DEFENSE", "ENERGY"],
        "label":    "Russia mobilization/exodus signals",
    },
    "DE": {
        "keywords": ["bunker", "nuclear shelter", "emergency supply", "gas shortage", "radiation"],
        "sectors":  ["ENERGY", "DEFENSE"],
        "label":    "European civil preparedness signals",
    },
    "CN": {
        "keywords": ["taiwan war", "military", "evacuation", "capital controls", "gold buy"],
        "sectors":  ["SEMICONDUCTOR", "SHIPPING"],
        "label":    "China/Taiwan tension signals",
    },
    "IR": {
        "keywords": ["war iran", "sanctions", "dollar buy", "gold", "border crossing"],
        "sectors":  ["OIL", "DEFENSE"],
        "label":    "Iran conflict signals",
    },
    "": {  # Global (no geo filter)
        "keywords": ["nuclear war", "world war 3", "bunker", "food shortage", "iodine tablets",
                     "chip shortage", "data breach", "tech layoffs", "market crash",
                     "short squeeze", "margin call", "recession"],
        "sectors":  ["BROAD MARKET", "SEMICONDUCTOR", "TECH"],
        "label":    "Global fear indicators + sector risk + market structure stress",
    },
    "US": {  # US retail attention and financial sector stress (E-001 2026-05-28)
        "keywords": ["NVDA stock", "Tesla stock crash", "AMD stock", "Apple stock drop", "Meta stock",
                     "bank run", "JPMorgan news", "Goldman Sachs"],
        "sectors":  ["TECH", "FINANCIALS", "BROAD MARKET"],
        "label":    "US watchlist company retail-attention spikes + financial sector stress",
    },
    "US_WATCHLIST": {  # Watchlist additions 2026-05/06 (E-001b + E-001c + E-001d 2026-06-02)
        "keywords": [
            "GE Vernova stock",
            "Constellation Energy stock",
            "Equinix stock",
            "CoStar stock",
            "Super Micro Computer stock",
            "Ecolab stock",
            "Dell stock",
            "Rocket Lab stock",
            "SPCE stock",
            "XOVR stock",
            # E-001c 2026-06-02: post-spinoff and deleverage additions
            "FedEx stock",
            "Hewlett Packard Enterprise stock",
            "IFF stock",
            # E-001d 2026-06-02: AI interconnect + consumer turnaround
            "Marvell Technology stock",
            "Victoria Secret stock",
            # E-001e 2026-06-03: AVGO Q3 $29.4B guidance + VSXY proxy battle + CEG nuclear thesis
            "Broadcom stock",
            "Broadcom earnings",
            "AI chip shortage",
            "nuclear power AI",
            "EV charger",
        ],
        "sectors":  ["TECH", "AI_INFRA", "ENERGY", "REAL_ESTATE", "INDUSTRIALS", "CHEMICALS", "CONSUMER"],
        "label":    "US watchlist additions 2026-05/06 retail-attention spikes (E-001b/c/d/e)",
    },
}

# Spike threshold: recent 7-day avg / prior-period avg
_TRENDS_SPIKE_RATIO = 2.0
# Score per spike, capped at 8.0
_TRENDS_SPIKE_SCORE = 4.0


def fetch_google_trends() -> list:
    """
    Monitor Google Trends for population-level fear/mobilization signals.
    Uses pytrends (unofficial Google Trends API, no key required).

    Detects civilian behavior that precedes market-moving events:
      - Conscription/exodus searches in authoritarian states (e.g. "draft" in Russia)
      - Emergency preparedness in conflict-adjacent regions (bunker, radiation)
      - Safe-haven demand globally (gold, food shortage, nuclear war)

    Spike detection: 7-day avg > 2x prior-period avg = flagged.
    Cache: data/gtrends_cache.json, 1-hour TTL.
    Returns list of dicts: {geo, keyword, spike_ratio, score, label, sectors}
    """
    CACHE_PATH = "data/gtrends_cache.json"
    cached = _load_cache(CACHE_PATH, 3600)
    if cached is not None:
        return cached

    try:
        from pytrends.request import TrendReq
    except ImportError:
        logger.warning("pytrends not installed - skipping Google Trends fetch (pip install pytrends)")
        return []

    flagged = []

    try:
        # urllib3 v2 removed 'method_whitelist' — patch Retry to accept it gracefully
        try:
            import urllib3.util.retry as _retry_mod
            _orig_retry_init = _retry_mod.Retry.__init__
            def _patched_retry_init(self, *args, **kwargs):
                kwargs.pop("method_whitelist", None)
                _orig_retry_init(self, *args, **kwargs)
            _retry_mod.Retry.__init__ = _patched_retry_init
        except Exception:
            pass
        pt = TrendReq(hl="en-US", tz=0, timeout=(10, 25), retries=2, backoff_factor=0.5)
    except Exception as e:
        logger.warning(f"Google Trends init failed: {e}")
        return []

    attempted_batches  = 0  # C-005: every batch attempted (success + failure)
    failed_batches     = 0  # C-005: batches that raised an error
    failed_429_batches = 0  # C-005: subset of failures that were 429 rate-limits
    empty_batches      = 0  # C-P-017b: batches where pytrends returned empty DataFrame
                             # without raising an exception (HTTP 400 / deprecated endpoint
                             # silent failure).  Tracked separately from failed_batches
                             # because pytrends swallows the 400 and returns [] instead of
                             # raising, so the except branch never fires.
    for geo, cfg in _TRENDS_WATCHLIST.items():
        keywords = cfg["keywords"]
        # pytrends accepts max 5 keywords per payload
        for batch_start in range(0, len(keywords), 5):
            batch = keywords[batch_start:batch_start + 5]
            attempted_batches += 1
            try:
                pt.build_payload(
                    batch,
                    timeframe="today 3-m",
                    geo=geo,
                )
                df = pt.interest_over_time()
                if df.empty:
                    # C-P-017b: count silent-empty batches separately.  A single
                    # empty batch is normal (low-volume keyword), but if *every*
                    # batch comes back empty with no exception it almost certainly
                    # means the batchexecute endpoint returned HTTP 400 and pytrends
                    # silently yielded an empty DataFrame instead of raising.
                    empty_batches += 1
                    continue

                # Split into recent 7 days vs prior period
                df = df.drop(columns=["isPartial"], errors="ignore")
                recent   = df.tail(7)
                baseline = df.iloc[:-7]
                if baseline.empty:
                    continue

                for kw in batch:
                    if kw not in df.columns:
                        continue
                    recent_avg   = recent[kw].mean()
                    baseline_avg = baseline[kw].mean()
                    if baseline_avg < 5:   # Too little search volume — skip noise
                        continue
                    ratio = recent_avg / baseline_avg
                    if ratio >= _TRENDS_SPIKE_RATIO:
                        score = min(_TRENDS_SPIKE_SCORE * (ratio / _TRENDS_SPIKE_RATIO), 8.0)
                        flagged.append({
                            "geo":         geo or "Global",
                            "keyword":     kw,
                            "spike_ratio": round(ratio, 2),
                            "score":       round(score, 1),
                            "label":       cfg["label"],
                            "sectors":     cfg["sectors"],
                            "recent_avg":  round(float(recent_avg), 1),
                            "baseline_avg": round(float(baseline_avg), 1),
                        })
                        logger.info(
                            f"Google Trends spike: '{kw}' in {geo or 'Global'} "
                            f"- {ratio:.1f}x baseline (score {score:.1f})"
                        )

                time.sleep(2)  # Respect rate limits

            except Exception as e:
                logger.warning(f"Google Trends fetch ({geo}, {batch}): {e}")
                time.sleep(5)  # Back off on error
                failed_batches += 1  # C-P-017
                if "429" in str(e) or "too many" in str(e).lower():
                    failed_429_batches += 1  # C-P-017

    # C-P-017: Return DATA_UNAVAILABLE sentinel when ALL batches are 429-throttled
    if attempted_batches > 0 and failed_429_batches == attempted_batches:
        sentinel = [{"status": "DATA_UNAVAILABLE", "reason": "429_rate_limited",
                     "total_batches": attempted_batches}]
        logger.warning(
            f"Google Trends: all {attempted_batches} batches rate-limited — returning DATA_UNAVAILABLE sentinel"
        )
        _save_cache(CACHE_PATH, sentinel)
        return sentinel

    # C-P-017b: Return DATA_UNAVAILABLE sentinel when ALL batches returned empty
    # DataFrames silently and NO exception occurred.  This is the fingerprint of
    # pytrends silently swallowing an HTTP 400 from the deprecated batchexecute
    # endpoint — it's indistinguishable from a genuine "zero interest globally"
    # reading but statistically impossible across every keyword/geo combination
    # simultaneously.  Never write an all-empty result to cache (it would serve a
    # false all-clear for the full 1-hour TTL).
    if attempted_batches > 0 and empty_batches == attempted_batches and failed_batches == 0:
        sentinel = [{"status": "DATA_UNAVAILABLE", "reason": "endpoint_silent_empty_all_batches",
                     "total_batches": attempted_batches}]
        logger.warning(
            f"Google Trends: all {attempted_batches} batches returned empty silently "
            f"(HTTP 400 / deprecated endpoint suspected) — returning DATA_UNAVAILABLE sentinel"
        )
        # Do NOT cache this sentinel — let the next cycle retry the live endpoint.
        return sentinel

    _save_cache(CACHE_PATH, flagged)
    logger.info(f"Google Trends: {len(flagged)} spikes detected across {len(_TRENDS_WATCHLIST)} regions")
    return flagged


# ─────────────────────────────────────────────
# Fragrance Trend Monitor (IPAR/COTY watchlist)
# ─────────────────────────────────────────────
# Two-signal Google Trends monitor for the fragrance fad thesis:
#   adoption velocity (how-to-apply searches) AND
#   backlash velocity (anti-fragrance / overspray cringe content)
# A fad confirmed by backlash >= adoption is often a short setup;
# rising adoption with low backlash is a long setup.
_FRAGRANCE_ADOPTION_KEYWORDS = ["cologne spray", "fragrance spray", "how many sprays cologne"]
_FRAGRANCE_BACKLASH_KEYWORDS = ["too much cologne", "cologne overspray", "cologne cringe"]

_FRAGRANCE_NEUTRAL_RESULT: dict = {
    "adoption_state":       "FLAT",
    "backlash_state":       "FLAT",
    "adoption_vs_peak_pct": 0.0,
    "backlash_ratio":       0.0,
    "weeks_elevated":       0,
    "signal":               "NEUTRAL",
    "note":                 "Insufficient data",
}


def _classify_fragrance_trend(series: "pd.Series") -> dict:
    """
    Classify a keyword group's trend state from its daily interest series.
    Returns dict with: state, ma_current, ma_peak, vs_peak_pct, weeks_elevated.
    States: RISING, SUSTAINED, ROLLING_OVER, FLAT.
    """
    empty = {
        "state":          "FLAT",
        "ma_current":     0.0,
        "ma_peak":        0.0,
        "vs_peak_pct":    0.0,
        "weeks_elevated": 0,
    }
    if series is None or series.empty or len(series) < 21:
        return empty

    ma = series.rolling(7, min_periods=3).mean().dropna()
    if ma.empty:
        return empty

    ma_current = float(ma.iloc[-1])
    ma_2wk_ago = float(ma.iloc[-15]) if len(ma) >= 15 else float(ma.iloc[0])
    ma_peak    = float(ma.max())
    peak_idx   = int(ma.values.argmax())
    days_since_peak = (len(ma) - 1) - peak_idx

    vs_peak_pct = ((ma_current - ma_peak) / ma_peak * 100) if ma_peak > 0 else 0.0

    # Baseline: median of first half of the series (older data, before any spike)
    baseline = float(series.iloc[: max(1, len(series) // 2)].median())
    elevated_threshold = max(baseline * 1.2, 5.0)

    # Count consecutive most-recent 7-day windows with avg above threshold
    weeks_elevated = 0
    week_size = 7
    cursor = len(ma)
    while cursor >= week_size:
        window = ma.iloc[cursor - week_size : cursor]
        if float(window.mean()) >= elevated_threshold:
            weeks_elevated += 1
            cursor -= week_size
        else:
            break

    # State classification (order matters: ROLLING_OVER > RISING > SUSTAINED > FLAT)
    if days_since_peak > 14 and ma_peak > 0 and ma_current < ma_peak * 0.85:
        state = "ROLLING_OVER"
    elif ma_2wk_ago > 0 and ma_current > ma_2wk_ago * 1.20:
        state = "RISING"
    elif weeks_elevated >= 2 and ma_current >= baseline * 1.2 and ma_current >= ma_2wk_ago * 0.9:
        state = "SUSTAINED"
    else:
        state = "FLAT"

    return {
        "state":          state,
        "ma_current":     round(ma_current, 2),
        "ma_peak":        round(ma_peak, 2),
        "vs_peak_pct":    round(vs_peak_pct, 1),
        "weeks_elevated": weeks_elevated,
    }


def fetch_fragrance_trend() -> dict:
    """
    Google Trends monitor for the cologne/fragrance fad thesis (IPAR/COTY).
    Fetches 90-day daily interest for adoption and backlash keyword groups,
    computes 7-day MA trends, and emits a LONG_SETUP/SHORT_SETUP/WATCH/NEUTRAL
    signal.
    Cache: data/fragrance_trend_cache.json, 24-hour TTL (Google Trends rate
    limits aggressively; running once/day is enough for a fad-cycle signal).
    Never raises - returns NEUTRAL on any failure.
    """
    CACHE_PATH = "data/fragrance_trend_cache.json"
    cached = _load_cache(CACHE_PATH, 86400)
    if cached is not None:
        return cached

    try:
        from pytrends.request import TrendReq
    except ImportError:
        logger.warning("FRAGRANCE: pytrends unavailable - install with pip install pytrends")
        result = dict(_FRAGRANCE_NEUTRAL_RESULT)
        _save_cache(CACHE_PATH, result)
        return result

    # urllib3 v2 compatibility (same patch as fetch_google_trends)
    try:
        import urllib3.util.retry as _retry_mod
        _orig_retry_init = _retry_mod.Retry.__init__
        def _patched_retry_init(self, *args, **kwargs):
            kwargs.pop("method_whitelist", None)
            _orig_retry_init(self, *args, **kwargs)
        _retry_mod.Retry.__init__ = _patched_retry_init
    except Exception:
        pass

    try:
        pt = TrendReq(hl="en-US", tz=0, timeout=(10, 25), retries=2, backoff_factor=0.5)
    except Exception as e:
        logger.warning(f"FRAGRANCE: pytrends init failed: {e}")
        return dict(_FRAGRANCE_NEUTRAL_RESULT)

    def _fetch_batch(keywords):
        try:
            pt.build_payload(keywords, timeframe="today 3-m", geo="")
            df = pt.interest_over_time()
            if df is None or df.empty:
                return None
            return df.drop(columns=["isPartial"], errors="ignore")
        except Exception as e:
            msg = str(e).lower()
            if "429" in msg or "toomanyrequests" in msg or "rate limit" in msg:
                logger.warning(f"FRAGRANCE: Google Trends 429 rate limit on batch {keywords}")
            else:
                logger.warning(f"FRAGRANCE: trend fetch failed for {keywords}: {e}")
            return None

    adoption_df = _fetch_batch(_FRAGRANCE_ADOPTION_KEYWORDS)
    time.sleep(2)  # Spacing between batches to dodge rate limiting
    backlash_df = _fetch_batch(_FRAGRANCE_BACKLASH_KEYWORDS)

    if adoption_df is None or backlash_df is None:
        logger.warning("FRAGRANCE: insufficient Google Trends data - returning NEUTRAL (no cache write)")
        return dict(_FRAGRANCE_NEUTRAL_RESULT)

    adoption_cols = [c for c in adoption_df.columns if c in _FRAGRANCE_ADOPTION_KEYWORDS]
    backlash_cols = [c for c in backlash_df.columns if c in _FRAGRANCE_BACKLASH_KEYWORDS]
    if not adoption_cols or not backlash_cols:
        logger.warning("FRAGRANCE: keyword columns missing from response - returning NEUTRAL")
        return dict(_FRAGRANCE_NEUTRAL_RESULT)

    adoption_series = adoption_df[adoption_cols].sum(axis=1)
    backlash_series = backlash_df[backlash_cols].sum(axis=1)

    adoption = _classify_fragrance_trend(adoption_series)
    backlash = _classify_fragrance_trend(backlash_series)

    # backlash_ratio: each group is independently normalized to 0-100 by pytrends,
    # so the ratio is directional but not strictly absolute. A backlash MA at the
    # same normalized level as adoption MA still means backlash is a meaningful
    # share of conversation about the topic.
    backlash_ratio = (
        backlash["ma_current"] / adoption["ma_current"]
        if adoption["ma_current"] > 0 else 0.0
    )

    weeks_elevated = adoption["weeks_elevated"]

    # Signal logic (SHORT checks first - backlash > 1.5 trumps rising adoption)
    if adoption["state"] == "ROLLING_OVER" and weeks_elevated >= 2:
        signal = "SHORT_SETUP"
        note = (
            f"Adoption ROLLING_OVER ({adoption['vs_peak_pct']:.0f}% off peak), "
            f"backlash_ratio={backlash_ratio:.2f} - IPAR/COTY trim or short candidate"
        )
    elif backlash_ratio > 1.5:
        signal = "SHORT_SETUP"
        note = (
            f"Backlash dominating (ratio {backlash_ratio:.2f}) - "
            "fad exhaustion likely for IPAR/COTY"
        )
    elif adoption["state"] in ("RISING", "SUSTAINED") and backlash_ratio < 0.5 and weeks_elevated >= 2:
        signal = "LONG_SETUP"
        note = (
            f"Adoption {adoption['state']} for {weeks_elevated}w, "
            f"backlash quiet (ratio {backlash_ratio:.2f}) - IPAR/COTY constructive"
        )
    elif adoption["state"] == "RISING" and weeks_elevated < 2:
        signal = "WATCH"
        note = (
            f"Adoption RISING but only {weeks_elevated}w elevated - "
            f"backlash_ratio={backlash_ratio:.2f} - too early to size"
        )
    else:
        signal = "NEUTRAL"
        note = (
            f"adoption={adoption['state']}, backlash={backlash['state']}, "
            f"weeks_elevated={weeks_elevated}, ratio={backlash_ratio:.2f}"
        )

    result = {
        "adoption_state":       adoption["state"],
        "backlash_state":       backlash["state"],
        "adoption_vs_peak_pct": adoption["vs_peak_pct"],
        "backlash_ratio":       round(backlash_ratio, 2),
        "weeks_elevated":       weeks_elevated,
        "signal":               signal,
        "note":                 note,
    }

    _save_cache(CACHE_PATH, result)
    logger.info(f"FRAGRANCE [IPAR/COTY]: {signal} - {note}")
    return result


# ─────────────────────────────────────────────
# FINRA Reg SHO — Daily Short Volume (microstructure)
# ─────────────────────────────────────────────
def fetch_short_interest(symbols: list) -> dict:
    """
    Per-symbol daily short-sale volume ratio from FINRA's consolidated Reg SHO
    files (cdn.finra.org). Free, no key. This is short *volume* (the share of
    the day's tape that printed short), NOT bi-monthly settled short interest —
    it is the same raw feed Ortex/S3 build intraday short-pressure signals from.

    For each watchlist symbol we compute the latest short-volume ratio and a
    5-trading-day average, then flag:
      - ratio >= 0.55 AND rising         -> ELEVATED_SHORT_PRESSURE (squeeze fuel / bearish tape)
      - ratio <= 0.35                    -> LIGHT_SHORTING
    Cache: data/short_interest_cache.json, 6-hour TTL (source is daily).
    """
    CACHE_PATH = "data/short_interest_cache.json"
    cached = _load_cache(CACHE_PATH, 21600)
    if cached is not None:
        return cached

    hdr = {"User-Agent": "BattureBot research kewjr10@gmail.com"}
    wanted = {s.upper() for s in symbols}
    wanted |= {s.replace(".", "").replace("-", "") for s in wanted}  # BRK.B -> BRKB variant

    # Collect up to 5 most recent daily files (walk back up to 12 calendar days)
    daily_ratios: dict = {}   # symbol -> [ratio_oldest ... ratio_latest]
    files_used: list = []
    for back in range(1, 13):
        if len(files_used) >= 5:
            break
        d = (date.today() - timedelta(days=back)).strftime("%Y%m%d")
        url = f"https://cdn.finra.org/equity/regsho/daily/CNMSshvol{d}.txt"
        try:
            r = requests.get(url, headers=hdr, timeout=20)
            if r.status_code != 200 or len(r.text) < 100:
                continue
            files_used.append(d)
            for line in r.text.splitlines()[1:]:  # skip header
                parts = line.split("|")
                if len(parts) < 5:
                    continue
                sym = parts[1].strip().upper()
                if sym not in wanted:
                    continue
                try:
                    short_v = float(parts[2])
                    total_v = float(parts[4])
                except (ValueError, IndexError):
                    continue
                if total_v <= 0:
                    continue
                daily_ratios.setdefault(sym, []).append(round(short_v / total_v, 4))
        except Exception as e:
            logger.debug(f"FINRA short volume fetch ({d}): {e}")

    # files were appended newest-first; reverse so each symbol list is oldest->latest
    for sym in daily_ratios:
        daily_ratios[sym] = list(reversed(daily_ratios[sym]))

    per_symbol: dict = {}
    flagged: list = []
    for sym, ratios in daily_ratios.items():
        if not ratios:
            continue
        latest = ratios[-1]
        avg5 = round(sum(ratios) / len(ratios), 4)
        rising = latest > avg5
        signal = "NEUTRAL"
        if latest >= 0.55 and rising:
            signal = "ELEVATED_SHORT_PRESSURE"
        elif latest <= 0.35:
            signal = "LIGHT_SHORTING"
        entry = {
            "short_vol_ratio": latest,
            "avg_ratio_5d":    avg5,
            "days":            len(ratios),
            "trend":           "RISING" if rising else "FALLING",
            "signal":          signal,
        }
        per_symbol[sym] = entry
        if signal != "NEUTRAL":
            flagged.append({"symbol": sym, **entry})

    flagged.sort(key=lambda x: x["short_vol_ratio"], reverse=True)
    result = {
        "as_of":      files_used[0] if files_used else None,
        "files_used": files_used,
        "symbols":    per_symbol,
        "flagged":    flagged,
    }
    _save_cache(CACHE_PATH, result)
    logger.info(
        f"Short interest (FINRA): {len(per_symbol)} symbols, "
        f"{len(flagged)} flagged, {len(files_used)} daily files"
    )
    return result


# ─────────────────────────────────────────────
# Analyst Ratings — Upgrades/Downgrades & Recommendation Trend (yfinance)
# ─────────────────────────────────────────────
def fetch_analyst_ratings(symbols: list) -> dict:
    """
    Per-symbol analyst revision momentum via yfinance:
      - upgrades / downgrades in the last 30 days (Action column)
      - recommendation buy-share now (-1m) vs 3 months ago (-3m) = momentum
    Flags POSITIVE_REVISION (>=2 net upgrades or improving buy-share) and
    NEGATIVE_REVISION (>=2 net downgrades or deteriorating buy-share).
    Cache: data/analyst_ratings_cache.json, 4-hour TTL.
    """
    CACHE_PATH = "data/analyst_ratings_cache.json"
    cached = _load_cache(CACHE_PATH, 14400)
    if cached is not None:
        return cached

    _ensure_yf_cache()
    per_symbol: dict = {}
    flagged: list = []
    cutoff = pd.Timestamp.now() - pd.Timedelta(days=30)

    for sym in symbols[:30]:  # cap for rate limiting
        ups = downs = 0
        recent_actions: list = []
        buy_share = momentum = None
        try:
            ticker = yf.Ticker(sym)

            # --- upgrades/downgrades (last 30d) ---
            try:
                ud = ticker.upgrades_downgrades
                if ud is not None and not ud.empty:
                    ud = ud.copy()
                    idx = pd.to_datetime(ud.index, errors="coerce")
                    try:
                        idx = idx.tz_localize(None)
                    except (TypeError, AttributeError):
                        try:
                            idx = idx.tz_convert(None)
                        except (TypeError, AttributeError):
                            pass
                    ud.index = idx
                    recent = ud[ud.index >= cutoff]
                    for _, row in recent.iterrows():
                        action = str(row.get("Action", "")).lower()
                        if action in ("up", "init") and str(row.get("ToGrade", "")):
                            if action == "up":
                                ups += 1
                        if action == "down":
                            downs += 1
                        recent_actions.append({
                            "firm":   str(row.get("Firm", "")),
                            "action": action,
                            "to":     str(row.get("ToGrade", "")),
                            "from":   str(row.get("FromGrade", "")),
                        })
            except Exception as e:
                logger.debug(f"upgrades_downgrades ({sym}): {e}")

            # --- recommendation buy-share momentum ---
            try:
                rec = ticker.recommendations
                if rec is not None and not rec.empty and "period" in rec.columns:
                    rec = rec.set_index("period")

                    def _bshare(p):
                        if p not in rec.index:
                            return None
                        r = rec.loc[p]
                        tot = float(r[["strongBuy", "buy", "hold", "sell", "strongSell"]].sum())
                        return round((float(r["strongBuy"]) + float(r["buy"])) / tot, 3) if tot > 0 else None

                    buy_share = _bshare("-1m")
                    old_share = _bshare("-3m")
                    if buy_share is not None and old_share is not None:
                        momentum = round(buy_share - old_share, 3)
            except Exception as e:
                logger.debug(f"recommendations ({sym}): {e}")

            net = ups - downs
            signal = "NEUTRAL"
            if net >= 2 or (momentum is not None and momentum >= 0.05):
                signal = "POSITIVE_REVISION"
            elif net <= -2 or (momentum is not None and momentum <= -0.05):
                signal = "NEGATIVE_REVISION"

            entry = {
                "upgrades_30d":   ups,
                "downgrades_30d": downs,
                "net":            net,
                "buy_share":      buy_share,
                "rec_momentum":   momentum,
                "recent_actions": recent_actions[:6],
                "signal":         signal,
            }
            per_symbol[sym] = entry
            if signal != "NEUTRAL":
                flagged.append({"symbol": sym, "signal": signal,
                                "net": net, "rec_momentum": momentum})
            time.sleep(0.2)
        except Exception as e:
            logger.warning(f"Analyst ratings fetch error ({sym}): {e}")

    result = {"symbols": per_symbol, "flagged": flagged}
    # Don't cache an empty result (total upstream failure) — retry next cycle instead.
    if per_symbol:
        _save_cache(CACHE_PATH, result)
    else:
        logger.warning("Analyst ratings: no symbols scored (upstream empty/throttled) — not caching empty result")
    logger.info(
        f"Analyst ratings: {len(per_symbol)} symbols scored, "
        f"{len(flagged)} with revision signal"
    )
    return result


# ─────────────────────────────────────────────
# Credit & Dollar Regime Panel (yfinance)
# ─────────────────────────────────────────────
def fetch_credit_regime() -> dict:
    """
    Risk-regime panel from liquid proxies (yfinance, intraday-fresh vs FRED's
    daily lag). Complements the FRED 2s10s yield-curve signal:
      - HYG/LQD ratio vs its 20d MA = credit spread direction (HY vs IG).
        Falling ratio = HY underperforming = credit stress = RISK_OFF.
      - VIX / VIX3M term structure. > 1.0 = backwardation = acute stress.
      - DXY level + 20d change. Sharp dollar strength = global risk-off / EM stress.
    Emits a RISK_ON / NEUTRAL / RISK_OFF regime label.
    Cache: data/credit_regime_cache.json, 1-hour TTL.
    """
    CACHE_PATH = "data/credit_regime_cache.json"
    cached = _load_cache(CACHE_PATH, 3600)
    if cached is not None:
        return cached

    _ensure_yf_cache()
    result: dict = {
        "hyg_lqd_ratio": None, "hyg_lqd_ma20": None, "credit_stress": None,
        "vix": None, "vix3m": None, "vix_term_structure": None, "vix_backwardation": None,
        "dxy": None, "dxy_chg_20d_pct": None,
        "regime": "NEUTRAL", "signals": [],
    }

    def _closes(sym, period="2mo"):
        try:
            h = yf.Ticker(sym).history(period=period)
            return h["Close"].dropna() if h is not None and not h.empty else None
        except Exception as e:
            logger.debug(f"credit_regime {sym}: {e}")
            return None

    risk_off = risk_on = 0

    # --- credit spread proxy: HYG/LQD ---
    hyg, lqd = _closes("HYG"), _closes("LQD")
    if hyg is not None and lqd is not None and len(hyg) >= 20 and len(lqd) >= 20:
        ratio = (hyg / lqd).dropna()
        if len(ratio) >= 20:
            now = float(ratio.iloc[-1])
            ma20 = float(ratio.tail(20).mean())
            result["hyg_lqd_ratio"] = round(now, 4)
            result["hyg_lqd_ma20"] = round(ma20, 4)
            stress = now < ma20
            result["credit_stress"] = bool(stress)
            if stress:
                risk_off += 1
                result["signals"].append("CREDIT_STRESS")
            else:
                risk_on += 1

    # --- VIX term structure ---
    vix, vix3m = _closes("^VIX", "1mo"), _closes("^VIX3M", "1mo")
    if vix is not None and len(vix):
        v = float(vix.iloc[-1]); result["vix"] = round(v, 2)
        if v >= 25:
            risk_off += 1; result["signals"].append("VIX_ELEVATED")
        elif v <= 14:
            risk_on += 1
    if vix is not None and vix3m is not None and len(vix) and len(vix3m):
        v, v3 = float(vix.iloc[-1]), float(vix3m.iloc[-1])
        if v3 > 0:
            ts = round(v / v3, 3)
            result["vix3m"] = round(v3, 2)
            result["vix_term_structure"] = ts
            back = ts > 1.0
            result["vix_backwardation"] = bool(back)
            if back:
                risk_off += 1; result["signals"].append("VIX_BACKWARDATION")

    # --- dollar index ---
    dxy = _closes("DX-Y.NYB", "2mo")
    if dxy is not None and len(dxy) >= 21:
        now = float(dxy.iloc[-1]); prior = float(dxy.iloc[-21])
        result["dxy"] = round(now, 2)
        if prior > 0:
            chg = round((now - prior) / prior * 100, 2)
            result["dxy_chg_20d_pct"] = chg
            if chg >= 3.0:
                risk_off += 1; result["signals"].append("DOLLAR_SURGE")

    if risk_off >= 2 and risk_off > risk_on:
        result["regime"] = "RISK_OFF"
    elif risk_on >= 2 and risk_on > risk_off:
        result["regime"] = "RISK_ON"

    _save_cache(CACHE_PATH, result)
    logger.info(
        f"Credit regime: {result['regime']} | HYG/LQD={result['hyg_lqd_ratio']} "
        f"(ma20={result['hyg_lqd_ma20']}) | VIX={result['vix']} "
        f"term={result['vix_term_structure']} | DXY={result['dxy']} "
        f"({result['dxy_chg_20d_pct']}%) | signals={result['signals']}"
    )
    return result


# ─────────────────────────────────────────────
# IV Rank — per-symbol implied-volatility percentile (yfinance options)
# ─────────────────────────────────────────────
_IV_HISTORY_PATH = "data/iv_history.json"
_IV_HISTORY_MAX = 252  # ~1 trading year per symbol


def _load_iv_history() -> dict:
    try:
        if os.path.exists(_IV_HISTORY_PATH):
            with open(_IV_HISTORY_PATH) as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def fetch_iv_rank(symbols: list) -> dict:
    """
    Per-symbol IV rank (percentile of today's ATM implied vol within its own
    trailing history). yfinance exposes a live option chain but no IV history,
    so this fetcher SELF-BOOTSTRAPS: each run appends today's ATM IV to a rolling
    per-symbol series in data/iv_history.json (capped at ~252 points) and ranks
    today against the stored window.

    IV rank is institutional-grade volatility context:
      - rank >= 80 -> HIGH_IV  (premium rich; favors mean-reversion / selling vol)
      - rank <= 20 -> LOW_IV   (cheap optionality; favors buying vol)
    Until >=20 history points exist a symbol reports status=BOOTSTRAPPING (rank=None).
    Cache: data/iv_rank_cache.json, 4-hour TTL. History file persists across runs.
    """
    CACHE_PATH = "data/iv_rank_cache.json"
    cached = _load_cache(CACHE_PATH, 14400)
    if cached is not None:
        return cached

    _ensure_yf_cache()
    history = _load_iv_history()
    today_iso = date.today().isoformat()
    per_symbol: dict = {}
    flagged: list = []

    for sym in symbols[:25]:
        try:
            ticker = yf.Ticker(sym)
            exps = ticker.options
            if not exps:
                continue
            chain = ticker.option_chain(exps[0])
            calls, puts = chain.calls, chain.puts
            if calls.empty and puts.empty:
                continue

            # spot
            spot = None
            try:
                spot = ticker.fast_info.get("lastPrice")
            except Exception:
                pass
            if not spot:
                h = ticker.history(period="1d")
                spot = float(h["Close"].iloc[-1]) if h is not None and not h.empty else None
            if not spot:
                continue

            ivs = []
            for df_opts in (calls, puts):
                if df_opts is None or df_opts.empty:
                    continue
                d = df_opts.copy()
                d["dist"] = (d["strike"] - spot).abs()
                atm = d.nsmallest(1, "dist").iloc[0]
                iv = float(atm.get("impliedVolatility", 0) or 0)
                if iv > 0:
                    ivs.append(iv)
            if not ivs:
                continue
            atm_iv = round(sum(ivs) / len(ivs), 4)

            # append to rolling history (one point per calendar day)
            series = history.get(sym, [])
            if not series or series[-1][0] != today_iso:
                series.append([today_iso, atm_iv])
            else:
                series[-1] = [today_iso, atm_iv]
            series = series[-_IV_HISTORY_MAX:]
            history[sym] = series

            vals = [v for _, v in series]
            if len(vals) >= 20:
                rank = round(sum(1 for v in vals if v <= atm_iv) / len(vals) * 100, 1)
                status = "OK"
                signal = "HIGH_IV" if rank >= 80 else "LOW_IV" if rank <= 20 else "NEUTRAL"
            else:
                rank = None
                status = "BOOTSTRAPPING"
                signal = "NEUTRAL"

            entry = {
                "atm_iv":       atm_iv,
                "iv_rank":      rank,
                "history_days": len(vals),
                "status":       status,
                "signal":       signal,
            }
            per_symbol[sym] = entry
            if signal != "NEUTRAL":
                flagged.append({"symbol": sym, "iv_rank": rank, "signal": signal})
            time.sleep(0.3)
        except Exception as e:
            logger.warning(f"IV rank fetch error ({sym}): {e}")

    # persist updated history (best-effort)
    try:
        os.makedirs(os.path.dirname(_IV_HISTORY_PATH), exist_ok=True)
        with open(_IV_HISTORY_PATH, "w") as f:
            json.dump(history, f)
    except Exception as e:
        logger.warning(f"IV history write failed: {e}")

    result = {"as_of": today_iso, "symbols": per_symbol, "flagged": flagged}
    # Don't cache an empty result (total upstream failure) — retry next cycle instead.
    if per_symbol:
        _save_cache(CACHE_PATH, result)
    else:
        logger.warning("IV rank: no symbols scored (upstream empty/throttled) — not caching empty result")
    n_ranked = sum(1 for v in per_symbol.values() if v["iv_rank"] is not None)
    logger.info(
        f"IV rank: {len(per_symbol)} symbols ({n_ranked} ranked, "
        f"{len(per_symbol) - n_ranked} bootstrapping), {len(flagged)} flagged"
    )
    return result


# ─────────────────────────────────────────────
# Fed Communications — FOMC / Beige Book / speeches tone (federalreserve.gov RSS)
# ─────────────────────────────────────────────
_FED_FEEDS = [
    ("monetary", "https://www.federalreserve.gov/feeds/press_monetary.xml"),
    ("speeches", "https://www.federalreserve.gov/feeds/speeches.xml"),
    ("all",      "https://www.federalreserve.gov/feeds/press_all.xml"),
]

_HAWKISH_KW = frozenset({
    "hike", "tighten", "tightening", "raise rates", "restrictive", "inflationary",
    "overheating", "higher for longer", "hawkish", "rate increase", "combat inflation",
})
_DOVISH_KW = frozenset({
    "cut", "cuts", "easing", "ease", "accommodative", "lower rates", "stimulus",
    "dovish", "rate cut", "soft landing", "pause", "patient", "downside risks",
})


def fetch_fed_communications() -> dict:
    """
    Parse recent Federal Reserve RSS items (monetary press releases, speeches,
    all press) for hawkish/dovish tone and detect FOMC minutes / statements /
    Beige Book releases in the last 14 days. Free, no key.

    net_tone in {HAWKISH, DOVISH, NEUTRAL} from keyword balance across items.
    Cache: data/fed_comms_cache.json, 6-hour TTL.
    """
    from email.utils import parsedate_to_datetime

    CACHE_PATH = "data/fed_comms_cache.json"
    cached = _load_cache(CACHE_PATH, 21600)
    if cached is not None:
        return cached

    hdr = {"User-Agent": "BattureBot research kewjr10@gmail.com"}
    cutoff = time.time() - 14 * 86400
    items: list = []
    hawk = dove = 0
    fomc_or_beige = False
    seen_titles: set = set()

    for feed_name, url in _FED_FEEDS:
        try:
            r = requests.get(url, headers=hdr, timeout=15)
            if r.status_code != 200:
                continue
            # Fed feeds are served with a UTF-8 BOM that breaks ET.fromstring on
            # the decoded str; decode the raw bytes with utf-8-sig to drop it.
            try:
                text = r.content.decode("utf-8-sig")
            except Exception:
                text = (r.text or "")
            try:
                root = ET.fromstring(text)
            except ET.ParseError as e:
                logger.warning(f"Fed feed parse failed ({feed_name}): {e}")
                continue

            for item in root.iter("item"):
                title = (item.findtext("title") or "").strip()
                if not title or title in seen_titles:
                    continue
                desc = (item.findtext("description") or "").strip()
                raw_date = item.findtext("pubDate") or ""
                pub_ts = None
                try:
                    if raw_date:
                        pub_ts = parsedate_to_datetime(raw_date).timestamp()
                except Exception:
                    pass
                if pub_ts is not None and pub_ts < cutoff:
                    continue
                seen_titles.add(title)

                blob = f"{title} {desc}".lower()
                h = sum(1 for k in _HAWKISH_KW if k in blob)
                d = sum(1 for k in _DOVISH_KW if k in blob)
                hawk += h
                dove += d

                itype = "speech"
                if "minutes" in blob:
                    itype = "FOMC_MINUTES"; fomc_or_beige = True
                elif "beige book" in blob:
                    itype = "BEIGE_BOOK"; fomc_or_beige = True
                elif "fomc" in blob or "federal open market committee" in blob:
                    itype = "FOMC_STATEMENT"; fomc_or_beige = True

                items.append({
                    "title": title[:160],
                    "type":  itype,
                    "tone":  "HAWKISH" if h > d else "DOVISH" if d > h else "NEUTRAL",
                    "date":  raw_date,
                    "link":  (item.findtext("link") or "").strip(),
                })
        except Exception as e:
            logger.warning(f"Fed feed fetch failed ({feed_name}): {e}")

    if hawk > dove * 1.3:
        net_tone = "HAWKISH"
    elif dove > hawk * 1.3:
        net_tone = "DOVISH"
    else:
        net_tone = "NEUTRAL"

    signals = []
    if net_tone != "NEUTRAL":
        signals.append(f"FED_{net_tone}")
    if fomc_or_beige:
        signals.append("FOMC_OR_BEIGEBOOK_RECENT")

    result = {
        "net_tone":                net_tone,
        "hawkish_hits":            hawk,
        "dovish_hits":             dove,
        "fomc_or_beigebook_recent": fomc_or_beige,
        "recent_items":            items[:20],
        "signals":                 signals,
    }
    _save_cache(CACHE_PATH, result)
    logger.info(
        f"Fed comms: net_tone={net_tone} (hawk {hawk}/dove {dove}), "
        f"{len(items)} items, fomc_or_beige={fomc_or_beige}"
    )
    return result


# ─────────────────────────────────────────────
# Shared Signal Cache (macro = single fetcher; others read this file)
# ─────────────────────────────────────────────
SIGNAL_CACHE_PATH = "logs/signal_cache.json"
SIGNAL_CACHE_MAX_AGE_SECONDS = 600  # readers should consider data > 10 min stale


def _write_signal_cache(signal_block: dict) -> None:
    """
    Persist the full signal_block to logs/signal_cache.json so that other
    agents (swing, hold, moonshot, wheel, night research) can read shared
    macro signals without re-fetching upstream APIs.

    Best-effort: failure is logged but never raised. The macro agent stays
    functional even if the disk write fails.
    """
    try:
        os.makedirs(os.path.dirname(SIGNAL_CACHE_PATH), exist_ok=True)
        tmp_path = SIGNAL_CACHE_PATH + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(signal_block, f, default=str)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, SIGNAL_CACHE_PATH)
        logger.info(
            f"signal_cache: wrote {len(signal_block)} keys to {SIGNAL_CACHE_PATH}"
        )
    except Exception as e:
        logger.warning(f"signal_cache: write failed ({SIGNAL_CACHE_PATH}): {e}")


def read_signal_cache(max_age_seconds: int = SIGNAL_CACHE_MAX_AGE_SECONDS) -> Optional[dict]:
    """
    Read the shared signal cache written by the macro agent. Returns None
    if the cache is missing or older than max_age_seconds. Other agents
    should call this instead of get_signal_block() to avoid duplicating
    fetcher load on upstream APIs.
    """
    try:
        if not os.path.exists(SIGNAL_CACHE_PATH):
            logger.info(f"signal_cache: MISS (no file at {SIGNAL_CACHE_PATH})")
            return None
        age = time.time() - os.path.getmtime(SIGNAL_CACHE_PATH)
        if age > max_age_seconds:
            logger.info(
                f"signal_cache: STALE age={int(age)}s > max={max_age_seconds}s"
            )
            return None
        with open(SIGNAL_CACHE_PATH, "r", encoding="utf-8") as f:
            block = json.load(f)
        logger.info(f"signal_cache: HIT age={int(age)}s ({SIGNAL_CACHE_PATH})")
        return block
    except Exception as e:
        logger.warning(f"signal_cache: read failed ({SIGNAL_CACHE_PATH}): {e}")
        return None


# ─────────────────────────────────────────────
# Blind-spot fail-safe (N-034)
# ─────────────────────────────────────────────
# When the narrow event-source set feeding `all_events` in get_signal_block
# (GDELT / FIRMS / Reddit / EDGAR) returns empty, `_compute_risk_score([])` is 0
# — a *fail-open* that reads as "all clear" even when the sentinel is simply
# blind (those scrapers dead / timed out / missed the story). The futures layer
# then sees macro_risk=0, passes its `<30`/`<20` gates, and enters leveraged
# longs during an active geo shock ("Low macro risk (0)").
#
# Fix: when there are NO scored events but an INDEPENDENT geo-tension corroborator
# is firing (a gold spike, VIX risk-off, or a Kpler oil-geo signal), floor the
# macro overlay instead of trusting the zero. 50 == the futures layer's own
# default for a *missing* risk_score and sits below MACRO_RISK_HALT (65), so the
# floor never trips a bot-wide halt — it only restores the safe default the
# false-zero was overriding. Corroboration must be POSITIVE (we don't floor when
# we simply can't check), so genuinely calm bull regimes are not over-blocked.
MACRO_RISK_BLIND_FLOOR = 50          # floor applied when blind-but-corroborated
GOLD_SPIKE_PCT         = 1.5         # daily GLD move (%) that corroborates a shock


def _gold_spike_pct() -> Optional[float]:
    """Return GLD's most-recent daily % change, or None if unavailable.

    Independent of the event scrapers, so it can corroborate a geo shock even
    when GDELT/FIRMS/Reddit/EDGAR all come back empty. Fails closed to None
    (no corroboration -> no floor) rather than fabricating a value."""
    try:
        import yfinance as yf
        hist = yf.download("GLD", period="5d", interval="1d", progress=False)
        if hist is None or hist.empty or len(hist) < 2:
            return None
        if hasattr(hist.columns, "levels"):
            hist.columns = [c[0].lower() for c in hist.columns]
        else:
            hist.columns = [c.lower() for c in hist.columns]
        closes = hist["close"].astype(float)
        prev, last = float(closes.iloc[-2]), float(closes.iloc[-1])
        if prev <= 0:
            return None
        return (last - prev) / prev * 100.0
    except Exception as e:
        logger.warning(f"gold-spike corroboration fetch failed: {e}")
        return None


def _detect_blindspot_tension(results: dict, gold_spike_pct: Optional[float]) -> Tuple[bool, list]:
    """Look for INDEPENDENT corroboration that macro tension is real when the
    event sources returned empty. Returns (is_tense, reasons).

    Uses only meaningful elevated-state signals — a gold spike, an explicit VIX
    risk-off flag, or a Kpler oil/geopolitical signal — none of which are "on"
    during a calm market, so calm bull days are not falsely floored."""
    reasons: list = []
    if gold_spike_pct is not None and gold_spike_pct >= GOLD_SPIKE_PCT:
        reasons.append(f"gold_spike={gold_spike_pct:.1f}%>={GOLD_SPIKE_PCT}%")
    cr = results.get("credit_regime", {}) or {}
    cr_signals = cr.get("signals", []) or []
    if "VIX_ELEVATED" in cr_signals or "VIX_BACKWARDATION" in cr_signals:
        reasons.append(f"vix_riskoff(vix={cr.get('vix')})")
    if results.get("kpler_blog"):
        reasons.append(f"kpler_blog={len(results['kpler_blog'])}")
    return (len(reasons) > 0, reasons)


def _apply_blindspot_floor(raw_risk: int, all_events: list, results: dict,
                           gold_spike_pct: Optional[float]) -> int:
    """Fail-safe: when there are NO scored events but independent corroborators
    show macro tension, floor the risk score so the system is not blind-but-bullish.
    A non-empty event set is trusted as-is (no double counting, never lowered)."""
    if all_events:
        return raw_risk
    is_tense, reasons = _detect_blindspot_tension(results, gold_spike_pct)
    if is_tense:
        floored = max(raw_risk, MACRO_RISK_BLIND_FLOOR)
        logger.warning(
            "SIGNAL_SOURCE_STALE: macro event sources empty but tension corroborated "
            f"({', '.join(reasons)}) — flooring macro_risk {raw_risk}->{floored}"
        )
        return floored
    return raw_risk


# ─────────────────────────────────────────────
# Risk Score Helper (shared by run_scan and get_signal_block)
# ─────────────────────────────────────────────
def _compute_risk_score(events: list) -> int:
    """
    Compute the aggregated macro risk score (0-100) from a list of events.

    Accepts either MacroEvent objects (`.score` attribute access) or plain dicts
    (`"score"` key access) so it can be called from both `MacroSentinel.run_scan()`
    (which works with MacroEvent instances) and `get_signal_block()` (which
    serialises events as plain dicts before scoring).

    Scoring: top event carries full weight; each subsequent event decays by 0.8
    (same weighted formula as the original inline logic in run_scan).
    """
    if not events:
        return 0
    scores = sorted(
        [e["score"] if isinstance(e, dict) else e.score for e in events],
        reverse=True,
    )
    weighted = sum(s * (0.8 ** i) for i, s in enumerate(scores))
    return min(int(weighted * 10), 100)


# ─────────────────────────────────────────────
# Signal Block Assembler
# ─────────────────────────────────────────────
def get_signal_block(symbols: list) -> dict:
    """
    Assemble full signal block for trade_decider.py reasoning cycle.
    Runs all fetchers in parallel using ThreadPoolExecutor.
    Individual fetchers time out at 15 s; missing sources return empty defaults.
    """
    _reddit = RedditMonitor()

    def _run_gdelt():
        try:
            return GDELTMonitor.detect_regional_crisis()
        except Exception as e:
            logger.warning(f"Signal block - GDELT: {e}")
            return []

    def _run_firms():
        # C-P-066: caching now lives inside FIRMSMonitor.detect_anomalies()
        # (data/firms_events_cache.json, 3600s TTL) so run_scan() shares it too.
        try:
            return FIRMSMonitor.detect_anomalies()
        except Exception as e:
            logger.warning(f"Signal block - FIRMS: {e}")
            return []

    def _run_reddit():
        # C-P-070: 300s TTL — 14 subreddit round-trips take ~14s each cycle
        _REDDIT_CACHE = "data/reddit_events_cache.json"
        _c = _load_cache(_REDDIT_CACHE, 300)
        if _c is not None:
            try:
                return [MacroEvent(**e) for e in _c]
            except Exception:
                pass
        try:
            events = _reddit.scan_for_events()
            _save_cache(_REDDIT_CACHE, [
                {"source": e.source, "description": e.description, "score": e.score,
                 "region": e.region, "sectors": e.sectors, "opportunity": e.opportunity,
                 "raw_data": {}}
                for e in events
            ])
            return events
        except Exception as e:
            logger.warning(f"Signal block - Reddit: {e}")
            return []

    def _run_edgar():
        # Kaizen 2026-06-05: 3600s TTL — Form 4 cluster filings don't change
        # intraday; the uncached serial loop forced ~2.5s latency every cycle.
        # Cache key includes the scanned symbol set so a watchlist change busts it.
        _EDGAR_CACHE = "data/edgar_events_cache.json"
        _scanned = symbols[:5]
        _c = _load_cache(_EDGAR_CACHE, 3600)
        if _c is not None and _c.get("symbols") == _scanned:
            try:
                return [MacroEvent(**e) for e in _c.get("events", [])]
            except Exception:
                pass
        events = []
        try:
            for sym in _scanned:
                ev = EDGARMonitor.detect_cluster_selling(sym)
                if ev:
                    events.append(ev)
                time.sleep(0.5)
            _save_cache(_EDGAR_CACHE, {
                "symbols": _scanned,
                "events": [
                    {"source": e.source, "description": e.description, "score": e.score,
                     "region": e.region, "sectors": e.sectors, "opportunity": e.opportunity,
                     "raw_data": e.raw_data}
                    for e in events
                ],
            })
        except Exception as e:
            logger.warning(f"Signal block - EDGAR: {e}")
        return events

    def _run_gps_jamming():
        try:
            return fetch_gps_jamming()
        except Exception as e:
            logger.warning(f"Signal block - GPS jamming: {e}")
            return []

    # ACLED disabled — requires paid license
    def _run_acled():
        return []

    def _run_eia():
        try:
            return fetch_eia_energy()
        except Exception as e:
            logger.warning(f"Signal block - EIA: {e}")
            return {}

    def _run_fred():
        try:
            return fetch_fred_indicators()
        except Exception as e:
            logger.warning(f"Signal block - FRED: {e}")
            return {}

    def _run_cloudflare():
        try:
            return fetch_cloudflare_outages()
        except Exception as e:
            logger.warning(f"Signal block - Cloudflare: {e}")
            return []

    def _run_reddit_trading():
        try:
            return fetch_reddit_trading_sentiment()
        except Exception as e:
            logger.warning(f"Signal block - Reddit trading: {e}")
            return {}

    def _run_reddit_conflict():
        try:
            return fetch_reddit_conflict_signals()
        except Exception as e:
            logger.warning(f"Signal block - Reddit conflict: {e}")
            return []

    def _run_google_trends():
        try:
            return fetch_google_trends()
        except Exception as e:
            logger.warning(f"Signal block - Google Trends: {e}")
            return []

    def _run_fragrance_trend():
        try:
            return fetch_fragrance_trend()
        except Exception as e:
            logger.warning(f"Signal block - Fragrance trend: {e}")
            return dict(_FRAGRANCE_NEUTRAL_RESULT)

    def _run_reddit_signals():
        try:
            import reddit_signals
            return reddit_signals.get_reddit_sentiment_block(symbols)
        except Exception as e:
            logger.warning(f"Signal block - Reddit signals: {e}")
            return {"trend": {}, "top_symbol_scans": {}, "subreddits_covered": []}

    def _run_short_interest():
        try:
            return fetch_short_interest(symbols)
        except Exception as e:
            logger.warning(f"Signal block - Short interest: {e}")
            return {"symbols": {}, "flagged": []}

    def _run_analyst_ratings():
        try:
            return fetch_analyst_ratings(symbols)
        except Exception as e:
            logger.warning(f"Signal block - Analyst ratings: {e}")
            return {"symbols": {}, "flagged": []}

    def _run_credit_regime():
        try:
            return fetch_credit_regime()
        except Exception as e:
            logger.warning(f"Signal block - Credit regime: {e}")
            return {"regime": "NEUTRAL", "signals": []}

    def _run_iv_rank():
        try:
            return fetch_iv_rank(symbols)
        except Exception as e:
            logger.warning(f"Signal block - IV rank: {e}")
            return {"symbols": {}, "flagged": []}

    def _run_fed_comms():
        try:
            return fetch_fed_communications()
        except Exception as e:
            logger.warning(f"Signal block - Fed comms: {e}")
            return {"net_tone": "NEUTRAL", "signals": [], "recent_items": []}

    def _run_polymarket():
        try:
            from data_sources.polymarket_fetcher import get_macro_signals
            return get_macro_signals()
        except Exception as e:
            logger.warning(f"Signal block - Polymarket: {e}")
            return {}

    # Truth Social — real-time @realDonaldTrump posts categorized into macro
    # signals (a single post has moved DAL +5.3%, tariffs, oil). Mastodon API
    # with RSS/scrape fallback; Cloudflare may 403 datacenter IPs, in which case
    # the fetcher returns [] gracefully (logs signal_health "error"). Each call
    # returns only NEW posts (deduped on disk). Never raises.
    def _run_truth_social():
        try:
            from signal_sources.truth_social import fetch_truth_social_signals
            return fetch_truth_social_signals()
        except Exception as e:
            logger.warning(f"Signal block - Truth Social: {e}")
            return []

    # Kpler blog — editorial commodity-flow signals (interim until Kpler API).
    # Scrapes https://www.kpler.com/resources/blog for hormuz/crude/tanker/lng
    # posts; 6-hour cache, never raises. Returns [] until listing page accessible.
    def _run_kpler_blog():
        try:
            from data_sources.kpler_blog_signal import fetch_kpler_blog_signals
            return fetch_kpler_blog_signals()
        except Exception as e:
            logger.warning(f"Signal block - Kpler blog: {e}")
            return []

    # CrowdIntel Terminal — smart-money positioning ON TOP of Polymarket's raw
    # probabilities. STANDBY: returns empty defaults until CROWDINTEL_API_KEY is
    # set (the fetcher self-gates), so this is a no-op no-cost call until then.
    def _run_crowdintel():
        try:
            from data_sources import crowdintel_fetcher as ci
            return {
                "insider_signals":  ci.get_insider_signals(),
                "market_movers":    ci.get_market_movers(),
                "top_edge_wallets": ci.screen_top_edge_wallets(),
            }
        except Exception as e:
            logger.warning(f"Signal block - CrowdIntel: {e}")
            return {"insider_signals": [], "market_movers": {}, "top_edge_wallets": []}

    fetchers = {
        "gdelt":                  _run_gdelt,
        "firms":                  _run_firms,
        "reddit":                 _run_reddit,
        "edgar":                  _run_edgar,
        "adsb":                   fetch_adsb_anomalies,
        "adsb_surge":             fetch_military_departure_surges,
        "ais":                    fetch_ais_anomalies,
        "satellite":              fetch_satellite_positioning,
        "infrastructure":         fetch_conflict_infrastructure,
        "news":                   fetch_news_sentiment,
        "gps_jamming":            _run_gps_jamming,
        "acled_conflicts":        _run_acled,
        "eia_energy":             _run_eia,
        "fred_indicators":        _run_fred,
        "cloudflare_outages":     _run_cloudflare,
        "reddit_trading":         _run_reddit_trading,
        "reddit_conflict":        _run_reddit_conflict,
        "options_flow":           lambda: fetch_unusual_options_flow(symbols),
        "earnings_calendar":      lambda: fetch_earnings_calendar(symbols),
        "google_trends":          _run_google_trends,
        "fragrance_trend":        _run_fragrance_trend,
        "reddit_signals":         _run_reddit_signals,
        "short_interest":         _run_short_interest,
        "analyst_ratings":        _run_analyst_ratings,
        "credit_regime":          _run_credit_regime,
        "iv_rank":                _run_iv_rank,
        "fed_communications":     _run_fed_comms,
        "prediction_markets":     _run_polymarket,
        "crowdintel":             _run_crowdintel,
        "kpler_blog":             _run_kpler_blog,
        "truth_social":           _run_truth_social,
    }
    _empty_defaults = {
        "satellite": {}, "infrastructure": {}, "news": {},
        "eia_energy": {}, "fred_indicators": {},
        "reddit_trading": {},
        "options_flow":      {"unusual_activity": [], "put_call_ratios": {}, "high_skew_tickers": []},
        "earnings_calendar": {"earnings_in_3_days": [], "earnings_schedule": {}},
        "google_trends":     [],
        "fragrance_trend":   dict(_FRAGRANCE_NEUTRAL_RESULT),
        "reddit_signals":    {"trend": {}, "top_symbol_scans": {}, "subreddits_covered": []},
        "short_interest":    {"symbols": {}, "flagged": []},
        "analyst_ratings":   {"symbols": {}, "flagged": []},
        "credit_regime":     {"regime": "NEUTRAL", "signals": []},
        "iv_rank":           {"symbols": {}, "flagged": []},
        "fed_communications": {"net_tone": "NEUTRAL", "signals": [], "recent_items": []},
        "prediction_markets": {},
        "crowdintel": {"insider_signals": [], "market_movers": {}, "top_edge_wallets": []},
        "kpler_blog": [],
        "truth_social": [],
    }

    results: dict = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(fetchers)) as executor:
        future_map = {executor.submit(fn): key for key, fn in fetchers.items()}
        done, _ = concurrent.futures.wait(future_map.keys(), timeout=90)
        for future in future_map:
            key = future_map[future]
            if future in done:
                try:
                    results[key] = future.result()
                except Exception as e:
                    logger.warning(f"Signal block - {key} result error: {e}")
                    results[key] = _empty_defaults.get(key, [])
            else:
                logger.warning(f"Signal block - {key} timed out")
                results[key] = _empty_defaults.get(key, [])

    all_events = []
    for src in ("gdelt", "firms", "reddit", "edgar"):
        for ev in results.get(src, []):
            all_events.append({
                "source":      ev.source,
                "description": ev.description,
                "score":       ev.score,
                "region":      ev.region,
                "sectors":     ev.sectors,
                "opportunity": ev.opportunity,
            })

    # MAC-E009: compute risk_score here so futures_layer (and any other caller
    # of get_signal_block) receives the correct macro overlay instead of zero.
    risk_score = _compute_risk_score(all_events)
    # N-034: fail-safe floor when the event sources are blind (empty) but an
    # independent corroborator (gold spike / VIX risk-off / Kpler) shows tension.
    # The gold fetch is only triggered on the empty-events path (the dangerous one).
    if not all_events:
        risk_score = _apply_blindspot_floor(
            risk_score, all_events, results, _gold_spike_pct()
        )

    rt  = results.get("reddit_trading", {})
    rc  = results.get("reddit_conflict", [])
    ofl = results.get("options_flow", {})
    eca = results.get("earnings_calendar", {})
    frg = results.get("fragrance_trend", dict(_FRAGRANCE_NEUTRAL_RESULT))
    si  = results.get("short_interest", {})
    ar  = results.get("analyst_ratings", {})
    cr  = results.get("credit_regime", {})
    ivr = results.get("iv_rank", {})
    fed = results.get("fed_communications", {})
    pm  = results.get("prediction_markets", {})
    ci  = results.get("crowdintel", {}) or {}
    kb  = results.get("kpler_blog", []) or []
    ts_signals = results.get("truth_social", []) or []
    logger.info(
        f"Signal block assembled: {len(all_events)} macro events, "
        f"{len(results.get('adsb', []))} ADS-B, "
        f"{len(results.get('ais', []))} AIS vessels, "
        f"{len(results.get('gps_jamming', []))} GPS jamming zones, "
        f"{len(results.get('cloudflare_outages', []))} Cloudflare anomalies, "
        f"{len(rt.get('top_tickers', {}))} Reddit tickers, "
        f"{len(rc)} Reddit conflict flags, "
        f"{len(ofl.get('unusual_activity', []))} unusual options contracts, "
        f"{len(eca.get('earnings_in_3_days', []))} earnings blackout tickers, "
        f"{len(results.get('google_trends', []))} Google Trends spikes, "
        f"fragrance={frg.get('signal', 'NEUTRAL')}, "
        f"reddit_sentiment_posts={len((results.get('reddit_signals') or {}).get('trend', {}).get('posts', []))}, "
        f"{len(si.get('flagged', []))} short-interest flags, "
        f"{len(ar.get('flagged', []))} analyst-revision flags, "
        f"credit_regime={cr.get('regime', 'NEUTRAL')}, "
        f"{len(ivr.get('flagged', []))} IV-rank flags, "
        f"fed_tone={fed.get('net_tone', 'NEUTRAL')}, "
        f"{len(pm)} prediction-market signals, "
        f"{len(kb)} Kpler blog signals, "
        f"{len(ts_signals)} Truth Social signals, "
        f"{len(ci.get('insider_signals', []))} CrowdIntel insider signals "
        f"({'active' if ci.get('insider_signals') or ci.get('market_movers') or ci.get('top_edge_wallets') else 'standby'})"
    )
    signal_block = {
        "timestamp":                datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z",
        "risk_score":               risk_score,
        "symbols":                  symbols,
        "geopolitical_events":      all_events,
        "aviation_anomalies":       results.get("adsb", []),
        "military_base_surges":     results.get("adsb_surge", []),
        "maritime_anomalies":       results.get("ais", []),
        "satellite_intelligence":   results.get("satellite", {}),
        "infrastructure_alerts":    results.get("infrastructure", {}),
        "news_sentiment":           results.get("news", {}),
        "gps_jamming_zones":        results.get("gps_jamming", []),
        "acled_conflicts":          results.get("acled_conflicts", []),
        "eia_energy":               results.get("eia_energy", {}),
        "fred_indicators":          results.get("fred_indicators", {}),
        "cloudflare_outages":       results.get("cloudflare_outages", []),
        "reddit_trading_sentiment": rt,
        "reddit_conflict_signals":  rc,
        "unusual_options_flow":     ofl,
        "earnings_calendar":        eca,
        "google_trends":            results.get("google_trends", []),
        "fragrance_trend":          frg,
        "reddit_sentiment":         results.get("reddit_signals", {"trend": {}, "top_symbol_scans": {}, "subreddits_covered": []}),
        "short_interest":           si,
        "analyst_ratings":          ar,
        "credit_regime":            cr,
        "iv_rank":                  ivr,
        "fed_communications":       fed,
        "prediction_markets":       pm,
        "crowdintel_insider_signals":   ci.get("insider_signals", []),
        "crowdintel_market_movers":     ci.get("market_movers", {}),
        "crowdintel_top_edge_wallets":  ci.get("top_edge_wallets", []),
        "kpler_blog_signals":           kb,
        "truth_social_signals":         ts_signals,
    }

    # Shared signal cache -- macro_sentinel is the single fetcher; all other
    # agents (swing, hold, moonshot, wheel) read from this file instead of
    # re-fetching upstream APIs. Cache lifetime is whatever cadence the
    # macro agent runs at (currently ~5 min during market hours).
    _write_signal_cache(signal_block)

    return signal_block
