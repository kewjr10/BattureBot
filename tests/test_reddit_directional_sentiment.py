"""
tests/test_reddit_directional_sentiment.py
===========================================
Unit tests for the C-006 replacement of dead Tradestie API with Reddit public .json
keyword-based directional sentiment (_fetch_wsb_public_directional).

All tests mock requests.get — no live network calls needed.
"""

import os
import sys
import json
from unittest.mock import patch, MagicMock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import macro_sentinel as ms  # noqa: E402


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _make_reddit_response(posts: list) -> MagicMock:
    """Build a mock requests.Response for a Reddit .json hot/new endpoint."""
    children = [
        {
            "data": {
                "title": p.get("title", ""),
                "score": p.get("score", 100),
                "num_comments": p.get("num_comments", 10),
                "link_flair_text": p.get("flair", ""),
                "upvote_ratio": p.get("upvote_ratio", 0.9),
            }
        }
        for p in posts
    ]
    payload = {"data": {"children": children}}
    mock = MagicMock()
    mock.status_code = 200
    mock.json.return_value = payload
    return mock


# ─────────────────────────────────────────────────────────────────────────────
# Tests: _fetch_wsb_public_directional
# ─────────────────────────────────────────────────────────────────────────────

def test_bullish_posts_classified_correctly():
    """Posts with bullish keywords score as bullish."""
    posts = [
        {"title": "NVDA calls printing — moon time, yolo!", "score": 500},
        {"title": "Bought the dip on AAPL, feeling bullish"},
        {"title": "GME short squeeze incoming"},
    ]
    mock_resp = _make_reddit_response(posts)
    # hot returns posts; new returns empty to keep it simple
    mock_empty = _make_reddit_response([])
    with patch("requests.get", side_effect=[mock_resp, mock_empty]):
        result = ms._fetch_wsb_public_directional()

    assert result["total"] == 3
    assert result["bullish_count"] == 3
    assert result["bearish_count"] == 0
    assert result["source"] == "reddit_public"


def test_bearish_posts_classified_correctly():
    """Posts with bearish keywords score as bearish."""
    posts = [
        {"title": "Crash incoming — loaded up on puts, market is overvalued"},
        {"title": "Recession confirmed, dump everything, bearish"},
    ]
    mock_resp = _make_reddit_response(posts)
    mock_empty = _make_reddit_response([])
    with patch("requests.get", side_effect=[mock_resp, mock_empty]):
        result = ms._fetch_wsb_public_directional()

    assert result["bearish_count"] == 2
    assert result["bullish_count"] == 0


def test_neutral_posts_when_no_keywords():
    """Posts with no sentiment keywords are neutral."""
    posts = [
        {"title": "What does everyone think about TSLA earnings?"},
        {"title": "Sharing a portfolio update"},
    ]
    mock_resp = _make_reddit_response(posts)
    mock_empty = _make_reddit_response([])
    with patch("requests.get", side_effect=[mock_resp, mock_empty]):
        result = ms._fetch_wsb_public_directional()

    assert result["total"] == 2
    assert result["bullish_count"] == 0
    assert result["bearish_count"] == 0


def test_ticker_extraction():
    """$TICKER mentions are extracted from post titles."""
    posts = [{"title": "$AAPL calls are printing, also watching $NVDA breakout"}]
    mock_resp = _make_reddit_response(posts)
    mock_empty = _make_reddit_response([])
    with patch("requests.get", side_effect=[mock_resp, mock_empty]):
        result = ms._fetch_wsb_public_directional()

    assert result["total"] == 1
    tickers = result["posts"][0]["tickers"]
    assert "AAPL" in tickers
    assert "NVDA" in tickers


def test_http_error_returns_empty():
    """Non-200 status on both endpoints returns empty result, does not raise."""
    mock_err = MagicMock()
    mock_err.status_code = 503
    with patch("requests.get", return_value=mock_err):
        result = ms._fetch_wsb_public_directional()

    assert result["total"] == 0
    assert result["bullish_count"] == 0
    assert result["source"] == "reddit_public"


def test_network_exception_returns_empty():
    """Connection error on both endpoints returns empty, does not raise."""
    import requests as req
    with patch("requests.get", side_effect=req.exceptions.ConnectionError("proxy blocked")):
        result = ms._fetch_wsb_public_directional()

    assert result["total"] == 0
    assert result["source"] == "reddit_public"


def test_flair_contributes_to_sentiment():
    """Flair text (e.g. 'Bullish') should count toward keyword scoring."""
    # Post title is neutral, flair is 'Bullish' — should classify as bullish
    children = [{"data": {
        "title": "Check out this chart",
        "score": 200,
        "num_comments": 50,
        "link_flair_text": "Bullish",
        "upvote_ratio": 0.92,
    }}]
    payload = {"data": {"children": children}}
    mock = MagicMock()
    mock.status_code = 200
    mock.json.return_value = payload
    mock_empty = _make_reddit_response([])
    with patch("requests.get", side_effect=[mock, mock_empty]):
        result = ms._fetch_wsb_public_directional()

    assert result["bullish_count"] == 1


# ─────────────────────────────────────────────────────────────────────────────
# Tests: fetch_reddit_trading_sentiment integration (C-006 wiring)
# ─────────────────────────────────────────────────────────────────────────────

def test_directional_sentiment_available_when_posts_returned(tmp_path, monkeypatch):
    """directional_sentiment_available=True when WSB public returns posts."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()

    bullish_posts = [{"title": "NVDA yolo calls moon", "score": 1000}]
    mock_hot = _make_reddit_response(bullish_posts)
    mock_new = _make_reddit_response([])
    # ApeWisdom empty
    mock_ape = MagicMock()
    mock_ape.status_code = 200
    mock_ape.json.return_value = {"results": []}

    with patch("requests.get", side_effect=[mock_hot, mock_new, mock_ape]):
        result = ms.fetch_reddit_trading_sentiment()

    assert result["directional_sentiment_available"] is True
    assert "wsb_public" in result["subreddits"]


def test_directional_sentiment_false_when_no_posts(tmp_path, monkeypatch):
    """directional_sentiment_available=False when Reddit public returns nothing."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()

    mock_empty = _make_reddit_response([])
    mock_ape = MagicMock()
    mock_ape.status_code = 200
    mock_ape.json.return_value = {"results": []}

    with patch("requests.get", side_effect=[mock_empty, mock_empty, mock_ape]):
        result = ms.fetch_reddit_trading_sentiment()

    assert result["directional_sentiment_available"] is False
    assert result["wsb_extreme_bullish"] is False


def test_wsb_extreme_bullish_flag(tmp_path, monkeypatch):
    """wsb_extreme_bullish=True when bullish ratio >= 0.7."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()

    # 8 bullish posts, 2 bearish → 80% bullish > 0.7 threshold
    bullish = [{"title": f"yolo calls moon #{i}"} for i in range(8)]
    bearish = [{"title": f"crash puts dump #{i}"} for i in range(2)]
    mock_hot = _make_reddit_response(bullish + bearish)
    mock_new = _make_reddit_response([])
    mock_ape = MagicMock()
    mock_ape.status_code = 200
    mock_ape.json.return_value = {"results": []}

    with patch("requests.get", side_effect=[mock_hot, mock_new, mock_ape]):
        result = ms.fetch_reddit_trading_sentiment()

    assert result["wsb_extreme_bullish"] is True


def test_wsb_extreme_bullish_false_below_threshold(tmp_path, monkeypatch):
    """wsb_extreme_bullish=False when bullish ratio < 0.7."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()

    # 5 bullish, 5 bearish → 50% bullish < 0.7
    bullish = [{"title": "calls moon yolo"} for _ in range(5)]
    bearish = [{"title": "puts crash dump"} for _ in range(5)]
    mock_hot = _make_reddit_response(bullish + bearish)
    mock_new = _make_reddit_response([])
    mock_ape = MagicMock()
    mock_ape.status_code = 200
    mock_ape.json.return_value = {"results": []}

    with patch("requests.get", side_effect=[mock_hot, mock_new, mock_ape]):
        result = ms.fetch_reddit_trading_sentiment()

    assert result["wsb_extreme_bullish"] is False


def test_top_tickers_populated_from_wsb(tmp_path, monkeypatch):
    """top_tickers includes tickers from WSB posts."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()

    posts = [{"title": "$AAPL yolo calls moon", "score": 500}]
    mock_hot = _make_reddit_response(posts)
    mock_new = _make_reddit_response([])
    mock_ape = MagicMock()
    mock_ape.status_code = 200
    mock_ape.json.return_value = {"results": []}

    with patch("requests.get", side_effect=[mock_hot, mock_new, mock_ape]):
        result = ms.fetch_reddit_trading_sentiment()

    assert "AAPL" in result["top_tickers"]
    assert result["top_tickers"]["AAPL"] > 0


def test_no_tradestie_url_called(tmp_path, monkeypatch):
    """Tradestie endpoint is never called after C-006."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()

    mock_empty = _make_reddit_response([])
    mock_ape = MagicMock()
    mock_ape.status_code = 200
    mock_ape.json.return_value = {"results": []}

    called_urls = []

    def mock_get(url, **kwargs):
        called_urls.append(url)
        if "apewisdom" in url:
            return mock_ape
        return mock_empty

    with patch("requests.get", side_effect=mock_get):
        ms.fetch_reddit_trading_sentiment()

    assert not any("tradestie" in u for u in called_urls), (
        f"Tradestie URL unexpectedly called: {called_urls}"
    )
