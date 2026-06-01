"""
hype_detector.py — Narrative / meme inflation detector for swing entries.

assess_hype_risk(symbol, signal_score, reddit_result=None) returns a dict
classifying a symbol's hype risk and, when elevated, the suggested protective
put strike. Triggers: WSB mention spikes, valuation extremes (P/E, P/S),
watchlist narrative flags, and high-score-at-52w-high momentum.

Caching: per-symbol JSON in data/, 6-hour TTL. Network / yfinance failures
degrade gracefully (confidence='low', valuation checks skipped) — this module
must never raise.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(REPO_ROOT, "data")
WATCHLIST_PATH = os.path.join(REPO_ROOT, "watchlist.json")
CACHE_TTL_SECONDS = 6 * 60 * 60

RISK_LEVELS = ("none", "elevated", "high", "meme")
HEDGE_REQUIRED_LEVELS = {"high", "meme"}


def _cache_path(symbol: str) -> str:
    safe = "".join(c for c in symbol.upper() if c.isalnum() or c in "._-")
    return os.path.join(DATA_DIR, f"hype_cache_{safe}.json")


def _cache_get(symbol: str) -> Optional[Dict[str, Any]]:
    path = _cache_path(symbol)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            blob = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    ts = blob.get("timestamp")
    if not ts:
        return None
    try:
        cached_at = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if datetime.now(timezone.utc) - cached_at > timedelta(seconds=CACHE_TTL_SECONDS):
        return None
    blob["cached"] = True
    return blob


def _cache_set(symbol: str, payload: Dict[str, Any]) -> None:
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(_cache_path(symbol), "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
    except OSError as e:
        logger.debug(f"hype cache write failed for {symbol}: {e}")


def _load_watchlist_narrative(symbol: str) -> Optional[str]:
    """Return the narrative_risk string for `symbol`, or None.

    Tolerates both shapes:
      {"symbols": ["AAPL", "MSFT"]}                          # live format
      {"symbols": {"FAKE": {"narrative_risk": "meme"}}}      # test format
    """
    if not os.path.exists(WATCHLIST_PATH):
        return None
    try:
        with open(WATCHLIST_PATH, "r", encoding="utf-8") as f:
            wl = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    symbols = wl.get("symbols")
    if isinstance(symbols, dict):
        entry = symbols.get(symbol) or symbols.get(symbol.upper())
        if isinstance(entry, dict):
            risk = entry.get("narrative_risk")
            if isinstance(risk, str):
                return risk.lower()
    return None


def _yf_fundamentals(symbol: str) -> Dict[str, Any]:
    """Return a dict with pe, ps, market_cap, total_revenue, near_52w_high (bool).

    On any failure, returns {} — caller must treat empty as "unknown" and drop
    confidence accordingly. Never raises.
    """
    try:
        import yfinance as yf
    except ImportError:
        logger.debug("yfinance not installed; skipping valuation checks")
        return {}

    out: Dict[str, Any] = {}
    try:
        tk = yf.Ticker(symbol)
        info = {}
        try:
            info = tk.info or {}
        except Exception as e:
            logger.debug(f"yfinance .info failed for {symbol}: {e}")
            info = {}

        pe = info.get("trailingPE")
        market_cap = info.get("marketCap")
        total_revenue = info.get("totalRevenue")
        if pe is not None:
            out["pe"] = float(pe)
        if market_cap is not None:
            out["market_cap"] = float(market_cap)
        if total_revenue is not None and float(total_revenue) > 0:
            out["total_revenue"] = float(total_revenue)
            out["ps"] = float(market_cap) / float(total_revenue) if market_cap else None

        # 52-week-high proxy via fast_info or info fields.
        high_52w = info.get("fiftyTwoWeekHigh")
        last_price = info.get("currentPrice") or info.get("regularMarketPrice")
        if high_52w and last_price and float(high_52w) > 0:
            out["high_52w"] = float(high_52w)
            out["last_price"] = float(last_price)
            out["near_52w_high"] = float(last_price) / float(high_52w) > 0.95
    except Exception as e:
        logger.debug(f"yfinance lookup failed for {symbol}: {e}")
        return {}
    return out


def _strike_levels(market_cap: Optional[float], total_revenue: Optional[float]) -> Dict[str, float]:
    if market_cap and total_revenue and total_revenue > 0:
        ps = market_cap / total_revenue
        if ps > 0:
            fundamental_floor_pct = (1.0 / ps) * 5.0
        else:
            fundamental_floor_pct = 0.30
        fundamental_floor_pct = max(0.10, min(0.60, fundamental_floor_pct))
    else:
        fundamental_floor_pct = 0.30
    recommended_put_strike_pct = max(fundamental_floor_pct - 0.10, 0.30)
    return {
        "fundamental_floor_pct": round(fundamental_floor_pct, 4),
        "recommended_put_strike_pct": round(recommended_put_strike_pct, 4),
    }


def assess_hype_risk(
    symbol: str,
    signal_score: float,
    reddit_result: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Classify a symbol's hype/narrative risk and recommend hedge parameters.

    See module docstring for trigger rules and return-shape.
    """
    symbol = (symbol or "").upper()
    cached = _cache_get(symbol)
    if cached is not None:
        return cached

    reasons: List[str] = []
    # Weighted trigger units, not raw count: a coordinator "meme" watchlist
    # flag or a WSB extreme spike is severe enough on its own to require a
    # hedge, while a single valuation extreme alone is only "elevated".
    trigger_units = 0
    confidence = "high"

    # Trigger 1 — WSB / reddit mention spike (strong signal: +2 units)
    if isinstance(reddit_result, dict):
        wmc = reddit_result.get("weighted_mention_count")
        m24 = reddit_result.get("mention_24h")
        try:
            if wmc is not None and float(wmc) > 10:
                trigger_units += 2
                reasons.append(f"weighted_mention_count={float(wmc):.1f} > 10")
            elif m24 is not None and float(m24) > 5:
                trigger_units += 2
                reasons.append(f"mention_24h={float(m24):.1f} > 5")
        except (TypeError, ValueError):
            pass

    # Trigger 2 — valuation (yfinance), +1 unit each (weak individually)
    fundamentals = _yf_fundamentals(symbol)
    if not fundamentals:
        confidence = "low"
    else:
        pe = fundamentals.get("pe")
        ps = fundamentals.get("ps")
        if pe is not None and pe > 100:
            trigger_units += 1
            reasons.append(f"trailingPE={pe:.1f} > 100")
        if ps is not None and ps > 20:
            trigger_units += 1
            reasons.append(f"P/S={ps:.1f} > 20")

    # Trigger 3 — watchlist narrative flag: "meme" is definitive (+3),
    # "high" is severe (+2). Coordinator-assigned labels are high-confidence.
    narrative = _load_watchlist_narrative(symbol)
    if narrative == "meme":
        trigger_units += 3
        reasons.append("watchlist.narrative_risk=meme")
    elif narrative == "high":
        trigger_units += 2
        reasons.append("watchlist.narrative_risk=high")

    # Trigger 4 — high score AND near 52-week high (momentum chase)
    try:
        if (
            signal_score is not None
            and float(signal_score) >= 8.5
            and fundamentals.get("near_52w_high") is True
        ):
            trigger_units += 1
            reasons.append("signal>=8.5 and price within 5% of 52w high")
    except (TypeError, ValueError):
        pass

    # Map trigger units → risk label
    if trigger_units <= 0:
        hype_risk = "none"
    elif trigger_units == 1:
        hype_risk = "elevated"
    elif trigger_units == 2:
        hype_risk = "high"
    else:
        hype_risk = "meme"
    hedge_required = hype_risk in HEDGE_REQUIRED_LEVELS

    strikes = _strike_levels(
        fundamentals.get("market_cap"),
        fundamentals.get("total_revenue"),
    )

    if confidence == "high" and len(reasons) == 0:
        confidence = "medium"

    result: Dict[str, Any] = {
        "symbol": symbol,
        "hype_risk": hype_risk,
        "hedge_required": hedge_required,
        "reasons": reasons,
        "fundamental_floor_pct": strikes["fundamental_floor_pct"],
        "recommended_put_strike_pct": strikes["recommended_put_strike_pct"],
        "confidence": confidence,
        "cached": False,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    _cache_set(symbol, result)
    return result


__all__ = ["assess_hype_risk"]
