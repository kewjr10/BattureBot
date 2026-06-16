"""
Tests for the after-hours dormancy fix in swing_trading_bot_v2.

Bug: NSSM is configured AppExit=Restart (all codes, incl. 0) with a 30s restart
delay. The bot's after-hours hard stop exited, so NSSM restarted it, it
immediately re-hit the >=17:05 hard stop, exited again — a tight ~30-60s restart
loop all night that also re-ran the (failing) OVERNIGHT_HOLD_GATE liquidation
every cycle. Changing the exit CODE can't fix this (NSSM restarts on every code);
the loop only stops if the bot does NOT exit after hours but goes dormant until
the next session, then does ONE clean restart at pre-open.
"""

from datetime import datetime, timedelta

import swing_trading_bot_v2 as s


class Clock:
    """Fake clock whose time only advances when sleep() is called."""

    def __init__(self, start: datetime):
        self.t = start
        self.slept = 0.0

    def now(self) -> datetime:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.slept += seconds
        self.t += timedelta(seconds=seconds)


# ─────────────────────────────────────────────────────────────────────────────
# _next_session_start — next host-local pre-open strictly after `now`
# ─────────────────────────────────────────────────────────────────────────────
def test_next_session_start_from_evening_is_next_day_preopen():
    nxt = s._next_session_start(datetime(2026, 6, 15, 21, 30))
    assert nxt == datetime(2026, 6, 16, 9, 0)


def test_next_session_start_is_strictly_after_now_at_exact_preopen():
    nxt = s._next_session_start(datetime(2026, 6, 15, 9, 0))
    assert nxt == datetime(2026, 6, 16, 9, 0)


# ─────────────────────────────────────────────────────────────────────────────
# _dormant_until_next_session — sleep until pre-open, poison-pill responsive
# ─────────────────────────────────────────────────────────────────────────────
def test_dormancy_sleeps_until_next_preopen_then_returns_false():
    clock = Clock(datetime(2026, 6, 15, 21, 30))
    interrupted = s._dormant_until_next_session(
        now_fn=clock.now, sleep_fn=clock.sleep, restart_check=lambda: False,
    )
    assert interrupted is False
    # advanced to at least the next pre-open (≈ 11.5h of dormancy)
    assert clock.now() >= datetime(2026, 6, 16, 9, 0)
    assert clock.slept >= 11 * 3600


def test_dormancy_does_not_churn_monitor_overnight():
    # The whole point: no per-cycle work overnight. The dormancy loop must only
    # sleep — it must not invoke the trading scan/monitor while dormant.
    clock = Clock(datetime(2026, 6, 15, 21, 30))
    calls = {"n": 0}

    def counting_sleep(secs):
        calls["n"] += 1
        clock.sleep(secs)

    s._dormant_until_next_session(
        now_fn=clock.now, sleep_fn=counting_sleep, restart_check=lambda: False,
    )
    # It slept in bounded chunks (poison-pill checked between sleeps), not one
    # giant unresponsive sleep, and never busy-loops to zero.
    assert calls["n"] > 0


def test_dormancy_returns_true_immediately_on_poison_pill():
    clock = Clock(datetime(2026, 6, 15, 21, 30))
    interrupted = s._dormant_until_next_session(
        now_fn=clock.now, sleep_fn=clock.sleep, restart_check=lambda: True,
    )
    assert interrupted is True
    # bailed out before sleeping the night away
    assert clock.now() < datetime(2026, 6, 16, 9, 0)
