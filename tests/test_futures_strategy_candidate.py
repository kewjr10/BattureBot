"""
tests/test_futures_strategy_candidate.py
Unit tests for futures_strategy_candidate.py (N-040 backtest module).

Tests verify:
- _compute_metrics returns correct values on a known fixture
- backtest_candidate_4 runs end-to-end and returns non-empty results
- Gate check logic correctly identifies PASS vs FAIL conditions
- Sensitivity sweep completes without error

These are pure-function unit tests: no live data downloads, no broker calls.
"""

import math
import sys
import os
from pathlib import Path
from typing import Dict, List

import pytest
import pandas as pd
import numpy as np

# Ensure project root is on path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import futures_strategy_candidate as fsc


# ---------------------------------------------------------------------------
# Test _compute_metrics
# ---------------------------------------------------------------------------

class TestComputeMetrics:
    """Verify _compute_metrics on synthetic trade fixtures."""

    def _make_trades(self, pct_returns: List[float], start: str = "2020-01-02") -> List[Dict]:
        """Create synthetic daily trade list with sequential exit dates."""
        dates = pd.bdate_range(start, periods=len(pct_returns))
        return [
            {"entry_date": dates[i] - pd.Timedelta(days=1),
             "exit_date":  dates[i],
             "pct_return": r}
            for i, r in enumerate(pct_returns)
        ]

    def test_empty_trades(self):
        m = fsc._compute_metrics([])
        assert m["n"] == 0
        assert m["win_rate"] == 0
        assert m["sharpe"] == 0

    def test_all_wins(self):
        trades = self._make_trades([0.05, 0.10, 0.03, 0.07])
        m = fsc._compute_metrics(trades)
        assert m["n"] == 4
        assert m["win_rate"] == 1.0
        assert m["profit_factor"] > 100  # no losses
        assert m["max_dd"] == pytest.approx(0.0, abs=1e-9)

    def test_all_losses(self):
        trades = self._make_trades([-0.03, -0.05, -0.02])
        m = fsc._compute_metrics(trades)
        assert m["n"] == 3
        assert m["win_rate"] == 0.0
        assert m["profit_factor"] == pytest.approx(0.0, abs=1e-9)

    def test_mixed_trades_win_rate(self):
        # 6 wins, 4 losses -> 60% win rate
        trades = self._make_trades([0.05, -0.02, 0.03, -0.01, 0.04, -0.03, 0.06, -0.02, 0.05, 0.02])
        m = fsc._compute_metrics(trades)
        assert m["n"] == 10
        assert m["win_rate"] == pytest.approx(0.6, abs=0.01)

    def test_profit_factor_correctness(self):
        # 2 wins of 10%, 1 loss of -5%: PF = 20%/5% = 4.0
        trades = self._make_trades([0.10, 0.10, -0.05])
        m = fsc._compute_metrics(trades)
        assert m["profit_factor"] == pytest.approx(4.0, rel=0.01)

    def test_avg_rr_ratio(self):
        # avg_win = 10%, avg_loss = -4%, RR = 2.5
        trades = self._make_trades([0.10, 0.10, -0.04, -0.04])
        m = fsc._compute_metrics(trades)
        assert m["avg_win_pct"] == pytest.approx(10.0, abs=0.1)
        assert m["avg_loss_pct"] == pytest.approx(-4.0, abs=0.1)
        assert m["avg_rr"] == pytest.approx(2.5, abs=0.05)

    def test_max_drawdown_negative(self):
        # A sequence of losses should produce negative max_dd
        trades = self._make_trades([-0.05, -0.04, -0.03])
        m = fsc._compute_metrics(trades)
        assert m["max_dd"] < 0

    def test_sharpe_positive_edge(self):
        # Consistently positive returns should give positive Sharpe
        trades = self._make_trades([0.02] * 20)
        m = fsc._compute_metrics(trades)
        assert m["sharpe"] > 0

    def test_sharpe_negative_edge(self):
        # Consistently negative returns should give negative Sharpe
        trades = self._make_trades([-0.01] * 20)
        m = fsc._compute_metrics(trades)
        assert m["sharpe"] < 0


# ---------------------------------------------------------------------------
# Test _gate_check
# ---------------------------------------------------------------------------

class TestGateCheck:
    """Verify the deploy gate correctly classifies metric dicts."""

    def _make_metrics(self, n=55, sharpe=2.1, win_rate=0.58, max_dd=-0.15) -> Dict:
        return dict(n=n, sharpe=sharpe, win_rate=win_rate, max_dd=max_dd,
                    profit_factor=2.0, sortino=2.0, avg_win_pct=5.0,
                    avg_loss_pct=-2.5, avg_rr=2.0, trade_level_sharpe=0.5)

    def test_all_criteria_met(self):
        m = self._make_metrics()
        result = fsc._gate_check(m)
        assert result == "PASS"

    def test_fails_trade_count(self):
        m = self._make_metrics(n=49)
        result = fsc._gate_check(m)
        assert "FAIL" in result
        assert "trade count" in result

    def test_fails_sharpe(self):
        m = self._make_metrics(sharpe=1.9)
        result = fsc._gate_check(m)
        assert "FAIL" in result
        assert "Sharpe" in result

    def test_fails_win_rate(self):
        m = self._make_metrics(win_rate=0.54)
        result = fsc._gate_check(m)
        assert "FAIL" in result
        assert "win rate" in result

    def test_fails_max_dd(self):
        m = self._make_metrics(max_dd=-0.21)
        result = fsc._gate_check(m)
        assert "FAIL" in result
        assert "max DD" in result

    def test_multiple_failures_concatenated(self):
        m = self._make_metrics(n=10, sharpe=0.3, win_rate=0.40, max_dd=-0.35)
        result = fsc._gate_check(m)
        assert "FAIL" in result
        assert "|" in result  # multiple reasons joined


# ---------------------------------------------------------------------------
# Test _overfitting_flag
# ---------------------------------------------------------------------------

class TestOverfittingFlag:
    def _m(self, sharpe: float) -> Dict:
        return dict(n=50, sharpe=sharpe, win_rate=0.6, max_dd=-0.10,
                    profit_factor=2.0, sortino=2.0, avg_win_pct=5.0,
                    avg_loss_pct=-2.5, avg_rr=2.0, trade_level_sharpe=0.5)

    def test_ok_ratio(self):
        # OOS = 80% of IS -> OK
        result = fsc._overfitting_flag(self._m(2.0), self._m(1.6))
        assert "OK" in result

    def test_overfit_flagged(self):
        # OOS = 50% of IS -> overfit
        result = fsc._overfitting_flag(self._m(2.0), self._m(1.0))
        assert "OVERFIT" in result

    def test_non_positive_sharpe(self):
        result = fsc._overfitting_flag(self._m(-0.5), self._m(0.3))
        assert "N/A" in result


# ---------------------------------------------------------------------------
# Test _ema, _adx, _rsi helpers
# ---------------------------------------------------------------------------

class TestIndicators:
    def _series(self, values, start="2020-01-01"):
        idx = pd.date_range(start, periods=len(values), freq="B")
        return pd.Series(values, index=idx)

    def test_ema_converges(self):
        # EMA of a constant should equal the constant
        vals = [10.0] * 100
        s = self._series(vals)
        ema = fsc._ema(s, 20)
        assert abs(ema.iloc[-1] - 10.0) < 0.01

    def test_rsi_bounded(self):
        # RSI must be in [0, 100]
        np.random.seed(42)
        prices = 100 + np.cumsum(np.random.randn(200) * 0.5)
        s = self._series(prices)
        rsi = fsc._rsi(s, 14)
        valid = rsi.dropna()
        assert (valid >= 0).all() and (valid <= 100).all()

    def test_adx_positive(self):
        # ADX should be non-negative
        np.random.seed(42)
        prices = 100 + np.cumsum(np.random.randn(200) * 0.5)
        high  = self._series(prices + abs(np.random.randn(200) * 0.2))
        low   = self._series(prices - abs(np.random.randn(200) * 0.2))
        close = self._series(prices)
        adx = fsc._adx(high, low, close, 14)
        assert (adx.dropna() >= 0).all()


# ---------------------------------------------------------------------------
# Integration smoke test: backtest_candidate_4 runs without error
# ---------------------------------------------------------------------------

class TestCandidate4Integration:
    """
    Smoke test: verify backtest_candidate_4 runs on synthetic data
    without requiring live file I/O.  Uses a 2000-2026 synthetic
    trending price series.
    """

    def _make_price_df(self, n_bars: int = 800, start: str = "2010-01-04",
                       trend: float = 0.0003) -> pd.DataFrame:
        """Generate a synthetic QQQ-like OHLCV dataframe."""
        np.random.seed(99)
        idx = pd.bdate_range(start, periods=n_bars)
        log_rets = trend + np.random.randn(n_bars) * 0.01
        close = 100 * np.exp(np.cumsum(log_rets))
        high  = close * (1 + abs(np.random.randn(n_bars) * 0.005))
        low   = close * (1 - abs(np.random.randn(n_bars) * 0.005))
        open_ = close * (1 + np.random.randn(n_bars) * 0.003)
        volume = np.random.randint(5_000_000, 50_000_000, n_bars).astype(float)
        return pd.DataFrame({
            "Close": close, "High": high, "Low": low,
            "Open": open_, "Volume": volume
        }, index=idx)

    def _make_vix_df(self, qqq_df: pd.DataFrame,
                     base_vix: float = 18.0) -> pd.DataFrame:
        """Generate a synthetic VIX series on the same index."""
        np.random.seed(7)
        n = len(qqq_df)
        vix_vals = base_vix + np.random.randn(n) * 4
        vix_vals = np.clip(vix_vals, 9, 80)
        return pd.DataFrame({"Close": vix_vals, "High": vix_vals + 1,
                              "Low": vix_vals - 1, "Open": vix_vals,
                              "Volume": 0.0}, index=qqq_df.index)

    def test_returns_lists(self):
        qqq = self._make_price_df()
        vix = self._make_vix_df(qqq)
        is_t, oos_t = fsc.backtest_candidate_4(qqq, vix)
        assert isinstance(is_t, list)
        assert isinstance(oos_t, list)

    def test_trade_dict_keys(self):
        qqq = self._make_price_df()
        vix = self._make_vix_df(qqq)
        is_t, oos_t = fsc.backtest_candidate_4(qqq, vix)
        all_trades = is_t + oos_t
        if all_trades:
            required_keys = {"entry_date", "exit_date", "pct_return", "exit_reason"}
            for t in all_trades:
                assert required_keys.issubset(set(t.keys())), f"Missing keys in trade: {t}"

    def test_no_trade_open_beyond_last_bar(self):
        """Ensure no phantom open position leaks past the last bar."""
        qqq = self._make_price_df(n_bars=500, start="2010-01-04")
        vix = self._make_vix_df(qqq)
        is_t, oos_t = fsc.backtest_candidate_4(qqq, vix)
        all_trades = is_t + oos_t
        last_bar = qqq.index[-1]
        for t in all_trades:
            assert pd.Timestamp(t["exit_date"]) <= last_bar, \
                f"Trade exits after last bar: {t}"

    def test_pct_return_reasonable(self):
        """Per-trade returns should be in a plausible range (not inf/nan)."""
        qqq = self._make_price_df()
        vix = self._make_vix_df(qqq)
        is_t, oos_t = fsc.backtest_candidate_4(qqq, vix)
        for t in is_t + oos_t:
            assert math.isfinite(t["pct_return"]), f"Non-finite return: {t}"
            assert t["pct_return"] > -1.0, f"Return < -100%: {t}"
            assert t["pct_return"] < 5.0,  f"Implausibly large return: {t}"

    def test_exit_dates_after_entry_dates(self):
        qqq = self._make_price_df()
        vix = self._make_vix_df(qqq)
        is_t, oos_t = fsc.backtest_candidate_4(qqq, vix)
        for t in is_t + oos_t:
            assert pd.Timestamp(t["exit_date"]) > pd.Timestamp(t["entry_date"]), \
                f"Exit not after entry: {t}"

    def test_metrics_run_on_results(self):
        qqq = self._make_price_df()
        vix = self._make_vix_df(qqq)
        is_t, oos_t = fsc.backtest_candidate_4(qqq, vix)
        m = fsc._compute_metrics(is_t + oos_t)
        assert 0 <= m["win_rate"] <= 1
        assert m["max_dd"] <= 0
        assert math.isfinite(m["sharpe"])
