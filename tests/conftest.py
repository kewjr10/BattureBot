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
    """
    if os.name != "nt":
        yield
        return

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
            f"SKIP — outside market hours (wd={now.weekday()} {now.hour}:{now.minute:02d} ET)"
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
            f"sc query → stopped={is_stopped} running={'RUNNING' in stdout}"
        )
    except Exception as exc:
        _log_restart(f"sc query failed: {exc}")
        yield
        return

    if is_stopped:
        _log_restart("BattureBot-Main STOPPED during market hours — firing schtasks restart")
        try:
            st_result = subprocess.run(
                ["schtasks", "/run", "/tn", "batture-service-start"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            _log_restart(
                f"schtasks exit={st_result.returncode} "
                f"out={st_result.stdout.strip()} err={st_result.stderr.strip()}"
            )
        except Exception as exc:
            _log_restart(f"schtasks call failed: {exc}")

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
    # — which drives available_bp negative and makes _update_stop_order reject —
    # and WRITE phantom reservations into production (the leaked "new-stop-456"
    # AAPL row). Point its ledger path at tmp so every test starts from an empty,
    # isolated ledger.
    margin_ledger = sys.modules.get("margin_ledger")
    if margin_ledger is None:
        import importlib

        margin_ledger = importlib.import_module("margin_