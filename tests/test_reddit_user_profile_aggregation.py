"""
Regression test for the user-profile aggregation NameError in
data_sources/reddit_signal._aggregate_posts.

Bug (kaizen cycle 2): the user-profile loop called
``_extract_tickers(title, selftext, live_universe)`` but ``live_universe`` only
exists in the caller ``get_reddit_signals``; inside ``_aggregate_posts`` the
parameter is named ``universe``. As soon as a monitored user profile returned a
recent post, line 627 raised ``NameError`` — an intermittent live crash that
passed whenever the user 404'd or had no recent posts.
"""
import os
import sys
import time

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from data_sources import reddit_signal as rs  # noqa: E402


def test_aggregate_posts_user_profile_no_nameerror(monkeypatch):
    # Neutralise the subreddit loop so only the user-profile path runs.
    monkeypatch.setattr(rs, "_fetch_reddit_json", lambda *a, **k: [])

    recent_post = {
        "title": "$AAPL breakout — strong DD",
        "selftext": "AAPL looks great",
        "score": 500,
        "upvote_ratio": 0.95,
        "link_flair_text": "DD",
        "created_utc": time.time(),  # fresh, passes the age gate
    }
    monkeypatch.setattr(rs, "_fetch_user_submitted", lambda username: [recent_post])

    universe = frozenset({"AAPL"})

    # Before the fix this raised NameError: name 'live_universe' is not defined.
    # _aggregate_posts returns (result, any_success).
    result, any_success = rs._aggregate_posts(universe)

    assert "AAPL" in result, "user-profile ticker should be aggregated"
    assert result["AAPL"]["raw_mentions"] >= 1
    assert any_success is True


def test_total_outage_writes_stale_alert(monkeypatch, tmp_path):
    # No source responds (fetch returns None) -> any_success False -> outage path
    # writes SIGNAL_SOURCE_STALE and falls back to stale cache, NOT a silent {}.
    monkeypatch.setattr(rs, "_fetch_reddit_json", lambda *a, **k: None)
    monkeypatch.setattr(rs, "_fetch_user_submitted", lambda username: None)
    monkeypatch.setattr(rs, "_load_cache", lambda *a, **k: None)
    monkeypatch.setattr(rs, "_load_stale_cache", lambda: None)

    alerts = []
    monkeypatch.setattr(rs, "_write_stale_alert", lambda src, reason: alerts.append((src, reason)))

    out = rs.get_reddit_signals(force_refresh=True)
    assert out == {}
    assert alerts and alerts[0][0] == "reddit_wsb"


def test_quiet_result_does_not_alert(monkeypatch, tmp_path):
    # Sources respond but mention no watchlist ticker -> valid quiet result,
    # no stale alert, no stale-cache fallback.
    monkeypatch.setattr(rs, "_fetch_reddit_json", lambda *a, **k: [])  # responded, empty
    monkeypatch.setattr(rs, "_fetch_user_submitted", lambda username: [])
    monkeypatch.setattr(rs, "_load_cache", lambda *a, **k: None)
    monkeypatch.setattr(rs, "_save_cache", lambda *a, **k: None)

    alerts = []
    monkeypatch.setattr(rs, "_write_stale_alert", lambda src, reason: alerts.append((src, reason)))
    monkeypatch.setattr(rs, "_load_stale_cache", lambda: {"SHOULD_NOT": "be returned"})

    out = rs.get_reddit_signals(force_refresh=True)
    assert out == {}, "quiet result must be empty, not stale cache"
    assert alerts == [], "a quiet (successful) cycle must not raise a stale alert"
