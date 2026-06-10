"""
tests/test_macro_research_fetcher.py — Unit tests for the macro research
note ingestion pipeline (data_sources/macro_research_fetcher.py).

Covers:
  - RSS feed parsing (LPL / FRED RSS 2.0 structure)
  - Relevance scoring: gold/war note scores high + maps to GLD;
    irrelevant note scores below cache threshold; direct ticker token and
    company-name alias detection; theme→watchlist-ticker association.
  - Recency filtering (LOOKBACK_DAYS; unknown date → include)
  - load_relevance_universe pulls watchlist + always-tracked macro proxies
  - fetch_macro_research end-to-end with mocked HTTP: caches only
    >= RELEVANCE_THRESHOLD, returns required keys, never raises.
  - Cache TTL: fresh hit (no network) / stale miss (refetch)
  - High-relevance NEW article appends to human_action_required.md;
    low-relevance does not; second run dedupes by URL.
  - signal_health is updated ("macro_research", "ok") on success.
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

import data_sources.macro_research_fetcher as mrf  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures — minimal RSS 2.0 listing (LPL/FRED shape)
# ---------------------------------------------------------------------------

def _rss(*items) -> str:
    """Build a minimal RSS 2.0 feed. Each item is (title, link, desc, pubDate)."""
    blocks = []
    for title, link, desc, pub in items:
        blocks.append(
            "<item>"
            f"<title>{title}</title>"
            f"<link>{link}</link>"
            f"<description><![CDATA[{desc}]]></description>"
            f"<pubDate>{pub}</pubDate>"
            "</item>"
        )
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<rss version="2.0"><channel><title>Test Feed</title>'
        + "".join(blocks)
        + "</channel></rss>"
    )


_GOLD_NOTE = (
    "Why Safe-Haven Gold Is Falling Despite The War In Iran",
    "https://www.lpl.com/research/blog/why-safe-haven-gold-is-falling.html",
    "LPL Research explains why gold has dropped 14% this month even as the "
    "war in Iran escalates, citing a stronger dollar and rising real yields.",
    "Tue, 6 May 2026 12:00:00 +0000",
)
_OIL_NOTE = (
    "Oil Market Underestimates Frictions Beyond a Deal",
    "https://www.lpl.com/research/blog/oil-market-underestimates-frictions.html",
    "Crude markets and the near-term path for oil supplies.",
    "Thu, 4 Jun 2026 18:40:00 +0000",
)
_IRRELEVANT_NOTE = (
    "Tracking the Shift from Mortgage Refinancings to HELOCs",
    "https://www.stlouisfed.org/on-the-economy/2026/jun/heloc-shift",
    "HELOC use has surged as homeowners seek liquidity alternatives.",
    "Tue, 2 Jun 2026 04:30:00 -0500",
)


# ---------------------------------------------------------------------------
# 1. Feed parsing
# ---------------------------------------------------------------------------

def test_parse_feed_extracts_items():
    xml = _rss(_GOLD_NOTE, _OIL_NOTE)
    items = mrf._parse_feed(xml, "lpl")
    assert len(items) == 2
    first = items[0]
    assert first["title"] == "Why Safe-Haven Gold Is Falling Despite The War In Iran"
    assert first["url"].startswith("https://www.lpl.com/research/blog/")
    assert "gold" in first["summary"].lower()
    assert first["source"] == "lpl"
    assert first["date"] == "2026-05-06"


def test_parse_feed_bad_xml_returns_empty():
    assert mrf._parse_feed("not xml at all <<<", "lpl") == []
    assert mrf._parse_feed("", "lpl") == []


# ---------------------------------------------------------------------------
# 2. Relevance scoring
# ---------------------------------------------------------------------------

_UNIVERSE = {"GLD", "SPY", "JPM", "BAC", "XOVR", "USO", "XOM", "RTX", "NOC", "FSLR"}


def test_score_gold_war_note_is_high_and_maps_to_gld():
    r = mrf.score_relevance(_GOLD_NOTE[0], _GOLD_NOTE[2], _UNIVERSE)
    assert r["relevance_score"] >= mrf.ALERT_THRESHOLD
    assert "GLD" in r["tickers_mentioned"]
    assert "gold" in r["themes_matched"]


def test_score_irrelevant_note_below_cache_threshold():
    r = mrf.score_relevance(_IRRELEVANT_NOTE[0], _IRRELEVANT_NOTE[2], _UNIVERSE)
    assert r["relevance_score"] < mrf.RELEVANCE_THRESHOLD


def test_score_oil_note_cached_but_not_alerted():
    r = mrf.score_relevance(_OIL_NOTE[0], _OIL_NOTE[2], _UNIVERSE)
    assert r["relevance_score"] >= mrf.RELEVANCE_THRESHOLD
    assert r["relevance_score"] < mrf.ALERT_THRESHOLD
    assert "USO" in r["tickers_mentioned"] or "XOM" in r["tickers_mentioned"]


def test_score_direct_ticker_token_detected():
    r = mrf.score_relevance("XOM beats earnings", "Exxon results strong", _UNIVERSE)
    assert "XOM" in r["tickers_mentioned"]


def test_score_company_name_alias_detected():
    r = mrf.score_relevance(
        "Banks under pressure",
        "JPMorgan and Bank of America face margin compression from rate cuts.",
        _UNIVERSE,
    )
    assert "JPM" in r["tickers_mentioned"]
    assert "BAC" in r["tickers_mentioned"]


def test_score_two_letter_word_not_false_ticker():
    # Tickers shorter than 3 chars must not match common words; ensure no crash
    # and that a plain-English sentence with no themes scores zero.
    r = mrf.score_relevance("A quiet day in markets", "Nothing much happened.", _UNIVERSE)
    assert r["relevance_score"] == 0.0
    assert r["tickers_mentioned"] == []


# ---------------------------------------------------------------------------
# 3. Recency filter
# ---------------------------------------------------------------------------

def test_is_within_days_recent_old_unknown():
    from datetime import datetime, timezone, timedelta
    recent = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%Y-%m-%d")
    old = (datetime.now(timezone.utc) - timedelta(days=120)).strftime("%Y-%m-%d")
    assert mrf._is_within_days(recent, 30) is True
    assert mrf._is_within_days(old, 30) is False
    assert mrf._is_within_days("", 30) is True  # unknown → include


# ---------------------------------------------------------------------------
# 4. Relevance universe
# ---------------------------------------------------------------------------

def test_load_relevance_universe_includes_watchlist_and_macro_proxies():
    uni = mrf.load_relevance_universe()
    assert "SPY" in uni      # from watchlist.json symbols
    assert "JPM" in uni
    assert "GLD" in uni      # always-tracked macro proxy even if not in watchlist


# ---------------------------------------------------------------------------
# 5. fetch_macro_research — end to end (mocked HTTP)
# ---------------------------------------------------------------------------

def _patch_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(mrf, "_CACHE_PATH", str(tmp_path / "macro_research_cache.json"))
    monkeypatch.setattr(mrf, "_ALERT_PATH", str(tmp_path / "human_action_required.md"))
    # isolate signal_health writes
    monkeypatch.setattr(mrf, "_update_health", lambda *a, **k: None)


def test_fetch_filters_by_relevance_and_returns_required_keys(tmp_path, monkeypatch):
    _patch_paths(tmp_path, monkeypatch)
    xml = _rss(_GOLD_NOTE, _OIL_NOTE, _IRRELEVANT_NOTE)
    monkeypatch.setattr(mrf, "LOOKBACK_DAYS", 400)  # keep May/Jun dates in window
    with patch.object(mrf, "_http_get", return_value=xml):
        entries = mrf.fetch_macro_research(force_refresh=True, universe=_UNIVERSE)

    urls = {e["url"] for e in entries}
    assert _GOLD_NOTE[1] in urls
    assert _OIL_NOTE[1] in urls
    assert _IRRELEVANT_NOTE[1] not in urls  # below RELEVANCE_THRESHOLD, dropped

    for e in entries:
        for key in ("ts", "source", "title", "url", "summary",
                    "relevance_score", "tickers_mentioned"):
            assert key in e, f"missing key {key}"


def test_fetch_returns_empty_on_http_failure(tmp_path, monkeypatch):
    _patch_paths(tmp_path, monkeypatch)
    with patch.object(mrf, "_http_get", return_value=None):
        entries = mrf.fetch_macro_research(force_refresh=True, universe=_UNIVERSE)
    assert entries == []


def test_fetch_never_raises_on_unexpected_error(tmp_path, monkeypatch):
    _patch_paths(tmp_path, monkeypatch)
    with patch.object(mrf, "_http_get", side_effect=RuntimeError("boom")):
        entries = mrf.fetch_macro_research(force_refresh=True, universe=_UNIVERSE)
    assert entries == []


# ---------------------------------------------------------------------------
# 6. Cache TTL
# ---------------------------------------------------------------------------

def test_cache_fresh_hit_no_network(tmp_path, monkeypatch):
    _patch_paths(tmp_path, monkeypatch)
    monkeypatch.setattr(mrf, "LOOKBACK_DAYS", 400)
    xml = _rss(_GOLD_NOTE)
    with patch.object(mrf, "_http_get", return_value=xml) as m:
        mrf.fetch_macro_research(force_refresh=True, universe=_UNIVERSE)
        assert m.call_count >= 1

    with patch.object(mrf, "_http_get",
                      side_effect=AssertionError("should not refetch within TTL")):
        out = mrf.fetch_macro_research(force_refresh=False, universe=_UNIVERSE)
    assert isinstance(out, list)
    assert any(e["url"] == _GOLD_NOTE[1] for e in out)


def test_cache_stale_refetches(tmp_path, monkeypatch):
    _patch_paths(tmp_path, monkeypatch)
    monkeypatch.setattr(mrf, "LOOKBACK_DAYS", 400)
    xml = _rss(_GOLD_NOTE)
    with patch.object(mrf, "_http_get", return_value=xml):
        mrf.fetch_macro_research(force_refresh=True, universe=_UNIVERSE)

    cache_path = tmp_path / "macro_research_cache.json"
    backdated = time.time() - (mrf.CACHE_TTL + 60)
    os.utime(str(cache_path), (backdated, backdated))

    with patch.object(mrf, "_http_get", return_value=xml) as m:
        mrf.fetch_macro_research(force_refresh=False, universe=_UNIVERSE)
        assert m.call_count >= 1  # stale → refetched


# ---------------------------------------------------------------------------
# 7. Alerting to human_action_required.md
# ---------------------------------------------------------------------------

def test_high_relevance_new_article_appends_alert(tmp_path, monkeypatch):
    _patch_paths(tmp_path, monkeypatch)
    monkeypatch.setattr(mrf, "LOOKBACK_DAYS", 400)
    alert_path = tmp_path / "human_action_required.md"
    alert_path.write_text("# Human Action Required\n\n## Open items\n", encoding="utf-8")

    xml = _rss(_GOLD_NOTE)  # scores >= ALERT_THRESHOLD, mentions GLD
    with patch.object(mrf, "_http_get", return_value=xml):
        mrf.fetch_macro_research(force_refresh=True, universe=_UNIVERSE)

    text = alert_path.read_text(encoding="utf-8")
    assert "MACRO RESEARCH" in text.upper()
    assert _GOLD_NOTE[1] in text
    assert "GLD" in text


def test_low_relevance_article_does_not_alert(tmp_path, monkeypatch):
    _patch_paths(tmp_path, monkeypatch)
    monkeypatch.setattr(mrf, "LOOKBACK_DAYS", 400)
    alert_path = tmp_path / "human_action_required.md"
    alert_path.write_text("# Human Action Required\n\n## Open items\n", encoding="utf-8")

    xml = _rss(_OIL_NOTE)  # cached but below ALERT_THRESHOLD
    with patch.object(mrf, "_http_get", return_value=xml):
        mrf.fetch_macro_research(force_refresh=True, universe=_UNIVERSE)

    text = alert_path.read_text(encoding="utf-8")
    assert _OIL_NOTE[1] not in text


def test_alert_dedupes_on_second_fetch(tmp_path, monkeypatch):
    _patch_paths(tmp_path, monkeypatch)
    monkeypatch.setattr(mrf, "LOOKBACK_DAYS", 400)
    alert_path = tmp_path / "human_action_required.md"
    alert_path.write_text("# Human Action Required\n\n## Open items\n", encoding="utf-8")

    xml = _rss(_GOLD_NOTE)
    with patch.object(mrf, "_http_get", return_value=xml):
        mrf.fetch_macro_research(force_refresh=True, universe=_UNIVERSE)
        mrf.fetch_macro_research(force_refresh=True, universe=_UNIVERSE)

    text = alert_path.read_text(encoding="utf-8")
    assert text.count(_GOLD_NOTE[1]) == 1  # not duplicated


# ---------------------------------------------------------------------------
# 8. _http_get decodes UTF-8 even when the feed omits a charset header
# ---------------------------------------------------------------------------

def test_http_get_decodes_utf8_without_charset_header(monkeypatch):
    # LPL's feed serves application/xml with NO charset; requests' chardet guess
    # mangles the em-dash. We must decode as the XML-declared utf-8 instead.
    em_title = "Weekly Market Performance — May 15, 2026"
    body = (
        '<?xml version="1.0" encoding="utf-8"?>'
        f"<rss><channel><item><title>{em_title}</title></item></channel></rss>"
    ).encode("utf-8")

    class _FakeResp:
        status_code = 200
        headers = {"content-type": "application/xml"}  # no charset
        content = body
        encoding = None

        @property
        def text(self):  # deliberately wrong, to prove we don't rely on it
            return self.content.decode("ISO-8859-1")

    monkeypatch.setattr(mrf.requests, "get", lambda *a, **k: _FakeResp())
    out = mrf._http_get("http://example/feed")
    assert "—" in out  # real em-dash, not U+FFFD
    assert "�" not in out


# ---------------------------------------------------------------------------
# 9. signal_health integration
# ---------------------------------------------------------------------------

def test_fetch_updates_signal_health_ok(tmp_path, monkeypatch):
    monkeypatch.setattr(mrf, "_CACHE_PATH", str(tmp_path / "cache.json"))
    monkeypatch.setattr(mrf, "_ALERT_PATH", str(tmp_path / "har.md"))
    monkeypatch.setattr(mrf, "LOOKBACK_DAYS", 400)
    calls = []
    monkeypatch.setattr(mrf, "_update_health", lambda status, err=None: calls.append((status, err)))

    xml = _rss(_GOLD_NOTE)
    with patch.object(mrf, "_http_get", return_value=xml):
        mrf.fetch_macro_research(force_refresh=True, universe=_UNIVERSE)

    assert ("ok", None) in calls
