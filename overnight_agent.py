"""
overnight_agent.py — BattureBot off-peak research daemon.

Runs continuously alongside (or instead of) swing_trading_bot_v2.py during
market-closed hours.  During overnight it does research, not trading.

Mode schedule (all times America/New_York):
  09:25–09:30  pre_market_prep   — warm up scoring cache, load overnight queue
  09:30–16:00  market_hours      — yields to live bot; agent sleeps lightly
  16:00–22:00  after_hours       — light housekeeping; extended sleep intervals
  22:00–06:00  off_peak          — full overnight research loop

Hard rules (inherited from CLAUDE.md):
  - NEVER modify config.py or live order paths
  - NEVER place, cancel, or modify orders
  - NEVER add tickers to watchlist.json directly; proposals go to agent_night_queue.md
  - All research output tagged PENDING_REVIEW in agent_night_queue.md
  - No Twitter/X; Bluesky (bluesky_reader.py) + Reddit (reddit_scanner.py) only

Usage:
    python overnight_agent.py            # run the daemon
    python overnight_agent.py --once     # run one overnight cycle and exit (CI/testing)
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

# ── repo-root on sys.path ────────────────────────────────────────────────────
_REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

# ── logging ──────────────────────────────────────────────────────────────────
_LOG_PATH = os.path.join(_REPO_ROOT, "overnight_agent.log")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler(_LOG_PATH, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("overnight_agent")

# ── dashboard heartbeat ──────────────────────────────────────────────────────
try:
    from tools.batture_data_writer import write_batture_data_inc as _write_dashboard
except ImportError:
    def _write_dashboard(positions=None, equity=None, bot_name="OVERNIGHT"):  # type: ignore[misc]
        pass

# ── path constants ────────────────────────────────────────────────────────────
_WATCHLIST_PATH      = os.path.join(_REPO_ROOT, "watchlist.json")
_NIGHT_QUEUE_PATH    = os.path.join(_REPO_ROOT, "agents", "agent_night_queue.md")
_COWORK_LOG_PATH     = os.path.join(_REPO_ROOT, "agents", "agent_cowork_log.md")
_DATA_DIR            = os.path.join(_REPO_ROOT, "data")
_LOGS_DIR            = os.path.join(_REPO_ROOT, "logs")
# Scan telemetry goes to its own file; equity_log.csv is owned by
# performance_tracker.append_equity_snapshot and must stay clean.
_SCAN_TELEMETRY_PATH = os.path.join(_LOGS_DIR, "scan_telemetry.csv")

# ── sleep intervals (seconds) ─────────────────────────────────────────────────
_SLEEP_MARKET_HOURS  = 120    # light sleep while live bot owns the session
_SLEEP_AFTER_HOURS   = 300    # 5-min ticks during after-hours window
_SLEEP_OFF_PEAK      = 900    # 15-min research ticks overnight
_SLEEP_PRE_MARKET    = 30     # tight loop during pre-market prep window

# Minimum seconds between market-gated macro/geo signal refreshes. Throttles the
# refresh so the loop ticking every ~2 min during market_hours never hammers the
# upstream APIs; ~5 min aligns with the source cache TTLs.
_SIGNAL_REFRESH_INTERVAL = 300

# ── Bluesky symbol-scan keywords ─────────────────────────────────────────────
_BLUESKY_FINANCE_HANDLES: List[str] = [
    "barrons.bsky.social",
    "wsj.com",
    "ft.com",
    "bloomberg.bsky.social",
]

# Persisted credibility data: known handles + their discovery provenance.
# Never auto-granted signal access; all additions are PENDING_REVIEW.
_CREDIBILITY_DB_PATH = os.path.join(_DATA_DIR, "bluesky_credible_accounts.json")

# AT Protocol public API base (unauthenticated, read-only)
_BSKY_API_BASE = "https://api.bsky.app/xrpc"  # canonical AppView; `public.` alias WAF-blocks searchPosts (2026-06)
_BSKY_USER_AGENT = "BattureBot/1.0 credibility-discovery (no-auth)"
_BSKY_HTTP_TIMEOUT = 12


# ── helpers ───────────────────────────────────────────────────────────────────

def _now_et_str() -> str:
    """ISO-8601 timestamp in ET (best-effort)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/New_York")).isoformat()
    except Exception:
        return datetime.now().isoformat()


def _load_watchlist_symbols() -> List[str]:
    """Return the list of symbols from watchlist.json.  Returns [] on error."""
    try:
        with open(_WATCHLIST_PATH, encoding="utf-8") as fh:
            wl = json.load(fh)
        return [str(s).upper() for s in wl.get("symbols", []) if s]
    except Exception as exc:
        logger.warning(f"Could not load watchlist.json: {exc}")
        return []


def _append_night_queue(entry: str) -> None:
    """Append *entry* to agent_night_queue.md with a PENDING_REVIEW tag."""
    os.makedirs(os.path.dirname(_NIGHT_QUEUE_PATH), exist_ok=True)
    timestamp = _now_et_str()
    block = f"\n---\n<!-- PENDING_REVIEW | {timestamp} -->\n{entry}\n"
    try:
        with open(_NIGHT_QUEUE_PATH, "a", encoding="utf-8") as fh:
            fh.write(block)
        logger.debug(f"Appended to night queue: {len(entry)} chars")
    except Exception as exc:
        logger.error(f"Failed to write night queue: {exc}")


def _append_cowork_log(entry: str) -> None:
    """Append *entry* to agents/agent_cowork_log.md."""
    os.makedirs(os.path.dirname(_COWORK_LOG_PATH), exist_ok=True)
    timestamp = _now_et_str()
    block = f"\n---\n### overnight_agent | {timestamp}\n{entry}\n"
    try:
        with open(_COWORK_LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(block)
    except Exception as exc:
        logger.error(f"Failed to write cowork log: {exc}")


def _append_scan_telemetry(record: Dict[str, Any]) -> None:
    """Append one CSV row to logs/scan_telemetry.csv (overnight cycle metrics).

    Writes the header on first call (file absent or empty).
    This function must NOT write to data/equity_log.csv — that file is owned
    exclusively by performance_tracker.append_equity_snapshot and is read by
    compute_sharpe().  Mixing scan telemetry into it corrupts the Sharpe series.
    """
    os.makedirs(_LOGS_DIR, exist_ok=True)
    write_header = not os.path.exists(_SCAN_TELEMETRY_PATH) or \
                   os.path.getsize(_SCAN_TELEMETRY_PATH) == 0
    try:
        import csv
        with open(_SCAN_TELEMETRY_PATH, "a", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(record.keys()))
            if write_header:
                writer.writeheader()
            writer.writerow(record)
    except Exception as exc:
        logger.warning(f"scan_telemetry append failed: {exc}")


# ── market-mode detection (delegates to batture_time) ────────────────────────

def _current_mode() -> str:
    """Return 'market_hours' | 'off_peak' | 'after_hours' | 'pre_market_prep'."""
    try:
        from batture_time import now_et, is_market_hours, is_off_peak
        now = now_et()
        t = now.time()
        from datetime import time as dtime
        # Pre-market prep window: 09:25–09:30 on weekdays
        if (
            now.weekday() < 5
            and dtime(9, 25) <= t < dtime(9, 30)
        ):
            return "pre_market_prep"
        if is_market_hours(now):
            return "market_hours"
        if is_off_peak(now):
            return "off_peak"
        return "after_hours"
    except ImportError:
        # Fallback if batture_time not available
        logger.warning("batture_time not importable; defaulting to off_peak")
        return "off_peak"


# ── overnight research tasks ──────────────────────────────────────────────────

def _rescore_watchlist() -> List[Dict[str, Any]]:
    """Re-score watchlist symbols using available signals.

    Intentionally lightweight: loads Stooq/yfinance data via the existing
    morning_scan module.  Skips symbols that fail gracefully.

    Returns a list of {symbol, score, reason} dicts for strong setups.
    """
    symbols = _load_watchlist_symbols()
    if not symbols:
        logger.info("rescore: watchlist empty or unreadable; skipping")
        return []

    strong_setups: List[Dict[str, Any]] = []

    try:
        import morning_scan  # uses Stooq + yfinance; no Alpaca calls
        for sym in symbols:
            try:
                result = morning_scan.score_symbol(sym)  # may not exist on all versions
                if isinstance(result, dict) and result.get("score", 0) >= 7.5:
                    strong_setups.append(result)
                    logger.info(f"rescore: {sym} score={result.get('score'):.2f} STRONG")
            except AttributeError:
                # morning_scan.score_symbol not available in this version; skip
                break
            except Exception as exc:
                logger.debug(f"rescore: {sym} failed: {exc}")
    except ImportError:
        logger.info("rescore: morning_scan not importable; skipping re-score")

    return strong_setups


def _scan_reddit(symbols: List[str]) -> List[Dict[str, Any]]:
    """Run reddit_scanner on watchlist symbols; flag high-mention tickers."""
    if not symbols:
        return []
    spikes: List[Dict[str, Any]] = []
    try:
        import reddit_scanner
        for sym in symbols:
            try:
                result = reddit_scanner.fetch_reddit_signals(sym)
                wmc = result.get("weighted_mention_count", 0)
                m24 = result.get("mention_24h", 0)
                vel = result.get("velocity_ratio", 0)
                if wmc > 10 or m24 > 5 or vel > 0.5:
                    result["_alert"] = (
                        f"weighted_mention_count={wmc:.1f} "
                        f"mention_24h={m24} velocity={vel:.2f}"
                    )
                    spikes.append(result)
                    logger.info(
                        f"reddit_scan: {sym} SPIKE — {result['_alert']}"
                    )
            except Exception as exc:
                logger.debug(f"reddit_scan: {sym} error: {exc}")
    except ImportError:
        logger.warning("reddit_scanner not importable; skipping Reddit scan")
    return spikes


def _symbols_pending_review_in_night_queue() -> List[str]:
    """Extract ticker symbols from PENDING_REVIEW entries in agent_night_queue.md.

    Matches bold tickers (e.g. **NVDA**) and bare-line tickers ($NVDA, NVDA:).
    Returns a deduplicated upper-cased list.  Returns [] if the queue is missing.
    """
    try:
        with open(_NIGHT_QUEUE_PATH, encoding="utf-8") as fh:
            content = fh.read()
    except FileNotFoundError:
        return []
    except Exception as exc:
        logger.warning(f"night queue read failed: {exc}")
        return []

    # Only consider blocks that contain PENDING_REVIEW
    if "PENDING_REVIEW" not in content:
        return []

    import re
    found = set()
    # Bolded **TICKER** (1–5 caps, optional digits)
    for m in re.finditer(r"\*\*([A-Z]{1,5}[A-Z0-9]{0,4})\*\*", content):
        found.add(m.group(1))
    # $TICKER or bare TICKER followed by space/colon at line start
    for m in re.finditer(r"(?:^|\s)\$([A-Z]{1,5}[A-Z0-9]{0,4})\b", content):
        found.add(m.group(1))

    # Strip common false-positive shouty words
    noise = {
        "PENDING", "REVIEW", "BEGIN", "END", "TODO", "NOTE", "READ",
        "OK", "USD", "ET", "UTC", "API", "URL", "HTML", "JSON", "CSV",
        "MD", "PY", "ATM", "OTM", "ITM", "IV", "PT", "YTD", "RV",
        "WSB", "AI", "ML", "BB",
    }
    return sorted(found - noise)


def _scan_pre_earnings(symbols: List[str]) -> List[Dict[str, Any]]:
    """Run the pre-earnings detectors on each symbol and return flagged results.

    The scanner itself has graceful network fallback for every detector, so a
    network outage on one ticker won't abort the loop.
    """
    if not symbols:
        return []
    flagged: List[Dict[str, Any]] = []
    try:
        import pre_earnings_scanner
    except ImportError as exc:
        logger.warning(f"pre_earnings_scanner not importable: {exc}")
        return []
    for sym in symbols:
        try:
            result = pre_earnings_scanner.scan_pre_earnings_signals(sym)
            if result.get("any_flag"):
                flagged.append(result)
                logger.info(f"pre_earnings: {sym} FLAGGED — {result.get('recommendation')}")
            else:
                logger.debug(f"pre_earnings: {sym} no signal")
        except Exception as exc:
            logger.debug(f"pre_earnings: {sym} scan error: {exc}")
    return flagged


def _queue_pre_earnings_signals(results: List[Dict[str, Any]]) -> None:
    """Append PENDING_REVIEW entries for each flagged ticker to the night queue."""
    if not results:
        return

    # C-P-068: Dedup — skip append when detection set is unchanged from last write.
    # Prevents the 120x identical block growth seen in agent_night_queue.md.
    import hashlib as _hashlib
    _detection_key = "|".join(
        f"{r.get('symbol', '?')}:{r.get('recommendation', '?')}"
        for r in sorted(results, key=lambda r: r.get("symbol", ""))
    )
    _content_hash = _hashlib.md5(_detection_key.encode()).hexdigest()
    _HASH_PATH = os.path.join(_REPO_ROOT, "data", "pre_earnings_last_hash.txt")
    try:
        if os.path.exists(_HASH_PATH):
            with open(_HASH_PATH) as _fh:
                if _fh.read().strip() == _content_hash:
                    logger.debug("pre_earnings: detection set unchanged — skipping append")
                    return
    except Exception:
        pass
    try:
        with open(_HASH_PATH, "w") as _fh:
            _fh.write(_content_hash)
    except Exception:
        pass

    lines: List[str] = [
        "## Pre-Earnings Signal Surfacing",
        f"Generated: {_now_et_str()}",
        "",
        "_Detection-only signals — these flag candidates worth scoring, not trades._",
        "",
    ]
    for r in results:
        sym       = r.get("symbol", "?")
        iv        = r.get("iv_spike", {})
        analyst   = r.get("analyst_cluster", {})
        sentiment = r.get("sentiment_divergence", {})
        triggered = []
        if iv.get("flag"):
            triggered.append(
                f"IV spike (iv={iv.get('iv_current', 0):.3f} vs proxy={iv.get('iv_52w_high', 0):.3f}, "
                f"breach={iv.get('breach_pct', 0):.1f}%)"
            )
        if analyst.get("flag"):
            triggered.append(
                f"analyst cluster ({analyst.get('upgrade_count', 0)} raises, "
                f"max PT raise={analyst.get('max_pt_raise_pct', 0):.1f}%)"
            )
        if sentiment.get("flag"):
            triggered.append(
                f"sentiment divergence (ytd={sentiment.get('ytd_return', 0):.1%}, "
                f"reddit={sentiment.get('reddit_sentiment', '?')})"
            )

        lines.append(f"- **{sym}** → {r.get('recommendation', 'SURFACE_TO_WATCHLIST')}")
        for t in triggered:
            lines.append(f"  - {t}")

    lines.append("")
    lines.append("_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._")
    _append_night_queue("\n".join(lines))


def _scan_bluesky(symbols: List[str]) -> List[Dict[str, Any]]:
    """Search Bluesky for posts mentioning watchlist symbols.

    Bluesky is the ONLY social platform besides Reddit in this system.
    No Twitter/X path exists or will be added.
    """
    if not symbols:
        return []
    hits: List[Dict[str, Any]] = []
    try:
        import bluesky_reader
        for sym in symbols[:20]:  # cap at 20 to keep overnight footprint low
            try:
                posts = bluesky_reader.search_posts(sym, limit=10, ttl_seconds=3600)
                if posts:
                    hits.append({"symbol": sym, "bluesky_posts": posts})
                    logger.info(f"bluesky_scan: {sym} — {len(posts)} posts found")
            except Exception as exc:
                logger.debug(f"bluesky_scan: {sym} error: {exc}")
    except ImportError:
        logger.info("bluesky_reader not importable; skipping Bluesky scan")
    return hits


def _queue_strong_pre_market_signals(
    rescore_results: List[Dict[str, Any]],
    reddit_spikes: List[Dict[str, Any]],
    bluesky_hits: List[Dict[str, Any]],
) -> None:
    """Write strong overnight findings to agent_night_queue.md."""
    if not rescore_results and not reddit_spikes and not bluesky_hits:
        return

    lines: List[str] = [
        "## Overnight Research Cycle",
        f"Generated: {_now_et_str()}",
        "",
    ]

    if rescore_results:
        lines.append("### Strong Score Setups (>= 7.5)")
        for r in rescore_results:
            sym   = r.get("symbol", "?")
            score = r.get("score", 0)
            reason = r.get("reason", "")
            lines.append(f"- **{sym}** score={score:.2f}  {reason}")
        lines.append("")

    if reddit_spikes:
        lines.append("### Reddit Mention Spikes")
        for r in reddit_spikes:
            sym   = r.get("symbol", "?")
            alert = r.get("_alert", "")
            lines.append(f"- **{sym}**  {alert}")
            tops = r.get("top_posts", [])[:2]
            for p in tops:
                lines.append(f"  - [{p.get('title','')[:80]}]({p.get('url','')})")
        lines.append("")

    if bluesky_hits:
        lines.append("### Bluesky Mentions")
        for h in bluesky_hits:
            sym   = h.get("symbol", "?")
            posts = h.get("bluesky_posts", [])
            lines.append(f"- **{sym}**  {len(posts)} post(s)")
            for p in posts[:2]:
                lines.append(f"  - {p.get('text','')[:100]}")
        lines.append("")

    lines.append("_All entries are PENDING_REVIEW — coordinator must approve before any action._")
    _append_night_queue("\n".join(lines))


def _pre_market_prep() -> None:
    """Pre-market preparation (09:25–09:30 ET).

    - Loads the overnight queue for review
    - Attempts to warm up the trade_decider scoring cache
    """
    logger.info("=== PRE-MARKET PREP (09:25 ET) ===")
    _append_cowork_log("Pre-market prep started.")

    # Summarise how many PENDING_REVIEW items are waiting
    try:
        with open(_NIGHT_QUEUE_PATH, encoding="utf-8") as fh:
            content = fh.read()
        pending_count = content.count("PENDING_REVIEW")
        logger.info(f"pre_market_prep: {pending_count} PENDING_REVIEW item(s) in night queue")
        _append_cowork_log(f"Night queue: {pending_count} PENDING_REVIEW items awaiting review.")
    except FileNotFoundError:
        logger.info("pre_market_prep: night queue file not found (no overnight entries)")

    # Warm up trade_decider module (import triggers no side effects)
    try:
        import trade_decider  # noqa: F401
        logger.info("pre_market_prep: trade_decider imported successfully (cache warm)")
    except ImportError as exc:
        logger.warning(f"pre_market_prep: trade_decider import failed: {exc}")

    logger.info("=== PRE-MARKET PREP COMPLETE ===")


# ── Bluesky credibility discovery ────────────────────────────────────────────
#
# Two discovery mechanisms, both PENDING_REVIEW only:
#
# 1. Follow-graph breadcrumbing (one hop)
#    When we have a confirmed-credible handle, we fetch their "follows" list
#    via the AT Protocol public API.  Any handle in that list that is NOT
#    already in our credibility DB is queued for review.  We go one hop out
#    only -- no recursive crawling.
#
# 2. Starter packs
#    Bluesky starter packs are curated account lists around a topic.
#    For each known-credible handle we fetch the starter packs they have
#    created (getActorStarterPacks).  Members of those packs that are unknown
#    to our DB are also queued as candidate credibles.
#
# Neither mechanism grants credibility automatically.  All surfaced accounts
# land in agent_night_queue.md as PENDING_REVIEW.
# ─────────────────────────────────────────────────────────────────────────────


def _bsky_api_get(method: str, params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Call one AT Protocol lexicon method on the public Bluesky API.

    Returns parsed JSON dict or None on error.  Never raises.
    """
    import urllib.parse as _up
    import urllib.request as _ur
    import urllib.error as _ue
    qs = _up.urlencode(params)
    url = f"{_BSKY_API_BASE}/{method}?{qs}"
    req = _ur.Request(url, headers={"User-Agent": _BSKY_USER_AGENT})
    try:
        with _ur.urlopen(req, timeout=_BSKY_HTTP_TIMEOUT) as resp:
            return json.loads(resp.read())
    except _ue.HTTPError as exc:
        logger.debug(f"_bsky_api_get {method}: HTTP {exc.code}")
    except Exception as exc:
        logger.debug(f"_bsky_api_get {method}: {exc}")
    return None


def _load_credibility_db() -> Dict[str, Any]:
    """Load the persisted credibility database from disk.  Returns {} if absent."""
    try:
        with open(_CREDIBILITY_DB_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return {}
    except Exception as exc:
        logger.warning(f"credibility DB load error: {exc}")
        return {}


def _save_credibility_db(db: Dict[str, Any]) -> None:
    """Persist the credibility database to disk."""
    os.makedirs(_DATA_DIR, exist_ok=True)
    try:
        with open(_CREDIBILITY_DB_PATH, "w", encoding="utf-8") as fh:
            json.dump(db, fh, indent=2, default=str)
    except Exception as exc:
        logger.error(f"credibility DB save error: {exc}")


def _get_account_follows(handle: str, limit: int = 50) -> List[str]:
    """Return the first *limit* handles that *handle* follows (one-hop).

    Uses app.bsky.graph.getFollows (public, unauthenticated).
    Returns [] on error.
    """
    data = _bsky_api_get("app.bsky.graph.getFollows", {"actor": handle, "limit": limit})
    if not data:
        return []
    follows = data.get("follows", [])
    return [
        f.get("handle", "")
        for f in follows
        if isinstance(f, dict) and f.get("handle")
    ]


def _get_actor_starter_packs(handle: str) -> List[Dict[str, Any]]:
    """Return starter packs created by *handle*.

    Uses app.bsky.graph.getActorStarterPacks (public).
    Returns [] on error.
    """
    data = _bsky_api_get(
        "app.bsky.graph.getActorStarterPacks", {"actor": handle, "limit": 25}
    )
    if not data:
        return []
    return [sp for sp in data.get("starterPacks", []) if isinstance(sp, dict)]


def _get_starter_pack_members(pack_uri: str) -> List[str]:
    """Return handles of all accounts in a starter pack identified by *pack_uri*.

    Uses app.bsky.graph.getStarterPack (public).
    Returns [] on error.
    """
    data = _bsky_api_get("app.bsky.graph.getStarterPack", {"starterPack": pack_uri})
    if not data:
        return []
    sp = data.get("starterPack", {})
    list_items = sp.get("list", {}).get("items", [])
    handles: List[str] = []
    for item in list_items:
        subject = item.get("subject", {})
        handle = subject.get("handle", "")
        if handle:
            handles.append(handle)
    return handles


def _discover_bluesky_credibles(seed_handles: List[str]) -> List[Dict[str, Any]]:
    """Discover candidate-credible Bluesky accounts via two mechanisms.

    1. Follow-graph breadcrumbing (one hop from each seed handle)
    2. Starter pack membership (packs created by each seed handle)

    Returns a list of discovery records for new, previously-unknown handles.
    These are PENDING_REVIEW only — never auto-added to the signal feed.

    Parameters
    ----------
    seed_handles : list[str]
        Handles already considered credible (the starting set).

    Returns
    -------
    list[dict]
        Each dict has:
          handle        : str
          discovery_via : str   ("follow_graph" or "starter_pack")
          source_handle : str   (which seed led to this discovery)
          pack_name     : str   (only for starter_pack discoveries)
          discovered_at : str   (ISO-8601 UTC)
    """
    db = _load_credibility_db()
    known_handles = set(db.keys()) | set(seed_handles)
    discoveries: List[Dict[str, Any]] = []
    ts = _now_et_str()

    for seed in seed_handles:
        logger.info(f"credibility_discovery: processing seed handle '{seed}'")

        # ── mechanism 1: follow-graph (one hop) ──────────────────────────────
        follows = _get_account_follows(seed, limit=50)
        for handle in follows:
            if handle and handle not in known_handles:
                known_handles.add(handle)
                discoveries.append({
                    "handle":        handle,
                    "discovery_via": "follow_graph",
                    "source_handle": seed,
                    "pack_name":     "",
                    "discovered_at": ts,
                })
        time.sleep(0.5)  # courtesy delay between API calls

        # ── mechanism 2: starter packs created by this seed ──────────────────
        packs = _get_actor_starter_packs(seed)
        for pack in packs:
            pack_uri  = pack.get("uri", "")
            pack_name = (
                pack.get("record", {}).get("name", "")
                or pack.get("name", "")
                or pack_uri
            )
            if not pack_uri:
                continue

            # ── queue the pack curator for independent credibility review ──
            curator_handle = (pack.get("creator") or {}).get("handle", "")
            if curator_handle and curator_handle not in known_handles:
                known_handles.add(curator_handle)
                discoveries.append({
                    "handle":        curator_handle,
                    "discovery_via": "starter_pack_curator",
                    "source_handle": seed,
                    "pack_name":     pack_name,
                    "discovered_at": ts,
                })

            members = _get_starter_pack_members(pack_uri)
            for handle in members:
                if handle and handle not in known_handles:
                    known_handles.add(handle)
                    discoveries.append({
                        "handle":        handle,
                        "discovery_via": "starter_pack",
                        "source_handle": seed,
                        "pack_name":     pack_name,
                        "discovered_at": ts,
                    })
            time.sleep(0.5)

    # Persist new discoveries to the DB (marked pending, not credible)
    for rec in discoveries:
        db[rec["handle"]] = {
            "status":        "PENDING_REVIEW",
            "discovery_via": rec["discovery_via"],
            "source_handle": rec["source_handle"],
            "pack_name":     rec["pack_name"],
            "discovered_at": rec["discovered_at"],
        }
    if discoveries:
        _save_credibility_db(db)
        logger.info(
            f"credibility_discovery: {len(discoveries)} new candidate(s) queued "
            f"PENDING_REVIEW (from {len(seed_handles)} seed handles)"
        )

    return discoveries


def _queue_credibility_discoveries(discoveries: List[Dict[str, Any]]) -> None:
    """Write credibility discovery results to agent_night_queue.md as PENDING_REVIEW."""
    if not discoveries:
        return

    follow_graph    = [d for d in discoveries if d["discovery_via"] == "follow_graph"]
    starter_pack    = [d for d in discoveries if d["discovery_via"] == "starter_pack"]
    pack_curators   = [d for d in discoveries if d["discovery_via"] == "starter_pack_curator"]

    lines: List[str] = [
        "## Bluesky Credibility Discovery",
        f"Generated: {_now_et_str()}",
        "",
        "_All entries are PENDING_REVIEW. Coordinator must evaluate before any handle is added to signal feeds._",
        "",
    ]

    if follow_graph:
        lines.append(f"### Follow-Graph (one hop) — {len(follow_graph)} new candidate(s)")
        for d in follow_graph[:20]:  # cap display at 20
            lines.append(f"- `{d['handle']}` (follows `{d['source_handle']}`)")
        if len(follow_graph) > 20:
            lines.append(f"  ... and {len(follow_graph) - 20} more (see bluesky_credible_accounts.json)")
        lines.append("")

    if pack_curators:
        lines.append(f"### Starter Pack Curators — {len(pack_curators)} new candidate(s)")
        lines.append("_Pack curation is discovery only; curators must establish credibility independently._")
        for d in pack_curators:
            lines.append(
                f"- `{d['handle']}` (curated \"{d['pack_name']}\" discovered via `{d['source_handle']}`)"
            )
        lines.append("")

    if starter_pack:
        lines.append(f"### Starter Pack Members — {len(starter_pack)} new candidate(s)")
        # Group by pack for readability
        by_pack: Dict[str, List[str]] = {}
        for d in starter_pack:
            key = f"{d['pack_name']} (via `{d['source_handle']}`)"
            by_pack.setdefault(key, []).append(d["handle"])
        for pack_label, handles in by_pack.items():
            lines.append(f"**{pack_label}**")
            for h in handles[:10]:
                lines.append(f"  - `{h}`")
            if len(handles) > 10:
                lines.append(f"  ... and {len(handles) - 10} more")
        lines.append("")

    lines.append(
        "To grant credibility: edit `data/bluesky_credible_accounts.json` and change "
        "`status` from `PENDING_REVIEW` to `credible`.  Coordinator approval required."
    )
    _append_night_queue("\n".join(lines))


# ── night-queue execution ────────────────────────────────────────────────────

def _refresh_macro_signals() -> None:
    """Refresh EIA, AIS, Polymarket, Reddit, and Kpler signal caches.

    Driven by the market-gated refresh at the top of run_overnight_loop
    (batture_time.signals_should_refresh) so caches stay fresh whenever ANY
    market is open or opening within 30 min — Sun 16:30 → Fri 20:00 ET — not
    only during the US after-hours/off-peak windows.  Each fetcher has its own
    TTL guard — if the cache is still warm the call is a cheap no-op.  Any
    individual failure is logged and swallowed; this function must never crash
    the overnight daemon.

    Fetchers called (all respect their own TTLs):
      macro_sentinel  : fetch_eia_energy, fetch_ais_anomalies,
                        fetch_reddit_trading_sentiment, fetch_reddit_conflict_signals
      polymarket      : data_sources.polymarket_fetcher.get_macro_signals
      kpler_blog      : data_sources.kpler_blog_signal.fetch_kpler_blog_signals
      macro_research  : data_sources.macro_research_fetcher.fetch_macro_research
                        (institutional research RSS — LPL + FRED; 24h cache)
    """
    import importlib

    _REFRESH_TARGETS = [
        ("EIA energy",          "macro_sentinel",                    "fetch_eia_energy"),
        ("AIS anomalies",       "macro_sentinel",                    "fetch_ais_anomalies"),
        ("Reddit trading",      "macro_sentinel",                    "fetch_reddit_trading_sentiment"),
        ("Reddit conflict",     "macro_sentinel",                    "fetch_reddit_conflict_signals"),
        ("Polymarket",          "data_sources.polymarket_fetcher",   "get_macro_signals"),
        ("Kpler blog",          "data_sources.kpler_blog_signal",    "fetch_kpler_blog_signals"),
        ("Macro research",      "data_sources.macro_research_fetcher", "fetch_macro_research"),
        ("ADS-B",               "macro_sentinel",                    "fetch_adsb_anomalies"),
        ("Bluesky geo",         "bluesky_reader",                    "scan_strategic_locations"),
    ]

    for label, module_path, func_name in _REFRESH_TARGETS:
        try:
            mod  = importlib.import_module(module_path)
            func = getattr(mod, func_name)
            result = func()
            logger.info(
                f"macro_refresh: {label} ok "
                f"(returned {type(result).__name__} len={len(result) if hasattr(result, '__len__') else 'N/A'})"
            )
        except Exception as exc:
            logger.warning(f"macro_refresh: {label} failed (non-fatal): {exc}")


def _run_night_queue_tasks(max_tasks: int = 3) -> None:
    """Fire eligible night-queue research tasks via the standalone runner.

    Imported lazily so a problem in the runner module can never break import of
    overnight_agent.  Fully guarded: any exception is logged and swallowed —
    this step must never crash the overnight daemon (CLAUDE.md hard rule).
    """
    try:
        sys.path.insert(0, os.path.join(_REPO_ROOT, "scripts"))
        import night_queue_runner  # noqa: WPS433 (lazy import is intentional)

        summary = night_queue_runner.run_night_queue(max_tasks=max_tasks)
        logger.info(f"night_queue_runner: {summary}")
        _append_cowork_log(f"night_queue_runner: {summary}")
    except Exception as exc:
        logger.error(f"night_queue_runner failed (non-fatal): {exc}")


# ── main loop ─────────────────────────────────────────────────────────────────

def run_overnight_loop(run_once: bool = False) -> None:
    """Main agent loop.  Runs indefinitely unless *run_once* is True.

    State machine:
      pre_market_prep  → run prep, then sleep until 09:30
      market_hours     → sleep _SLEEP_MARKET_HOURS; yield to live bot
      after_hours      → sleep _SLEEP_AFTER_HOURS; light housekeeping
      off_peak         → run research cycle, then sleep _SLEEP_OFF_PEAK
    """
    logger.info("overnight_agent starting.")
    _append_cowork_log("overnight_agent daemon started.")

    # Track whether we've already run the pre-market prep this morning
    _prep_done_date: Optional[str] = None
    # Monotonic timestamp of the last gated signal refresh (0.0 = never).
    _last_refresh_ts: float = 0.0

    while True:
        mode = _current_mode()
        today_str = datetime.now().strftime("%Y-%m-%d")

        # ── Market-gated signal refresh (cross-cutting; runs in every mode) ──
        # The macro/geo signal stack feeds the 24/5 forex bot as well as the US
        # equity bots, so it must stay fresh whenever ANY market is open or
        # opening within 30 min — not only during US-equity after-hours/off-peak.
        # The gate (batture_time.signals_should_refresh) spans Sun 16:30 → Fri
        # 20:00 ET. Throttled to _SIGNAL_REFRESH_INTERVAL so the tight
        # market_hours loop never hammers upstream APIs. This is the single
        # source of truth for macro refresh — the per-mode branches no longer
        # call _refresh_macro_signals themselves.
        try:
            from batture_time import signals_should_refresh
            _gate_open = signals_should_refresh()
        except Exception as exc:  # batture_time missing → fail safe to refreshing
            logger.warning(f"signals_should_refresh unavailable ({exc}); refreshing")
            _gate_open = True
        _mono = time.monotonic()
        if _gate_open and (_mono - _last_refresh_ts) >= _SIGNAL_REFRESH_INTERVAL:
            _refresh_macro_signals()
            _last_refresh_ts = _mono

        # Dashboard heartbeat — update LastUpdate / BotStatus in BattureData.inc
        # so the Rainmeter widget stays current while overnight_agent is the
        # active layer.  No positions (research-only daemon).
        _write_dashboard(positions=None, equity=None, bot_name="OVERNIGHT")

        if mode == "pre_market_prep":
            if _prep_done_date != today_str:
                _pre_market_prep()
                _prep_done_date = today_str
            if run_once:
                break
            time.sleep(_SLEEP_PRE_MARKET)

        elif mode == "market_hours":
            logger.debug("market_hours: live bot active; overnight_agent sleeping")
            if run_once:
                break
            time.sleep(_SLEEP_MARKET_HOURS)

        elif mode == "after_hours":
            # Macro signal caches are kept warm by the market-gated refresh at
            # the top of the loop (covers the 16:00–22:00 ET window whenever a
            # market is live); nothing else to do here.
            if run_once:
                break
            time.sleep(_SLEEP_AFTER_HOURS)

        elif mode == "off_peak":
            logger.info("=== OVERNIGHT RESEARCH CYCLE START ===")
            cycle_start = time.time()

            # Macro signal caches were already refreshed by the market-gated
            # refresh at the top of this loop iteration (single source of truth),
            # so the research steps below read fresh caches.
            symbols = _load_watchlist_symbols()
            logger.info(f"Watchlist: {len(symbols)} symbols")

            # 1. Re-score with available data
            rescore_results = _rescore_watchlist()

            # 2. Reddit mention scan
            reddit_spikes = _scan_reddit(symbols)

            # 3. Bluesky scan (read-only, public API)
            bluesky_hits = _scan_bluesky(symbols)

            # 3b. Pre-earnings signal scanner (IV spike / analyst cluster / sentiment divergence)
            #     Scans watchlist symbols PLUS any tickers already PENDING_REVIEW in the
            #     night queue, so manually-queued candidates also get re-scanned.
            pe_symbols = sorted(set(symbols) | set(_symbols_pending_review_in_night_queue()))
            pre_earnings_flagged = _scan_pre_earnings(pe_symbols)
            _queue_pre_earnings_signals(pre_earnings_flagged)

            # 4. Bluesky credibility discovery (follow-graph + starter packs)
            # Seed from the known credible handles; one hop only, PENDING_REVIEW only.
            credibility_db = _load_credibility_db()
            known_credible = [
                h for h, v in credibility_db.items()
                if isinstance(v, dict) and v.get("status") == "credible"
            ]
            seed_handles = list(set(_BLUESKY_FINANCE_HANDLES + known_credible))
            credibility_discoveries = _discover_bluesky_credibles(seed_handles)
            _queue_credibility_discoveries(credibility_discoveries)

            # 4b. Execute pending night-queue research tasks (N-016 …).
            # These rotted silently before — overnight_agent only ran its own
            # hard-coded scan steps and never read the queue. Capped at 3 tasks
            # per cycle to stay inside the off-peak window. Fully guarded: the
            # runner has its own off-peak gate and single-instance lock, and any
            # failure here must never crash the overnight daemon.
            _run_night_queue_tasks(max_tasks=3)

            # 4c. Autonomous kaizen cycle — generate and queue improvement hypotheses.
            #     Fully guarded: a failure here must never crash the overnight daemon.
            try:
                import kaizen_engine
                kaizen_summary = kaizen_engine.run_hypothesis_cycle()
                logger.info(f"kaizen_engine: {kaizen_summary}")
                _append_cowork_log(f"kaizen_engine: {kaizen_summary}")
            except Exception as exc:
                logger.error(f"kaizen_engine failed (non-fatal): {exc}")

            # 5. Queue strong signals as PENDING_REVIEW
            _queue_strong_pre_market_signals(rescore_results, reddit_spikes, bluesky_hits)

            # 6. Log to scan_telemetry.csv and cowork log
            cycle_secs = round(time.time() - cycle_start, 1)
            _append_scan_telemetry({
                "timestamp":            _now_et_str(),
                "mode":                 "off_peak_research",
                "symbols_scanned":      len(symbols),
                "strong_setups":        len(rescore_results),
                "reddit_spikes":        len(reddit_spikes),
                "bluesky_hits":         len(bluesky_hits),
                "pre_earnings_flagged": len(pre_earnings_flagged),
                "credibility_new":      len(credibility_discoveries),
                "cycle_secs":           cycle_secs,
            })
            summary = (
                f"Cycle complete in {cycle_secs}s | "
                f"symbols={len(symbols)} rescore_hits={len(rescore_results)} "
                f"reddit_spikes={len(reddit_spikes)} bluesky_hits={len(bluesky_hits)} "
                f"pre_earnings_flagged={len(pre_earnings_flagged)} "
                f"credibility_new={len(credibility_discoveries)}"
            )