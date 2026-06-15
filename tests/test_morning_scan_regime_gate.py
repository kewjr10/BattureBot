"""
Tests for the SWING SPY market-regime gate added to morning_scan._check_swing_row
(kaizen cycle 4).

The backtester (_build_swing_calendar) only emits a BUY when SPY is in a bull
regime and a SELL when SPY is in a bear regime. The live scan previously omitted
this gate, surfacing setups the validated strategy would never trade. Also covers
the warm-up off-by-one fix (require len > MIN_BARS).
"""
import os
import sys

import numpy as np
import pandas as pd

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

# In the full suite test_batturebot.py parks a MagicMock at
# sys.modules['morning_scan'], so a plain ``import morning_scan`` would yield the
# stub (where _check_swing_row is a truthy MagicMock). Load the real module from
# disk. backtester (its dependency) is NOT stubbed, so its real constants load.
from _real_modules import load_real  # noqa: E402

msc = load_real("morning_scan")


def _frame(direction: str, n: int = 260) -> pd.DataFrame:
    """Build a precomputed-style frame whose last bar triggers `direction`."""
    if direction == "BUY":
        last = dict(ADX=30.0, RSI=60.0, ema20=110.0, ema50=105.0, ema200=100.0,
                    macd_line=2.0, macd_sig=1.0, macd_hist=0.5, Close=120.0,
                    atr14=2.0, VolRatio=2.0, confluence=8.0)
        prev_hist = 0.2  # mh > prev_mh
    else:  # SELL
        last = dict(ADX=30.0, RSI=40.0, ema20=90.0, ema50=95.0, ema200=100.0,
                    macd_line=1.0, macd_sig=2.0, macd_hist=-0.5, Close=80.0,
                    atr14=2.0, VolRatio=2.0, confluence=8.0)
        prev_hist = -0.2  # mh < prev_mh

    cols = ["ADX", "RSI", "ema20", "ema50", "ema200", "macd_line", "macd_sig",
            "macd_hist", "Close", "atr14", "VolRatio", "confluence", "High", "Low"]
    data = {c: np.full(n, last.get(c, 1.0), dtype=float) for c in cols}
    data["High"] = data["Close"] * 1.01
    data["Low"] = data["Close"] * 0.99
    df = pd.DataFrame(data)
    df.loc[df.index[-2], "macd_hist"] = prev_hist
    return df


def test_buy_passes_in_bull_regime():
    out = msc._check_swing_row(_frame("BUY"), spy_bull=True, spy_bear=False)
    assert out is not None and out["direction"] == "BUY"


def test_buy_blocked_outside_bull_regime():
    out = msc._check_swing_row(_frame("BUY"), spy_bull=False, spy_bear=False)
    assert out is None


def test_sell_passes_in_bear_regime():
    out = msc._check_swing_row(_frame("SELL"), spy_bull=False, spy_bear=True)
    assert out is not None and out["direction"] == "SELL"


def test_sell_blocked_outside_bear_regime():
    out = msc._check_swing_row(_frame("SELL"), spy_bull=True, spy_bear=False)
    assert out is None


def test_regime_unknown_skips_gate():
    # Both None => regime unknown => gate skipped (backward compatible).
    out = msc._check_swing_row(_frame("BUY"))
    assert out is not None and out["direction"] == "BUY"


def test_warmup_requires_more_than_min_bars():
    # Exactly MIN_BARS rows must be rejected (one bar too early vs backtester).
    df = _frame("BUY", n=msc.MIN_BARS)
    assert msc._check_swing_row(df, spy_bull=True) is None
    df2 = _frame("BUY", n=msc.MIN_BARS + 1)
    assert msc._check_swing_row(df2, spy_bull=True) is not None


def test_spy_regime_helper_matches_definition():
    # bull = Close>EMA200 & EMA20>EMA50 ; bear = Close<EMA200
    bull_df = pd.DataFrame({"Close": [110.0], "ema20": [108.0], "ema50": [105.0],
                            "ema200": [100.0]})
    assert msc._spy_regime(bull_df) == (True, False)
    bear_df = pd.DataFrame({"Close": [90.0], "ema20": [95.0], "ema50": [98.0],
                            "ema200": [100.0]})
    assert msc._spy_regime(bear_df) == (False, True)
    # neutral: above EMA200 but EMA20<EMA50 -> neither bull nor bear
    neutral_df = pd.DataFrame({"Close": [105.0], "ema20": [101.0], "ema50": [103.0],
                               "ema200": [100.0]})
    assert msc._spy_regime(neutral_df) == (False, False)
