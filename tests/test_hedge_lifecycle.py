"""
test_hedge_lifecycle.py
=======================
Tests for the hedge-lifecycle-on-exit rule (coordinator requirement,
2026-06-10).

When an equity position closes, its protective put is dispositioned by the
exit reason:

  * STOP / SIGNAL-REVERSAL / MACRO-VETO exits  -> RETAIN the put. The
    underlying went the wrong direction; the put was right and is now the
    standalone directional trade. It is promoted (``standalone=True``) in
    ``data/active_hedges.json`` and NOT released.
  * TAKE-PROFIT / LIMIT / MAX-HOLD exits        -> CLOSE the put alongside
    the equity. Thesis complete, no reason to hold a now-orphaned hedge.

The exit-reason vocabulary the live bot actually emits (``stop_loss``,
``grad_trail_stop``, ``full_tp``, ``time_stop`` ...) differs from the
forward-looking canonical names in the spec (``stop_fill``, ``trailing_stop``,
``take_profit`` ...). The classifier must recognise BOTH or the feature is
dead-on-arrival in production.

Self-contained stub setup mirrors test_refresh_active_hedges.py so the file
runs standalone and inside the full suite. The conftest.py autouse fixture
redirects _ACTIVE_HEDGES_PATH to a temp file, so these tests never touch the
production tracker.
"""

from __future__ import annotations

import os
import sys
import types
from datetime import date, datetime
from unittest.mock import MagicMock

import pytest

# ---------------------------------------------------------------------------
# PATH / STUB SETUP  (mirror test_refresh_active_hedges.py — idempotent)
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
from swing_trading_bot_v2 import Position, SwingTradingBot  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _bare_bot(positions=None, open_orders=None) -> SwingTradingBot:
    """A __new__ SwingTradingBot with just the attributes the lifecycle paths
    touch. No __init__ (avoids broker/config wiring)."""
    b = SwingTradingBot.__new__(SwingTradingBot)
    b.broker = MagicMock()
    b.broker.get_positions = MagicMock(return_value=positions or [])
    b.broker.get_open_orders = MagicMock(return_value=open_orders or [])
    b.open_positions = {}
    b.daily_realized_pnl = 0.0
    b.daily_start_equity = 0.0
    b.daily_halt = False
    b._cycle_macro_biases = {}
    # _close_position records every exit in the same-day re-entry block; the
    # real __init__ seeds this set (swing_trading_bot_v2.py:2445), so the bare
    # __new__ fixture must too or _close_position raises AttributeError.
    b._same_day_exits = set()
    b._same_day_exits_date = date.today()
    return b


def _mk_pos(symbol="LUV", action="BUY", entry=40.0, size=500) -> Position:
    return Position(
        symbol=symbol, action=action, entry_price=entry, stop_loss=entry * 0.95,
        take_profit_partial=entry * 1.06, take_profit_full=entry * 1.12,
        position_size=size, entry_time=datetime.now(),
    )


# ---------------------------------------------------------------------------
# 1. Exit-reason disposition classifier
# ---------------------------------------------------------------------------

class TestHedgeDisposition:
    RETAIN = [
        # canonical (spec)
        "stop_fill", "trailing_stop", "signal_below_threshold",
        "macro_veto_close", "break_even_stop_fill", "stop_fill_reconciled",
        # live literals
        "stop_loss", "grad_trail_stop", "hold_spy_bear", "hold_trail_12pct",
    ]
    CLOSE = [
        # canonical (spec)
        "take_profit", "limit_fill", "max_hold_10d", "max_hold",
        # live literals
        "full_tp", "partial_tp", "time_stop", "dead_money",
    ]

    @pytest.mark.parametrize("reason", RETAIN)
    def test_retain_reasons(self, reason):
        assert bot_mod._hedge_disposition_for_exit(reason) == "retain"

    @pytest.mark.parametrize("reason", CLOSE)
    def test_close_reasons(self, reason):
        assert bot_mod._hedge_disposition_for_exit(reason) == "close"

    def test_unknown_defaults_to_close(self):
        # Unenumerated reason preserves the pre-change behavior (everything
        # closed) — the safe, least-surprising default.
        assert bot_mod._hedge_disposition_for_exit("some_new_reason") == "close"

    def test_empty_and_none_default_to_close(self):
        assert bot_mod._hedge_disposition_for_exit("") == "close"
        assert bot_mod._hedge_disposition_for_exit(None) == "close"

    def test_case_and_whitespace_insensitive(self):
        assert bot_mod._hedge_disposition_for_exit("  STOP_LOSS ") == "retain"
        assert bot_mod._hedge_disposition_for_exit("Full_TP") == "close"


# ---------------------------------------------------------------------------
# 2. mark_hedge_standalone
# ---------------------------------------------------------------------------

class TestMarkHedgeStandalone:
    def test_promotes_existing_entry_preserving_contract(self):
        bot_mod.record_hedge("LUV", "LUV260717P00040000", 5)
        ok = bot_mod.mark_hedge_standalone("LUV", promoted_from_reason="stop_loss")
        assert ok is True
        rec = bot_mod._read_active_hedges()["LUV"]
        assert rec["standalone"] is True
        assert rec["symbol"] == "LUV260717P00040000"
        assert rec["qty"] == 5
        assert rec["promoted_from"] == "stop_loss"
        assert rec.get("promoted_at")  # timestamp recorded

    def test_no_entry_returns_false_and_creates_nothing(self):
        ok = bot_mod.mark_hedge_standalone("NOPE", promoted_from_reason="stop_loss")
        assert ok is False
        assert "NOPE" not in bot_mod._read_active_hedges()

    def test_idempotent(self):
        bot_mod.record_hedge("DAL", "DAL260717P00075000", 3)
        assert bot_mod.mark_hedge_standalone("DAL", "stop_loss") is True
        assert bot_mod.mark_hedge_standalone("DAL", "stop_loss") is True
        assert bot_mod._read_active_hedges()["DAL"]["standalone"] is True


# ---------------------------------------------------------------------------
# 3. score_standalone_put (pure directional scoring)
# ---------------------------------------------------------------------------

class TestScoreStandalonePut:
    def test_bearish_bias_scores_positive(self):
        # A long put profits from downside, so a bearish underlying is aligned.
        assert bot_mod.score_standalone_put("bearish", 0.0) == 2.0

    def test_bullish_bias_scores_negative(self):
        assert bot_mod.score_standalone_put("bullish", 0.0) == -2.0

    def test_neutral_bias_is_pnl_only(self):
        assert bot_mod.score_standalone_put("neutral", 0.0) == 0.0
        assert bot_mod.score_standalone_put("", 0.0) == 0.0

    def test_pnl_momentum_adds_and_clamps(self):
        # +50% unrealized -> +1.5 ; bearish base +2.0 -> 3.5
        assert bot_mod.score_standalone_put("bearish", 0.5) == 3.5
        # extreme gain clamps the P&L term at +3.0 -> 2.0 + 3.0 = 5.0
        assert bot_mod.score_standalone_put("bearish", 5.0) == 5.0
        # adverse P&L can flip a bullish put deeply negative (clamped -3.0)
        assert bot_mod.score_standalone_put("bullish", -5.0) == -5.0

    def test_delta_scales_conviction(self):
        # delta near 0 (deep OTM) mutes the directional term; ATM amplifies it.
        assert bot_mod.score_standalone_put("bearish", 0.0, delta=0.0) == 1.0
        assert bot_mod.score_standalone_put("bearish", 0.0, delta=0.5) == 1.5
        assert bot_mod.score_standalone_put("bearish", 0.0, delta=1.0) == 2.0

    def test_bad_inputs_do_not_raise(self):
        assert bot_mod.score_standalone_put(None, "x") == 0.0
        assert bot_mod.score_standalone_put("bearish", None) == 2.0


# ---------------------------------------------------------------------------
# 4. _close_position branches on exit reason
# ---------------------------------------------------------------------------

class TestClosePositionBranches:
    def test_stop_exit_retains_hedge_as_standalone(self):
        bot_mod.record_hedge("LUV", "LUV260717P00040000", 5)
        b = _bare_bot()
        b.open_positions["LUV"] = _mk_pos("LUV")
        b._release_hedges_for_underlying = MagicMock()
        b._verify_hedge_release_complete = MagicMock()

        b._close_position("LUV", b.open_positions["LUV"], 38.0, "stop_loss")

        # Hedge promoted, NOT released; no completeness sweep.
        rec = bot_mod._read_active_hedges()["LUV"]
        assert rec["standalone"] is True
        b._release_hedges_for_underlying.assert_not_called()
        b._verify_hedge_release_complete.assert_not_called()
        assert "LUV" not in b.open_positions  # equity still removed

    def test_take_profit_exit_releases_hedge(self):
        bot_mod.record_hedge("DAL", "DAL260717P00075000", 3)
        b = _bare_bot()
        b.open_positions["DAL"] = _mk_pos("DAL", entry=75.0, size=300)
        b._release_hedges_for_underlying = MagicMock()
        b._verify_hedge_release_complete = MagicMock()
        b._retain_hedge_as_standalone = MagicMock()

        b._close_position("DAL", b.open_positions["DAL"], 84.0, "full_tp")

        b._release_hedges_for_underlying.assert_called_once_with("DAL")
        b._retain_hedge_as_standalone.assert_not_called()
        # Not promoted to standalone.
        assert bot_mod._read_active_hedges()["DAL"].get("standalone") is not True
        assert "DAL" not in b.open_positions

    def test_retain_falls_back_to_broker_walk_when_sidecar_empty(self):
        # Sidecar has no record (a missed record_hedge write), but the broker
        # shows a long LUV put. Retention must still adopt it as standalone so
        # the startup orphan sweep won't close it next restart.
        b = _bare_bot(positions=[
            {"symbol": "LUV260717P00040000", "qty": "5", "side": "long", "asset_class": "us_option"},
        ])
        b.open_positions["LUV"] = _mk_pos("LUV")
        b._release_hedges_for_underlying = MagicMock()
        b._verify_hedge_release_complete = MagicMock()

        b._close_position("LUV", b.open_positions["LUV"], 38.0, "grad_trail_stop")

        rec = bot_mod._read_active_hedges().get("LUV")
        assert rec is not None and rec["standalone"] is True
        assert rec["symbol"] == "LUV260717P00040000"
        b._release_hedges_for_underlying.assert_not_called()


# ---------------------------------------------------------------------------
# 5. _release_orphaned_options must NOT sweep standalone puts
# ---------------------------------------------------------------------------

class TestOrphanSweepSkipsStandalone:
    def test_standalone_put_is_not_swept(self, monkeypatch):
        bot_mod.record_hedge("LUV", "LUV260717P00040000", 5)
        bot_mod.mark_hedge_standalone("LUV", "stop_loss")
        # Broker: LUV put held, NO LUV equity -> would normally be orphaned.
        b = _bare_bot(positions=[
            {"symbol": "LUV260717P00040000", "qty": "5", "side": "long", "asset_class": "us_option"},
        ])
        spy = MagicMock(return_value=True)
        monkeypatch.setattr(bot_mod, "signal_exit", spy)

        released = b._release_orphaned_options()

        assert released == 0
        # signal_exit never fired for the standalone contract.
        for call in spy.call_args_list:
            assert "LUV260717P00040000" not in str(call)

    def test_untracked_orphan_put_is_still_swept(self, monkeypatch):
        # A long put with no equity and NOT marked standalone is a real orphan.
        b = _bare_bot(positions=[
            {"symbol": "XYZ260717P00050000", "qty": "2", "side": "long", "asset_class": "us_option"},
        ])
        b._get_existing_position_qty = MagicMock(return_value=(0, 0.0))
        spy = MagicMock(return_value=True)
        monkeypatch.setattr(bot_mod, "signal_exit", spy)

        released = b._release_orphaned_options()

        assert released == 1
        assert any("XYZ260717P00050000" in str(c) for c in spy.call_args_list)


# ---------------------------------------------------------------------------
# 6. _refresh_active_hedges preserves standalone entries without equity
# ---------------------------------------------------------------------------

class TestRefreshPreservesStandalone:
    def test_standalone_entry_with_held_put_no_equity_survives(self):
        bot_mod._write_active_hedges({
            "LUV": {
                "symbol": "LUV260717P00040000", "qty": 5,
                "opened_at": "2026-06-10T09:00:00-05:00",
                "reason": "standalone_directional", "standalone": True,
            }
        })
        b = _bare_bot(positions=[
            # Only the put is held; the LUV equity is gone.
            {"symbol": "LUV260717P00040000", "qty": "5", "side": "long", "asset_class": "us_option"},
        ])
        b._refresh_active_hedges()
        data = bot_mod._read_active_hedges()
        assert "LUV" in data
        assert data["LUV"]["standalone"] is True

    def test_standalone_entry_removed_when_put_no_longer_held(self):
        bot_mod._write_active_hedges({
            "LUV": {
                "symbol": "LUV260717P00040000", "qty": 5,
                "opened_at": "2026-06-10T09:00:00-05:00",
                "reason": "standalone_directional", "standalone": True,
            }
        })
        b = _bare_bot(positions=[])  # put closed/expired
        b._refresh_active_hedges()
        assert "LUV" not in bot_mod._read_active_hedges()


# ---------------------------------------------------------------------------
# 7. _score_standalone_puts scan-cycle method
# ---------------------------------------------------------------------------

class TestScoreStandalonePutsMethod:
    def test_scores_only_standalone_entries_with_pnl(self):
        bot_mod._write_active_hedges({
            "LUV": {  # standalone -> scored
                "symbol": "LUV260717P00040000", "qty": 5,
                "opened_at": "", "reason": "standalone_directional", "standalone": True,
            },
            "XOVR": {  # ordinary hedge -> not scored
                "symbol": "XOVR260717P00019000", "qty": 20,
                "opened_at": "", "reason": "concentration_guard", "standalone": False,
            },
        })
        b = _bare_bot(positions=[
            {"symbol": "LUV260717P00040000", "qty": "5", "side": "long",
             "asset_class": "us_option", "unrealized_plpc": "0.5", "unrealized_pl": "250"},
            {"symbol": "XOVR260717P00019000", "qty": "20", "side": "long",
             "asset_class": "us_option", "unrealized_plpc": "0.1", "unrealized_pl": "40"},
        ])
        b._cycle_macro_biases = {"LUV": "bearish"}

        results = b._score_standalone_puts()

        assert len(results) == 1
        r = results[0]
        assert r["underlying"] == "LUV"
        assert r["symbol"] == "LUV260717P00040000"
        # bearish (+2.0) + 50% gain (+1.5) = 3.5
        assert r["score"] == 3.5
        assert r["unrealized_pl"] == 250.0

    def test_no_standalone_entries_returns_empty(self):
        bot_mod._write_active_hedges({
            "XOVR": {"symbol": "XOVR260717P00019000", "qty": 20,
                     "opened_at": "", "reason": "concentration_guard", "standalone": False},
        })
        b = _bare_bot()
        assert b._score_standalone_puts() == []

    def test_never_raises_on_broker_error(self):
        bot_mod._write_active_hedges({
            "LUV": {"symbol": "LUV260717P00040000", "qty": 5,
                    "opened_at": "", "reason": "standalone_directional", "standalone": True},
        })
        b = _bare_bot()
        b.broker.get_positions = MagicMock(side_effect=RuntimeError("alpaca down"))
        # Must not raise; returns best-effort (possibly empty / no-pnl) results.
        b._score_standalone_puts()
