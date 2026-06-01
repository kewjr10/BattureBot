"""Read-only verification for the has_hedge fix (Step 3).

Does NOT place, cancel, or modify any orders. It only:
  1. GET /v2/positions from the Alpaca paper account
  2. Normalizes positions exactly like _check_compliance
  3. Runs the EXACT patched has_hedge logic (steps 1/2/3) against the
     real positions, for each underlying with an option hedge candidate
  4. Prints has_hedge True/False per underlying
"""
import json
import urllib.request

import config
# Same module-level helpers the patched code uses:
from swing_trading_bot_v2 import _read_active_hedges, _OCC_PREFIX_RE

BASE = "https://paper-api.alpaca.markets"


def get_positions():
    req = urllib.request.Request(
        BASE + "/v2/positions",
        headers={
            "APCA-API-KEY-ID": config.ALPACA_API_KEY,
            "APCA-API-SECRET-KEY": config.ALPACA_SECRET_KEY,
        },
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def get_open_orders():
    req = urllib.request.Request(
        BASE + "/v2/orders?status=open&limit=500",
        headers={
            "APCA-API-KEY-ID": config.ALPACA_API_KEY,
            "APCA-API-SECRET-KEY": config.ALPACA_SECRET_KEY,
        },
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def has_hedge_for(symbol, positions, live_orders):
    """Verbatim copy of the patched logic block in _check_compliance."""
    has_hedge = False

    # (1) active_hedges.json sidecar
    _hedge_records = _read_active_hedges()
    _rec = _hedge_records.get(symbol) or _hedge_records.get(symbol.upper())
    if isinstance(_rec, dict) and _rec.get("symbol"):
        has_hedge = True
    step1 = has_hedge

    # (2) actual broker option positions
    step2 = False
    if not has_hedge:
        for bp in positions:
            osym = (bp.get("symbol") or "").upper()
            m = _OCC_PREFIX_RE.match(osym)
            if not m or m.group(1) != symbol.upper():
                continue
            opt_type = osym[len(m.group(1)) + 6]
            if opt_type != "P":
                continue
            _side = (bp.get("side") or "").lower()
            try:
                _q = float(bp.get("qty", 0) or 0)
            except Exception:
                _q = 0.0
            if _side == "long" or _q > 0:
                has_hedge = True
                step2 = True
                break

    # (3) fall back to open orders
    step3 = False
    if not has_hedge:
        for o in live_orders:
            osym = o.get("symbol", "") or ""
            if (
                osym.startswith(symbol)
                and len(osym) > len(symbol)
                and osym[len(symbol)].isdigit()
            ):
                has_hedge = True
                step3 = True
                break

    return has_hedge, (step1, step2, step3)


def main():
    raw = get_positions()
    positions = list(raw) if isinstance(raw, list) else []
    live_orders = get_open_orders()

    print(f"=== {len(positions)} positions, {len(live_orders)} open orders ===\n")

    option_positions = []
    underlyings = set()
    for p in positions:
        sym = (p.get("symbol") or "").upper()
        m = _OCC_PREFIX_RE.match(sym)
        if m:
            option_positions.append(p)
            underlyings.add(m.group(1))
            opt_type = sym[len(m.group(1)) + 6]
            print(f"OPTION POS: {sym}  type={opt_type}  side={p.get('side')}  qty={p.get('qty')}  underlying={m.group(1)}")

    print(f"\nactive_hedges.json keys: {list(_read_active_hedges().keys())}\n")

    # Test every underlying that has an option position, plus DDOG explicitly.
    test_syms = sorted(underlyings | {"DDOG"})
    for sym in test_syms:
        hh, steps = has_hedge_for(sym, positions, live_orders)
        verdict = "WOULD-NOT-BUY (correct)" if hh else "WOULD BUY ANOTHER PUT (bug!)"
        print(f"{sym}: has_hedge={hh}  [sidecar={steps[0]} broker_pos={steps[1]} open_order={steps[2]}]  -> {verdict}")


if __name__ == "__main__":
    main()
