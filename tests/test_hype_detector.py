import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))


@pytest.fixture(autouse=True)
def _isolated_hype_cache(tmp_path, monkeypatch):
    """Redirect the hype cache to a temp directory so tests don't read/write
    real cache files in data/. Without this, a cached result from one test
    (or a prior run) would short-circuit the assertions in another."""
    import hype_detector
    monkeypatch.setattr(hype_detector, "DATA_DIR", str(tmp_path))


def test_no_hype_returns_none():
    from hype_detector import assess_hype_risk
    result = assess_hype_risk("AAPL", 7.5)
    assert "hype_risk" in result
    assert "hedge_required" in result


def test_meme_watchlist_flag(tmp_path, monkeypatch):
    """If watchlist has narrative_risk=meme, hedge_required=True."""
    wl = {"symbols": {"FAKEMEME": {"narrative_risk": "meme"}}, "_additions": []}
    wl_path = tmp_path / "watchlist.json"
    wl_path.write_text(json.dumps(wl))
    import hype_detector
    monkeypatch.setattr(hype_detector, "WATCHLIST_PATH", str(wl_path))
    result = hype_detector.assess_hype_risk("FAKEMEME", 8.0)
    assert result["hedge_required"] is True


def test_wsb_spike_triggers_hedge():
    from hype_detector import assess_hype_risk
    reddit = {"weighted_mention_count": 15, "mention_24h": 8}
    result = assess_hype_risk("FAKEDOGE", 7.0, reddit_result=reddit)
    assert result["hedge_required"] is True


def test_graceful_on_bad_symbol():
    from hype_detector import assess_hype_risk
    result = assess_hype_risk("ZZZNOTTICKER99", 7.0)
    assert "hype_risk" in result  # doesn't raise
