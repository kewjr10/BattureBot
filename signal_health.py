"""
signal_health.py — Active heartbeat registry for BattureBot signal sources.

Tracks the last successful fetch timestamp for every external data source and
emits SIGNAL_SOURCE_STALE alerts when a source has gone dark beyond its
expected refresh window.

Registry schema  (data/signal_health.json):
    {
        "<source>": {
            "last_success": "<ISO8601 UTC>",   # null if never successfully fetched
            "last_error":   "<error string>",  # null if last fetch was clean
            "status":       "ok" | "stale" | "error"
        }
    }

Usage in a fetcher (on success):
    from signal_health import update_signal_health
    update_signal_health("bluesky", "ok")

Usage in a fetcher (on failure):
    update_signal_health("bluesky", "error", str(exc))

Usage in the scan loop (at top of every cycle):
    from signal_health import check_signal_health
    check_signal_health()

Stale thresholds (minutes):
    bluesky      60   — public AT Protocol API
    kpler_blog  120   — blog scrape with 6-hour disk cache
    oanda        30   — live forex prices
    news_rss     60   — RSS feeds (BBC / Reuters / Al-Jazeera / IRNA / PressTV / Tasnim)
    eia_energy   60   — EIA petroleum/gas weekly inventory API
    fred         60   — FRED macro indicators API
    adsb         60   — ADS-B military aircraft (adsb.lol / OpenSky)
    ais          60   — AIS vessel positions (AISstream.io)
    news_sentiment 60 — multi-source RSS news sentiment
    polymarket   60   — Polymarket prediction markets (Gamma API)
    spr_sour     60   — EIA SPR sour-crude inventory
    reddit_wsb   60   — Reddit/WSB public JSON API (r/wallstreetbets, r/investing, r/stocks)
    macro_research 1440 — Institutional macro research RSS (LPL + FRED), daily refresh
    truth_social  10   — @realDonaldTrump Truth Social posts (5-min poll loop)

Any source not listed above uses the DEFAULT_THRESHOLD (60 min, conservative).
Sources stale > 4 h are also escalated to logs/coordinator_queue.md.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# Paths
# ─────────────────────────────────────────────────────────────────────────────
_REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
_REGISTRY_PATH = os.path.join(_REPO_ROOT, "data", "signal_health.json")
_ALERTS_LOG    = os.path.join(_REPO_ROOT, "logs", "alerts.log")
_COORD_QUEUE   = os.path.join(_REPO_ROOT, "logs", "coordinator_queue.md")

# ─────────────────────────────────────────────────────────────────────────────
# Stale-window configuration (minutes)
# ─────────────────────────────────────────────────────────────────────────────
STALE_THRESHOLDS: dict[str, int] = {
    "bluesky":        60,
    "kpler_blog":    120,
    "oanda":          30,
    "news_rss":       60,
    "eia_energy":     60,
    "fred":           60,
    "adsb":          120,  # 310-aircraft mil scans are heavy; refreshed via overnight loop
    "ais":            60,
    "news_sentiment": 60,
    "polymarket":     60,
    "spr_sour":       60,
    "reddit_wsb":     60,   # Reddit/WSB public JSON API (r/wallstreetbets, r/investing, r/stocks)
    "macro_research": 1440,  # Institutional macro research RSS (LPL + FRED) — daily refresh
    "truth_social":   10,    # @realDonaldTrump posts — 5-min poll, 10-min stale window
}
DEFAULT_THRESHOLD         = 60   # minutes — conservative default for unknown sources
COORDINATOR_ESCALATION_MIN = 240  # 4 hours in minutes


# ─────────────────────────────────────────────────────────────────────────────
# Registry I/O  (atomic write to avoid corruption on crash mid-write)
# ─────────────────────────────────────────────────────────────────────────────
def _load_registry() -> dict:
    """Return the full registry dict; empty dict if file absent or corrupt."""
    try:
        with open(_REGISTRY_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except (json.JSONDecodeError, OSError) as e:
        logger.warning("signal_health: registry read failed: %s", e)
        return {}


def _save_registry(data: dict) -> None:
    """Atomically write registry dict to disk."""
    try:
        os.makedirs(os.path.dirname(_REGISTRY_PATH), exist_ok=True)
        dir_ = os.path.dirname(_REGISTRY_PATH)
        with tempfile.NamedTemporaryFile(
            "w", dir=dir_, suffix=".tmp", delete=False, encoding="utf-8"
        ) as fh:
            tmp = fh.name
            json.dump(data, fh, indent=2, default=str)
        os.replace(tmp, _REGISTRY_PATH)
    except OSError as e:
        logger.warning("signal_health: registry write failed: %s", e)


# ─────────────────────────────────────────────────────────────────────────────
# Public: update one source entry
# ─────────────────────────────────────────────────────────────────────────────
def update_signal_health(
    source: str,
    status: str,
    error: Optional[str] = None,
) -> None:
    """
    Update the registry entry for *source*.

    Parameters
    ----------
    source : str
        Canonical source name (e.g. "bluesky", "oanda").
    status : str
        "ok"  — fetch succeeded.
        "error" — fetch failed; include error message in *error*.
    error : str | None
        Optional error string when status == "error".
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    registry = _load_registry()
    entry = registry.get(source, {})

    if status == "ok":
        entry["last_success"] = now_iso
        entry["last_error"]   = None
        entry["status"]       = "ok"
    else:
        # Don't overwrite last_success on error — we want to know when it last worked.
        entry.setdefault("last_success", None)
        entry["last_error"] = error or "unknown error"
        entry["status"]     = "error"

    registry[source] = entry
    _save_registry(registry)


# ─────────────────────────────────────────────────────────────────────────────
# Public: heartbeat check — call at top of every scan cycle
# ─────────────────────────────────────────────────────────────────────────────
def check_signal_health() -> list[dict]:
    """
    Check every known signal source for staleness and write alerts.

    For each source whose last successful fetch is older than its threshold:
      - Writes ``SIGNAL_SOURCE_STALE: <source> last_success=<ts> age=<N>min``
        to logs/alerts.log.
      - If stale > 4 hours, also appends an escalation to logs/coordinator_queue.md.

    Returns a list of stale-source dicts (for callers that want to log/act).
    """
    now      = datetime.now(timezone.utc)
    now_iso  = now.isoformat()
    registry = _load_registry()

    # Check all known thresholds plus anything already in the registry
    all_sources = set(STALE_THRESHOLDS) | set(registry)

    stale_entries: list[dict] = []

    for source in sorted(all_sources):
        threshold_min = STALE_THRESHOLDS.get(source, DEFAULT_THRESHOLD)
        entry         = registry.get(source, {})
        last_success  = entry.get("last_success")

        if last_success is None:
            # Never successfully fetched — treat as infinitely stale only if
            # the source has been seen (i.e. is in the registry with an error).
            # Sources with no entry at all are not yet instrumented or have
            # never been called this session — skip to avoid false alarms on
            # first boot.
            if source not in registry:
                continue
            age_min = float("inf")
        else:
            try:
                # Normalise "Z" suffix — Python <3.11 fromisoformat rejects it
                ts_norm = last_success.replace("Z", "+00:00") if last_success.endswith("Z") else last_success
                last_dt = datetime.fromisoformat(ts_norm)
                # Make timezone-aware if naive (legacy entries)
                if last_dt.tzinfo is None:
                    last_dt = last_dt.replace(tzinfo=timezone.utc)
                age_min = (now - last_dt).total_seconds() / 60.0
            except (ValueError, TypeError):
                age_min = float("inf")

        if age_min > threshold_min:
            age_str    = "inf" if age_min == float("inf") else f"{age_min:.0f}"
            last_str   = last_success or "never"
            alert_line = (
                f"SIGNAL_SOURCE_STALE: {source} "
                f"last_success={last_str} "
                f"age={age_str}min "
                f"(threshold={threshold_min}min)"
            )

            # Update registry status to "stale"
            entry["status"] = "stale"
            registry[source] = entry

            # Write to alerts.log
            _append_alerts_log(now_iso, alert_line)
            logger.warning("signal_health: %s", alert_line)

            stale_entry = {
                "source":        source,
                "last_success":  last_str,
                "age_min":       age_min,
                "threshold_min": threshold_min,
            }
            stale_entries.append(stale_entry)

            # Escalate to coordinator_queue.md if stale > 4 hours
            if age_min > COORDINATOR_ESCALATION_MIN:
                _append_coordinator_queue(now_iso, source, last_str, age_str, threshold_min)

    if stale_entries:
        _save_registry(registry)
    else:
        logger.debug("signal_health: all sources within threshold")

    return stale_entries


# ─────────────────────────────────────────────────────────────────────────────
# Log helpers
# ─────────────────────────────────────────────────────────────────────────────
def _append_alerts_log(timestamp: str, alert_line: str) -> None:
    """Append one SIGNAL_SOURCE_STALE line to logs/alerts.log."""
    try:
        os.makedirs(os.path.dirname(_ALERTS_LOG), exist_ok=True)
        with open(_ALERTS_LOG, "a", encoding="utf-8") as f:
            f.write(f"{timestamp} [WARNING] {alert_line}\n")
    except OSError as e:
        logger.error("signal_health: could not write alerts.log: %s", e)


def _append_coordinator_queue(
    timestamp: str,
    source: str,
    last_success: str,
    age_str: str,
    threshold_min: int,
) -> None:
    """Append a coordinator escalation block to logs/coordinator_queue.md."""
    try:
        os.makedirs(os.path.dirname(_COORD_QUEUE), exist_ok=True)
        block = (
            f"\n### SIGNAL_SOURCE_STALE --- {source} (>{COORDINATOR_ESCALATION_MIN // 60}h dark)\n"
            f"- **Status:** OPEN\n"
            f"- **Severity:** HIGH\n"
            f"- **Category:** signal-source\n"
            f"- **Discovered by:** signal_health   "
            f"**First seen:** {timestamp[:10]}   "
            f"**Last seen:** {timestamp[:10]}\n"
            f"- **Details:** `{source}` last_success={last_success} age={age_str}min "
            f"(threshold={threshold_min}min)\n"
            f"- **Blocks:** signal coverage for trade scoring\n"
            f"- **Action required (human):** "
            f"investigate {source} connectivity, restart fetcher if needed, "
            f"check API key / network path\n"
            f"---\n"
        )
        with open(_COORD_QUEUE, "a", encoding="utf-8") as f:
            f.write(block)
        logger.warning(
            "signal_health: %s stale >%dh --- escalated to coordinator_queue.md",
            source, COORDINATOR_ESCALATION_MIN // 60,
        )
    except OSError as e:
        logger.error("signal_health: could not write coordinator_queue.md: %s", e)


# ─────────────────────────────────────────────────────────────────────────────
# CLI helper --- run directly to inspect current health
# ─────────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    stale = check_signal_health()
    if not stale:
        print("All tracked signal sources are within threshold.")
        sys.exit(0)
    else:
        print(f"{len(stale)} stale source(s):")
        for s in stale:
            age = s["age_min"]
            age_disp = "inf" if age == float("inf") else f"{age:.0f}"
            print(f"  {s['source']:20s} age={age_disp}min  (threshold={s['threshold_min']}min)")
        sys.exit(1)


__all__ = ["update_signal_health", "check_signal_health", "STALE_THRESHOLDS"]
