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
import json
import os
import re
import subprocess
import sys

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
        "bot": {"status": {True: "RUNNING", False: "STOPPED",
                           None: "UNKNOWN"}[bot_running()]},
        "positions": [] if pos_error else positions,
        "pos_count": pos_count,
        "pos_error": pos_error,
        "signals": build_signals(recs),
        "activity": build_activity(recs),
        "alerts": extract_macro_alerts(),
    }
    return payload


# ---------------------------------------------------------------------------
# Back-compat scalar variables for the Rainmeter .inc
# ---------------------------------------------------------------------------
def _rainmeter_vars(payload):
    acct = payload["account"]
    equity = acct["equity"]
    equity_str = "${:,.2f}".format(equity) if equity is not None else "N/A"

    pnl = acct["day_pnl"]
    pnl_pct = acct["day_pnl_pct"]
    if pnl is None:
        pnl_str, pnl_color = "N/A", MUTED
    else:
        sign = "+" if pnl >= 0 else "-"
        pct = "  ({}{:.2f}%)".format("+" if (pnl_pct or 0) >= 0 else "-",
                                     abs(pnl_pct)) if pnl_pct is not None else ""
        pnl_str = "{}${:,.2f}{}".format(sign, abs(pnl), pct)
        pnl_color = GREEN if pnl > 0 else RED if pnl < 0 else MUTED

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

    status = payload["bot"]["status"]
    bot_color = {"RUNNING": GREEN, "STOPPED": RED, "UNKNOWN": GOLD}[status]

    return {
        "Equity": equity_str,
        "EquityDate": acct["as_of"],
        "EquitySource": acct["source"],
        "TodayPnL": pnl_str,
        "PnLColor": pnl_color,
        "PnLSource": acct["pnl_source"],
        "PosCount": str(payload["pos_count"]),
        "PosList": pos_lines,
        "BotStatus": status,
        "BotColor": bot_color,
        "AlertCount": str(len(payload["alerts"])),
        "LastUpdate": payload["ts"],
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
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(content)
    os.replace(tmp, path)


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
