"""
test_forex_futures_bots.py — tests for the standalone forex/futures daemons
and the dashboard OANDA P&L aggregation.

Covers:
  1. forex_market_open  — FX week boundaries (Sun 17:00 → Fri 17:00 ET)
  2. futures_market_open — Globex week + daily 17:00–18:00 ET maintenance break
  3. forex lot sizing    — $100K account → 0.50 lots → 50 OANDA units
  4. FuturesBot          — order choke-point honors FUTURES_LIVE (no real orders)
  5. dashboard           — fetch_oanda_data sums position unrealized_pl into P&L

Run with:  pytest tests/test_forex_futures_bots.py -v
"""

import os
import sys
import types
from datetime import datetime

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import forex_bot
import futures_bot


# ── 1. Forex market hours ─────────────────────────────────────────────────────
@pytest.mark.parametrize("dt,expected", [
    (datetime(2026, 6, 7, 16, 59), False),   # Sunday before 17:00 — closed
    (datetime(2026, 6, 7, 17, 0),  True),    # Sunday 17:00 — open
    (datetime(2026, 6, 3, 12, 0),  True),    # Wednesday midday — open
    (datetime(2026, 6, 5, 16, 59), True),    # Friday before 17:00 — open
    (datetime(2026, 6, 5, 17, 0),  False),   # Friday 17:00 — closed
    (datetime(2026, 6, 6, 12, 0),  False),   # Saturday — closed
])
def test_forex_market_open(dt, expected):
    assert forex_bot.forex_market_open(dt) is expected


# ── 2. Futures market hours ───────────────────────────────────────────────────
@pytest.mark.parametrize("dt,expected", [
    (datetime(2026, 6, 7, 17, 59), False),   # Sunday before 18:00 — closed
    (datetime(2026, 6, 7, 18, 0),  True),    # Sunday 18:00 — open
    (datetime(2026, 6, 3, 17, 30), False),   # Wednesday maintenance break
    (datetime(2026, 6, 3, 18, 0),  True),    # Wednesday after break — open
    (datetime(2026, 6, 3, 12, 0),  True),    # Wednesday midday — open
    (datetime(2026, 6, 5, 17, 0),  False),   # Friday 17:00 — weekend close
    (datetime(2026, 6, 6, 3, 0),   False),   # Saturday — closed
])
def test_futures_market_open(dt, expected):
    assert futures_bot.futures_market_open(dt) is expected


# ── 3. Forex lot sizing ───────────────────────────────────────────────────────
def test_lot_size_100k_account():
    """$100K account → top bracket 0.50 lots → 50 OANDA units."""
    from forex_backtester import get_lot_size
    from forex_broker import OANDABroker
    lots = get_lot_size(100_000)
    assert lots == 0.50
    # lots_to_units is a pure method — call it unbound to avoid a live connection.
    assert OANDABroker.lots_to_units(None, lots) == 50


# ── 4. Futures order choke-point honors FUTURES_LIVE ──────────────────────────
def test_futures_order_gated(tmp_path, monkeypatch):
    """When FUTURES_LIVE is False, _place_order must NOT call the broker."""
    # Bypass __init__ so no real SchwabBroker is constructed.
    bot = futures_bot.FuturesBot.__new__(futures_bot.FuturesBot)
    bot.live = False
    bot.broker = None  # would raise if a live order path were taken

    sim_log = tmp_path / "futures_sim_log.jsonl"
    monkeypatch.setattr(futures_bot, "SIM_LOG", sim_log)

    bot._place_order("GC", "/GC", "buy", 1, 2650.0, "unit-test")

    assert sim_log.exists(), "sim order should be journaled"
    contents = sim_log.read_text(encoding="utf-8")
    assert '"mode": "SIM"' in contents
    assert '"instrument": "GC"' in contents


# ── 5. Dashboard OANDA P&L aggregation ────────────────────────────────────────
def test_dashboard_oanda_pnl_aggregation(monkeypatch):
    """fetch_oanda_data sums position unrealized_pl into account day_pnl."""
    sys.path.insert(0, os.path.join(_REPO_ROOT, "dashboard"))
    import fetch_dashboard_data as fdd

    class FakeOANDA:
        def __init__(self, **kw):
            pass

        def get_account(self):
            return {"equity": 100_000.0, "buying_power": 95_000.0}

        def get_positions(self):
            return [
                {"symbol": "XAU_USD", "qty": 50, "side": "long",
                 "unrealized_pl": 12.50, "avg_entry_price": 2650.0},
                {"symbol": "EUR_USD", "qty": 1000, "side": "short",
                 "unrealized_pl": -4.00, "avg_entry_price": 1.08},
            ]

    fake_mod = types.ModuleType("forex_broker")
    fake_mod.OANDABroker = FakeOANDA
    monkeypatch.setitem(sys.modules, "forex_broker", fake_mod)

    # Ensure credentials look present so the function proceeds.
    cfg = sys.modules.get("config")
    monkeypatch.setattr(cfg, "OANDA_API_KEY", "x", raising=False)
    monkeypatch.setattr(cfg, "OANDA_ACCOUNT_ID", "y", raising=False)

    data = fdd.fetch_oanda_data()
    assert data["configured"] is True
    assert data["pos_count"] == 2
    assert data["unrealized_pl"] == pytest.approx(8.50)
    assert data["account"]["day_pnl"] == pytest.approx(8.50)


# ── 6. PID lockfile guard (C-FOREX-PID-001) ──────────────────────────────────

def test_pid_lock_stale_file_is_reclaimed(tmp_path, monkeypatch):
    """Stale PID file (owner process dead) must be silently removed; bot starts."""
    pid_file = tmp_path / "forex_bot.pid"
    # Write a PID that is guaranteed not to be running.
    dead_pid = 999999999
    pid_file.write_text(str(dead_pid), encoding="utf-8")

    monkeypatch.setattr(forex_bot, "PID_FILE", pid_file)
    # psutil.pid_exists(dead_pid) should be False; no need to monkeypatch.

    result = forex_bot._acquire_single_instance_lock()

    assert result is True, "_acquire_single_instance_lock should return True for a stale PID"
    assert pid_file.exists(), "should have written our own PID"
    assert int(pid_file.read_text()) == os.getpid(), "pid file should contain current PID"


def test_pid_lock_live_process_blocks_start(tmp_path, monkeypatch):
    """A lockfile holding the *current* process PID (simulating a live instance)
    must cause _acquire_single_instance_lock to return False."""
    import psutil

    pid_file = tmp_path / "forex_bot.pid"
    # Use a PID that psutil reports as alive — our own is guaranteed alive.
    live_pid = os.getpid() + 1 if os.getpid() + 1 != os.getpid() else os.getpid() + 2
    # Monkeypatch psutil.pid_exists to confirm the chosen PID as alive.
    monkeypatch.setattr(forex_bot.psutil, "pid_exists", lambda p: p == live_pid)
    pid_file.write_text(str(live_pid), encoding="utf-8")
    monkeypatch.setattr(forex_bot, "PID_FILE", pid_file)

    result = forex_bot._acquire_single_instance_lock()

    assert result is False, "should refuse to start when a live instance is detected"
    assert int(pid_file.read_text()) == live_pid, "lockfile should be left untouched"


def test_pid_lock_release_removes_file(tmp_path, monkeypatch):
    """_release_single_instance_lock must unlink the file when we own it."""
    pid_file = tmp_path / "forex_bot.pid"
    pid_file.write_text(str(os.getpid()), encoding="utf-8")
    monkeypatch.setattr(forex_bot, "PID_FILE", pid_file)

    forex_bot._release_single_instance_lock()

    assert not pid_file.exists(), "lockfile should be removed on clean exit"


def test_pid_lock_release_leaves_foreign_file(tmp_path, monkeypatch):
    """_release_single_instance_lock must NOT remove a file owned by a different PID."""
    pid_file = tmp_path / "forex_bot.pid"
    other_pid = os.getpid() + 99999
    pid_file.write_text(str(other_pid), encoding="utf-8")
    monkeypatch.setattr(forex_bot, "PID_FILE", pid_file)

    forex_bot._release_single_instance_lock()

    assert pid_file.exists(), "should not remove a lockfile owned by another PID"
