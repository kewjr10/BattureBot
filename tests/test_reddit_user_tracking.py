"""
Tests for monitored-user post tracking in data_sources/reddit_signal.

Covers the THEOPERATOR_01 addition and the new-post capture/dedup logic added
for monitored user profiles:
  - THEOPERATOR_01 is registered with a unique source_key.
  - The per-ticker source template is built dynamically and includes every
    monitored user's source_key.
  - _log_new_user_posts writes one log line per new in-window post, extracts
    tickers, dedups against the seen cache, and bounds the cache to a window.
"""
import os
import sys
import time

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from data_sources import reddit_signal as rs  # noqa: E402


def test_theoperator_registered():
    assert "THEOPERATOR_01" in rs._USER_PROFILES
    cfg = rs._USER_PROFILES["THEOPERATOR_01"]
    assert cfg["source_key"] == "user_theoperator_01"
    # source_keys across monitored users must be unique
    keys = [c["source_key"] for c in rs._USER_PROFILES.values()]
    assert len(keys) == len(set(keys))


def test_sources_template_covers_users_and_subs():
    tmpl = rs._new_sources_template()
    for sub in rs._SUBREDDITS:
        assert sub in tmpl
    for cfg in rs._USER_PROFILES.values():
        assert cfg["source_key"] in tmpl
    assert all(v == 0 for v in tmpl.values())


def _post(pid, title, body="", sub="stocks", age_h=1.0):
    return {
        "id": pid,
        "title": title,
        "selftext": body,
        "subreddit": sub,
        "created_utc": time.time() - age_h * 3600,
    }


def test_log_new_user_posts_logs_and_dedups(monkeypatch):
    captured = []
    monkeypatch.setattr(
        rs, "_write_user_post_log",
        lambda u, sub, ts, tk, title, body: captured.append((u, sub, tk, title)),
    )
    universe = frozenset({"AAPL", "NVDA"})
    seen: dict = {}

    posts = [
        _post("t3_a", "$AAPL breakout incoming", sub="wallstreetbets"),
        _post("t3_b", "general market note", sub="stocks"),
    ]
    added = rs._log_new_user_posts("THEOPERATOR_01", posts, universe, seen)

    assert added == 2
    assert len(captured) == 2
    # ticker extraction flows through to the log call
    aapl_call = next(c for c in captured if c[3].startswith("$AAPL"))
    assert "AAPL" in aapl_call[2]
    assert "THEOPERATOR_01" in seen and len(seen["THEOPERATOR_01"]) == 2

    # Second call with the same posts logs nothing (deduped via seen cache).
    captured.clear()
    added2 = rs._log_new_user_posts("THEOPERATOR_01", posts, universe, seen)
    assert added2 == 0
    assert captured == []


def test_log_new_user_posts_skips_old_posts_but_marks_seen(monkeypatch):
    captured = []
    monkeypatch.setattr(
        rs, "_write_user_post_log",
        lambda *a, **k: captured.append(a),
    )
    seen: dict = {}
    # Post older than the 24h window: marked seen, but not logged.
    old = _post("t3_old", "$NVDA from last week", age_h=rs._MAX_POST_AGE_HOURS + 5)
    added = rs._log_new_user_posts("THEOPERATOR_01", [old], frozenset({"NVDA"}), seen)

    assert added == 1                       # recorded so it is not re-evaluated
    assert captured == []                   # but not written to the log
    assert "t3_old" in seen["THEOPERATOR_01"]
