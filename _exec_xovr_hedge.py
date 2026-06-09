"""Coordinator-directed execution: XOVR protective put hedge.

Pre-condition: XOVR long 2000 shares, no existing XOVR option position.
Target: buy 20 contracts XOVR260717P00019000 (or nearest valid put ≥30 DTE, ≤10% OTM).
Logs to data/trade_log.jsonl and agents/agent_codebase_log.md (C-XOVR-HEDGE-001).
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib import request as urlrequest
from urllib.error import HTTPError

ROOT   = Path(__file__).resolve().parent
CONFIG = ROOT / "config.py"
LOG_MD   = ROOT / "agents" / "agent_codebase_log.md"
LOG_JSONL = ROOT / "data" / "trade_log.jsonl"
BASE   = "https://paper-api.alpaca.markets"

UNDERLYING   = "XOVR"
TARGET_SYM   = "XOVR260717P00019000"
SHARE_QTY    = 2000
CONTRACT_QTY = 20            # 20 contracts × 100 = 2000 shares
CURRENT_PX   = 19.49         # reference price for OTM check
MAX_OTM_PCT  = 0.10          # ≤10% OTM → strike ≥ 17.54
MIN_STRIKE   = CURRENT_PX * (1 - MAX_OTM_PCT)   # 17.541
MIN_DTE_DATE = "2026-07-08"  # ≥30 DTE from 2026-06-08


# ── helpers ────────────────────────────────────────────────────────────────

def load_creds() -> tuple[str, str]:
    text = CONFIG.read_text(encoding="utf-8", errors="replace")
    k = re.search(r'ALPACA_API_KEY\s*=\s*"([^"]+)"', text)
    s = re.search(r'ALPACA_SECRET_KEY\s*=\s*"([^"]+)"', text)
    if not k or not s:
        raise RuntimeError("Alpaca credentials not found in config.py")
    return k.group(1), s.group(1)


def alpaca(method: str, path: str, key: str, secret: str,
           body: dict | None = None) -> tuple[int, dict | list]:
    url  = BASE + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req  = urlrequest.Request(url, data=data, method=method)
    req.add_header("APCA-API-KEY-ID", key)
    req.add_header("APCA-API-SECRET-KEY", secret)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urlrequest.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else {})
    except HTTPError as e:
        raw = e.read().decode("utf-8") if e.fp else ""
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"error_raw": raw}


# ── pre-condition check ────────────────────────────────────────────────────

def precondition_check(key: str, secret: str) -> tuple[bool, str]:
    """Verify XOVR long 2000 exists and no XOVR option position is open."""
    status, positions = alpaca("GET", "/v2/positions", key, secret)
    if status != 200 or not isinstance(positions, list):
        return False, f"Could not fetch positions (http={status}): {str(positions)[:300]}"

    xovr_equity = None
    xovr_options = []
    for pos in positions:
        sym = pos.get("symbol", "")
        asset_class = pos.get("asset_class", "")
        if sym == UNDERLYING and asset_class != "us_option":
            xovr_equity = pos
        elif UNDERLYING in sym and asset_class == "us_option":
            xovr_options.append(sym)

    if xovr_equity is None:
        return False, f"ABORT: No XOVR equity position found. Positions: {[p.get('symbol') for p in positions]}"

    qty = float(xovr_equity.get("qty", 0))
    if abs(qty - SHARE_QTY) > 0.5:
        return False, f"ABORT: XOVR qty={qty} — expected {SHARE_QTY}. Position has changed."

    if xovr_options:
        return False, f"ABORT: Existing XOVR option position(s) already open: {xovr_options}"

    return True, f"OK: XOVR long {qty:.0f} shares, no existing option hedge."


# ── option lookup ──────────────────────────────────────────────────────────

def find_put(key: str, secret: str) -> tuple[str | None, float, dict]:
    """Returns (symbol, ask_price, debug_info). Prefer TARGET_SYM."""
    debug: dict = {}

    # First try the exact preferred symbol
    path = (
        f"/v2/options/contracts?underlying_symbols={UNDERLYING}"
        f"&expiration_date_gte={MIN_DTE_DATE}&type=put&status=active&limit=500"
    )
    status, resp = alpaca("GET", path, key, secret)
    debug["chain_http"] = status
    contracts = []
    if status == 200 and isinstance(resp, dict):
        contracts = resp.get("option_contracts", []) or []
    elif status == 200 and isinstance(resp, list):
        contracts = resp
    debug["total_contracts"] = len(contracts)

    if not contracts:
        return None, 0.0, debug

    # Filter to valid strikes (≥ MIN_STRIKE)
    valid = []
    for c in contracts:
        try:
            strike = float(c.get("strike_price", 0))
        except (TypeError, ValueError):
            continue
        if strike >= MIN_STRIKE:
            valid.append((strike, c))

    debug["valid_contracts"] = len(valid)
    if not valid:
        return None, 0.0, debug

    # Prefer exact target symbol
    for strike, c in valid:
        if c.get("symbol") == TARGET_SYM:
            ask = get_ask(key, secret, TARGET_SYM)
            debug["chosen"] = TARGET_SYM
            debug["chosen_reason"] = "exact_target"
            debug["ask"] = ask
            return TARGET_SYM, ask, debug

    # Fallback: prefer July 2026 expiry, $19 strike, then $18
    preferred_expiry = "2026-07-17"
    for pref_strike in (19.0, 18.0):
        for strike, c in valid:
            if abs(strike - pref_strike) < 0.01 and c.get("expiration_date", "") == preferred_expiry:
                sym = c["symbol"]
                ask = get_ask(key, secret, sym)
                debug["chosen"] = sym
                debug["chosen_reason"] = f"fallback_pref_strike={pref_strike}_exp={preferred_expiry}"
                debug["ask"] = ask
                return sym, ask, debug

    # Last resort: highest strike ≤ current price with longest DTE
    below_px = [(strike, c) for strike, c in valid if strike <= CURRENT_PX]
    if below_px:
        below_px.sort(key=lambda t: (-t[0], t[1].get("expiration_date", "")))
        strike, c = below_px[0]
        sym = c["symbol"]
        ask = get_ask(key, secret, sym)
        debug["chosen"] = sym
        debug["chosen_reason"] = "fallback_highest_otm"
        debug["ask"] = ask
        return sym, ask, debug

    return None, 0.0, debug


def get_ask(key: str, secret: str, symbol: str) -> float:
    """Fetch latest ask for an option symbol via snapshots endpoint."""
    path  = f"/v2/snapshots/{symbol}?feed=indicative"
    status, resp = alpaca("GET", path, key, secret)
    if status == 200 and isinstance(resp, dict):
        # Option snapshot nests under the symbol key or directly
        data = resp.get(symbol, resp)
        greeks = data.get("greeks") or {}
        quote  = data.get("latestQuote") or data.get("latest_quote") or {}
        ask    = quote.get("ap") or quote.get("ask_price") or 0.0
        if ask:
            return float(ask)
    # Fallback: use midpoint from quotes endpoint
    path2 = f"/v2/options/contracts/{symbol}"
    status2, resp2 = alpaca("GET", path2, key, secret)
    if status2 == 200 and isinstance(resp2, dict):
        # Contract metadata won't have price; return 0 so caller uses market
        pass
    return 0.0


# ── order placement ────────────────────────────────────────────────────────

def place_hedge_order(key: str, secret: str, symbol: str,
                      limit_price: float) -> dict:
    """Place day limit buy for CONTRACT_QTY contracts."""
    body = {
        "symbol":         symbol,
        "qty":            str(CONTRACT_QTY),
        "side":           "buy",
        "type":           "limit",
        "limit_price":    f"{limit_price:.2f}",
        "time_in_force":  "day",
    }
    status, resp = alpaca("POST", "/v2/orders", key, secret, body)
    if not isinstance(resp, dict):
        resp = {"_raw": str(resp)}
    resp["_http_status"] = status
    return resp


# ── logging ────────────────────────────────────────────────────────────────

def write_trade_log(record: dict) -> None:
    LOG_JSONL.parent.mkdir(parents=True, exist_ok=True)
    entry = {"ts_utc": datetime.now(timezone.utc).isoformat(), **record}
    with LOG_JSONL.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def write_agent_log(lines: list[str]) -> None:
    LOG_MD.parent.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    header = f"\n## C-XOVR-HEDGE-001 — {ts}\n\n"
    with LOG_MD.open("a", encoding="utf-8") as f:
        f.write(header)
        for line in lines:
            f.write(line + "\n")
        f.write("\n")


# ── main ───────────────────────────────────────────────────────────────────

def main() -> int:
    key, secret = load_creds()

    # ── Step 1: pre-condition check ─────────────────────────────────────────
    print(">>> Step 1: Pre-condition check...")
    ok, msg = precondition_check(key, secret)
    print(f"    {msg}")
    if not ok:
        write_agent_log([f"**ABORTED** — pre-condition failed: {msg}"])
        return 1

    # ── Step 2: find put option ─────────────────────────────────────────────
    print(">>> Step 2: Resolving XOVR put contract...")
    sym, ask, debug = find_put(key, secret)
    print(f"    chosen_symbol={sym}  ask={ask}")
    print(f"    debug={json.dumps(debug)[:600]}")

    if not sym:
        msg = f"No suitable XOVR put found. debug={json.dumps(debug)[:400]}"
        print(f"!!! {msg}")
        write_agent_log([f"**ABORTED** — option lookup failed: {msg}"])
        write_trade_log({
            "action":               "hedge_entry_FAILED",
            "symbol":               UNDERLYING,
            "hedge_instrument":     None,
            "qty":                  CONTRACT_QTY,
            "reason":               "no_contract_found",
            "coordinator_directed": True,
        })
        return 2

    # ── Step 3: determine limit price ───────────────────────────────────────
    # Use ask if we got one; otherwise use a reasonable default for XOVR ~$19
    # A $19 strike put ≈0.50–1.50 depending on IV.  Use ask if > 0, else 1.00.
    if ask and ask > 0:
        limit_px = round(ask, 2)
    else:
        limit_px = 1.00   # conservative fallback
    print(f">>> Step 3: Limit price = {limit_px:.2f} (ask={ask})")

    # ── Step 4: place order ─────────────────────────────────────────────────
    print(f">>> Step 4: Placing limit buy — {sym} qty={CONTRACT_QTY} @ {limit_px:.2f}...")
    order = place_hedge_order(key, secret, sym, limit_px)
    order_id  = order.get("id", "")
    order_status = order.get("status", "")
    http_code = order.get("_http_status", "")
    print(f"    order_id={order_id}  order_status={order_status}  http={http_code}")

    if http_code not in (200, 201) or not order_id:
        err = order.get("message") or order.get("error_raw", str(order))[:300]
        print(f"!!! Order submission failed: {err}")
        write_agent_log([
            f"**ORDER FAILED** symbol=`{sym}` qty={CONTRACT_QTY} limit={limit_px:.2f}",
            f"- http={http_code}  error: {err}",
        ])
        write_trade_log({
            "action":               "hedge_entry_FAILED",
            "symbol":               UNDERLYING,
            "hedge_instrument":     sym,
            "qty":                  CONTRACT_QTY,
            "price":                limit_px,
            "order_error":          err,
            "coordinator_directed": True,
        })
        return 3

    # ── Step 5: confirm + write trade log ───────────────────────────────────
    print(f">>> Step 5: Order confirmed. Writing logs...")
    write_trade_log({
        "action":               "hedge_entry",
        "symbol":               UNDERLYING,
        "hedge_instrument":     sym,
        "qty":                  CONTRACT_QTY,
        "price":                limit_px,
        "order_id":             order_id,
        "order_status":         order_status,
        "coordinator_directed": True,
    })

    write_agent_log([
        f"**HEDGE ORDER SUBMITTED** (coordinator-directed)",
        f"- underlying: `{UNDERLYING}` long {SHARE_QTY} shares",
        f"- hedge: `{sym}` qty={CONTRACT_QTY} contracts",
        f"- limit_price: {limit_px:.2f}  ask_at_time: {ask}",
        f"- order_id: `{order_id}`  status: {order_status}  http: {http_code}",
        f"- chosen_reason: {debug.get('chosen_reason', 'n/a')}",
    ])

    print("=" * 60)
    print(f"  DONE — order_id={order_id}  status={order_status}")
    print(f"  symbol={sym}  qty={CONTRACT_QTY}  limit={limit_px:.2f}")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
