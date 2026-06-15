"""
Regression test: bluesky_sentinel must surface a dark source.

Bug (kaizen cycle 3): on a total outage with a cold/missing cache,
fetch_bluesky_geosignals returned an empty list silently — indistinguishable
downstream from "no geopolitical signals". The CLAUDE.md standing rule requires
a stale source to write SIGNAL_SOURCE_STALE within one scan cycle. The fix
writes that alert and logs an error when the cache is also empty.
"""
import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from data_sources import bluesky_sentinel as bs  # noqa: E402


def test_dark_source_writes_stale_alert(tmp_path, monkeypatch):
    alerts = tmp_path / "alerts.log"
    monkeypatch.setattr(bs, "_ALERTS_LOG", str(alerts))
    monkeypatch.setattr(bs, "_load_fresh_cache", lambda: None)
    monkeypatch.setattr(bs, "_load_stale_cache", lambda: [])  # cold cache
    monkeypatch.setattr(bs, "_search", lambda *a, **k: [])     # total outage

    result = bs.fetch_bluesky_geosignals()

    assert result == []
    assert alerts.exists(), "a dark source must write an alert"
    body = alerts.read_text(encoding="utf-8")
    assert "SIGNAL_SOURCE_STALE" in body
    assert "bluesky" in body.lower()


def test_stale_cache_fallback_does_not_alert(tmp_path, monkeypatch):
    # When a stale cache exists, we serve it and do NOT raise a dark-source alert.
    alerts = tmp_path / "alerts.log"
    monkeypatch.setattr(bs, "_ALERTS_LOG", str(alerts))
    monkeypatch.setattr(bs, "_load_fresh_cache", lambda: None)
    monkeypatch.setattr(bs, "_load_stale_cache", lambda: [{"uri": "x", "credibility": 0.6}])
    monkeypatch.setattr(bs, "_search", lambda *a, **k: [])

    result = bs.fetch_bluesky_geosignals()

    assert result and result[0]["uri"] == "x"
    assert not alerts.exists(), "serving stale cache should not write a stale alert"
