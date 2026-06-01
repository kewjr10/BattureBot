"""Hedge leg only — equity buy already submitted (order 1ac6d1c1...).

Looks up QQQ put with strike near $720, ~30 DTE, using strike_price filters
to avoid the 200-row pagination limit.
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


def get_qqq_price(key: str, secret: str) -> float:
    status, resp = alpaca("GET", "/v2/positions/QQQ", key, secret)
    if status == 200 and isinstance(resp, dict):
        try:
            return float(resp.get("current_price", 0) or 0)
        except Exception:
            return 0.0
    return 0.0


def find_put_hedge(key: str, secret: str) -> tuple[str | None, dict]:
    target_expiries = ["2026-06-30", "2026-06-19", "2026-07-03"]
    px = get_qqq_price(key, secret)
    debug: dict = {"current_qqq": px, "candidates": []}

    for exp in target_expiries:
        # Use strike filter to skip the 200-row pagination limit
        path = (
            "/v2/options/contracts?underlying_symbols=QQQ"
            f"&expiration_date={exp}"
            "&type=put&status=active&limit=200"
            "&strike_price_gte=700&strike_price_lte=740"
        )
        status, resp = alpaca("GET", path, key, secret)
        if status != 200 or not isinstance(resp, dict):
            debug["candidates"].append({"expiry": exp, "status": status, "error": str(resp)[:200]})
            continue
        contracts = resp.get("option_contracts", []) or []
        if not contracts:
            debug["candidates"].append({"expiry": exp, "count": 0})
            continue

        strikes = []
        for c in contracts:
            try:
                strikes.append((float(c.get("strike_price", 0)), c))
            except Exception:
                pass
        strikes.sort(key=lambda t: t[0])
        debug["candidates"].append({
            "expiry": exp,
            "count": len(strikes),
            "strikes": [round(s, 1) for s, _ in strikes[:25]],
        })

        # Exact 720
        for k, c in strikes:
            if abs(k - 720.0) < 0.01:
                return c["symbol"], debug

        # Nearest OTM (strike below current px)
        if px > 0:
            below = [(k, c) for k, c in strikes if k < px]
            if below:
                below.sort(key=lambda t: px - t[0])
                return below[0][1]["symbol"], debug
        # Else: closest to 720
        strikes.sort(key=lambda t: abs(t[0] - 720.0))
        if strikes:
            return strikes[0][1]["symbol"], debug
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


def log_md(entries: list[dict]) -> None:
    LOG_MD.parent.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    lines = [f"\n## {ts} — Coordinator-directed: QQQ put hedge (continuation)\n"]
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
    rows: list[dict] = []

    sym, debug = find_put_hedge(key, secret)
    print(f"chosen_symbol={sym}")
    print(f"debug={json.dumps(debug)[:800]}")

    if not sym:
        rows.append({
            "action": "HEDGE_LOOKUP_FAILED",
            "symbol": None, "side": "buy", "qty": 1,
            "order_id": "", "status": "no_contract_found", "http": "",
            "note": json.dumps(debug)[:600],
        })
        log_md(rows); log_jsonl(rows)
        return 3

    hedge = submit_put_hedge(key, secret, sym, 11.20)
    h_id = hedge.get("id", "")
    h_status = hedge.get("status", "")
    h_http = hedge.get("_http_status", "")
    print(f"hedge order_id={h_id} status={h_status} http={h_http}")
    rows.append({
        "action": "BUY_TO_OPEN_OPTION_HEDGE",
        "symbol": sym, "side": "buy", "qty": 1,
        "limit_price": 11.20,
        "order_id": h_id, "status": h_status, "http": h_http,
        "raw": hedge,
        "note": f"resolved via expiry-scan with strike filter; debug={json.dumps(debug)[:300]}",
    })

    # Position snapshot
    s, p = alpaca("GET", "/v2/positions/QQQ", key, secret)
    qty = p.get("qty", "unknown") if isinstance(p, dict) else "unknown"
    rows.append({
        "action": "POSITION_SNAPSHOT",
        "symbol": "QQQ", "side": "long", "qty": qty,
        "order_id": "", "status": "snapshot", "http": s,
    })

    log_md(rows); log_jsonl(rows)
    print(f"QQQ qty={qty}")
    return 0 if h_http in (200, 201) else 4


if __name__ == "__main__":
    sys.exit(main())
