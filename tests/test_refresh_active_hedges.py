"""
test_active_hedges_refresh.py
=============================
Tests for SwingTradingBot._refresh_active_hedges — the per-scan-cycle sync of
data/active_hedges.json against live Alpaca positions.

Coordinator requirement (2026-06-10): the hedge tracker must be refreshed from
live broker truth at the start of every decision-making run so no hedge
decision (the _requires_hedge entry guard, eod_concentration_check, or
_portfolio_compliance_scan) ever reads a stale file.

Self-contained stub setup (idempotent — mirrors test_bp_phantom_and_fill_status.py)
so the file runs both standalone and inside the full suite, regardless of
collection order. The conftest.py autouse fixture redirects _ACTIVE_HEDGES_PATH
to a temp file, so these tests never touch the production tracker.
"""

from __future__ import annotations

import os
import sys
import types
from unittest.mock import MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# PATH / STUB SETUP  (mirror test_batturebot.py so stubs are idempotent)
# ---------------------------------------------------------------------------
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

# Layer stubs
for _mod_name in ("options_broker", "moonshot_layer", "wheel_layer", "forex_layer", "futures_layer"):
    if _mod_name not in sys.modules:
        _m = _make_stub(_mod_name)
        _cls = MagicMock()
        _cls.return_value = MagicMock()
        if _mod_name == "options_broker":
            _m.AlpacaOptionsBroker = _cls
        elif _mod_name == "moonshot_layer":
            _m.MoonshotLayer = _cls
        elif _mod_name == "wheel_layer":
            _m.WheelLayer = _cls
        elif _mod_name == "forex_layer":
            _m.ForexLayer = _cls
        elif _mod_name == "futures_layer":
            _m.FuturesLayer = _cls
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


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def _bot_with_broker(positions, open_orders=None) -> SwingTradingBot:
    """Bare SwingTradingBot whose broker returns the given positions/orders.

    _refresh_active_hedges only touches self.broker and the module-level
    sidecar helpers, so a __new__ instance with a MagicMock broker suffices.
    """
    b = SwingTradingBot.__new__(SwingTradingBot)
    b.broker = MagicMock()
    b.broker.get_positions = MagicMock(return_value=positions)
    b.broker.get_open_orders = MagicMock(
        return_value=[] if open_orders is None else open_orders
    )
    return b


class TestRefreshActiveHedges:
    """Two-way reconciliation of the sidecar against live broker truth."""

    def test_removes_entry_whose_contract_is_no_longer_held(self):
        # AAPL hedge closed; XOVR hedge still held. AAPL must be dropped.
        bot_mod.record_hedge("AAPL", "AAPL260717P00295000", 1)
        bot_mod.record_hedge("XOVR", "XOVR260717P00019000", 20)
        b = _bot_with_broker([
            {"symbol": "XOVR", "qty": "2000", "side": "long", "asset_class": "us_equity"},
            {"symbol": "XOVR260717P00019000", "qty": "20", "side": "long", "asset_class": "us_option"},
        ])
        changed = b._refresh_active_hedges()
        data = bot_mod._read_active_hedges()
        assert changed is True
        assert "AAPL" not in data
        assert "XOVR" in data

    def test_spares_in_flight_hedge_with_open_order(self):
        # Hedge submitted last cycle, recorded but NOT yet filled: absent from
        # /v2/positions but present as an open order. It must NOT be stripped —
        # stripping it would let _has_existing_hedge return False and stack a
        # duplicate protective leg.
        bot_mod.record_hedge("DDOG", "DDOG260918P00070000", 2)
        b = _bot_with_broker(
            positions=[
                {"symbol": "DDOG", "qty": "300", "side": "long", "asset_class": "us_equity"},
            ],
            open_orders=[
                {"symbol": "DDOG260918P00070000", "qty": "2", "side": "buy", "status": "new"},
            ],
        )
        changed = b._refresh_active_hedges()
        data = bot_mod._read_active_hedges()
        assert changed is False
        assert "DDOG" in data
        assert data["DDOG"]["symbol"] == "DDOG260918P00070000"

    def test_adds_untracked_put_protecting_held_equity(self):
        # LUV put held against LUV equity but never recorded — should be added.
        b = _bot_with_broker([
            {"symbol": "LUV", "qty": "500", "side": "long", "asset_class": "us_equity"},
            {"symbol": "LUV260717P00040000", "qty": "5", "side": "long", "asset_class": "us_option"},
        ])
        changed = b._refresh_active_hedges()
        data = bot_mod._read_active_hedges()
        assert changed is True
        assert data.get("LUV", {}).get("symbol") == "LUV260717P00040000"
        assert data["LUV"]["qty"] == 5

    def test_does_not_add_standalone_put_without_held_equity(self):
        # A long put with no underlying equity is a directional position, not a
        # concentration hedge — do not adopt it into the tracker.
        b = _bot_with_broker([
            {"symbol": "SPY260710P00715000", "qty": "1", "side": "long", "asset_class": "us_option"},
        ])
        changed = b._refresh_active_hedges()
        data = bot_mod._read_active_hedges()
        assert changed is False
        assert "SPY" not in data

    def test_api_failure_leaves_file_untouched_and_does_not_raise(self):
        bot_mod.record_hedge("XOVR", "XOVR260717P00019000", 20)
        b = _bot_with_broker([])
        b.broker.get_positions = MagicMock(side_effect=RuntimeError("alpaca down"))
        changed = b._refresh_active_hedges()  # must not raise
        data = bot_mod._read_active_hedges()
        assert changed is False
        assert data.get("XOVR", {}).get("symbol") == "XOVR260717P00019000"
