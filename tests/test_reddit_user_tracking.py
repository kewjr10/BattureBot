"""
Tests for monitored-user post tracking in data_sources/reddit_signal.

Covers:
  - THEOPERATOR_01 registered as a FOREX account (currency-pair extraction,
    OANDA notation, routed to the forex signal log; excluded from equity
    aggregation).
  - Forex pair extraction / OANDA mapping (_extract_forex_pairs).
  - The per-ticker source template excludes forex users.
  - _log_new_user_posts captures new in-window posts, dedups against the seen
    cache, and respects the age window -- for both equity and forex extractors.
  - The local OANDA-tradable mirror stays in sync with forex_bot.INSTRUMENTS.
"""
import os
import sys
import time

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from data_sources import reddit_signal as rs  # noqa: E402


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------
def test_theoperator_registered_as_forex():
    assert "THEOPERATOR_01" in rs._USER_PROFILES
    assert rs._USER_PROFILES["THEOPERATOR_01"].get("asset_class") == "forex"


def test_equity_user_still_present():
    cfg = rs._USER_PROFILES["Themarketanalyst"]
    assert cfg.get("asset_class", "equity") == "equity"
    assert cfg["source_key"] == "user_themarketanalyst"


def test_sources_template_excludes_forex_users():
    tmpl = rs._new_sources_template()
    for sub in rs._SUBREDDITS:
        assert sub in tmpl
    # equity users present, forex users absent
    assert "user_themarketanalyst" in tmpl
    assert "user_theoperator_01" not in tmpl
    assert all(v == 0 for v in tmpl.values())


# ---------------------------------------------------------------------------
# Forex pair extraction
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("text,expected", [
    ("Long EUR/USD into the print", {"EUR_USD"}),
    ("eur-usd looking heavy, also gbp/jpy", {"EUR_USD", "GBP_JPY"}),
    ("Bought EURUSD and USDJPY", {"EUR_USD", "USD_JPY"}),
    ("XAU/USD breakout, gold to the moon", {"XAU_USD"}),
    ("short USD/JPY", {"USD_JPY"}),
    ("USD/EUR mispriced", {"EUR_USD"}),          # inverse normalised to tradable
    ("silver squeeze incoming", {"XAG_USD"}),
    ("long XAU here", {"XAU_USD"}),
    ("AAPL and TSLA earnings", set()),            # equities -> no forex pairs
    ("just a normal sentence about the USD", set()),  # lone code -> no pair
])
def test_extract_forex_pairs(text, expected):
    assert set(rs._extract_forex_pairs(text, "")) == expected


def test_normalize_oanda_rejects_garbage():
    assert rs._normalize_oanda("FOO", "BAR") is None
    assert rs._normalize_oanda("USD", "USD") is None
    # valid pair not on our account still maps to OANDA format
    assert rs._normalize_oanda("GBP", "JPY") == "GBP_JPY"


def test_oanda_mirror_in_sync_with_forex_bot():
    try:
        from forex_bot import INSTRUMENTS
    except Exception:  # pragma: no cover - forex deps unavailable in this env
        pytest.skip("forex_bot import unavailable")
    assert rs._OANDA_TRADABLE == frozenset(i.oanda for i in INSTRUMENTS)


# ---------------------------------------------------------------------------
# New-post logging / dedup
# ---------------------------------------------------------------------------
def _post(pid, title, body="", sub="forex", age_h=1.0):
    return {
        "id": pid,
        "title": title,
        "selftext": body,
        "subreddit": sub,
        "created_utc": time.time() - age_h * 3600,
    }


def test_log_new_forex_posts_logs_pairs_and_dedups(monkeypatch):
    captured = []
    monkeypatch.setattr(
        rs, "_write_user_post_log",
        lambda u, sub, ts, syms, title, body, path, label="symbols": captured.append(
            (u, syms, label, path)
        ),
    )
    seen: dict = {}
    posts = [
        _post("t3_a", "Long EUR/USD", sub="Forex"),
        _post("t3_b", "XAU/USD breakout", sub="Gold"),
    ]
    added = rs._log_new_user_posts(
        "THEOPERATOR_01", posts, rs._extract_forex_pairs, seen,
        log_path=rs._FOREX_REDDIT_LOG, label="pairs",
    )
    assert added == 2
    assert len(captured) == 2
    assert captured[0][2] == "pairs"
    assert captured[0][3] == rs._FOREX_REDDIT_LOG
    eur = next(c for c in captured if "EUR_USD" in c[1])
    assert eur[1] == ["EUR_USD"]

    # Second call dedups via the seen cache.
    captured.clear()
    added2 = rs._log_new_user_posts(
        "THEOPERATOR_01", posts, rs._extract_forex_pairs, seen,
        log_path=rs._FOREX_REDDIT_LOG, label="pairs",
    )
    assert added2 == 0 and captured == []


def test_log_skips_old_posts_but_marks_seen(monkeypatch):
    captured = []
    monkeypatch.setattr(rs, "_write_user_post_log", lambda *a, **k: captured.append(a))
    seen: dict = {}
    old = _post("t3_old", "EUR/USD last week", age_h=rs._MAX_POST_AGE_HOURS + 5)
    added = rs._log_new_user_posts(
        "THEOPERATOR_01", [old], rs._extract_forex_pairs, seen, label="pairs",
    )
    assert added == 1            # recorded so not re-evaluated
    assert captured == []        # but not logged (out of window)
    assert "t3_old" in seen["THEOPERATOR_01"]


def test_equity_extractor_still_works(monkeypatch):
    captured = []
    monkeypatch.setattr(
        rs, "_write_user_post_log",
        lambda u, sub, ts, syms, title, body, path, label="symbols": captured.append(
            (syms, label)
        ),
    )
    seen: dict = {}
    universe = frozenset({"AAPL"})
    posts = [_post("t3_e", "$AAPL breakout DD", sub="stocks")]
    added = rs._log_new_user_posts(
        "Themarketanalyst", posts,
        lambda t, b: rs._extract_tickers(t, b, universe), seen,
        log_path=rs._USER_POST_LOG, label="tickers",
    )
    assert added == 1
    assert captured[0] == (["AAPL"], "tickers")
