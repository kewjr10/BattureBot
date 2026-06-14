"""
tests/test_macro_sentinel_news_sentiment.py — pins the financial-news-sentiment
fixes in macro_sentinel.fetch_news_sentiment.

Root cause being fixed:
  - _FINANCIAL_KW was defined but never added to _ALL_TRACKED, so financial
    keywords never triggered high-velocity topic tracking.
  - "gold"/"silver"/"precious metals"/"safe haven" were missing from _COMMODITY_KW,
    so a gold note (e.g. GLD's decline) scored zero commodity relevance.
  - _RSS_SOURCES carried only geopolitical/defense outlets — no financial feeds —
    so financial stories rarely appeared at all (and the dead feeds.reuters.com
    domain must not be used).
"""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

# Load real macro_sentinel from disk — test_batturebot.py parks a MagicMock stub
# at sys.modules['macro_sentinel'] during collection, which would otherwise be
# returned by a plain ``import macro_sentinel``.
from _real_modules import load_real  # noqa: E402

ms = load_real("macro_sentinel")  # noqa: E402


def test_financial_keywords_are_tracked():
    # Every financial keyword must be in the high-velocity tracking set.
    assert ms._FINANCIAL_KW.issubset(ms._ALL_TRACKED)


def test_precious_metals_in_commodity_kw():
    for kw in ("gold", "silver", "precious metals", "safe haven"):
        assert kw in ms._COMMODITY_KW, f"missing commodity keyword: {kw}"


def test_gold_headline_scores_commodity_relevance():
    # A gold headline must now register commodity relevance > 0 via _COMMODITY_KW.
    lower = "why safe-haven gold is falling despite the war in iran".lower()
    hits = sum(1 for k in ms._COMMODITY_KW if k in lower)
    assert hits > 0


def test_financial_rss_sources_present():
    names = {name for name, _url in ms._RSS_SOURCES}
    # At least the core working financial outlets must be wired in.
    assert "MarketWatch" in names
    assert "Yahoo Finance" in names
    assert any("CNBC" in n for n in names)


def test_no_dead_reuters_feed_url():
    # feeds.reuters.com was discontinued — it must not appear as a source.
    for _name, url in ms._RSS_SOURCES:
        assert "feeds.reuters.com" not in url
