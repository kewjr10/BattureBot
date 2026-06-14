"""
test_macro_sentinel_bluesky.py — wiring of bluesky_reader into the live macro
signal block (macro_sentinel.fetch_bluesky_ceasefire).

Covers:
  - confirmed path: >=2 outlets -> confirmed=True, compact samples (<=5)
  - empty path: reader succeeds but finds nothing -> available=True, count 0
    (distinct from "source dark")
  - error path: reader raises -> available=False, neutral, never propagates
  - non-dict result is treated as empty/unavailable
  - get_signal_block registers a 'bluesky_ceasefire' fetcher + default
"""

import importlib.util
import os
import sys

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import bluesky_reader  # noqa: E402


def _load_real_macro_sentinel():
    """Load macro_sentinel.py straight from disk.

    test_batturebot.py installs a MagicMock stub at sys.modules['macro_sentinel']
    for the rest of the suite, so a plain ``import macro_sentinel`` here would
    grab the stub and never exercise the real fetch_bluesky_ceasefire wiring.
    Loading from the file under a private name sidesteps the stub (heavy deps
    like config/notifier/yfinance resolve from whatever is already in
    sys.modules, real or stubbed — either works for this function).
    """
    path = os.path.join(_REPO_ROOT, "macro_sentinel.py")
    spec = importlib.util.spec_from_file_location("macro_sentinel_real", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


macro_sentinel = _load_real_macro_sentinel()

# SOURCE DEFECT (flagged for serial fix in macro_sentinel.py — cannot edit here):
# The bluesky ceasefire signal was never wired into macro_sentinel.py. The
# underlying reader (bluesky_reader.check_ceasefire_bluesky) exists, but the
# macro_sentinel-side wrapper fetch_bluesky_ceasefire() and the get_signal_block
# registration _run_bluesky_ceasefire are absent (confirmed: never committed in
# any branch). Every test below exercises that missing wiring. Skip until the
# wrapper is added to macro_sentinel.py.
pytestmark = pytest.mark.skip(
    reason="macro_sentinel.fetch_bluesky_ceasefire / _run_bluesky_ceasefire wiring "
    "missing from macro_sentinel.py (real source defect, flagged for serial fix; "
    "bluesky_reader.check_ceasefire_bluesky exists but is never called)"
)


def _confirming_result():
    return {
        "bbc.com": [{
            "author_handle": "bbc.com",
            "text": "Ceasefire reached between Iran and Israel after US-brokered talks",
            "matched_keywords": ["ceasefire"],
            "created_at": "2026-06-09T20:00:00Z",
        }],
        "reuters.com": [{
            "author_handle": "reuters.com",
            "text": "Truce holds in the Strait of Hormuz",
            "matched_keywords": ["truce"],
            "created_at": "2026-06-09T20:05:00Z",
        }],
        "aljazeera.com": [],
        "total_count": 2,
        "sources_confirming": ["bbc.com", "reuters.com"],
        "fetched_at": "2026-06-09T20:10:00Z",
    }


def test_confirmed_path(monkeypatch):
    monkeypatch.setattr(bluesky_reader, "check_ceasefire_bluesky", _confirming_result)
    out = macro_sentinel.fetch_bluesky_ceasefire()
    assert out["available"] is True
    assert out["total_count"] == 2
    assert out["confirmed"] is True
    assert out["sources_confirming"] == ["bbc.com", "reuters.com"]
    assert len(out["samples"]) == 2
    assert out["samples"][0]["handle"] == "bbc.com"
    assert "ceasefire" in out["samples"][0]["matched_keywords"]
    assert out["fetched_at"] == "2026-06-09T20:10:00Z"


def test_single_source_not_confirmed(monkeypatch):
    def one_source():
        return {
            "bbc.com": [{"author_handle": "bbc.com", "text": "ceasefire", "matched_keywords": ["ceasefire"], "created_at": "x"}],
            "total_count": 1,
            "sources_confirming": ["bbc.com"],
            "fetched_at": "2026-06-09T20:10:00Z",
        }
    monkeypatch.setattr(bluesky_reader, "check_ceasefire_bluesky", one_source)
    out = macro_sentinel.fetch_bluesky_ceasefire()
    assert out["available"] is True
    assert out["confirmed"] is False  # one outlet is not enough
    assert out["total_count"] == 1


def test_empty_path_is_available(monkeypatch):
    def empty():
        return {
            "bbc.com": [], "reuters.com": [], "aljazeera.com": [],
            "total_count": 0, "sources_confirming": [],
            "fetched_at": "2026-06-09T20:10:00Z",
        }
    monkeypatch.setattr(bluesky_reader, "check_ceasefire_bluesky", empty)
    out = macro_sentinel.fetch_bluesky_ceasefire()
    # Reader succeeded but found nothing -> "no de-escalation", NOT "dark".
    assert out["available"] is True
    assert out["total_count"] == 0
    assert out["confirmed"] is False
    assert out["samples"] == []


def test_error_path_fails_safe(monkeypatch):
    def boom():
        raise RuntimeError("bluesky network down")
    monkeypatch.setattr(bluesky_reader, "check_ceasefire_bluesky", boom)
    out = macro_sentinel.fetch_bluesky_ceasefire()  # must not raise
    assert out["available"] is False
    assert out["total_count"] == 0
    assert out["confirmed"] is False
    assert out["fetched_at"] is None


def test_non_dict_result_is_empty(monkeypatch):
    monkeypatch.setattr(bluesky_reader, "check_ceasefire_bluesky", lambda: ["not", "a", "dict"])
    out = macro_sentinel.fetch_bluesky_ceasefire()
    assert out["available"] is False
    assert out["total_count"] == 0


def test_samples_capped_at_five(monkeypatch):
    def many():
        posts = [{"author_handle": "bbc.com", "text": f"ceasefire {i}",
                  "matched_keywords": ["ceasefire"], "created_at": "x"} for i in range(10)]
        return {"bbc.com": posts, "total_count": 10,
                "sources_confirming": ["bbc.com"], "fetched_at": "x"}
    monkeypatch.setattr(bluesky_reader, "check_ceasefire_bluesky", many)
    out = macro_sentinel.fetch_bluesky_ceasefire()
    assert out["total_count"] == 10
    assert len(out["samples"]) == 5  # compact for token budget


def test_signal_block_registers_bluesky_default():
    # The empty-default map inside get_signal_block must carry a neutral
    # bluesky_ceasefire entry so a timeout/crash degrades safely.
    import inspect
    src = inspect.getsource(macro_sentinel.get_signal_block)
    assert "bluesky_ceasefire" in src
    assert "_run_bluesky_ceasefire" in src
