"""Tests for the portfolio equity-curve Sharpe metric.

The legacy ``compute_trade_metrics`` Sharpe sums each trade's pct return onto
its exit day and zero-fills the full business-day span.  For a low-frequency
strategy this structurally inflates the daily-return std (long zero stretches
between sparse trades), understating Sharpe ~2x.

``portfolio_curve_metrics`` is the correct alternative: given a daily portfolio
equity curve (realized cash + marked-to-market open positions), it computes the
annualized Sharpe / max-drawdown / CAGR from the *daily-return* series of that
curve — exactly what a real account experiences.
"""

from __future__ import annotations

import math
from datetime import date

import numpy as np
import pandas as pd
import pytest

import backtester


def _curve_from_returns(start: date, returns):
    """Build a {date: equity} curve from a list of daily simple returns,
    starting equity 100.0 on ``start`` then one business day per return."""
    idx = pd.bdate_range(start, periods=len(returns) + 1)
    eq = [100.0]
    for r in returns:
        eq.append(eq[-1] * (1.0 + r))
    return {ts.date(): v for ts, v in zip(idx, eq)}


def test_sharpe_matches_annualized_daily_return_stats():
    # Distinct daily returns so std > 0; Sharpe = mean/std(ddof=1) * sqrt(252).
    returns = [0.01, -0.005, 0.02, 0.0, 0.015, -0.01, 0.008]
    curve = _curve_from_returns(date(2020, 1, 6), returns)

    m = backtester.portfolio_curve_metrics(curve)

    r = np.array(returns)
    expected = r.mean() / r.std(ddof=1) * math.sqrt(252)
    assert m["sharpe"] == pytest.approx(expected, rel=1e-9)


def test_max_drawdown_is_peak_to_trough_pct():
    # 100 -> 110 -> 90 -> 95: deepest drawdown is 110 -> 90 = -18.18%.
    curve = {
        date(2020, 1, 6): 100.0,
        date(2020, 1, 7): 110.0,
        date(2020, 1, 8): 90.0,
        date(2020, 1, 9): 95.0,
    }
    m = backtester.portfolio_curve_metrics(curve)
    assert m["max_drawdown_pct"] == pytest.approx(-100.0 * 20.0 / 110.0, rel=1e-9)


def test_constant_equity_gives_zero_sharpe_not_nan():
    curve = {date(2020, 1, d): 100.0 for d in range(6, 11)}
    m = backtester.portfolio_curve_metrics(curve)
    assert m["sharpe"] == 0.0
    assert m["max_drawdown_pct"] == 0.0


def test_degenerate_curve_returns_zeros():
    assert backtester.portfolio_curve_metrics({})["sharpe"] == 0.0
    assert backtester.portfolio_curve_metrics({date(2020, 1, 6): 100.0})["sharpe"] == 0.0


def test_window_restricts_returns_to_oos_span():
    # 10 flat-ish IS days then volatile OOS days. Windowing to OOS must change
    # Sharpe vs the full curve.
    is_returns = [0.0001] * 10
    oos_returns = [0.03, -0.02, 0.025, -0.015, 0.02]
    curve = _curve_from_returns(date(2014, 1, 6), is_returns + oos_returns)

    split = sorted(curve)[11]  # first OOS return's day
    full = backtester.portfolio_curve_metrics(curve)
    oos = backtester.portfolio_curve_metrics(curve, since=split)

    r = np.array(oos_returns)
    expected_oos = r.mean() / r.std(ddof=1) * math.sqrt(252)
    assert oos["sharpe"] == pytest.approx(expected_oos, rel=1e-6)
    assert oos["sharpe"] != pytest.approx(full["sharpe"], rel=1e-6)


def test_accepts_pandas_series_input():
    returns = [0.01, -0.005, 0.02]
    curve = _curve_from_returns(date(2020, 1, 6), returns)
    series = pd.Series(curve)
    m_series = backtester.portfolio_curve_metrics(series)
    m_dict = backtester.portfolio_curve_metrics(curve)
    assert m_series["sharpe"] == pytest.approx(m_dict["sharpe"], rel=1e-12)
