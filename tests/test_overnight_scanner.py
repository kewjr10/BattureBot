"""
test_overnight_scanner.py - unit tests for the N-027 overnight macro system.

Covers the deterministic, network-free logic:
- bluesky_sentinel: geo-keyword extraction, credibility scoring, level mapping
- overnight_scanner: correlation -> severity, severity escalation, and the
  conflict-region ADSB assessment (the global-count false-positive guard).

Network helpers (_search, _get_followers, fetch_xau_spike, fetch_adsb_safe)
are intentionally NOT exercised here - they are thin urllib/requests wrappers.
"""

import os
import sys

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from data_sources import bluesky_sentinel as b
import overnight_scanner as o


# ---------------------------------------------------------------------------
# bluesky_sentinel: geo keyword extraction
# ---------------------------------------------------------------------------
def test_geo_matches_conflict_city():
    assert "tel aviv" in b._geo_keywords("Strikes reported near Tel Aviv overnight")


def test_geo_matches_multiword_chokepoint():
    assert "strait of hormuz" in b._geo_keywords("Tankers diverting from the Strait of Hormuz")


def test_geo_matches_coordinates():
    kw = b._geo_keywords("Impact confirmed at 31.52, 34.45 per OSINT")
    assert "coordinates" in kw


def test_geo_no_false_positive_substring():
    # "aden" inside "garden", "gaza" must not match partial words
    assert b._geo_keywords("a lovely garden in the suburbs") == []


def test_geo_empty_text():
    assert b._geo_keywords("") == []


def test_geo_dedup():
    kw = b._geo_keywords("Kyiv Kyiv Kyiv under alert")
    assert kw.count("kyiv") == 1


# ---------------------------------------------------------------------------
# bluesky_sentinel: scoring + levels
# ---------------------------------------------------------------------------
def _item(**kw):
    base = {"reposts": 0, "likes": 0, "geo": [], "following": False, "followers": 0}
    base.update(kw)
    return base


def test_base_score_components():
    # reposts(.2) + likes(.1) + geo(.2) + following(.1) = 0.6, no follower bonus
    it = _item(reposts=10, likes=25, geo=["tehran"], following=True)
    assert b._base_score(it) == pytest.approx(0.6)


def test_final_score_caps_at_one():
    it = _item(reposts=99, likes=99, geo=["tehran"], following=True, followers=9000)
    assert b._final_score(it) == 1.0


def test_final_score_follower_bonus():
    it = _item(followers=5000)
    assert b._final_score(it) == pytest.approx(0.4)
    it_below = _item(followers=4999)
    assert b._final_score(it_below) == 0.0


def test_thresholds_are_inclusive_boundaries():
    assert b._level(b.HIGH_CONFIDENCE_THRESHOLD) == "HIGH_CONFIDENCE"
    assert b._level(b.SIGNAL_THRESHOLD) == "SIGNAL"
    assert b._level(b.SIGNAL_THRESHOLD - 0.001) == "NONE"


def test_high_confidence_requires_follower_plus_traction():
    # follower(.4) + geo(.2) + like(.1) = 0.7 -> HIGH_CONFIDENCE
    it = _item(followers=6000, geo=["beirut"], likes=30)
    assert b._final_score(it) == pytest.approx(0.7)
    assert b._level(b._final_score(it)) == "HIGH_CONFIDENCE"


# ---------------------------------------------------------------------------
# overnight_scanner: correlation matrix
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("hc,xau,adsb,expected", [
    (1, True,  False, "CRITICAL"),   # high-conf + spike
    (1, False, False, "WARNING"),    # high-conf only
    (0, True,  False, "INFO"),       # spike only
    (0, False, False, None),         # quiet
    (1, False, True,  "CRITICAL"),   # WARNING escalated by adsb
    (0, True,  True,  "WARNING"),    # INFO escalated by adsb
    (1, True,  True,  "CRITICAL"),   # already top, adsb no-op
    (0, False, True,  None),         # adsb alone is not an alert
])
def test_correlate(hc, xau, adsb, expected):
    assert o.correlate(hc, xau, adsb) == expected


def test_escalate_caps_at_critical():
    assert o._escalate("CRITICAL") == "CRITICAL"
    assert o._escalate("INFO") == "WARNING"
    assert o._escalate("WARNING") == "CRITICAL"
    assert o._escalate(None) is None


# ---------------------------------------------------------------------------
# overnight_scanner: conflict-region ADSB assessment
# (regression guard for the global-count false positive: ~273 aircraft worldwide
#  is normal and must NOT trip the gate.)
# ---------------------------------------------------------------------------
def _ac(region):
    return {"callsign": "TEST", "lat": 1.0, "lon": 1.0, "region": region}


def test_adsb_global_baseline_is_not_an_anomaly():
    # 273 aircraft globally, all in "Other" / broad "East Asia" -> no anomaly
    adsb = [_ac("Other")] * 200 + [_ac("East Asia")] * 73
    info = o.assess_adsb(adsb)
    assert info["anomaly"] is False
    assert info["global_total"] == 273
    assert info["conflict_total"] == 0


def test_adsb_concentration_in_watched_region_triggers():
    adsb = [_ac("Middle East")] * 6 + [_ac("Other")] * 50
    info = o.assess_adsb(adsb)
    assert info["anomaly"] is True
    assert info["top_region"] == "Middle East"
    assert info["top_count"] == 6


def test_adsb_below_threshold_no_anomaly():
    adsb = [_ac("Eastern Europe")] * 4 + [_ac("Other")] * 10
    info = o.assess_adsb(adsb)
    assert info["anomaly"] is False
    assert info["conflict_total"] == 4


def test_adsb_east_asia_excluded_taiwan_included():
    # 20 routine "East Asia" flights must NOT trip; 5 "Taiwan Strait" must.
    info = o.assess_adsb([_ac("East Asia")] * 20)
    assert info["anomaly"] is False
    info2 = o.assess_adsb([_ac("Taiwan Strait")] * 5)
    assert info2["anomaly"] is True
    assert info2["top_region"] == "Taiwan Strait"


def test_adsb_handles_none_and_empty():
    for bad in (None, [], "nope", 42):
        info = o.assess_adsb(bad)
        assert info["anomaly"] is False
        assert info["conflict_total"] == 0


# ---------------------------------------------------------------------------
# overnight_scanner: scan window
# ---------------------------------------------------------------------------
def test_scan_window_wraps_midnight():
    from datetime import datetime
    assert o._in_scan_window(datetime(2026, 6, 10, 23, 0)) is True   # 23:00
    assert o._in_scan_window(datetime(2026, 6, 10, 2, 0)) is True    # 02:00
    assert o._in_scan_window(datetime(2026, 6, 10, 7, 59)) is True   # 07:59
    assert o._in_scan_window(datetime(2026, 6, 10, 8, 0)) is False   # 08:00
    assert o._in_scan_window(datetime(2026, 6, 10, 14, 0)) is False  # 14:00
    assert o._in_scan_window(datetime(2026, 6, 10, 21, 59)) is False # 21:59
