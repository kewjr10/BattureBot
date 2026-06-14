"""
hormuz_sentinel.py — straits.live Hormuz Strait crisis signal source
====================================================================
straits.live is a free, no-auth, CORS-open API tracking the Strait of Hormuz
crisis. It aggregates several forward-looking, real-money / real-world signals
that bear directly on XAU_USD and oil exposure:

  * the Hormuz Index (crisis pressure + escalation probability),
  * commercial transit throughput vs. the pre-crisis baseline (~94/day),
  * tankers going AIS-dark inside the core area (possible evasion/spoofing),
  * curated ship-incident headlines,
  * Polymarket/Kalshi Iran nuclear-deal odds.

This module exposes those as normalised dicts plus a single combined
``compute_hormuz_risk_score()`` (0-100) intended to feed
macro_sentinel's risk scoring. **It does not yet modify macro_sentinel** —
that integration is gated on a separate backtest (per CLAUDE.md "always
implement the higher-tested result").

Design contract
---------------
* No auth, standard ``requests``, 8s timeout per call.
* Every public function fails safe: on any HTTP error, timeout or parse
  failure it returns a safe default (None / [] / score 0) and never raises.
* All HTTP responses are cached in-process for 60s — never more than one call
  per endpoint per minute (straits.live itself caches /status ~30s).
* ``has_material_change()`` gates the heavier calls in long-running loops via
  the cheap /api/v1/since endpoint.

Endpoint shapes (verified live 2026-06-14):
  /status            -> hormuzIndex.crisisPressure.value / escalationProbability.value,
                        transits.{count,baseline}, stranded, brent, verdict.status
  /api/v1/ais-gaps   -> count, baseline7d
  /api/v1/events?type=ship_incident -> events[].{severity,title,description,occurredAt}
  /api/v1/markets    -> markets[].{question,probability,volumeUsd}
  /api/v1/since?at=  -> {"material": bool, ...}
"""

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

import requests

logger = logging.getLogger(__name__)

BASE_URL = "https://straits.live"
_TIMEOUT = 8
_HEADERS = {"User-Agent": "BattureBot/1.0 (hormuz macro signal fetcher)"}

# Normal commercial throughput baseline (vessels/day) — used as a fallback if
# the API omits transits.baseline.
_TRANSIT_BASELINE_DEFAULT = 94

# In-process cache: {path: (epoch_seconds, parsed_json)}. 60s TTL.
_CACHE: Dict[str, tuple] = {}
_CACHE_TTL = 60


# ─────────────────────────────────────────────
# Internals
# ─────────────────────────────────────────────
def _clear_cache() -> None:
    """Drop the in-process HTTP cache (used by tests and forced refreshes)."""
    _CACHE.clear()


def _cached_get(path: str) -> Optional[object]:
    """GET ``BASE_URL + path`` with a 60s in-process cache.

    Returns the parsed JSON (dict or list), or None on any HTTP error,
    non-200 status, timeout or JSON-decode failure. Only successful responses
    are cached, so a transient failure can be retried on the next call.
    """
    now = time.time()
    hit = _CACHE.get(path)
    if hit is not None and now - hit[0] < _CACHE_TTL:
        return hit[1]
    try:
        resp = requests.get(BASE_URL + path, headers=_HEADERS, timeout=_TIMEOUT)
        if resp.status_code != 200:
            logger.warning("straits.live %s -> HTTP %s", path, resp.status_code)
            return None
        data = resp.json()
    except Exception as e:
        logger.warning("straits.live %s fetch failed: %s", path, e)
        return None
    _CACHE[path] = (now, data)
    return data


def _as_float(value, default: Optional[float] = 0.0) -> Optional[float]:
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value, default: Optional[int] = 0) -> Optional[int]:
    try:
        if value is None:
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _parse_ts(raw: Optional[str]) -> Optional[datetime]:
    """Parse an ISO-8601 timestamp (with trailing Z) into an aware datetime."""
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except (TypeError, ValueError):
        return None


def _report_health(status: str, detail: str = "") -> None:
    """Best-effort signal-health heartbeat. Never raises, never affects output."""
    try:
        import signal_health as _sh  # local import: optional dependency
        _sh.update_signal_health("hormuz", status, detail)
    except Exception:
        pass


# ─────────────────────────────────────────────
# 1. /status
# ─────────────────────────────────────────────
def fetch_hormuz_snapshot() -> Optional[dict]:
    """Normalised snapshot of the Hormuz Index + throughput + oil.

    Returns None on any failure.
    """
    data = _cached_get("/status")
    if not isinstance(data, dict):
        _report_health("error", "no /status data")
        return None
    try:
        hi = data.get("hormuzIndex") or {}
        crisis = (hi.get("crisisPressure") or {}).get("value")
        escalation = (hi.get("escalationProbability") or {}).get("value")
        transits = data.get("transits") or {}
        verdict_block = data.get("verdict") or {}
        verdict = str(verdict_block.get("status", "")).upper() or None
        snap = {
            "crisis_pressure": _as_float(crisis),
            "escalation_forecast": _as_float(escalation),
            "brent_usd": _as_float(data.get("brent")),
            "transit_count": _as_int(transits.get("count")),
            "transit_baseline": _as_int(transits.get("baseline"),
                                        default=_TRANSIT_BASELINE_DEFAULT),
            "stranded_vessels": _as_int(data.get("stranded")),
            "verdict": verdict,
            "ts": data.get("asOf"),
        }
        _report_health("ok", f"verdict={verdict} crisis={snap['crisis_pressure']}")
        return snap
    except Exception as e:
        logger.warning("hormuz snapshot parse failed: %s", e)
        _report_health("error", f"parse failed: {e}")
        return None


# ─────────────────────────────────────────────
# 2. /api/v1/ais-gaps
# ─────────────────────────────────────────────
def fetch_ais_dark_count() -> Optional[dict]:
    """Tankers currently AIS-dark in the core area, vs the 7-day baseline.

    ``spike`` is True when the live count exceeds 2x the baseline.
    Returns None on any failure.
    """
    data = _cached_get("/api/v1/ais-gaps")
    if not isinstance(data, dict):
        return None
    try:
        count = _as_int(data.get("count"))
        baseline = _as_float(data.get("baseline7d"))
        spike = bool(baseline and baseline > 0 and count > 2 * baseline)
        return {
            "dark_count": count,
            "dark_baseline": baseline,
            "spike": spike,
            "ts": data.get("asOf"),
        }
    except Exception as e:
        logger.warning("hormuz ais-gaps parse failed: %s", e)
        return None


# ─────────────────────────────────────────────
# 3. /api/v1/events?type=ship_incident
# ─────────────────────────────────────────────
def fetch_ship_incidents(since_hours: int = 24) -> List[dict]:
    """Curated ship-incident headlines from the last ``since_hours``.

    Returns [] on any failure. Events with an unparseable timestamp are kept
    (fail-open) rather than silently dropped.
    """
    data = _cached_get("/api/v1/events?type=ship_incident")
    if not isinstance(data, dict):
        return []
    try:
        events = data.get("events") or []
        cutoff = datetime.now(timezone.utc) - timedelta(hours=since_hours)
        out: List[dict] = []
        for ev in events:
            ts = ev.get("occurredAt")
            parsed = _parse_ts(ts)
            if parsed is not None and parsed < cutoff:
                continue  # older than the window
            out.append({
                "title": ev.get("title", ""),
                "severity": str(ev.get("severity", "")).lower(),
                "ts": ts,
                "summary": ev.get("description", ""),
            })
        return out
    except Exception as e:
        logger.warning("hormuz ship-incidents parse failed: %s", e)
        return []


# ─────────────────────────────────────────────
# 4. /api/v1/markets
# ─────────────────────────────────────────────
def fetch_deal_odds() -> Optional[dict]:
    """Polymarket/Kalshi Iran nuclear-deal probabilities (0-1).

    Resolves markets live by keyword so they survive market roll-over; the
    highest-volume matching market wins each bucket. Either probability may be
    None if no matching market is live. Returns None on any failure.
    """
    data = _cached_get("/api/v1/markets")
    if not isinstance(data, dict):
        return None
    try:
        markets = data.get("markets") or []

        def _best(*needles) -> Optional[float]:
            best_prob: Optional[float] = None
            best_vol = -1.0
            for m in markets:
                q = str(m.get("question", "")).lower()
                if all(n in q for n in needles):
                    vol = _as_float(m.get("volumeUsd")) or 0.0
                    if vol > best_vol:
                        best_vol = vol
                        best_prob = _as_float(m.get("probability"), default=None)
            return best_prob

        return {
            "deal_by_june_30": _best("nuclear deal", "june"),
            "deal_by_dec_31": _best("nuclear deal", "dec"),
            "ts": data.get("asOf"),
        }
    except Exception as e:
        logger.warning("hormuz deal-odds parse failed: %s", e)
        return None


# ─────────────────────────────────────────────
# 5. Combined risk score
# ─────────────────────────────────────────────
def compute_hormuz_risk_score() -> dict:
    """Combine all four sources into a 0-100 risk score for macro_sentinel.

    base   = crisis_pressure (from /status)
    +15    if AIS dark-count spike
    +10    per high-severity ship incident in last 24h, capped at +20
    *0.75  if P(nuclear deal by June 30) > 0.70 (de-escalation deflator)
    clamp  to [0, 100]

    Always returns a dict; on a missing /status snapshot returns score 0.0
    with components {"available": False}.
    """
    snap = fetch_hormuz_snapshot()
    if not snap:
        return {"score": 0.0, "components": {"available": False}, "ts": None}

    ais = fetch_ais_dark_count()
    incidents = fetch_ship_incidents(24)
    odds = fetch_deal_odds()

    base = _as_float(snap.get("crisis_pressure")) or 0.0
    components: Dict[str, object] = {"available": True, "crisis_pressure": base}
    score = base

    spike = bool(ais and ais.get("spike"))
    spike_bonus = 15 if spike else 0
    components["ais_spike"] = spike
    components["ais_spike_bonus"] = spike_bonus
    score += spike_bonus

    high_sev = [
        i for i in (incidents or [])
        if str(i.get("severity", "")).lower() in ("high", "critical")
    ]
    incident_bonus = min(20, 10 * len(high_sev))
    components["high_severity_incidents"] = len(high_sev)
    components["incident_bonus"] = incident_bonus
    score += incident_bonus

    deal = odds.get("deal_by_june_30") if odds else None
    components["deal_by_june_30"] = deal
    deflated = deal is not None and deal > 0.70
    components["deal_deflated"] = deflated
    if deflated:
        score *= 0.75

    score = round(max(0.0, min(100.0, score)), 2)
    return {"score": score, "components": components, "ts": snap.get("ts")}


# ─────────────────────────────────────────────
# 6. Cheap change gate
# ─────────────────────────────────────────────
def has_material_change(last_ts: str) -> bool:
    """Cheap gate before the heavier calls in long-running loops.

    Hits /api/v1/since?at={last_ts} and returns the API's ``material`` flag.
    Fails open (True) on error or with no baseline, so a broken /since never
    silently freezes the signal — the heavier calls are themselves cached and
    fail-safe.
    """
    if not last_ts:
        return True
    data = _cached_get(f"/api/v1/since?at={last_ts}")
    if not isinstance(data, dict):
        return True  # fail open
    return bool(data.get("material"))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    import pprint
    print("=== snapshot ===")
    pprint.pprint(fetch_hormuz_snapshot())
    print("\n=== ais dark ===")
    pprint.pprint(fetch_ais_dark_count())
    print("\n=== ship incidents (24h) ===")
    pprint.pprint(fetch_ship_incidents())
    print("\n=== deal odds ===")
    pprint.pprint(fetch_deal_odds())
    print("\n=== combined risk score ===")
    pprint.pprint(compute_hormuz_risk_score())
