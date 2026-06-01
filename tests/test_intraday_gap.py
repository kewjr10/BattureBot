"""
test_intraday_gap.py — Intraday gap-continuation module tests.

Covers the four behaviours called out in the staging spec:
  * gap detection            — scan() finds >0.5% gaps, ignores sub-threshold
  * direction confirmation   — first 5-min bar must continue the gap direction
  * stop calculation         — stop sits at the gap-fill level (prev_close)
  * target calculation       — target honours the 1.5:1 minimum R:R

Plus the score gate (>= 7.0) and 1%-risk position sizing.

The scanner takes injected providers (data / score / equity) so every unit
runs without a broker or network. data_provider(symbol) returns a dict with
prev_close, today_open, first_bar_open, first_bar_close.
"""

import os
import sys

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from intraday_gap import IntradayGapScanner


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def make_scanner(data, scores=None, equity=100_000.0):
    """Build a scanner from plain dicts.

    `data`  : {symbol: {prev_close, today_open, first_bar_open, first_bar_close}}
    `scores`: {symbol: signal_score}  (defaults to 9.0 — comfortably above gate)
    """
    scores = scores or {sym: 9.0 for sym in data}
    return IntradayGapScanner(
        watchlist=list(data.keys()),
        data_provider=lambda s: data.get(s),
        score_provider=lambda s: scores.get(s, 0.0),
        equity_provider=lambda: equity,
    )


# ---------------------------------------------------------------------------
# 1. Gap detection
# ---------------------------------------------------------------------------
def test_scan_detects_gap_down_short():
    # 1% gap down (100 -> 99), first 5-min bar continues lower (close < open).
    data = {"AAA": {"prev_close": 100.0, "today_open": 99.0,
                    "first_bar_open": 99.0, "first_bar_close": 98.5}}
    setups = make_scanner(data).scan()
    assert len(setups) == 1
    assert setups[0]["symbol"] == "AAA"
    assert setups[0]["side"] == "SELL"
    assert setups[0]["gap_direction"] == "down"


def test_scan_detects_gap_up_long():
    # 1% gap up (100 -> 101), first bar continues higher (close > open).
    data = {"BBB": {"prev_close": 100.0, "today_open": 101.0,
                    "first_bar_open": 101.0, "first_bar_close": 101.6}}
    setups = make_scanner(data).scan()
    assert len(setups) == 1
    assert setups[0]["side"] == "BUY"
    assert setups[0]["gap_direction"] == "up"


def test_scan_ignores_subthreshold_gap():
    # 0.3% gap down — below the 0.5% threshold, no setup even with continuation.
    data = {"CCC": {"prev_close": 100.0, "today_open": 99.7,
                    "first_bar_open": 99.7, "first_bar_close": 99.4}}
    assert make_scanner(data).scan() == []


# ---------------------------------------------------------------------------
# 2. Direction confirmation
# ---------------------------------------------------------------------------
def test_scan_rejects_gap_down_without_continuation():
    # Gapped down but first bar reversed UP (close > open) — not "gap and go".
    data = {"DDD": {"prev_close": 100.0, "today_open": 99.0,
                    "first_bar_open": 99.0, "first_bar_close": 99.4}}
    assert make_scanner(data).scan() == []


def test_scan_rejects_gap_up_without_continuation():
    # Gapped up but first bar reversed DOWN.
    data = {"EEE": {"prev_close": 100.0, "today_open": 101.0,
                    "first_bar_open": 101.0, "first_bar_close": 100.6}}
    assert make_scanner(data).scan() == []


# ---------------------------------------------------------------------------
# 3. Score gate (>= 7.0)
# ---------------------------------------------------------------------------
def test_should_enter_blocks_weak_score():
    data = {"FFF": {"prev_close": 100.0, "today_open": 99.0,
                    "first_bar_open": 99.0, "first_bar_close": 98.5}}
    scanner = make_scanner(data, scores={"FFF": 6.9})
    # Valid gap + confirmation, but score under 7.0 → no entry.
    assert scanner.should_enter("FFF", gap_pct=-0.01, first_bar_confirms=True) is False
    assert scanner.scan() == []


def test_should_enter_passes_strong_score():
    data = {"GGG": {"prev_close": 100.0, "today_open": 99.0,
                    "first_bar_open": 99.0, "first_bar_close": 98.5}}
    scanner = make_scanner(data, scores={"GGG": 7.0})
    assert scanner.should_enter("GGG", gap_pct=-0.01, first_bar_confirms=True) is True


def test_should_enter_requires_confirmation_and_threshold():
    scanner = make_scanner(
        {"HHH": {"prev_close": 100.0, "today_open": 99.0,
                 "first_bar_open": 99.0, "first_bar_close": 98.5}},
        scores={"HHH": 9.0},
    )
    # No first-bar confirmation.
    assert scanner.should_enter("HHH", gap_pct=-0.01, first_bar_confirms=False) is False
    # Gap below threshold (0.3%).
    assert scanner.should_enter("HHH", gap_pct=-0.003, first_bar_confirms=True) is False


# ---------------------------------------------------------------------------
# 4. Stop calculation — gap-fill level (prev_close)
# ---------------------------------------------------------------------------
def test_calculate_stop_short_is_prev_close_above_entry():
    scanner = make_scanner({})
    stop = scanner.calculate_stop(entry=98.5, gap_direction="down", prev_close=100.0)
    assert stop == 100.0          # gap-fill level
    assert stop > 98.5            # protective stop sits above a short entry


def test_calculate_stop_long_is_prev_close_below_entry():
    scanner = make_scanner({})
    stop = scanner.calculate_stop(entry=101.6, gap_direction="up", prev_close=100.0)
    assert stop == 100.0
    assert stop < 101.6           # protective stop sits below a long entry


# ---------------------------------------------------------------------------
# 5. Target calculation — 1.5:1 minimum R:R
# ---------------------------------------------------------------------------
def test_calculate_target_short_default_rr():
    scanner = make_scanner({})
    # entry 98, stop 100 -> risk 2 -> short target = 98 - 1.5*2 = 95
    assert scanner.calculate_target(entry=98.0, stop=100.0) == pytest.approx(95.0)


def test_calculate_target_long_default_rr():
    scanner = make_scanner({})
    # entry 102, stop 100 -> risk 2 -> long target = 102 + 1.5*2 = 105
    assert scanner.calculate_target(entry=102.0, stop=100.0) == pytest.approx(105.0)


def test_calculate_target_custom_rr():
    scanner = make_scanner({})
    assert scanner.calculate_target(entry=102.0, stop=100.0, min_rr=2.0) == pytest.approx(106.0)


# ---------------------------------------------------------------------------
# 6. Position sizing — 1% risk per trade
# ---------------------------------------------------------------------------
def test_position_size_one_percent_risk():
    scanner = make_scanner({}, equity=100_000.0)
    # 1% of 100k = $1,000 risk budget; $2 risk/share -> 500 shares.
    qty = scanner.calculate_position_size(entry=98.0, stop=100.0, equity=100_000.0)
    assert qty == 500


def test_setup_fields_are_consistent():
    data = {"III": {"prev_close": 100.0, "today_open": 99.0,
                    "first_bar_open": 99.0, "first_bar_close": 98.0}}
    setup = make_scanner(data, equity=100_000.0).scan()[0]
    # entry at first-bar close, stop at gap fill, target 1.5R below for a short.
    assert setup["entry"] == pytest.approx(98.0)
    assert setup["stop"] == pytest.approx(100.0)
    assert setup["target"] == pytest.approx(98.0 - 1.5 * (100.0 - 98.0))
    assert setup["qty"] >= 1
    # R:R must clear the 1.5 minimum.
    risk = abs(setup["entry"] - setup["stop"])
    reward = abs(setup["entry"] - setup["target"])
    assert reward / risk == pytest.approx(1.5)
