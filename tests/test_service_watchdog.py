"""
Tests for service_watchdog.py — in-process stall detector + self-restart for
BattureBot daemons.

The watchdog exists to catch SILENT stalls: a poll loop that hangs inside a
blocking call (DNS resolution, a socket that escapes the leaf timeout, a retry
storm) so it never returns, never raises, and never sleeps — the exact failure
that left geo_monitor alive-but-not-cycling for 70+ minutes on 2026-06-15.
"""

import threading
import time

import pytest

import service_watchdog as sw


class FakeClock:
    """Deterministic monotonic clock for tests."""

    def __init__(self, start: float = 1000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


# ─────────────────────────────────────────────────────────────────────────────
# is_stalled — pure decision
# ─────────────────────────────────────────────────────────────────────────────
def test_is_stalled_false_below_threshold():
    assert sw.is_stalled(age_s=100.0, timeout_s=600.0) is False


def test_is_stalled_true_at_or_above_threshold():
    assert sw.is_stalled(age_s=600.0, timeout_s=600.0) is True
    assert sw.is_stalled(age_s=601.0, timeout_s=600.0) is True


# ─────────────────────────────────────────────────────────────────────────────
# Heartbeat
# ─────────────────────────────────────────────────────────────────────────────
def test_heartbeat_age_increases_with_clock():
    clock = FakeClock()
    hb = sw.Heartbeat(clock=clock)
    clock.advance(45.0)
    assert hb.age() == pytest.approx(45.0)


def test_heartbeat_beat_resets_age():
    clock = FakeClock()
    hb = sw.Heartbeat(clock=clock)
    clock.advance(500.0)
    hb.beat()
    assert hb.age() == pytest.approx(0.0)
    clock.advance(30.0)
    assert hb.age() == pytest.approx(30.0)


# ─────────────────────────────────────────────────────────────────────────────
# handle_stall — alert + escalate + restart (restart injected so the test
# process is never actually killed)
# ─────────────────────────────────────────────────────────────────────────────
def test_handle_stall_writes_signal_source_stale_to_alerts_log(tmp_path):
    alerts = tmp_path / "alerts.log"
    coord = tmp_path / "coordinator_queue.md"
    restarts = []

    sw.handle_stall(
        "geo_monitor", age_s=900.0, timeout_s=600.0,
        alerts_log=str(alerts), coord_queue=str(coord),
        restart_fn=lambda name: restarts.append(name),
        update_health=lambda *a, **k: None,
    )

    content = alerts.read_text(encoding="utf-8")
    assert "SIGNAL_SOURCE_STALE" in content
    assert "geo_monitor" in content


def test_handle_stall_escalates_to_coordinator_queue(tmp_path):
    alerts = tmp_path / "alerts.log"
    coord = tmp_path / "coordinator_queue.md"

    sw.handle_stall(
        "geo_monitor", age_s=900.0, timeout_s=600.0,
        alerts_log=str(alerts), coord_queue=str(coord),
        restart_fn=lambda name: None,
        update_health=lambda *a, **k: None,
    )

    content = coord.read_text(encoding="utf-8")
    assert "geo_monitor" in content
    assert "STALL" in content.upper()


def test_handle_stall_invokes_restart_exactly_once(tmp_path):
    restarts = []
    sw.handle_stall(
        "geo_monitor", age_s=900.0, timeout_s=600.0,
        alerts_log=str(tmp_path / "a.log"), coord_queue=str(tmp_path / "c.md"),
        restart_fn=lambda name: restarts.append(name),
        update_health=lambda *a, **k: None,
    )
    assert restarts == ["geo_monitor"]


def test_handle_stall_updates_signal_health(tmp_path):
    calls = []
    sw.handle_stall(
        "geo_monitor", age_s=900.0, timeout_s=600.0,
        alerts_log=str(tmp_path / "a.log"), coord_queue=str(tmp_path / "c.md"),
        restart_fn=lambda name: None,
        update_health=lambda *a, **k: calls.append((a, k)),
    )
    assert calls, "handle_stall must register the stall with signal_health"
    # first positional arg is the source name, status should be an error state
    (args, _kw) = calls[0]
    assert args[0] == "geo_monitor"
    assert args[1] != "ok"


# ─────────────────────────────────────────────────────────────────────────────
# start_watchdog — background thread
# ─────────────────────────────────────────────────────────────────────────────
def test_watchdog_fires_on_stall():
    clock = FakeClock()
    hb = sw.Heartbeat(clock=clock)
    fired = threading.Event()
    captured = {}

    def on_stall(name, age_s, timeout_s):
        captured["name"] = name
        captured["age_s"] = age_s
        fired.set()

    wd = sw.start_watchdog(
        "geo_monitor", hb, timeout_s=600.0,
        check_interval_s=0.01, on_stall=on_stall,
    )
    try:
        clock.advance(700.0)  # push age past the timeout
        assert fired.wait(timeout=2.0), "watchdog did not fire on a stalled heartbeat"
        assert captured["name"] == "geo_monitor"
        assert captured["age_s"] >= 600.0
    finally:
        wd.stop()


def test_watchdog_silent_while_heartbeat_fresh():
    clock = FakeClock()
    hb = sw.Heartbeat(clock=clock)
    fired = threading.Event()

    wd = sw.start_watchdog(
        "geo_monitor", hb, timeout_s=600.0,
        check_interval_s=0.01, on_stall=lambda *a: fired.set(),
    )
    try:
        # keep beating like a healthy loop
        for _ in range(5):
            clock.advance(100.0)  # below the 600s timeout
            hb.beat()
            time.sleep(0.02)
        assert not fired.is_set(), "watchdog fired while heartbeat was fresh"
    finally:
        wd.stop()


def test_watchdog_stop_terminates_thread():
    hb = sw.Heartbeat(clock=FakeClock())
    wd = sw.start_watchdog(
        "geo_monitor", hb, timeout_s=600.0,
        check_interval_s=0.01, on_stall=lambda *a: None,
    )
    wd.stop()
    assert not wd.is_alive()
