# -*- coding: utf-8 -*-
"""
BattureBot dashboard data fetcher.

Reads the local BattureBot data files and writes the dashboard data in THREE
forms, all next to this script:

  1. ``BattureData.inc``  — a Rainmeter ``[Variables]`` include (back-compat with
     the ``BattureBot.ini`` skin). Carries the simple scalar values AND a single
     ``DataJSON=`` line holding the full payload as base64 (so Rainmeter never
     trips over braces / ``#`` / unicode in the rich data).
  2. ``BattureData.js``   — ``window.__battureUpdate({...})`` JSONP. Lets the
     browser dashboard (``monitor.html``) load data via a <script> tag, which
     works even when the page is opened directly as a ``file://`` URL (where
     fetch() of a sibling file is blocked).
  3. (the same payload is embedded in #1 as base64 for http/Electron mode.)

This script is READ-ONLY with respect to trading. It never touches config.py,
never places/cancels orders, and never modifies positions. It performs only
GET requests against the Alpaca paper account (account + positions), reads local
files, and queries the Windows service state. Safe to run on any cadence.

What it reports
---------------
- Account equity   -> live Alpaca paper account, GET /v2/account ("equity").
                      Falls back to last row of data/equity_log.csv when the
                      broker is unreachable.
- Today's P&L      -> live equity minus the most recent equity_log.csv baseline;
                      falls back to realized P&L from trade_log.jsonl for today.
- Open positions   -> live Alpaca paper account, GET /v2/positions. Per position:
                      symbol, qty, side, avg_entry, current, market_value,
                      unrealized_pl, unrealized_pct, and a parsed hedge label for
                      OCC option legs.
- Signal scanner   -> watchlist.json symbols overlaid with the latest composite
                      score seen in trade_log.jsonl, graded against the 7.80
                      SWING entry threshold.
- Recent activity  -> last N trade_log.jsonl records (entries + round-trips).
- Macro alerts     -> HIGH_CONVICTION / NIGHT_SIGNAL / SURFACE items parsed from
                      agents/agent_night_queue.md.
- Bot status       -> Windows service "BattureBot-Main" (RUNNING / STOPPED).

Usage:
    python fetch_dashboard_data.py
"""

import base64
import csv
import datetime
import glob
import json
import os
import re
import subprocess
import sys
import time

import requests

# ---------------------------------------------------------------------------
# Locate the BattureBot project root (where data/ lives).
# ---------------------------------------------------------------------------
BATTURE_ROOT = r"C:\Users\kewjr\BattureBot"

_HERE = os.path.dirname(os.path.abspath(__file__))


def _resolve_root():
    """Return the first path that actually contains a data/ folder."""
    candidates = [
        os.path.dirname(_HERE),   # dev layout: <root>/dashboard/ -> <root>
        BATTURE_ROOT,             # deployed layout: configured absolute root
        _HERE,                    # last resort: alongside this script
    ]
    for c in candidates:
        if os.path.isdir(os.path.join(c, "data")):
            return c
    return BATTURE_ROOT


ROOT = _resolve_root()
DATA_DIR = os.path.join(ROOT, "data")
EQUITY_LOG = os.path.join(DATA_DIR, "equity_log.csv")
TRADE_LOG = os.path.join(DATA_DIR, "trade_log.jsonl")
WATCHLIST = os.path.join(ROOT, "watchlist.json")
NIGHT_QUEUE = os.path.join(ROOT, "agents", "agent_night_queue.md")
SERVICE_NAME = "BattureBot-Main"

# SWING composite-score entry threshold (see CLAUDE.md). The scanner grades
# every watchlist score against this line.
ENTRY_THRESHOLD = 7.80

# Primary output: the Rainmeter Skins folder where the skin reads from.
# Falls back to a sibling of this script when the Skins folder is absent
# (e.g. when running in the Linux CI sandbox or a dev checkout without OneDrive).
_RAINMETER_SKINS_DIR = r"C:\Users\kewjr\OneDrive\Documents\Rainmeter\Skins\BattureBot"
if sys.platform == "win32" and os.path.isdir(_RAINMETER_SKINS_DIR):
    OUT_INC = os.path.join(_RAINMETER_SKINS_DIR, "BattureData.inc")
else:
    OUT_INC = os.path.join(_HERE, "BattureData.inc")

OUT_JS = os.path.join(_HERE, "BattureData.js")

# ---------------------------------------------------------------------------
# Alpaca paper account (read-only). Credentials come from the project's
# config.py. We only ever issue GET requests here — never place/cancel orders.
# ---------------------------------------------------------------------------
ALPACA_BASE_URL = "https://paper-api.alpaca.markets"

if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
try:
    import config  # noqa: E402  (path is configured just above)
    ALPACA_HEADERS = {
        "APCA-API-KEY-ID":     getattr(config, "ALPACA_API_KEY", ""),
        "APCA-API-SECRET-KEY": getattr(config, "ALPACA_SECRET_KEY", ""),
    }
except Exception:
    ALPACA_HEADERS = {"APCA-API-KEY-ID": "", "APCA-API-SECRET-KEY": ""}

# ---------------------------------------------------------------------------
# OANDA practice account (read-only). Uses OANDABroker from forex_broker.py.
# Fails gracefully if credentials are missing or oandapyV20 is not installed.
# NEVER touches config.py, never places orders — GET-only, read-only.
# ---------------------------------------------------------------------------


def fetch_oanda_data():
    """
    Fetch OANDA practice account equity and open positions.

    Returns a dict:
      {
        "configured":  bool   — True if credentials are set and SDK available
        "reason":      str    — present when configured=False
        "account":     dict or None
                       {"equity": float, "buying_power": float}
        "positions":   list[dict]   — same shape as Alpaca positions
        "pos_count":   int
        "error":       str or None  — set when fetching failed after connecting
      }

    Never raises.
    """
    # 1) Check SDK availability
    try:
        from forex_broker import OANDABroker  # noqa: PLC0415
    except ImportError:
        return {
            "configured": False,
            "reason": "forex_broker not importable",
            "account": None, "positions": [], "pos_count": 0, "error": None,
        }

    # 2) Check credentials (read-only access to config)
    try:
        _cfg = sys.modules.get("config")
        if _cfg is None:
            import importlib
            _cfg = importlib.import_module("config")
        api_key    = getattr(_cfg, "OANDA_API_KEY",    "") or ""
        account_id = getattr(_cfg, "OANDA_ACCOUNT_ID", "") or ""
    except Exception:
        api_key, account_id = "", ""

    if not api_key or not account_id:
        return {
            "configured": False,
            "reason": "credentials not set",
            "account": None, "positions": [], "pos_count": 0, "error": None,
        }

    result = {
        "configured": True,
        "account": None,
        "positions": [],
        "pos_count": 0,
        "error": None,
    }
    try:
        oanda = OANDABroker(api_key=api_key, account_id=account_id, practice=True)
        acct  = oanda.get_account()
        result["account"] = {
            "equity":       float(acct.get("equity", 0.0) or 0.0),
            "buying_power": float(acct.get("buying_power", 0.0) or 0.0),
            # OANDA practice does not expose a clean intra-day P&L via NAV delta,
            # so we report None to avoid misleading figures.
            "day_pnl":     None,
            "day_pnl_pct": None,
        }

        raw_positions = oanda.get_positions() or []
        positions = []
        upl_total = 0.0
        for p in raw_positions:
            sym = p.get("symbol", "")
            upl = float(p.get("unrealized_pl", 0) or 0)
            upl_total += upl
            positions.append({
                "symbol":        sym,
                "display":       sym,
                "underlying":    sym,
                "qty":           float(p.get("qty", 0) or 0),
                "side":          p.get("side", "long"),
                "entry_price":   float(p.get("avg_entry_price", 0) or 0),
                "current_price": 0.0,
                "market_value":  0.0,
                "unrealized_pl": upl,
                "unrealized_pct": 0.0,
                "is_option": False,
                "hedge": "",
            })
        result["positions"] = positions
        result["pos_count"] = len(positions)
        # Open-position unrealized P&L is the only live P&L OANDA practice
        # exposes cleanly; surface it as the broker's day P&L for the widget.
        if result.get("account") is not None:
            result["account"]["day_pnl"] = round(upl_total, 2)
        result["unrealized_pl"] = round(upl_total, 2)
    except Exception as exc:
        err_msg = str(exc)[:200]
        result["error"] = err_msg
        # Surface OANDA probe failures to alerts.log so the root cause is
        # visible even though fetch_oanda_data() never raises to its caller.
        try:
            import os as _os
            _alerts = _os.path.normpath(
                _os.path.join(_os.path.dirname(_os.path.abspath(__file__)),
                              "..", "logs", "alerts.log")
            )
            _os.makedirs(_os.path.dirname(_alerts), exist_ok=True)
            from datetime import datetime as _dt, timezone as _tz
            _ts = _dt.now(_tz.utc).strftime("%Y-%m-%d %H:%M:%S")
            with open(_alerts, "a", encoding="utf-8") as _fh:
                _fh.write(
                    f"{_ts} [WARNING] fetch_oanda_data: dashboard probe failed: "
                    f"{err_msg}\n"
                )
        except Exception:
            pass

    return result

# Rainmeter colors (R,G,B,A) — kept for the .inc back-compat block.
GREEN = "0,255,136,255"
RED = "255,59,59,255"
GOLD = "255,184,0,255"
MUTED = "74,85,104,255"
TEXT = "232,232,240,255"


# ---------------------------------------------------------------------------
# OCC option-symbol parsing (for hedge labelling)
# ---------------------------------------------------------------------------
_OCC_RE = re.compile(r"^([A-Z]{1,6})(\d{2})(\d{2})(\d{2})([CP])(\d{8})$")


def parse_occ(symbol):
    """
    Parse an OCC option symbol like 'DDOG260918P00070000' into a readable dict,
    or return None for a plain equity ticker.

    Returns {underlying, type ('PUT'|'CALL'), strike, expiry ('YYYY-MM-DD'),
             label ('DDOG $70P 09/18')}.
    """
    m = _OCC_RE.match((symbol or "").strip())
    if not m:
        return None
    root, yy, mm, dd, cp, strike8 = m.groups()
    try:
        strike = int(strike8) / 1000.0
    except ValueError:
        strike = 0.0
    opt_type = "PUT" if cp == "P" else "CALL"
    strike_str = ("{:.0f}".format(strike) if strike == int(strike)
                  else "{:.2f}".format(strike))
    label = "{} ${}{} {}/{}".format(root, strike_str, cp, mm, dd)
    return {
        "underlying": root,
        "type": opt_type,
        "strike": strike,
        "expiry": "20{}-{}-{}".format(yy, mm, dd),
        "label": label,
    }


# ---------------------------------------------------------------------------
# Readers (each returns plain data and never raises)
# ---------------------------------------------------------------------------
def fetch_account():
    """Live account dict from Alpaca GET /v2/account. None on any failure."""
    if not ALPACA_HEADERS.get("APCA-API-KEY-ID"):
        return None
    try:
        resp = requests.get(
            "{}/v2/account".format(ALPACA_BASE_URL),
            headers=ALPACA_HEADERS,
            timeout=10,
        )
        resp.raise_for_status()
        j = resp.json()
        return {
            "equity": float(j.get("equity", 0.0)),
            "last_equity": float(j.get("last_equity", 0.0) or 0.0),
            "buying_power": float(j.get("buying_power", 0.0) or 0.0),
            "cash": float(j.get("cash", 0.0) or 0.0),
        }
    except Exception:
        return None


def read_equity_baseline():
    """
    Return (baseline_equity, date_str) from the last row of equity_log.csv, or
    (None, None). Used as the day-P&L baseline when the broker is unreachable.
    """
    if not os.path.exists(EQUITY_LOG):
        return None, None
    rows = []
    try:
        with open(EQUITY_LOG, "r", newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                raw = (row.get("equity") or "").strip()
                if not raw:
                    continue
                try:
                    rows.append((float(raw), (row.get("date") or "").strip()))
                except ValueError:
                    continue
    except Exception:
        return None, None
    if not rows:
        return None, None
    equity, date_str = rows[-1]
    return equity, date_str


def read_trade_log():
    """Return list of parsed JSON records (skips bad lines)."""
    recs = []
    if not os.path.exists(TRADE_LOG):
        return recs
    try:
        with open(TRADE_LOG, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    recs.append(json.loads(line))
                except Exception:
                    continue
    except Exception:
        return []
    return recs


def fetch_positions():
    """
    Live open positions from Alpaca GET /v2/positions. Returns a list of detailed
    dicts sorted by |unrealized_pl| desc, or None when the broker is unreachable
    (distinguishes "no positions" from "error").
    """
    if not ALPACA_HEADERS.get("APCA-API-KEY-ID"):
        return None
    try:
        resp = requests.get(
            "{}/v2/positions".format(ALPACA_BASE_URL),
            headers=ALPACA_HEADERS,
            timeout=10,
        )
        resp.raise_for_status()
        raw = resp.json()
    except Exception:
        return None

    positions = []
    for p in raw:
        sym = p.get("symbol")
        if not sym:
            continue

        def _f(key, default=0.0):
            try:
                return float(p.get(key, default) or default)
            except (TypeError, ValueError):
                return default

        try:
            qty = int(float(p.get("qty", 0) or 0))
        except (TypeError, ValueError):
            qty = 0

        occ = parse_occ(sym)
        positions.append({
            "symbol": sym,
            "display": occ["label"] if occ else sym,
            "underlying": occ["underlying"] if occ else sym,
            "qty": qty,
            "side": (p.get("side") or "").lower(),
            "entry_price": _f("avg_entry_price"),
            "current_price": _f("current_price"),
            "market_value": _f("market_value"),
            "unrealized_pl": _f("unrealized_pl"),
            "unrealized_pct": _f("unrealized_plpc") * 100.0,
            # Hedge classification: option legs are treated as hedges; a short
            # equity leg is a directional hedge against the long book.
            "is_option": bool(occ),
            "hedge": (occ["type"] if occ else
                      ("SHORT" if (p.get("side") or "").lower() == "short" else "")),
        })
    positions.sort(key=lambda d: abs(d["unrealized_pl"]), reverse=True)
    return positions


def todays_realized_pnl(recs, today):
    """Sum pnl of round-trip records whose exit_date is today."""
    total = 0.0
    for r in recs:
        exit_date = (r.get("exit_date") or "")[:10]
        if exit_date == today and "pnl" in r:
            try:
                total += float(r.get("pnl", 0) or 0)
            except (TypeError, ValueError):
                continue
    return total


def latest_scores(recs):
    """Map symbol -> latest composite score seen in the trade log (float)."""
    scores = {}
    for r in recs:
        sym = r.get("symbol")
        sc = r.get("score")
        if sym and sc is not None:
            try:
                scores[sym] = float(sc)  # later records overwrite -> "latest"
            except (TypeError, ValueError):
                continue
    return scores


def read_watchlist():
    """Return the list of watchlist symbols (the live 'symbols' array)."""
    if not os.path.exists(WATCHLIST):
        return []
    try:
        with open(WATCHLIST, "r", encoding="utf-8") as fh:
            wl = json.load(fh)
        syms = wl.get("symbols", [])
        return [s for s in syms if isinstance(s, str)]
    except Exception:
        return []


def build_signals(recs):
    """
    Scanner rows: every watchlist symbol overlaid with its latest score (if any),
    graded against ENTRY_THRESHOLD. Sorted scored-desc, then alpha for unscored.
    """
    scores = latest_scores(recs)
    syms = read_watchlist()
    rows = []
    for s in syms:
        sc = scores.get(s)
        if sc is None:
            state = "idle"
        elif sc >= ENTRY_THRESHOLD:
            state = "armed"
        elif sc >= ENTRY_THRESHOLD - 1.8:   # within ~1.8 of the line
            state = "watch"
        else:
            state = "idle"
        rows.append({"symbol": s, "score": sc, "state": state})

    scored = sorted([r for r in rows if r["score"] is not None],
                    key=lambda r: r["score"], reverse=True)
    unscored = sorted([r for r in rows if r["score"] is None],
                      key=lambda r: r["symbol"])
    return scored + unscored


def build_activity(recs, n=14):
    """Last N trade-log records as a normalized activity feed (newest first)."""
    out = []
    for r in recs[-n:]:
        sym = r.get("symbol", "")
        layer = r.get("layer", "SWING")
        ts = (r.get("exit_date") or r.get("entry_date") or r.get("date") or "")
        if r.get("action") == "entry":
            qty = r.get("qty", "")
            px = r.get("entry_price")
            out.append({
                "kind": "entry",
                "symbol": sym,
                "layer": layer,
                "ts": ts,
                "side": (r.get("side") or "BUY"),
                "detail": "{} {} @ {}".format(
                    (r.get("side") or "BUY"), qty,
                    "{:.2f}".format(px) if isinstance(px, (int, float)) else "?"),
                "pnl": None,
                "score": r.get("score"),
            })
        elif "pnl" in r:
            try:
                pnl = float(r.get("pnl", 0) or 0)
            except (TypeError, ValueError):
                pnl = 0.0
            out.append({
                "kind": "exit",
                "symbol": sym,
                "layer": layer,
                "ts": ts,
                "side": "EXIT",
                "detail": r.get("exit_reason", ""),
                "pnl": pnl,
                "score": r.get("score"),
            })
    out.reverse()  # newest first
    return out


# ---------------------------------------------------------------------------
# Macro alert parsing from agents/agent_night_queue.md
# ---------------------------------------------------------------------------
_DATE_RE = re.compile(r"(20\d{2}-\d{2}-\d{2})")
# Matches:  `HIGH_CONVICTION_RISK` — title text.   (inline-code tag + em dash)
_TAGGED_RE = re.compile(
    r"`(HIGH_CONVICTION[A-Z_]*)`\s*[—\-–]\s*(.+?)(?:\.\*\*|\*\*|\.|$)")
# Matches a "SYM → SURFACE_TO_WATCHLIST" detection line.
_SURFACE_RE = re.compile(r"\*\*([A-Z]{1,6})\*\*\s*[→-]+\s*SURFACE_TO_WATCHLIST")


def extract_macro_alerts(max_items=8):
    """
    Parse the night queue for flagged items. Severity:
      high  -> HIGH_CONVICTION / HIGH_CONVICTION_RISK
      med   -> SURFACE_TO_WATCHLIST / NIGHT_SIGNAL
    Returns newest-first-ish list of {tag, title, summary, date, severity}.
    """
    if not os.path.exists(NIGHT_QUEUE):
        return []
    try:
        with open(NIGHT_QUEUE, "r", encoding="utf-8") as fh:
            text = fh.read()
    except Exception:
        return []

    lines = text.splitlines()
    alerts = []
    section_date = ""
    section_title = ""

    for i, line in enumerate(lines):
        stripped = line.strip()

        if stripped.startswith("## "):
            section_title = stripped.lstrip("# ").strip()
            dm = _DATE_RE.search(stripped)
            section_date = dm.group(1) if dm else section_date

        # Tagged HIGH_CONVICTION items (the explicit risk/discipline bullets).
        for m in _TAGGED_RE.finditer(line):
            tag, title = m.group(1), m.group(2).strip(" *`—-–")
            if not title or title.lower().startswith("setups"):
                # Skip "HIGH_CONVICTION setups: None this scan" style headers.
                if "none" in line.lower():
                    continue
            # Summary: remainder of this line after the title, trimmed.
            after = line[m.end():].strip(" *`—-–")
            summary = re.sub(r"\*\*|`", "", after)[:200]
            dm = _DATE_RE.search(line)
            alerts.append({
                "tag": tag,
                "title": title[:90],
                "summary": summary,
                "date": dm.group(1) if dm else section_date,
                "section": section_title,
                "severity": "high",
            })

        # Detection-only surfacing lines.
        sm = _SURFACE_RE.search(line)
        if sm:
            sym = sm.group(1)
            # grab the indented sub-bullet (reason) if present on the next line
            reason = ""
            if i + 1 < len(lines) and lines[i + 1].strip().startswith("-"):
                reason = lines[i + 1].strip(" -").strip()
            alerts.append({
                "tag": "SURFACE_TO_WATCHLIST",
                "title": "{} · surface to watchlist".format(sym),
                "summary": re.sub(r"\*\*|`", "", reason)[:200],
                "date": section_date,
                "section": section_title,
                "severity": "med",
            })

    # De-dupe on (tag, title) keeping the first (top-of-file) occurrence, then
    # show newest dates first.
    seen = set()
    deduped = []
    for a in alerts:
        key = (a["tag"], a["title"])
        if key in seen:
            continue
        seen.add(key)
        deduped.append(a)

    deduped.sort(key=lambda a: a.get("date", ""), reverse=True)
    return deduped[:max_items]


def bot_running():
    """Query the Windows service. Returns True / False / None (unknown)."""
    if sys.platform != "win32":
        return None
    try:
        out = subprocess.run(
            ["sc", "query", SERVICE_NAME],
            capture_output=True, text=True, timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout.upper()
    except Exception:
        return None
    if "RUNNING" in out:
        return True
    if "STOPPED" in out or "STOP_PENDING" in out:
        return False
    return None


# ---------------------------------------------------------------------------
# Per-signal-source health (derived from cache mtimes — no new network calls)
# ---------------------------------------------------------------------------
# Each signal module already persists its last successful fetch to a cache file
# in data/. We grade health purely from those file mtimes — the bot's own
# fetchers refresh them on their normal cadence, so a fresh cache means the
# source last returned data recently. This probe never hits the network itself.
#
#   ok      — newest cache for the source is <= STALE_AFTER old
#   stale   — a cache exists but is older than STALE_AFTER
#   error   — no cache file on record (never fetched, or fetch never succeeded)
#   standby — the source is a paid, opt-in module that is intentionally dormant
#             because it has not been configured/subscribed (CrowdIntel without a
#             CROWDINTEL_API_KEY). Distinct from "error": nothing is broken, the
#             source is simply switched off by design and writes no cache.
#
# OANDA has no disk cache (it is a live broker probe), so its status is derived
# from the read-only fetch build_payload already performs — not a new call.
# CrowdIntel and SAR are configured-or-dormant modules, so they get dedicated
# status helpers that distinguish "not configured" from a genuine fetch failure.
SIGNAL_HEALTH_STALE_SECONDS = 2 * 3600  # 2 hours

# source label -> filename glob(s) under DATA_DIR, newest match wins
_SIGNAL_CACHE_GLOBS = {
    "ADSB":       ["adsb_cache.json"],
    "Bluesky":    ["bluesky_search_cache.json", "bluesky_timeline_*.json"],
    "Reddit":     ["reddit_events_cache.json", "reddit_trading_cache.json",
                   "reddit_conflict_cache.json", "reddit_trend_cache.json"],
    "EIA":        ["eia_cache.json"],
    "AIS":        ["ais_cache.json"],
    "Polymarket": ["polymarket_cache.json"],
    "Kpler":      ["kpler_blog_cache.json"],
    "CrowdIntel": ["crowdintel_cache.json"],
}

# Stable output order for the .inc block (OANDA slotted in per the spec).
_SIGNAL_HEALTH_ORDER = [
    "ADSB", "Bluesky", "OANDA", "Reddit", "EIA", "AIS",
    "Polymarket", "Kpler", "CrowdIntel", "SAR",
]


def _newest_cache_age(patterns):
    """Age (seconds) of the most-recently-modified data/ file matching any of
    the given filename globs, or None when no match exists."""
    newest = None
    for pat in patterns:
        for path in glob.glob(os.path.join(DATA_DIR, pat)):
            try:
                m = os.path.getmtime(path)
            except OSError:
                continue
            if newest is None or m > newest:
                newest = m
    if newest is None:
        return None
    return max(0.0, time.time() - newest)


def _status_from_age(age):
    if age is None:
        return "error"
    if age <= SIGNAL_HEALTH_STALE_SECONDS:
        return "ok"
    return "stale"


def _oanda_status(oanda_data):
    """OANDA has no cache file; grade from the live read-only fetch already done
    in build_payload (configured + returned an account with no error = ok)."""
    if not oanda_data or not oanda_data.get("configured"):
        return "error"
    if oanda_data.get("error"):
        return "error"
    return "ok" if oanda_data.get("account") is not None else "error"


def _sar_status():
    """Sentinel-1 SAR health: ok/stale/error from CDSE auth + results-cache age.
    Best-effort — any import/probe failure degrades to 'error', never raises."""
    try:
        from data_sources import sentinel_sar
        status = sentinel_sar.health_status().get("status", "error")
        # Normalise to the dashboard's ok/stale/error vocabulary.
        return status if status in ("ok", "stale", "error") else "error"
    except Exception:
        return "error"


def _crowdintel_status():
    """CrowdIntel is a paid, opt-in standby module: dormant until CROWDINTEL_API_KEY
    is configured. Report 'standby' when no key is set — it is deliberately off and
    writes no cache, which is NOT an error. When active, grade by cache age like the
    always-on sources. Any import failure degrades to 'error', never raises."""
    try:
        from data_sources import crowdintel_fetcher as ci
        if not ci.is_active():
            return "standby"
    except Exception:
        return "error"
    return _status_from_age(_newest_cache_age(_SIGNAL_CACHE_GLOBS["CrowdIntel"]))


def build_signal_health(oanda_data):
    """Map every tracked signal source to ok / stale / error. Never raises."""
    health = {}
    for source, patterns in _SIGNAL_CACHE_GLOBS.items():
        try:
            health[source] = _status_from_age(_newest_cache_age(patterns))
        except Exception:
            health[source] = "error"
    health["OANDA"] = _oanda_status(oanda_data)
    health["SAR"] = _sar_status()
    # Override the plain cache-age grade: a missing CrowdIntel cache means
    # "not subscribed" (standby), not "broken" (error).
    health["CrowdIntel"] = _crowdintel_status()
    health["last_check"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return health


# ---------------------------------------------------------------------------
# Compose
# ---------------------------------------------------------------------------
def build_payload():
    now = datetime.datetime.now()
    today = now.strftime("%Y-%m-%d")

    recs = read_trade_log()

    # --- equity: live Alpaca account, fall back to equity_log.csv baseline ---
    account = fetch_account()
    baseline_equity, eq_date = read_equity_baseline()

    if account is not None:
        equity = account["equity"]
        eq_source = "Alpaca /v2/account"
        last_equity = account["last_equity"] or baseline_equity
        buying_power = account["buying_power"]
    else:
        equity = baseline_equity
        eq_source = "equity_log.csv (broker unreachable)"
        last_equity = baseline_equity
        buying_power = None

    # --- today's P&L ---
    pnl = None
    pnl_pct = None
    if equity is not None and last_equity not in (None, 0):
        pnl = equity - last_equity
        pnl_pct = (equity - last_equity) / last_equity * 100.0
        pnl_source = "equity delta"
    else:
        pnl = todays_realized_pnl(recs, today)
        pnl_source = "realized today"

    # --- positions ---
    positions = fetch_positions()
    pos_error = positions is None
    pos_count = 0 if pos_error else len(positions)

    # --- OANDA practice account (graceful if not configured) ---
    oanda_data = fetch_oanda_data()

    # --- per-signal-source health (cache-mtime derived; no new network calls) ---
    signal_health = build_signal_health(oanda_data)

    payload = {
        "ts": now.strftime("%Y-%m-%d %H:%M:%S"),
        "today": today,
        "threshold": ENTRY_THRESHOLD,
        "account": {
            "equity": equity,
            "last_equity": last_equity,
            "buying_power": buying_power,
            "day_pnl": pnl,
            "day_pnl_pct": pnl_pct,
            "source": eq_source,
            "pnl_source": pnl_source,
            "as_of": eq_date or today,
        },
        "oanda": oanda_data,
        "bot": {"status": {True: "RUNNING", False: "STOPPED",
                           None: "UNKNOWN"}[bot_running()]},
        "positions": [] if pos_error else positions,
        "pos_count": pos_count,
        "pos_error": pos_error,
        "signals": build_signals(recs),
        "activity": build_activity(recs),
        "alerts": extract_macro_alerts(),
        "signal_health": signal_health,
    }
    return payload


# ---------------------------------------------------------------------------
# Scalar variables for the Rainmeter .inc
# ---------------------------------------------------------------------------
def _rainmeter_vars(payload):  # noqa: C901 (long but self-contained)
    # ── Alpaca ──────────────────────────────────────────────────────────────
    acct       = payload["account"]
    alpaca_eq  = acct["equity"]
    alpaca_eq_str = "${:,.2f}".format(alpaca_eq) if alpaca_eq is not None else "N/A"

    alpaca_pnl     = acct["day_pnl"]
    alpaca_pnl_pct = acct["day_pnl_pct"]
    if alpaca_pnl is None:
        alpaca_pnl_str   = "N/A"
        alpaca_pnl_short = "N/A"
        alpaca_pnl_color = MUTED
    else:
        sign = "+" if alpaca_pnl >= 0 else "-"
        pct_part = "  ({}{:.2f}%)".format(
            "+" if (alpaca_pnl_pct or 0) >= 0 else "-",
            abs(alpaca_pnl_pct or 0)
        ) if alpaca_pnl_pct is not None else ""
        alpaca_pnl_str   = "{}${:,.2f}{}".format(sign, abs(alpaca_pnl), pct_part)
        alpaca_pnl_short = "{}${:,.0f}".format(sign, abs(alpaca_pnl))
        alpaca_pnl_color = GREEN if alpaca_pnl > 0 else RED if alpaca_pnl < 0 else MUTED

    # Alpaca position list (same logic as before)
    if payload["pos_error"]:
        pos_lines = "N/A (broker unreachable)"
    elif payload["positions"]:
        def _fmt(p):
            upl = p["unrealized_pl"]
            return "{}  {} {}  {}${:,.2f}".format(
                p["display"], p["side"], p["qty"],
                "+" if upl >= 0 else "-", abs(upl))
        pos_lines = "#CRLF#".join(_fmt(p) for p in payload["positions"][:8])
        if payload["pos_count"] > 8:
            pos_lines += "#CRLF#(+{} more)".format(payload["pos_count"] - 8)
    else:
        pos_lines = "No open positions"

    # ── OANDA ────────────────────────────────────────────────────────────────
    oanda_data       = payload.get("oanda", {})
    oanda_configured = oanda_data.get("configured", False)
    oanda_acct       = oanda_data.get("account") if oanda_configured else None
    oanda_error      = oanda_data.get("error")

    if oanda_acct and not oanda_error:
        oanda_eq  = oanda_acct.get("equity")
        oanda_eq_str = "${:,.2f}".format(oanda_eq) if oanda_eq is not None else "---"
    elif not oanda_configured:
        oanda_eq     = None
        oanda_eq_str = "Not configured"
    elif oanda_error:
        oanda_eq     = None
        oanda_eq_str = "Error"
    else:
        oanda_eq     = None
        oanda_eq_str = "---"

    oanda_pos_count = oanda_data.get("pos_count", 0)

    # OANDA P&L = sum of open-position unrealized_pl (the only live P&L the
    # practice API exposes cleanly). Aggregated in fetch_oanda_data().
    oanda_positions = oanda_data.get("positions", [])
    if oanda_acct and not oanda_error and oanda_positions:
        oanda_pnl = oanda_data.get("unrealized_pl")
        if oanda_pnl is None:
            oanda_pnl = sum(float(p.get("unrealized_pl", 0) or 0) for p in oanda_positions)
        sign = "+" if oanda_pnl >= 0 else "-"
        oanda_pnl_str   = "{}${:,.2f}".format(sign, abs(oanda_pnl))
        oanda_pnl_short = "{}${:,.0f}".format(sign, abs(oanda_pnl))
        oanda_pnl_color = GREEN if oanda_pnl > 0 else RED if oanda_pnl < 0 else MUTED
    else:
        oanda_pnl       = 0.0
        oanda_pnl_str   = "---" if oanda_configured else "Not configured"
        oanda_pnl_short = "---"
        oanda_pnl_color = MUTED

    if oanda_positions:
        def _fmt_fx(p):
            upl = p.get("unrealized_pl", 0) or 0
            return "{}  {} {}  {}${:,.2f}".format(
                p.get("display", p.get("symbol", "")),
                p.get("side", ""), p.get("qty", ""),
                "+" if upl >= 0 else "-", abs(upl))
        oanda_pos_lines = "#CRLF#".join(_fmt_fx(p) for p in oanda_positions[:8])
    else:
        oanda_pos_lines = "No open positions"

    # ── Totals ────────────────────────────────────────────────────────────────
    total_eq = (alpaca_eq or 0.0) + (oanda_eq or 0.0)
    total_eq_str = "${:,.2f}".format(total_eq) if total_eq else "N/A"

    # Combined day P&L = Alpaca equity-delta + OANDA open-position unrealized P&L.
    total_pnl     = (alpaca_pnl or 0.0) + (oanda_pnl or 0.0)
    total_pnl_pct = (total_pnl / (total_eq - total_pnl) * 100.0
                     if (total_eq - total_pnl) else 0.0)

    if alpaca_pnl is None and not (oanda_pnl or 0.0):
        total_pnl_str   = "N/A"
        total_pnl_color = MUTED
    else:
        sign = "+" if total_pnl >= 0 else "-"
        pct_part = "  ({}{:.2f}%)".format(
            "+" if total_pnl_pct >= 0 else "-", abs(total_pnl_pct))
        total_pnl_str   = "{}${:,.2f}{}".format(sign, abs(total_pnl), pct_part)
        total_pnl_color = (GREEN if total_pnl > 0 else
                           RED   if total_pnl < 0 else MUTED)

    # AllView compact per-broker row text (label shown separately in the skin)
    alpaca_row_text = "  {}   {}   {} pos".format(
        alpaca_eq_str, alpaca_pnl_short, payload["pos_count"])
    oanda_row_text  = "  {}   {}   {} pos".format(
        oanda_eq_str, oanda_pnl_short, oanda_pos_count)

    # ── Bot ───────────────────────────────────────────────────────────────────
    status    = payload["bot"]["status"]
    bot_color = {"RUNNING": GREEN, "STOPPED": RED, "UNKNOWN": GOLD}[status]

    # ── Signal-source health ──────────────────────────────────────────────────
    health = payload.get("signal_health", {})
    health_vars = {
        "SignalHealth_{}".format(src): health.get(src, "error")
        for src in _SIGNAL_HEALTH_ORDER
    }
    health_vars["SignalHealth_LastCheck"] = health.get("last_check", "")

    return {
        # --- Backward-compat keys (semantics: now TOTAL equity / P&L) ---
        "Equity":       total_eq_str,
        "EquityDate":   acct["as_of"],
        "EquitySource": acct["source"],
        "TodayPnL":     total_pnl_str,
        "PnLColor":     total_pnl_color,
        "PnLSource":    acct["pnl_source"],
        "PosCount":     str(payload["pos_count"]),
        "PosList":      pos_lines,
        "BotStatus":    status,
        "BotColor":     bot_color,
        "AlertCount":   str(len(payload["alerts"])),
        "LastUpdate":   payload["ts"],
        # --- Per-broker: Alpaca ---
        "AlpacaEquity":    alpaca_eq_str,
        "AlpacaPnL":       alpaca_pnl_str,
        "AlpacaPnLColor":  alpaca_pnl_color,
        "AlpacaPositions": str(payload["pos_count"]),
        "AlpacaRowText":   alpaca_row_text,
        # --- Per-broker: OANDA ---
        "OandaEquity":    oanda_eq_str,
        "OandaPnL":       oanda_pnl_str,
        "OandaPnLColor":  oanda_pnl_color,
        "OandaPositions": str(oanda_pos_count),
        "OandaPosList":   oanda_pos_lines,
        "OandaRowText":   oanda_row_text,
        # --- Per-signal-source health (ok | stale | error) ---
        **health_vars,
    }


def write_outputs(payload):
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)

    # 1) Rainmeter .inc — scalar vars + a base64 DataJSON line (Rainmeter-safe).
    b64 = base64.b64encode(raw.encode("utf-8")).decode("ascii")
    lines = ["[Variables]"]
    for k, v in _rainmeter_vars(payload).items():
        lines.append("{}={}".format(k, v))
    lines.append("DataJSON={}".format(b64))
    inc_content = "\n".join(lines) + "\n"
    _atomic_write(OUT_INC, inc_content)

    # 2) JSONP for file:// browser loading.
    js_content = (
        "// Auto-generated by fetch_dashboard_data.py — do not edit.\n"
        "window.__battureData = " + raw + ";\n"
        "if (window.__battureUpdate) { try { window.__battureUpdate(window.__battureData); } catch (e) {} }\n"
    )
    _atomic_write(OUT_JS, js_content)


def _atomic_write(path, content):
    # Direct write — OneDrive locks prevent os.replace() on the Skins folder.
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)


def main():
    try:
        payload = build_payload()
    except Exception as exc:
        payload = {
            "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "today": datetime.datetime.now().strftime("%Y-%m-%d"),
            "threshold": ENTRY_THRESHOLD,
            "account": {"equity": None, "day_pnl": None, "day_pnl_pct": None,
                        "source": "error: {}".format(exc)[:120],
                        "pnl_source": "error", "as_of": ""},
            "oanda": {"configured": False, "reason": "payload error",
                      "account": None, "positions": [], "pos_count": 0, "error": None},
            "bot": {"status": "UNKNOWN"},
            "positions": [], "pos_count": 0, "pos_error": True,
            "signals": [], "activity": [],
            "alerts": [{"tag": "ERROR", "title": "fetch error",
                        "summary": str(exc)[:160], "date": "",
                        "severity": "high"}],
        }
    write_outputs(payload)
    print("wrote {} and {}  ({} positions, {} signals, {} alerts)".format(
        os.path.basename(OUT_INC), os.path.basename(OUT_JS),
        payload["pos_count"], len(payload["signals"]), len(payload["alerts"])))


if __name__ == "__main__":
    main()
