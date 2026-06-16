"""
Tests for the OVERNIGHT_HOLD_GATE market-hours guard.

Bug: the gate's _near_close check only required time >= 15:45 ET with NO upper
bound, so it fired at 21:09 ET (after the 16:00 close) and tried to liquidate
BAC/GS/JPM/LLY/SBUX via market orders that Alpaca rejects 403 after hours. The
gate is an "exit before close" decision and must only fire in the pre-close
window [15:45, 16:00) ET on a weekday — never after the market is closed.
"""

from datetime import datetime

import swing_trading_bot_v2 as s


def test_gate_fires_in_preclose_window_weekday():
    # Monday 15:50 ET — inside the [15:45, 16:00) pre-close window
    assert s._is_overnight_gate_window(datetime(2026, 6, 15, 15, 50)) is True


def test_gate_skipped_before_preclose_window():
    # Monday 15:44 ET — one minute too early
    assert s._is_overnight_gate_window(datetime(2026, 6, 15, 15, 44)) is False


def test_gate_skipped_at_and_after_close():
    # 16:00 ET is the close — excluded; market-order liquidation would 403
    assert s._is_overnight_gate_window(datetime(2026, 6, 15, 16, 0)) is False


def test_gate_skipped_after_hours_the_actual_bug():
    # Monday 21:09 ET — the exact after-hours time the gate wrongly fired
    assert s._is_overnight_gate_window(datetime(2026, 6, 15, 21, 9)) is False


def test_gate_skipped_on_weekend():
    # Saturday 15:50 ET — market closed all day
    assert s._is_overnight_gate_window(datetime(2026, 6, 13, 15, 50)) is False
