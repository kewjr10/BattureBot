"""
tests/test_geo_monitor.py
=========================
Tests for the consolidated geo_monitor daemon — the pure / testable core
(source assembly, alert routing, dedup, recency guard, state persistence).
The infinite poll loop in main() is not exercised.

Covers:
  1. build_geo_status fuses the three sources and records up/down correctly.
  2. CID dedup across both Bluesky accounts.
  3. route_alerts: first-run seeding (no backlog flood), recency guard, unseen-CID
     dedup, UKMTO new-advisory, Hormuz status-change.
  4. derive_deal_status picks the most recent deal/MoU mention.
  5. persist_status writes geo_status.json without internal keys.
"""

import json
import os
import sys
import time

import pytest

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)

import geo_monitor as gm  # noqa: E402


def _post(cid, text, age_sec, handle="shipwreck75.bsky.social"):
    ts = time.time() - age_sec
    return {
        "text": text, "author_handle": handle,
        "created_at": "2026-06-15T00:00:00Z", "created_ts": ts,
        "uri": f"at://{cid}", "cid": cid, "likes": 0, "reposts": 0,
    }


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    """Redirect all file outputs into a tmp dir so tests never touch real data."""
    monkeypatch.setattr(gm, "STATUS_FILE", tmp_path / "geo_status.json")
    monkeypatch.setattr(gm, "STATE_FILE", tmp_path / "geo_state.json")
    monkeypatch.setattr(gm, "ALERTS_LOG", tmp_path / "alerts.log")
    # No-op the INC patch (no Rainmeter dir in CI).
    monkeypatch.setattr(gm, "persist_status", gm.persist_status)
    yield


def _mock_sources(monkeypatch, posts, verdict="CLOSED", ais=15,
                  ukmto_ok=True, advisory="WARNING 069-26 ATTACK", advisory_active=True):
    by_handle = {}
    for p in posts:
        by_handle.setdefault(p["author_handle"], []).append(p)
    monkeypatch.setattr(gm.bluesky_reader, "get_account_timeline",
                        lambda h, **kw: list(by_handle.get(h, [])))
    monkeypatch.setattr(gm.hormuz_sentinel, "fetch_hormuz_snapshot",
                        lambda: {"verdict": verdict} if verdict else None)
    monkeypatch.setattr(gm.hormuz_sentinel, "fetch_ais_dark_count",
                        lambda: {"dark_count": ais})
    monkeypatch.setattr(gm.ukmto_sentinel, "get_status", lambda **kw: {
        "ok": ukmto_ok,
        "advisory_active": advisory_active,
        "latest": {"headline": advisory, "ts": "2026-06-15T07:35:00Z"} if ukmto_ok else None,
        "incident_count": 1, "recent": [],
    })


def test_build_status_fuses_sources(monkeypatch):
    posts = [_post("c1", "Strait of Hormuz blockade update", 60)]
    _mock_sources(monkeypatch, posts)
    s = gm.build_geo_status()
    assert s["hormuz_open"] is False
    assert s["hormuz_verdict"] == "CLOSED"
    assert s["ais_gaps"] == 15
    assert s["ukmto_advisory_active"] is True
    assert "069-26" in s["latest_advisory"]
    assert set(s["sources_ok"]) == {"bluesky", "straits.live", "ukmto"}
    assert s["sources_down"] == []


def test_hormuz_open_true_when_verdict_open(monkeypatch):
    _mock_sources(monkeypatch, [_post("c1", "all clear", 60)], verdict="OPEN")
    assert gm.build_geo_status()["hormuz_open"] is True


def test_straits_down_marks_unknown(monkeypatch):
    _mock_sources(monkeypatch, [_post("c1", "x", 60)], verdict=None)
    s = gm.build_geo_status()
    assert s["hormuz_open"] is None
    assert "straits.live" in s["sources_down"]


def test_cid_dedup_across_accounts(monkeypatch):
    # Same CID posted/reposted by both accounts -> appears once.
    posts = [
        _post("dup", "Hormuz tanker", 60, "shipwreck75.bsky.social"),
        _post("dup", "Hormuz tanker", 60, "faytuks.bsky.social"),
        _post("uniq", "missile strike", 90, "faytuks.bsky.social"),
    ]
    _mock_sources(monkeypatch, posts)
    s = gm.build_geo_status()
    cids = [p["cid"] for p in s["_posts"]]
    assert cids.count("dup") == 1
    assert "uniq" in cids


def test_first_run_seeds_without_backlog_flood(monkeypatch):
    # Fresh state + a mix of recent and stale material posts. Only the recent
    # one should alert; all CIDs should be recorded as seen.
    posts = [
        _post("recent", "missile strike on tanker", 600),          # 10 min old
        _post("stale", "old blockade news", 3600 * 24 * 30),       # 30 days old
    ]
    _mock_sources(monkeypatch, posts)
    state = gm.load_state()
    s = gm.build_geo_status()
    n = gm.route_alerts(s, state)
    assert n == 1  # only the recent material post
    assert "recent" in state["seen_cids"]
    assert "stale" in state["seen_cids"]  # recorded, just not alerted


def test_no_realert_on_second_cycle(monkeypatch):
    posts = [_post("recent", "missile strike", 600)]
    _mock_sources(monkeypatch, posts)
    state = gm.load_state()
    assert gm.route_alerts(gm.build_geo_status(), state) == 1
    # Same post next cycle -> already seen -> no alert
    assert gm.route_alerts(gm.build_geo_status(), state) == 0


def test_hormuz_status_change_alerts(monkeypatch):
    _mock_sources(monkeypatch, [_post("c1", "x", 60)], verdict="CLOSED")
    # Pre-seed the current UKMTO advisory id so only the Hormuz change alerts.
    uid = "WARNING 069-26 ATTACK|2026-06-15T07:35:00Z"
    state = {"seen_cids": [], "seen_ukmto": [uid], "last_hormuz_open": True}
    n = gm.route_alerts(gm.build_geo_status(), state)
    # Hormuz went True -> False = 1 alert (no new material posts here)
    assert n == 1
    assert state["last_hormuz_open"] is False


def test_ukmto_new_advisory_alerts(monkeypatch):
    _mock_sources(monkeypatch, [_post("c1", "x", 60)], advisory="WARNING 070-26 NEW")
    # prior UKMTO state present (not first run) but this advisory id unseen
    state = {"seen_cids": [], "seen_ukmto": ["old-id"], "last_hormuz_open": False}
    n = gm.route_alerts(gm.build_geo_status(), state)
    assert n == 1


def test_derive_deal_status_picks_recent_mention():
    posts = [
        _post("a", "just weather chatter", 60),
        _post("b", "MoU being finalized between US and Iran", 120),
    ]
    assert "MoU" in gm.derive_deal_status(posts)


def _reply_post(cid, text, age_sec, handle="shipwreck75.bsky.social",
                is_reply=False, has_image=False, links=None):
    p = _post(cid, text, age_sec, handle)
    p["is_reply"] = is_reply
    p["has_image"] = has_image
    p["links"] = links or []
    return p


def test_shipwreck_political_reply_false_positive_suppressed(monkeypatch):
    # The exact 2026-06-15 false positive: a reply to a Trump Truth Social post,
    # trips "iran" but carries no operational maritime vocabulary. Must NOT fire.
    posts = [_reply_post("fp", "Pretty sure it was put out by Iran.", 300,
                          is_reply=True)]
    # Background crisis state (Hormuz closed, advisory active) is persistent --
    # it must not be mistaken for corroboration of this post.
    _mock_sources(monkeypatch, posts, verdict="CLOSED", advisory_active=True)
    state = {"seen_cids": [], "seen_ukmto": ["WARNING 069-26 ATTACK|2026-06-15T07:35:00Z"],
             "last_hormuz_open": False}
    assert gm.route_alerts(gm.build_geo_status(), state) == 0
    assert "fp" in state["seen_cids"]  # recorded as seen so it never re-fires


# The advisory id the default _mock_sources produces -- seed it as already-seen
# so block (b) (new-UKMTO-advisory) stays quiet and these tests isolate the
# Bluesky verification gate.
_SEEN_ADVISORY = "WARNING 069-26 ATTACK|2026-06-15T07:35:00Z"


def test_image_only_context_suppressed(monkeypatch):
    # An image post whose text alone trips a keyword but whose substance is in
    # an unreadable image -> UNVERIFIED, suppressed.
    posts = [_reply_post("img", "Iran nuclear statement", 300, has_image=True)]
    _mock_sources(monkeypatch, posts, verdict="CLOSED")
    state = {"seen_cids": [], "seen_ukmto": [_SEEN_ADVISORY], "last_hormuz_open": False}
    assert gm.route_alerts(gm.build_geo_status(), state) == 0


def test_operational_post_still_fires(monkeypatch):
    # A first-hand operational report fires even though it is a reply.
    posts = [_reply_post("op", "Tanker struck by missile near Hormuz", 300,
                         is_reply=True)]
    _mock_sources(monkeypatch, posts, verdict="CLOSED")
    state = {"seen_cids": [], "seen_ukmto": [_SEEN_ADVISORY], "last_hormuz_open": False}
    assert gm.route_alerts(gm.build_geo_status(), state) == 1


def test_political_post_fires_on_second_account_corroboration(monkeypatch):
    # A political reply + an independent operational report from a second
    # account -> corroborated -> the political post is allowed through.
    posts = [
        _reply_post("pol", "Pretty sure Iran did it", 300,
                    handle="shipwreck75.bsky.social", is_reply=True),
        _reply_post("op2", "Vessel ablaze after attack, mayday issued", 360,
                    handle="faytuks.bsky.social"),
    ]
    _mock_sources(monkeypatch, posts, verdict="CLOSED")
    state = {"seen_cids": [], "seen_ukmto": [_SEEN_ADVISORY], "last_hormuz_open": False}
    # Both fire: op2 is operational, pol is corroborated by op2.
    assert gm.route_alerts(gm.build_geo_status(), state) == 2


def test_political_post_fires_on_new_ukmto_corroboration(monkeypatch):
    # A new UKMTO advisory this cycle corroborates an unverified political post.
    posts = [_reply_post("pol2", "Trump says strait reopens, Iran disputes", 300,
                         is_reply=True)]
    _mock_sources(monkeypatch, posts, verdict="CLOSED", advisory="WARNING 070-26 NEW")
    state = {"seen_cids": [], "seen_ukmto": ["old-id"], "last_hormuz_open": False}
    n = gm.route_alerts(gm.build_geo_status(), state)
    # UKMTO new advisory (1) + the now-corroborated political post (1) = 2.
    assert n == 2


def test_persist_status_strips_internal_keys(monkeypatch):
    _mock_sources(monkeypatch, [_post("c1", "x", 60)])
    monkeypatch.setattr(gm, "write_geo_status_to_inc", lambda *a, **k: None, raising=False)
    s = gm.build_geo_status()
    gm.persist_status(s)
    data = json.loads(gm.STATUS_FILE.read_text(encoding="utf-8"))
    assert "_posts" not in data and "_ukmto_latest_id" not in data
    assert "hormuz_open" in data and "bluesky_alerts" in data
