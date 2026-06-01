"""
margin_ledger.py — in-process buying-power encumbrance ledger.

Reserves (encumbers) BP at the moment a stop/bracket order is placed so the
account cannot oversell its protective coverage if multiple stops fire close
together. Reservations are persisted to data/bp_encumbered.json so a bot
restart does not lose accounting.

API:
    encumber(symbol, qty, price, order_id) -> float  (returns notional reserved)
    release(order_id)                      -> bool   (True if a reservation was removed)
    available_bp(account_bp)               -> float  (account_bp minus total encumbered)
    encumbered_total()                     -> float  (sum of all open reservations)
    get_reservation(order_id)              -> dict|None  (lookup helper)
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from typing import Optional

_LEDGER_PATH = os.path.join(os.path.dirname(__file__), "data", "bp_encumbered.json")
_LOCK = threading.Lock()


def _load() -> list[dict]:
    if not os.path.exists(_LEDGER_PATH):
        return []
    try:
        with open(_LEDGER_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def _save(entries: list[dict]) -> None:
    os.makedirs(os.path.dirname(_LEDGER_PATH), exist_ok=True)
    tmp_path = _LEDGER_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(entries, fh, indent=2)
    os.replace(tmp_path, _LEDGER_PATH)


def encumber(symbol: str, qty: float, price: float, order_id: str) -> float:
    """Reserve qty*price BP for `order_id`. Returns the notional reserved.

    If `order_id` is already in the ledger, the existing reservation is replaced
    (idempotent for retries with the same id)."""
    notional = float(qty) * float(price)
    entry = {
        "symbol": str(symbol),
        "qty": float(qty),
        "price": float(price),
        "notional": notional,
        "order_id": str(order_id),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    with _LOCK:
        entries = _load()
        entries = [e for e in entries if e.get("order_id") != entry["order_id"]]
        entries.append(entry)
        _save(entries)
    return notional


def release(order_id: str) -> bool:
    """Free the reservation for `order_id`. Returns True if a row was removed."""
    if not order_id:
        return False
    with _LOCK:
        entries = _load()
        before = len(entries)
        entries = [e for e in entries if e.get("order_id") != str(order_id)]
        removed = len(entries) < before
        if removed:
            _save(entries)
    return removed


def available_bp(account_bp: float) -> float:
    """Return account_bp minus the sum of all open encumbrances."""
    return float(account_bp) - encumbered_total()


def encumbered_total() -> float:
    """Sum of all open reservations."""
    with _LOCK:
        entries = _load()
    return float(sum(e.get("notional", 0.0) for e in entries))


def get_reservation(order_id: str) -> Optional[dict]:
    """Lookup the reservation row for `order_id`, or None."""
    if not order_id:
        return None
    with _LOCK:
        entries = _load()
    for e in entries:
        if e.get("order_id") == str(order_id):
            return e
    return None


if __name__ == "__main__":
    # Self-test: encumber $50K, verify available against $100K = $50K, release,
    # verify available returns to $100K.
    test_oid = "self_test_order_001"

    release(test_oid)
    start_total = encumbered_total()

    reserved = encumber("TEST", qty=500, price=100.0, order_id=test_oid)
    assert reserved == 50_000.0, f"expected reserved=50000 got {reserved}"

    avail = available_bp(100_000.0)
    expected_avail = 100_000.0 - 50_000.0 - start_total
    assert abs(avail - expected_avail) < 1e-6, (
        f"available_bp=$ {avail:,.2f} expected $ {expected_avail:,.2f} "
        f"(start_total=$ {start_total:,.2f})"
    )

    row = get_reservation(test_oid)
    assert row is not None and row["notional"] == 50_000.0, f"lookup failed: {row}"

    removed = release(test_oid)
    assert removed, "release() returned False — reservation not removed"

    avail_after = available_bp(100_000.0)
    expected_after = 100_000.0 - start_total
    assert abs(avail_after - expected_after) < 1e-6, (
        f"available_bp after release=$ {avail_after:,.2f} expected "
        f"$ {expected_after:,.2f}"
    )

    print("margin_ledger self-test PASSED")
    print(f"  encumber($50K)         -> reserved=$ {reserved:,.2f}")
    print(f"  available_bp($100K)    -> $ {avail:,.2f}")
    print(f"  release()              -> removed={removed}")
    print(f"  available_bp after rel -> $ {avail_after:,.2f}")
