"""Unit tests for swing_signals.py (PEAD + analyst-cluster scoring helpers)."""
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import swing_signals as S


def _frame(closes, volumes, cols=("close", "volume")):
    n = len(closes)
    idx = pd.bdate_range("2020-01-01", periods=n)
    return pd.DataFrame({cols[0]: closes, cols[1]: volumes}, index=idx)


def _uptrend_base(n=60, price=100.0, vol=1_000_000.0):
    """Gently rising series so EMA20 > EMA50 (uptrend) with flat baseline volume."""
    closes = [price + i * 0.5 for i in range(n)]
    volumes = [vol] * n
    return closes, volumes


def test_pead_fires_on_earnings_reaction_in_uptrend():
    S.PEAD_BONUS_ENABLED = True
    closes, volumes = _uptrend_base()
    # Inject a +8% jump on 3x volume at bar -4 (within the 10-day lookback).
    closes[-4] = closes[-5] * 1.08
    for i in range(-4, 0):
        closes[i] = closes[-4] + (i + 4) * 0.5
    volumes[-4] = volumes[-4] * 3.0
    df = _frame(closes, volumes)
    assert S.pead_active(df) is True


def test_pead_silent_in_downtrend():
    S.PEAD_BONUS_ENABLED = True
    n = 60
    closes = [200.0 - i * 0.5 for i in range(n)]   # falling → EMA20 < EMA50
    volumes = [1_000_000.0] * n
    closes[-4] = closes[-5] * 1.08
    volumes[-4] *= 3.0
    df = _frame(closes, volumes)
    assert S.pead_active(df) is False


def test_pead_needs_volume_spike():
    S.PEAD_BONUS_ENABLED = True
    closes, volumes = _uptrend_base()
    closes[-4] = closes[-5] * 1.08          # jump but NO volume spike
    df = _frame(closes, volumes)
    assert S.pead_active(df) is False


def test_pead_needs_big_jump():
    S.PEAD_BONUS_ENABLED = True
    closes, volumes = _uptrend_base()
    closes[-4] = closes[-5] * 1.02          # only +2% (< 5%) on a vol spike
    volumes[-4] *= 3.0
    df = _frame(closes, volumes)
    assert S.pead_active(df) is False


def test_pead_decays_after_lookback():
    S.PEAD_BONUS_ENABLED = True
    closes, volumes = _uptrend_base(n=80)
    # Reaction far in the past (bar -15, beyond the 10-day window).
    closes[-15] = closes[-16] * 1.08
    volumes[-15] *= 3.0
    df = _frame(closes, volumes)
    assert S.pead_active(df) is False


def test_pead_flag_off():
    S.PEAD_BONUS_ENABLED = False
    closes, volumes = _uptrend_base()
    closes[-4] = closes[-5] * 1.08
    volumes[-4] *= 3.0
    df = _frame(closes, volumes)
    assert S.pead_active(df) is False
    S.PEAD_BONUS_ENABLED = True


def test_pead_column_tolerant():
    """Backtester frames use Capitalized columns; the helper must accept both."""
    S.PEAD_BONUS_ENABLED = True
    closes, volumes = _uptrend_base()
    closes[-4] = closes[-5] * 1.08
    for i in range(-4, 0):
        closes[i] = closes[-4] + (i + 4) * 0.5
    volumes[-4] *= 3.0
    df = _frame(closes, volumes, cols=("Close", "Volume"))
    assert S.pead_active(df) is True


def test_analyst_cluster_off_by_default():
    assert S.ANALYST_CLUSTER_BONUS_ENABLED is False
    assert S.analyst_cluster_active("AAPL") is False


def test_pead_insufficient_history():
    S.PEAD_BONUS_ENABLED = True
    df = _frame([100.0] * 10, [1_000_000.0] * 10)
    assert S.pead_active(df) is False
