"""
test_macro_scorer.py — Macro thesis confidence scoring layer tests.

Original six required behaviours:
  1. test_score_range            — score is always clamped to [0, max_score]
  2. test_noise_dip_no_exit      — noise_dip_flag does NOT trigger exit path
  3. test_user_override_ceasefire — manual ceasefire override drops score by 2.0
  4. test_cache_ttl              — cached score returned within TTL, recomputed after
  5. test_missing_data_source    — EIA fetch failure uses cached value, no crash
  6. test_thesis_not_found       — unknown thesis returns {score: None, gate: False}

Refinement-pass additions:
  7. test_ceasefire_iranian_plus_two_majors_confirms
  8. test_ceasefire_four_majors_alone_confirms
  9. test_ceasefire_truth_social_alone_zero
 10. test_ceasefire_manual_override
 11. test_noise_dip_uses_ais_firms_as_ground_truth
 12. test_size_modifier_scales_to_entry_threshold

Social tracker:
 13. test_social_tracker_add_and_record
 14. test_social_tracker_credibility_floor_and_asymmetric
"""

import json
import os
import sys
import time
import types
import importlib
from unittest.mock import patch, MagicMock

import pytest


# ---------------------------------------------------------------------------
# Path + module stubs (must run before macro_scorer / trade_decider imports)
# ---------------------------------------------------------------------------
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)


def _stub_modules():
    cfg = types.ModuleType("config")
    cfg.EIA_API_KEY = "fake-eia-key"
    cfg.FRED_API_KEY = "fake-fred-key"
    cfg.FIRMS_API_KEY = "fake-firms-key"
    cfg.FINNHUB_API_KEY = ""
    cfg.REDDIT_CLIENT_ID = ""
    cfg.REDDIT_CLIENT_SECRET = ""
    cfg.REDDIT_USER_AGENT = ""
    cfg.REDDIT_SUBREDDITS = []
    cfg.MACRO_RISK_HALT = 65
    cfg.MACRO_RISK_CLOSE = 85
    cfg.AIS_API_KEY = ""
    cfg.ADSB_API_KEY = ""
    cfg.ACLED_EMAIL = ""
    cfg.ACLED_PASSWORD = ""
    cfg.CLOUDFLARE_API_TOKEN = ""
    cfg.UNUSUAL_WHALES_API_KEY = ""
    cfg.ANTHROPIC_API_KEY = ""
    sys.modules["config"] = cfg

    sentinel = types.ModuleType("macro_sentinel")
    sys.modules["macro_sentinel"] = sentinel

    notifier = types.ModuleType("notifier")
    notifier.SlackAlerter = type("SlackAlerter", (), {})
    notifier.send_alert = lambda *_a, **_k: None
    sys.modules["notifier"] = notifier


_stub_modules()

import macro_scorer  # noqa: E402
import trade_decider  # noqa: E402
import social_tracker  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures — isolated tmp paths + Hormuz thesis fixture (now 9 criteria)
# ---------------------------------------------------------------------------
HORMUZ_THESIS = {
    "_comment": "test fixture",
    "hormuz_structural": {
        "description": "test",
        "instruments": ["USO", "XLE"],
        "entry_threshold": 8.0,
        "exit_threshold": 5.0,
        "max_duration_days": 365,
        "scoring_criteria": [
            {"name": "ais_tanker_transit",       "tier": 1, "weight": 2.5, "fetch_source": "ais:hormuz_corridor",            "condition": "..."},
            {"name": "firms_refinery_activity",  "tier": 1, "weight": 2.0, "fetch_source": "firms:gulf_refineries",          "condition": "..."},
            {"name": "maritime_insurance_drop",  "tier": 1, "weight": 2.0, "fetch_source": "maritime_insurance:bdti_proxy",  "condition": "..."},
            {"name": "brent_above_80",           "tier": 2, "weight": 2.0, "fetch_source": "yfinance:BZ=F",                  "condition": "close > 80"},
            {"name": "spr_drawdown_active",      "tier": 2, "weight": 1.5, "fetch_source": "eia:PET.WCSSTUS1.W",              "condition": "value < 250000"},
            {"name": "hormuz_conflict_intensity","tier": 2, "weight": 2.0, "fetch_source": "gdelt:query",                    "condition": "..."},
            {"name": "uso_trend_intact",         "tier": 2, "weight": 1.5, "fetch_source": "yfinance:USO",                   "condition": "close > ema50"},
            {"name": "xle_trend_intact",         "tier": 2, "weight": 1.0, "fetch_source": "yfinance:XLE",                   "condition": "close > ema50"},
            {"name": "no_verified_ceasefire",    "tier": 2, "weight": 2.0, "fetch_source": "ceasefire_algorithm",            "condition": "ceasefire_score < 2.0"},
        ],
    },
}
EXPECTED_MAX = 16.5  # sum of all weights


CEASEFIRE_SOURCES = {
    "hormuz_structural": {
        "ttl_seconds": 3600,
        "confirmation_threshold": 2.0,
        "query_terms": ["ceasefire"],
        "context_terms": ["Iran"],
        "category_caps": {
            "iranian_state": 1.0,
            "major_outlet": 2.0,
            "social": 0.5,
            "political_statement": 0.0,
        },
        "sources": [
            {"name": "IRNA",     "tier": 2, "category": "iranian_state",       "weight": 1.0, "platform": "gdelt_domain", "domain": "irna.ir"},
            {"name": "PressTV",  "tier": 2, "category": "iranian_state",       "weight": 1.0, "platform": "gdelt_domain", "domain": "presstv.ir"},
            {"name": "Tasnim",   "tier": 2, "category": "iranian_state",       "weight": 1.0, "platform": "gdelt_domain", "domain": "tasnimnews.com"},
            {"name": "FarsNews", "tier": 2, "category": "iranian_state",       "weight": 1.0, "platform": "gdelt_domain", "domain": "farsnews.ir"},
            {"name": "AlJazeera","tier": 2, "category": "major_outlet",        "weight": 0.5, "platform": "gdelt_domain", "domain": "aljazeera.com"},
            {"name": "BBC",      "tier": 2, "category": "major_outlet",        "weight": 0.5, "platform": "gdelt_domain", "domain": "bbc.co.uk"},
            {"name": "NYT",      "tier": 2, "category": "major_outlet",        "weight": 0.5, "platform": "gdelt_domain", "domain": "nytimes.com"},
            {"name": "WSJ",      "tier": 2, "category": "major_outlet",        "weight": 0.5, "platform": "gdelt_domain", "domain": "wsj.com"},
            {"name": "TruthSocial","tier": 4, "category": "political_statement","weight": 0.0, "platform": "external"},
        ],
        "social_lookup": {
            "sector": "geopolitics",
            "max_contribution": 0.5,
            "per_account_max": 0.25,
        },
    }
}


@pytest.fixture
def isolated_paths(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    paths = {
        "theses":         data_dir / "macro_theses.json",
        "overrides":      data_dir / "macro_overrides.json",
        "cache":          data_dir / "macro_score_cache.json",
        "price_history":  data_dir / "macro_price_history.json",
        "cf_sources":     data_dir / "ceasefire_sources.json",
        "cf_cache":       data_dir / "ceasefire_cache.json",
        "firms_cache":    data_dir / "firms_cache.json",
        "ais_cache":      data_dir / "ais_cache.json",
        "social":         data_dir / "social_accounts.json",
    }
    paths["theses"].write_text(json.dumps(HORMUZ_THESIS))
    paths["overrides"].write_text(json.dumps({
        "hormuz_structural": {
            "ceasefire_manual_override": None,
            "social_tier_confirmations": [],
        }
    }))
    paths["cf_sources"].write_text(json.dumps(CEASEFIRE_SOURCES))
    paths["social"].write_text(json.dumps([]))

    monkeypatch.setattr(macro_scorer, "THESES_PATH", str(paths["theses"]))
    monkeypatch.setattr(macro_scorer, "OVERRIDES_PATH", str(paths["overrides"]))
    monkeypatch.setattr(macro_scorer, "SCORE_CACHE_PATH", str(paths["cache"]))
    monkeypatch.setattr(macro_scorer, "PRICE_HISTORY_PATH", str(paths["price_history"]))
    monkeypatch.setattr(macro_scorer, "CEASEFIRE_SOURCES_PATH", str(paths["cf_sources"]))
    monkeypatch.setattr(macro_scorer, "CEASEFIRE_CACHE_PATH", str(paths["cf_cache"]))
    monkeypatch.setattr(macro_scorer, "FIRMS_CACHE_PATH", str(paths["firms_cache"]))
    monkeypatch.setattr(macro_scorer, "AIS_CACHE_PATH", str(paths["ais_cache"]))
    monkeypatch.setattr(social_tracker, "ACCOUNTS_PATH", str(paths["social"]))

    yield paths


# ---------------------------------------------------------------------------
# Helper context managers
# ---------------------------------------------------------------------------
def _patches_all_passing(ceasefire_score=0.0):
    """Every criterion passing -> raw score = 16.5."""
    return [
        patch.object(macro_scorer, "_fetch_yfinance_close",
                     side_effect=lambda symbol, **_: {
                         "BZ=F": (95.0, None, True),
                         "USO":  (100.0, 80.0, True),
                         "XLE":  (95.0, 85.0, True),
                     }[symbol]),
        patch.object(macro_scorer, "_fetch_eia_spr_inventory",
                     return_value=(200000.0, True)),
        patch.object(macro_scorer, "_fetch_gdelt_conflict_count",
                     return_value=(500, True)),
        patch.object(macro_scorer, "_fetch_ais_transit",
                     return_value=({
                         "mode": "tanker_basket_proxy",
                         "basket_close": 25.0,
                         "basket_30d_mean": 20.0,
                         "disruption_active": True,
                     }, True)),
        patch.object(macro_scorer, "_fetch_firms_refinery_count",
                     return_value=({
                         "total_count": 5,
                         "by_bbox": {"a": 2, "b": 2, "c": 1},
                         "baseline_90d_mean": 30.0,
                         "activity_suppressed": True,
                     }, True)),
        patch.object(macro_scorer, "_fetch_maritime_insurance",
                     return_value=({
                         "mode": "tanker_basket_proxy",
                         "avg_wow_change": 0.05,  # rates rising — premium intact
                         "premium_collapsing": False,
                     }, True)),
        patch.object(macro_scorer, "check_ceasefire_score",
                     return_value={
                         "score": ceasefire_score,
                         "threshold": 2.0,
                         "confirmed": ceasefire_score >= 2.0,
                         "by_category": {},
                         "manual_override": None,
                         "sources_checked": 8,
                         "sources_confirming": [],
                         "from_cache": False,
                         "timestamp": "x",
                         "thesis_key": "hormuz_structural",
                     }),
    ]


def _patches_all_failing():
    """Everything except the no_verified_ceasefire (which depends on ceasefire_score)."""
    return [
        patch.object(macro_scorer, "_fetch_yfinance_close",
                     side_effect=lambda symbol, **_: {
                         "BZ=F": (60.0, None, True),
                         "USO":  (60.0, 80.0, True),
                         "XLE":  (60.0, 85.0, True),
                     }[symbol]),
        patch.object(macro_scorer, "_fetch_eia_spr_inventory",
                     return_value=(400000.0, True)),
        patch.object(macro_scorer, "_fetch_gdelt_conflict_count",
                     return_value=(10, True)),
        patch.object(macro_scorer, "_fetch_ais_transit",
                     return_value=({"disruption_active": False}, True)),
        patch.object(macro_scorer, "_fetch_firms_refinery_count",
                     return_value=({"activity_suppressed": False, "total_count": 50}, True)),
        patch.object(macro_scorer, "_fetch_maritime_insurance",
                     return_value=({"premium_collapsing": True, "avg_wow_change": -0.30}, True)),
        patch.object(macro_scorer, "check_ceasefire_score",
                     return_value={
                         "score": 0.0,
                         "threshold": 2.0,
                         "confirmed": False,
                         "by_category": {},
                         "manual_override": None,
                     }),
    ]


def _ctx(patches):
    """Enter every patch in `patches` as one nested context."""
    class _Multi:
        def __enter__(self):
            for p in patches:
                p.__enter__()
            return self
        def __exit__(self, *a):
            for p in reversed(patches):
                p.__exit__(*a)
    return _Multi()


# ---------------------------------------------------------------------------
# 1. score is always within [0, max_score]
# ---------------------------------------------------------------------------
def test_score_range(isolated_paths):
    with _ctx(_patches_all_passing(ceasefire_score=0.0)):
        result = macro_scorer.compute_macro_score("hormuz_structural", force_refresh=True)
    assert result["score"] is not None
    assert 0.0 <= result["score"] <= result["max_score"]
    assert result["max_score"] == pytest.approx(EXPECTED_MAX, abs=0.01)
    assert result["score"] == pytest.approx(EXPECTED_MAX, abs=0.01)
    assert result["gate"] is True
    assert result["size_modifier"] == 1.0

    with _ctx(_patches_all_failing()):
        low = macro_scorer.compute_macro_score("hormuz_structural", force_refresh=True)
    assert 0.0 <= low["score"] <= low["max_score"]
    # Only the ceasefire criterion fires (score 0 < 2.0 -> intact, contributes 2.0)
    assert low["score"] == pytest.approx(2.0, abs=0.01)
    assert low["gate"] is False
    assert low["size_modifier"] == 0.0


# ---------------------------------------------------------------------------
# 2. noise_dip_flag does NOT trigger exit path  (now ops-driven)
# ---------------------------------------------------------------------------
def test_noise_dip_no_exit(isolated_paths):
    """
    USO dumps -13% on a ceasefire rumour. AIS and FIRMS are unchanged.
    noise_dip_flag must fire, gate must remain open, and apply_macro_gate
    must not produce any exit-signal field.
    """
    # Phase 1 — pre-dump: USO=100, score=16.5
    with _ctx(_patches_all_passing(ceasefire_score=0.0)):
        prior = macro_scorer.compute_macro_score("hormuz_structural", force_refresh=True)
    assert prior["score"] == pytest.approx(EXPECTED_MAX, abs=0.01)
    assert prior["noise_dip_flag"] is False

    # Phase 2 — fake-ceasefire dump: USO=87 (still > 80 EMA50). AIS+FIRMS intact.
    after_patches = _patches_all_passing(ceasefire_score=0.0)
    after_patches[0] = patch.object(macro_scorer, "_fetch_yfinance_close",
                                    side_effect=lambda symbol, **_: {
                                        "BZ=F": (95.0, None, True),
                                        "USO":  (87.0, 80.0, True),  # -13%
                                        "XLE":  (95.0, 85.0, True),
                                    }[symbol])
    with _ctx(after_patches):
        after = macro_scorer.compute_macro_score("hormuz_structural", force_refresh=True)

    assert after["score"] == pytest.approx(EXPECTED_MAX, abs=0.01)
    assert after["noise_dip_flag"] is True
    assert after["gate"] is True

    watchlist_entry = {"entry_thesis": "hormuz_structural"}
    candidate = {"symbol": "USO", "action": "BUY"}
    gate_decision = trade_decider.apply_macro_gate(
        candidate, watchlist_entry=watchlist_entry, technical_score=8.0
    )
    assert gate_decision["gate_passed"] is True
    assert gate_decision["noise_dip_flag"] is True
    assert "exit_signal" not in gate_decision


# ---------------------------------------------------------------------------
# 3. manual ceasefire override flips the criterion -> score drops by 2.0
# ---------------------------------------------------------------------------
def test_user_override_ceasefire(isolated_paths):
    with _ctx(_patches_all_passing(ceasefire_score=0.0)):
        before = macro_scorer.compute_macro_score("hormuz_structural", force_refresh=True)
    assert before["score"] == pytest.approx(EXPECTED_MAX, abs=0.01)

    # Coordinator hard-confirms a ceasefire via manual override.
    isolated_paths["overrides"].write_text(json.dumps({
        "hormuz_structural": {
            "ceasefire_manual_override": True,
            "social_tier_confirmations": [],
        }
    }))

    # The ceasefire-algorithm fetch is now mocked to return confirmed=True
    # (because the manual override forces it). Simulate that.
    patches = _patches_all_passing(ceasefire_score=2.0)  # confirmed
    patches[-1] = patch.object(macro_scorer, "check_ceasefire_score",
                               return_value={
                                   "score": 2.0,
                                   "threshold": 2.0,
                                   "confirmed": True,
                                   "by_category": {},
                                   "manual_override": True,
                               })
    with _ctx(patches):
        after = macro_scorer.compute_macro_score("hormuz_structural", force_refresh=True)
    assert (before["score"] - after["score"]) == pytest.approx(2.0, abs=0.01)


# ---------------------------------------------------------------------------
# 4. cache TTL — hit within, recompute after
# ---------------------------------------------------------------------------
def test_cache_ttl(isolated_paths):
    with _ctx(_patches_all_passing(ceasefire_score=0.0)):
        first = macro_scorer.compute_macro_score("hormuz_structural", force_refresh=True)
    assert first.get("from_cache") is not True

    # Within TTL: cache returns without invoking fetchers.
    with patch.object(macro_scorer, "_fetch_yfinance_close",
                      side_effect=AssertionError("must not be called within TTL")):
        cached = macro_scorer.compute_macro_score("hormuz_structural")
    assert cached.get("from_cache") is True
    assert cached["score"] == pytest.approx(first["score"], abs=0.01)

    # Expire the cache and rescore.
    cache = json.loads(isolated_paths["cache"].read_text())
    cache["hormuz_structural"]["cached_at"] = time.time() - (
        macro_scorer.SCORE_CACHE_TTL_SECONDS + 60
    )
    isolated_paths["cache"].write_text(json.dumps(cache, default=str))

    with _ctx(_patches_all_failing()):
        fresh = macro_scorer.compute_macro_score("hormuz_structural")
    assert fresh.get("from_cache") is not True
    # Only the ceasefire criterion contributes -> 2.0
    assert fresh["score"] == pytest.approx(2.0, abs=0.01)


# ---------------------------------------------------------------------------
# 5. missing data source — fetcher failure uses cached value, no crash
# ---------------------------------------------------------------------------
def test_missing_data_source(isolated_paths):
    with _ctx(_patches_all_passing(ceasefire_score=0.0)):
        good = macro_scorer.compute_macro_score("hormuz_structural", force_refresh=True)
    assert good["score"] == pytest.approx(EXPECTED_MAX, abs=0.01)
    assert good["stale"] is False

    patches = _patches_all_passing(ceasefire_score=0.0)
    patches[1] = patch.object(macro_scorer, "_fetch_eia_spr_inventory",
                              return_value=(None, False))
    with _ctx(patches):
        result = macro_scorer.compute_macro_score("hormuz_structural", force_refresh=True)
    assert result["score"] is not None
    assert result["stale"] is True
    spr = next(c for c in result["criteria_breakdown"] if c["name"] == "spr_drawdown_active")
    assert spr["stale"] is True
    assert spr["contribution"] == pytest.approx(1.5, abs=0.01)
    assert result["score"] == pytest.approx(good["score"], abs=0.01)


# ---------------------------------------------------------------------------
# 6. thesis_not_found — sentinel response, no exception
# ---------------------------------------------------------------------------
def test_thesis_not_found(isolated_paths):
    result = macro_scorer.compute_macro_score("does_not_exist", force_refresh=True)
    assert result["score"] is None
    assert result["gate"] is False
    assert result.get("error") == "thesis_not_found"

    decision = trade_decider.apply_macro_gate(
        {"symbol": "USO"},
        watchlist_entry={"entry_thesis": "does_not_exist"},
        technical_score=8.0,
    )
    assert decision["gate_passed"] is True
    assert decision["macro_score"] is None
    assert decision["macro_size_modifier"] == 1.0


# ---------------------------------------------------------------------------
# 7. Ceasefire algorithm — Iranian state + 2 majors = 2.0 (confirmed)
# ---------------------------------------------------------------------------
def test_ceasefire_iranian_plus_two_majors_confirms(isolated_paths):
    """IRNA (1.0) + BBC (0.5) + NYT (0.5) = 2.0 -> confirmed."""
    confirming = {"irna.ir", "bbc.co.uk", "nytimes.com"}
    with patch.object(
        macro_scorer, "_gdelt_domain_confirms_ceasefire",
        side_effect=lambda domain, *a, **k: domain in confirming,
    ):
        result = macro_scorer.check_ceasefire_score("hormuz_structural", force_refresh=True)
    assert result["confirmed"] is True
    assert result["score"] == pytest.approx(2.0, abs=0.01)
    assert "IRNA" in result["sources_confirming"]
    # iranian_state capped at 1.0, major_outlet capped at 2.0.
    assert result["by_category"]["iranian_state"] == pytest.approx(1.0, abs=0.01)
    assert result["by_category"]["major_outlet"] == pytest.approx(1.0, abs=0.01)


# ---------------------------------------------------------------------------
# 8. Four major outlets alone = 2.0 (confirmed)
# ---------------------------------------------------------------------------
def test_ceasefire_four_majors_alone_confirms(isolated_paths):
    confirming = {"aljazeera.com", "bbc.co.uk", "nytimes.com", "wsj.com"}
    with patch.object(
        macro_scorer, "_gdelt_domain_confirms_ceasefire",
        side_effect=lambda domain, *a, **k: domain in confirming,
    ):
        result = macro_scorer.check_ceasefire_score("hormuz_structural", force_refresh=True)
    assert result["confirmed"] is True
    assert result["score"] == pytest.approx(2.0, abs=0.01)
    assert result["by_category"]["major_outlet"] == pytest.approx(2.0, abs=0.01)


# ---------------------------------------------------------------------------
# 9. Truth Social alone -> 0 (it has weight 0 and is not GDELT-fetched)
# ---------------------------------------------------------------------------
def test_ceasefire_truth_social_alone_zero(isolated_paths):
    """No confirming GDELT sources -> score 0 regardless of Truth Social noise."""
    with patch.object(macro_scorer, "_gdelt_domain_confirms_ceasefire", return_value=False):
        result = macro_scorer.check_ceasefire_score("hormuz_structural", force_refresh=True)
    assert result["score"] == pytest.approx(0.0, abs=0.01)
    assert result["confirmed"] is False
    # Even if 100 unilateral statements happen, no GDELT-domain confirmations
    # means the algorithmic score remains zero. That is precisely the design.


# ---------------------------------------------------------------------------
# 10. Manual override flips the algorithm's result
# ---------------------------------------------------------------------------
def test_ceasefire_manual_override(isolated_paths):
    # Algorithm would score 0 (no GDELT confirmations) — override forces confirmed.
    isolated_paths["overrides"].write_text(json.dumps({
        "hormuz_structural": {
            "ceasefire_manual_override": True,
            "social_tier_confirmations": [],
        }
    }))
    with patch.object(macro_scorer, "_gdelt_domain_confirms_ceasefire", return_value=False):
        result = macro_scorer.check_ceasefire_score("hormuz_structural", force_refresh=True)
    assert result["confirmed"] is True
    assert result["manual_override"] is True

    # And the inverse — override forces NOT confirmed even if GDELT says yes.
    isolated_paths["overrides"].write_text(json.dumps({
        "hormuz_structural": {
            "ceasefire_manual_override": False,
            "social_tier_confirmations": [],
        }
    }))
    with patch.object(macro_scorer, "_gdelt_domain_confirms_ceasefire", return_value=True):
        result = macro_scorer.check_ceasefire_score("hormuz_structural", force_refresh=True)
    assert result["confirmed"] is False


# ---------------------------------------------------------------------------
# 11. Noise-dip uses AIS+FIRMS as ground truth, not raw score-stability alone
# ---------------------------------------------------------------------------
def test_noise_dip_uses_ais_firms_as_ground_truth(isolated_paths):
    """
    If AIS and FIRMS *both* flip to failing (operations have actually changed)
    even a small price wobble is NOT a noise_dip — the thesis really is breaking.
    """
    # Establish a healthy prior state.
    with _ctx(_patches_all_passing(ceasefire_score=0.0)):
        macro_scorer.compute_macro_score("hormuz_structural", force_refresh=True)

    # Now operations actually change: AIS shows traffic returning, FIRMS shows
    # refineries back online. USO dumps -7%. Real thesis break.
    patches = _patches_all_passing(ceasefire_score=0.0)
    patches[0] = patch.object(macro_scorer, "_fetch_yfinance_close",
                              side_effect=lambda symbol, **_: {
                                  "BZ=F": (95.0, None, True),
                                  "USO":  (93.0, 80.0, True),  # -7%, still > ema50
                                  "XLE":  (95.0, 85.0, True),
                              }[symbol])
    patches[3] = patch.object(macro_scorer, "_fetch_ais_transit",
                              return_value=({"disruption_active": False}, True))
    patches[4] = patch.object(macro_scorer, "_fetch_firms_refinery_count",
                              return_value=({"activity_suppressed": False, "total_count": 60}, True))
    with _ctx(patches):
        result = macro_scorer.compute_macro_score("hormuz_structural", force_refresh=True)
    assert result["noise_dip_flag"] is False, \
        "Ops criteria flipped to failing — this is a real thesis break, not noise"


# ---------------------------------------------------------------------------
# 12. size_modifier scales with the thesis entry_threshold
# ---------------------------------------------------------------------------
def test_size_modifier_scales_to_entry_threshold():
    # With entry_threshold=8.0 (Hormuz):
    #   16.5 (max) -> 1.0    (well above 1.6 * 8 = 12.8)
    #   12.8       -> 1.0
    #   10.0       -> 0.75   (above 1.2 * 8 = 9.6)
    #    8.0       -> 0.5    (just at gate)
    #    7.9       -> 0.0
    assert macro_scorer.size_modifier_for_score(16.5, entry_threshold=8.0) == 1.0
    assert macro_scorer.size_modifier_for_score(12.8, entry_threshold=8.0) == 1.0
    assert macro_scorer.size_modifier_for_score(10.0, entry_threshold=8.0) == 0.75
    assert macro_scorer.size_modifier_for_score(8.0,  entry_threshold=8.0) == 0.5
    assert macro_scorer.size_modifier_for_score(7.9,  entry_threshold=8.0) == 0.0

    # Legacy 0-10 brackets still work when entry_threshold is None.
    assert macro_scorer.size_modifier_for_score(10.0) == 1.0
    assert macro_scorer.size_modifier_for_score(6.5)  == 0.75
    assert macro_scorer.size_modifier_for_score(5.0)  == 0.5
    assert macro_scorer.size_modifier_for_score(4.0)  == 0.0


# ---------------------------------------------------------------------------
# 13. social_tracker.add_account + record_signal happy path
# ---------------------------------------------------------------------------
def test_social_tracker_add_and_record(isolated_paths):
    rec = social_tracker.add_account(
        "@test_journo", "bluesky", ["oil", "geopolitics"], notes="test fixture"
    )
    assert rec["credibility_scores"]["oil"] == social_tracker.STARTING_CREDIBILITY
    assert social_tracker.get_account_weight("@test_journo", "oil") == 0.25
    assert social_tracker.get_account_weight("@unknown", "oil") == 0.0

    # Verified outcome bumps +0.05.
    social_tracker.record_signal(
        "@test_journo", "Iran closing Hormuz", "hormuz_structural",
        sector="geopolitics", outcome="verified",
    )
    assert social_tracker.get_account_weight("@test_journo", "geopolitics") == \
        pytest.approx(0.30, abs=0.001)

    # Sector scores are independent.
    assert social_tracker.get_account_weight("@test_journo", "oil") == 0.25


# ---------------------------------------------------------------------------
# 14. Asymmetric scoring + floor (refuted costs more than verified earns)
# ---------------------------------------------------------------------------
def test_social_tracker_credibility_floor_and_asymmetric(isolated_paths):
    social_tracker.add_account("@bad_source", "bluesky", ["geopolitics"])
    # Start at 0.25. Five refutations: 0.25 - 5*0.10 = -0.25 -> clamped at floor (0.0).
    for _ in range(5):
        social_tracker.record_signal(
            "@bad_source", "wrong claim", "hormuz_structural",
            sector="geopolitics", outcome="refuted",
        )
    assert social_tracker.get_account_weight("@bad_source", "geopolitics") == 0.0
    # Below ACTIVE_THRESHOLD -> not returned by get_active_accounts.
    actives = social_tracker.get_active_accounts("geopolitics")
    assert all(r["handle"] != "@bad_source" for r in actives)

    # One verified bump: 0.0 + 0.05 = 0.05 (still below active threshold).
    social_tracker.record_signal(
        "@bad_source", "right claim", "hormuz_structural",
        sector="geopolitics", outcome="verified",
    )
    assert social_tracker.get_account_weight("@bad_source", "geopolitics") == \
        pytest.approx(0.05, abs=0.001)
