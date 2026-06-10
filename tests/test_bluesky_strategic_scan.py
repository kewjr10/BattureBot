"""
test_bluesky_strategic_scan.py — bluesky_reader.scan_strategic_locations and its
default wiring to strategic_targets.get_all_search_terms(tier_filter="critical").

search_posts is monkeypatched so no network is touched.
"""

import os
import sys
import time

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import bluesky_reader as br
from data_sources import strategic_targets as st


def _post(text, uri, age_hours=1.0, handle="someone.bsky.social"):
    return {
        "text": text,
        "author_handle": handle,
        "created_at": "x",
        "created_ts": time.time() - age_hours * 3600,
        "uri": uri,
        "likes": 1,
        "reposts": 0,
    }


def test_default_queries_pull_critical_terms(monkeypatch):
    captured = []

    def fake_search(query, limit=25, ttl_seconds=1800):
        captured.append(query)
        return []

    monkeypatch.setattr(br, "search_posts", fake_search)
    # ensure the real critical-term DB is loaded
    st.load_locations(force_reload=True)

    out = br.scan_strategic_locations(max_terms_per_location=2)
    # locations scanned == number of critical locations
    crit = st.get_all_search_terms(tier_filter="critical")
    assert out["locations_scanned"] == len(crit)
    # the queries used were real critical search terms (e.g. Al Udeid's)
    assert any("Udeid" in q for q in captured)
    # capped at 2 terms per location
    assert all(len(v["terms"]) <= 2 for k, v in out.items()
               if isinstance(v, dict) and "terms" in v)


def test_posts_tagged_to_location(monkeypatch):
    def fake_search(query, limit=25, ttl_seconds=1800):
        if "Fordow" in query:
            return [_post("Explosion reported at Fordow", "at://post/1")]
        return []

    monkeypatch.setattr(br, "search_posts", fake_search)
    queries = {"fordow_ir": ["Fordow", "Fordo"]}
    out = br.scan_strategic_locations(queries=queries)
    assert out["fordow_ir"]["match_count"] == 1
    post = out["fordow_ir"]["posts"][0]
    assert post["location_id"] == "fordow_ir"
    assert post["matched_term"] == "Fordow"
    assert out["total_count"] == 1
    assert out["locations_with_activity"] == ["fordow_ir"]


def test_explicit_queries_bypass_strategic_db(monkeypatch):
    # If queries are given, get_all_search_terms must NOT be consulted.
    def boom(*a, **k):
        raise AssertionError("strategic DB should not be loaded for explicit queries")

    monkeypatch.setattr(st, "get_all_search_terms", boom)
    monkeypatch.setattr(br, "search_posts", lambda q, **k: [])
    out = br.scan_strategic_locations(queries={"x": ["term"]})
    assert out["locations_scanned"] == 1


def test_window_filtering_excludes_old_posts(monkeypatch):
    def fake_search(query, limit=25, ttl_seconds=1800):
        return [
            _post("fresh", "at://post/new", age_hours=2.0),
            _post("stale", "at://post/old", age_hours=72.0),
        ]

    monkeypatch.setattr(br, "search_posts", fake_search)
    out = br.scan_strategic_locations(queries={"loc": ["term"]}, window_hours=24)
    assert out["loc"]["match_count"] == 1
    assert out["loc"]["posts"][0]["uri"] == "at://post/new"


def test_dedup_same_post_across_terms(monkeypatch):
    # The same URI returned for two terms of one location counts once.
    def fake_search(query, limit=25, ttl_seconds=1800):
        return [_post("Hormuz tanker seized", "at://post/dup")]

    monkeypatch.setattr(br, "search_posts", fake_search)
    out = br.scan_strategic_locations(
        queries={"hormuz_strait": ["Strait of Hormuz", "Hormuz"]})
    assert out["hormuz_strait"]["match_count"] == 1


def test_graceful_when_strategic_db_unavailable(monkeypatch):
    # The lazy `from ... import get_all_search_terms` resolves this patched
    # attribute at call time; making it raise exercises the except path.
    def boom(*a, **k):
        raise ImportError("no strategic_targets")

    monkeypatch.setattr(st, "get_all_search_terms", boom)
    monkeypatch.setattr(br, "search_posts", lambda q, **k: [])
    out = br.scan_strategic_locations()  # must not raise
    assert out["total_count"] == 0
    assert out["locations_scanned"] == 0
    assert out["locations_with_activity"] == []


def test_empty_queries_returns_safe_envelope(monkeypatch):
    monkeypatch.setattr(br, "search_posts", lambda q, **k: [])
    out = br.scan_strategic_locations(queries={})
    assert out["total_count"] == 0
    assert out["locations_scanned"] == 0
    assert "fetched_at" in out
