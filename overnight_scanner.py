"""
overnight_scanner.py - off-hours geopolitical macro monitoring.

Runs independently of swing_trading_bot_v2.py during the gap when the live bot
is dark (16:00-08:55 ET).  Polls Bluesky for geopolitical signals, checks ADSB
for military flight anomalies, and monitors XAU_USD for overnight price spikes.

High-confidence signals are logged to logs/macro_overnight.log and appended to
agents/human_action_required.md so they surface at next session start.

Usage:
    python overnight_scanner.py          # daemon loop
    python overnight_scanner.py --once   # single cycle, for testing

Correlation -> severity:
    HIGH_CONFIDENCE Bluesky (cred >= 0.7) + XAU spike (|1h| > 0.8%)  -> CRITICAL
    HIGH_CONFIDENCE Bluesky only                                     -> WARNING
    XAU spike only                                                   -> INFO
    ADSB anomaly (>= 5 mil aircraft) + any of the above              -> +1 level

Outputs:
    - every alert            -> logs/macro_overnight.log
    - CRITICAL / WARNING     -> agents/human_action_required.md [MACRO_OVERNIGHT]
    - CRITICAL               -> logs/macro_alert_critical.txt (live-bot trigger)

CLAUDE.md constraints honoured: never modifies config.py, never places orders.
OANDA credentials are read read-only from config.py.

OANDA HOST NOTE: the configured OANDA_API_KEY is a *practice* account token
(see forex_broker.py, which hard-enforces api-fxpractice.oanda.com and never
touches the live host). The live host api-fxtrade.oanda.com would reject this
token with HTTP 401, so this scanner queries the practice candle endpoint -
the read-only XAU_USD price is identical on both environments.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from datetime import datetime, timezone

# Make repo-root imports work regardless of the cwd the scheduler launches from.
_REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import requests  # noqa: E402

from batture_time import now_et, is_market_hours  # noqa: E402
from data_sources.bluesky_sentinel import (  # noqa: E402
    fetch_bluesky_geosignals,
    HIGH_CONFIDENCE_THRESHOLD,
)
try:
    from data_sources.reddit_macro_themes import fetch_reddit_macro_themes as _fetch_reddit_themes  # noqa: E402
    _REDDIT_THEMES_AVAILABLE = True
except ImportError:
    _REDDIT_THEMES_AVAILABLE = False

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
LOG_PATH = os.path.join(_REPO_ROOT, "logs", "macro_overnight.log")
HAR_PATH = os.path.join(_REPO_ROOT, "agents", "human_action_required.md")
CRITICAL_TRIGGER_PATH = os.path.join(_REPO_ROOT, "logs", "macro_alert_critical.txt")

SCAN_INTERVAL_SECONDS = 1800            # 30 minutes
XAU_SPIKE_PCT = 0.008                   # 0.8% 1h move
ADSB_ANOMALY_COUNT = 5                  # >= 5 mil aircraft in ONE conflict region
SCAN_WINDOW_START_HOUR = 22             # 22:00 ET
SCAN_WINDOW_END_HOUR = 8                # 08:00 ET (window wraps midnight)

# Conflict zones / chokepoints + active theaters used to gate the ADSB
# escalation. macro_sentinel.fetch_adsb_anomalies() returns ALL military
# aircraft tracked worldwide (~250-300 on a normal night), so a raw global
# count is meaningless. We require >= ADSB_ANOMALY_COUNT aircraft concentrated
# in a SINGLE watched region. The broad "East Asia" bucket is deliberately
# excluded - it carries routine peacetime PLA/JASDF/ROKAF traffic that would
# trip the gate every cycle; the narrow "Taiwan Strait" flashpoint inside it is
# kept. Region labels come from macro_sentinel._classify_region.
ADSB_CONFLICT_REGIONS = {
    "Strait of Hormuz", "Bab el-Mandeb", "Suez Canal", "Taiwan Strait",
    "Middle East", "Eastern Europe",
}

# OANDA practice candle endpoint (see module docstring host note).
_OANDA_CANDLES_URL = "https://api-fxpractice.oanda.com/v3/instruments/XAU_USD/candles"

_SEVERITY_ORDER = ["INFO", "WARNING", "CRITICAL"]

logger = logging.getLogger("overnight_scanner")


# ---------------------------------------------------------------------------
# Data collectors
# ---------------------------------------------------------------------------
def fetch_xau_spike() -> "dict | None":
    """Query OANDA H1 XAU_USD candles and compute the last completed 1h move.

    Returns {pct_change, spike, price, prev} or None on any error / missing
    credential.  Read-only; never places an order.
    """
    try:
        import config
        api_key = (getattr(config, "OANDA_API_KEY", "") or "").strip()
    except Exception as e:  # config import should never fail, but stay defensive
        logger.warning("XAU: cannot read OANDA_API_KEY from config (%s)", e)
        return None
    if not api_key:
        logger.warning("XAU: OANDA_API_KEY is empty - skipping gold check")
        return None

    try:
        resp = requests.get(
            _OANDA_CANDLES_URL,
            params={"granularity": "H1", "count": 4, "price": "M"},
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=15,
        )
    except requests.RequestException as e:
        logger.warning("XAU: OANDA request failed: %s", e)
        return None

    if resp.status_code != 200:
        logger.warning("XAU: OANDA candles HTTP %s", resp.status_code)
        return None

    try:
        candles = [c for c in resp.json().get("candles", []) if c.get("complete")]
        closes = [float(c["mid"]["c"]) for c in candles]
    except (ValueError, KeyError, TypeError) as e:
        logger.warning("XAU: candle parse error: %s", e)
        return None

    if len(closes) < 2 or closes[-2] == 0:
        logger.warning("XAU: insufficient completed candles (%d)", len(closes))
        return None

    prev, last = closes[-2], closes[-1]
    pct = (last - prev) / prev
    return {
        "pct_change": pct,
        "spike": abs(pct) >= XAU_SPIKE_PCT,
        "price": last,
        "prev": prev,
    }


def assess_adsb(adsb: "list | None") -> dict:
    """Reduce the global military-aircraft list to a conflict-region view.

    Returns {anomaly, top_region, top_count, conflict_total, global_total,
    histogram}. `anomaly` is True when any single watched region holds
    >= ADSB_ANOMALY_COUNT aircraft. See ADSB_CONFLICT_REGIONS for why the raw
    global count is not used.
    """
    if not isinstance(adsb, list):
        return {"anomaly": False, "top_region": None, "top_count": 0,
                "conflict_total": 0, "global_total": 0, "histogram": {}}
    hist: dict = {}
    for ac in adsb:
        region = ac.get("region") if isinstance(ac, dict) else None
        if region in ADSB_CONFLICT_REGIONS:
            hist[region] = hist.get(region, 0) + 1
    if hist:
        top_region, top_count = max(hist.items(), key=lambda kv: kv[1])
    else:
        top_region, top_count = None, 0
    return {
        "anomaly": top_count >= ADSB_ANOMALY_COUNT,
        "top_region": top_region,
        "top_count": top_count,
        "conflict_total": sum(hist.values()),
        "global_total": len(adsb),
        "histogram": hist,
    }


def fetch_adsb_safe() -> "list | None":
    """Call macro_sentinel.fetch_adsb_anomalies() if available. Wrapped because
    adsb.lol SSL issues are non-fatal - a failed ADSB read just drops the
    escalation input for this cycle."""
    try:
        import macro_sentinel
    except Exception as e:
        logger.warning("ADSB: macro_sentinel import failed (non-fatal): %s", e)
        return None
    fn = getattr(macro_sentinel, "fetch_adsb_anomalies", None)
    if not callable(fn):
        logger.info("ADSB: fetch_adsb_anomalies not available - skipping")
        return None
    try:
        result = fn()
        return result if isinstance(result, list) else None
    except Exception as e:
        logger.warning("ADSB: fetch_adsb_anomalies failed (non-fatal): %s", e)
        return None


# ---------------------------------------------------------------------------
# Correlation
# ---------------------------------------------------------------------------
def _escalate(severity: "str | None") -> "str | None":
    """Bump severity up one level (INFO -> WARNING -> CRITICAL). No-op on None
    (an ADSB anomaly only escalates when there is already a base signal)."""
    if severity not in _SEVERITY_ORDER:
        return severity
    idx = min(_SEVERITY_ORDER.index(severity) + 1, len(_SEVERITY_ORDER) - 1)
    return _SEVERITY_ORDER[idx]


def correlate(high_conf_count: int, xau_spike: bool, adsb_anomaly: bool) -> "str | None":
    """Map the three inputs to a severity level (or None for a quiet cycle)."""
    if high_conf_count and xau_spike:
        severity = "CRITICAL"
    elif high_conf_count:
        severity = "WARNING"
    elif xau_spike:
        severity = "INFO"
    else:
        severity = None
    if severity and adsb_anomaly:
        severity = _escalate(severity)
    return severity


def _build_summary(high_conf, adsb_info, xau) -> str:
    parts = []
    if high_conf:
        top = high_conf[0]
        parts.append(
            f"{len(high_conf)} HIGH_CONFIDENCE Bluesky post(s) "
            f"(top cred {top['credibility']:.2f} @{top['author']}"
            + (f", geo: {','.join(top['geo_keywords'])}" if top["geo_keywords"] else "")
            + ")"
        )
    if xau:
        parts.append(
            f"XAU 1h {xau['pct_change']*100:+.2f}% "
            f"({xau['prev']:.2f}->{xau['price']:.2f})"
            + (" SPIKE" if xau["spike"] else "")
        )
    if adsb_info["anomaly"]:
        parts.append(
            f"ADSB ELEVATED: {adsb_info['top_count']} mil aircraft over "
            f"{adsb_info['top_region']} "
            f"({adsb_info['conflict_total']} in conflict zones, "
            f"{adsb_info['global_total']} global)"
        )
    else:
        parts.append(
            f"{adsb_info['conflict_total']} mil aircraft in conflict zones "
            f"({adsb_info['global_total']} global, no concentration)"
        )
    return "; ".join(parts)


# ---------------------------------------------------------------------------
# Alert sinks
# ---------------------------------------------------------------------------
_HAR_SECTION_HEADER = "## [MACRO_OVERNIGHT] - automated overnight macro alerts"


def _append_human_action(ts_iso: str, severity: str, summary: str,
                         high_conf, xau) -> None:
    """Append a CRITICAL/WARNING entry under the [MACRO_OVERNIGHT] section of
    agents/human_action_required.md. The section is created once at EOF if
    absent; entries are appended newest-last so existing rows are never
    rewritten (per the file's "do not delete or rewrite other agents' entries"
    rule)."""
    detail_lines = []
    for sig in high_conf[:3]:
        geo = (", geo: " + ", ".join(sig["geo_keywords"])) if sig["geo_keywords"] else ""
        detail_lines.append(
            f"    - @{sig['author']} (cred {sig['credibility']:.2f}{geo}): "
            f"{sig['text'][:160]}"
        )
    if xau and xau.get("spike"):
        detail_lines.append(
            f"    - XAU_USD 1h {xau['pct_change']*100:+.2f}% "
            f"({xau['prev']:.2f} -> {xau['price']:.2f})"
        )
    details = ("\n".join(detail_lines)) if detail_lines else "    - (see logs/macro_overnight.log)"

    entry = (
        f"\n### {severity}: overnight macro signal ({ts_iso})\n"
        f"- **Status:** OPEN\n"
        f"- **Severity:** {'CRITICAL' if severity == 'CRITICAL' else 'HIGH'}\n"
        f"- **Category:** decision\n"
        f"- **Discovered by:** overnight_scanner   **First seen:** {ts_iso[:10]}   "
        f"**Last seen:** {ts_iso[:10]}\n"
        f"- **Blocks:** Nothing automatically - the live bot was dark when this "
        f"fired. Review before the open to decide on any GLD/GDX/USO/XLE "
        f"pre-positioning.\n"
        f"- **Summary:** {summary}\n"
        f"- **Signals:**\n{details}\n"
    )

    try:
        with open(HAR_PATH, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        logger.error("HAR: cannot read %s: %s", HAR_PATH, e)
        return

    if _HAR_SECTION_HEADER not in text:
        text += (
            f"\n---\n\n{_HAR_SECTION_HEADER}\n\n"
            f"> Automated entries from `overnight_scanner.py` (N-027). "
            f"Newest at the bottom. Mark RESOLVED or delete once reviewed.\n"
        )
    text += entry

    try:
        with open(HAR_PATH, "w", encoding="utf-8") as f:
            f.write(text)
    except OSError as e:
        logger.error("HAR: cannot write %s: %s", HAR_PATH, e)


def _write_critical_trigger(ts_iso: str, summary: str) -> None:
    """Write the CRITICAL trigger file the live bot reads at next startup."""
    try:
        os.makedirs(os.path.dirname(CRITICAL_TRIGGER_PATH), exist_ok=True)
        with open(CRITICAL_TRIGGER_PATH, "w", encoding="utf-8") as f:
            f.write(f"CRITICAL overnight macro alert\n{ts_iso}\n{summary}\n")
    except OSError as e:
        logger.error("trigger: cannot write %s: %s", CRITICAL_TRIGGER_PATH, e)


# ---------------------------------------------------------------------------
# Scan cycle
# ---------------------------------------------------------------------------
def run_scan_cycle() -> dict:
    """Run one full scan: collect, correlate, emit alerts. Returns a summary
    dict (also useful for --once testing)."""
    ts_iso = now_et().isoformat()

    # 1. Bluesky geo-signals
    try:
        signals = fetch_bluesky_geosignals()
    except Exception as e:
        logger.warning("bluesky fetch failed (non-fatal): %s", e)
        signals = []
    high_conf = [s for s in signals if s.get("credibility", 0) >= HIGH_CONFIDENCE_THRESHOLD]

    # 2. ADSB military-flight anomalies (non-fatal), reduced to a conflict-zone view
    adsb = fetch_adsb_safe()
    adsb_info = assess_adsb(adsb)
    adsb_anomaly = adsb_info["anomaly"]

    # 3. XAU_USD overnight spike
    xau = fetch_xau_spike()
    xau_spike = bool(xau and xau.get("spike"))

    # 4. Reddit macro theme discovery (non-fatal, logged separately)
    reddit_candidates: list = []
    if _REDDIT_THEMES_AVAILABLE:
        try:
            rt = _fetch_reddit_themes()
            reddit_candidates = rt.get("watchlist_candidates", [])
            if reddit_candidates:
                candidate_labels = [
                    rt["themes"][tid]["label"] for tid in reddit_candidates
                    if tid in rt["themes"]
                ]
                logger.info(
                    "[REDDIT_THEMES] %d watchlist candidate(s): %s",
                    len(reddit_candidates),
                    "; ".join(candidate_labels),
                )
        except Exception as e:
            logger.warning("reddit_macro_themes fetch failed (non-fatal): %s", e)

    # 5. Correlate
    severity = correlate(len(high_conf), xau_spike, adsb_anomaly)
    summary = _build_summary(high_conf, adsb_info, xau)

    # 5. Emit
    if severity:
        level = {"INFO": logging.INFO, "WARNING": logging.WARNING,
                 "CRITICAL": logging.ERROR}[severity]
        logger.log(level, "[%s] %s", severity, summary)
        if severity in ("CRITICAL", "WARNING"):
            _append_human_action(ts_iso, severity, summary, high_conf, xau)
        if severity == "CRITICAL":
            _write_critical_trigger(ts_iso, summary)
    else:
        # Heartbeat so a human / health check can see the scanner is alive and
        # the cycle ran clean.
        logger.info("[CYCLE] no alert - %s", summary)

    return {
        "ts": ts_iso,
        "severity": severity,
        "high_confidence": len(high_conf),
        "bluesky_total": len(signals),
        "adsb_anomaly": adsb_anomaly,
        "adsb_conflict_total": adsb_info["conflict_total"],
        "adsb_global_total": adsb_info["global_total"],
        "adsb_top_region": adsb_info["top_region"],
        "adsb_top_count": adsb_info["top_count"],
        "xau_spike": xau_spike,
        "xau": xau,
        "summary": summary,
        "reddit_watchlist_candidates": reddit_candidates,
    }


# ---------------------------------------------------------------------------
# Scheduling / loop
# ---------------------------------------------------------------------------
def _in_scan_window(dt: datetime) -> bool:
    """True between 22:00 and 08:00 ET (window wraps midnight)."""
    h = dt.hour
    return h >= SCAN_WINDOW_START_HOUR or h < SCAN_WINDOW_END_HOUR


def _guarded_cycle() -> "dict | None":
    """Run a cycle unless the market is open. Never raises - a failed cycle
    must not kill the daemon loop."""
    if is_market_hours():
        logger.info("market is open - skipping scan cycle (overnight scanner is off-hours only)")
        return None
    try:
        return run_scan_cycle()
    except Exception as e:
        logger.exception("scan cycle crashed (continuing): %s", e)
        return None


def _configure_logging() -> None:
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    # Avoid duplicate handlers if main() is re-entered (e.g. in tests).
    have_file = any(
        isinstance(h, logging.FileHandler)
        and getattr(h, "baseFilename", "") == os.path.abspath(LOG_PATH)
        for h in root.handlers
    )
    if not have_file:
        fh = logging.FileHandler(LOG_PATH, encoding="utf-8")
        fh.setFormatter(fmt)
        root.addHandler(fh)
    if not any(isinstance(h, logging.StreamHandler)
               and not isinstance(h, logging.FileHandler) for h in root.handlers):
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Overnight geopolitical macro scanner")
    parser.add_argument("--once", action="store_true",
                        help="run a single scan cycle and exit (for testing)")
    args = parser.parse_args(argv)

    _configure_logging()

    if args.once:
        logger.info("overnight_scanner: single-cycle run (--once)")
        _guarded_cycle()
        return 0

    logger.info("overnight_scanner: daemon start (interval %ds, window %02d:00-%02d:00 ET)",
                SCAN_INTERVAL_SECONDS, SCAN_WINDOW_START_HOUR, SCAN_WINDOW_END_HOUR)
    while True:
        if _in_scan_window(now_et()):
            _guarded_cycle()
        else:
            logger.debug("outside scan window - idle")
        time.sleep(SCAN_INTERVAL_SECONDS)


if __name__ == "__main__":
    raise SystemExit(main())
