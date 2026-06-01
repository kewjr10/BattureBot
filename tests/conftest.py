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

import os
import sys

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)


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

        margin_ledger = importlib.import_module("margin_ledger")
    monkeypatch.setattr(
        margin_ledger, "_LEDGER_PATH", str(fake_bp_ledger), raising=False
    )

    # swing_trading_bot_v2 may or may not be imported yet — patch defensively.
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

    yield
