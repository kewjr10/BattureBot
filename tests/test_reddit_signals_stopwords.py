"""
Tests for reddit_signals.trend_scan signal-quality fixes (kaizen cycle 3):

1. Bare-ticker matches that are common English / finance stop-words (ALL, IT,
   ON, DD, CEO...) must NOT be counted as ticker mentions, even when the word
   collides with a real watchlist ticker. The explicit $-cashtag form is exempt.
2. Stickied/pinned posts at the top of /new must not trip the chronological
   early-break and abort the scan of recent posts behind them.
"""
import os
import sys
import time

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import reddit_signals as rs  # noqa: E402


def _isolate(monkeypatch, posts):
    """Force a single-sub fresh scan returning `posts`."""
    monkeypatch.setattr(rs, "SUBREDDITS", ["stocks"])
    monkeypatch.setattr(rs, "TURNAROUND_SUBREDDITS", [])
    monkeypatch.setattr(rs, "_load_cache", lambda *a, **k: None)
    monkeypatch.setattr(rs, "_save_cache", lambda *a, **k: None)
    monkeypatch.setattr(rs, "_load_trusted_authors", lambda: set())
    monkeypatch.setattr(rs, "_fetch_new", lambda sub, limit=100: list(posts))


def test_stopword_bare_ticker_not_counted(monkeypatch):
    # "ALL" is a real NYSE ticker (Allstate) AND a stop-word. As a bare word it
    # must be ignored; "AAPL" (bare, non-stopword) must be counted.
    post = {
        "title": "ALL IN ON THIS — AAPL is the play",
        "selftext": "",
        "score": 100,
        "author": "x",
        "created_utc": time.time(),
        "permalink": "/r/stocks/1",
        "url": "u",
    }
    _isolate(monkeypatch, [post])
    out = rs.trend_scan(["AAPL", "ALL", "IT", "ON"])
    counts = out["symbol_mention_counts"]
    assert "AAPL" in counts
    assert "ALL" not in counts
    assert "IT" not in counts
    assert "ON" not in counts


def test_dollar_cashtag_exempt_from_stopwords(monkeypatch):
    # Explicit $ALL is a deliberate cashtag and should be counted.
    post = {
        "title": "$ALL breaking out hard",
        "selftext": "",
        "score": 100,
        "author": "x",
        "created_utc": time.time(),
        "permalink": "/r/stocks/2",
        "url": "u",
    }
    _isolate(monkeypatch, [post])
    out = rs.trend_scan(["ALL"])
    assert "ALL" in out["symbol_mention_counts"]


def test_stickied_old_post_does_not_abort_scan(monkeypatch):
    old = {
        "title": "PINNED: weekly thread $AAPL",
        "selftext": "",
        "score": 1,
        "author": "mod",
        "created_utc": time.time() - 10 * 24 * 3600,  # 10 days old
        "stickied": True,
        "permalink": "/r/stocks/pin",
        "url": "u",
    }
    fresh = {
        "title": "AAPL ripping right now",
        "selftext": "",
        "score": 200,
        "author": "y",
        "created_utc": time.time(),
        "permalink": "/r/stocks/3",
        "url": "u",
    }
    _isolate(monkeypatch, [old, fresh])  # pinned old post first
    out = rs.trend_scan(["AAPL"])
    # If the pinned post tripped the break, AAPL would never be counted.
    assert "AAPL" in out["symbol_mention_counts"]
