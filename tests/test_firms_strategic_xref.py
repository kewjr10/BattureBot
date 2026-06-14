"""
test_firms_strategic_xref.py — wiring of the strategic-location cross-reference
into FIRMSMonitor (macro_sentinel.py).

Loads macro_sentinel from disk under a private name to sidestep the MagicMock
stub that test_batturebot.py installs at sys.modules['macro_sentinel'].
"""

import importlib.util
import os
import sys

import pandas as pd
import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

# Names macro_sentinel imports from `config` at module load. In the full suite,
# test_batturebot.py replaces sys.modules['config'] with a thin stub that lacks
# these, so a fresh disk-load of macro_sentinel would fail at collection. We
# enrich whatever config object is present (real or stub) with benign defaults
# for any missing names — never overwriting real values.
_CONFIG_NAMES = {
    "FINNHUB_API_KEY": "", "REDDIT_CLIENT_ID": "", "REDDIT_CLIENT_SECRET": "",
    "REDDIT_USER_AGENT": "BattureBot-test", "REDDIT_SUBREDDITS": [],
    "MACRO_RISK_HALT": 80, "MACRO_RISK_CLOSE": 95,
    "AIS_API_KEY": "", "ADSB_API_KEY": "", "ACLED_EMAIL": "", "ACLED_PASSWORD": "",
    "EIA_API_KEY": "", "FRED_API_KEY": "", "CLOUDFLARE_API_TOKEN": "",
    "UNUSUAL_WHALES_API_KEY": "",
}


def _ensure_config():
    import types
    cfg = sys.modules.get("config")
    if cfg is None:
        cfg = types.ModuleType("config")
        sys.modules["config"] = cfg
    for name, default in _CONFIG_NAMES.items():
        if not hasattr(cfg, name):
            setattr(cfg, name, default)
    if "notifier" not in sys.modules:
        from unittest.mock import MagicMock
        notif = types.ModuleType("notifier")
        notif.SlackAlerter = MagicMock()
        sys.modules["notifier"] = notif


def _load_real_macro_sentinel():
    _ensure_config()
    path = os.path.join(_REPO_ROOT, "macro_sentinel.py")
    spec = importlib.util.spec_from_file_location("macro_sentinel_real_xref", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


macro_sentinel = _load_real_macro_sentinel()
FIRMSMonitor = macro_sentinel.FIRMSMonitor

# NOT-YET-IMPLEMENTED: the strategic-location cross-reference
# (FIRMSMonitor._strategic_events — hot-pixel-on-target tiering for Fordow,
# Al Udeid, Camp Casey, etc.) was specified but never landed in source —
# `git log -S _strategic_events -- macro_sentinel.py` returns nothing, and the
# live FIRMSMonitor exposes only detect_anomalies() (region fire-spike).
# Implementing the xref scorer is a strategy/scoring change requiring coordinator
# sign-off, so these tests are skipped (not failed) until the source ships.
pytestmark = pytest.mark.skip(
    reason="FIRMSMonitor._strategic_events not implemented in macro_sentinel.py "
           "(spec'd, never committed; strategic xref scoring needs coordinator sign-off)"
)


def _df(rows):
    df = pd.DataFrame(rows)
    df["acq_date"] = pd.to_datetime(df["acq_date"])
    return df


def test_strategic_event_emitted_for_hit_on_target():
    # A hot pixel sitting on Fordow (critical tier) with FRP > 100 -> critical.
    df = _df([{
        "latitude": 34.88, "longitude": 50.99, "frp": 180.0,
        "acq_date": "2026-06-09", "acq_time": "0930", "brightness": 340.0,
    }])
    events = FIRMSMonitor._strategic_events(df)
    assert len(events) == 1
    e = events[0]
    assert e.source == "NASA FIRMS/Fordow Fuel Enrichment Plant"
    assert e.score == 9.0
    assert "FRP 180 MW" in e.description
    assert "OIL" in e.sectors and "DEFENSE" in e.sectors
    assert e.raw_data["signal_severity"] == "critical"
    assert e.raw_data["location_id"] == "fordow_ir"


def test_dedupe_one_event_per_location():
    # Three adjacent pixels over Al Udeid -> a single event (strongest wins).
    df = _df([
        {"latitude": 25.12, "longitude": 51.32, "frp": 40.0,
         "acq_date": "2026-06-09", "acq_time": "0900", "brightness": 320.0},
        {"latitude": 25.121, "longitude": 51.321, "frp": 250.0,
         "acq_date": "2026-06-09", "acq_time": "0901", "brightness": 360.0},
        {"latitude": 25.119, "longitude": 51.319, "frp": 90.0,
         "acq_date": "2026-06-09", "acq_time": "0902", "brightness": 330.0},
    ])
    events = FIRMSMonitor._strategic_events(df)
    udeid = [e for e in events if e.raw_data.get("location_id") == "al_udeid_qa"]
    assert len(udeid) == 1
    # strongest hit (highest FRP) retained
    assert udeid[0].raw_data["frp"] == 250.0
    assert udeid[0].raw_data["signal_severity"] == "critical"


def test_no_event_when_nothing_near_target():
    df = _df([{
        "latitude": 0.0, "longitude": -150.0, "frp": 300.0,
        "acq_date": "2026-06-09", "acq_time": "0000", "brightness": 350.0,
    }])
    assert FIRMSMonitor._strategic_events(df) == []


def test_empty_df_returns_empty():
    df = _df([{"latitude": 0.0, "longitude": -150.0, "frp": 1.0,
               "acq_date": "2026-06-09", "acq_time": "0", "brightness": 1.0}]).iloc[0:0]
    assert FIRMSMonitor._strategic_events(df) == []


def test_raw_data_is_json_serializable():
    # _run_firms caches raw_data via json — must round-trip cleanly.
    import json
    df = _df([{
        "latitude": 26.23, "longitude": 50.60, "frp": 75.0,
        "acq_date": "2026-06-09", "acq_time": "1200", "brightness": 325.0,
    }])
    events = FIRMSMonitor._strategic_events(df)
    assert events
    json.dumps(events[0].raw_data)  # must not raise


def test_medium_tier_low_frp_scores_five():
    # Camp Casey is medium tier; low FRP -> medium severity -> score 5.0.
    df = _df([{
        "latitude": 37.92, "longitude": 127.06, "frp": 12.0,
        "acq_date": "2026-06-09", "acq_time": "1200", "brightness": 310.0,
    }])
    events = FIRMSMonitor._strategic_events(df)
    casey = [e for e in events if e.raw_data.get("location_id") == "casey_kr"]
    assert casey and casey[0].score == 5.0
