"""
test_exit_remediation_2026_06_16.py
===================================
Regression tests for the 2026-06-16 exit-logic remediation:

  Item 2  FORCE_EXIT must cancel ALL working orders for the symbol before the
          market exit (shares held by a resting TP cause Alpaca 403 "insufficient
          qty available"), and retry the exit once if the 403 still occurs.
  Item 3  A 404/422 on cancel means the order already filled/expired — treat as
          "already gone, proceed with exit", not a warning that strands the qty.
  Item 4  A FAILED / rejected market exit must NOT book the close or arm the
          same-day re-entry block (GS was wrongly blocked on 2026-06-15).

Items 1 (OVERNIGHT_HOLD_GATE window) and 5 (after-hours dormancy) are covered by
test_overnight_gate_window.py and test_after_hours_dormancy.py.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime
from unittest.mock import MagicMock

import pytest
import requests

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import swing_trading_bot_v2 as s  # noqa: E402


# ───────────────────────────────────────────────────────────────────────────
# Test doubles
# ───────────────────────────────────────────────────────────────────────────
class _Resp:
    def __init__(self, status_code: int):
        self.status_code = status_code


def _http_error(code: int, msg: str = "") -> requests.HTTPError:
    """Mirror how AlpacaBroker raises: HTTPError carrying the response + code."""
    return requests.HTTPError(f"{code} {msg}", response=_Resp(code))


class FakeBroker:
    """Minimal broker stub for the exit paths under test."""

    def __init__(self, open_orders=None, held_symbols=("AAPL",)):
        self._open_orders = list(open_orders or [])
        self._held = set(held_symbols)
        self.canceled: list[str] = []
        # oid -> Exception to raise on cancel (else success)
        self.cancel_raises: dict = {}
        # scripted place_order outcomes; each item is a dict (success) or an
        # Exception to raise. Consumed left-to-right per call.
        self.place_script: list = [{"status": "accepted", "id": "ord-1"}]
        self.place_calls: list = []

    # — order book —
    def get_open_orders(self):
        return list(self._open_orders)

    def cancel_order_by_id(self, oid):
        self.canceled.append(oid)
        exc = self.cancel_raises.get(oid)
        if exc:
            raise exc

    # — positions (force-exit "still held?" check) —
    def get_positions(self):
        return [{"symbol": sym, "qty": "10"} for sym in self._held]

    # — order placement —
    def place_order(self, symbol, qty, side, order_type="market",
                    time_in_force="day"):
        self.place_calls.append((symbol, qty, side, order_type, time_in_force))
        outcome = self.place_script[min(len(self.place_calls) - 1,
                                        len(self.place_script) - 1)]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _make_bot(broker):
    b = s.SwingTradingBot.__new__(s.SwingTradingBot)
    b.broker = broker
    b._same_day_exits = set()
    return b


def _pos(symbol="AAPL", action="BUY", size=10, stop_id="", tp_id=""):
    p = MagicMock()
    p.symbol = symbol
    p.action = action
    p.position_size = size
    p.stop_order_id = stop_id
    p.tp_order_id = tp_id
    return p


# ───────────────────────────────────────────────────────────────────────────
# Item 3 — HTTP status classification: 404/422 == "already gone"
# ───────────────────────────────────────────────────────────────────────────
def test_status_code_from_response():
    assert s._http_status_code(_http_error(422)) == 422


def test_status_code_parsed_from_message_when_no_response():
    exc = requests.HTTPError("422 cancel_order(abc) failed: {...}")
    assert s._http_status_code(exc) == 422


def test_422_and_404_are_already_gone():
    assert s._order_already_gone(_http_error(422)) is True
    assert s._order_already_gone(_http_error(404)) is True


def test_403_is_not_already_gone():
    assert s._order_already_gone(_http_error(403, "insufficient qty")) is False


def test_cancel_exit_orders_treats_422_as_gone_not_warning():
    """A 422 cancelling the TP must not raise and must not leave it 'pending'."""
    broker = FakeBroker()
    broker.cancel_raises["tp-1"] = _http_error(422, "order not cancelable")
    bot = _make_bot(broker)
    pos = _pos(stop_id="", tp_id="tp-1")
    # Must not raise — the 422 is swallowed as "already gone".
    bot._cancel_exit_orders("AAPL", pos)
    assert "tp-1" in broker.canceled


# ───────────────────────────────────────────────────────────────────────────
# Item 2 — cancel ALL orders for a symbol before the market exit
# ───────────────────────────────────────────────────────────────────────────
def test_cancel_all_orders_for_symbol_only_targets_that_symbol():
    broker = FakeBroker(open_orders=[
        {"id": "a1", "symbol": "AAPL", "side": "sell"},
        {"id": "a2", "symbol": "AAPL", "side": "buy"},
        {"id": "m1", "symbol": "MSFT", "side": "sell"},
    ])
    bot = _make_bot(broker)
    n = bot._cancel_all_orders_for_symbol("AAPL")
    assert n == 2
    assert set(broker.canceled) == {"a1", "a2"}


def test_cancel_all_counts_422_as_cleared_but_not_403():
    broker = FakeBroker(open_orders=[
        {"id": "gone", "symbol": "AAPL", "side": "sell"},
        {"id": "stuck", "symbol": "AAPL", "side": "sell"},
    ])
    broker.cancel_raises["gone"] = _http_error(422)
    broker.cancel_raises["stuck"] = _http_error(403, "insufficient")
    bot = _make_bot(broker)
    # 'gone' (422) counts as cleared; 'stuck' (403) is a real failure.
    assert bot._cancel_all_orders_for_symbol("AAPL") == 1


def test_force_exit_cancels_all_then_exits(monkeypatch):
    broker = FakeBroker(open_orders=[
        {"id": "tp-resting", "symbol": "AAPL", "side": "sell"},
    ])
    bot = _make_bot(broker)
    bot._close_position = MagicMock()
    pos = _pos()

    ok = bot._force_exit_position("AAPL", pos, 100.0, "overnight_hold_exit")

    assert ok is True
    assert broker.place_calls, "a market exit must be submitted"
    assert "tp-resting" in broker.canceled, "the resting TP must be cancelled first"
    bot._close_position.assert_called_once()


def test_force_exit_retries_once_on_403_insufficient_qty():
    broker = FakeBroker(open_orders=[
        {"id": "tp-resting", "symbol": "AAPL", "side": "sell"},
    ])
    # First market submit 403s (qty still held); second succeeds after re-cancel.
    broker.place_script = [
        _http_error(403, "insufficient qty available"),
        {"status": "accepted", "id": "ord-2"},
    ]
    bot = _make_bot(broker)
    bot._close_position = MagicMock()

    ok = bot._force_exit_position("AAPL", _pos(), 100.0, "time_stop")

    assert ok is True
    assert len(broker.place_calls) == 2, "must retry the market exit exactly once"
    bot._close_position.assert_called_once()


# ───────────────────────────────────────────────────────────────────────────
# Item 4 — a failed/rejected exit must NOT block same-day re-entry
# ───────────────────────────────────────────────────────────────────────────
def test_rejected_status_does_not_book_close_or_block_reentry():
    broker = FakeBroker(held_symbols=("GS",))
    broker.place_script = [{"status": "rejected", "id": "ord-x"}]
    bot = _make_bot(broker)
    bot._close_position = MagicMock()

    ok = bot._force_exit_position("GS", _pos(symbol="GS"), 100.0, "overnight_hold_exit")

    assert ok is False, "a rejected market order is a failed exit"
    bot._close_position.assert_not_called()
    assert "GS" not in bot._same_day_exits, \
        "a symbol whose exit FAILED must not be barred from same-day re-entry"


def test_raised_403_failure_does_not_block_reentry():
    broker = FakeBroker(held_symbols=("GS",))
    # Both attempts 403 with insufficient qty → exit ultimately fails.
    broker.place_script = [
        _http_error(403, "insufficient qty available"),
        _http_error(403, "insufficient qty available"),
    ]
    bot = _make_bot(broker)
    bot._close_position = MagicMock()

    ok = bot._force_exit_position("GS", _pos(symbol="GS"), 100.0, "time_stop")

    assert ok is False
    bot._close_position.assert_not_called()
    assert "GS" not in bot._same_day_exits


def test_add_to_reentry_block_adds_for_normal_exit():
    bot = _make_bot(FakeBroker())
    bot._add_to_reentry_block("AAPL", "time_stop")
    assert "AAPL" in bot._same_day_exits


def test_add_to_reentry_block_skips_trailing_stop():
    bot = _make_bot(FakeBroker())
    bot._add_to_reentry_block("AAPL", "trailing_stop")
    assert "AAPL" not in bot._same_day_exits, \
        "trailing_stop exits stay re-entry eligible"
