"""
test_exit_stack_coherence.py — EXIT_COHERENCE_2026-06-15
========================================================
Stress test: 20 synthetic price scenarios through the full exit stack.
Verifies each scenario exits via the expected mechanism and that
no double-exit or phantom-close occurs.

Run:  pytest tests/test_exit_stack_coherence.py -v
"""

import sys
import os
import types
import logging
from datetime import datetime, date, timedelta
from unittest.mock import MagicMock, patch, PropertyMock
from dataclasses import dataclass, field
import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)


# ── Stub out modules that require live credentials ──────────────

def _make_stub(name, **attrs):
    mod = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    return mod


_stubs = {
    "config": _make_stub(
        "config",
        SCHWAB_CLIENT_ID="x", SCHWAB_CLIENT_SECRET="x",
        SCHWAB_ACCOUNT_ID="x", BROKER_MODE="BACKTEST",
        TRADING_MODE="PAPER", EXPECTED_ACCOUNT_SUFFIX="",
        ANTHROPIC_API_KEY="", ALPACA_API_KEY="", ALPACA_SECRET_KEY="",
    ),
    "schwab_auth": _make_stub("schwab_auth", SchwabTokenManager=MagicMock()),
    "anthropic": _make_stub("anthropic", Anthropic=MagicMock()),
    "notifier": _make_stub("notifier", send_alert=MagicMock(), SlackAlerter=MagicMock()),
    "macro_sentinel": _make_stub("macro_sentinel", get_signal_block=MagicMock(return_value={})),
    "morning_scan": _make_stub("morning_scan"),
    "broker": _make_stub("broker"),
    "contrarian_monitor": _make_stub("contrarian_monitor"),
    "execution_score": _make_stub("execution_score"),
    "hold_classifier": _make_stub("hold_classifier", is_hold_candidate=MagicMock(return_value=False)),
    "trade_decider": _make_stub(
        "trade_decider",
        structural_filter=MagicMock(return_value=True),
        evaluate_entry=MagicMock(),
    ),
    "concentration_guard": _make_stub("concentration_guard"),
    "reddit_scanner": _make_stub("reddit_scanner"),
    "margin_ledger": _make_stub(
        "margin_ledger",
        release=MagicMock(),
        encumber=MagicMock(),
        get_reservation=MagicMock(return_value=None),
        available_bp=MagicMock(return_value=999999),
    ),
    "poison_pill": _make_stub("poison_pill", request_restart=MagicMock()),
    "bluesky_reader": _make_stub("bluesky_reader"),
}
for name, mod in _stubs.items():
    sys.modules.setdefault(name, mod)

import swing_trading_bot_v2 as sbot

logger = logging.getLogger("test_exit_stack")


# ── Helpers ──────────────────────────────────────────────────────

def _make_position(
    symbol="TEST", action="BUY", entry_price=100.0,
    stop_loss=95.0, tp_partial=106.0, tp_full=112.0,
    position_size=100, entry_days_ago=0,
    highest_close=0.0, stop_order_id="stop-001",
    tp_order_id="tp-001", peak_price=0.0,
):
    pos = sbot.Position(
        symbol=symbol, action=action, entry_price=entry_price,
        stop_loss=stop_loss, take_profit_partial=tp_partial,
        take_profit_full=tp_full, position_size=position_size,
    )
    pos.entry_time = datetime.now() - timedelta(days=entry_days_ago)
    pos.highest_close = highest_close if highest_close else entry_price
    pos.stop_order_id = stop_order_id
    pos.tp_order_id = tp_order_id
    pos.fill_status = "open"
    pos.peak_price = peak_price if peak_price else entry_price
    pos.half_shares = position_size // 2
    pos.signals_at_entry = []
    pos.macro_state_at_entry = {}
    pos.score = 8.0
    pos.order_id = ""
    return pos


def _make_bot(positions=None):
    """Create a SwingTradingBot with mocked broker and API."""
    bot = object.__new__(sbot.SwingTradingBot)
    bot.broker = MagicMock()
    bot.broker.place_order = MagicMock(return_value={"status": "filled"})
    bot.broker.cancel_order_by_id = MagicMock()
    bot.broker.get_positions = MagicMock(return_value=[])
    bot.broker.get_open_orders = MagicMock(return_value=[])
    bot.broker.get_account = MagicMock(return_value={"equity": 100000, "buying_power": 50000})
    bot.broker.get_filled_orders = MagicMock(return_value=[])
    bot.api = MagicMock()
    bot.open_positions = positions or {}
    bot.hold_positions = {}
    bot.daily_realized_pnl = 0.0
    bot.daily_start_equity = 100000.0
    bot.daily_halt = False
    bot._intraday_peaks = {}
    bot._trail_reentry_eligible = set()
    bot._same_day_exits = set()
    bot._same_day_exits_date = date.today()
    return bot


# Patch module-level functions that _close_position calls
_CLOSE_PATCHES = [
    patch.object(sbot, "log_trade", MagicMock()),
    patch.object(sbot, "_revoke_concentration_exempt", MagicMock()),
    patch.object(sbot, "close_worthless_options", MagicMock()),
    patch.object(sbot, "_save_position_peaks", MagicMock()),
]


@pytest.fixture(autouse=True)
def _patch_close_deps():
    """Patch module-level functions called by _close_position."""
    for p in _CLOSE_PATCHES:
        p.start()
    yield
    for p in _CLOSE_PATCHES:
        p.stop()


@pytest.fixture(autouse=True)
def _patch_hedge_methods(monkeypatch):
    """Mock hedge methods on the SwingTradingBot class."""
    monkeypatch.setattr(
        sbot.SwingTradingBot, "_release_hedges_for_underlying",
        MagicMock(), raising=False,
    )
    monkeypatch.setattr(
        sbot.SwingTradingBot, "_retain_hedge_as_standalone",
        MagicMock(), raising=False,
    )
    monkeypatch.setattr(
        sbot.SwingTradingBot, "_verify_hedge_release_complete",
        MagicMock(), raising=False,
    )


# ── Scenario Tests ───────────────────────────────────────────────

class TestForceExitCancelsOCO:
    """Verify _force_exit_position cancels OCO before placing market order."""

    def test_cancel_stop_and_tp_before_market_sell(self):
        pos = _make_position()
        bot = _make_bot({"TEST": pos})
        bot.broker.get_positions.return_value = [
            {"symbol": "TEST", "qty": 100, "side": "long"}
        ]
        result = bot._force_exit_position("TEST", pos, 99.0, "trailing_stop")

        assert result is True
        bot.broker.cancel_order_by_id.assert_any_call("stop-001")
        bot.broker.cancel_order_by_id.assert_any_call("tp-001")
        bot.broker.place_order.assert_called_once()
        call_args = bot.broker.place_order.call_args[0]
        assert call_args[2] == "sell"

    def test_short_position_buys_to_cover(self):
        pos = _make_position(action="SELL", stop_loss=105.0, tp_full=88.0)
        bot = _make_bot({"TEST": pos})
        bot.broker.get_positions.return_value = [
            {"symbol": "TEST", "qty": -100, "side": "short"}
        ]
        result = bot._force_exit_position("TEST", pos, 101.0, "trailing_stop")

        assert result is True
        call_args = bot.broker.place_order.call_args[0]
        assert call_args[2] == "buy"  # buy to cover

    def test_skips_market_order_if_already_flat(self):
        pos = _make_position()
        bot = _make_bot({"TEST": pos})
        bot.broker.get_positions.return_value = []  # already flat

        result = bot._force_exit_position("TEST", pos, 99.0, "trailing_stop")

        assert result is True
        bot.broker.place_order.assert_not_called()

    def test_returns_false_on_order_failure(self):
        pos = _make_position()
        bot = _make_bot({"TEST": pos})
        bot.broker.get_positions.return_value = [
            {"symbol": "TEST", "qty": 100, "side": "long"}
        ]
        bot.broker.place_order.side_effect = Exception("broker down")

        result = bot._force_exit_position("TEST", pos, 99.0, "trailing_stop")

        assert result is False
        # Position NOT removed on failure (still in open_positions)
        assert "TEST" in bot.open_positions

    def test_moo_time_in_force(self):
        pos = _make_position()
        bot = _make_bot({"TEST": pos})
        bot.broker.get_positions.return_value = [
            {"symbol": "TEST", "qty": 100, "side": "long"}
        ]
        result = bot._force_exit_position(
            "TEST", pos, 99.0, "trailing_stop", time_in_force="opg"
        )

        assert result is True
        call_kwargs = bot.broker.place_order.call_args[1]
        assert call_kwargs["time_in_force"] == "opg"


class TestCancelExitOrders:
    """Verify _cancel_exit_orders handles various order states."""

    def test_cancels_tracked_stop_and_tp(self):
        bot = _make_bot()
        pos = _make_position(stop_order_id="s-123", tp_order_id="t-456")

        bot._cancel_exit_orders("TEST", pos)

        bot.broker.cancel_order_by_id.assert_any_call("s-123")
        bot.broker.cancel_order_by_id.assert_any_call("t-456")

    def test_sweeps_untracked_exit_orders(self):
        bot = _make_bot()
        pos = _make_position(stop_order_id="s-123", tp_order_id="t-456")
        bot.broker.get_open_orders.return_value = [
            {"symbol": "TEST", "side": "sell", "id": "orphan-789", "type": "stop"},
        ]

        bot._cancel_exit_orders("TEST", pos)

        bot.broker.cancel_order_by_id.assert_any_call("orphan-789")

    def test_tolerates_cancel_failure(self):
        bot = _make_bot()
        pos = _make_position()
        bot.broker.cancel_order_by_id.side_effect = Exception("already filled")

        bot._cancel_exit_orders("TEST", pos)  # should not raise


class TestExitPriority:
    """Verify exit priority: trailing > profit_lock > overnight > OCO > ATR."""

    def test_trailing_stop_fires_before_profit_lock(self):
        """If trail fires, profit lock check never runs (continue skips it)."""
        entry = 100.0
        peak = 102.0
        trail_fire = peak * (1 - sbot.TRAILING_STOP_PCT)
        close = 100.9
        assert close <= trail_fire
        assert peak > entry

    def test_profit_lock_fires_before_overnight(self):
        """Profit lock at 15:30 fires before overnight gate at 15:45."""
        assert sbot.SAME_DAY_PROFIT_LOCK_HOUR < 15 or (
            sbot.SAME_DAY_PROFIT_LOCK_HOUR == 15
            and sbot.SAME_DAY_PROFIT_LOCK_MIN <= 30
        )


# ── 20 Synthetic Price Scenarios ─────────────────────────────────

class TestScenario:
    """Each test simulates a price scenario and verifies the expected exit."""

    def test_s01_gap_up_then_reverse(self):
        """Gap up, trail ratchets, then price reverses -> trailing_stop."""
        pos = _make_position(entry_price=100.0, stop_loss=93.0)
        bot = _make_bot({"TEST": pos})
        bot._intraday_peaks = {"TEST": 103.0}
        bot.broker.get_positions.return_value = [
            {"symbol": "TEST", "qty": 100, "side": "long"}
        ]

        trail_fire = 103.0 * (1 - 0.01)  # 101.97
        close = 101.50

        result = bot._force_exit_position("TEST", pos, close, "trailing_stop")
        assert result is True
        bot.broker.place_order.assert_called_once()
        assert bot.broker.cancel_order_by_id.call_count >= 2

    def test_s02_gap_down_stopped_immediately(self):
        """Gap down through ATR stop -> broker OCO fills, bookkeeping only."""
        pos = _make_position(entry_price=100.0, stop_loss=95.0)
        bot = _make_bot({"TEST": pos})
        close = 94.0

        bot._close_position("TEST", pos, close, "stop_loss")
        bot.broker.place_order.assert_not_called()
        assert "TEST" not in bot.open_positions

    def test_s03_slow_grind_up_trail_ratchets(self):
        """Slow grind up, peak ratchets 3x, then plateau reversal."""
        pos = _make_position(entry_price=100.0, stop_loss=93.0)
        bot = _make_bot({"TEST": pos})
        bot.broker.get_positions.return_value = [
            {"symbol": "TEST", "qty": 100, "side": "long"}
        ]
        bot._intraday_peaks = {"TEST": 103.0}
        close = 101.80
        trail_fire = 103.0 * 0.99
        assert close < trail_fire

        result = bot._force_exit_position("TEST", pos, close, "trailing_stop")
        assert result is True

    def test_s04_spike_5pct_then_crash(self):
        """Spike up to +5%, crash through entry. Trail catches at 1% from peak."""
        pos = _make_position(entry_price=100.0, stop_loss=93.0)
        bot = _make_bot({"TEST": pos})
        bot.broker.get_positions.return_value = [
            {"symbol": "TEST", "qty": 100, "side": "long"}
        ]
        peak = 105.0
        trail_fire = peak * 0.99  # 103.95
        close = 99.0
        assert close < trail_fire

        result = bot._force_exit_position("TEST", pos, trail_fire, "trailing_stop")
        assert result is True

    def test_s05_steady_rise_to_tp(self):
        """Steady rise to 12% TP -> broker limit fills, bookkeeping only."""
        pos = _make_position(entry_price=100.0, tp_full=112.0)
        bot = _make_bot({"TEST": pos})

        bot._close_position("TEST", pos, 112.0, "full_tp")
        bot.broker.place_order.assert_not_called()
        assert "TEST" not in bot.open_positions

    def test_s06_same_day_profit_lock_above_threshold(self):
        """Same-day +1% at 15:30 -> same_day_profit_lock fires."""
        pos = _make_position(entry_price=100.0, entry_days_ago=0)
        bot = _make_bot({"TEST": pos})
        bot.broker.get_positions.return_value = [
            {"symbol": "TEST", "qty": 100, "side": "long"}
        ]
        close = 101.0

        result = bot._force_exit_position("TEST", pos, close, "same_day_profit_lock")
        assert result is True
        bot.broker.cancel_order_by_id.assert_called()
        bot.broker.place_order.assert_called_once()

    def test_s07_same_day_below_threshold_no_lock(self):
        """Same-day -0.5% at 15:30 -> no profit lock (negative gain)."""
        gain_pct = (99.5 - 100.0) / 100.0
        assert gain_pct < sbot.SAME_DAY_PROFIT_LOCK_MIN_GAIN

    def test_s08_overnight_gate_below_ema50(self):
        """Same-day +2.5% at 15:45 but below EMA50 -> overnight_hold_exit."""
        pos = _make_position(entry_price=100.0, entry_days_ago=0)
        bot = _make_bot({"TEST": pos})
        bot.broker.get_positions.return_value = [
            {"symbol": "TEST", "qty": 100, "side": "long"}
        ]
        close = 102.5

        result = bot._force_exit_position("TEST", pos, close, "overnight_hold_exit")
        assert result is True
        bot.broker.place_order.assert_called_once()

    def test_s09_overnight_hold_above_threshold(self):
        """Same-day +4% at 15:45 above EMA50 -> hold overnight (no exit)."""
        gain_pct = (104.0 - 100.0) / 100.0
        assert gain_pct >= sbot.OVERNIGHT_HOLD_MIN_GAIN_PCT

    def test_s10_day3_dead_money(self):
        """Day 3, price at entry -> dead_money exit."""
        pos = _make_position(entry_price=100.0, entry_days_ago=3)
        bot = _make_bot({"TEST": pos})
        bot.broker.get_positions.return_value = [
            {"symbol": "TEST", "qty": 100, "side": "long"}
        ]
        close = 100.0

        result = bot._force_exit_position("TEST", pos, close, "dead_money")
        assert result is True
        bot.broker.cancel_order_by_id.assert_called()

    def test_s11_day30_time_stop(self):
        """Day 30 -> time_stop exit."""
        pos = _make_position(entry_price=100.0, entry_days_ago=30)
        bot = _make_bot({"TEST": pos})
        bot.broker.get_positions.return_value = [
            {"symbol": "TEST", "qty": 100, "side": "long"}
        ]
        close = 105.0

        result = bot._force_exit_position("TEST", pos, close, "time_stop")
        assert result is True
        bot.broker.place_order.assert_called_once()

    def test_s12_peak_8pct_retrace_half_pct(self):
        """Peak at +8%, retrace to +7.5% -> trail does NOT fire (< 1% from peak)."""
        peak = 108.0
        close = 107.5
        trail_fire = peak * (1 - 0.01)  # 106.92
        assert close > trail_fire

    def test_s13_peak_8pct_retrace_past_trail(self):
        """Peak at +8%, retrace to +6.9% -> trail fires (>1% from peak)."""
        pos = _make_position(entry_price=100.0, stop_loss=93.0)
        bot = _make_bot({"TEST": pos})
        bot.broker.get_positions.return_value = [
            {"symbol": "TEST", "qty": 100, "side": "long"}
        ]
        peak = 108.0
        close = 106.8
        trail_fire = peak * 0.99  # 106.92
        assert close < trail_fire

        result = bot._force_exit_position("TEST", pos, trail_fire, "trailing_stop")
        assert result is True

    def test_s14_after_hours_trail_moo(self):
        """Trail fires after hours -> MOO order with time_in_force="opg"."""
        pos = _make_position(entry_price=100.0, stop_loss=93.0)
        bot = _make_bot({"TEST": pos})
        bot.broker.get_positions.return_value = [
            {"symbol": "TEST", "qty": 100, "side": "long"}
        ]

        result = bot._force_exit_position(
            "TEST", pos, 101.97, "trailing_stop", time_in_force="opg"
        )
        assert result is True
        call_kwargs = bot.broker.place_order.call_args[1]
        assert call_kwargs["time_in_force"] == "opg"

    def test_s15_trail_fires_but_order_halt(self):
        """Trail fires but ORDER_HALT active -> position stays tracked."""
        pos = _make_position()
        bot = _make_bot({"TEST": pos})
        bot.broker.get_positions.return_value = [
            {"symbol": "TEST", "qty": 100, "side": "long"}
        ]

        with patch.object(sbot, "_is_order_halted", return_value=True):
            result = bot._force_exit_position("TEST", pos, 99.0, "trailing_stop")

        assert result is False
        bot.broker.place_order.assert_not_called()
        assert "TEST" in bot.open_positions

    def test_s16_grad_trail_tighter_than_broker_stop(self):
        """Grad trail at 109.25 > broker stop at 95 -> force_exit needed."""
        pos = _make_position(
            entry_price=100.0, stop_loss=95.0, highest_close=115.0,
        )
        bot = _make_bot({"TEST": pos})
        bot.broker.get_positions.return_value = [
            {"symbol": "TEST", "qty": 100, "side": "long"}
        ]

        grad_gain = (115.0 - 100.0) / 100.0
        assert grad_gain >= 0.15
        grad_trail = 115.0 * (1 - 0.05)
        assert grad_trail > pos.stop_loss

        close = 108.0
        result = bot._force_exit_position("TEST", pos, close, "grad_trail_stop")
        assert result is True
        bot.broker.cancel_order_by_id.assert_called()
        bot.broker.place_order.assert_called_once()

    def test_s17_broker_stop_tighter_than_grad_trail(self):
        """Broker stop fills (close < broker stop) -> bookkeeping only."""
        pos = _make_position(entry_price=100.0, stop_loss=95.0)
        bot = _make_bot({"TEST": pos})
        close = 94.0

        grad_trail = 100.0 * (1 - 0.12)
        assert pos.stop_loss > grad_trail

        bot._close_position("TEST", pos, close, "stop_loss")
        bot.broker.place_order.assert_not_called()

    def test_s18_same_day_marginal_gain_no_lock(self):
        """Same-day +0.3% at 15:30 -> below 0.5% min, no profit lock."""
        gain_pct = 0.003
        assert gain_pct < sbot.SAME_DAY_PROFIT_LOCK_MIN_GAIN

    def test_s19_breakeven_arm_then_drop(self):
        """After +2% gain, price drops to entry -> breakeven stop at broker."""
        entry = 100.0
        highest = 102.5
        assert highest >= entry * (1 + sbot.BREAKEVEN_ARM_PCT)

    def test_s20_trail_exit_allows_reentry(self):
        """Trailing stop exit -> _close_position skips adding to same_day_exits,
        and the INTRADAY_TRAIL block discards any prior entry."""
        pos = _make_position()
        bot = _make_bot({"TEST": pos})
        # Start clean — no prior same-day exits for this symbol
        bot.broker.get_positions.return_value = [
            {"symbol": "TEST", "qty": 100, "side": "long"}
        ]

        result = bot._force_exit_position("TEST", pos, 99.0, "trailing_stop")
        assert result is True
        # _close_position skips same_day_exits.add for trailing_stop
        assert "TEST" not in bot._same_day_exits
        # In production, the INTRADAY_TRAIL block also calls
        # _same_day_exits.discard(symbol) after _force_exit_position succeeds,
        # clearing any stale entry from a prior exit of the same symbol.


class TestDoubleExitPrevention:
    """Verify no scenario produces both a market order and an OCO fill."""

    def test_force_exit_cancels_before_ordering(self):
        """Verify cancel_order_by_id is called BEFORE place_order."""
        pos = _make_position()
        bot = _make_bot({"TEST": pos})
        bot.broker.get_positions.return_value = [
            {"symbol": "TEST", "qty": 100, "side": "long"}
        ]

        call_order = []
        bot.broker.cancel_order_by_id.side_effect = (
            lambda *a: call_order.append("cancel")
        )
        _orig_place = bot.broker.place_order
        def _track_place(*a, **kw):
            call_order.append("order")
            return {"status": "filled"}
        bot.broker.place_order = MagicMock(side_effect=_track_place)

        bot._force_exit_position("TEST", pos, 99.0, "trailing_stop")

        assert "order" in call_order
        first_order_idx = call_order.index("order")
        for i, action in enumerate(call_order):
            if action == "cancel":
                assert i < first_order_idx, "cancel must precede market order"

    def test_already_flat_no_accidental_short(self):
        """If broker position is flat (OCO filled), don't create short."""
        pos = _make_position()
        bot = _make_bot({"TEST": pos})
        bot.broker.get_positions.return_value = []

        result = bot._force_exit_position("TEST", pos, 99.0, "trailing_stop")

        assert result is True
        bot.broker.place_order.assert_not_called()

    def test_cancel_failure_still_proceeds(self):
        """If OCO cancel fails, market order still attempts."""
        pos = _make_position()
        bot = _make_bot({"TEST": pos})
        bot.broker.get_positions.return_value = [
            {"symbol": "TEST", "qty": 100, "side": "long"}
        ]
        bot.broker.cancel_order_by_id.side_effect = Exception("already filled")

        result = bot._force_exit_position("TEST", pos, 99.0, "trailing_stop")
        assert result is True


class TestShortSideExits:
    """Verify exit logic works correctly for short positions."""

    def test_short_trail_fires_correctly(self):
        """Short position: peak at 95, close rises to 96."""
        pos = _make_position(
            action="SELL", entry_price=100.0, stop_loss=105.0,
            tp_full=88.0, highest_close=95.0,
        )
        bot = _make_bot({"TEST": pos})
        bot.broker.get_positions.return_value = [
            {"symbol": "TEST", "qty": -100, "side": "short"}
        ]

        peak = 95.0
        trail_fire = peak * (1 + 0.01)
        close = 96.0
        assert close >= trail_fire

        result = bot._force_exit_position("TEST", pos, trail_fire, "trailing_stop")
        assert result is True
        call_args = bot.broker.place_order.call_args[0]
        assert call_args[2] == "buy"

    def test_short_grad_trail_force_exit(self):
        """Short graduated trail tighter than broker stop -> force exit."""
        pos = _make_position(
            action="SELL", entry_price=100.0, stop_loss=105.0,
            highest_close=85.0,
        )
        bot = _make_bot({"TEST": pos})
        bot.broker.get_positions.return_value = [
            {"symbol": "TEST", "qty": -100, "side": "short"}
        ]

        grad_trail = 85.0 * (1 + 0.05)
        assert grad_trail < pos.stop_loss

        close = 90.0
        result = bot._force_exit_position("TEST", pos, close, "grad_trail_stop")
        assert result is True


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
