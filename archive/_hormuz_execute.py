"""Hormuz long-leg execution — coordinator approved.

Single-purpose script:
  1) Hard-asserts BROKER_MODE == "PAPER" and the paper endpoint.
  2) Pulls latest quotes for XOM and USO from Alpaca data API.
  3) If price has moved >3% from the planned limit midpoint, abort and
     flag for coordinator review.
  4) Places a LIMIT bracket order for XOM and USO each.
  5) Appends an audit-trail entry to data/trade_log.jsonl with the
     manually-initiated marker and thesis 'hormuz_structural_long'.

Run-once. Will NOT modify config.py or watchlist.json.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
import config  # noqa: E402

# ── Safety asserts ────────────────────────────────────────────────────────────
assert getattr(config, "BROKER_MODE", "") == "PAPER", "BROKER_MODE must be PAPER"
assert getattr(config, "TRADING_MODE", "") == "PAPER", "TRADING_MODE must be PAPER"

TRADING_URL = "https://paper-api.alpaca.markets"
DATA_URL = "https://data.alpaca.markets"
HEADERS = {
    "APCA-API-KEY-ID":     config.ALPACA_API_KEY,
    "APCA-API-SECRET-KEY": config.ALPACA_SECRET_KEY,
    "Content-Type":        "application/json",
}

# ── Trade plan (coordinator approved) ─────────────────────────────────────────
PLAN = [
    {
        "symbol":      "XOM",
        "qty":         11,
        "limit_price": 147.50,
        "stop_price":  134.00,
        "take_profit": 175.00,
        "entry_lo":    145.00,
        "entry_hi":    148.00,
        "thesis":      "hormuz_structural_long",
        "tier":        "tranche_1_half_size",
        "rationale":   "Long XOM equity leg of Hormuz pair. Structural Brent thesis "
                       "(JPMorgan Sept inventory tightness, no political resolution path). "
                       "Stop $134 below EMA200 — 3.1x ATR cushion vs headline noise. "
                       "T1 $175 reflects $90-95 sustained Brent → $13 EPS × 13.5x. "
                       "Signal hierarchy: structural throughput data > ceasefire headlines.",
    },
    {
        "symbol":      "USO",
        "qty":         12,
        "limit_price": 130.50,
        "stop_price":  118.00,
        "take_profit": 145.00,
        "entry_lo":    128.00,
        "entry_hi":    132.00,
        "thesis":      "hormuz_structural_long",
        "tier":        "tranche_1_half_size",
        "rationale":   "Long USO commodity-vehicle leg of Hormuz pair. Direct Brent proxy. "
                       "Post-ceasefire-headline -13.2% 20d dip; ROC-63 +63.9% confirms "
                       "structural bull intact. Stop $118 just below psych $120 / Apr swing low "
                       "cluster (~2.05x ATR). T1 $145 = mid-channel reversion. "
                       "Signal hierarchy: structural throughput data > ceasefire headlines.",
    },
]

DRIFT_LIMIT_PCT = 0.03  # 3%


def get_account() -> dict:
    r = requests.get(f"{TRADING_URL}/v2/account", headers=HEADERS, timeout=10)
    r.raise_for_status()
    return r.json()


def get_quote(symbol: str) -> dict:
    """Latest trade + quote from Alpaca data API (iex feed for paper)."""
    r = requests.get(
        f"{DATA_URL}/v2/stocks/{symbol}/trades/latest",
        headers=HEADERS,
        params={"feed": "iex"},
        timeout=10,
    )
    r.raise_for_status()
    trade = r.json().get("trade", {}) or {}
    q = requests.get(
        f"{DATA_URL}/v2/stocks/{symbol}/quotes/latest",
        headers=HEADERS,
        params={"feed": "iex"},
        timeout=10,
    )
    q.raise_for_status()
    quote = q.json().get("quote", {}) or {}
    return {
        "symbol":     symbol,
        "last_price": float(trade.get("p", 0.0) or 0.0),
        "last_ts":    trade.get("t", ""),
        "bid":        float(quote.get("bp", 0.0) or 0.0),
        "ask":        float(quote.get("ap", 0.0) or 0.0),
        "quote_ts":   quote.get("t", ""),
    }


def drift_pct(reference: float, planned: float) -> float:
    if planned <= 0:
        return float("inf")
    return abs(reference - planned) / planned


def place_limit_bracket(symbol: str, qty: int, limit_price: float,
                        stop_price: float, take_profit_price: float) -> dict:
    payload = {
        "symbol":        symbol,
        "qty":           str(qty),
        "side":          "buy",
        "type":          "limit",
        "limit_price":   f"{limit_price:.2f}",
        "time_in_force": "gtc",
        "order_class":   "bracket",
        "take_profit":   {"limit_price": f"{take_profit_price:.2f}"},
        "stop_loss":     {"stop_price":  f"{stop_price:.2f}"},
    }
    r = requests.post(f"{TRADING_URL}/v2/orders", headers=HEADERS, json=payload, timeout=10)
    if not r.ok:
        try:
            body = r.json()
        except Exception:
            body = {"text": r.text}
        raise RuntimeError(f"Order rejected ({r.status_code}): {body}")
    return r.json()


def append_trade_log(symbol: str, plan_row: dict, order: dict, quote: dict,
                     entry_price_used: float) -> None:
    legs = order.get("legs") or []
    leg_ids = {}
    for leg in legs:
        t = (leg.get("type") or "").lower()
        if t == "limit":
            leg_ids["take_profit_id"] = leg.get("id", "")
        elif t == "stop":
            leg_ids["stop_loss_id"] = leg.get("id", "")
    entry = {
        "date":              datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "symbol":            symbol,
        "layer":             "SWING",
        "action":            "entry",
        "side":              "BUY",
        "entry_date":        datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "entry_price":       round(entry_price_used, 2),
        "qty":               plan_row["qty"],
        "stop_loss":         plan_row["stop_price"],
        "take_profit":       plan_row["take_profit"],
        "score":             None,  # manual override; no live scoring path
        "signals_at_entry":  {
            "manually_initiated": True,
            "thesis":             plan_row["thesis"],
            "tier":               plan_row["tier"],
            "rationale":          plan_row["rationale"],
            "limit_price":        plan_row["limit_price"],
            "entry_range":        [plan_row["entry_lo"], plan_row["entry_hi"]],
            "ref_quote":          {
                "bid":  quote["bid"],
                "ask":  quote["ask"],
                "last": quote["last_price"],
                "ts":   quote["quote_ts"],
            },
            "scan_report":        "logs/hormuz_trade_scan.md",
        },
        "macro_state_at_entry": {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "source":    "manual_coordinator_approved",
        },
        "order_id":     order.get("id", ""),
        "order_class":  order.get("order_class", ""),
        "order_type":   order.get("type", ""),
        "leg_ids":      leg_ids,
        "fill_status":  order.get("status", "pending_fill"),
    }
    log_path = Path(__file__).parent / "data" / "trade_log.jsonl"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if log_path.exists() and entry["order_id"]:
        with log_path.open("r", encoding="utf-8") as f:
            for line in f:
                try:
                    if json.loads(line).get("order_id") == entry["order_id"]:
                        print(f"  trade_log: {symbol} order_id={entry['order_id'][:8]} "
                              "already logged, skipping.")
                        return
                except Exception:
                    continue
    with log_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
    print(f"  trade_log: appended {symbol} order_id={entry['order_id'][:8]}")


def list_open_orders() -> list:
    r = requests.get(f"{TRADING_URL}/v2/orders",
                     headers=HEADERS, params={"status": "open", "limit": 500},
                     timeout=10)
    r.raise_for_status()
    return r.json()


def get_order(order_id: str) -> dict:
    r = requests.get(f"{TRADING_URL}/v2/orders/{order_id}",
                     headers=HEADERS, params={"nested": "true"}, timeout=10)
    r.raise_for_status()
    return r.json()


def find_existing_bracket(symbol: str) -> dict | None:
    for o in list_open_orders():
        if (o.get("symbol") == symbol
                and o.get("side") == "buy"
                and (o.get("order_class") or "") == "bracket"):
            return get_order(o.get("id", ""))
    return None


def main() -> int:
    print("=" * 70)
    print("Hormuz long-leg execution -- coordinator approved")
    print("=" * 70)

    # 1. Verify paper account is the connected account.
    acct = get_account()
    print(f"\nAlpaca account: {acct.get('account_number','?')}  "
          f"status={acct.get('status','?')}  trading_blocked={acct.get('trading_blocked','?')}")
    print(f"  equity={acct.get('equity','?')}  cash={acct.get('cash','?')}  "
          f"buying_power={acct.get('buying_power','?')}")
    if acct.get("status", "") != "ACTIVE":
        print("ABORT: account status is not ACTIVE.")
        return 2
    if acct.get("trading_blocked"):
        print("ABORT: trading_blocked is True on account.")
        return 2

    # 2. Pull quotes and check drift.
    print("\nQuotes (Alpaca iex feed):")
    results = []
    for row in PLAN:
        q = get_quote(row["symbol"])
        mid = (q["bid"] + q["ask"]) / 2 if q["bid"] > 0 and q["ask"] > 0 else q["last_price"]
        d = drift_pct(mid, row["limit_price"])
        in_range = row["entry_lo"] <= mid <= row["entry_hi"]
        print(f"  {row['symbol']:<4} last={q['last_price']:>8.2f}  "
              f"bid={q['bid']:>8.2f}  ask={q['ask']:>8.2f}  mid={mid:>8.2f}  "
              f"planned_limit={row['limit_price']:>7.2f}  drift={d:.2%}  "
              f"in_range={in_range}")
        results.append({"plan": row, "quote": q, "mid": mid, "drift": d, "in_range": in_range})

    drift_breaches = [r for r in results if r["drift"] > DRIFT_LIMIT_PCT]
    if drift_breaches:
        print("\nABORT: one or more symbols drifted >3% from planned limit.")
        for r in drift_breaches:
            print(f"  {r['plan']['symbol']}: drift {r['drift']:.2%} from limit "
                  f"${r['plan']['limit_price']:.2f} (mid ${r['mid']:.2f})")
        print("Flag for coordinator review.")
        return 3

    # 3. Place orders (skip if a buy/bracket already exists for the symbol).
    print("\nPlacing LIMIT bracket orders...")
    for r in results:
        p = r["plan"]
        existing = find_existing_bracket(p["symbol"])
        if existing is not None:
            print(f"\n  {p['symbol']}: existing bracket detected "
                  f"(id={existing.get('id','?')}, status={existing.get('status','?')}) -- "
                  "backfilling trade_log only, NOT submitting again.")
            append_trade_log(p["symbol"], p, existing, r["quote"], p["limit_price"])
            continue
        print(f"\n  {p['symbol']}: BUY {p['qty']} @ limit ${p['limit_price']:.2f}  "
              f"stop ${p['stop_price']:.2f}  tp ${p['take_profit']:.2f}")
        order = place_limit_bracket(
            p["symbol"], p["qty"], p["limit_price"], p["stop_price"], p["take_profit"],
        )
        # Refetch with nested=true so legs are populated for the audit row.
        order = get_order(order.get("id", "")) if order.get("id") else order
        print(f"    order_id={order.get('id','?')}  status={order.get('status','?')}  "
              f"submitted_at={order.get('submitted_at','?')}")
        append_trade_log(p["symbol"], p, order, r["quote"], p["limit_price"])

    print("\n" + "=" * 70)
    print("DONE. Orders submitted; trade_log.jsonl appended.")
    print("=" * 70)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
