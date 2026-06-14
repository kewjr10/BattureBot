"""Test-wide fixtures.

Redirects production data sinks (trade_log.jsonl, pending_exits.json) to
per-session temp files so unit tests can never contaminate the real logs.
This prevents the recurring leak we saw post-2026-05-29 where
``b._close_position("AAPL", ...)`` and the MagicMock'd MoonshotLayer left
phantom AAPL stop-outs and literal ``<MagicMock ...>`` rows in
``data/trade_log.jsonl``.

The redirection is autouse and session-scoped: every test sees the temp
paths, no per-test opt-in required.
"""

from __future__ import annotations

import datetime
import os
import subprocess
import sys

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

_BOT_RESTART_LOG = os.path.join(_REPO_ROOT, "logs", "conftest_restart.log")


def pytest_configure(config):
    """Register custom markers so ``@pytest.mark.integration`` does not emit an
    unknown-marker warning (and stays deselectable via ``-m 'not integration'``).
    """
    config.addinivalue_line(
        "markers",
        "integration: test makes a live network call to a third-party service",
    )


def _log_restart(msg: str) -> None:
    try:
        os.makedirs(os.path.dirname(_BOT_RESTART_LOG), exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(_BOT_RESTART_LOG, "a") as fh:
            fh.write(f"{ts} {msg}\n")
    except Exception:
        pass


@pytest.fixture(autouse=True, scope="session")
def _ensure_bot_running():
    """If BattureBot-Main is stopped during market hours, restart it via schtasks.

    Runs once per test session. No-ops on Linux and outside market hours.
    Always installs BattureBot-StartWatcher if not present (no admin needed),
    so the Linux sandbox can trigger restarts via logs/START_REQUESTED.
    """
    if os.name != "nt":
        yield
        return

    # Always: install BattureBot-StartWatcher if not already registered.
    # The watcher polls logs/START_REQUESTED every 10s and fires schtasks to
    # start BattureBot-Main. No admin needed. Run regardless of market hours
    # so an off-hours test run installs it for next-day use.
    try:
        watcher_check = subprocess.run(
            ["schtasks", "/query", "/tn", "BattureBot-StartWatcher"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if watcher_check.returncode != 0:
            _log_restart("BattureBot-StartWatcher not found -- installing via install_watcher.ps1")
            ps_script = os.path.join(_REPO_ROOT, "install_watcher.ps1")
            ps_result = subprocess.run(
                ["powershell", "-ExecutionPolicy", "Bypass", "-File", ps_script],
                capture_output=True,
                text=True,
                timeout=30,
                cwd=_REPO_ROOT,
            )
            _log_restart(
                "install_watcher exit={} out={} err={}".format(
                    ps_result.returncode,
                    ps_result.stdout.strip(),
                    ps_result.stderr.strip(),
                )
            )
        else:
            _log_restart("BattureBot-StartWatcher already registered -- skip install")
    except Exception as exc:
        _log_restart("watcher install check failed: {}".format(exc))

    try:
        from zoneinfo import ZoneInfo
    except ImportError:
        try:
            from backports.zoneinfo import ZoneInfo  # type: ignore[no-redef]
        except ImportError:
            yield
            return

    ET = ZoneInfo("America/New_York")
    now = datetime.datetime.now(tz=ET)
    is_market = (
        now.weekday() < 5
        and (9, 25) <= (now.hour, now.minute) < (17, 30)
    )
    if not is_market:
        _log_restart(
            "SKIP restart check -- outside market hours (wd={} {}:{:02d} ET)".format(
                now.weekday(), now.hour, now.minute
            )
        )
        yield
        return

    try:
        sc_result = subprocess.run(
            ["sc", "query", "BattureBot-Main"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        stdout = sc_result.stdout.upper()
        is_stopped = "STOPPED" in stdout or "STOP_PENDING" in stdout
        _log_restart(
            "sc query -> stopped={} running={}".format(
                is_stopped, "RUNNING" in stdout
            )
        )
    except Exception as exc:
        _log_restart("sc query failed: {}".format(exc))
        yield
        return

    if is_stopped:
        _log_restart("BattureBot-Main STOPPED during market hours -- firing schtasks restart")
        try:
            st_result = subprocess.run(
                ["schtasks", "/run", "/tn", "batture-service-start"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            _log_restart(
                "schtasks exit={} out={} err={}".format(
                    st_result.returncode,
                    st_result.stdout.strip(),
                    st_result.stderr.strip(),
                )
            )
        except Exception as exc:
            _log_restart("schtasks call failed: {}".format(exc))

    yield


@pytest.fixture(autouse=True)
def _redirect_data_sinks(tmp_path, monkeypatch):
    """Point every data-writing constant at a tmp_path so tests cannot
    write to ``data/trade_log.jsonl``, ``data/pending_exits.json``,
    ``data/active_hedges.json``, or ``data/exit_log.jsonl``.

    Applied autouse so a test author cannot forget the opt-in.
    """
    fake_trade_log = tmp_path / "trade_log.jsonl"
    fake_pending_exits = tmp_path / "pending_exits.json"
    fake_active_hedges = tmp_path / "active_hedges.json"
    fake_exit_log = tmp_path / "exit_log.jsonl"
    fake_bp_ledger = tmp_path / "bp_encumbered.json"

    # margin_ledger persists BP reservations to data/bp_encumbered.json. Left
    # unredirected, tests both READ live reservations (~$448K of real SPY stops)
    # -- which drives available_bp negative and makes _update_stop_order reject --
    # and WRITE phantom reservations into production (the leaked "new-stop-456"
    # AAPL row). Point its ledger path at tmp so every test starts from an empty,
    # isolated ledger.
    margin_ledger = sys.modules.get("margin_ledger")
    if margin_ledger is None:
        import importlib

        margin_ledger = importlib.import_module("margin_ledger")
    monkeypatch.setattr(
        margin_ledger, "_LEDGER_PATH", str(fake_bp_ledger), raising=False
    )

    # swing_trading_bot_v2 may or may not be imported yet -- patch defensively.
    bot_mod = sys.modules.get("swing_trading_bot_v2")
    if bot_mod is not None:
        if hasattr(bot_mod, "_TRADE_LOG_PATH"):
            monkeypatch.setattr(
                bot_mod, "_TRADE_LOG_PATH", str(fake_trade_log), raising=False
            )
        if hasattr(bot_mod, "_PENDING_EXITS_PATH"):
            monkeypatch.setattr(
                bot_mod, "_PENDING_EXITS_PATH", str(fake_pending_exits), raising=False
            )
        if hasattr(bot_mod, "_ACTIVE_HEDGES_PATH"):
            monkeypatch.setattr(
                bot_mod, "_ACTIVE_HEDGES_PATH", str(fake_active_hedges), raising=False
            )
        if hasattr(bot_mod, "_EXIT_LOG_PATH"):
            monkeypatch.setattr(
                bot_mod, "_EXIT_LOG_PATH", str(fake_exit_log), raising=False
            )

    # -- Forex bot log isolation -----------------------------------------------
    # forex_bot.py and forex_broker.py install RotatingFileHandler->logs/*.log at
    # module import time.  When pytest imports those modules the handlers are live
    # and every logger.info()/warning() call inside a test (including calls that
    # go through _FakeOANDA) writes to the real production log files.  This is
    # the root cause of the id=T1 / fill=1.105 contamination observed in
    # logs/forex_bot.log (see agents/agent_codebase_log.md 2026-06-10 entry).
    #
    # Fix: strip FileHandlers from the named loggers before each test and restore
    # them after.  StreamHandlers (stdout) are left in place -- they only appear
    # when running the bot as __main__, not during normal pytest sessions.
    import logging as _logging

    _forex_loggers_to_isolate = ("forex_bot", "forex_broker")
    _restored_handlers: list = []
    for _lname in _forex_loggers_to_isolate:
        _lg = _logging.getLogger(_lname)
        for _h in list(_lg.handlers):
            if isinstance(_h, _logging.FileHandler):
                _lg.removeHandler(_h)
                _restored_handlers.append((_lg, _h))

    yield

    # Restore production log file handlers after the test completes.
    for _lg, _h in _restored_handlers:
        _lg.addHandler(_h)
