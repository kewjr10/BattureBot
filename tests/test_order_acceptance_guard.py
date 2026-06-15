"""
Order-acceptance guard for the FOREX and FUTURES SWING layers.

Bug fixed (kaizen cycle 2): both ForexLayer.check_entries and
FuturesLayer.check_entries captured the broker order result but never checked
it. A rejected / errored order was therefore still appended to `self.positions`
and reported as a successful "ENTRY" — a phantom position. The guard now skips
recording the position on any non-accepted broker status.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from _real_modules import load_real  # noqa: E402

fut = load_real("futures_layer")
fx = load_real("forex_layer")


class _RejectBroker:
    """Broker that rejects every order (simulates Alpaca 'rejected')."""

    def __init__(self, status="rejected"):
        self.orders = []
        self._status = status

    def place_order(self, symbol, qty, side):
        self.orders.append((symbol, qty, side))
        return {"status": self._status, "id": "REJECTED"}

    # ForexLayer prefers this if present
    def place_bracket_order_simple(self, symbol, qty, side):
        self.orders.append((symbol, qty, side))
        return {"status": self._status, "id": "REJECTED"}


class _AcceptBroker:
    def __init__(self):
        self.orders = []

    def place_order(self, symbol, qty, side):
        self.orders.append((symbol, qty, side))
        return {"status": "accepted", "id": "OK"}

    def place_bracket_order_simple(self, symbol, qty, side):
        self.orders.append((symbol, qty, side))
        return {"status": "accepted", "id": "OK"}


# ── FUTURES layer ────────────────────────────────────────────────────────────
def _futures_layer(tmp_path, monkeypatch, broker, signals):
    monkeypatch.setattr(fut, "_get_price", lambda etf: 100.0)
    monkeypatch.setattr(fut, "_POS_FILE", str(tmp_path / "fp.json"))
    layer = fut.FuturesLayer(broker, lambda: 100000.0)
    layer.positions = []
    monkeypatch.setattr(layer, "get_futures_signals", lambda md, st: list(signals))
    return layer


def test_futures_rejected_order_not_recorded(tmp_path, monkeypatch):
    sig = [{"etf": "GLD", "signal_key": "gold_bull", "direction": "buy",
            "confidence": 0.70, "rationale": "test"}]
    broker = _RejectBroker()
    layer = _futures_layer(tmp_path, monkeypatch, broker, sig)
    opened = layer.check_entries({"risk_score": 10.0}, "bull")
    assert broker.orders, "broker.place_order should have been attempted"
    assert opened == [], "rejected order must not be reported as opened"
    assert layer.positions == [], "rejected order must not be recorded as a position"


def test_futures_accepted_order_is_recorded(tmp_path, monkeypatch):
    sig = [{"etf": "GLD", "signal_key": "gold_bull", "direction": "buy",
            "confidence": 0.70, "rationale": "test"}]
    broker = _AcceptBroker()
    layer = _futures_layer(tmp_path, monkeypatch, broker, sig)
    opened = layer.check_entries({"risk_score": 10.0}, "bull")
    assert len(opened) == 1
    assert len(layer.positions) == 1


# ── FOREX layer ──────────────────────────────────────────────────────────────
def _forex_layer(tmp_path, monkeypatch, broker, signals):
    monkeypatch.setattr(fx, "_get_price", lambda etf: 100.0)
    monkeypatch.setattr(fx, "_POS_FILE", str(tmp_path / "fxp.json"))
    layer = fx.ForexLayer(broker, lambda: 100000.0)
    layer.positions = []
    monkeypatch.setattr(layer, "get_forex_signals", lambda md: list(signals))
    return layer


def test_forex_rejected_order_not_recorded(tmp_path, monkeypatch):
    sig = [{"etf": "FXE", "signal_key": "eur_long", "direction": "buy",
            "confidence": 0.99, "rationale": "test"}]
    broker = _RejectBroker()
    layer = _forex_layer(tmp_path, monkeypatch, broker, sig)
    opened = layer.check_entries({})
    assert broker.orders, "broker order should have been attempted"
    assert opened == [], "rejected order must not be reported as opened"
    assert layer.positions == [], "rejected order must not be recorded as a position"


def test_forex_accepted_order_is_recorded(tmp_path, monkeypatch):
    sig = [{"etf": "FXE", "signal_key": "eur_long", "direction": "buy",
            "confidence": 0.99, "rationale": "test"}]
    broker = _AcceptBroker()
    layer = _forex_layer(tmp_path, monkeypatch, broker, sig)
    opened = layer.check_entries({})
    assert len(opened) == 1
    assert len(layer.positions) == 1
