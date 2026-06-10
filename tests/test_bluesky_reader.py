"""
test_bluesky_reader.py — Read-only Bluesky AT Protocol client tests.

Covers:
  - search_posts returns [] on network error without raising
  - search_posts parses an api.bsky.app response correctly
  - get_account_timeline parses author-feed payloads
  - scan_accounts_for_keywords filters by time window
  - check_ceasefire_bluesky returns well-formed dict when network fails
  - Cache TTL behavior on search and timeline
  - 429 falls back to stale cache rather than raising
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

import bluesky_reader  # noqa: E402


def _bsky_search_response(created_iso: str, text: str = "Ceasefire reached") -> dict:
    return {
        "posts": [{
            "uri":          "at://did:plc:example/app.bsky.feed.post/abc",
            "author":       {"handle": "bbc.com", "did": "did:plc:example"},
            "record":       {"text": text, "createdAt": created_iso},
            "likeCount":    42,
            "repostCount":  17,
        }],
    }


def _bsky_timeline_response(created_iso: str, text: str = "Ceasefire reached") -> dict:
    return {
        "feed": [{
            "post": {
                "uri":          "at://did:plc:example/app.bsky.feed.post/timeline1",
                "author":       {"handle": "reuters.com", "did": "did:plc:example"},
                "record":       {"text": text, "createdAt": created_iso},
                "likeCount":    5,
                "repostCount":  2,
            }
        }],
    }


@pytest.fixture
def isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(bluesky_reader, "_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(
        bluesky_reader,
        "_SEARCH_CACHE_PATH",
        str(tmp_path / "bluesky_search_cache.json"),
    )
    yield tmp_path


# ---------------------------------------------------------------------------
# 1. search_posts handles network error gracefully
# ---------------------------------------------------------------------------
def test_search_posts_network_error_returns_empty(isolated_cache):
    with patch.object(bluesky_reader, "_http_get_json", return_value=None):
        out = bluesky_reader.search_posts("ceasefire", limit=10)
    assert out == []


def test_search_posts_empty_query_returns_empty(isolated_cache):
    assert bluesky_reader.search_posts("", limit=10) == []


# ---------------------------------------------------------------------------
# 2. search_posts parses payload correctly
# ---------------------------------------------------------------------------
def test_search_posts_parses_payload(isolated_cache):
    now_iso = "2026-05-28T12:00:00Z"
    with patch.object(bluesky_reader, "_http_get_json",
                      return_value=_bsky_search_response(now_iso)):
        posts = bluesky_reader.search_posts("ceasefire", limit=25)
    assert len(posts) == 1
    p = posts[0]
    assert p["author_handle"] == "bbc.com"
    assert "ceasefire" in p["text"].lower()
    assert p["likes"] == 42
    assert p["reposts"] == 17
    assert p["created_ts"] is not None


# ---------------------------------------------------------------------------
# 3. get_account_timeline parses feed wrapper
# ---------------------------------------------------------------------------
def test_get_account_timeline_parses(isolated_cache):
    now_iso = "2026-05-28T12:00:00Z"
    with patch.object(bluesky_reader, "_http_get_json",
                      return_value=_bsky_timeline_response(now_iso)):
        posts = bluesky_reader.get_account_timeline("reuters.com")
    assert len(posts) == 1
    assert posts[0]["author_handle"] == "reuters.com"


def test_get_account_timeline_empty_handle(isolated_cache):
    assert bluesky_reader.get_account_timeline("") == []


# ---------------------------------------------------------------------------
# 4. scan_accounts_for_keywords filters by time window
# ---------------------------------------------------------------------------
def test_scan_accounts_window_filter(isolated_cache):
    # Build a posts list with one fresh and one stale post per handle.
    now = time.time()
    fresh_post = {
        "text":          "Ceasefire reached",
        "author_handle": "bbc.com",
        "created_at":    "fresh",
        "created_ts":    now - 60,
        "uri":           "u1", "likes": 0, "reposts": 0,
    }
    stale_post = {
        "text":          "Old ceasefire from 30 days ago",
        "author_handle": "bbc.com",
        "created_at":    "old",
        "created_ts":    now - 30 * 86400,
        "uri":           "u2", "likes": 0, "reposts": 0,
    }
    undated_post = {
        "text":          "Ceasefire — no timestamp",
        "author_handle": "bbc.com",
        "created_at":    "",
        "created_ts":    None,
        "uri":           "u3", "likes": 0, "reposts": 0,
    }
    with patch.object(bluesky_reader, "get_account_timeline",
                      return_value=[fresh_post, stale_post, undated_post]):
        result = bluesky_reader.scan_accounts_for_keywords(
            ["bbc.com"], ["ceasefire"], window_hours=6,
        )
    assert result["total_matches"] == 1
    assert len(result["bbc.com"]) == 1
    assert result["bbc.com"][0]["uri"] == "u1"


# ---------------------------------------------------------------------------
# 5. check_ceasefire_bluesky handles network failure gracefully
# ---------------------------------------------------------------------------
def test_check_ceasefire_bluesky_all_fail(isolated_cache):
    with patch.object(bluesky_reader, "_http_get_json", return_value=None):
        result = bluesky_reader.check_ceasefire_bluesky()
    assert "total_count" in result
    assert "sources_confirming" in result
    assert "fetched_at" in result
    assert result["total_count"] == 0
    assert result["sources_confirming"] == []
    for handle in bluesky_reader.DEFAULT_HANDLES:
        assert handle in result
        assert result[handle] == []


# ---------------------------------------------------------------------------
# 6. Cache TTL — fresh hit, stale miss
# ---------------------------------------------------------------------------
def test_search_cache_fresh_hit(isolated_cache):
    now_iso = "2026-05-28T12:00:00Z"
    with patch.object(bluesky_reader, "_http_get_json",
                      return_value=_bsky_search_response(now_iso)) as mock_http:
        first = bluesky_reader.search_posts("ceasefire", limit=25, ttl_seconds=3600)
        assert mock_http.call_count == 1
    # Second call within TTL must not hit the network.
    with patch.object(bluesky_reader, "_http_get_json",
                      side_effect=AssertionError("must not refetch within TTL")):
        second = bluesky_reader.search_posts("ceasefire", limit=25, ttl_seconds=3600)
    assert second == first


def test_search_cache_stale_refetches(isolated_cache):
    now_iso = "2026-05-28T12:00:00Z"
    with patch.object(bluesky_reader, "_http_get_json",
                      return_value=_bsky_search_response(now_iso)):
        bluesky_reader.search_posts("ceasefire", limit=25, ttl_seconds=60)

    # Manually backdate the cache entry's ts past the TTL.
    with open(bluesky_reader._SEARCH_CACHE_PATH, "r", encoding="utf-8") as f:
        cache = json.load(f)
    for key in cache:
        cache[key]["ts"] = time.time() - 7200
    with open(bluesky_reader._SEARCH_CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(cache, f)

    with patch.object(bluesky_reader, "_http_get_json",
                      return_value=_bsky_search_response(now_iso)) as mock_http:
        bluesky_reader.search_posts("ceasefire", limit=25, ttl_seconds=60)
        assert mock_http.call_count == 1


# ---------------------------------------------------------------------------
# 7. 429 falls back to stale cache (does not raise, does not return [])
# ---------------------------------------------------------------------------
def test_rate_limit_falls_back_to_cache(isolated_cache):
    now_iso = "2026-05-28T12:00:00Z"
    # Seed cache.
    with patch.object(bluesky_reader, "_http_get_json",
                      return_value=_bsky_search_response(now_iso)):
        seeded = bluesky_reader.search_posts("ceasefire", limit=25, ttl_seconds=60)
    assert len(seeded) == 1

    # Expire cache and serve a 429 — should return the (stale) cached posts.
    with open(bluesky_reader._SEARCH_CACHE_PATH, "r", encoding="utf-8") as f:
        cache = json.load(f)
    for key in cache:
        cache[key]["ts"] = time.time() - 7200
    with open(bluesky_reader._SEARCH_CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(cache, f)

    with patch.object(bluesky_reader, "_http_get_json",
                      return_value={"_rate_limited": True}):
        out = bluesky_reader.search_posts("ceasefire", limit=25, ttl_seconds=60)
    assert len(out) == 1
    assert out[0]["author_handle"] == "bbc.com"


# ---------------------------------------------------------------------------
# 8. scan_curated_handles — Tier 3 ceasefire scan via social_accounts.json
# ---------------------------------------------------------------------------
def _write_accounts(path, accounts):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(accounts, f)


def _fresh_post(handle, text="Ceasefire confirmed"):
    return {
        "text":          text,
        "author_handle": handle,
        "created_at":    "fresh",
        "created_ts":    time.time() - 300,  # 5 min ago
        "uri":           f"at://{handle}/post/1",
        "likes":         10, "reposts": 5,
    }


def test_scan_curated_handles_filters_by_sector_credibility(isolated_cache, tmp_path):
    accounts_path = tmp_path / "social_accounts.json"
    _write_accounts(accounts_path, [
        # Above threshold for iran -> eligible
        {"handle": "above.bsky.social", "platform": "bluesky",
         "credibility_scores": {"iran": 0.40, "geopolitics": 0.30}},
        # At threshold (not strictly above) -> excluded
        {"handle": "at-threshold.bsky.social", "platform": "bluesky",
         "credibility_scores": {"iran": 0.30}},
        # Below threshold -> excluded
        {"handle": "below.bsky.social", "platform": "bluesky",
         "credibility_scores": {"iran": 0.20}},
        # Wrong platform (X) -> excluded by construction
        {"handle": "x_account", "platform": "twitter",
         "credibility_scores": {"iran": 0.90}},
        # Wrong sector -> excluded for this scan
        {"handle": "wrong-sector.bsky.social", "platform": "bluesky",
         "credibility_scores": {"taiwan": 0.80}},
    ])

    timeline_calls = []

    def fake_timeline(handle, **_kw):
        timeline_calls.append(handle)
        return [_fresh_post(handle)]

    with patch.object(bluesky_reader, "get_account_timeline", side_effect=fake_timeline):
        result = bluesky_reader.scan_curated_handles(
            sector="iran",
            keywords=["ceasefire"],
            window_hours=6,
            accounts_path=str(accounts_path),
        )

    # Only `above.bsky.social` should be eligible.
    eligible_handles = [e["handle"] for e in result["eligible_handles"]]
    assert eligible_handles == ["above.bsky.social"]
    assert timeline_calls == ["above.bsky.social"], \
        "X/Twitter accounts must never have their timeline fetched"
    assert result["sources_confirming"] == ["above.bsky.social"]
    assert result["raw_score"] == pytest.approx(0.25, abs=0.001)
    assert result["tier3_score"] == pytest.approx(0.25, abs=0.001)
    # Exclusion of X is signalled in the response payload itself.
    assert "x_twitter" in result["excludes"]


def test_scan_curated_handles_caps_at_0_5(isolated_cache, tmp_path):
    """Three confirming accounts must cap at max_contribution=0.5, not 0.75."""
    accounts_path = tmp_path / "social_accounts.json"
    _write_accounts(accounts_path, [
        {"handle": "a.bsky.social", "platform": "bluesky",
         "credibility_scores": {"iran": 0.40}},
        {"handle": "b.bsky.social", "platform": "bluesky",
         "credibility_scores": {"iran": 0.45}},
        {"handle": "c.bsky.social", "platform": "bluesky",
         "credibility_scores": {"iran": 0.50}},
    ])
    with patch.object(bluesky_reader, "get_account_timeline",
                      side_effect=lambda handle, **_kw: [_fresh_post(handle)]):
        result = bluesky_reader.scan_curated_handles(
            sector="iran",
            keywords=["ceasefire"],
            accounts_path=str(accounts_path),
        )
    assert len(result["sources_confirming"]) == 3
    assert result["raw_score"] == pytest.approx(0.75, abs=0.001)
    assert result["tier3_score"] == pytest.approx(0.50, abs=0.001), \
        "Tier 3 cap must hold even with three confirming accounts"


def test_scan_curated_handles_missing_file_safe(isolated_cache, tmp_path):
    """Missing social_accounts.json must NOT raise — returns empty/zero result."""
    missing = tmp_path / "does_not_exist.json"
    result = bluesky_reader.scan_curated_handles(
        sector="iran",
        keywords=["ceasefire"],
        accounts_path=str(missing),
    )
    assert result["eligible_handles"] == []
    assert result["sources_confirming"] == []
    assert result["tier3_score"] == 0.0


def test_scan_curated_handles_window_filter(isolated_cache, tmp_path):
    """Stale posts must not count toward Tier 3 confirmation."""
    accounts_path = tmp_path / "social_accounts.json"
    _write_accounts(accounts_path, [
        {"handle": "stale.bsky.social", "platform": "bluesky",
         "credibility_scores": {"iran": 0.50}},
    ])
    stale_post = {
        "text": "Ceasefire (announced 30 days ago)",
        "author_handle": "stale.bsky.social",
        "created_at": "old",
        "created_ts": time.time() - 30 * 86400,
        "uri": "u1", "likes": 0, "reposts": 0,
    }
    with patch.object(bluesky_reader, "get_account_timeline",
                      return_value=[stale_post]):
        result = bluesky_reader.scan_curated_handles(
            sector="iran",
            keywords=["ceasefire"],
            window_hours=6,
            accounts_path=str(accounts_path),
        )
    assert result["sources_confirming"] == []
    assert result["tier3_score"] == 0.0
    # Account was eligible but did not confirm — distinction matters.
    assert len(result["eligible_handles"]) == 1


def test_scan_curated_handles_uses_seeded_accounts():
    """
    Integration check: with the live data/social_accounts.json (seeded with
    Evergreen Intel + Shipwreck), the `iran` sector should select both
    accounts. Network is mocked so this is fast and offline.
    """
    seeded = bluesky_reader._load_social_accounts(
        bluesky_reader._social_accounts_path()
    )
    # Sanity — seed file is present and contains both accounts.
    seeded_handles = {a.get("handle") for a in seeded}
    assert "vcdgf555.bsky.social" in seeded_handles
    assert "shipwreck75.bsky.social" in seeded_handles

    with patch.object(bluesky_reader, "get_account_timeline",
                      side_effect=lambda handle, **_kw: [_fresh_post(handle)]):
        result = bluesky_reader.scan_curated_handles(
            sector="iran",
            keywords=["ceasefire"],
            window_hours=6,
        )
    assert set(result["sources_confirming"]) == {
        "vcdgf555.bsky.social",
        "shipwreck75.bsky.social",
    }
    # Two confirming -> raw 0.5, cap also 0.5
    assert result["tier3_score"] == pytest.approx(0.50, abs=0.001)


# ---------------------------------------------------------------------------
# 9. Authentication — bearer attach, 403 re-auth retry, unauthenticated fallback
# ---------------------------------------------------------------------------
import base64
import urllib.error


class _FakeResp:
    """Minimal context-manager stand-in for an http.client.HTTPResponse."""

    def __init__(self, body: bytes, status: int = 200):
        self._body = body
        self.status = status

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _http_error(code: int):
    return urllib.error.HTTPError("https://api.bsky.app/x", code, "blocked", {}, None)


@pytest.fixture
def reset_session(monkeypatch):
    """Isolate _SESSION so auth tests don't leak token state into each other."""
    monkeypatch.setattr(bluesky_reader, "_SESSION", {
        "access": None, "refresh": None, "access_exp": 0.0, "refresh_exp": 0.0,
        "disk_loaded": True, "warned_no_creds": False,
    })


def test_http_get_json_attaches_bearer_when_authenticated(reset_session):
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["auth"] = req.get_header("Authorization")
        return _FakeResp(json.dumps({"posts": []}).encode("utf-8"))

    with patch.object(bluesky_reader, "_get_auth_token", return_value="tok-abc"), \
         patch.object(bluesky_reader.urllib.request, "urlopen", side_effect=fake_urlopen):
        out = bluesky_reader._http_get_json("https://api.bsky.app/x?q=test")

    assert out == {"posts": []}
    assert captured["auth"] == "Bearer tok-abc"


def test_http_get_json_no_auth_header_when_unauthenticated(reset_session):
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["auth"] = req.get_header("Authorization")
        return _FakeResp(json.dumps({"posts": []}).encode("utf-8"))

    # No credentials -> _get_auth_token returns None, no Authorization header.
    with patch.object(bluesky_reader, "_load_credentials", return_value=("", "")), \
         patch.object(bluesky_reader.urllib.request, "urlopen", side_effect=fake_urlopen):
        out = bluesky_reader._http_get_json("https://api.bsky.app/x?q=test")

    assert out == {"posts": []}
    assert captured["auth"] is None
    # One-time warning latch flipped.
    assert bluesky_reader._SESSION["warned_no_creds"] is True


def test_http_get_json_403_triggers_single_reauth_and_retry(reset_session):
    calls = {"n": 0}

    def fake_urlopen(req, timeout=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise _http_error(403)          # stale token rejected
        return _FakeResp(json.dumps({"posts": [{"uri": "x"}]}).encode("utf-8"))

    # First lookup yields the stale token; after invalidation every subsequent
    # lookup yields the freshly minted one (the retry re-reads it at its top).
    auth_calls = {"n": 0}

    def fake_get_token():
        auth_calls["n"] += 1
        return "stale-tok" if auth_calls["n"] == 1 else "fresh-tok"

    with patch.object(bluesky_reader, "_get_auth_token", side_effect=fake_get_token), \
         patch.object(bluesky_reader.urllib.request, "urlopen", side_effect=fake_urlopen):
        out = bluesky_reader._http_get_json("https://api.bsky.app/x?q=test")

    assert calls["n"] == 2                   # original + one retry
    assert out == {"posts": [{"uri": "x"}]}


def test_http_get_json_403_no_retry_when_unauthenticated(reset_session):
    calls = {"n": 0}

    def fake_urlopen(req, timeout=None):
        calls["n"] += 1
        raise _http_error(403)

    # No token -> no re-auth path -> exactly one attempt, returns None (caller
    # then serves stale cache).
    with patch.object(bluesky_reader, "_get_auth_token", return_value=None), \
         patch.object(bluesky_reader.urllib.request, "urlopen", side_effect=fake_urlopen):
        out = bluesky_reader._http_get_json("https://api.bsky.app/x?q=test")

    assert calls["n"] == 1
    assert out is None


def test_jwt_expiry_decodes_exp_claim():
    payload = base64.urlsafe_b64encode(
        json.dumps({"exp": 1893456000}).encode("utf-8")
    ).rstrip(b"=").decode("ascii")
    token = f"header.{payload}.signature"
    assert bluesky_reader._jwt_expiry(token) == 1893456000.0
    # Garbage / missing tokens decode to 0.0 (treated as expired).
    assert bluesky_reader._jwt_expiry(None) == 0.0
    assert bluesky_reader._jwt_expiry("not-a-jwt") == 0.0


def test_get_auth_token_returns_none_without_credentials(reset_session):
    with patch.object(bluesky_reader, "_load_credentials", return_value=("", "")):
        assert bluesky_reader._get_auth_token() is None


def test_get_auth_token_creates_session_with_credentials(reset_session, monkeypatch):
    # Credentials present, no cached token -> _create_session is invoked.
    monkeypatch.setattr(bluesky_reader, "_load_credentials",
                        lambda: ("me.bsky.social", "app-pass-1234"))

    def fake_post(url, payload, bearer=None):
        assert url.endswith("com.atproto.server.createSession")
        assert payload == {"identifier": "me.bsky.social", "password": "app-pass-1234"}
        return {"accessJwt": "ACCESS", "refreshJwt": "REFRESH", "handle": "me.bsky.social"}

    monkeypatch.setattr(bluesky_reader, "_http_post_json", fake_post)
    monkeypatch.setattr(bluesky_reader, "_write_session_cache", lambda: None)
    # Make the freshly minted token look unexpired.
    monkeypatch.setattr(bluesky_reader, "_jwt_expiry", lambda t: time.time() + 3600 if t else 0.0)

    assert bluesky_reader._get_auth_token() == "ACCESS"
    assert bluesky_reader._SESSION["access"] == "ACCESS"
    assert bluesky_reader._SESSION["refresh"] == "REFRESH"
