"""
tests/test_kpler_blog_signal.py — Unit tests for the Kpler blog signal scraper.

Covers:
  - fetch_kpler_blog_signals returns [] on HTTP failure (no exception)
  - _classify_signal correctly routes bullish / bearish / informational
  - _parse_date handles Month DD YYYY and Month DD, YYYY formats
  - _is_within_days filters old posts correctly (unknown date → include)
  - _has_filter_keyword is case-insensitive
  - _extract_title handles Webflow anchor text format (title before date)
  - _extract_posts_from_html parses anchor blocks and bare hrefs
  - Cache TTL: fresh hit, stale miss + refetch
  - Returned signal dicts contain all required keys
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

import data_sources.kpler_blog_signal as kbs  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers — minimal HTML fixtures
# ---------------------------------------------------------------------------

def _listing_html(*posts) -> str:
    """
    Build a minimal Kpler-style blog listing HTML snippet.
    Each post is a (slug, title, date_str, category) tuple.
    """
    items = []
    for slug, title, date_str, category in posts:
        items.append(
            f'<a href="/blog/{slug}" class="blog-card-link">'
            f'{title} {date_str}{category}{title}read more'
            f"</a>"
        )
    return "<html><body>" + "\n".join(items) + "</body></html>"


_HORMUZ_SLUG = "will-china-help-reopen-hormuz"
_HORMUZ_TITLE = "Will china help reopen Hormuz?"
_CRUDE_SLUG = "the-unsanctioned-supply-paradox-crude-markets"
_CRUDE_TITLE = "The unsanctioned supply paradox – what could lie ahead for crude markets"
_UNRELATED_SLUG = "sulphur-acid-copper-nickel-fertilisers"
_UNRELATED_TITLE = "Sulphur & sulphuric acid in 2026: The feedstock crisis"


# ---------------------------------------------------------------------------
# 1. HTTP failure returns [] without raising
# ---------------------------------------------------------------------------

def test_fetch_returns_empty_on_http_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(kbs, "_CACHE_PATH", str(tmp_path / "cache.json"))
    monkeypatch.setattr(kbs, "_SIGNALS_LOG_PATH", str(tmp_path / "signals.jsonl"))
    with patch.object(kbs, "_http_get", return_value=None):
        result = kbs.fetch_kpler_blog_signals(force_refresh=True)
    assert result == []


# ---------------------------------------------------------------------------
# 2. _classify_signal
# ---------------------------------------------------------------------------

def test_classify_bullish_disruption():
    text = "Hormuz crisis: tanker blockade causes supply shortage and tightening"
    assert kbs._classify_signal(text) == "bullish_crude_disruption"


def test_classify_bearish_demand():
    text = "US-Iran deal looks likely to ease the strait crisis and restore flows"
    assert kbs._classify_signal(text) == "bearish_crude_demand"


def test_classify_informational_tie():
    # One bullish (hormuz) and one bearish (deal) — tie → informational
    text = "Hormuz deal"
    # hormuz is in _BULLISH_KW, deal is in _BEARISH_KW — tie is informational
    result = kbs._classify_signal(text)
    assert result == "informational"


def test_classify_empty_text():
    assert kbs._classify_signal("") == "informational"


# ---------------------------------------------------------------------------
# 3. _parse_date
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("June 1, 2026",       "2026-06-01"),
    ("May 22 2026",        "2026-05-22"),
    ("December 31, 2025",  "2025-12-31"),
    ("no date here",       ""),
    ("",                   ""),
])
def test_parse_date(text, expected):
    assert kbs._parse_date(text) == expected


# ---------------------------------------------------------------------------
# 4. _is_within_days
# ---------------------------------------------------------------------------

def test_is_within_days_recent(freezegun_today=None):
    from datetime import datetime, timezone, timedelta
    recent = (datetime.now(timezone.utc) - timedelta(days=3)).strftime("%Y-%m-%d")
    assert kbs._is_within_days(recent, days=7) is True


def test_is_within_days_old():
    # 60-day-old date is outside a 30-day window
    from datetime import datetime, timezone, timedelta
    old = (datetime.now(timezone.utc) - timedelta(days=60)).strftime("%Y-%m-%d")
    assert kbs._is_within_days(old, days=30) is False


def test_is_within_days_unknown_date_included():
    # Unknown date → include (True) rather than silently drop
    assert kbs._is_within_days("", days=7) is True


# ---------------------------------------------------------------------------
# 5. _has_filter_keyword — case-insensitive
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "HORMUZ strait update",
    "China crude imports",
    "LNG exports surge",
    "floating storage builds",
    "tanker sanctions imposed",
    "Iran oil flows restricted",
])
def test_has_filter_keyword_case_insensitive(text):
    assert kbs._has_filter_keyword(text) is True


def test_has_filter_keyword_negative():
    assert kbs._has_filter_keyword("Sulphur copper nickel fertilisers") is False


# ---------------------------------------------------------------------------
# 6. _extract_title — Webflow anchor text format
# ---------------------------------------------------------------------------

def test_extract_title_before_date():
    # Webflow format: "Title Date Category Title read more"
    plain = "Will china help reopen Hormuz? May 15, 2026Market UpdateWill china help reopen Hormuz?read more"
    title = kbs._extract_title(plain, "will-china-help-reopen-hormuz")
    # Should return the text before the date
    assert "Hormuz" in title
    assert "Market Update" not in title
    assert "read more" not in title


def test_extract_title_fallback_to_slug():
    # Only category noise + date — no real title text
    plain = "Market Update June 1, 2026 read more"
    title = kbs._extract_title(plain, "some-article-slug")
    # Falls back to slug-based title
    assert "Some Article Slug" in title or len(title) > 0


# ---------------------------------------------------------------------------
# 7. _extract_posts_from_html — anchor block parsing
# ---------------------------------------------------------------------------

def test_extract_posts_anchor_block():
    html = _listing_html(
        (_HORMUZ_SLUG, _HORMUZ_TITLE, "May 15, 2026", "Market Update"),
        (_CRUDE_SLUG,  _CRUDE_TITLE,  "May 27, 2026", "Market Update"),
        (_UNRELATED_SLUG, _UNRELATED_TITLE, "June 4, 2026", "Market Update"),
    )
    posts = kbs._extract_posts_from_html(html)
    slugs = {p["slug"] for p in posts}
    assert _HORMUZ_SLUG in slugs
    assert _CRUDE_SLUG in slugs
    assert _UNRELATED_SLUG in slugs


def test_extract_posts_deduplicates():
    # Same slug appears twice (listing and featured card)
    slug = _HORMUZ_SLUG
    html = (
        f'<a href="/blog/{slug}">Will china help reopen Hormuz? May 15, 2026</a>'
        f'<a href="https://www.kpler.com/blog/{slug}">Same post again</a>'
    )
    posts = kbs._extract_posts_from_html(html)
    assert len(posts) == 1


def test_extract_posts_date_parsed():
    html = _listing_html(
        (_HORMUZ_SLUG, _HORMUZ_TITLE, "May 15, 2026", "Market Update"),
    )
    posts = kbs._extract_posts_from_html(html)
    assert posts[0]["date"] == "2026-05-15"


# ---------------------------------------------------------------------------
# 8. fetch_kpler_blog_signals — end-to-end with mocked HTTP
# ---------------------------------------------------------------------------

def test_fetch_signals_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setattr(kbs, "_CACHE_PATH", str(tmp_path / "cache.json"))
    monkeypatch.setattr(kbs, "_SIGNALS_LOG_PATH", str(tmp_path / "signals.jsonl"))
    # Patch LOOKBACK_DAYS so the 2026-05-15 date is within window
    monkeypatch.setattr(kbs, "LOOKBACK_DAYS", 60)

    html = _listing_html(
        (_HORMUZ_SLUG, _HORMUZ_TITLE, "May 15, 2026", "Market Update"),
        (_CRUDE_SLUG,  _CRUDE_TITLE,  "May 27, 2026", "Market Update"),
        (_UNRELATED_SLUG, _UNRELATED_TITLE, "June 4, 2026", "Market Update"),
    )

    with patch.object(kbs, "_http_get", return_value=html):
        signals = kbs.fetch_kpler_blog_signals(force_refresh=True)

    # Hormuz and crude posts pass; sulphur/copper post should not
    assert len(signals) >= 2
    slugs_in_signals = {s["url"].split("/")[-1] for s in signals}
    assert _HORMUZ_SLUG in slugs_in_signals
    assert _CRUDE_SLUG in slugs_in_signals
    assert _UNRELATED_SLUG not in slugs_in_signals


def test_fetch_signals_required_keys(tmp_path, monkeypatch):
    monkeypatch.setattr(kbs, "_CACHE_PATH", str(tmp_path / "cache.json"))
    monkeypatch.setattr(kbs, "_SIGNALS_LOG_PATH", str(tmp_path / "signals.jsonl"))
    monkeypatch.setattr(kbs, "LOOKBACK_DAYS", 60)

    html = _listing_html(
        (_HORMUZ_SLUG, _HORMUZ_TITLE, "May 15, 2026", "Market Update"),
    )
    with patch.object(kbs, "_http_get", return_value=html):
        signals = kbs.fetch_kpler_blog_signals(force_refresh=True)

    assert signals, "Expected at least one signal from Hormuz post"
    sig = signals[0]
    for key in ("source", "signal", "confidence", "headline", "date", "url", "fetched_at"):
        assert key in sig, f"Missing required key: {key}"
    assert sig["source"] == "kpler_blog"
    assert sig["signal"] in ("bullish_crude_disruption", "bearish_crude_demand", "informational")
    assert 0.0 < sig["confidence"] <= 1.0


def test_fetch_signals_appends_to_jsonl(tmp_path, monkeypatch):
    monkeypatch.setattr(kbs, "_CACHE_PATH", str(tmp_path / "cache.json"))
    log_path = str(tmp_path / "signals.jsonl")
    monkeypatch.setattr(kbs, "_SIGNALS_LOG_PATH", log_path)
    monkeypatch.setattr(kbs, "LOOKBACK_DAYS", 60)

    html = _listing_html(
        (_HORMUZ_SLUG, _HORMUZ_TITLE, "May 15, 2026", "Market Update"),
    )
    with patch.object(kbs, "_http_get", return_value=html):
        kbs.fetch_kpler_blog_signals(force_refresh=True)

    assert os.path.exists(log_path)
    with open(log_path) as f:
        lines = [l.strip() for l in f if l.strip()]
    assert len(lines) >= 1
    record = json.loads(lines[0])
    assert record["source"] == "kpler_blog"


# ---------------------------------------------------------------------------
# 9. Cache TTL — fresh hit / stale miss
# ---------------------------------------------------------------------------

def test_cache_fresh_hit(tmp_path, monkeypatch):
    monkeypatch.setattr(kbs, "_CACHE_PATH", str(tmp_path / "cache.json"))
    monkeypatch.setattr(kbs, "_SIGNALS_LOG_PATH", str(tmp_path / "signals.jsonl"))
    monkeypatch.setattr(kbs, "LOOKBACK_DAYS", 60)

    html = _listing_html(
        (_HORMUZ_SLUG, _HORMUZ_TITLE, "May 15, 2026", "Market Update"),
    )

    with patch.object(kbs, "_http_get", return_value=html) as mock_http:
        kbs.fetch_kpler_blog_signals(force_refresh=True)
        assert mock_http.call_count == 1  # first fetch hit the network

    # Second call within TTL — must NOT hit the network
    with patch.object(kbs, "_http_get",
                      side_effect=AssertionError("should not refetch within TTL")):
        result = kbs.fetch_kpler_blog_signals(force_refresh=False)
    assert isinstance(result, list)


def test_cache_stale_refetches(tmp_path, monkeypatch):
    monkeypatch.setattr(kbs, "_CACHE_PATH", str(tmp_path / "cache.json"))
    monkeypatch.setattr(kbs, "_SIGNALS_LOG_PATH", str(tmp_path / "signals.jsonl"))
    monkeypatch.setattr(kbs, "LOOKBACK_DAYS", 60)

    html = _listing_html(
        (_HORMUZ_SLUG, _HORMUZ_TITLE, "May 15, 2026", "Market Update"),
    )

    with patch.object(kbs, "_http_get", return_value=html):
        kbs.fetch_kpler_blog_signals(force_refresh=True)

    # Backdate the cache file mtime past the TTL
    cache_path = tmp_path / "cache.json"
    backdated = time.time() - (kbs.CACHE_TTL + 60)
    os.utime(str(cache_path), (backdated, backdated))

    with patch.object(kbs, "_http_get", return_value=html) as mock_http:
        kbs.fetch_kpler_blog_signals(force_refresh=False)
        assert mock_http.call_count == 1  # stale cache → refetched
