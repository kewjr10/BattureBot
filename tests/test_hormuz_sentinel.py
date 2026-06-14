"""
tests/test_hormuz_sentinel.py
=============================
Tests for hormuz_sentinel.py — the straits.live Hormuz Strait signal source.

Covers:
  1. compute_hormuz_risk_score math against mocked HTTP responses
     (base, AIS-spike bonus, high-severity incident bonus + cap, deal deflator).
  2. Fail-safe: every public fetch returns a safe default (None / [] / score 0)
     on HTTP error, never raises.
  3. The 60s in-process cache: a second call within the window makes no new
     HTTP request.
  4. Snapshot / incident parsing against the real straits.live payload shape.
  5. has_material_change gate semantics.
  6. A live integration test (marked) hitting straits.live/status.

hormuz_sentinel is a brand-new standalone module — it is NOT one of the modules
test_batturebot.py stubs into sys.modules at collection time, so a plain import
is safe.
"""

import os
import sys
import time
from datetime import datetime, timedelta, timezone

import pytest

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)

import hormuz_sentinel as hs  # noqa: E402


# ---------------------------------------------------------------------------
# Fake HTTP plumbing
# ---------------------------------------------------------------------------
class _FakeResp:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def json(self):
        return self._payload


class _Router:
    """Routes requests.get(url) to a payload by URL substring and counts calls."""

    def __init__(self, payloads, status=200, raise_exc=None):
        self.payloads = payloads          # {substring: payload}
        self.status = status
        self.raise_exc = raise_exc
        self.calls = []                   # list of urls

    def __call__(self, url, *args, **kwargs):
        self.calls.append(url)
        if self.raise_exc is not None:
            raise self.raise_exc
        for needle, payload in self.payloads.items():
            if needle in url:
                return _FakeResp(payload, self.status)
        return _FakeResp({}, 404)

    def count(self, needle):
        return sum(1 for u in self.calls if needle in u)


def _recent_ts(hours_ago=1):
    return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()


# Real-shape payloads (trimmed) -------------------------------------------------
def _status_payload(crisis=50):
    return {
        "verdict": {"status": "closed", "short": "No"},
        "status": "restricted",
        "asOf": "2026-06-14T20:56:52.945Z",
        "hormuzIndex": {
            "crisisPressure": {"value": crisis, "band": "extreme"},
            "escalationProbability": {"value": 68, "band": "high"},
        },
        "transits": {"count": 2, "baseline": 94},
        "stranded": 450,
        "brent": 87.33,
        "wti": 84.88,
    }


def _ais_payload(count=8, baseline=11.1):
    return {"asOf": "2026-06-14T20:57:53.713Z", "count": count, "baseline7d": baseline}


def _events_payload(events):
    return {"schema": "...", "asOf": "2026-06-14T20:56:52.945Z", "count": len(events), "events": events}


def _markets_payload(june=0.64, dec=0.865):
    return {
        "schema": "...",
        "asOf": "2026-06-14T20:57:54.791Z",
        "markets": [
            {"id": "polymarket_957019", "venue": "polymarket",
             "question": "US-Iran nuclear deal by June 30?",
             "probability": june, "volumeUsd": 5_000_000.0},
            {"id": "polymarket_xxxx", "venue": "polymarket",
             "question": "US-Iran nuclear deal by December 31?",
             "probability": dec, "volumeUsd": 3_000_000.0},
            {"id": "polymarket_665374", "venue": "polymarket",
             "question": "Will the U.S. invade Iran before 2027?",
             "probability": 0.155, "volumeUsd": 37_000_000.0},
        ],
    }


@pytest.fixture(autouse=True)
def _clear_cache():
    hs._clear_cache()
    yield
    hs._clear_cache()


def _install_router(monkeypatch, **kwargs):
    router = _Router(**kwargs)
    monkeypatch.setattr(hs.requests, "get", router)
    return router


# ---------------------------------------------------------------------------
# 1. compute_hormuz_risk_score math
# ---------------------------------------------------------------------------
def test_compute_score_base_plus_spike_plus_one_incident(monkeypatch):
    """crisis 50 + AIS spike (+15) + one high-sev incident (+10), no deflate -> 75."""
    _install_router(monkeypatch, payloads={
        "/status": _status_payload(crisis=50),
        "/ais-gaps": _ais_payload(count=30, baseline=11.1),   # 30 > 2*11.1 -> spike
        "/events": _events_payload([
            {"severity": "high", "title": "tanker hit", "description": "x", "occurredAt": _recent_ts(2)},
            {"severity": "medium", "title": "noise", "description": "y", "occurredAt": _recent_ts(3)},
        ]),
        "/markets": _markets_payload(june=0.64),
    })
    out = hs.compute_hormuz_risk_score()
    assert out["score"] == pytest.approx(75.0)
    assert out["components"]["crisis_pressure"] == pytest.approx(50.0)
    assert out["components"]["high_severity_incidents"] == 1


def test_compute_score_deal_deflator(monkeypatch):
    """crisis 80, no spike, no high-sev incidents, deal_by_june_30 0.8 (>0.7) -> 60."""
    _install_router(monkeypatch, payloads={
        "/status": _status_payload(crisis=80),
        "/ais-gaps": _ais_payload(count=8, baseline=11.1),    # no spike
        "/events": _events_payload([]),
        "/markets": _markets_payload(june=0.8),
    })
    out = hs.compute_hormuz_risk_score()
    assert out["score"] == pytest.approx(60.0)
    assert out["components"]["deal_deflated"] is True


def test_compute_incident_bonus_capped(monkeypatch):
    """Three high-severity incidents -> bonus capped at +20 (not +30)."""
    _install_router(monkeypatch, payloads={
        "/status": _status_payload(crisis=40),
        "/ais-gaps": _ais_payload(count=8, baseline=11.1),    # no spike
        "/events": _events_payload([
            {"severity": "critical", "title": "a", "description": "", "occurredAt": _recent_ts(1)},
            {"severity": "high", "title": "b", "description": "", "occurredAt": _recent_ts(2)},
            {"severity": "high", "title": "c", "description": "", "occurredAt": _recent_ts(3)},
        ]),
        "/markets": _markets_payload(june=0.1),
    })
    out = hs.compute_hormuz_risk_score()
    assert out["components"]["incident_bonus"] == 20
    assert out["score"] == pytest.approx(60.0)   # 40 + 20


def test_compute_score_clamped_to_100(monkeypatch):
    _install_router(monkeypatch, payloads={
        "/status": _status_payload(crisis=94),
        "/ais-gaps": _ais_payload(count=30, baseline=11.1),   # spike +15
        "/events": _events_payload([
            {"severity": "high", "title": "a", "description": "", "occurredAt": _recent_ts(1)},
        ]),
        "/markets": _markets_payload(june=0.1),
    })
    out = hs.compute_hormuz_risk_score()
    assert out["score"] == 100.0   # 94 + 15 + 10 clamped


# ---------------------------------------------------------------------------
# 2. Fail-safe defaults on network error
# ---------------------------------------------------------------------------
def test_network_error_returns_safe_defaults(monkeypatch):
    _install_router(monkeypatch, raise_exc=ConnectionError("boom"), payloads={})

    assert hs.fetch_hormuz_snapshot() is None
    assert hs.fetch_ais_dark_count() is None
    assert hs.fetch_ship_incidents() == []
    assert hs.fetch_deal_odds() is None

    out = hs.compute_hormuz_risk_score()
    assert out["score"] == 0.0
    assert out["components"].get("available") is False


def test_http_500_returns_safe_defaults(monkeypatch):
    _install_router(monkeypatch, status=500, payloads={"/status": {}})
    assert hs.fetch_hormuz_snapshot() is None
    assert hs.fetch_ais_dark_count() is None


# ---------------------------------------------------------------------------
# 3. 60-second in-process cache
# ---------------------------------------------------------------------------
def test_cache_suppresses_second_request(monkeypatch):
    router = _install_router(monkeypatch, payloads={"/status": _status_payload()})
    hs.fetch_hormuz_snapshot()
    hs.fetch_hormuz_snapshot()
    assert router.count("/status") == 1, "second call within 60s must hit cache"


def test_cache_expires_after_ttl(monkeypatch):
    router = _install_router(monkeypatch, payloads={"/status": _status_payload()})
    hs.fetch_hormuz_snapshot()
    # Fast-forward time past the TTL by rewinding the cached timestamp.
    for key in list(hs._CACHE):
        ts, data = hs._CACHE[key]
        hs._CACHE[key] = (ts - hs._CACHE_TTL - 1, data)
    hs.fetch_hormuz_snapshot()
    assert router.count("/status") == 2


# ---------------------------------------------------------------------------
# 4. Parsing against the real payload shape
# ---------------------------------------------------------------------------
def test_snapshot_parsing(monkeypatch):
    _install_router(monkeypatch, payloads={"/status": _status_payload(crisis=94)})
    snap = hs.fetch_hormuz_snapshot()
    assert snap["crisis_pressure"] == pytest.approx(94.0)
    assert snap["escalation_forecast"] == pytest.approx(68.0)
    assert snap["brent_usd"] == pytest.approx(87.33)
    assert snap["transit_count"] == 2
    assert snap["transit_baseline"] == 94
    assert snap["stranded_vessels"] == 450
    assert snap["verdict"] == "CLOSED"
    assert snap["ts"] == "2026-06-14T20:56:52.945Z"


def test_ais_spike_flag(monkeypatch):
    _install_router(monkeypatch, payloads={"/ais-gaps": _ais_payload(count=30, baseline=11.1)})
    ais = hs.fetch_ais_dark_count()
    assert ais["dark_count"] == 30
    assert ais["dark_baseline"] == pytest.approx(11.1)
    assert ais["spike"] is True


def test_deal_odds_parsing(monkeypatch):
    _install_router(monkeypatch, payloads={"/markets": _markets_payload(june=0.64, dec=0.865)})
    odds = hs.fetch_deal_odds()
    assert odds["deal_by_june_30"] == pytest.approx(0.64)
    assert odds["deal_by_dec_31"] == pytest.approx(0.865)


def test_ship_incidents_window_filter(monkeypatch):
    _install_router(monkeypatch, payloads={"/events": _events_payload([
        {"severity": "high", "title": "recent", "description": "r", "occurredAt": _recent_ts(2)},
        {"severity": "high", "title": "old", "description": "o", "occurredAt": "2020-01-01T00:00:00Z"},
    ])})
    out = hs.fetch_ship_incidents(since_hours=24)
    titles = [e["title"] for e in out]
    assert "recent" in titles
    assert "old" not in titles
    assert out[0]["severity"] == "high"


# ---------------------------------------------------------------------------
# 5. has_material_change gate
# ---------------------------------------------------------------------------
def test_has_material_change_true(monkeypatch):
    _install_router(monkeypatch, payloads={"/since": {"material": True, "events": 48}})
    assert hs.has_material_change("2026-06-14T00:00:00Z") is True


def test_has_material_change_false(monkeypatch):
    _install_router(monkeypatch, payloads={"/since": {"material": False}})
    assert hs.has_material_change("2026-06-14T00:00:00Z") is False


def test_has_material_change_failopen_on_error(monkeypatch):
    """A broken /since must not silently freeze the signal — fail open (True)."""
    _install_router(monkeypatch, raise_exc=ConnectionError("boom"), payloads={})
    assert hs.has_material_change("2026-06-14T00:00:00Z") is True


def test_has_material_change_no_baseline(monkeypatch):
    """No last_ts -> assume material, make no request."""
    router = _install_router(monkeypatch, payloads={"/since": {"material": False}})
    assert hs.has_material_change("") is True
    assert router.count("/since") == 0


# ---------------------------------------------------------------------------
# 6. Live integration test
# ---------------------------------------------------------------------------
@pytest.mark.integration
def test_live_status_endpoint():
    try:
        snap = hs.fetch_hormuz_snapshot()
    except Exception as e:  # pragma: no cover - network dependent
        pytest.skip(f"straits.live unreachable: {e}")
    if snap is None:
        pytest.skip("straits.live/status returned no parseable data")
    assert snap["crisis_pressure"] >= 0
