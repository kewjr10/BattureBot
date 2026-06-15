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
    reconcile(open_order_ids)              -> list[dict]  (drop reservations not in broker's open orders)
    reconcile_safe(open_order_ids, protected_symbols) -> tuple[list[dict], list[dict]]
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
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, _LEDGER_PATH)


def encumber(symbol: str, qty: float, price: float, order_id: str) -> float:
    """Reserve qty*price BP for `order_id`. Returns the notional reserved.

    Deduplicates on BOTH order_id and symbol: any existing reservation with the
    same order_id (idempotent retries) OR the same symbol (a re-placed stop whose
    prior reservation was never released) is dropped before the new entry is
    appended. A symbol carries at most one open reservation — this is what stops
    phantom reservations from accumulating across re-placed stops."""
    notional = float(qty) * float(price)
    # Symbol is stored verbatim (reconcile_safe matches case-insensitively), but
    # the symbol dedup below — and symbol_encumbered — must compare case-
    # insensitively too. Otherwise a reservation made with one casing isn't
    # found with another, creating a second reservation for the same ticker and
    # defeating the duplicate-entry guard.
    entry = {
        "symbol": str(symbol),
        "qty": float(qty),
        "price": float(price),
        "notional": notional,
        "order_id": str(order_id),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    _entry_sym_u = entry["symbol"].upper()
    with _LOCK:
        entries = _load()
        entries = [
            e
            for e in entries
            if e.get("order_id") != entry["order_id"]
            and str(e.get("symbol", "")).upper() != _entry_sym_u
        ]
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


def reconcile(open_order_ids) -> list[dict]:
    """Drop every reservation whose order_id is not in `open_order_ids`.

    Run at startup to purge phantom reservations left behind when a stop order
    was cancelled or filled but its release() never executed (crash, partial
    update, etc.). `open_order_ids` is the set of order ids currently open at
    the broker (e.g. ids from /v2/orders?status=open). Returns the list of
    removed (stale) entries so the caller can log what was freed."""
    valid = {str(o) for o in (open_order_ids or [])}
    with _LOCK:
        entries = _load()
        kept = [e for e in entries if str(e.get("order_id")) in valid]
        removed = [e for e in entries if str(e.get("order_id")) not in valid]
        if removed:
            _save(kept)
    return removed


def reconcile_safe(
    open_order_ids,
    protected_symbols=None,
) -> tuple[list[dict], list[dict]]:
    """Like ``reconcile``, but never clears a reservation for a symbol that has
    a confirmed open position at the broker.

    The plain ``reconcile`` keyed purely on open *order* ids.  That is correct
    for true phantom reservations (no position, no order), but produces a false
    positive when a position's *entry* order has already filled (it disappears
    from open orders) yet the equity is still on the books.  Clearing that
    reservation incorrectly frees BP headroom and lets the bot re-enter the
    same symbol — the XOVR double-position bug (C-BP-PHANTOM-001).

    Args:
        open_order_ids:   Iterable of broker order IDs currently open.
        protected_symbols: Iterable of ticker symbols that have confirmed
            non-zero positions at the broker.  Reservations for these symbols
            are retained regardless of order status.

    Returns:
        (removed, skipped_protected)
        ``removed``           — entries that were cleared (true phantoms).
        ``skipped_protected`` — entries that would have been cleared but were
            retained because a live broker position was found for that symbol.
    """
    valid = {str(o) for o in (open_order_ids or [])}
    safe = {str(s).upper() for s in (protected_symbols or [])}
    with _LOCK:
        entries = _load()
        kept: list[dict] = []
        removed: list[dict] = []
        skipped_protected: list[dict] = []
        for e in entries:
            order_id_match = str(e.get("order_id")) in valid
            symbol_protected = str(e.get("symbol", "")).upper() in safe
            if order_id_match or symbol_protected:
                kept.append(e)
                if not order_id_match and symbol_protected:
                    # Would have been removed by plain reconcile, but a live
                    # broker position exists — keep and report separately.
                    skipped_protected.append(e)
            else:
                removed.append(e)
        if removed or skipped_protected:
            _save(kept)
        return removed, skipped_protected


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


def symbol_encumbered(symbol: str) -> bool:
    """True if an open BP reservation exists for `symbol`.

    Read-only accessor used by the entry-side duplicate guard
    (SwingTradingBot._duplicate_entry_blocked) to detect an in-flight bracket
    whose order the broker's open-orders list has not yet surfaced (eventual
    consistency, or a restart mid-flight). A symbol carries at most one open
    reservation (see ``encumber``), so presence == an active/in-flight bracket.
    """
    if not symbol:
        return False
    target = str(symbol).upper()
    with _LOCK:
        entries = _load()
    # Case-insensitive match: encumber now stores upper-case, but a pre-existing
    # persisted ledger may hold mixed-case entries — upper-case both sides.
    return any(str(e.get("symbol", "")).upper() == target for e in entries)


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
