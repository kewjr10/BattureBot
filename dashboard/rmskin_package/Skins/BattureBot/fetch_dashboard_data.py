# -*- coding: utf-8 -*-
"""
BattureBot Rainmeter data fetcher.

Reads the local BattureBot data files and writes a Rainmeter-friendly
``[Variables]`` include file (``BattureData.inc``) next to this script. The
Rainmeter skin (``BattureBot.ini``) @Includes that file and refreshes itself
after each run, so the dashboard always shows the latest values.

This script is READ-ONLY. It never touches config.py, never places/cancels
orders, and never calls the broker. It only reads files and queries the
Windows service state. Safe to run on any cadence.

What it reports
---------------
- Account equity   -> last row of data/equity_log.csv ("equity" column)
- Today's P&L      -> equity_log day-over-day delta; falls back to the sum of
                      realized P&L from trade_log.jsonl for today's date when
                      equity_log has < 2 rows (or is missing)
- Open positions   -> net signed share qty per symbol derived from the
                      action=="entry" records in trade_log.jsonl (BUY = +qty,
                      SELL = -qty), skipping canceled/rejected orders. Symbols
                      that net to zero are treated as flat. See NOTE below.
- Bot status       -> Windows service "BattureBot-Main" (RUNNING / STOPPED)

NOTE on open positions: the local trade log is the source the task specified.
It records order *intent* (many rows are pending_fill retries) and same-day
round-trips, so the net-share figure is a trade-log-derived view, not a broker
reconciliation. For authoritative fills the live bot reconciles against Alpaca
/v2/positions (see widget_server.py). Treat the count here as "net exposure per
symbol implied by the local log."

Usage:
    python fetch_dashboard_data.py
"""

import csv
import datetime
import json
import os
import subprocess
import sys

# ---------------------------------------------------------------------------
# Locate the BattureBot project root (where data/ lives).
#
# When developing, this script sits in <root>/dashboard/ so the data dir is one
# level up. After the skin is copied to %APPDATA%\Rainmeter\Skins\BattureBot\
# the data files are NOT alongside it, so we fall back to BATTURE_ROOT.
# Edit BATTURE_ROOT if your project lives somewhere else.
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
SERVICE_NAME = "BattureBot-Main"

OUT_FILE = os.path.join(_HERE, "BattureData.inc")

# Rainmeter colors (R,G,B,A)
GREEN = "0,230,118,255"
RED = "255,68,68,255"
GOLD = "255,215,64,255"
MUTED = "112,112,160,255"
TEXT = "232,232,240,255"


# ---------------------------------------------------------------------------
# Readers (each returns plain data and never raises)
# ---------------------------------------------------------------------------
def read_equity():
    """Return (equity, prev_equity, date_str). Any value may be None."""
    if not os.path.exists(EQUITY_LOG):
        return None, None, None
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
        return None, None, None
    if not rows:
        return None, None, None
    equity, date_str = rows[-1]
    prev = rows[-2][0] if len(rows) >= 2 else None
    return equity, prev, date_str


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


def open_positions(recs):
    """
    Net signed share quantity per symbol from action=="entry" records.
    BUY = +qty, SELL = -qty. Skips canceled/rejected orders. Symbols that net
    to zero are dropped. Returns list of (symbol, net_qty) sorted by |qty| desc.
    """
    net = {}
    for r in recs:
        if r.get("action") != "entry":
            continue
        if (r.get("fill_status") or "").lower() in ("canceled", "cancelled", "rejected"):
            continue
        sym = r.get("symbol")
        side = (r.get("side") or "").upper()
        try:
            qty = int(float(r.get("qty", 0) or 0))
        except (TypeError, ValueError):
            continue
        if not sym or qty == 0:
            continue
        signed = -qty if side == "SELL" else qty
        net[sym] = net.get(sym, 0) + signed
    items = [(s, q) for s, q in net.items() if q != 0]
    items.sort(key=lambda kv: abs(kv[1]), reverse=True)
    return items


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
# Compose + write
# ---------------------------------------------------------------------------
def build_vars():
    now = datetime.datetime.now()
    today = now.strftime("%Y-%m-%d")

    equity, prev_equity, eq_date = read_equity()
    recs = read_trade_log()
    positions = open_positions(recs)

    # --- equity display ---
    if equity is not None:
        equity_str = "${:,.2f}".format(equity)
    else:
        equity_str = "N/A (equity_log.csv not found)"

    # --- today's P&L: prefer equity_log delta, fall back to realized trades ---
    pnl = None
    pnl_source = ""
    if equity is not None and prev_equity is not None:
        pnl = equity - prev_equity
        pnl_source = "equity delta"
    else:
        pnl = todays_realized_pnl(recs, today)
        pnl_source = "realized today"

    pnl_pct = None
    if equity is not None and prev_equity not in (None, 0):
        pnl_pct = (equity - prev_equity) / prev_equity * 100.0

    if pnl is None:
        pnl_str = "N/A"
        pnl_color = MUTED
    else:
        sign = "+" if pnl >= 0 else "-"
        pct_part = ""
        if pnl_pct is not None:
            pct_part = "  ({}{:.2f}%)".format("+" if pnl_pct >= 0 else "-", abs(pnl_pct))
        pnl_str = "{}${:,.2f}{}".format(sign, abs(pnl), pct_part)
        pnl_color = GREEN if pnl > 0 else RED if pnl < 0 else MUTED

    # --- positions display ---
    pos_count = len(positions)
    # Rainmeter renders the built-in #CRLF# token as a line break inside a
    # meter's Text; \n is NOT interpreted, so join with #CRLF#.
    if positions:
        pos_lines = "#CRLF#".join(
            "{}  {}{}".format(sym, "+" if q > 0 else "", q) for sym, q in positions[:8]
        )
        if pos_count > 8:
            pos_lines += "#CRLF#(+{} more)".format(pos_count - 8)
    else:
        pos_lines = "No open positions"

    # --- bot status ---
    running = bot_running()
    if running is True:
        bot_str, bot_color = "RUNNING", GREEN
    elif running is False:
        bot_str, bot_color = "STOPPED", RED
    else:
        bot_str, bot_color = "UNKNOWN", GOLD

    return {
        "Equity": equity_str,
        "EquityDate": eq_date or today,
        "TodayPnL": pnl_str,
        "PnLColor": pnl_color,
        "PnLSource": pnl_source,
        "PosCount": str(pos_count),
        "PosList": pos_lines,
        "BotStatus": bot_str,
        "BotColor": bot_color,
        "LastUpdate": now.strftime("%Y-%m-%d %H:%M:%S"),
    }


def write_inc(vars_):
    lines = ["[Variables]"]
    for k, v in vars_.items():
        lines.append("{}={}".format(k, v))
    content = "\n".join(lines) + "\n"
    # Write atomically-ish: temp then replace, so Rainmeter never reads a
    # half-written file.
    tmp = OUT_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(content)
    os.replace(tmp, OUT_FILE)


def main():
    try:
        vars_ = build_vars()
    except Exception as exc:
        # Never leave the skin without a file; surface the error instead.
        vars_ = {
            "Equity": "ERROR",
            "EquityDate": "",
            "TodayPnL": "N/A",
            "PnLColor": GOLD,
            "PnLSource": "error",
            "PosCount": "0",
            "PosList": "fetch error: {}".format(exc)[:120],
            "BotStatus": "UNKNOWN",
            "BotColor": GOLD,
            "LastUpdate": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    write_inc(vars_)
    # Also echo to stdout for debugging / CommandMeasure logs.
    for k, v in vars_.items():
        print("{}={}".format(k, v))


if __name__ == "__main__":
    main()
