"""
test_forex_geo_reversal.py — FOREX-G002 generalized geopolitical spike /
mean-reversion bypass in forex_bot.

Covers:
  1. _in_spike_window    — generalized (renamed from _gold_in_spike_window)
  2. _in_reversal_window — post-spike mean-reversion detector
  3. _gate               — SHORT allowed in a reversal window regardless of trend

Run with:  pytest tests/test_forex_geo_reversal.py -v
"""

import os
import sys
from datetime import date

import pandas as pd
import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import forex_bot


def _daily(closes):
    """Minimal prepared frame: the detectors and _realized_vol only read Close."""
    return pd.DataFrame({"Close": [float(c) for c in closes]})


# ── 1. _in_spike_window (rename of _gold_in_spike_window) ──────────────────────
def test_in_spike_window_exists_and_old_name_gone():
    assert hasattr(forex_bot, "_in_spike_window")
    assert not hasattr(forex_bot, "_gold_in_spike_window")


def test_in_spike_window_true_on_2pct_jump():
    # +2.5% single-bar move inside the 4-bar window
    daily = _daily([100, 100, 100, 102.5, 102.6])
    assert forex_bot._in_spike_window(daily) is True


def test_in_spike_window_false_without_jump():
    daily = _daily([100, 100.3, 100.5, 100.7, 100.9])  # all sub-1% bars
    assert forex_bot._in_spike_window(daily) is False


# ── 2. _in_reversal_window ─────────────────────────────────────────────────────
def test_reversal_true_on_spike_then_drop():
    # +2% spike (100→102), then ≥1% drop from the local high inside last 3 bars:
    # last-3 high = 102.0, current = 100.8 → (102-100.8)/102 = 1.18% ≥ 1%
    daily = _daily([100, 100, 100, 100, 100, 102.0, 101.5, 100.8])
    assert forex_bot._in_reversal_window(daily) is True


def test_reversal_false_when_spike_but_no_drop_yet():
    # +2.1% spike but price keeps drifting up — no reversal off the local high.
    daily = _daily([100, 100, 100, 100, 100, 102.1, 102.3, 102.5])
    assert forex_bot._in_reversal_window(daily) is False


def test_reversal_false_when_no_spike():
    # A >1% drop is present (100.2→98.5) but no ≥2% single-bar spike precedes it.
    daily = _daily([100, 100, 100, 100, 100, 100.2, 99.5, 98.5])
    assert forex_bot._in_reversal_window(daily) is False


# ── 3. _gate — G002 bypass was TESTED_REJECTED; trend-align still governs ──────
# The generalized spike/reversal bypass was prototyped in _gate() but reverted:
# it was metrics-neutral on the source-of-truth backtester (0 new trades, OOS
# Sharpe unchanged, below the KAIZEN ×1.05 gate). The detectors are kept for
# future use, but the live gate must still enforce trend-alignment — including
# when a reversal window is active. These tests guard that shipped behavior so
# a future re-introduction of the bypass is a deliberate, backtested change.
def _bot():
    """A ForexBot instance without running __init__ (no live broker needed)."""
    return object.__new__(forex_bot.ForexBot)


def test_gate_still_blocks_short_in_reversal_window_against_uptrend():
    bot  = _bot()
    inst = forex_bot._BY_OANDA["EUR_USD"]   # non-metal → no live DXY fetch

    # A genuine reversal scenario (+2% spike then >1% drop off the local high)…
    closes = [100.0] * 18 + [102.0, 101.4, 100.8]
    daily  = _daily(closes)
    assert forex_bot._in_reversal_window(daily) is True

    # …but with trend mocked UP, the SHORT must STILL be trend-blocked, because
    # the G002 bypass was rejected and is not in the shipped gate.
    last = pd.Series({
        "Close":        100.8,
        "ema200":       103.0,   # Close < ema200 → EMA200 short-anchor would pass
        "daily_trend":  "UP",
        "weekly_trend": "UP",
    })
    sigs = pd.Series(["SHORT"] * len(closes))
    i    = len(closes) - 1
    today = date(2026, 6, 3)     # Wednesday, not an FOMC date — not a blackout
    assert forex_bot.is_blackout(today) is False

    reason = bot._gate(inst, "SHORT", last, daily, sigs, i, today)
    assert reason is not None and "trend not aligned" in reason, (
        f"reversal-window SHORT must remain trend-blocked (bypass rejected), got: {reason!r}"
    )


def test_gate_allows_short_with_aligned_downtrend():
    # Sanity: a normally-aligned SHORT (down daily+weekly, Close < ema200, prior
    # SHORT for second-touch, low vol) passes the gate — the rename/refactor did
    # not break the baseline path.
    bot  = _bot()
    inst = forex_bot._BY_OANDA["EUR_USD"]

    closes = [100.0 - 0.1 * k for k in range(24)]   # steady gentle downtrend
    daily  = _daily(closes)

    last = pd.Series({
        "Close":        float(closes[-1]),
        "ema200":       200.0,                       # Close < ema200 → short OK
        "daily_trend":  "DOWN",
        "weekly_trend": "DOWN",
    })
    sigs = pd.Series(["SHORT"] * len(closes))
    i    = len(closes) - 1
    today = date(2026, 6, 3)

    reason = bot._gate(inst, "SHORT", last, daily, sigs, i, today)
    assert reason is None, f"aligned SHORT should pass, got: {reason!r}"
