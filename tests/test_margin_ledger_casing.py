"""
Regression test: margin_ledger symbol matching must be case-insensitive
(kaizen cycle 4).

Bug: encumber() stored the symbol verbatim while reconcile_safe() upper-cased,
and symbol_encumbered() compared verbatim. A reservation made with one casing
could not be found with another, so the entry-side duplicate guard
(symbol_encumbered) and the symbol dedup in encumber() could miss an in-flight
bracket and allow a duplicate position.
"""
import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import margin_ledger  # noqa: E402


def test_symbol_encumbered_is_case_insensitive(tmp_path, monkeypatch):
    monkeypatch.setattr(margin_ledger, "_LEDGER_PATH", str(tmp_path / "bp.json"))
    margin_ledger.encumber("spy", 10, 100.0, "o-1")
    # Reserved as 'spy'; the duplicate guard checks 'SPY'.
    assert margin_ledger.symbol_encumbered("SPY") is True
    assert margin_ledger.symbol_encumbered("spy") is True


def test_encumber_dedup_is_case_insensitive(tmp_path, monkeypatch):
    monkeypatch.setattr(margin_ledger, "_LEDGER_PATH", str(tmp_path / "bp.json"))
    margin_ledger.encumber("aapl", 10, 100.0, "o-1")
    margin_ledger.encumber("AAPL", 5, 110.0, "o-2")  # same ticker, different case
    # Only one reservation should remain for the ticker (dedup on symbol).
    total = margin_ledger.encumbered_total()
    assert total == 5 * 110.0, f"expected dedup to one reservation, got total {total}"
    assert margin_ledger.symbol_encumbered("aapl") is True
