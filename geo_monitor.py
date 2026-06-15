"""
geo_monitor.py — Consolidated geo / maritime intelligence daemon for BattureBot
================================================================================
A single always-on daemon that fuses three independent maritime / geopolitical
signal sources into one consolidated, near-real-time status file so the rest of
the system (Dispatch, the Rainmeter dashboard, macro scoring) never has to pull
anything by hand:

  1. Bluesky OSINT      — shipwreck75.bsky.social (primary, very active) and
                          faytuks.bsky.social (secondary). Deduplicated by CID.
  2. straits.live       — Strait-of-Hormuz crisis index, AIS dark-vessel gaps,
                          transit throughput, nuclear-deal odds (hormuz_sentinel).
  3. UKMTO              — government maritime warnings / advisories / attack
                          reports (ukmto_sentinel, Royal-Navy-hosted JSON API).

Every poll cycle (default 5 minutes) the daemon:
  * fetches all three sources (each fail-safe and independently degradable),
  * writes a consolidated snapshot to data/geo_status.json (atomic),
  * patches the GeoStatus block into the Rainmeter BattureData.inc,
  * routes alerts to logs/alerts.log on any of:
        - a new UKMTO advisory/warning,
        - a new keyword-matched ("material") Bluesky post,
        - a change in the Hormuz open/closed status,
  * logs its own health to logs/geo_monitor.log.

State (seen Bluesky CIDs, seen UKMTO incident ids, last Hormuz status) is
persisted to data/geo_monitor_state.json so a restart does not re-alert the
entire backlog.

Run:  python geo_monitor.py        (runs indefinitely; safe to kill / NSSM-manage)
Register as the NSSM service "BattureBot-GeoMonitor" via
tools/install_geomonitor_service.ps1 (one elevated run) for auto-restart.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

# Windows consoles / redirected stdout default to cp1252, which cannot encode the
# alert emoji or the smart-quotes/em-dashes in Bluesky posts. Force UTF-8 so the
# monitor never dies on a non-ASCII character.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

import bluesky_reader
import hormuz_sentinel
import ukmto_sentinel

# Telegram geo alerts are read from the shared log (the telegram_monitor runs
# as a separate async process and writes to logs/geo_alerts.log independently).
_GEO_ALERTS_LOG = Path(__file__).resolve().parent / "logs" / "geo_alerts.log"

# ── Paths ───────────────────────────────────────────────────────────────────
_REPO_ROOT = Path(__file__).resolve().parent
LOG_FILE = _REPO_ROOT / "logs" / "geo_monitor.log"
ALERTS_LOG = _REPO_ROOT / "logs" / "alerts.log"
STATUS_FILE = _REPO_ROOT / "data" / "geo_status.json"
STATE_FILE = _REPO_ROOT / "data" / "geo_monitor_state.json"

# ── Config ──────────────────────────────────────────────────────────────────
POLL_INTERVAL = 300  # seconds (5 minutes)
BLUESKY_ACCOUNTS = ["shipwreck75.bsky.social", "faytuks.bsky.social"]
# Force a live re-fetch each cycle (ttl < poll interval) while keeping the
# reader's stale-cache-on-error fallback.
BLUESKY_TTL = 240
ALERT_WINDOW_MIN = 30   # "recent" Bluesky keyword matches for the status file
ALERT_MAX_AGE_HOURS = 6  # only fire a GEO_ALERT for material posts this fresh
DEAL_WINDOW_HOURS = 12  # how far back to look for a deal/MoU mention
_SEEN_CAP = 1000        # bound the persisted seen-id sets

# Keywords that mark a Bluesky post as material (case-insensitive).
ALERT_KEYWORDS = [
    "iran", "hormuz", "hezbollah", "lebanon", "idf", "centcom",
    "ceasefire", "cease-fire", "brent", "wti", "blockade", "nuclear",
    "strike", "missile", "drone", "tanker", "ship incident", "uss",
    "deal collaps", "deal falling", "reject", "withdraw", "violation",
    "attack", "strait", "ukmto", "advisory", "mou", "escalat",
]

# Keywords used to extract a human-readable deal_status from recent posts.
DEAL_KEYWORDS = ["deal", "mou", "ceasefire", "cease-fire", "agreement",
                 "truce", "negotiat", "talks", "signed", "sign "]

# ── Logging ─────────────────────────────────────────────────────────────────
(_REPO_ROOT / "logs").mkdir(exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.handlers.RotatingFileHandler(
            LOG_FILE, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
        ),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger("geo_monitor")


# ─────────────────────────────────────────────────────────────────────────────
# State persistence
# ─────────────────────────────────────────────────────────────────────────────
def load_state() -> Dict:
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            d.setdefault("seen_cids", [])
            d.setdefault("seen_ukmto", [])
            d.setdefault("last_hormuz_open", None)
            return d
    except (OSError, json.JSONDecodeError):
        pass
    return {"seen_cids": [], "seen_ukmto": [], "last_hormuz_open": None}


def save_state(state: Dict) -> None:
    # Bound the seen-sets so the file never grows without limit.
    state["seen_cids"] = state.get("seen_cids", [])[-_SEEN_CAP:]
    state["seen_ukmto"] = state.get("seen_ukmto", [])[-_SEEN_CAP:]
    _atomic_write_json(STATE_FILE, state)


def _atomic_write_json(path: Path, obj: object) -> None:
    """Write JSON atomically (temp + os.replace) so readers never see a partial
    file. Both target and temp live in the same dir (data/), no OneDrive lock."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


# ─────────────────────────────────────────────────────────────────────────────
# Source fetchers (each fail-safe; record up/down)
# ─────────────────────────────────────────────────────────────────────────────
def fetch_bluesky_posts() -> List[Dict]:
    """Combined, CID-deduplicated posts from both monitored accounts, newest-first.

    Raises only if BOTH accounts return nothing AND an exception occurred — the
    caller treats an empty list as "source down" only when no account responded.
    """
    posts: List[Dict] = []
    seen_cids = set()
    any_ok = False
    for handle in BLUESKY_ACCOUNTS:
        try:
            tl = bluesky_reader.get_account_timeline(handle, limit=25, ttl_seconds=BLUESKY_TTL)
        except Exception as e:  # noqa: BLE001
            log.warning("bluesky fetch failed for %s: %s", handle, e)
            continue
        if tl:
            any_ok = True
        for p in tl:
            cid = p.get("cid") or p.get("uri") or ""
            if cid and cid in seen_cids:
                continue  # dedup by CID across both accounts
            if cid:
                seen_cids.add(cid)
            posts.append(p)
    posts.sort(key=lambda p: (p.get("created_ts") or 0), reverse=True)
    if not any_ok:
        raise RuntimeError("no Bluesky account responded")
    return posts


def is_material(text: str) -> bool:
    tl = (text or "").lower()
    return any(kw in tl for kw in ALERT_KEYWORDS)


def derive_deal_status(posts: List[Dict]) -> Optional[str]:
    """Most recent Bluesky post (within DEAL_WINDOW_HOURS) mentioning a deal /
    MoU / ceasefire, trimmed to a one-line summary. None if nothing found."""
    cutoff = time.time() - DEAL_WINDOW_HOURS * 3600
    for p in posts:  # posts are newest-first
        ts = p.get("created_ts")
        if ts is not None and ts < cutoff:
            break
        text = (p.get("text") or "").lower()
        if any(kw in text for kw in DEAL_KEYWORDS):
            return " ".join((p.get("text") or "").split())[:200]
    return None


def _read_recent_telegram_alerts(window_min: int = 30) -> List[str]:
    """Read recent GEO_ALERT lines from logs/geo_alerts.log written by the
    Telegram monitor. Returns alert lines from the last `window_min` minutes."""
    if not _GEO_ALERTS_LOG.exists():
        return []
    cutoff = time.time() - window_min * 60
    alerts: List[str] = []
    try:
        with open(_GEO_ALERTS_LOG, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if "[telegram:" not in line:
                    continue
                # Parse ISO timestamp at start of line
                ts_str = line[:20].strip()
                try:
                    ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00")).timestamp()
                    if ts >= cutoff:
                        alerts.append(line.strip())
                except (ValueError, OSError):
                    continue
    except OSError:
        pass
    return alerts[-20:]  # bound to avoid huge status payloads


# ─────────────────────────────────────────────────────────────────────────────
# Status assembly
# ─────────────────────────────────────────────────────────────────────────────
def build_geo_status() -> Dict:
    """Fetch all sources and assemble the consolidated geo_status dict.

    Each source is independently fail-safe; `sources_ok` / `sources_down`
    record which responded this cycle. `hormuz_open` is None when straits.live
    is unreachable (distinct from a confirmed open/closed).
    """
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    sources_ok: List[str] = []
    sources_down: List[str] = []

    # 1. Bluesky ---------------------------------------------------------------
    posts: List[Dict] = []
    try:
        posts = fetch_bluesky_posts()
        sources_ok.append("bluesky")
    except Exception as e:  # noqa: BLE001
        log.warning("bluesky source down: %s", e)
        sources_down.append("bluesky")

    cutoff = time.time() - ALERT_WINDOW_MIN * 60
    bluesky_alerts: List[str] = []
    for p in posts:
        ts = p.get("created_ts")
        if ts is None or ts < cutoff:
            continue
        if is_material(p.get("text", "")):
            handle = p.get("author_handle", "?")
            txt = " ".join((p.get("text") or "").split())[:200]
            bluesky_alerts.append(f"[{p.get('created_at', '')}] @{handle}: {txt}")

    bluesky_latest = None
    if posts:
        top = posts[0]
        bluesky_latest = {
            "ts": top.get("created_at", ""),
            "author": top.get("author_handle", ""),
            "text": " ".join((top.get("text") or "").split())[:300],
            "cid": top.get("cid", ""),
        }

    # 2. straits.live (Hormuz) -------------------------------------------------
    hormuz_open: Optional[bool] = None
    ais_gaps: Optional[int] = None
    verdict = None
    try:
        snap = hormuz_sentinel.fetch_hormuz_snapshot()
        if snap:
            verdict = snap.get("verdict")
            # verdict is "OPEN" / "CLOSED" / "RESTRICTED" / None
            if verdict == "OPEN":
                hormuz_open = True
            elif verdict in ("CLOSED", "RESTRICTED"):
                hormuz_open = False
            ais = hormuz_sentinel.fetch_ais_dark_count()
            if ais:
                ais_gaps = ais.get("dark_count")
            sources_ok.append("straits.live")
        else:
            sources_down.append("straits.live")
    except Exception as e:  # noqa: BLE001
        log.warning("straits.live source down: %s", e)
        sources_down.append("straits.live")

    # 3. UKMTO -----------------------------------------------------------------
    ukmto_active = False
    latest_advisory = None
    ukmto_latest_id = None
    try:
        u = ukmto_sentinel.get_status()
        if u.get("ok"):
            sources_ok.append("ukmto")
            ukmto_active = bool(u.get("advisory_active"))
            latest = u.get("latest")
            if latest:
                latest_advisory = latest.get("headline")
                ukmto_latest_id = f"{latest.get('headline','')}|{latest.get('ts','')}"
        else:
            sources_down.append("ukmto")
    except Exception as e:  # noqa: BLE001
        log.warning("ukmto source down: %s", e)
        sources_down.append("ukmto")

    deal_status = derive_deal_status(posts) or "unknown"

    # 4. Telegram (reads recent alerts from the independently-running monitor) --
    telegram_alerts = _read_recent_telegram_alerts(window_min=ALERT_WINDOW_MIN)
    telegram_ok = False
    try:
        tg_state_path = _REPO_ROOT / "data" / "telegram_monitor_state.json"
        if tg_state_path.exists():
            import os as _os
            age_min = (time.time() - _os.path.getmtime(tg_state_path)) / 60
            if age_min < 10:  # state file updated within 10 min = running
                telegram_ok = True
    except OSError:
        pass
    if telegram_ok:
        sources_ok.append("telegram")
    # Don't mark as "down" if never configured — absence is expected pre-setup

    # ── Signal-health heartbeat for the daemon itself ──────────────────────
    # Individual sub-sources (bluesky, hormuz, ukmto) register their own
    # health via their modules. This registers the composite daemon cycle so
    # the dashboard can see whether geo_monitor is running at all.
    try:
        import signal_health as _sh
        if sources_down:
            _sh.update_signal_health(
                "geo_monitor", "error",
                f"sources down: {', '.join(sources_down)}"
            )
        else:
            _sh.update_signal_health("geo_monitor", "ok")
    except Exception:
        pass  # signal_health unavailable — degrade silently

    status = {
        "ts": now,
        "hormuz_open": hormuz_open,
        "hormuz_verdict": verdict,
        "ukmto_advisory_active": ukmto_active,
        "latest_advisory": latest_advisory,
        "ais_gaps": ais_gaps,
        "bluesky_latest": bluesky_latest,
        "bluesky_alerts": bluesky_alerts,
        "telegram_alerts": telegram_alerts,
        "deal_status": deal_status,
        "sources_ok": sources_ok,
        "sources_down": sources_down,
        # internal carryover (not part of the public contract but harmless):
        "_ukmto_latest_id": ukmto_latest_id,
        "_posts": posts,
    }
    return status


# ─────────────────────────────────────────────────────────────────────────────
# Alert routing
# ─────────────────────────────────────────────────────────────────────────────
def write_alert(kind: str, message: str) -> None:
    ts = datetime.now(timezone.utc).isoformat()
    line = f"{ts} {kind} {message}"
    log.warning("ALERT %s", line)
    try:
        with open(ALERTS_LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError as e:
        log.error("failed to write alerts.log: %s", e)


def route_alerts(status: Dict, state: Dict) -> int:
    """Emit alerts for new material events and update `state`. Returns alert count."""
    n = 0
    seen_cids = set(state.get("seen_cids", []))
    seen_ukmto = set(state.get("seen_ukmto", []))

    # (a) New material Bluesky posts (unseen CID, recent only) ----------------
    # Recency guard: an unseen CID is necessary but not sufficient — on a fresh
    # install (or after a long outage) the timeline backlog is all "unseen", so
    # we only alert posts within ALERT_MAX_AGE_HOURS. Old posts still get their
    # CIDs recorded so they never alert later.
    age_cutoff = time.time() - ALERT_MAX_AGE_HOURS * 3600
    for p in status.get("_posts", []):
        cid = p.get("cid") or p.get("uri") or ""
        if not cid or cid in seen_cids:
            continue
        seen_cids.add(cid)
        ts = p.get("created_ts")
        if ts is not None and ts < age_cutoff:
            continue  # backlog — recorded as seen, not alerted
        if is_material(p.get("text", "")):
            handle = p.get("author_handle", "?")
            txt = " ".join((p.get("text") or "").split())[:400]
            write_alert("GEO_ALERT", f"[{p.get('created_at','')}] @{handle} — {txt}")
            n += 1

    # (b) New UKMTO advisory ---------------------------------------------------
    uid = status.get("_ukmto_latest_id")
    if uid and uid not in seen_ukmto:
        seen_ukmto.add(uid)
        # Only alert if we had prior state (avoid alerting the whole backlog on
        # a fresh install — the first run just seeds the baseline).
        if state.get("seen_ukmto"):
            write_alert("UKMTO_ADVISORY", status.get("latest_advisory") or uid)
            n += 1

    # (c) Hormuz open/closed change -------------------------------------------
    cur = status.get("hormuz_open")
    last = state.get("last_hormuz_open")
    if cur is not None and last is not None and cur != last:
        write_alert(
            "HORMUZ_STATUS_CHANGE",
            f"Strait of Hormuz {'OPENED' if cur else 'CLOSED'} "
            f"(verdict={status.get('hormuz_verdict')})",
        )
        n += 1
    if cur is not None:
        state["last_hormuz_open"] = cur

    state["seen_cids"] = list(seen_cids)
    state["seen_ukmto"] = list(seen_ukmto)
    return n


# ─────────────────────────────────────────────────────────────────────────────
# Persist outputs
# ─────────────────────────────────────────────────────────────────────────────
def persist_status(status: Dict) -> None:
    """Write the public geo_status.json (sans internal keys) and patch the INC."""
    public = {k: v for k, v in status.items() if not k.startswith("_")}
    _atomic_write_json(STATUS_FILE, public)
    try:
        from tools.batture_data_writer import write_geo_status_to_inc
        write_geo_status_to_inc(public)
    except Exception as e:  # noqa: BLE001
        log.debug("INC patch skipped: %s", e)


def run_cycle(state: Dict) -> Dict:
    """One full poll cycle: fetch → route alerts → persist. Returns the status."""
    status = build_geo_status()
    alerts_fired = route_alerts(status, state)
    persist_status(status)
    save_state(state)
    log.info(
        "cycle ok | hormuz_open=%s ukmto_active=%s ais_gaps=%s alerts_fired=%d "
        "bsky_recent=%d sources_ok=%s down=%s",
        status.get("hormuz_open"), status.get("ukmto_advisory_active"),
        status.get("ais_gaps"), alerts_fired, len(status.get("bluesky_alerts", [])),
        ",".join(status.get("sources_ok", [])) or "-",
        ",".join(status.get("sources_down", [])) or "-",
    )
    return status


def main() -> None:
    log.info("geo_monitor daemon starting | poll=%ds accounts=%s",
             POLL_INTERVAL, ",".join(BLUESKY_ACCOUNTS))
    state = load_state()
    while True:
        try:
            run_cycle(state)
        except Exception as e:  # noqa: BLE001 — a cycle must never kill the daemon
            log.exception("cycle error (continuing): %s", e)
        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    main()
