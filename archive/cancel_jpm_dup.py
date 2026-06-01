"""One-shot: cancel the duplicate JPM buy-limit @ $263.12.

Keeps the JPM buy-limit @ $261.24 untouched.
Logs the full UUID of the cancelled order to logs/cancel_jpm_dup.log.
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import requests

import config

BASE_URL = "https://paper-api.alpaca.markets"
HEADERS = {
    "APCA-API-KEY-ID": config.ALPACA_API_KEY,
    "APCA-API-SECRET-KEY": config.ALPACA_SECRET_KEY,
}
TARGET_SYM = "JPM"
TARGET_SIDE = "buy"
TARGET_TYPE = "limit"
TARGET_LIMIT = 263.12
KEEP_LIMIT = 261.24
LOG_PATH = Path("logs/cancel_jpm_dup.log")


def log(msg: str) -> None:
    line = f"[{dt.datetime.utcnow().isoformat()}Z] {msg}"
    print(line)
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LOG_PATH.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def main() -> int:
    log("=== cancel_jpm_dup start ===")

    resp = requests.get(
        f"{BASE_URL}/v2/orders",
        headers=HEADERS,
        params={"status": "open", "symbols": TARGET_SYM, "nested": "false"},
        timeout=20,
    )
    if resp.status_code != 200:
        log(f"ERROR list orders: HTTP {resp.status_code} {resp.text}")
        return 2
    orders = resp.json()
    log(f"Fetched {len(orders)} open JPM orders")

    matches = [
        o for o in orders
        if o.get("symbol") == TARGET_SYM
        and o.get("side") == TARGET_SIDE
        and o.get("type") == TARGET_TYPE
        and o.get("limit_price") is not None
        and abs(float(o["limit_price"]) - TARGET_LIMIT) < 0.005
    ]
    keep = [
        o for o in orders
        if o.get("symbol") == TARGET_SYM
        and o.get("side") == TARGET_SIDE
        and o.get("type") == TARGET_TYPE
        and o.get("limit_price") is not None
        and abs(float(o["limit_price"]) - KEEP_LIMIT) < 0.005
    ]
    log(f"Found {len(matches)} match(es) for ${TARGET_LIMIT}; {len(keep)} for ${KEEP_LIMIT} (should be 1 each)")
    for o in matches:
        log(
            f"  match: id={o['id']} qty={o['qty']} limit={o['limit_price']} "
            f"class={o.get('order_class')} status={o['status']}"
        )
    for o in keep:
        log(
            f"  keep:  id={o['id']} qty={o['qty']} limit={o['limit_price']} "
            f"class={o.get('order_class')} status={o['status']}"
        )

    if len(matches) != 1:
        log(f"ABORT: expected exactly 1 match for ${TARGET_LIMIT}, got {len(matches)}")
        return 3
    if len(keep) != 1:
        log(f"ABORT: expected exactly 1 keep order for ${KEEP_LIMIT}, got {len(keep)}")
        return 4

    target = matches[0]
    target_id = target["id"]
    keep_id = keep[0]["id"]
    log(f"Will cancel id={target_id} (JPM buy limit @ {target['limit_price']})")
    log(f"Will preserve id={keep_id} (JPM buy limit @ {keep[0]['limit_price']})")

    del_resp = requests.delete(
        f"{BASE_URL}/v2/orders/{target_id}",
        headers=HEADERS,
        timeout=20,
    )
    log(f"DELETE /v2/orders/{target_id} -> HTTP {del_resp.status_code}")
    if del_resp.text:
        log(f"  body: {del_resp.text[:500]}")

    if del_resp.status_code not in (200, 204, 207):
        log(f"ERROR: cancel HTTP {del_resp.status_code}")
        return 5

    verify = requests.get(
        f"{BASE_URL}/v2/orders/{target_id}",
        headers=HEADERS,
        timeout=20,
    )
    if verify.status_code != 200:
        log(f"ERROR verify: HTTP {verify.status_code} {verify.text}")
        return 6
    final = verify.json()
    log(
        f"Verify: id={final['id']} status={final['status']} "
        f"canceled_at={final.get('canceled_at')}"
    )

    keep_verify = requests.get(
        f"{BASE_URL}/v2/orders/{keep_id}",
        headers=HEADERS,
        timeout=20,
    )
    if keep_verify.status_code == 200:
        kv = keep_verify.json()
        log(
            f"Preserved: id={kv['id']} status={kv['status']} "
            f"limit={kv.get('limit_price')}"
        )
    else:
        log(f"WARN verify keep: HTTP {keep_verify.status_code} {keep_verify.text}")

    accepted = final["status"] in {"canceled", "pending_cancel"}
    log(f"=== cancel_jpm_dup done — accepted={accepted} cancelled_id={target_id} ===")
    return 0 if accepted else 7


if __name__ == "__main__":
    sys.exit(main())
