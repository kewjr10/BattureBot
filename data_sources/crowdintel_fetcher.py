"""
crowdintel_fetcher.py — CrowdIntel Terminal smart-money positioning signals
===========================================================================
STANDBY SCAFFOLD. This module is wired into macro_sentinel.get_signal_block()
but stays dormant until a CrowdIntel API key is present in the environment.

What it adds: the *who* on top of the *what*. polymarket_fetcher.py already
gives us raw crowd probabilities (P(recession), P(Fed cut), P(Iran clash)…).
CrowdIntel layers smart-money *positioning* on top of those same markets —
which high-edge wallets are leaning which way, and how recently. A 0.32
recession probability reads very differently when the top-decile (by realised
edge) wallets just stepped in on the "Yes" leg.

Three alpha tools (of CrowdIntel's 12) are surfaced here:
  - scan_insider_signals   -> get_insider_signals()
  - get_market_movers      -> get_market_movers()
  - screen_wallets_by_edge -> screen_top_edge_wallets()

Activation
----------
Set CROWDINTEL_API_KEY in the environment (or config.py — see that file's
CrowdIntel slot). With no key, every public function returns an empty/None
default and logs a single debug line; nothing here ever raises into the
signal block. Subscribe at https://crowdintel.xyz/pricing/terminal ($99/mo).

Transport
---------
CrowdIntel ships as an MCP server (`npx -y @crowdintel/mcp`) for interactive
Claude use — see mcp_config_template.json. The automated macro pipeline runs
as plain Python inside a ThreadPoolExecutor and cannot synchronously invoke
Claude's MCP tools, so this fetcher talks to CrowdIntel's REST API directly
with the same key. The base URL and exact response shapes below are the
documented defaults and MUST be re-verified against the live API docs on the
day we subscribe — they are exercised for the first time only once a key is
set, so the parsing here is defensive and best-effort.

Design notes
------------
- 15-minute disk cache (data/crowdintel_cache.json). Longer than Polymarket's
  5 min because CrowdIntel is a paid, rate-limited, more expensive call.
- Cache key is per-endpoint+params so the three functions don't clobber each
  other.
- Mirrors polymarket_fetcher.py's self-contained-cache + graceful-degradation
  style so macro_sentinel treats both identically.
"""

import os
import json
import time
import hashlib
import logging
from typing import Dict, List, Optional

import requests

logger = logging.getLogger(__name__)

# REST base for the automated pipeline. Re-verify against live docs on subscribe.
CROWDINTEL_BASE = os.environ.get("CROWDINTEL_BASE_URL", "https://api.crowdintel.xyz/v1")

# Env var that flips this module from standby -> active.
_API_KEY_ENV = "CROWDINTEL_API_KEY"

# 15-minute cache — deliberately longer than Polymarket's 5 min (paid API).
_CACHE_TTL = 900
_CACHE_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data",
    "crowdintel_cache.json",
)

_HEADERS_BASE = {
    "User-Agent": "BattureBot/1.0 (macro smart-money fetcher)",
    "Accept": "application/json",
}

# Tracked macro markets — the keyword sets we care about for get_market_movers().
# Mirrors the themes already resolved in polymarket_fetcher.SIGNALS so the
# "who" lines up with the "what".
DEFAULT_MARKET_KEYWORDS: List[str] = [
    "recession",
    "fed",
    "tariff",
    "iran",
]


# ─────────────────────────────────────────────
# Standby gate
# ─────────────────────────────────────────────
def _api_key() -> Optional[str]:
    """Return the CrowdIntel API key, or None when in standby mode."""
    key = os.environ.get(_API_KEY_ENV, "").strip()
    return key or None


def is_active() -> bool:
    """True when a CrowdIntel key is configured (module is live, not standby)."""
    return _api_key() is not None


# ─────────────────────────────────────────────
# Disk cache helpers (self-contained, per-endpoint)
# ─────────────────────────────────────────────
def _cache_key(endpoint: str, params: dict) -> str:
    raw = endpoint + "?" + json.dumps(params, sort_keys=True, default=str)
    return hashlib.sha1(raw.encode()).hexdigest()


def _load_all_cache() -> dict:
    try:
        if os.path.exists(_CACHE_PATH):
            with open(_CACHE_PATH) as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def _cache_get(key: str):
    entry = _load_all_cache().get(key)
    if entry and (time.time() - entry.get("ts", 0)) < _CACHE_TTL:
        return entry.get("data")
    return None


def _cache_put(key: str, data) -> None:
    try:
        os.makedirs(os.path.dirname(_CACHE_PATH), exist_ok=True)
        cache = _load_all_cache()
        cache[key] = {"ts": time.time(), "data": data}
        with open(_CACHE_PATH, "w") as f:
            json.dump(cache, f)
    except Exception as e:
        logger.debug(f"CrowdIntel cache write failed: {e}")


# ─────────────────────────────────────────────
# REST call (gated on the key)
# ─────────────────────────────────────────────
def _call(endpoint: str, params: Optional[dict] = None) -> Optional[dict]:
    """
    GET {CROWDINTEL_BASE}/{endpoint} with the API key, 15-min cached.

    Returns the parsed JSON dict, or None on standby / any failure. Never
    raises — the macro pipeline must degrade silently.
    """
    params = params or {}
    key = _api_key()
    if key is None:
        logger.debug("CrowdIntel API key not configured — standby mode")
        return None

    ck = _cache_key(endpoint, params)
    cached = _cache_get(ck)
    if cached is not None:
        return cached

    try:
        resp = requests.get(
            f"{CROWDINTEL_BASE}/{endpoint.lstrip('/')}",
            params=params,
            headers={**_HEADERS_BASE, "Authorization": f"Bearer {key}"},
            timeout=15,
        )
        if resp.status_code != 200:
            logger.warning(f"CrowdIntel {endpoint} -> HTTP {resp.status_code}")
            return None
        data = resp.json()
    except Exception as e:
        logger.warning(f"CrowdIntel {endpoint} failed: {e}")
        return None

    _cache_put(ck, data)
    return data


# ─────────────────────────────────────────────
# Public API — the three alpha tools
# ─────────────────────────────────────────────
def get_insider_signals(min_edge_score: int = 70) -> List[Dict]:
    """
    Recent high-edge bets with market context (CrowdIntel `scan_insider_signals`).

    Each item is a recent position taken by a wallet whose realised edge score
    clears `min_edge_score` (0-100). Returns [] in standby mode.

    Item shape (best-effort; verify against live docs):
        {
          "wallet": "0x…",
          "edge_score": 84,
          "market": "US recession in 2026?",
          "side": "Yes",
          "size_usd": 125000,
          "entry_prob": 0.31,
          "timestamp": "2026-06-03T12:00:00Z",
        }
    """
    data = _call("signals/insider", {"min_edge_score": min_edge_score})
    if not data:
        return []
    signals = data.get("signals", data) if isinstance(data, dict) else data
    return signals if isinstance(signals, list) else []


def get_market_movers(market_keywords: Optional[List[str]] = None) -> Dict[str, Dict]:
    """
    Smart-money directional flow for our tracked macro markets
    (CrowdIntel `get_market_movers`).

    For each keyword, returns the net smart-money lean on the matching market.
    Returns {} in standby mode.

    Return shape (best-effort):
        {
          "recession": {
            "market": "US recession in 2026?",
            "net_flow_usd": 420000,
            "direction": "Yes",          # net smart-money side
            "smart_money_prob": 0.36,    # edge-weighted implied prob
            "crowd_prob": 0.31,          # raw market prob (for divergence)
            "n_wallets": 14,
          },
          ...
        }
    The smart_money_prob vs crowd_prob gap is the signal: divergence = the
    informed wallets disagree with the raw Polymarket price.
    """
    keywords = market_keywords or DEFAULT_MARKET_KEYWORDS
    out: Dict[str, Dict] = {}
    if not is_active():
        logger.debug("CrowdIntel API key not configured — standby mode")
        return out
    for kw in keywords:
        data = _call("markets/movers", {"q": kw})
        if not data:
            continue
        mover = data.get("mover", data) if isinstance(data, dict) else None
        if isinstance(mover, dict) and mover:
            out[kw] = mover
    return out


def screen_top_edge_wallets(limit: int = 20) -> List[Dict]:
    """
    Top wallets by edge score with their current open positions
    (CrowdIntel `screen_wallets_by_edge`). Returns [] in standby mode.

    Item shape (best-effort):
        {
          "wallet": "0x…",
          "edge_score": 91,
          "win_rate": 0.68,
          "realized_pnl_usd": 1840000,
          "open_positions": [
            {"market": "Fed cuts in July?", "side": "No", "size_usd": 90000},
            ...
          ],
        }
    """
    data = _call("wallets/screen", {"limit": limit, "sort": "edge_score"})
    if not data:
        return []
    wallets = data.get("wallets", data) if isinstance(data, dict) else data
    return wallets if isinstance(wallets, list) else []


if __name__ == "__main__":
    logging.basicConfig(level=logging.DEBUG)
    print(f"CrowdIntel active: {is_active()}  (standby unless CROWDINTEL_API_KEY set)")
    print("\n=== get_insider_signals(min_edge_score=70) ===")
    print(json.dumps(get_insider_signals(), indent=2))
    print("\n=== get_market_movers() ===")
    print(json.dumps(get_market_movers(), indent=2))
    print("\n=== screen_top_edge_wallets(limit=20) ===")
    print(json.dumps(screen_top_edge_wallets(), indent=2))
