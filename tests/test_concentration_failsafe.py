"""
Tests for the concentration_guard earnings-lookup fail-safe (kaizen cycle 3).

Bug: an earnings-lookup failure (yfinance blocked/raised) silently produced
"no catalyst" -> the looser 20% threshold, so a possibly pre-earnings
concentrated position passed the risk gate. The fix distinguishes "no catalyst
found" from "couldn't check" and fails SAFE to the tight 10% threshold on a
data gap (only matters in the 10%-20% exposure band).
"""
import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import concentration_guard as cg  # noqa: E402


def test_data_gap_fails_safe_to_tight_threshold(monkeypatch):
    # earnings lookup failed, no catalyst known
    monkeypatch.setattr(cg, "_collect_catalysts", lambda s, days_out: ([], False))
    # 15% exposure: between the 10% (tight) and 20% (default) thresholds
    res = cg.check_concentration("XYZ", notional=15_000, equity=100_000)
    assert res["data_gap"] is True
    assert res["threshold_used"] == cg.THRESHOLD_NEAR_CATALYST
    assert res["concentrated"] is True
    assert res["hedge_required"] is True


def test_clean_lookup_no_catalyst_uses_default(monkeypatch):
    monkeypatch.setattr(cg, "_collect_catalysts", lambda s, days_out: ([], True))
    res = cg.check_concentration("XYZ", notional=15_000, equity=100_000)
    assert res["data_gap"] is False
    assert res["threshold_used"] == cg.THRESHOLD_DEFAULT
    assert res["concentrated"] is False  # 15% < 20%


def test_data_gap_below_tight_threshold_not_concentrated(monkeypatch):
    monkeypatch.setattr(cg, "_collect_catalysts", lambda s, days_out: ([], False))
    # 8% exposure: below even the tight threshold -> not concentrated
    res = cg.check_concentration("XYZ", notional=8_000, equity=100_000)
    assert res["concentrated"] is False


def test_real_catalyst_still_uses_tight_threshold(monkeypatch):
    from datetime import date
    cat = [{"type": "earnings", "date": date(2030, 1, 1), "days_away": 2}]
    monkeypatch.setattr(cg, "_collect_catalysts", lambda s, days_out: (cat, True))
    res = cg.check_concentration("XYZ", notional=12_000, equity=100_000)
    assert res["catalyst_nearby"] is True
    assert res["threshold_used"] == cg.THRESHOLD_NEAR_CATALYST
    assert res["concentrated"] is True
