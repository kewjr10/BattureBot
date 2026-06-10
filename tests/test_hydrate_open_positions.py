"""
test_hydrate_open_positions.py
==============================
Regression tests for the un-hydrated open_positions bug (2026-06-10).

self.open_positions is the bot's first-line duplicate-entry guard
(scan_symbol returns early when ``symbol in self.open_positions``). It is held
only in memory and is NEVER persisted, so every NSSM restart starts the process
with an empty dict. A held equity position is therefore invisible to the guard
on the first scan after a restart, and the scanner re-enters it. This caused
AAPL to re-fire 21x and 16x across separate days.

Fix under test: SwingTradingBot._hydrate_open_positions(), called from __init__
before the first scan cycle. It reads /v2/positions and maps each EQUITY
position into a Position keyed by symbol so the dup-guard sees it on cycle 1.
Protective stop/target levels are reconstructed so the close-based monitor does
not fire a spurious exit (a $0 stop makes a short's
``close >= min(stop, trail)`` always true -> instant phantom stop-out).

Self-contained stub preamble mirrors test_duplicate_entry.py.
"""

from __future__ import annotations

import os
import sys
import types
from unittest.mock import MagicMock

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)


def _make_stub(name: str, **attrs) -> types.ModuleType:
    mod = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    return mod


for _stub_name, _stub_attrs in [
    ("config", dict(
        SCHWAB_CLIENT_ID="fake-id", SCHWAB_CLIENT_SECRET="fake-secret",
        SCHWAB_ACCOUNT_ID="fake-acct", BROKER_MODE="BACKTEST",
        TRADING_MODE="PAPER", EXPECTED_ACCOUNT_SUFFIX="",
        ANTHROPIC_API_KEY="", ALPACA_API_KEY="", ALPACA_SECRET_KEY="",
    )),
    ("schwab_auth", {}),
    ("anthropic", {}),
    ("notifier", dict(send_alert=MagicMock())),
    ("macro_sentinel", dict(get_signal_block=MagicMock(return_value={}))),
    ("morning_scan", dict(run_morning_scan=MagicMock())),
    ("daily_status", dict(main=MagicMock())),
    ("daily_review", dict(run_daily_review=MagicMock())),
]:
    if _stub_name not in sys.modules:
        _m = _make_stub(_stub_name, **_stub_attrs)
        if _stub_name == "schwab_auth":
            _m.SchwabTokenManager = MagicMock()
        if _stub_name == "anthropic":
            _m.Anthropic = MagicMock()
        if _stub_name == "notifier":
            _m.SlackAlerter = MagicMock()
        sys.modules[_stub_name] = _m

if "schedule" not in sys.modules:
    _sch = _make_stub("schedule")
    _sch.every = MagicMock(return_value=MagicMock())
    sys.modules["schedule"] = _sch

import pandas as pd  # noqa: E402

for _mod_name in ("options_broker", "moonshot_layer", "wheel_layer", "forex_layer", "futures_layer"):
    if _mod_name not in sys.modules:
        _m = _make_stub(_mod_name)
        _cls = MagicMock()
        _cls.return_value = MagicMock()
        for _attr in ("AlpacaOptionsBroker", "MoonshotLayer", "WheelLayer",
                      "ForexLayer", "FuturesLayer"):
            setattr(_m, _attr, _cls)
        sys.modules[_mod_name] = _m

for _stub_name, _attr, _val in [
    ("contrarian_monitor", "contrarian_threshold_bump", MagicMock(return_value=0.0)),
    ("execution_score", "execution_threshold_bump", MagicMock(return_value=0.0)),
]:
    if _stub_name not in sys.modules:
        _m = _make_stub(_stub_name)
        setattr(_m, _attr, _val)
        sys.modules[_stub_name] = _m

if "hold_classifier" not in sys.modules:
    _hc = _make_stub("hold_classifier", is_hold_candidate=MagicMock(return_value=None))
    _hc.HoldSignal = MagicMock()
    sys.modules["hold_classifier"] = _hc

if "yfinance" not in sys.modules:
    _yf = _make_stub("yfinance")
    _yf.download = MagicMock(return_value=pd.DataFrame())
    _yf.Ticker = MagicMock(return_value=MagicMock(calendar=None))
    sys.modules["yfinance"] = _yf

import swing_trading_bot_v2 as bot_mod  # noqa: E402
from swing_trading_bot_v2 import SwingTradingBot  # noqa: E402


def _bot(positions=None, open_orders=None, positions_raise=False) -> SwingTradingBot:
    b = SwingTradingBot.__new__(SwingTradingBot)
    b.open_positions = {}
    b.broker = MagicMock()
    if positions_raise:
        b.broker.get_positions = MagicMock(side_effect=RuntimeError("alpaca 500"))
    else:
        b.broker.get_positions = MagicMock(return_value=positions if positions is not None else [])
    b.broker.get_open_orders = MagicMock(return_value=open_orders or [])
    return b


class TestHydrateOpenPositions:
    def test_long_position_hydrated(self):
        b = _bot(positions=[
            {"symbol": "AAPL", "qty": "100", "side": "long", "avg_entry_price": "200.00"},
        ])
        b._hydrate_open_positions()
        assert "AAPL" in b.open_positions
        pos = b.open_positions["AAPL"]
        assert pos.action == "BUY"
        assert pos.entry_price == 200.0
        assert pos.position_size == 100
        assert pos.fill_status == "open"
        # Don't auto-scale-in a hydrated position (scale-in state is unknown).
        assert pos.scale_in_done is True
        # Protective stop strictly between 0 and entry; target above entry.
        assert 0 < pos.stop_loss < pos.entry_price
        assert pos.take_profit_full > pos.entry_price
        assert pos.take_profit_partial > pos.entry_price

    def test_short_position_hydrated_no_spurious_stop(self):
        # Alpaca shorts: signed-negative qty, side "short".
        b = _bot(positions=[
            {"symbol": "JPM", "qty": "-50", "side": "short", "avg_entry_price": "310.00"},
        ])
        b._hydrate_open_positions()
        pos = b.open_positions["JPM"]
        assert pos.action == "SELL"
        assert pos.position_size == 50
        # Short stop ABOVE entry and strictly positive — guarantees
        # min(stop_loss, grad_trail) can never collapse onto $0 (which would
        # make the close-based short-stop check fire on cycle 1).
        assert pos.stop_loss > pos.entry_price
        assert pos.take_profit_full < pos.entry_price
        assert pos.take_profit_partial < pos.entry_price

    def test_infers_side_from_signed_qty_when_side_missing(self):
        b = _bot(positions=[
            {"symbol": "NVDA", "qty": "-25", "avg_entry_price": "120.00"},
        ])
        b._hydrate_open_positions()
        assert b.open_positions["NVDA"].action == "SELL"
        assert b.open_positions["NVDA"].position_size == 25

    def test_uses_live_resting_stop_price(self):
        # The authoritative protective level is the resting GTC stop leg at the
        # broker, not a reconstructed estimate.
        b = _bot(
            positions=[{"symbol": "AAPL", "qty": "100", "side": "long", "avg_entry_price": "200.00"}],
            open_orders=[{"symbol": "AAPL", "side": "sell", "type": "stop",
                          "stop_price": "190.50", "id": "stop-aapl", "status": "held"}],
        )
        b._hydrate_open_positions()
        pos = b.open_positions["AAPL"]
        assert pos.stop_loss == 190.50
        assert pos.stop_order_id == "stop-aapl"

    def test_captures_resting_take_profit_order_id(self):
        b = _bot(
            positions=[{"symbol": "AAPL", "qty": "100", "side": "long", "avg_entry_price": "200.00"}],
            open_orders=[{"symbol": "AAPL", "side": "sell", "type": "limit",
                          "limit_price": "224.00", "id": "tp-aapl", "status": "held"}],
        )
        b._hydrate_open_positions()
        assert b.open_positions["AAPL"].tp_order_id == "tp-aapl"

    def test_skips_option_legs(self):
        # OCC option contracts are reconciled by _refresh_active_hedges, not here.
        b = _bot(positions=[
            {"symbol": "AAPL250117P00190000", "qty": "1", "side": "long", "avg_entry_price": "3.50"},
        ])
        b._hydrate_open_positions()
        assert b.open_positions == {}

    def test_dup_guard_sees_hydrated_position(self):
        # The first statement of scan_symbol is the dup-guard:
        #   if symbol in self.open_positions: return None
        b = _bot(positions=[
            {"symbol": "AAPL", "qty": "100", "side": "long", "avg_entry_price": "200.00"},
        ])
        b._hydrate_open_positions()
        assert b.scan_symbol("AAPL", 100_000.0) is None

    def test_broker_error_leaves_positions_empty(self, caplog):
        b = _bot(positions_raise=True)
        with caplog.at_level("WARNING"):
            b._hydrate_open_positions()  # must not raise
        assert b.open_positions == {}

    def test_skips_zero_qty(self):
        b = _bot(positions=[
            {"symbol": "AAPL", "qty": "0", "side": "long", "avg_entry_price": "200.00"},
        ])
        b._hydrate_open_positions()
        assert b.open_positions == {}

    def test_skips_nonpositive_entry_price(self):
        b = _bot(positions=[
            {"symbol": "AAPL", "qty": "100", "side": "long", "avg_entry_price": "0"},
        ])
        b._hydrate_open_positions()
        assert b.open_positions == {}

    def test_dict_shape_simbroker(self):
        # SimBroker (BACKTEST) returns dict[symbol] -> {...}.
        b = _bot(positions={"MSFT": {"qty": 40, "side": "long", "avg_entry_price": 400.0}})
        b._hydrate_open_positions()
        assert "MSFT" in b.open_positions
        assert b.open_positions["MSFT"].position_size == 40
        assert b.open_positions["MSFT"].action == "BUY"

    def test_does_not_overwrite_existing_tracked_position(self):
        b = _bot(positions=[
            {"symbol": "AAPL", "qty": "100", "side": "long", "avg_entry_price": "200.00"},
        ])
        sentinel = bot_mod.Position(
            symbol="AAPL", action="BUY", entry_price=150.0, stop_loss=145.0,
            take_profit_partial=159.0, take_profit_full=168.0, position_size=10,
        )
        b.open_positions["AAPL"] = sentinel
        b._hydrate_open_positions()
        assert b.open_positions["AAPL"] is sentinel  # untouched
