"""
test_news_rss.py — RSS feed aggregator tests.

Covers:
  - fetch_feed returns [] on bad URL without raising
  - fetch_feed parses RSS 2.0 items with title/summary/pub_date/url/source
  - scan_for_keywords time-window filtering (inside vs outside)
  - scan_for_keywords case-insensitive keyword matching
  - check_ceasefire_mentions returns well-formed dict when all feeds fail
  - cache TTL: fresh cache hit, stale cache miss + refetch
"""

import json
import os
import sys
import time
from unittest.mock import patch

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import news_rss  # noqa: E402


# A minimal valid RSS 2.0 document with two items: one fresh, one stale.
def _rss_payload(now_ts: float) -> bytes:
    from email.utils import format_datetime
    from datetime import datetime, timezone

    fresh_dt = datetime.fromtimestamp(now_ts - 600, tz=timezone.utc)  # 10 min ago
    stale_dt = datetime.fromtimestamp(now_ts - 7 * 3600, tz=timezone.utc)  # 7h ago
    body = f"""<?xml version="1.0"?>
<rss version="2.0">
  <channel>
    <title>Test Feed</title>
    <item>
      <title>Ceasefire agreement reached between parties</title>
      <description>A formal ceasefire was announced.</description>
      <link>https://example.com/fresh</link>
      <pubDate>{format_datetime(fresh_dt)}</pubDate>
    </item>
    <item>
      <title>Old news about a peace deal from last week</title>
      <description>Filler.</description>
      <link>https://example.com/stale</link>
      <pubDate>{format_datetime(stale_dt)}</pubDate>
    </item>
    <item>
      <title>Unrelated weather story</title>
      <description>Sunny tomorrow.</description>
      <link>https://example.com/weather</link>
      <pubDate>{format_datetime(fresh_dt)}</pubDate>
    </item>
  </channel>
</rss>"""
    return body.encode("utf-8")


@pytest.fixture
def isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(news_rss, "_CACHE_DIR", str(tmp_path))
    yield tmp_path


# ---------------------------------------------------------------------------
# 1. fetch_feed handles bad URLs by returning [] (no exception)
# ---------------------------------------------------------------------------
def test_fetch_feed_bad_url_returns_empty(isolated_cache):
    with patch.object(news_rss, "_http_get", return_value=None):
        out = news_rss.fetch_feed(
            url="http://does-not-resolve.invalid/rss",
            source_name="BadSource",
            ttl_seconds=60,
        )
    assert out == []


# ---------------------------------------------------------------------------
# 2. fetch_feed parses RSS 2.0 into canonical dicts
# ---------------------------------------------------------------------------
def test_fetch_feed_parses_rss(isolated_cache):
    now = time.time()
    with patch.object(news_rss, "_http_get", return_value=_rss_payload(now)):
        items = news_rss.fetch_feed(
            url="http://example.com/rss",
            source_name="TestSource",
            ttl_seconds=60,
        )
    assert len(items) == 3
    first = items[0]
    assert "ceasefire" in first["title"].lower()
    assert first["source"] == "TestSource"
    assert first["url"].startswith("https://example.com/")
    assert first["pub_ts"] is not None


# ---------------------------------------------------------------------------
# 3. scan_for_keywords filters by time window correctly
# ---------------------------------------------------------------------------
def test_scan_for_keywords_time_window(isolated_cache):
    now = time.time()
    items = [
        {
            "title": "Ceasefire reached",
            "summary": "",
            "pub_ts": now - 60,  # 1 min ago — inside 6h window
            "url": "u1",
            "source": "S1",
            "pub_date": "now",
        },
        {
            "title": "Ceasefire from last month",
            "summary": "",
            "pub_ts": now - 30 * 86400,  # 30 days ago — outside
            "url": "u2",
            "source": "S1",
            "pub_date": "old",
        },
        {
            "title": "Weather report",
            "summary": "",
            "pub_ts": now - 60,
            "url": "u3",
            "source": "S1",
            "pub_date": "now",
        },
        {
            "title": "Undated ceasefire post",
            "summary": "",
            "pub_ts": None,  # missing timestamp -> excluded
            "url": "u4",
            "source": "S1",
            "pub_date": "",
        },
    ]
    matches = news_rss.scan_for_keywords(items, ["ceasefire"], window_hours=6)
    assert len(matches) == 1
    assert matches[0]["url"] == "u1"
    assert matches[0]["matched_keywords"] == ["ceasefire"]


def test_scan_for_keywords_case_insensitive(isolated_cache):
    now = time.time()
    items = [{
        "title": "CEASEFIRE ANNOUNCED",
        "summary": "",
        "pub_ts": now - 60,
        "url": "u1", "source": "S1", "pub_date": "now",
    }]
    matches = news_rss.scan_for_keywords(items, ["Ceasefire"], window_hours=6)
    assert len(matches) == 1


# ---------------------------------------------------------------------------
# 4. check_ceasefire_mentions returns well-formed dict even when all feeds fail
# ---------------------------------------------------------------------------
def test_check_ceasefire_all_fail(isolated_cache):
    with patch.object(news_rss, "_http_get", return_value=None):
        result = news_rss.check_ceasefire_mentions(window_hours=6)
    assert "total_count" in result
    assert "sources_confirming" in result
    assert "fetched_at" in result
    assert result["total_count"] == 0
    assert result["sources_confirming"] == []
    for source in news_rss.RSS_SOURCES:
        assert source["name"] in result
        assert result[source["name"]] == []


# ---------------------------------------------------------------------------
# 5. Cache TTL — fresh cache hit, stale forces refetch
# ---------------------------------------------------------------------------
def test_cache_ttl_fresh_hit(isolated_cache):
    now = time.time()
    with patch.object(news_rss, "_http_get", return_value=_rss_payload(now)) as mock_http:
        first = news_rss.fetch_feed("http://example.com/rss", "CacheSrc", ttl_seconds=3600)
        assert mock_http.call_count == 1
    # Second call within TTL — must NOT touch the network.
    with patch.object(news_rss, "_http_get",
                      side_effect=AssertionError("should not refetch within TTL")):
        second = news_rss.fetch_feed("http://example.com/rss", "CacheSrc", ttl_seconds=3600)
    assert second == first
    assert len(second) == len(first)


def test_cache_ttl_expired_refetches(isolated_cache):
    now = time.time()
    with patch.object(news_rss, "_http_get", return_value=_rss_payload(now)):
        news_rss.fetch_feed("http://example.com/rss", "CacheSrc2", ttl_seconds=60)

    # Backdate the cache file mtime past the TTL.
    cache_path = news_rss._cache_path("CacheSrc2")
    backdated = time.time() - 7200
    os.utime(cache_path, (backdated, backdated))

    # New TTL = 60s, mtime is 2h old -> stale -> refetch
    with patch.object(news_rss, "_http_get", return_value=_rss_payload(now)) as mock_http:
        news_rss.fetch_feed("http://example.com/rss", "CacheSrc2", ttl_seconds=60)
        assert mock_http.call_count == 1


# ---------------------------------------------------------------------------
# 6. Financial-news surfacing (macro/financial keywords on the same wires)
# ---------------------------------------------------------------------------
def _financial_rss_payload(now_ts: float) -> bytes:
    from email.utils import format_datetime
    from datetime import datetime, timezone

    fresh = datetime.fromtimestamp(now_ts - 600, tz=timezone.utc)
    body = f"""<?xml version="1.0"?>
<rss version="2.0"><channel><title>Wire</title>
  <item><title>Gold falls as dollar strengthens on rate outlook</title>
    <description>Safe-haven demand fades.</description>
    <link>https://example.com/gold</link>
    <pubDate>{format_datetime(fresh)}</pubDate></item>
  <item><title>Local festival draws record crowd</title>
    <description>Sunny weekend.</description>
    <link>https://example.com/festival</link>
    <pubDate>{format_datetime(fresh)}</pubDate></item>
</channel></rss>"""
    return body.encode("utf-8")


def test_financial_keywords_defined():
    assert news_rss.FINANCIAL_KEYWORDS, "FINANCIAL_KEYWORDS must be non-empty"
    joined = " ".join(news_rss.FINANCIAL_KEYWORDS).lower()
    for kw in ("gold", "inflation", "dollar"):
        assert kw in joined


def test_check_financial_mentions_surfaces_financial_story(isolated_cache):
    now = time.time()
    with patch.object(news_rss, "_http_get", return_value=_financial_rss_payload(now)):
        result = news_rss.check_financial_mentions(window_hours=6)
    assert result["total_count"] >= 1
    # The gold/dollar story is surfaced; the festival story is not. Inspect only
    # the per-source match lists (skip the meta keys total_count/…/fetched_at).
    _meta = {"total_count", "sources_confirming", "fetched_at"}
    titles = [m["title"] for key, matches in result.items()
              if key not in _meta for m in matches]
    assert any("Gold" in t for t in titles)
    assert not any("festival" in t.lower() for t in titles)


def test_check_financial_mentions_does_not_use_ceasefire_keywords():
    # Financial surfacing must be independent of the ceasefire keyword set so it
    # cannot corrupt the ceasefire confirmation score.
    assert news_rss.FINANCIAL_KEYWORDS != news_rss.CEASEFIRE_KEYWORDS


def test_reuters_source_not_dead_feed():
    # feeds.reuters.com was discontinued and no longer resolves.
    for source in news_rss.RSS_SOURCES:
        assert "feeds.reuters.com" not in source["url"]
        assert "feeds.reuters.com" not in source.get("fallback_url", "")
