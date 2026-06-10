"""
tests/test_overnight_refresh_gate.py — overnight_agent market-gated refresh.

Verifies that run_overnight_loop drives macro/geo signal refresh from the
market-open gate (batture_time.signals_should_refresh) rather than the
US-equity mode label: refresh fires when the gate is open and is suppressed
when the gate is closed. Network-free — both the gate and the refresh worker
are monkeypatched.
"""

import batture_time
import overnight_agent


def _run_once_with(monkeypatch, *, gate_open: bool, mode: str = "after_hours"):
    """Run one loop iteration with a stubbed gate + spy refresh; return call count."""
    calls = {"n": 0}

    def _spy_refresh():
        calls["n"] += 1

    monkeypatch.setattr(overnight_agent, "_refresh_macro_signals", _spy_refresh)
    monkeypatch.setattr(overnight_agent, "_current_mode", lambda: mode)
    # The loop does `from batture_time import signals_should_refresh` each pass,
    # so patch the source attribute.
    monkeypatch.setattr(batture_time, "signals_should_refresh", lambda: gate_open)

    overnight_agent.run_overnight_loop(run_once=True)
    return calls["n"]


def test_refresh_fires_when_gate_open(monkeypatch):
    # after_hours mode no longer refreshes on its own; the gate must drive it.
    assert _run_once_with(monkeypatch, gate_open=True) == 1


def test_refresh_suppressed_when_gate_closed(monkeypatch):
    # Gate closed (e.g. Sat) → no refresh even though the loop still ticks.
    assert _run_once_with(monkeypatch, gate_open=False) == 0


def test_market_hours_now_refreshes_when_gate_open(monkeypatch):
    # Regression for the motivating bug: during US market_hours the agent used
    # to sleep without refreshing. It must now refresh when the gate is open.
    assert _run_once_with(monkeypatch, gate_open=True, mode="market_hours") == 1
