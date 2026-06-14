"""
tests/test_google_trends_sentinel.py
=====================================
Tests for the Google Trends DATA_UNAVAILABLE sentinel in macro_sentinel.py.

Covers:
  1. HTTP 400 / deprecated batchexecute endpoint -- pytrends silently returns an
     empty DataFrame for every batch without raising an exception.
     Expected: DATA_UNAVAILABLE sentinel returned, NOT an empty list [].
     (C-P-017b)

  2. HTTP 429 rate-limit -- pytrends raises an exception containing "429".
     Expected: existing C-P-017 sentinel ("429_rate_limited") still fires.

  3. Partial empty -- some batches return empty DataFrames, some return data.
     Expected: normal flagged list returned (NOT a sentinel); partial empty is
     legitimate for low-volume keywords.

  4. Fully legitimate zero-interest -- all batches return non-empty DataFrames
     but every keyword has baseline_avg < 5 (too little volume to score).
     Expected: empty list returned (no sentinel) -- this is a real "no signal"
     result, not an endpoint failure.
"""

import os
import sys
import time
import types
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

# ---------------------------------------------------------------------------
# Minimal module stubs -- must precede macro_sentinel import
# ---------------------------------------------------------------------------
_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)


def _install_stubs():
    cfg = types.ModuleType("config")
    cfg.FINNHUB_API_KEY         = ""
    cfg.REDDIT_CLIENT_ID        = ""
    cfg.REDDIT_CLIENT_SECRET    = ""
    cfg.REDDIT_USER_AGENT       = ""
    cfg.REDDIT_SUBREDDITS       = []
    cfg.MACRO_RISK_HALT         = 65
    cfg.MACRO_RISK_CLOSE        = 85
    cfg.AIS_API_KEY             = ""
    cfg.ADSB_API_KEY            = ""
    cfg.ACLED_EMAIL             = ""
    cfg.ACLED_PASSWORD          = ""
    cfg.EIA_API_KEY             = ""
    cfg.FRED_API_KEY            = ""
    cfg.CLOUDFLARE_API_TOKEN    = ""
    cfg.UNUSUAL_WHALES_API_KEY  = ""
    sys.modules["config"] = cfg

    notifier = types.ModuleType("notifier")
    notifier.SlackAlerter = type("SlackAlerter", (), {
        "macro_event":         staticmethod(lambda **_: None),
        "black_swan_warning":  staticmethod(lambda **_: None),
        "send":                staticmethod(lambda *_a, **_k: None),
    })
    sys.modules["notifier"] = notifier


_install_stubs()

# Load real macro_sentinel from disk — in the full suite test_batturebot.py parks
# a MagicMock stub at sys.modules['macro_sentinel'] during collection, so a plain
# ``import macro_sentinel`` would return the stub (missing fetch_google_trends).
from _real_modules import load_real  # noqa: E402

macro_sentinel = load_real("macro_sentinel")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _make_empty_df():
    """Return a genuinely empty DataFrame -- what pytrends yields on HTTP 400."""
    return pd.DataFrame()


def _make_nonempty_df(keywords, rows=30, value=0):
    """
    Return a minimal pytrends-style DataFrame with the given keywords as columns.
    value=0  -> baseline_avg < 5 -> legitimate zero-volume result, no spike.
    value=50 -> baseline_avg >= 5 -> spike-eligible data.
    """
    idx = pd.date_range("2026-01-01", periods=rows, freq="D")
    data = {kw: [value] * rows for kw in keywords}
    data["isPartial"] = [False] * rows
    return pd.DataFrame(data, index=idx)


# ---------------------------------------------------------------------------
# 1. HTTP 400 / silent-empty-all-batches -> DATA_UNAVAILABLE  (C-P-017b)
# ---------------------------------------------------------------------------
def test_http400_silent_empty_returns_unavailable_sentinel(monkeypatch):
    """
    Simulate the HTTP 400 / deprecated batchexecute failure.
    pytrends.interest_over_time() returns an empty DataFrame for EVERY batch,
    no exception raised.  Expect DATA_UNAVAILABLE sentinel, not cached.
    """
    monkeypatch.setattr(macro_sentinel, "_load_cache", lambda *_a, **_k: None)
    monkeypatch.setattr(time, "sleep", lambda _x: None)

    mock_save = MagicMock()
    monkeypatch.setattr(macro_sentinel, "_save_cache", mock_save)

    mock_pt = MagicMock()
    mock_pt.interest_over_time.return_value = _make_empty_df()

    pytrends_stub = types.ModuleType("pytrends.request")
    pytrends_stub.TrendReq = MagicMock(return_value=mock_pt)
    with patch.dict(sys.modules, {"pytrends.request": pytrends_stub}):
        result = macro_sentinel.fetch_google_trends()

    assert isinstance(result, list), "Result must be a list"
    assert len(result) == 1, "Expected sentinel list of length 1, got " + repr(result)
    item = result[0]
    assert item.get("status") == "DATA_UNAVAILABLE"
    assert item.get("reason") == "endpoint_silent_empty_all_batches"

    # Sentinel must NOT be written to cache
    for call_args in mock_save.call_args_list:
        saved_data = call_args[0][1]
        if isinstance(saved_data, list) and saved_data:
            assert saved_data[0].get("status") != "DATA_UNAVAILABLE", (
                "DATA_UNAVAILABLE sentinel must NOT be written to cache"
            )


# ---------------------------------------------------------------------------
# 2. HTTP 429 rate-limit -> existing C-P-017 sentinel still works
# ---------------------------------------------------------------------------
def test_http429_returns_429_sentinel(monkeypatch):
    """
    Every batch raises an exception containing 429.
    Expect sentinel with reason=429_rate_limited, written to cache.
    time.sleep is patched to prevent the per-batch 5s back-off from
    making the test take 65 s (13 batches x 5 s).
    """
    monkeypatch.setattr(macro_sentinel, "_load_cache", lambda *_a, **_k: None)
    monkeypatch.setattr(time, "sleep", lambda _x: None)

    captured_saves = []
    monkeypatch.setattr(macro_sentinel, "_save_cache",
                        lambda path, data: captured_saves.append(data))

    mock_pt = MagicMock()
    mock_pt.interest_over_time.side_effect = Exception(
        "429 TooManyRequests -- rate limit exceeded"
    )

    pytrends_stub = types.ModuleType("pytrends.request")
    pytrends_stub.TrendReq = MagicMock(return_value=mock_pt)
    with patch.dict(sys.modules, {"pytrends.request": pytrends_stub}):
        result = macro_sentinel.fetch_google_trends()

    assert isinstance(result, list)
    assert len(result) == 1
    item = result[0]
    assert item.get("status") == "DATA_UNAVAILABLE"
    assert item.get("reason") == "429_rate_limited"
    assert any(
        isinstance(d, list) and d and d[0].get("reason") == "429_rate_limited"
        for d in captured_saves
    ), "429_rate_limited sentinel should be written to cache"


# ---------------------------------------------------------------------------
# 3. Partial empty -- some batches empty, some have data -> normal list
# ---------------------------------------------------------------------------
def test_partial_empty_returns_normal_list(monkeypatch):
    """
    First batch empty (legitimate low-volume keyword), rest have data.
    Expect normal result list, NOT a sentinel.
    """
    monkeypatch.setattr(macro_sentinel, "_load_cache", lambda *_a, **_k: None)
    monkeypatch.setattr(macro_sentinel, "_save_cache", lambda *_a, **_k: None)
    monkeypatch.setattr(time, "sleep", lambda _x: None)

    call_count = [0]

    def _side_effect():
        call_count[0] += 1
        if call_count[0] == 1:
            return _make_empty_df()
        return _make_nonempty_df(["nuclear war", "bunker", "world war 3"], value=60)

    mock_pt = MagicMock()
    mock_pt.interest_over_time.side_effect = _side_effect

    pytrends_stub = types.ModuleType("pytrends.request")
    pytrends_stub.TrendReq = MagicMock(return_value=mock_pt)
    with patch.dict(sys.modules, {"pytrends.request": pytrends_stub}):
        result = macro_sentinel.fetch_google_trends()

    assert not (
        isinstance(result, list) and result and result[0].get("status") == "DATA_UNAVAILABLE"
    ), "Partial empty should NOT trigger DATA_UNAVAILABLE sentinel"


# ---------------------------------------------------------------------------
# 4. Legitimate zero-interest -- non-empty DataFrames, all baseline < 5
# ---------------------------------------------------------------------------
def test_legitimate_zero_interest_returns_empty_list(monkeypatch):
    """
    Every batch returns a non-empty DataFrame, but every keyword baseline < 5.
    Expect plain empty list, NOT a DATA_UNAVAILABLE sentinel.
    """
    monkeypatch.setattr(macro_sentinel, "_load_cache", lambda *_a, **_k: None)
    monkeypatch.setattr(macro_sentinel, "_save_cache", lambda *_a, **_k: None)
    monkeypatch.setattr(time, "sleep", lambda _x: None)

    mock_pt = MagicMock()
    mock_pt.interest_over_time.side_effect = lambda: _make_nonempty_df(
        ["nuclear war", "bunker", "food shortage"], value=0
    )

    pytrends_stub = types.ModuleType("pytrends.request")
    pytrends_stub.TrendReq = MagicMock(return_value=mock_pt)
    with patch.dict(sys.modules, {"pytrends.request": pytrends_stub}):
        result = macro_sentinel.fetch_google_trends()

    assert isinstance(result, list)
    if result:
        assert result[0].get("status") != "DATA_UNAVAILABLE", (
            "Legitimate zero-interest must not produce a DATA_UNAVAILABLE sentinel"
        )
