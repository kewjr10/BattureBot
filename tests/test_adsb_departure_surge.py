"""
Tests for MAC-ADSB-001 — Military Base Departure Surge Detector
"""
import math
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

# Load real macro_sentinel from disk — in the full suite test_batturebot.py parks
# a MagicMock stub at sys.modules['macro_sentinel'] during collection, so a plain
# ``from macro_sentinel import ...`` would AttributeError on these real names.
from _real_modules import load_real

_ms = load_real("macro_sentinel")
_classify_region = _ms._classify_region
_haversine_km = _ms._haversine_km
_load_monitored_bases = _ms._load_monitored_bases
fetch_military_departure_surges = _ms.fetch_military_departure_surges
_MILITARY_PREFIXES = _ms._MILITARY_PREFIXES
_BASE_PROXIMITY_KM = _ms._BASE_PROXIMITY_KM


class TestClassifyRegion:
    def test_persian_gulf_al_udeid(self):
        assert _classify_region(25.12, 51.32) == "Persian Gulf"

    def test_persian_gulf_al_dhafra(self):
        assert _classify_region(24.25, 54.55) == "Persian Gulf"

    def test_persian_gulf_boundary_north(self):
        # 27.1 N is just outside the Persian Gulf box → Middle East
        assert _classify_region(27.1, 52.0) == "Middle East"

    def test_straits_of_hormuz_unchanged(self):
        assert _classify_region(26.5, 56.5) == "Strait of Hormuz"

    def test_conus_nc_fort_liberty(self):
        assert _classify_region(35.17, -79.01) == "CONUS East (NC)"

    def test_middle_east_unchanged(self):
        assert _classify_region(33.0, 44.0) == "Middle East"

    def test_other_unchanged(self):
        assert _classify_region(0.0, 0.0) == "Other"


class TestHaversine:
    def test_same_point(self):
        assert _haversine_km(0.0, 0.0, 0.0, 0.0) == 0.0

    def test_al_udeid_to_itself(self):
        assert _haversine_km(25.12, 51.32, 25.12, 51.32) == 0.0

    def test_known_distance(self):
        # ~50 km north of Al Udeid
        km = _haversine_km(25.12, 51.32, 25.57, 51.32)
        assert 48 < km < 52, f"Expected ~50 km, got {km:.1f}"

    def test_fort_liberty_to_raleigh(self):
        # Fort Liberty to Raleigh NC is ~65 km
        km = _haversine_km(35.17, -79.01, 35.77, -78.64)
        assert 60 < km < 80, f"Expected ~65 km, got {km:.1f}"


class TestLoadMonitoredBases:
    def test_loads_correct_count(self):
        bases = _load_monitored_bases()
        assert len(bases) == 13

    def test_fort_liberty_present(self):
        bases = _load_monitored_bases()
        ids = [b["id"] for b in bases]
        assert "pope_fort_liberty_us" in ids

    def test_al_udeid_present(self):
        bases = _load_monitored_bases()
        ids = [b["id"] for b in bases]
        assert "al_udeid_qa" in ids

    def test_all_have_adsb_monitoring(self):
        bases = _load_monitored_bases()
        for b in bases:
            assert b.get("adsb_monitoring"), f"{b['id']} missing adsb_monitoring"

    def test_all_have_baseline_fields(self):
        bases = _load_monitored_bases()
        for b in bases:
            mon = b["adsb_monitoring"]
            assert "baseline_daily_movements" in mon, f"{b['id']} missing baseline"
            assert "surge_threshold" in mon, f"{b['id']} missing surge_threshold"

    def test_fort_liberty_watch_for(self):
        bases = _load_monitored_bases()
        fl = next(b for b in bases if b["id"] == "pope_fort_liberty_us")
        assert "C-17" in fl["adsb_monitoring"]["watch_for"]

    def test_al_udeid_watch_for(self):
        bases = _load_monitored_bases()
        ud = next(b for b in bases if b["id"] == "al_udeid_qa")
        assert "KC-135" in ud["adsb_monitoring"]["watch_for"]


class TestSurgeDetectorStructure:
    def test_returns_list(self):
        # Don't hit live API; verify callable returns list type
        import unittest.mock as mock
        with mock.patch("requests.get") as m:
            m.return_value.status_code = 200
            m.return_value.json.return_value = {"ac": []}
            result = fetch_military_departure_surges()
        assert isinstance(result, list)

    def test_surge_fired_for_al_udeid(self):
        """Inject 40 REACH callsigns at Al Udeid (baseline 25, thresh 1.6 → 40 >= 40)"""
        import unittest.mock as mock
        aircraft = [
            {"flight": f"REACH{i:04d}", "lat": 25.12, "lon": 51.32, "alt_baro": 2000, "gs": 0}
            for i in range(40)
        ]
        with mock.patch("requests.get") as m, \
             mock.patch.object(_ms, "_load_cache", return_value=None), \
             mock.patch.object(_ms, "_save_cache"):
            m.return_value.status_code = 200
            m.return_value.json.return_value = {"ac": aircraft}
            result = fetch_military_departure_surges()
        udeid_events = [e for e in result if e["base_id"] == "al_udeid_qa"]
        assert len(udeid_events) == 1, f"Expected surge for Al Udeid, got {result}"
        assert udeid_events[0]["event_type"] == "GEO_EVACUATION_GULF"
        assert udeid_events[0]["current_count"] == 40

    def test_surge_fired_for_fort_liberty(self):
        """Inject 17 REACH callsigns at Fort Liberty (baseline 8, thresh 2.0 → need 16+)"""
        import unittest.mock as mock
        aircraft = [
            {"flight": f"RCH{i:04d}", "lat": 35.17, "lon": -79.01, "alt_baro": 3000, "gs": 250}
            for i in range(17)
        ]
        with mock.patch("requests.get") as m, \
             mock.patch.object(_ms, "_load_cache", return_value=None), \
             mock.patch.object(_ms, "_save_cache"):
            m.return_value.status_code = 200
            m.return_value.json.return_value = {"ac": aircraft}
            result = fetch_military_departure_surges()
        fl_events = [e for e in result if e["base_id"] == "pope_fort_liberty_us"]
        assert len(fl_events) == 1, f"Expected surge for Fort Liberty, got {result}"
        assert fl_events[0]["event_type"] == "GEO_STAGING_CONUS"

    def test_no_surge_below_threshold(self):
        """Only 5 REACH at Al Udeid (baseline 25) should not fire"""
        import unittest.mock as mock
        aircraft = [
            {"flight": f"REACH{i:04d}", "lat": 25.12, "lon": 51.32, "alt_baro": 2000, "gs": 0}
            for i in range(5)
        ]
        with mock.patch("requests.get") as m, \
             mock.patch.object(_ms, "_load_cache", return_value=None), \
             mock.patch.object(_ms, "_save_cache"):
            m.return_value.status_code = 200
            m.return_value.json.return_value = {"ac": aircraft}
            result = fetch_military_departure_surges()
        udeid_events = [e for e in result if e["base_id"] == "al_udeid_qa"]
        assert len(udeid_events) == 0

    def test_non_military_callsign_ignored(self):
        """Non-military callsigns near Al Udeid should not count"""
        import unittest.mock as mock
        aircraft = [
            {"flight": f"QR{i:03d}", "lat": 25.12, "lon": 51.32, "alt_baro": 35000, "gs": 500}
            for i in range(50)
        ]
        with mock.patch("requests.get") as m, \
             mock.patch.object(_ms, "_load_cache", return_value=None), \
             mock.patch.object(_ms, "_save_cache"):
            m.return_value.status_code = 200
            m.return_value.json.return_value = {"ac": aircraft}
            result = fetch_military_departure_surges()
        assert result == []

    def test_proximity_boundary(self):
        """Aircraft 200km away from Al Udeid should NOT count"""
        import unittest.mock as mock
        # ~200 km north of Al Udeid
        aircraft = [
            {"flight": f"REACH{i:04d}", "lat": 26.9, "lon": 51.32, "alt_baro": 30000, "gs": 500}
            for i in range(50)
        ]
        with mock.patch("requests.get") as m, \
             mock.patch.object(_ms, "_load_cache", return_value=None), \
             mock.patch.object(_ms, "_save_cache"):
            m.return_value.status_code = 200
            m.return_value.json.return_value = {"ac": aircraft}
            result = fetch_military_departure_surges()
        udeid_events = [e for e in result if e["base_id"] == "al_udeid_qa"]
        assert len(udeid_events) == 0

    def test_api_down_returns_empty(self):
        import unittest.mock as mock
        with mock.patch("requests.get", side_effect=Exception("timeout")), \
             mock.patch.object(_ms, "_load_cache", return_value=None):
            result = fetch_military_departure_surges()
        assert result == []
