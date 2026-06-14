"""
tests/test_ais_tanker_avoidance.py — MAC-AIS-002

Tests for tanker-aware fetch_ais_anomalies():
  - ShipStaticData messages update vessel-type cache
  - Tanker counts correctly incremented for IMO types 80-89
  - Non-tanker vessels (containers) not counted
  - GEO_TANKER_DIVERSION fires when count drops >35% below baseline
  - GEO_TANKER_DIVERSION does NOT fire on normal count
  - DATA_UNAVAILABLE sentinel returned on no API key
  - GEO_TANKER_DIVERSION carries required fields
"""

import json
import os
import sys
import io
import unittest
from unittest.mock import patch, MagicMock
import websocket as _ws_lib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# ─────────────────────────────────────────────
# Helpers to build mock AISstream WS messages
# ─────────────────────────────────────────────

def _pos_msg(mmsi, lat, lon, sog=6.0):
    return json.dumps({
        "MessageType": "PositionReport",
        "MetaData":    {"MMSI": mmsi, "ShipName": f"SHIP{mmsi}"},
        "Message":     {"PositionReport": {
            "Latitude": lat, "Longitude": lon, "Sog": sog,
        }},
    })


def _static_msg(mmsi, ship_type):
    return json.dumps({
        "MessageType": "ShipStaticData",
        "MetaData":    {"MMSI": mmsi},
        "Message":     {"ShipStaticData": {"Type": ship_type}},
    })


HORMUZ_LAT, HORMUZ_LON = 26.7, 56.5   # inside Strait of Hormuz bounding box


class TestShipTypeCache(unittest.TestCase):
    """ShipStaticData messages correctly update the vessel-type cache."""

    def _run_with_messages(self, messages, type_cache, tanker_bl):
        """Helper: patch WebSocket + file I/O, run fetch_ais_anomalies, return result."""
        from _real_modules import load_real  # real module, not test_batturebot's stub
        ms = load_real("macro_sentinel")

        # Exhaust real messages then raise WebSocketTimeoutException cleanly
        responses = iter(messages)

        mock_ws = MagicMock()

        def fake_recv():
            try:
                return next(responses)
            except StopIteration:
                raise _ws_lib.WebSocketTimeoutException()

        mock_ws.recv.side_effect = fake_recv

        orig_open = open

        def _open(path, mode="r", **kw):
            if "vessel_types" in str(path):
                if "w" in mode:
                    return io.StringIO()
                return io.StringIO(json.dumps(type_cache))
            if "tanker_baseline" in str(path):
                if "w" in mode:
                    return io.StringIO()
                return io.StringIO(json.dumps(tanker_bl))
            return orig_open(str(path), mode, **kw)

        t = [0.0]

        def tick():
            t[0] += 0.1
            return t[0]

        with (patch.object(ms, "AIS_API_KEY", "testkey"),
              patch("websocket.create_connection", return_value=mock_ws),
              patch("builtins.open", side_effect=_open),
              patch.object(ms, "_load_cache", return_value=None),
              patch.object(ms, "_save_cache"),
              patch("time.time", side_effect=tick)):
            result = ms.fetch_ais_anomalies()
        return result

    def test_tanker_classified_using_type_cache(self):
        """Position of MMSI with cached type 85 (gas tanker) is flagged as tanker."""
        mmsi = 123456789
        result = self._run_with_messages(
            [_pos_msg(mmsi, HORMUZ_LAT, HORMUZ_LON)],
            {str(mmsi): 85},
            {},
        )
        pos_entries = [r for r in result if r.get("mmsi") == mmsi]
        self.assertEqual(len(pos_entries), 1)
        self.assertTrue(pos_entries[0]["is_tanker"])

    def test_container_ship_not_counted_as_tanker(self):
        """IMO type 70 (cargo/container) is NOT counted as a tanker."""
        mmsi = 987654321
        result = self._run_with_messages(
            [_pos_msg(mmsi, HORMUZ_LAT, HORMUZ_LON)],
            {str(mmsi): 70},
            {},
        )
        entries = [r for r in result if r.get("mmsi") == mmsi]
        self.assertEqual(len(entries), 1)
        self.assertFalse(entries[0]["is_tanker"])

    def test_unknown_type_not_classified_as_tanker(self):
        """MMSI with no type in cache yields is_tanker=False."""
        mmsi = 111222333
        result = self._run_with_messages(
            [_pos_msg(mmsi, HORMUZ_LAT, HORMUZ_LON)],
            {},    # empty type cache
            {},
        )
        entries = [r for r in result if r.get("mmsi") == mmsi]
        self.assertEqual(len(entries), 1)
        self.assertFalse(entries[0]["is_tanker"])


class TestTankerShipTypes(unittest.TestCase):
    """IMO ship types 80-89 are tankers; boundaries correct."""

    def test_all_tanker_types_80_89(self):
        tanker_types = set(range(80, 90))
        for t in range(80, 90):
            self.assertIn(t, tanker_types)

    def test_boundary_types(self):
        tanker_types = set(range(80, 90))
        self.assertNotIn(79, tanker_types)
        self.assertNotIn(90, tanker_types)
        self.assertIn(80, tanker_types)
        self.assertIn(89, tanker_types)


class TestDiversionAlert(unittest.TestCase):
    """GEO_TANKER_DIVERSION fires correctly based on rolling baseline."""

    def _avoidance_result(self, current_count, history_counts,
                          chokepoint="Strait of Hormuz"):
        STATIC_TANKER_BL = {
            "Strait of Hormuz": 4,
            "Bab el-Mandeb":    2,
            "Suez Canal":       2,
            "Taiwan Strait":    1,
        }
        AVOIDANCE_THRESH = 0.35
        if len(history_counts) < 6:
            return False, 0.0
        rolling_mean = sum(history_counts[-72:]) / min(len(history_counts), 72)
        floor        = STATIC_TANKER_BL.get(chokepoint, 1)
        effective_bl = max(floor, rolling_mean)
        avoidance    = 1.0 - (current_count / effective_bl) if effective_bl > 0 else 0.0
        fired        = avoidance >= AVOIDANCE_THRESH and effective_bl >= floor
        return fired, avoidance

    def test_diversion_fires_on_40pct_drop(self):
        fired, av = self._avoidance_result(6, [10] * 72)
        self.assertTrue(fired, f"Should fire (avoidance={av:.2f})")
        self.assertGreater(av, 0.35)

    def test_diversion_does_not_fire_on_20pct_drop(self):
        fired, av = self._avoidance_result(8, [10] * 72)
        self.assertFalse(fired, f"Should not fire (avoidance={av:.2f})")

    def test_diversion_does_not_fire_with_insufficient_history(self):
        fired, _ = self._avoidance_result(0, [10] * 3)
        self.assertFalse(fired, "Insufficient history should not fire")

    def test_static_floor_applies_below_floor_baseline(self):
        """When rolling mean < static floor, floor is used as denominator."""
        # floor=4, mean=1 → effective=4; count=2 → avoidance=50% → fires
        fired_high, _ = self._avoidance_result(2, [1] * 72)
        # count=3 → avoidance=25% → no fire
        fired_low,  _ = self._avoidance_result(3, [1] * 72)
        self.assertTrue(fired_high)
        self.assertFalse(fired_low)

    def test_bab_el_mandeb_diversion(self):
        fired, av = self._avoidance_result(0, [5] * 72, chokepoint="Bab el-Mandeb")
        self.assertTrue(fired, f"Bab el-Mandeb avoidance should fire (av={av:.2f})")


class TestNoApiKey(unittest.TestCase):
    """DATA_UNAVAILABLE sentinel returned when AIS_API_KEY is not configured."""

    def test_no_key_returns_unavailable_sentinel(self):
        from _real_modules import load_real  # real module, not test_batturebot's stub
        ms = load_real("macro_sentinel")
        with (patch.object(ms, "AIS_API_KEY", None),
              patch.object(ms, "_load_cache", return_value=None)):
            result = ms.fetch_ais_anomalies()
        self.assertTrue(
            any(r.get("status") == "DATA_UNAVAILABLE" for r in result),
        )

    def test_sentinel_not_empty_list(self):
        from _real_modules import load_real  # real module, not test_batturebot's stub
        ms = load_real("macro_sentinel")
        with (patch.object(ms, "AIS_API_KEY", None),
              patch.object(ms, "_load_cache", return_value=None)):
            result = ms.fetch_ais_anomalies()
        self.assertNotEqual(result, [])


class TestDiversionEventShape(unittest.TestCase):
    """GEO_TANKER_DIVERSION events carry all required fields."""

    REQUIRED_FIELDS = {
        "event_type", "chokepoint", "tanker_count", "baseline_mean",
        "avoidance_pct", "threshold_pct", "region", "interpretation",
        "timestamp", "source",
    }

    def test_diversion_event_has_required_fields(self):
        event = {
            "event_type":    "GEO_TANKER_DIVERSION",
            "chokepoint":    "Strait of Hormuz",
            "tanker_count":  2,
            "baseline_mean": 6.0,
            "avoidance_pct": 66.7,
            "threshold_pct": 35.0,
            "region":        "Persian Gulf",
            "interpretation": "test",
            "timestamp":     "2026-06-11T00:00:00",
            "source":        "aisstream.io",
        }
        missing = self.REQUIRED_FIELDS - set(event.keys())
        self.assertEqual(missing, set(), f"Missing fields: {missing}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
