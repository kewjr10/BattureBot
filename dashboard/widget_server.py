# -*- coding: utf-8 -*-
"""
BattureBot Dashboard Server
Serves /data endpoint for the orbital widget.
Run from: BattureBot/ root directory (so config.py is on sys.path).

Usage:
    python dashboard/widget_server.py

Port: 7731
"""

import json
import os
import sys
import time
import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs
import traceback

# -- Bootstrap: add BattureBot root to sys.path so we can import config --------
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# -- Optional deps -------------------------------------------------------------
try:
    import requests as _req
    _HAS_REQUESTS = True
except ImportError:
    _HAS_REQUESTS = False

try:
    import psutil
    _HAS_PSUTIL = True
except ImportError:
    _HAS_PSUTIL = False

# -- Constants -----------------------------------------------------------------
PORT = 7731
ALPACA_BASE = "https://paper-api.alpaca.markets"
DATA_DIR    = os.path.join(ROOT, "data")
AGENTS_DIR  = os.path.join(ROOT, "agents")
TRADE_LOG   = os.path.join(DATA_DIR, "trade_log.jsonl")
EQUITY_LOG  = os.path.join(DATA_DIR, "equity_log.csv")
BOT_NAME    = "swing_trading_bot_v2.py"
BOT_LOG     = os.path.join(ROOT, "trading_bot_v2.log")


# -- Alpaca helpers ------------------------------------------------------------

def _alpaca_headers():
    """Build Alpaca auth headers from config.py; returns {} on failure."""
    try:
        import config
        return {
            "APCA-API-KEY-ID":     getattr(config, "ALPACA_API_KEY",    ""),
            "APCA-API-SECRET-KEY": getattr(config, "ALPACA_SECRET_KEY", ""),
            "Content-Type":        "application/json",
        }
    except Exception:
        return {}


def _alpaca_get(path, params=None):
    """GET from Alpaca paper API. Returns parsed JSON or None."""
    if not _HAS_REQUESTS:
        return None
    headers = _alpaca_headers()
    if not headers.get("APCA-API-KEY-ID"):
        return None
    try:
        resp = _req.get(f"{ALPACA_BASE}{path}", headers=headers,
                        params=params, timeout=8)
        resp.raise_for_status()
        return resp.json()
    except Exception:
        return None


# -- Data readers --------------------------------------------------------------

def read_account():
    """Return {'equity': float, 'buying_power': float, 'last_equity': float}."""
    data = _alpaca_get("/v2/account")
    if data:
        return {
            "equity":        float(data.get("equity", 0)),
            "buying_power":  float(data.get("buying_power", 0)),
            "last_equity":   float(data.get("last_equity", 0)),
            "portfolio_value": float(data.get("portfolio_value", 0)),
        }
    return {"equity": 0, "buying_power": 0, "last_equity": 0, "portfolio_value": 0}


def read_positions():
    """Return list of position dicts."""
    raw = _alpaca_get("/v2/positions")
    if not raw:
        return []
    positions = []
    for p in raw:
        try:
            positions.append({
                "symbol":         p.get("symbol", ""),
                "qty":            int(float(p.get("qty", 0))),
                "side":           p.get("side", "long"),
                "entry_price":    float(p.get("avg_entry_price", 0)),
                "current_price":  float(p.get("current_price", 0)),
                "market_value":   float(p.get("market_value", 0)),
                "unrealized_pnl": float(p.get("unrealized_pl", 0)),
                "unrealized_pct": float(p.get("unrealized_plpc", 0)) * 100,
            })
        except Exception:
            continue
    return positions


def read_open_orders():
    """Return list of open order dicts."""
    raw = _alpaca_get("/v2/orders", params={"status": "open", "limit": 50})
    if not raw:
        return []
    orders = []
    for o in raw:
        try:
            orders.append({
                "id":          o.get("id", "")[:8],
                "symbol":      o.get("symbol", ""),
                "side":        o.get("side", ""),
                "type":        o.get("type", ""),
                "qty":         o.get("qty") or o.get("notional", "?"),
                "limit_price": o.get("limit_price"),
                "stop_price":  o.get("stop_price"),
                "status":      o.get("status", ""),
                "submitted_at": o.get("submitted_at", ""),
            })
        except Exception:
            continue
    return orders


def read_trade_log(period_days=None):
    """
    Read trade_log.jsonl.
    period_days=None - all time, 1 - today, 7 - 1W, 30 - 1M
    Returns {'pnl': float, 'trade_count': int, 'recent': [last 5 trades]}.
    """
    if not os.path.exists(TRADE_LOG):
        return {"pnl": 0.0, "trade_count": 0, "recent": []}

    cutoff = None
    if period_days is not None:
        cutoff = (datetime.datetime.now() - datetime.timedelta(days=period_days)).date()

    trades = []
    try:
        with open(TRADE_LOG, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    t = json.loads(line)
                    if cutoff:
                        trade_date_str = t.get("exit_date") or t.get("date", "")
                        if trade_date_str:
                            trade_date = datetime.date.fromisoformat(trade_date_str[:10])
                            if trade_date < cutoff:
                                continue
                    trades.append(t)
                except Exception:
                    continue
    except Exception:
        return {"pnl": 0.0, "trade_count": 0, "recent": []}

    total_pnl = sum(float(t.get("pnl", 0)) for t in trades)
    recent = []
    for t in trades[-5:]:
        recent.append({
            "symbol":      t.get("symbol", ""),
            "date":        t.get("exit_date") or t.get("date", ""),
            "pnl":         float(t.get("pnl", 0)),
            "pnl_pct":     float(t.get("pnl_pct", 0)) * 100,
            "exit_reason": t.get("exit_reason", ""),
            "layer":       t.get("layer", "SWING"),
        })

    return {
        "pnl":         total_pnl,
        "trade_count": len(trades),
        "recent":      list(reversed(recent)),  # newest first
    }


def read_equity_history():
    """
    Read equity_log.csv if present (ts,equity columns).
    Returns list of {ts, equity} dicts for sparkline use.
    Falls back to [] if missing.
    """
    if not os.path.exists(EQUITY_LOG):
        return []
    rows = []
    try:
        with open(EQUITY_LOG, "r", encoding="utf-8") as fh:
            header = fh.readline()
            for line in fh:
                parts = line.strip().split(",")
                if len(parts) >= 2:
                    try:
                        rows.append({"ts": parts[0].strip(), "equity": float(parts[1])})
                    except Exception:
                        continue
    except Exception:
        return []
    # Return last 90 points for sparkline
    return rows[-90:]


def read_agent_health():
    """
    Returns {'running': bool, 'last_scan': str, 'last_trade': str, 'log_age_mins': float}.
    """
    # Check if bot process is running
    bot_running = False
    if _HAS_PSUTIL:
        try:
            for proc in psutil.process_iter(["name", "cmdline"]):
                cmdline = " ".join(proc.info.get("cmdline") or [])
                if BOT_NAME in cmdline:
                    bot_running = True
                    break
        except Exception:
            pass

    # Last scan: use bot log file mtime
    last_scan = None
    log_age_mins = None
    if os.path.exists(BOT_LOG):
        try:
            mtime = os.path.getmtime(BOT_LOG)
            last_scan = datetime.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
            log_age_mins = (time.time() - mtime) / 60
        except Exception:
            pass

    # Last trade: last line of trade_log.jsonl
    last_trade = None
    if os.path.exists(TRADE_LOG):
        try:
            with open(TRADE_LOG, "rb") as fh:
                fh.seek(0, 2)
                size = fh.tell()
                if size > 0:
                    fh.seek(max(0, size - 1024))
                    tail = fh.read().decode("utf-8", errors="ignore")
                    lines = [l for l in tail.splitlines() if l.strip()]
                    if lines:
                        last_t = json.loads(lines[-1])
                        last_trade = last_t.get("exit_date") or last_t.get("date", "")
        except Exception:
            pass

    # Agent log files - newest mtime across all agent logs
    agent_log_ts = None
    try:
        agent_logs = [
            os.path.join(AGENTS_DIR, f)
            for f in os.listdir(AGENTS_DIR)
            if f.endswith("_log.md")
        ]
        if agent_logs:
            newest = max(os.path.getmtime(f) for f in agent_logs)
            agent_log_ts = datetime.datetime.fromtimestamp(newest).strftime("%Y-%m-%d %H:%M")
    except Exception:
        pass

    return {
        "bot_running":    bot_running,
        "last_scan":      last_scan,
        "log_age_mins":   round(log_age_mins, 1) if log_age_mins is not None else None,
        "last_trade":     last_trade,
        "agent_log_ts":   agent_log_ts,
    }


def read_oanda_account():
    """
    Try to fetch OANDA practice account summary and open positions.

    Returns a dict suitable for embedding in the /data JSON payload:
      configured  bool    — True when SDK + credentials are available
      equity      float|None
      day_pnl     float|None  (always None — OANDA has no clean intra-day source)
      day_pnl_pct float|None
      pos_count   int
      positions   list[dict]
      error       str|None

    Never raises.
    """
    try:
        from forex_broker import OANDABroker  # noqa: PLC0415
    except ImportError:
        return {"configured": False, "reason": "forex_broker not importable",
                "equity": None, "day_pnl": None, "day_pnl_pct": None,
                "pos_count": 0, "positions": [], "error": None}

    try:
        import config as _cfg
        api_key    = getattr(_cfg, "OANDA_API_KEY",    "") or ""
        account_id = getattr(_cfg, "OANDA_ACCOUNT_ID", "") or ""
    except Exception:
        api_key, account_id = "", ""

    if not api_key or not account_id:
        return {"configured": False, "reason": "credentials not set",
                "equity": None, "day_pnl": None, "day_pnl_pct": None,
                "pos_count": 0, "positions": [], "error": None}

    result = {
        "configured": True,
        "equity": None, "day_pnl": None, "day_pnl_pct": None,
        "pos_count": 0, "positions": [], "error": None,
    }
    try:
        oanda = OANDABroker(api_key=api_key, account_id=account_id, practice=True)
        acct  = oanda.get_account()
        result["equity"] = float(acct.get("equity", 0.0) or 0.0)
        raw_pos = oanda.get_positions() or []
        positions = []
        for p in raw_pos:
            sym = p.get("symbol", "")
            positions.append({
                "symbol":         sym,
                "qty":            float(p.get("qty", 0) or 0),
                "side":           p.get("side", "long"),
                "unrealized_pnl": float(p.get("unrealized_pl", 0) or 0),
                "unrealized_pct": 0.0,
                "entry_price":    float(p.get("avg_entry_price", 0) or 0),
                "current_price":  0.0,
            })
        result["positions"] = positions
        result["pos_count"] = len(positions)
    except Exception as exc:
        result["error"] = str(exc)[:200]

    return result


def read_watchlist_scores():
    """
    Return watchlist entries. Prefers 'score' field if present;
    otherwise returns all _additions sorted by date (newest first).
    """
    wl_path = os.path.join(ROOT, "watchlist.json")
    if not os.path.exists(wl_path):
        return []
    try:
        with open(wl_path, "r", encoding="utf-8") as fh:
            wl = json.load(fh)
        entries = wl.get("_additions", [])
        result = []
        for e in entries:
            reason = e.get("reason", "")
            # Truncate reason to ~60 chars
            short_reason = reason[:60] + "-" if len(reason) > 60 else reason
            result.append({
                "symbol": e.get("symbol", ""),
                "score":  e.get("score"),          # may be None
                "added":  e.get("added", ""),
                "reason": short_reason,
            })
        # Sort: scored entries first (desc), then by added date (newest first)
        scored   = [r for r in result if r["score"] is not None]
        unscored = [r for r in result if r["score"] is None]
        scored.sort(key=lambda x: x["score"], reverse=True)
        unscored.sort(key=lambda x: x["added"], reverse=True)
        return (scored + unscored)[:12]
    except Exception:
        return []


# -- Compose full payload -------------------------------------------------------

def build_payload(period="today"):
    """Build the complete JSON payload for the dashboard."""
    period_map = {"today": 1, "1W": 7, "1M": 30, "all": None}
    period_days = period_map.get(period, 1)

    account   = read_account()
    positions = read_positions()
    orders    = read_open_orders()
    trades    = read_trade_log(period_days)
    equity_h  = read_equity_history()
    health    = read_agent_health()
    watchlist = read_watchlist_scores()
    oanda     = read_oanda_account()

    # Day P&L from Alpaca account
    day_pnl   = account["equity"] - account["last_equity"] if account["equity"] else 0
    day_pnl_pct = (day_pnl / account["last_equity"] * 100) if account["last_equity"] else 0

    # Combined totals
    alpaca_eq = account["equity"] or 0
    oanda_eq  = (oanda["equity"] or 0) if oanda.get("configured") else 0
    total_eq  = alpaca_eq + oanda_eq

    return {
        "ts":          datetime.datetime.now().isoformat(),
        "period":      period,
        "account": {
            "equity":       account["equity"],
            "buying_power": account["buying_power"],
            "day_pnl":      day_pnl,
            "day_pnl_pct":  day_pnl_pct,
        },
        "oanda":  oanda,
        "totals": {
            "equity":    total_eq,
            "day_pnl":   day_pnl,    # OANDA intra-day P&L not available
            "day_pnl_pct": day_pnl_pct,
        },
        "pnl": {
            "total":       trades["pnl"],
            "trade_count": trades["trade_count"],
            "recent":      trades["recent"],
        },
        "positions":  positions,
        "orders":     orders,
        "health":     health,
        "watchlist":  watchlist,
        "equity_history": equity_h,
        "pos_count":  len(positions),
        "order_count": len(orders),
    }


# -- HTTP handler ---------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):

    def log_message(self, fmt, *args):
        # Suppress default access log spam; only print errors
        pass

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def do_OPTIONS(self):
        self.send_response(200)
        self._cors()
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        qs     = parse_qs(parsed.query)

        if parsed.path == "/data":
            period = qs.get("period", ["today"])[0]
            try:
                payload = build_payload(period)
                body = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self._cors()
                self.end_headers()
                self.wfile.write(body)
            except Exception as e:
                error_body = json.dumps({"error": str(e), "trace": traceback.format_exc()}).encode()
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(error_body)))
                self._cors()
                self.end_headers()
                self.wfile.write(error_body)
                print(f"[ERROR] /data: {e}\n{traceback.format_exc()}")

        elif parsed.path == "/health":
            body = b'{"status":"ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self._cors()
            self.end_headers()
            self.wfile.write(body)

        else:
            self.send_response(404)
            self.end_headers()


# -- Main -----------