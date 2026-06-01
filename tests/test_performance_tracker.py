"""
test_performance_tracker.py — Unit tests for performance_tracker.py
====================================================================

Verifies the Sharpe math against hand-computed answers on synthetic data,
plus the idempotency of equity_log.csv writes and the insufficient-data
guard clauses.

Runs both standalone (`python tests/test_performance_tracker.py`) and
under pytest (`pytest tests/test_performance_tracker.py -v`). The
standalone path is needed because pytest is not installed in every
BattureBot environment.

All file I/O is redirected into a tempdir so the real
``data/equity_log.csv`` is never touched. The risk-free rate is passed in
explicitly so the tests never call FRED.
"""

import json
import math
import os
import sys
import tempfile
import traceback
from datetime import date

# ── Make the BattureBot root importable ──────────────────────────────────────
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import performance_tracker as pt


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _close(a: float, b: float, tol: float = 1e-6) -> bool:
    """Float comparison helper for hand-computed expected values."""
    return abs(a - b) <= tol


def _equity_from_returns(start: float, returns: list) -> list:
    """Build an equity series from a list of simple daily returns.

    ``equity_t = equity_{t-1} * (1 + r_t)``. Used to construct a series
    whose Sharpe is computable by hand and matches the function's input
    contract (equity values, not returns).
    """
    out = [start]
    for r in returns:
        out.append(out[-1] * (1.0 + r))
    return out


def _write_equity_csv(path: str, equities: list, start_date: str = "2026-01-01") -> None:
    """Write a minimal equity_log.csv with a contiguous ISO date column."""
    from datetime import datetime, timedelta
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    d0 = datetime.fromisoformat(start_date).date()
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("date,equity,cash,portfolio_value\n")
        for i, eq in enumerate(equities):
            d = (d0 + timedelta(days=i)).isoformat()
            fh.write(f"{d},{eq:.4f},0.00,{eq:.4f}\n")


# ─────────────────────────────────────────────────────────────────────────────
# Tests
# ─────────────────────────────────────────────────────────────────────────────

def test_append_equity_snapshot_creates_file_with_header():
    """First call must create the file and write the canonical header row."""
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "data", "equity_log.csv")
        ok = pt.append_equity_snapshot("2026-05-28", 100_000.0, 25_000.0, 75_000.0, path=path)
        assert ok is True, "first append should return True"
        assert os.path.exists(path), "file should be created"
        with open(path) as fh:
            lines = [l.strip() for l in fh if l.strip()]
        assert lines[0] == "date,equity,cash,portfolio_value", \
            f"header row wrong: {lines[0]!r}"
        assert lines[1].startswith("2026-05-28,100000.00,25000.00,75000.00"), \
            f"data row wrong: {lines[1]!r}"


def test_append_equity_snapshot_is_idempotent():
    """Second append with the same date is a no-op — no duplicate row, returns False."""
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "data", "equity_log.csv")
        first  = pt.append_equity_snapshot("2026-05-28", 100_000.0, 25_000.0, 75_000.0, path=path)
        # Different equity values for the same date — must still be rejected.
        second = pt.append_equity_snapshot("2026-05-28", 999_999.0, 1.0, 1.0, path=path)
        assert first  is True,  "first call should append"
        assert second is False, "duplicate-date call should be a no-op"
        with open(path) as fh:
            data_rows = [l for l in fh.readlines() if l.strip()][1:]  # skip header
        assert len(data_rows) == 1, f"should have exactly one data row, got {len(data_rows)}"


def test_append_equity_snapshot_appends_new_date():
    """A new date is appended; existing rows are preserved."""
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "data", "equity_log.csv")
        pt.append_equity_snapshot("2026-05-28", 100_000.0, 25_000.0, 75_000.0, path=path)
        pt.append_equity_snapshot("2026-05-29", 101_500.0, 26_000.0, 75_500.0, path=path)
        with open(path) as fh:
            data_rows = [l.strip() for l in fh.readlines() if l.strip()][1:]
        assert len(data_rows) == 2
        assert data_rows[0].startswith("2026-05-28,")
        assert data_rows[1].startswith("2026-05-29,")


def test_compute_sharpe_returns_none_when_insufficient_points():
    """Need at least 5 equity points (default); 4 should return None."""
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "data", "equity_log.csv")
        _write_equity_csv(path, [100.0, 101.0, 100.5, 102.0])  # 4 points
        result = pt.compute_sharpe(path=path, risk_free_rate=0.0)
        assert result is None, f"expected None for 4 points, got {result!r}"


def test_compute_sharpe_returns_none_for_flat_equity():
    """Zero return variance → undefined Sharpe → None."""
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "data", "equity_log.csv")
        _write_equity_csv(path, [100.0] * 10)  # perfectly flat
        result = pt.compute_sharpe(path=path, risk_free_rate=0.0)
        assert result is None, f"expected None for flat equity, got {result!r}"


def test_compute_sharpe_matches_hand_computed_value():
    """Known-answer test — verifies the Sharpe formula end-to-end.

    Returns:    r = [0.01, -0.005, 0.02, -0.01, 0.015]
    Mean:       0.006
    Variance:   sum((r-0.006)^2) / 4 = 0.00067 / 4 = 0.0001675
    Std:        sqrt(0.0001675) ≈ 0.01294218...
    With rf=0:
      Sharpe = 0.006 / 0.01294218 * sqrt(252) ≈ 7.3587
    """
    returns = [0.01, -0.005, 0.02, -0.01, 0.015]
    equities = _equity_from_returns(100.0, returns)  # 6 points → 5 returns

    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "data", "equity_log.csv")
        _write_equity_csv(path, equities)
        result = pt.compute_sharpe(path=path, risk_free_rate=0.0)

    assert result is not None, "should produce a Sharpe for 6 points"
    assert result["n_returns"] == 5

    # Hand math
    mean_r = sum(returns) / 5
    var_r  = sum((r - mean_r) ** 2 for r in returns) / 4
    std_r  = math.sqrt(var_r)
    expected_sharpe = mean_r / std_r * math.sqrt(252)

    assert _close(result["mean_daily_return"], mean_r), \
        f"mean: got {result['mean_daily_return']}, want {mean_r}"
    assert _close(result["std_daily_return"], std_r), \
        f"std: got {result['std_daily_return']}, want {std_r}"
    assert _close(result["sharpe"], expected_sharpe, tol=1e-4), \
        f"sharpe: got {result['sharpe']}, want {expected_sharpe}"
    assert result["risk_free_rate"] == 0.0


def test_compute_sharpe_subtracts_risk_free_rate_correctly():
    """A non-zero rf must reduce Sharpe by exactly rf_daily / std * sqrt(252)."""
    returns = [0.01, -0.005, 0.02, -0.01, 0.015]
    equities = _equity_from_returns(100.0, returns)
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "data", "equity_log.csv")
        _write_equity_csv(path, equities)
        rf = 0.05  # 5% annual
        result = pt.compute_sharpe(path=path, risk_free_rate=rf)
    mean_r = sum(returns) / 5
    var_r  = sum((r - mean_r) ** 2 for r in returns) / 4
    std_r  = math.sqrt(var_r)
    expected = (mean_r - rf / 252) / std_r * math.sqrt(252)
    assert _close(result["sharpe"], expected, tol=1e-4), \
        f"sharpe with rf: got {result['sharpe']}, want {expected}"
    assert result["risk_free_rate"] == rf


def test_compute_trade_sharpe_returns_none_with_too_few_trades():
    """Below the min_trades threshold → None."""
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "trade_log.jsonl")
        with open(path, "w") as fh:
            for i in range(4):
                fh.write(json.dumps({
                    "exit_date": "2026-05-28",
                    "pnl_pct": 0.01,
                }) + "\n")
        result = pt.compute_trade_sharpe(trade_log_path=path)
        assert result is None


def test_compute_trade_sharpe_ignores_open_trades_and_malformed_rows():
    """Rows without exit_date or pnl_pct, and malformed JSON, are skipped."""
    pnls = [0.05, -0.02, 0.03, -0.01, 0.04]
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "trade_log.jsonl")
        with open(path, "w") as fh:
            # An open trade (no exit_date) — must be ignored.
            fh.write(json.dumps({"entry_date": "2026-05-27", "pnl_pct": 0.99}) + "\n")
            # Malformed JSON — must be skipped without raising.
            fh.write("{ not json\n")
            # An empty line.
            fh.write("\n")
            # A closed trade missing pnl_pct — skipped.
            fh.write(json.dumps({"exit_date": "2026-05-28"}) + "\n")
            # The real closed trades.
            for p in pnls:
                fh.write(json.dumps({"exit_date": "2026-05-28", "pnl_pct": p}) + "\n")

        result = pt.compute_trade_sharpe(trade_log_path=path)
    assert result is not None, "5 valid closed trades should produce a Sharpe"
    assert result["n_trades"] == 5

    mean_p = sum(pnls) / 5
    var_p  = sum((p - mean_p) ** 2 for p in pnls) / 4
    std_p  = math.sqrt(var_p)
    expected = mean_p / std_p
    assert _close(result["trade_sharpe"], expected, tol=1e-6), \
        f"trade_sharpe: got {result['trade_sharpe']}, want {expected}"
    # Win rate: 3 of 5 trades had pnl_pct > 0.
    assert _close(result["win_rate"], 3 / 5)


def test_format_sharpe_summary_handles_missing_data():
    """Formatter must return a non-empty placeholder when both inputs are None."""
    out = pt.format_sharpe_summary(None, None)
    assert "insufficient data" in out.lower()


def test_format_sharpe_summary_renders_both_metrics():
    """Both metrics present → both appear in the one-liner."""
    eq = {
        "sharpe": 1.5, "n_returns": 30,
        "first_date": "2026-04-01", "last_date": "2026-05-15",
        "risk_free_rate": 0.045, "mean_daily_return": 0.001,
        "std_daily_return": 0.01, "annualized_return": 0.25,
    }
    tr = {
        "trade_sharpe": 0.72, "n_trades": 20,
        "mean_pnl_pct": 0.012, "std_pnl_pct": 0.018, "win_rate": 0.65,
    }
    out = pt.format_sharpe_summary(eq, tr)
    assert "1.50" in out
    assert "0.72" in out
    assert "20 closed trades" in out


# ─────────────────────────────────────────────────────────────────────────────
# Standalone runner — used when pytest is not installed
# ─────────────────────────────────────────────────────────────────────────────

def _run_all() -> int:
    """Execute every ``test_*`` function in this module, print PASS/FAIL.

    Returns the number of failures so the script can exit non-zero in CI.
    """
    tests = [
        (name, fn)
        for name, fn in globals().items()
        if name.startswith("test_") and callable(fn)
    ]
    failures = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS  {name}")
        except Exception:
            failures += 1
            print(f"FAIL  {name}")
            traceback.print_exc()
    print(f"\n{len(tests) - failures}/{len(tests)} tests passed.")
    return failures


if __name__ == "__main__":
    sys.exit(0 if _run_all() == 0 else 1)
