"""
test_adsb_signatures_wiring.py — macro_sentinel.analyze_adsb_signatures and its
registration in the signal block.

Loads macro_sentinel from disk (sidestepping the test_batturebot stub) with the
same defensive config shim used by test_firms_strategic_xref.
"""

import importlib.util
import os
import sys
import types

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

_CONFIG_NAMES = {
    "FINNHUB_API_KEY": "", "REDDIT_CLIENT_ID": "", "REDDIT_CLIENT_SECRET": "",
    "REDDIT_USER_AGENT": "BattureBot-test", "REDDIT_SUBREDDITS": [],
    "MACRO_RISK_HALT": 80, "MACRO_RISK_CLOSE": 95,
    "AIS_API_KEY": "", "ADSB_API_KEY": "", "ACLED_EMAIL": "", "ACLED_PASSWORD": "",
    "EIA_API_KEY": "", "FRED_API_KEY": "", "CLOUDFLARE_API_TOKEN": "",
    "UNUSUAL_WHALES_API_KEY": "",
}


def _ensure_config():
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
    spec = importlib.util.spec_from_file_location("macro_sentinel_real_adsb", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ms = _load_real_macro_sentinel()

# NOT-YET-IMPLEMENTED: macro_sentinel.analyze_adsb_signatures (ADS-B support-
# signature / strike-package / EMCON analysis) was specified but never landed in
# source — `git log -S analyze_adsb_signatures -- macro_sentinel.py` returns
# nothing, and the live module exposes only fetch_military_departure_surges()
# (covered by test_adsb_departure_surge.py). These tests describe a feature whose
# source implementation is pending; implementing it touches strategy/scoring and
# needs coordinator sign-off, so the tests are skipped (not failed) until it ships.
pytestmark = pytest.mark.skip(
    reason="analyze_adsb_signatures not implemented in macro_sentinel.py "
           "(spec'd, never committed; needs coordinator-gated source work)"
)


def _ac(lat, lon, **kw):
    base = {"lat": lat, "lon": lon, "callsign": "", "type": "", "desc": "", "reg": ""}
    base.update(kw)
    return base


def test_air_campaign_event_over_middle_east():
    # Tanker + AWACS in the Gulf -> air_campaign (support score 2 -> MacroEvent 7.0)
    aircraft = [
        _ac(29.0, 50.0, type="K35R", callsign="QID11"),
        _ac(29.2, 50.2, type="E3TF", callsign="DRAGNET01"),
    ]
    events = ms.analyze_adsb_signatures(aircraft)
    sig = [e for e in events if e.source.startswith("ADS-B/")]
    assert sig, "expected a support-signature event"
    e = sig[0]
    assert "Middle East" in e.source
    assert e.score == 7.0  # 5.0 base + 2 support score
    assert "DEFENSE" in e.sectors
    assert e.raw_data["support_score"] == 2
    assert "air_campaign_active" in e.raw_data["matched_rules"]


def test_full_strike_package_scores_higher():
    aircraft = [
        _ac(29.0, 50.0, type="K35R"),
        _ac(29.1, 50.1, desc="EA-18G Growler"),
        _ac(29.2, 50.2, type="E3TF"),
    ]
    events = ms.analyze_adsb_signatures(aircraft)
    e = [x for x in events if x.source.startswith("ADS-B/")][0]
    assert e.score == 9.0  # 5.0 + 4
    assert e.raw_data["support_score"] == 4
    assert "full_strike_package" in e.raw_data["matched_rules"]


def test_no_event_when_no_pattern():
    # lone tanker, no combo
    events = ms.analyze_adsb_signatures([_ac(29.0, 50.0, type="K35R")])
    assert [e for e in events if e.source.startswith("ADS-B/")] == []


def test_emcon_suppressed_when_feed_thin():
    # Only 1 aircraft globally -> feed considered degraded, no EMCON spam.
    events = ms.analyze_adsb_signatures([_ac(29.0, 50.0, type="K35R")])
    assert [e for e in events if "EMCON" in e.source] == []


def test_emcon_flagged_when_feed_alive_but_theater_dark():
    # >=8 aircraft globally (feed alive) clustered in Taiwan; Middle East dark.
    aircraft = [_ac(24.0, 120.0, type="P8") for _ in range(9)]
    events = ms.analyze_adsb_signatures(aircraft)
    emcon = [e for e in events if "EMCON" in e.source and "Middle East" in e.source]
    assert emcon, "expected EMCON flag for the dark Middle East theater"
    assert emcon[0].raw_data["observed_mil_count"] == 0


def test_raw_data_json_serializable():
    import json
    aircraft = [_ac(29.0, 50.0, type="K35R"), _ac(29.2, 50.2, type="E3TF")]
    for e in ms.analyze_adsb_signatures(aircraft):
        json.dumps(e.raw_data)


def test_empty_input_no_events():
    assert ms.analyze_adsb_signatures([]) == []


def test_signal_block_registers_adsb_signatures():
    import inspect
    src = inspect.getsource(ms.get_signal_block)
    assert "adsb_signatures" in src
    assert "_run_adsb_signatures" in src
    # it must feed the aggregated event stream that drives risk scoring
    assert '"adsb_signatures"' in src
