"""
test_dashboard_signal_health.py — per-signal-source health derived from cache
mtimes in fetch_dashboard_data.build_signal_health.

Covers:
  - fresh cache -> ok; >2h cache -> stale; missing cache -> error
  - OANDA status derived from the live read-only fetch result (no cache file)
  - newest file across a glob wins
  - SignalHealth_* scalar vars emitted in the Rainmeter .inc block
"""

import os
import sys
import time

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DASH_DIR = os.path.join(_REPO_ROOT, "dashboard")
for _p in (_REPO_ROOT, _DASH_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import fetch_dashboard_data as fdd  # noqa: E402


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(fdd, "DATA_DIR", str(tmp_path))
    return tmp_path


def _touch(path, age_seconds=0.0):
    path.write_text("{}", encoding="utf-8")
    if age_seconds:
        t = time.time() - age_seconds
        os.utime(str(path), (t, t))


def test_status_from_age():
    assert fdd._status_from_age(None) == "error"
    assert fdd._status_from_age(0.0) == "ok"
    assert fdd._status_from_age(fdd.SIGNAL_HEALTH_STALE_SECONDS - 1) == "ok"
    assert fdd._status_from_age(fdd.SIGNAL_HEALTH_STALE_SECONDS + 1) == "stale"


def test_fresh_stale_and_missing(data_dir):
    _touch(data_dir / "adsb_cache.json", age_seconds=60)               # fresh
    _touch(data_dir / "ais_cache.json", age_seconds=7 * 3600)          # >6h (AIS threshold) -> stale
    # eia_cache.json intentionally absent -> error
    health = fdd.build_signal_health({"configured": False})
    assert health["ADSB"] == "ok"
    assert health["AIS"] == "stale"
    assert health["EIA"] == "error"
    # CrowdIntel is a paid, opt-in standby module: with no CROWDINTEL_API_KEY it
    # never writes a cache by design. That is "standby", not "error" — a missing
    # cache here means "not subscribed", not "fetch failed".
    assert health["CrowdIntel"] == "standby"
    assert "last_check" in health


def test_newest_file_in_glob_wins(data_dir):
    # Bluesky maps to several timeline files; the freshest one governs.
    _touch(data_dir / "bluesky_timeline_bbc_com.json", age_seconds=5 * 3600)
    _touch(data_dir / "bluesky_timeline_reuters_com.json", age_seconds=120)
    health = fdd.build_signal_health({"configured": False})
    assert health["Bluesky"] == "ok"


def test_oanda_status_variants():
    assert fdd._oanda_status({"configured": True, "account": {"equity": 1}, "error": None}) == "ok"
    assert fdd._oanda_status({"configured": True, "account": None, "error": "boom"}) == "error"
    assert fdd._oanda_status({"configured": True, "account": None, "error": None}) == "error"
    assert fdd._oanda_status({"configured": False}) == "error"
    assert fdd._oanda_status(None) == "error"


def test_crowdintel_status_standby_when_no_key(data_dir, monkeypatch):
    # No CROWDINTEL_API_KEY in the environment -> the fetcher self-gates to
    # standby, so health must report "standby" (not "error"), even though no
    # crowdintel_cache.json exists.
    monkeypatch.delenv("CROWDINTEL_API_KEY", raising=False)
    assert fdd._crowdintel_status() == "standby"


def test_crowdintel_status_when_active(data_dir, monkeypatch):
    # Once a key is configured the module is active and is graded on cache age,
    # exactly like the always-on sources.
    monkeypatch.setenv("CROWDINTEL_API_KEY", "test-key")
    # Active but no cache yet (e.g. first run before the first successful fetch).
    assert fdd._crowdintel_status() == "error"
    _touch(data_dir / "crowdintel_cache.json", age_seconds=60)         # fresh
    assert fdd._crowdintel_status() == "ok"
    _touch(data_dir / "crowdintel_cache.json", age_seconds=3 * 3600)   # >2h stale
    assert fdd._crowdintel_status() == "stale"


def test_rainmeter_vars_emit_signal_health(data_dir):
    _touch(data_dir / "adsb_cache.json", age_seconds=60)
    health = fdd.build_signal_health({"configured": True, "account": {"equity": 1}, "error": None})
    payload = {
        "account": {"equity": 1.0, "day_pnl": 0.0, "day_pnl_pct": 0.0,
                    "as_of": "2026-06-09", "source": "x", "pnl_source": "y"},
        "pos_error": False, "positions": [], "pos_count": 0,
        "bot": {"status": "RUNNING"}, "alerts": [], "ts": "2026-06-09 21:00:00",
        "oanda": {"configured": False}, "signal_health": health,
    }
    v = fdd._rainmeter_vars(payload)
    # All ten spec'd variables present.
    for src in ("ADSB", "Bluesky", "OANDA", "Reddit", "EIA", "AIS",
                "Polymarket", "Kpler", "CrowdIntel"):
        assert "SignalHealth_{}".format(src) in v
        assert v["SignalHealth_{}".format(src)] in ("ok", "stale", "error", "standby")
    assert v["SignalHealth_ADSB"] == "ok"
    assert v["SignalHealth_OANDA"] == "ok"
    assert v["SignalHealth_LastCheck"] == health["last_check"]
