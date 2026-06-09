"""
governance_signals.py — CEO / corporate governance risk modifier for the scoring stack.

Applies a tiered penalty (or bonus) to the base 6-signal technical score *after* it is
computed by SignalScorer in swing_trading_bot_v2.py. Integrated via evaluate_entry() in
trade_decider.py (Point D) so the adjusted score propagates through the macro gate decision
and appears in the Claude payload.

Tier system
-----------
Tier 1 (-0.5): Aggressive/eccentric CEO with mixed execution track record.
               Known for impulsive communication, policy-driven price risk, brand volatility.
               Characteristic: CEO actions directly move stock price, often adversely.
Tier 2 (-1.0): Material governance concerns — dual-class shares, poor board independence,
               history of misleading guidance, related-party transactions.
               Characteristic: structural governance deficits that inflate tail risk.
Tier 3 (-1.5): Active regulatory or legal issues, ongoing SEC investigations, or consent
               decree involving the CEO personally.
               Characteristic: unresolved government action creating binary resolution risk.

Positive modifier (+0.25): Culp-style governance — conservative guidance, consistent
               delivery, shareholder-aligned capital allocation, strong board independence.
               Characteristic: under-promises and over-delivers; governance adds alpha.

Usage
-----
  from governance_signals import apply_governance_modifier, governance_signal_summary

  # Adjust a technical score before gating
  adj_score, modifier, reason = apply_governance_modifier("TSLA", 8.0)
  # adj_score == 7.5, modifier == -0.5

  # Inject summary into Claude signal block
  gov = governance_signal_summary(["TSLA", "AAPL", "XPEV"])
  # {"TSLA": {penalty: -0.5, tier: 1, reason: "..."}, "XPEV": {...}}

Hype-signal coverage note (Step 4 audit, KAIZEN-011, 2026-06-04):
-----------------------------------------------------------------
Hype-driven price moves (e.g. SpaceX IPO speculation → TSLA premium, Musk announcement
catalyst → gap-up) are *partially* captured through three existing channels:

  1. hype_detector.assess_hype_risk() — WSB mention spikes, valuation extremes (P/E, P/S),
     narrative flags on high-momentum names.
  2. Claude Step 1 (unusual_options_flow) — unusual CALL flow on high-hype names corroborates
     or contradicts the thesis; high put/call ratio is a bearish skew signal.
  3. Claude Step 1 (reddit_trading_sentiment) — wsb_extreme_bullish=True is treated as a
     contrarian bearish signal (retail euphoria precedes reversals).

GAP: S&P 500 index-inclusion / exclusion events (e.g. SpaceX IPO market-cap crossing the
inclusion threshold → TSLA removed from index funds' rebalance bucket, or SpaceX IPO index
*denial* removing the speculative premium from TSLA) are NOT modeled. Neither hype_detector
nor the signal block ingests S&P eligibility data or index rebalance flow. If an index event
is the primary catalyst for a high-hype governance-risk name, the existing hype signal will
capture the *retail sentiment* but may miss the institutional flow.

Action: flagged for future work in KAIZEN-011. Low priority until an index event reoccurs.
"""

from __future__ import annotations

import logging
from typing import List, Tuple

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# GOVERNANCE_MODIFIERS
# ---------------------------------------------------------------------------
# Keyed by ticker (uppercase). Each entry is a dict with:
#   penalty : float — negative = risk discount, positive = governance premium
#   tier    : int   — 0 (positive), 1, 2, 3 (risk tiers)
#   reason  : str   — short description logged with every application
#
# Governance tier assignment policy:
#   Tier 1: Add when impulsive/eccentric CEO has visibly moved the stock price
#           via non-fundamental actions (tweets, personal vendettas, policy bets)
#           at least 3 times in the past 12 months.
#   Tier 2: Add when ≥2 of: dual-class shares, compensation scandal, chronic
#           guidance miss, related-party transactions are present simultaneously.
#   Tier 3: Add only when a *named* regulatory enforcement action or SEC
#           investigation is ongoing against the CEO (not just the company).
#   Positive: Add when CEO has delivered ≥4 consecutive quarters of conservative
#             guidance beats with no earnings restatements in 3 years.
# ---------------------------------------------------------------------------
GOVERNANCE_MODIFIERS: dict[str, dict] = {

    # ── Tier 1 (-0.5): aggressive/eccentric CEO, mixed execution ──────────
    "TSLA": {
        "penalty": -0.5,
        "tier": 1,
        "reason": (
            "Tier-1 governance: Musk-controlled; impulsive CEO communication has driven"
            " >5% single-day moves on non-fundamental events; execution vs. guidance"
            " variance is high (FSD timelines, Cybertruck ramp); brand risk elevated."
        ),
    },
    "XPEV": {
        "penalty": -0.5,
        "tier": 1,
        "reason": (
            "Tier-1 governance: EV sector prone to founder-driven narrative shifts;"
            " Chinese regulatory overhang; mixed delivery vs. guidance history."
        ),
    },

    # ── Tier 2 (-1.0): material governance concerns ────────────────────────
    # Uncomment and populate when a symbol meets Tier 2 criteria.
    # "SNAP": {
    #     "penalty": -1.0,
    #     "tier": 2,
    #     "reason": (
    #         "Tier-2 governance: dual-class structure (Spiegel/Murphy ~100% voting"
    #         " control); history of guidance misses; high executive turnover."
    #     ),
    # },

    # ── Tier 3 (-1.5): active regulatory / SEC investigation ───────────────
    # Uncomment and populate when SEC/DOJ has a *named* ongoing action against CEO.
    # "BKKT": {
    #     "penalty": -1.5,
    #     "tier": 3,
    #     "reason": (
    #         "Tier-3 governance: active SEC investigation; CEO named in enforcement."
    #     ),
    # },

    # ── Positive modifier (+0.25): Culp-style governance ───────────────────
    # Uncomment when a name meets the 4-quarter consistent-delivery criteria.
    # "GE": {
    #     "penalty": +0.25,
    #     "tier": 0,
    #     "reason": (
    #         "Governance premium: Culp-era GE — conservative guidance, consistent"
    #         " delivery, disciplined capital allocation, strong board independence."
    #     ),
    # },
}

SCORE_MIN: float = 0.0
SCORE_MAX: float = 10.0

# Structural filter gate threshold — mirrors structural_filter() in trade_decider.py.
# evaluate_entry() (Point D) blocks an entry when governance-adjusted score falls
# below this line even if the raw technical score cleared it.
STRUCTURAL_GATE: float = 7.5


def apply_governance_modifier(symbol: str, score: float) -> Tuple[float, float, str]:
    """Apply the governance risk modifier to a base technical score.

    Args:
        symbol: Ticker symbol (case-insensitive).
        score:  Raw technical score (0–10) from SignalScorer.

    Returns:
        (adjusted_score, modifier, reason)
          adjusted_score : score + modifier, clamped to [0.0, 10.0].
          modifier       : the penalty/bonus applied (0.0 if symbol not flagged).
          reason         : short label for trade log ("no_governance_flag" when
                           the symbol has no entry in GOVERNANCE_MODIFIERS).

    This function never raises. Any unexpected input is handled defensively and
    degrades to a no-op (returns the original score unchanged).
    """
    try:
        entry = GOVERNANCE_MODIFIERS.get(str(symbol).upper())
    except Exception as exc:
        logger.warning(f"[GOVERNANCE] apply_governance_modifier: lookup error for {symbol!r}: {exc}")
        entry = None

    if entry is None:
        return float(score), 0.0, "no_governance_flag"

    modifier = float(entry["penalty"])
    reason = entry["reason"]

    try:
        adjusted = max(SCORE_MIN, min(SCORE_MAX, float(score) + modifier))
    except (TypeError, ValueError) as exc:
        logger.warning(f"[GOVERNANCE] score arithmetic error for {symbol!r}: {exc}")
        return float(score), 0.0, "no_governance_flag"

    logger.info(
        f"[GOVERNANCE] {symbol}: score {score:.2f} -> {adjusted:.2f} "
        f"(modifier={modifier:+.2f}, tier={entry.get('tier', '?')}, {reason[:80]})"
    )
    return adjusted, modifier, reason


def governance_signal_summary(watchlist_symbols: List[str]) -> dict:
    """Return a compact governance-modifier dict for a list of symbols.

    Intended for injection into the Claude signal block in trade_decider.decide_batch()
    so the LLM can reason about governance risk alongside macro and technical signals.

    Returns a dict keyed by symbol (uppercase), value: {penalty, tier, reason}.
    Only includes symbols that have an active modifier entry. Returns {} if none
    of the supplied symbols are flagged — keeping the Claude payload lean.

    Example:
        governance_signal_summary(["TSLA", "AAPL", "XPEV"])
        # {"TSLA": {"penalty": -0.5, "tier": 1, "reason": "..."}, "XPEV": {...}}
    """
    result: dict = {}
    for sym in watchlist_symbols:
        try:
            entry = GOVERNANCE_MODIFIERS.get(str(sym).upper())
        except Exception:
            continue
        if entry:
            result[str(sym).upper()] = {
                "penalty": entry["penalty"],
                "tier": entry["tier"],
                "reason": entry["reason"],
            }
    return result
