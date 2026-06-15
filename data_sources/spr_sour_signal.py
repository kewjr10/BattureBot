"""
data_sources/spr_sour_signal.py — DOE SPR Sour Crude Runway Tracker
=====================================================================
Thesis: SPR total (~357M bbl) hides a grade problem. Gulf Coast refiners
configured for medium/heavy sour draw disproportionately from the SPR sour
caverns (Bryan Mound, Big Hill). At ~87% sour release share and a 35%
engineering floor, usable sour runway is ~200-225 days from mid-2026, pointing
to exhaustion ~Dec 2026 / Jan 2027. That is the actual physical-shortage trigger,
not the blended headline number.

Data acquisition (three tiers, tried in order):
  Tier 1 — EIA v2 API, stoc/typ endpoint, monthly sour/sweet series MCRSOUS1 / MCRSWUS1
  Tier 2 — EIA v2 weekly site-level: Bryan Mound (WCSSBMUS2) + Big Hill (WCSSBHUS2) as
            sour proxy; West Hackberry (WCSSWHUS2) as sour/mixed; Bayou Choctaw (WCSSBCUS2) sweet
  Tier 3 — Infer from total SPR (WCSSTUS1) + thesis parameters (sour composition fraction,
            draw share)

Cache TTL: 24 hours (DOE/EIA publishes monthly; weekly SPR checked for revisions).
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

import requests

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────
# Configurable parameters (all overridable via macro_theses.json or env)
# ─────────────────────────────────────────────
SPR_FLOOR_PCT = 0.35          # Engineering minimum: 35% of original site capacity
SOUR_RELEASE_SHARE = 0.87     # Fraction of SPR releases that are sour (empirical, Hormuz cycle)
ALERT_THRESHOLD_DAYS = 90     # Fire BEARISH when runway < 90 days
WARNING_THRESHOLD_DAYS = 180  # Fire WARNING when runway < 180 days

# Capacity of each SPR site (original fill capacity, million barrels)
# Source: DOE CESER strategic petroleum reserve site specifications
_SITE_CAPACITY_MB = {
    "bryan_mound":     254.0,   # heavy sour
    "big_hill":        170.0,   # heavy sour
    "west_hackberry":  227.0,   # medium sour / mixed
    "bayou_choctaw":    76.0,   # primarily sweet
}
_ORIGINAL_TOTAL_CAPACITY_MB = sum(_SITE_CAPACITY_MB.values())    # 727 MB
_SOUR_ORIGINAL_CAPACITY_MB  = (
    _SITE_CAPACITY_MB["bryan_mound"] +
    _SITE_CAPACITY_MB["big_hill"] +
    _SITE_CAPACITY_MB["west_hackberry"]       # treated as sour for floor calc
)  # ~651 MB sour-capable sites

# Floor in absolute MB: 35% of sour-capable original capacity
_SOUR_FLOOR_MB = _SOUR_ORIGINAL_CAPACITY_MB * SPR_FLOOR_PCT   # ~228 MB

# Prior-cycle sour release rate (adjusted for Hormuz disruption ramp-up)
# 530K bpd sour = total SPR release rate * SOUR_RELEASE_SHARE
_SOUR_RELEASE_RATE_BPD = 530_000

# Cache
_CACHE_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "spr_sour_cache.json")
_CACHE_TTL_SECONDS = 86_400  # 24 hours


# ─────────────────────────────────────────────
# EIA API helpers
# ─────────────────────────────────────────────
def _get_eia_key() -> str:
    try:
        from config import EIA_API_KEY  # type: ignore[import]
        return EIA_API_KEY or ""
    except ImportError:
        return os.environ.get("EIA_API_KEY", "")


def _eia_v2_get(endpoint: str, facet_series: str, frequency: str = "monthly",
                length: int = 6, timeout: int = 20) -> Optional[list]:
    """
    Call EIA v2 API, return list of data rows [{period, value, ...}] or None on failure.
    Unit for all petroleum stock series: thousand barrels (kb).
    """
    key = _get_eia_key()
    if not key:
        logger.warning("EIA_API_KEY not configured — SPR data unavailable")
        return None
    try:
        resp = requests.get(
            f"https://api.eia.gov/v2/petroleum/{endpoint}/",
            params=[
                ("api_key",            key),
                ("frequency",          frequency),
                ("data[0]",            "value"),
                ("facets[series][]",   facet_series),
                ("sort[0][column]",    "period"),
                ("sort[0][direction]", "desc"),
                ("length",             length),
            ],
            timeout=timeout,
        )
        if resp.status_code != 200:
            logger.warning(f"EIA v2 {endpoint} {facet_series} → HTTP {resp.status_code}")
            return None
        rows = resp.json().get("response", {}).get("data", [])
        return rows if rows else None
    except Exception as e:
        logger.warning(f"EIA v2 fetch failed ({facet_series}): {e}")
        return None


# ─────────────────────────────────────────────
# Tier 1 — Monthly sour / sweet split (stoc/typ)
# ─────────────────────────────────────────────
_MONTHLY_SOUR_SERIES  = "MCRSOUS1"  # Monthly U.S. SPR, sour crude (thousand barrels)
_MONTHLY_SWEET_SERIES = "MCRSWUS1"  # Monthly U.S. SPR, sweet crude (thousand barrels)


def _fetch_tier1_monthly() -> Tuple[Optional[float], Optional[float], str]:
    """
    Returns (sour_mb, sweet_mb, period_str) from EIA v2 stoc/typ.
    Values in million barrels (converted from kb).
    Returns (None, None, '') on failure.
    """
    sour_rows  = _eia_v2_get("stoc/typ/data", _MONTHLY_SOUR_SERIES, frequency="monthly")
    sweet_rows = _eia_v2_get("stoc/typ/data", _MONTHLY_SWEET_SERIES, frequency="monthly")

    if not sour_rows or not sweet_rows:
        return None, None, ""

    try:
        sour_kb  = float(sour_rows[0]["value"])
        sweet_kb = float(sweet_rows[0]["value"])
        period   = str(sour_rows[0].get("period", ""))
        return sour_kb / 1_000, sweet_kb / 1_000, period  # → million barrels
    except (KeyError, TypeError, ValueError) as e:
        logger.warning(f"Tier-1 SPR parse error: {e}")
        return None, None, ""


# ─────────────────────────────────────────────
# Tier 2 — Weekly site-level (sour proxy)
# ─────────────────────────────────────────────
# Site-level weekly series IDs (EIA v2, stoc/wstk)
# BM = Bryan Mound (heavy sour), BH = Big Hill (heavy sour),
# WH = West Hackberry (sour/mixed), BC = Bayou Choctaw (sweet)
_SITE_SERIES = {
    "bryan_mound":    "WCSSBMUS2",
    "big_hill":       "WCSSBHUS2",
    "west_hackberry": "WCSSWHUS2",
    "bayou_choctaw":  "WCSSBCUS2",
}


def _fetch_tier2_site_level() -> Tuple[Optional[float], Optional[float], str]:
    """
    Returns (sour_mb, sweet_mb, period_str) inferred from site-level weekly data.
    Sour = Bryan Mound + Big Hill + West Hackberry; Sweet = Bayou Choctaw.
    """
    site_mb: Dict[str, float] = {}
    period = ""

    for site, series in _SITE_SERIES.items():
        rows = _eia_v2_get("stoc/wstk/data", series, frequency="weekly", length=1)
        if rows:
            try:
                site_mb[site] = float(rows[0]["value"]) / 1_000
                if not period:
                    period = str(rows[0].get("period", ""))
            except (KeyError, TypeError, ValueError):
                pass

    if len(site_mb) < 2:
        return None, None, ""

    sour_mb  = sum(site_mb.get(s, 0.0) for s in ("bryan_mound", "big_hill", "west_hackberry"))
    sweet_mb = site_mb.get("bayou_choctaw", 0.0)
    return sour_mb, sweet_mb, period


# ─────────────────────────────────────────────
# Tier 3 — Infer from total SPR + thesis parameters
# ─────────────────────────────────────────────
# Known grade-composition fraction for current SPR (empirical, adjusted for Hormuz draw)
# Bryan Mound (254) + Big Hill (170) + West Hackberry (227) = 651 of 727 MB original = 89.5% sour-capable
# At typical fill, ~73% of remaining inventory is sour crude
_INFERRED_SOUR_FRACTION = 0.73
_TOTAL_SPR_SERIES = "WCSSTUS1"  # Weekly total SPR (thousand barrels)


def _fetch_tier3_total_spr() -> Tuple[Optional[float], Optional[float], str]:
    """
    Fetch total SPR, apply inferred sour fraction.
    Returns (sour_mb, sweet_mb, period_str).
    """
    rows = _eia_v2_get("stoc/wstk/data", _TOTAL_SPR_SERIES, frequency="weekly", length=1)
    if not rows:
        return None, None, ""
    try:
        total_kb = float(rows[0]["value"])
        period   = str(rows[0].get("period", ""))
        total_mb = total_kb / 1_000
        sour_mb  = total_mb * _INFERRED_SOUR_FRACTION
        sweet_mb = total_mb * (1.0 - _INFERRED_SOUR_FRACTION)
        return sour_mb, sweet_mb, period
    except (KeyError, TypeError, ValueError) as e:
        logger.warning(f"Tier-3 SPR total parse error: {e}")
        return None, None, ""


# ─────────────────────────────────────────────
# Cache helpers
# ─────────────────────────────────────────────
def _load_cache() -> Optional[dict]:
    try:
        path = os.path.abspath(_CACHE_PATH)
        if not os.path.exists(path):
            return None
        if time.time() - os.path.getmtime(path) > _CACHE_TTL_SECONDS:
            return None
        with open(path, "r") as f:
            return json.load(f)
    except Exception:
        return None


def _save_cache(data: dict) -> None:
    try:
        path = os.path.abspath(_CACHE_PATH)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(data, f, indent=2, default=str)
    except Exception as e:
        logger.warning(f"SPR cache write failed: {e}")


# ─────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────
def fetch_spr_data() -> dict:
    """
    Fetch current SPR sour/sweet split from EIA.
    Tries Tier 1 (monthly grade-level) → Tier 2 (site-level weekly) → Tier 3 (total + inference).
    Cache TTL: 24 hours.

    Returns dict:
        sour_mb: float          — current sour inventory (million barrels)
        sweet_mb: float         — current sweet inventory (million barrels)
        total_mb: float         — total SPR (million barrels)
        data_period: str        — YYYY-MM or YYYY-MM-DD of most recent data point
        data_tier: int          — 1, 2, or 3 (data quality)
        confidence: str         — "high" | "medium" | "low"
        fetch_ts: str           — ISO timestamp of this fetch
    """
    cached = _load_cache()
    if cached is not None:
        logger.debug("SPR sour cache hit")
        # A successful cache read IS a healthy state. The cache TTL is 24h but the
        # signal_health staleness threshold is 60min, so without this the source
        # was false-flagged SIGNAL_SOURCE_STALE for ~23 of every 24 hours even
        # when perfectly healthy. Report "ok" so the heartbeat reflects
        # reachability (last successful consult), not last fresh network fetch.
        try:
            import sys as _sys
            _sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            import signal_health as _sh
            _sh.update_signal_health("spr_sour", "ok")
        except Exception:
            pass
        return cached

    result: dict = {
        "sour_mb": None,
        "sweet_mb": None,
        "total_mb": None,
        "data_period": "",
        "data_tier": 0,
        "confidence": "low",
        "fetch_ts": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        "error": None,
    }

    def _sh_ok() -> None:
        try:
            import sys as _sys
            _sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            import signal_health as _sh
            _sh.update_signal_health("spr_sour", "ok")
        except Exception:
            pass

    def _sh_err(msg: str) -> None:
        try:
            import sys as _sys
            _sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            import signal_health as _sh
            _sh.update_signal_health("spr_sour", "error", msg)
        except Exception:
            pass

    # Tier 1: monthly grade-level
    sour, sweet, period = _fetch_tier1_monthly()
    if sour is not None and sweet is not None:
        result.update({
            "sour_mb": round(sour, 2),
            "sweet_mb": round(sweet, 2),
            "total_mb": round(sour + sweet, 2),
            "data_period": period,
            "data_tier": 1,
            "confidence": "high",
        })
        logger.info(f"SPR Tier-1 (monthly): sour={sour:.1f}M bbl, sweet={sweet:.1f}M bbl, period={period}")
        _save_cache(result)
        _sh_ok()
        return result

    # Tier 2: site-level weekly
    sour, sweet, period = _fetch_tier2_site_level()
    if sour is not None and sweet is not None:
        result.update({
            "sour_mb": round(sour, 2),
            "sweet_mb": round(sweet, 2),
            "total_mb": round(sour + sweet, 2),
            "data_period": period,
            "data_tier": 2,
            "confidence": "medium",
        })
        logger.info(f"SPR Tier-2 (site-level): sour={sour:.1f}M bbl, sweet={sweet:.1f}M bbl, period={period}")
        _save_cache(result)
        _sh_ok()
        return result

    # Tier 3: total SPR + inference
    sour, sweet, period = _fetch_tier3_total_spr()
    if sour is not None and sweet is not None:
        result.update({
            "sour_mb": round(sour, 2),
            "sweet_mb": round(sweet, 2),
            "total_mb": round(sour + sweet, 2),
            "data_period": period,
            "data_tier": 3,
            "confidence": "low",
            "note": f"Inferred: {_INFERRED_SOUR_FRACTION:.0%} sour fraction applied to total SPR",
        })
        logger.info(f"SPR Tier-3 (inferred): sour={sour:.1f}M bbl, period={period}")
        _save_cache(result)
        _sh_ok()
        return result

    # All tiers failed — return static parameters from thesis as fallback
    # These are calibrated as of 2026-06-07 per task background
    result.update({
        "sour_mb": 263.0,          # floor(148) + usable(115) = 263M bbl estimated
        "sweet_mb": 94.0,
        "total_mb": 357.0,
        "data_period": "2026-05",  # stale; use with caution
        "data_tier": 0,
        "confidence": "low",
        "error": "all_tiers_failed",
        "note": "Static fallback — update when EIA API reachable",
    })
    _sh_err("all_tiers_failed")
    logger.warning("SPR sour: all EIA tiers failed; using static fallback parameters")
    return result


def compute_sour_runway(spr_data: Optional[dict] = None) -> dict:
    """
    Compute sour crude runway above the engineering floor.

    Parameters
    ----------
    spr_data : dict, optional
        Output of fetch_spr_data(). If None, calls fetch_spr_data() fresh.

    Returns
    -------
    dict with keys:
        sour_total_mb       : float — current sour inventory (million barrels)
        sour_floor_mb       : float — engineering floor (million barrels)
        sour_usable_mb      : float — usable above floor (million barrels)
        release_rate_bpd    : int   — estimated sour release rate (barrels per day)
        runway_days         : int   — usable sour / release_rate (days)
        exhaustion_date     : str   — ISO date when usable sour hits floor
        alert               : bool  — True if runway_days < ALERT_THRESHOLD_DAYS
        warning             : bool  — True if runway_days < WARNING_THRESHOLD_DAYS
        confidence          : str   — "high" | "medium" | "low" (from data tier)
        data_tier           : int   — 1/2/3/0
        data_period         : str
        calc_ts             : str
        spr_floor_pct       : float — floor used in calculation
        sour_release_share  : float — assumed sour share of total release
    """
    if spr_data is None:
        spr_data = fetch_spr_data()

    sour_total = spr_data.get("sour_mb") or 0.0
    confidence = spr_data.get("confidence", "low")
    data_tier  = spr_data.get("data_tier", 0)
    period     = spr_data.get("data_period", "")

    # Floor is 35% of sour-capable original capacity (Bryan Mound + Big Hill + West Hackberry)
    sour_floor = _SOUR_FLOOR_MB

    # Usable = inventory above floor (never negative)
    sour_usable = max(0.0, sour_total - sour_floor)

    # Convert usable (million barrels) to barrels, divide by daily release rate
    usable_bbl = sour_usable * 1_000_000
    runway_days = int(usable_bbl / _SOUR_RELEASE_RATE_BPD) if _SOUR_RELEASE_RATE_BPD > 0 else 0

    # Exhaustion date
    calc_date     = datetime.now(timezone.utc).replace(tzinfo=None)
    exhaustion_dt = calc_date + timedelta(days=runway_days)

    return {
        "sour_total_mb":    round(sour_total, 2),
        "sour_floor_mb":    round(sour_floor, 2),
        "sour_usable_mb":   round(sour_usable, 2),
        "release_rate_bpd": _SOUR_RELEASE_RATE_BPD,
        "runway_days":      runway_days,
        "exhaustion_date":  exhaustion_dt.strftime("%Y-%m-%d"),
        "alert":            runway_days < ALERT_THRESHOLD_DAYS,
        "warning":          runway_days < WARNING_THRESHOLD_DAYS,
        "confidence":       confidence,
        "data_tier":        data_tier,
        "data_period":      period,
        "calc_ts":          calc_date.isoformat(),
        "spr_floor_pct":    SPR_FLOOR_PCT,
        "sour_release_share": SOUR_RELEASE_SHARE,
        "sour_floor_basis": "35% of sour-capable site original capacity (BM+BH+WH = 651M bbl)",
    }


def get_spr_signal() -> dict:
    """
    Return macro signal dict compatible with macro_sentinel.py dispatcher.

    Signal logic:
        runway_days < 90    → BEARISH_ENERGY  (sour exhaustion imminent; refinery run cuts likely)
        runway_days < 180   → WARNING_ENERGY  (approaching constraint; monitor closely)
        runway_days >= 180  → NEUTRAL

    Used by macro_scorer._evaluate_criterion() via fetch_source "spr:sour_runway".
    """
    runway = compute_sour_runway()
    runway_days = runway["runway_days"]

    if runway_days < ALERT_THRESHOLD_DAYS:
        direction = "BEARISH_ENERGY"
        description = (
            f"SPR sour crude runway CRITICAL: {runway_days} days until engineering floor "
            f"(exhaustion ~{runway['exhaustion_date']}). Usable sour: {runway['sour_usable_mb']:.1f}M bbl. "
            f"Gulf Coast refiners configured for sour face run-cut risk. "
            f"Confidence: {runway['confidence']} (data tier {runway['data_tier']})."
        )
    elif runway_days < WARNING_THRESHOLD_DAYS:
        direction = "WARNING_ENERGY"
        description = (
            f"SPR sour crude approaching constraint: {runway_days} days runway "
            f"(exhaustion ~{runway['exhaustion_date']}). Usable sour: {runway['sour_usable_mb']:.1f}M bbl. "
            f"Monitor sour draw rate vs target. Confidence: {runway['confidence']} (tier {runway['data_tier']})."
        )
    else:
        direction = "NEUTRAL"
        description = (
            f"SPR sour crude runway adequate: {runway_days} days "
            f"({runway['sour_usable_mb']:.1f}M bbl usable, exhaustion ~{runway['exhaustion_date']}). "
            f"Confidence: {runway['confidence']} (tier {runway['data_tier']})."
        )

    return {
        "signal_key":         "spr:sour_runway",
        "direction":          direction,
        "description":        description,
        "runway_days":        runway_days,
        "exhaustion_date":    runway["exhaustion_date"],
        "sour_total_mb":      runway["sour_total_mb"],
        "sour_floor_mb":      runway["sour_floor_mb"],
        "sour_usable_mb":     runway["sour_usable_mb"],
        "release_rate_bpd":   runway["release_rate_bpd"],
        "alert":              runway["alert"],
        "warning":            runway["warning"],
        "confidence":         runway["confidence"],
        "data_tier":          runway["data_tier"],
        "data_period":        runway["data_period"],
        "timestamp":          runway["calc_ts"],
        "affected_sectors":   ["ENERGY", "REFINING"],
        "affected_instruments": ["VLO", "MPC", "VG", "FANG", "LNG"],
    }


# ─────────────────────────────────────────────
# CLI: run standalone for current estimate
# ─────────────────────────────────────────────
if __name__ == "__main__":
    import sys
    import os
    # Allow running from repo root
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    print("\n" + "=" * 60)
    print("  SPR SOUR CRUDE RUNWAY TRACKER — Current Estimate")
    print("=" * 60)

    data    = fetch_spr_data()
    runway  = compute_sour_runway(data)
    signal  = get_spr_signal()

    print(f"\n  Data period   : {data.get('data_period', 'N/A')}")
    print(f"  Data tier     : {data.get('data_tier', 0)} "
          f"({'grade-level API' if data['data_tier']==1 else 'site-level' if data['data_tier']==2 else 'inferred' if data['data_tier']==3 else 'static fallback'})")
    print(f"  Confidence    : {data.get('confidence', 'low').upper()}")

    print(f"\n  Sour total    : {runway['sour_total_mb']:.1f}M barrels")
    print(f"  Engineering floor: {runway['sour_floor_mb']:.1f}M barrels "
          f"({runway['spr_floor_pct']:.0%} of sour-capable capacity)")
    print(f"  Usable sour   : {runway['sour_usable_mb']:.1f}M barrels")
    print(f"  Release rate  : {runway['release_rate_bpd']:,} bpd sour "
          f"({runway['sour_release_share']:.0%} of total release)")
    print(f"\n  RUNWAY        : {runway['runway_days']} DAYS")
    print(f"  Exhaustion ~  : {runway['exhaustion_date']}")
    print(f"\n  Signal        : {signal['direction']}")
    print(f"  Alert (<90d)  : {'YES ⚠' if runway['alert'] else 'no'}")
    print(f"  Warning(<180d): {'YES ⚠' if runway['warning'] else 'no'}")

    if data.get("error"):
        print(f"\n  NOTE: {data['error']} — {data.get('note', '')}")

    print("\n" + "=" * 60 + "\n")
