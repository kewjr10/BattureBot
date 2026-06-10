"""
polymarket_fetcher.py — Polymarket Gamma API prediction-market signals
======================================================================
Pulls crowd-sourced probabilities for macro events that move equities
(Fed rate path, US recession, geopolitical escalation/de-escalation,
trade policy) and exposes them as a clean {signal_name: prob} dict for
macro_sentinel.get_signal_block().

Why prediction markets: they aggregate real-money positioning into a
forward-looking, continuously-updated probability — a useful complement
to GDELT tone, news velocity, and Fed-communications NLP already in the
sentinel. A spike in P(recession) or P(Iran escalation) is a regime
flag for Claude's scoring context.

No auth required for public markets. Free, public Gamma API.

Design notes
------------
- Markets are time-bound (e.g. "June 2026 FOMC") and their slugs/IDs
  expire. We therefore DO NOT hardcode IDs. Instead each signal is a
  keyword query resolved live against active markets via the Gamma
  `/public-search` endpoint, which returns events with nested markets
  (question + outcomes + outcomePrices). We pick the highest-volume
  market whose question matches the signal's keyword set and read the
  "Yes" leg probability.
- Results cached 5 min on disk (data/polymarket_cache.json) so repeated
  signal-block assembly across agents doesn't hammer the API.
"""

import os
import json
import time
import logging
from typing import Dict, List, Optional

import requests

logger = logging.getLogger(__name__)

GAMMA_BASE = "https://gamma-api.polymarket.com"
_SEARCH_URL = f"{GAMMA_BASE}/public-search"

# 5-minute cache, mirroring the adsb/gps fetchers in macro_sentinel.
_CACHE_TTL = 300
_CACHE_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data",
    "polymarket_cache.json",
)

_HEADERS = {"User-Agent": "BattureBot/1.0 (macro prediction-market fetcher)"}


# ─────────────────────────────────────────────
# Signal definitions
# ─────────────────────────────────────────────
# Each signal resolves the "Yes" probability of the highest-volume active
# market whose question (lowercased) contains EVERY substring in `match`.
# `query` is the text sent to /public-search to locate candidate markets.
#
# Probabilities are read live, so these survive market roll-over: when the
# "June 2026" FOMC market closes and a "July 2026" one opens, the same
# keyword set resolves to the new market automatically.
SIGNALS: List[Dict] = [
    # ── Fed rate path (the FOMC event splits into 5 sub-markets) ──
    {"name": "polymarket_fed_no_change_prob",
     "query": "Fed interest rates decision", "match": ["fed", "no change"]},
    {"name": "polymarket_fed_cut_25bps_prob",
     "query": "Fed interest rates decision", "match": ["fed", "decrease", "25 bps"]},
    {"name": "polymarket_fed_cut_50bps_prob",
     "query": "Fed interest rates decision", "match": ["fed", "decrease", "50"]},
    {"name": "polymarket_fed_hike_25bps_prob",
     "query": "Fed interest rates decision", "match": ["fed", "increase", "25 bps"]},

    # ── US macro ──
    {"name": "polymarket_us_recession_2026_prob",
     "query": "US recession 2026", "match": ["recession"]},
    {"name": "polymarket_negative_gdp_2026_prob",
     "query": "negative GDP growth 2026", "match": ["negative", "gdp"]},

    # ── Trade policy ──
    {"name": "polymarket_us_china_tariff_deal_prob",
     "query": "US China tariff agreement", "match": ["china", "tariff", "agreement"]},

    # ── Geopolitics (Middle East / Russia) ──
    {"name": "polymarket_us_invade_iran_prob",
     "query": "US invade Iran", "match": ["invade", "iran"]},
    {"name": "polymarket_us_iran_nuclear_deal_prob",
     "query": "US Iran nuclear deal", "match": ["iran", "nuclear", "deal"]},
    {"name": "polymarket_us_iran_peace_deal_prob",
     "query": "US Iran permanent peace deal 2026", "match": ["iran", "peace deal"]},
    {"name": "polymarket_iran_regime_fall_prob",
     "query": "Iranian regime fall", "match": ["regime", "fall"]},
    {"name": "polymarket_nato_russia_clash_prob",
     "query": "NATO Russia military clash", "match": ["nato", "russia", "clash"]},
]


# ─────────────────────────────────────────────
# Disk cache helpers (self-contained)
# ─────────────────────────────────────────────
def _load_cache() -> Optional[dict]:
    try:
        if os.path.exists(_CACHE_PATH) and time.time() - os.path.getmtime(_CACHE_PATH) < _CACHE_TTL:
            with open(_CACHE_PATH) as f:
                return json.load(f)
    except Exception:
        pass
    return None


def _save_cache(data: dict) -> None:
    try:
        os.makedirs(os.path.dirname(_CACHE_PATH), exist_ok=True)
        with open(_CACHE_PATH, "w") as f:
            json.dump(data, f)
    except Exception as e:
        logger.debug(f"Polymarket cache write failed: {e}")


# ─────────────────────────────────────────────
# Market fetch / parse
# ─────────────────────────────────────────────
def _search_markets(query: str, limit: int = 10) -> List[dict]:
    """
    Query Gamma /public-search and flatten the nested event->markets
    structure into a list of active, binary (Yes/No) market dicts.
    """
    try:
        resp = requests.get(
            _SEARCH_URL,
            params={"q": query, "limit_per_type": limit, "events_status": "active"},
            headers=_HEADERS,
            timeout=15,
        )
        if resp.status_code != 200:
            logger.warning(f"Polymarket search '{query}' -> HTTP {resp.status_code}")
            return []
        events = resp.json().get("events", [])
    except Exception as e:
        logger.warning(f"Polymarket search '{query}' failed: {e}")
        return []

    markets: List[dict] = []
    for ev in events:
        for m in ev.get("markets", []):
            if m.get("active") and not m.get("closed"):
                markets.append(m)
    return markets


def _parse_yes_prob(market: dict) -> Optional[float]:
    """Extract the 'Yes' leg probability (0.0-1.0) from a binary market."""
    try:
        outcomes = market.get("outcomes")
        prices = market.get("outcomePrices")
        if isinstance(outcomes, str):
            outcomes = json.loads(outcomes)
        if isinstance(prices, str):
            prices = json.loads(prices)
        if not outcomes or not prices or len(outcomes) != len(prices):
            return None
        for label, px in zip(outcomes, prices):
            if str(label).strip().lower() == "yes":
                return round(float(px), 4)
    except Exception:
        return None
    return None


def _market_volume(market: dict) -> float:
    try:
        return float(market.get("volumeNum") or market.get("volume") or 0)
    except (TypeError, ValueError):
        return 0.0


def _resolve_signal(signal: Dict, pool: List[dict]) -> Optional[Dict]:
    """
    From a pool of candidate markets, find the highest-volume one whose
    question contains every keyword in signal['match'] and return a small
    metadata dict, or None if nothing matches.
    """
    needles = [k.lower() for k in signal["match"]]
    matches = []
    for m in pool:
        q = (m.get("question") or "").lower()
        if all(n in q for n in needles):
            prob = _parse_yes_prob(m)
            if prob is not None:
                matches.append((_market_volume(m), prob, m))
    if not matches:
        return None
    matches.sort(key=lambda t: t[0], reverse=True)
    vol, prob, m = matches[0]
    return {
        "name": signal["name"],
        "prob": prob,
        "question": m.get("question", ""),
        "slug": m.get("slug", ""),
        "volume": round(vol),
        "end_date": m.get("endDate"),
    }


# ─────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────
def get_macro_signals(force_refresh: bool = False) -> Dict[str, float]:
    """
    Return a clean {signal_name: probability(0.0-1.0)} dict for the top
    macro prediction markets. Cached 5 min on disk.

    Only signals whose markets were found are included — callers should
    treat absence as "no signal" rather than assume a default.
    """
    if not force_refresh:
        cached = _load_cache()
        if cached is not None:
            return cached.get("signals", {})

    detail = get_macro_signals_detailed()
    signals = {d["name"]: d["prob"] for d in detail}
    _save_cache({"ts": time.time(), "signals": signals, "detail": detail})
    return signals


def get_macro_signals_detailed() -> List[Dict]:
    """
    Like get_macro_signals() but returns the full per-signal metadata
    (matched question, slug, volume, end date). Not cached — used by
    get_macro_signals() which does the caching. Useful for debugging /
    reporting which exact market backed each probability.
    """
    # One search per unique query, union the candidate pools, then match
    # every signal against the union. Minimises API calls (shared queries
    # like the Fed event resolve once for all four Fed sub-signals).
    pool_by_id: Dict[str, dict] = {}
    for query in sorted({s["query"] for s in SIGNALS}):
        for m in _search_markets(query):
            mid = str(m.get("id"))
            if mid and mid not in pool_by_id:
                pool_by_id[mid] = m
    pool = list(pool_by_id.values())

    detail: List[Dict] = []
    for sig in SIGNALS:
        resolved = _resolve_signal(sig, pool)
        if resolved is not None:
            detail.append(resolved)
        else:
            logger.debug(f"Polymarket: no active market matched '{sig['name']}'")
    logger.info(f"Polymarket: resolved {len(detail)}/{len(SIGNALS)} macro signals "
                f"from {len(pool)} candidate markets")

    # Signal health: mark ok if we got at least one market from the API,
    # error if the pool was empty (all _search_markets calls failed).
    try:
        import sys as _sys
        _sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        import signal_health as _sh
        if pool:
            _sh.update_signal_health("polymarket", "ok")
        else:
            _sh.update_signal_health("polymarket", "error", "no markets returned from Gamma API")
    except Exception:
        pass

    return detail


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    import pprint
    print("=== get_macro_signals() ===")
    pprint.pprint(get_macro_signals(force_refresh=True))
    print("\n=== detailed ===")
    for d in get_macro_signals_detailed():
        print(f"{d['prob']:.3f}  {d['name']:<40} <- {d['question']!r} (vol={d['volume']:,})")
