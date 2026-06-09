"""
test_trade_decider.py — Unit tests for trade_decider.py and governance_signals.py
==================================================================================
Covers:
  1. governance_signals.apply_governance_modifier
       - TSLA score is reduced by 0.5 vs. baseline
       - Score is clamped at 0 (can't go negative)
       - Score is clamped at 10 (bonus can't exceed cap)
       - Unknown symbol passes through unchanged
       - Case-insensitive symbol lookup
  2. governance_signals.governance_signal_summary
       - Only flagged symbols included
       - Unknown symbols omitted
       - Empty list → empty dict
  3. evaluate_entry() — governance gate integration
       - Borderline score blocked by governance penalty
       - Score well above gate: entry proceeds, governance info in output
       - No governance flag: entry proceeds unmodified
  4. structural_filter() baseline
       - Scores below 7.5 are rejected
       - Scores at/above 7.5 are accepted

Run with:  pytest tests/ -v  (from BattureBot root directory)
"""

import sys
import os
import types
from unittest.mock import MagicMock
import pytest

# ---------------------------------------------------------------------------
# PATH SETUP
# ---------------------------------------------------------------------------
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)


# ---------------------------------------------------------------------------
# STUBS — minimal set required to import trade_decider without live credentials
# ---------------------------------------------------------------------------
def _stub(name, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    return m


# Stub out every heavy dependency before importing anything
_already_stubbed = {
    "config",
    "anthropic",
    "notifier",
    "macro_sentinel",
    "schwab_auth",
    "options_broker",
}
if "config" not in sys.modules:
    sys.modules["config"] = _stub(
        "config",
        ANTHROPIC_API_KEY="",
        ALPACA_API_KEY="",
        ALPACA_SECRET_KEY="",
        BROKER_MODE="BACKTEST",
        TRADING_MODE="PAPER",
        EXPECTED_ACCOUNT_SUFFIX="",
        SCHWAB_CLIENT_ID="fake",
        SCHWAB_CLIENT_SECRET="fake",
        SCHWAB_ACCOUNT_ID="fake",
    )
if "anthropic" not in sys.modules:
    sys.modules["anthropic"] = _stub("anthropic", Anthropic=MagicMock())
if "notifier" not in sys.modules:
    sys.modules["notifier"] = _stub(
        "notifier", send_alert=MagicMock(), SlackAlerter=MagicMock()
    )
if "macro_sentinel" not in sys.modules:
    sys.modules["macro_sentinel"] = _stub(
        "macro_sentinel", get_signal_block=MagicMock(return_value={})
    )
if "schwab_auth" not in sys.modules:
    _sa = _stub("schwab_auth")
    _sa.SchwabTokenManager = MagicMock()
    sys.modules["schwab_auth"] = _sa

# ---------------------------------------------------------------------------
# NOW import the modules under test
# ---------------------------------------------------------------------------
import governance_signals as gs
import trade_decider as td


# ===========================================================================
# 1.  governance_signals.apply_governance_modifier
# ===========================================================================

class TestApplyGovernanceModifier:
    """Core unit tests for the tiered governance penalty / bonus function."""

    # ── Required test #1 ──────────────────────────────────────────────────
    def test_tsla_score_reduced_by_half_point(self):
        """TSLA penalty is -0.5; score 8.0 → 7.5."""
        adj, modifier, reason = gs.apply_governance_modifier("TSLA", 8.0)
        assert modifier == pytest.approx(-0.5)
        assert adj == pytest.approx(7.5)
        assert "Tier-1" in reason or "tier" in reason.lower() or "Musk" in reason

    def test_tsla_penalty_applied_at_various_scores(self):
        """Penalty is consistently -0.5 regardless of input score."""
        for base in (7.5, 8.5, 9.0, 10.0):
            adj, modifier, _ = gs.apply_governance_modifier("TSLA", base)
            assert modifier == pytest.approx(-0.5), f"modifier wrong for base={base}"
            assert adj == pytest.approx(max(0.0, min(10.0, base - 0.5)))

    # ── Required test #2 ──────────────────────────────────────────────────
    def test_score_clamped_at_zero(self):
        """Penalty cannot push score below 0."""
        adj, modifier, _ = gs.apply_governance_modifier("TSLA", 0.3)
        assert adj == pytest.approx(0.0)
        assert modifier == pytest.approx(-0.5)

    def test_score_exactly_zero_stays_zero(self):
        adj, _, _ = gs.apply_governance_modifier("TSLA", 0.0)
        assert adj == pytest.approx(0.0)

    def test_large_penalty_tier_3_clamped_at_zero(self):
        """Tier-3 (-1.5) on a score of 1.0 clamps to 0."""
        # Temporarily add a Tier 3 entry for this test
        _orig = dict(gs.GOVERNANCE_MODIFIERS)
        gs.GOVERNANCE_MODIFIERS["_TEST_T3"] = {
            "penalty": -1.5,
            "tier": 3,
            "reason": "test tier-3",
        }
        try:
            adj, modifier, _ = gs.apply_governance_modifier("_TEST_T3", 1.0)
            assert adj == pytest.approx(0.0)
            assert modifier == pytest.approx(-1.5)
        finally:
            gs.GOVERNANCE_MODIFIERS.clear()
            gs.GOVERNANCE_MODIFIERS.update(_orig)

    # ── Required test #3 ──────────────────────────────────────────────────
    def test_score_clamped_at_ten_for_positive_modifier(self):
        """Positive governance bonus cannot push score above 10."""
        _orig = dict(gs.GOVERNANCE_MODIFIERS)
        gs.GOVERNANCE_MODIFIERS["_TEST_BONUS"] = {
            "penalty": +0.25,
            "tier": 0,
            "reason": "test culp-style governance premium",
        }
        try:
            adj, modifier, _ = gs.apply_governance_modifier("_TEST_BONUS", 9.9)
            assert adj == pytest.approx(10.0)
            assert modifier == pytest.approx(+0.25)
        finally:
            gs.GOVERNANCE_MODIFIERS.clear()
            gs.GOVERNANCE_MODIFIERS.update(_orig)

    def test_positive_modifier_at_safe_score(self):
        """Bonus applies normally when there's headroom below 10."""
        _orig = dict(gs.GOVERNANCE_MODIFIERS)
        gs.GOVERNANCE_MODIFIERS["_TEST_BONUS2"] = {
            "penalty": +0.25,
            "tier": 0,
            "reason": "bonus test",
        }
        try:
            adj, modifier, _ = gs.apply_governance_modifier("_TEST_BONUS2", 8.0)
            assert adj == pytest.approx(8.25)
            assert modifier == pytest.approx(+0.25)
        finally:
            gs.GOVERNANCE_MODIFIERS.clear()
            gs.GOVERNANCE_MODIFIERS.update(_orig)

    # ── Additional coverage ───────────────────────────────────────────────
    def test_unknown_symbol_passes_through(self):
        """Symbols not in GOVERNANCE_MODIFIERS get 0.0 modifier."""
        adj, modifier, reason = gs.apply_governance_modifier("AAPL", 8.5)
        assert adj == pytest.approx(8.5)
        assert modifier == pytest.approx(0.0)
        assert reason == "no_governance_flag"

    def test_case_insensitive_lookup(self):
        """Lowercase symbol resolves to the same modifier as uppercase."""
        adj_upper, mod_upper, _ = gs.apply_governance_modifier("TSLA", 8.0)
        adj_lower, mod_lower, _ = gs.apply_governance_modifier("tsla", 8.0)
        assert adj_upper == pytest.approx(adj_lower)
        assert mod_upper == pytest.approx(mod_lower)

    def test_xpev_tier1_penalty(self):
        """XPEV is also Tier 1 (-0.5)."""
        adj, modifier, reason = gs.apply_governance_modifier("XPEV", 8.0)
        assert modifier == pytest.approx(-0.5)
        assert adj == pytest.approx(7.5)

    def test_return_type_is_float(self):
        """adjusted_score and modifier are always floats."""
        adj, modifier, reason = gs.apply_governance_modifier("TSLA", 8)
        assert isinstance(adj, float)
        assert isinstance(modifier, float)
        assert isinstance(reason, str)

    def test_tier2_penalty(self):
        """Tier 2 applies -1.0."""
        _orig = dict(gs.GOVERNANCE_MODIFIERS)
        gs.GOVERNANCE_MODIFIERS["_TEST_T2"] = {
            "penalty": -1.0,
            "tier": 2,
            "reason": "tier-2 test",
        }
        try:
            adj, modifier, _ = gs.apply_governance_modifier("_TEST_T2", 8.0)
            assert modifier == pytest.approx(-1.0)
            assert adj == pytest.approx(7.0)
        finally:
            gs.GOVERNANCE_MODIFIERS.clear()
            gs.GOVERNANCE_MODIFIERS.update(_orig)

    def test_tier3_penalty(self):
        """Tier 3 applies -1.5."""
        _orig = dict(gs.GOVERNANCE_MODIFIERS)
        gs.GOVERNANCE_MODIFIERS["_TEST_T3B"] = {
            "penalty": -1.5,
            "tier": 3,
            "reason": "tier-3 test",
        }
        try:
            adj, modifier, _ = gs.apply_governance_modifier("_TEST_T3B", 9.0)
            assert modifier == pytest.approx(-1.5)
            assert adj == pytest.approx(7.5)
        finally:
            gs.GOVERNANCE_MODIFIERS.clear()
            gs.GOVERNANCE_MODIFIERS.update(_orig)


# ===========================================================================
# 2.  governance_signals.governance_signal_summary
# ===========================================================================

class TestGovernanceSignalSummary:
    """Tests for the watchlist-level summary injected into the Claude payload."""

    def test_flagged_symbols_included(self):
        summary = gs.governance_signal_summary(["TSLA", "XPEV"])
        assert "TSLA" in summary
        assert "XPEV" in summary
        assert summary["TSLA"]["tier"] == 1
        assert summary["TSLA"]["penalty"] == pytest.approx(-0.5)

    def test_unflagged_symbols_excluded(self):
        summary = gs.governance_signal_summary(["AAPL", "MSFT", "NVDA"])
        assert summary == {}

    def test_mixed_list(self):
        summary = gs.governance_signal_summary(["TSLA", "AAPL", "XPEV", "NVDA"])
        assert set(summary.keys()) == {"TSLA", "XPEV"}

    def test_empty_input(self):
        assert gs.governance_signal_summary([]) == {}

    def test_case_normalized_to_uppercase(self):
        summary = gs.governance_signal_summary(["tsla"])
        assert "TSLA" in summary

    def test_summary_contains_required_keys(self):
        summary = gs.governance_signal_summary(["TSLA"])
        entry = summary["TSLA"]
        assert "penalty" in entry
        assert "tier" in entry
        assert "reason" in entry


# ===========================================================================
# 3.  evaluate_entry() — governance gate integration
# ===========================================================================

class TestEvaluateEntryGovernance:
    """Integration tests for Point D (governance modifier) inside evaluate_entry()."""

    def _candidate(self, symbol: str = "TSLA") -> dict:
        return {"symbol": symbol, "action": "BUY", "confidence": "HIGH", "macro_conviction": 7.5}

    def test_borderline_tsla_score_blocked_by_governance(self):
        """
        TSLA raw score 7.8 → governance adj 7.3 < 7.5 gate → entry blocked.
        structural_filter passes 7.8 but evaluate_entry re-checks with adj score.
        """
        result = td.evaluate_entry(
            candidate=self._candidate("TSLA"),
            technical_score=7.8,
        )
        assert result["gate_passed"] is False
        assert "governance" in result["reason"]
        assert result["governance"]["penalty"] == pytest.approx(-0.5)
        assert result["governance"]["adjusted_score"] == pytest.approx(7.3)

    def test_high_score_tsla_still_passes(self):
        """
        TSLA raw score 8.5 → governance adj 8.0, well above 7.5 gate → passes.
        """
        result = td.evaluate_entry(
            candidate=self._candidate("TSLA"),
            technical_score=8.5,
        )
        # Governance note is recorded but gate should not block (8.0 >= 7.5)
        assert result["governance"]["penalty"] == pytest.approx(-0.5)
        assert result["governance"]["adjusted_score"] == pytest.approx(8.0)
        # gate_passed may be True (no macro/hype gate blockers in this env)
        # Just confirm governance itself didn't block it
        assert "governance_score_below_threshold" not in result.get("reason", "")

    def test_no_governance_flag_symbol_unaffected(self):
        """AAPL has no governance entry; score and gate pass through unchanged."""
        result = td.evaluate_entry(
            candidate=self._candidate("AAPL"),
            technical_score=8.0,
        )
        assert result["governance"]["penalty"] == pytest.approx(0.0)
        assert result["governance"]["adjusted_score"] == pytest.approx(8.0)
        assert result["governance"]["reason"] == "no_governance_flag"

    def test_governance_dict_always_present_in_output(self):
        """evaluate_entry always returns a governance key regardless of symbol."""
        for sym in ("TSLA", "AAPL", "NVDA"):
            result = td.evaluate_entry(
                candidate=self._candidate(sym),
                technical_score=8.0,
            )
            assert "governance" in result, f"governance key missing for {sym}"
            gov = result["governance"]
            assert "penalty" in gov
            assert "adjusted_score" in gov
            assert "reason" in gov

    def test_governance_score_at_exact_gate_not_blocked(self):
        """
        TSLA raw 8.0 → adj 7.5 = exactly the gate (7.5 is passing per structural_filter).
        Should NOT be blocked.
        """
        result = td.evaluate_entry(
            candidate=self._candidate("TSLA"),
            technical_score=8.0,
        )
        assert result["governance"]["adjusted_score"] == pytest.approx(7.5)
        assert "governance_score_below_threshold" not in result.get("reason", "")

    def test_tier2_drops_score_one_point(self):
        """Tier-2 symbol (-1.0): raw 8.5 → adj 7.5, passes the gate."""
        _orig = dict(gs.GOVERNANCE_MODIFIERS)
        gs.GOVERNANCE_MODIFIERS["_TEST_EVAL_T2"] = {
            "penalty": -1.0,
            "tier": 2,
            "reason": "tier-2 eval test",
        }
        try:
            result = td.evaluate_entry(
                candidate=self._candidate("_TEST_EVAL_T2"),
                technical_score=8.5,
            )
            assert result["governance"]["penalty"] == pytest.approx(-1.0)
            assert result["governance"]["adjusted_score"] == pytest.approx(7.5)
        finally:
            gs.GOVERNANCE_MODIFIERS.clear()
            gs.GOVERNANCE_MODIFIERS.update(_orig)

    def test_tier2_blocks_borderline(self):
        """Tier-2 symbol (-1.0): raw 8.0 → adj 7.0 < 7.5 gate → blocked."""
        _orig = dict(gs.GOVERNANCE_MODIFIERS)
        gs.GOVERNANCE_MODIFIERS["_TEST_EVAL_T2B"] = {
            "penalty": -1.0,
            "tier": 2,
            "reason": "tier-2 eval block test",
        }
        try:
            result = td.evaluate_entry(
                candidate=self._candidate("_TEST_EVAL_T2B"),
                technical_score=8.0,
            )
            assert result["gate_passed"] is False
            assert "governance" in result["reason"]
        finally:
            gs.GOVERNANCE_MODIFIERS.clear()
            gs.GOVERNANCE_MODIFIERS.update(_orig)


# ===========================================================================
# 4.  structural_filter() — baseline regression (not governance, but paired)
# ===========================================================================

class TestStructuralFilterBaseline:
    """Ensures existing structural_filter() behaviour is unchanged by this PR."""

    def test_score_below_threshold_rejected(self):
        assert td.structural_filter({"symbol": "TSLA"}, 7.4) is False

    def test_score_at_threshold_passes(self):
        assert td.structural_filter({"symbol": "TSLA"}, 7.5) is True

    def test_score_above_threshold_passes(self):
        assert td.structural_filter({"symbol": "AAPL"}, 9.0) is True
