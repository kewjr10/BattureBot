"""Coordinator-directed execution: QQQ buy 22 + put hedge.

Reads Alpaca creds from config.py (regex), submits orders to paper API,
logs results to agents/agent_position_monitor_log.md and data/exit_log.jsonl.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib import request as urlrequest
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "config.py"
LOG_MD = ROOT / "agents" / "agent_position_monitor_log.md"
LOG_JSONL = ROOT / "data" / "exit_log.jsonl"
BASE = "https://paper-api.alpaca.markets"


def load_creds() -> tuple[str, str]:
    text = CONFIG.read_text(encoding="utf-8", errors="replace")
    k = re.search(r'ALPACA_API_KEY\s*=\s*"([^"]+)"', text)
    s = re.search(r'ALPACA_SECRET_KEY\s*=\s*"([^"]+)"', text)
    if not k or not s:
        raise RuntimeError("Alpaca credentials not found in config.py")
    return k.group(1), s.group(1)


def alpaca(method: str, path: str, key: str, secret: str, body: dict | None = None) -> tuple[int, dict]:
    url = BASE + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urlrequest.Request(url, data=data, method=method)
    req.add_header("APCA-API-KEY-ID", key)
    req.add_header("APCA-API-SECRET-KEY", secret)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urlrequest.urlopen(req, timeout=30) as resp:
            payload = resp.read().decode("utf-8")
            return resp.status, json.loads(payload) if payload else {}
    except HTTPError as e:
        payload = e.read().decode("utf-8") if e.fp else ""
        try:
            return e.code, json.loads(payload)
        except Exception:
            return e.code, {"error_raw": payload}


def submit_equity_buy(key: str, secret: str) -> dict:
    body = {
        "symbol": "QQQ",
        "qty": "22",
        "side": "buy",
        "type": "market",
        "time_in_force": "day",
    }
    status, resp = alpaca("POST", "/v2/orders", key, secret, body)
    resp["_http_status"] = status
    return resp


def find_put_hedge(key: str, secret: str) -> tuple[str | None, dict]:
    """Look up an OTM put near 30 DTE around $720 strike using the options
    contracts endpoint. Returns (chosen_symbol, debug_info)."""
    # Get current QQQ price for OTM fallback
    status_q, quote = alpaca("GET", "/v2/positions/QQQ", key, secret)
    px = float(quote.get("current_price", 0)) if isinstance(quote, dict) else 0.0
    debug: dict = {"current_qqq": px, "candidates": []}

    target_expiries = ["2026-06-30", "2026-06-19", "2026-07-03"]
    for exp in target_expiries:
        path = (
            "/v2/options/contracts?underlying_symbols=QQQ"
            f"&expiration_date={exp}&type=put&status=active&limit=200"
        )
        status, resp = alpaca("GET", path, key, secret)
        if status != 200 or not isinstance(resp, dict):
            debug["candidates"].append({"expiry": exp, "status": status, "error": str(resp)[:200]})
            continue
        contracts = resp.get("option_contracts", []) or []
        if not contracts:
            debug["candidates"].append({"expiry": exp, "count": 0})
            continue

        # Prefer exact $720; else nearest OTM (strike <= px) ~ 2-4% below
        by_strike: list[tuple[float, dict]] = []
        for c in contracts:
            try:
                k = float(c.get("strike_price", 0))
            except Exception:
                continue
            by_strike.append((k, c))
        by_strike.sort(key=lambda t: t[0])
        debug["candidates"].append({
            "expiry": exp,
            "count": len(by_strike),
            "strike_min": by_strike[0][0] if by_strike else None,
            "strike_max": by_strike[-1][0] if by_strike else None,
        })

        # Exact 720
        for k, c in by_strike:
            if abs(k - 720.0) < 0.01:
                return c["symbol"], debug

        # Nearest OTM (strike below current px), targeting 2-4% below
        if px > 0:
            lo, hi = px * 0.96, px * 0.98
            in_band = [(k, c) for k, c in by_strike if lo <= k <= hi]
            if in_band:
                # Closest to midpoint
                mid = (lo + hi) / 2
                in_band.sort(key=lambda t: abs(t[0] - mid))
                return in_band[0][1]["symbol"], debug
            # Fallback: closest strike below px
            below = [(k, c) for k, c in by_strike if k < px]
            if below:
                below.sort(key=lambda t: px - t[0])
                return below[0][1]["symbol"], debug

    return None, debug


def submit_put_hedge(key: str, secret: str, symbol: str, limit_price: float) -> dict:
    body = {
        "symbol": symbol,
        "qty": "1",
        "side": "buy",
        "type": "limit",
        "limit_price": f"{limit_price:.2f}",
        "time_in_force": "day",
    }
    status, resp = alpaca("POST", "/v2/orders", key, secret, body)
    resp["_http_status"] = status
    return resp


def get_position_qty(key: str, secret: str, symbol: str) -> str:
    status, resp = alpaca("GET", f"/v2/positions/{symbol}", key, secret)
    if status != 200 or not isinstance(resp, dict):
        return "unknown"
    return resp.get("qty", "unknown")


def log_md(entries: list[dict]) -> None:
    LOG_MD.parent.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    lines = [f"\n## {ts} — Coordinator-directed: QQQ +22 shares & put hedge\n"]
    for e in entries:
        lines.append(
            f"- **{e.get('action')}** symbol=`{e.get('symbol')}` side={e.get('side')} "
            f"qty={e.get('qty')} order_id=`{e.get('order_id')}` "
            f"status={e.get('status')} http={e.get('http')}\n"
        )
        if e.get("note"):
            lines.append(f"  - note: {e['note']}\n")
    with LOG_MD.open("a", encoding="utf-8") as f:
        f.writelines(lines)


def log_jsonl(entries: list[dict]) -> None:
    LOG_JSONL.parent.mkdir(parents=True, exist_ok=True)
    with LOG_JSONL.open("a", encoding="utf-8") as f:
        for e in entries:
            rec = {"ts_utc": datetime.now(timezone.utc).isoformat(), **e}
            f.write(json.dumps(rec) + "\n")


def main() -> int:
    key, secret = load_creds()
    log_rows: list[dict] = []

    # 1) Equity buy
    print(">>> Submitting QQQ +22 market buy...")
    eq = submit_equity_buy(key, secret)
    eq_id = eq.get("id", "")
    eq_status = eq.get("status", "")
    eq_http = eq.get("_http_status", "")
    print(f"    order_id={eq_id} status={eq_status} http={eq_http}")
    log_rows.append({
        "action": "BUY_TO_OPEN_EQUITY",
        "symbol": "QQQ",
        "side": "buy",
        "qty": 22,
        "order_id": eq_id,
        "status": eq_status,
        "http": eq_http,
        "raw": eq,
    })
    if eq_http not in (200, 201) or not eq_id:
        print("!!! Equity buy submission failed; aborting hedge leg.")
        log_md(log_rows)
        log_jsonl(log_rows)
        return 2

    # 2) Find + submit put hedge
    print(">>> Resolving put hedge contract...")
    sym, debug = find_put_hedge(key, secret)
    print(f"    chosen_symbol={sym}")
    print(f"    debug={json.dumps(debug)[:500]}")

    if not sym:
        log_rows.append({
            "action": "HEDGE_LOOKUP_FAILED",
            "symbol": None,
            "side": "buy",
            "qty": 1,
            "order_id": "",
            "status": "no_contract_found",
            "http": "",
            "note": json.dumps(debug)[:400],
        })
        log_md(log_rows)
        log_jsonl(log_rows)
        return 3

    print(f">>> Submitting put hedge {sym} @ limit 11.20...")
    hedge = submit_put_hedge(key, secret, sym, 11.20)
    h_id = hedge.get("id", "")
    h_status = hedge.get("status", "")
    h_http = hedge.get("_http_status", "")
    print(f"    order_id={h_id} status={h_status} http={h_http}")
    log_rows.append({
        "action": "BUY_TO_OPEN_OPTION_HEDGE",
        "symbol": sym,
        "side": "buy",
        "qty": 1,
        "limit_price": 11.20,
        "order_id": h_id,
        "status": h_status,
        "http": h_http,
        "raw": hedge,
        "note": f"resolved via expiry-scan; debug={json.dumps(debug)[:200]}",
    })

    # 3) Final state
    final_qty = get_position_qty(key, secret, "QQQ")
    log_rows.append({
        "action": "POSITION_SNAPSHOT",
        "symbol": "QQQ",
        "side": "long",
        "qty": final_qty,
        "order_id": "",
        "status": "snapshot",
        "http": "",
    })

    log_md(log_rows)
    log_jsonl(log_rows)
    print(f">>> Done. QQQ qty={final_qty}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
