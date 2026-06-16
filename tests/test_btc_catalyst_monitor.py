"""
tests/test_btc_catalyst_monitor.py
==================================
Unit tests for the pure spike-detection core of btc_catalyst_monitor. Network
fetch (fetch_btc_spot) and the daemon loop are not exercised.
"""

import os
import sys

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)

import btc_catalyst_monitor as bm  # noqa: E402


def _samples(*pairs):
    return [{"ts": ts, "price": px} for ts, px in pairs]


def test_up_spike_detected():
    s = _samples((0, 100000.0), (1800, 101000.0))
    r = bm.compute_spike(s, 106000.0, window_seconds=3600, threshold_pct=5.0, now_ts=3500)
    assert r["spike"] is True
    assert r["direction"] == "up"
    assert r["baseline"] == 100000.0
    assert r["pct"] == 6.0


def test_down_spike_detected():
    s = _samples((0, 100000.0))
    r = bm.compute_spike(s, 93000.0, window_seconds=3600, threshold_pct=5.0, now_ts=1000)
    assert r["spike"] is True
    assert r["direction"] == "down"
    assert r["pct"] == -7.0


def test_small_move_no_spike():
    s = _samples((0, 100000.0))
    r = bm.compute_spike(s, 102000.0, window_seconds=3600, threshold_pct=5.0, now_ts=1000)
    assert r["spike"] is False
    assert r["pct"] == 2.0


def test_baseline_only_from_within_window():
    # The cheap old print (200 @ ts=0) is OUTSIDE the 1h window (cutoff=400);
    # baseline must come from the in-window sample (100000 @ ts=3000), so a +2%
    # move is NOT a spike.
    s = _samples((0, 200.0), (3000, 100000.0))
    r = bm.compute_spike(s, 102000.0, window_seconds=3600, threshold_pct=5.0, now_ts=4000)
    assert r["baseline"] == 100000.0
    assert r["spike"] is False


def test_no_in_window_samples_is_safe():
    s = _samples((0, 100000.0))
    r = bm.compute_spike(s, 150000.0, window_seconds=3600, threshold_pct=5.0, now_ts=999999)
    assert r["spike"] is False
    assert r["baseline"] is None


def test_zero_or_bad_price_is_safe():
    s = _samples((0, 100000.0))
    r = bm.compute_spike(s, 0.0, window_seconds=3600, threshold_pct=5.0, now_ts=1000)
    assert r["spike"] is False
