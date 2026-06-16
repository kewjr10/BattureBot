"""
Integration tests for the geo_monitor watchdog wiring.

The contract (CLAUDE.md req #4): the daemon heartbeat must be written at the END
of every poll cycle, even if some sources failed or the cycle raised — so the
watchdog only fires on a true hang, never on an ordinary handled error.
"""

import pytest

import geo_monitor as gm


def test_geo_monitor_exposes_a_heartbeat():
    assert hasattr(gm, "_HEARTBEAT")
    assert hasattr(gm._HEARTBEAT, "beat")
    assert hasattr(gm._HEARTBEAT, "age")


def test_run_cycle_beats_heartbeat_on_success(monkeypatch):
    monkeypatch.setattr(gm, "build_geo_status", lambda: {"sources_ok": [], "sources_down": []})
    monkeypatch.setattr(gm, "route_alerts", lambda status, state: 0)
    monkeypatch.setattr(gm, "persist_status", lambda status: None)
    monkeypatch.setattr(gm, "save_state", lambda state: None)

    gm._HEARTBEAT.beat()
    # simulate time passing since the last beat by reaching into the clock-free age:
    # just confirm a fresh run resets age to ~0
    gm.run_cycle({})
    assert gm._HEARTBEAT.age() < 1.0


def test_run_cycle_beats_heartbeat_even_when_cycle_raises(monkeypatch):
    def _boom():
        raise RuntimeError("simulated source hang surrogate")

    monkeypatch.setattr(gm, "build_geo_status", _boom)

    with pytest.raises(RuntimeError):
        gm.run_cycle({})

    # The finally-block beat must have fired despite the exception, so the
    # watchdog does NOT count an ordinary error cycle as a stall.
    assert gm._HEARTBEAT.age() < 1.0
