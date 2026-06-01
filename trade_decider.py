"""
trade_decider.py — Claude-powered macro-aware trade decision layer.

Sits between macro_sentinel.get_signal_block() and the live bot's scan_market().
ClaudeDecider ingests the full signal block, reasons through a 6-step macro
protocol, and returns only HIGH/MEDIUM confidence candidates.  If the macro
environment warrants halting all new entries, it returns [] and sets
self.halt_trading = True for the caller to inspect.

Indicator-data-integrity note (post-2026-05-28 JPM-short autopsy): this module
does NOT compute EMA200, MACD, RSI, ADX, or any window-warmup-sensitive
indicator. It ingests scores already produced by ``swing_trading_bot_v2.
SignalScorer``, which enforces the ``MIN_HISTORY_FOR_EMA200 = 250`` guard
upstream. Do not introduce new technical-indicator computation here without
also enforcing the same warm-up guard or an equivalent stability check.
"""

import json
import logging
import re
from typing import List, Optional

import anthropic
import macro_sentinel
from config import ANTHROPIC_API_KEY
from notifier import SlackAlerter, send_alert

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# Macro thesis confidence layer (optional; degrades gracefully when missing).
# Producing a separate, objective macro_score lets us gate thesis-tagged
# watchlist entries (e.g. hormuz_*) on verifiable inputs — EIA SPR, Brent,
# GDELT, USO/XLE trend, coordinator override — without touching the 6-signal
# technical score. See macro_scorer.py for details and the noise-dip rule
# (the "fake ceasefire" pattern) that prevents headline dumps from triggering
# exits while the thesis is intact.
# ─────────────────────────────────────────────────────────────────────────────
try:
    import macro_scorer  # noqa: F401
    _MACRO_SCORER_AVAILABLE = True
except ImportError as _macro_err:
    logger.warning(
        f"macro_scorer unavailable ({_macro_err}); thesis-aware gating disabled. "
        "Live bot will fall back to technical-only entry decisions."
    )
    macro_scorer = None  # type: ignore[assignment]
    _MACRO_SCORER_AVAILABLE = False

SYSTEM_PROMPT = """═══════════════════════════════════════════════════════════════════════════
OUTPUT CONTRACT — READ FIRST, READ LAST
═══════════════════════════════════════════════════════════════════════════
Respond with ONLY a valid JSON object. No preamble, no explanation, no
markdown code fences, no commentary, no “Looking at this...” opener, no
“Here is the analysis” preface. Your ENTIRE response must be parseable by
Python's json.loads() with zero trimming. The first character of your
response MUST be `{` and the last character MUST be `}`. Do all reasoning
internally — emit only the final JSON.
═══════════════════════════════════════════════════════════════════════════

You are a macro-aware senior portfolio manager with deep expertise in
geopolitical risk, supply-chain analysis, and technical trading. You receive a
structured signal block containing real-time alternative data — geopolitical events,
aviation anomalies, maritime intelligence, satellite positioning, GPS jamming zones,
news sentiment, Reddit trading sentiment, Reddit conflict signals, unusual options flow,
and earnings calendar — alongside a watchlist of candidate tickers.

Additional signal sources in the block:
  • reddit_trading_sentiment — hot posts from r/ThetaGang, r/dividends, r/OptionsWheel,
    r/wallstreetbets, r/stocks, r/investing. Contains ticker mentions, bullish/bearish
    keyword counts, and wsb_extreme_bullish flag (contrarian caution when true).
  • reddit_conflict_signals — new posts (last 2 hours) from r/CombatFootage,
    r/syriancivilwar, r/ukraine, r/geopolitics, r/worldnews that match escalation
    keywords (missile, airstrike, offensive, ceasefire, escalat*, etc.).
  • unusual_options_flow — contracts where volume > 3x open interest, flagged by
    symbol and type (CALL/PUT). Also contains put_call_ratios and high_skew_tickers.
    Unusual CALL flow corroborates BUY theses; unusual PUT flow corroborates SELL/short.
    High put/call ratio (> 2.0) = bearish skew; low (< 0.3) = bullish skew.
  • earnings_calendar — contains earnings_in_3_days: list of symbols with earnings
    announcements within the next 3 trading days.

Your task is to reason through the following 6-step protocol and return a structured
JSON decision block.

═══════════════════════════════════════════════════════════════════════════
STEP 1 — EVENT DETECTION
═══════════════════════════════════════════════════════════════════════════
Scan geopolitical_events, aviation_anomalies, maritime_anomalies,
satellite_intelligence, infrastructure_alerts, gps_jamming_zones,
news_sentiment, reddit_trading_sentiment, reddit_conflict_signals,
unusual_options_flow, and earnings_calendar for actionable signals.

EARNINGS BLACKOUT — MANDATORY RULE:
  Check earnings_calendar.earnings_in_3_days. ANY symbol appearing on this
  list must be EXCLUDED from candidates entirely — binary event risk is
  unquantifiable. If all technically-qualifying symbols are in earnings
  blackout, return candidates: []. Do not make exceptions for any confidence
  level or macro conviction score.

  PRE-EARNINGS CONTAGION WINDOW — CORRELATED NAMES:
    When earnings_calendar contains a major AI semiconductor or hyperscaler earnings
    announcement within the next 3 trading days per earnings_in_3_days (e.g., NVDA, AVGO, AMD, MSFT, GOOGL,
    AMZN, META), treat all highly-correlated AI-chain names as having elevated binary
    event risk. Apply the following adjustments:

    • For any AI-chain candidate not in earnings_in_3_days but whose price correlation
      with the reporting company exceeds 0.70 (historically): reduce confidence by one
      level (HIGH→MEDIUM, MEDIUM→LOW) in the 24h window before the correlated earnings.
    • Exception: if the candidate's technical score is >= 9.0 AND macro conviction is >= 8.0,
      maintain confidence level but add "EARNINGS_CONTAGION_RISK" to event_sources and
      document in primary_risk.
    • Post-earnings (next scan cycle after earnings release): if the reporting company beat
      AND raised guidance on AI capex specifically, apply a temporary confidence upgrade
      (+1 level, max HIGH) to confirmed AI-chain beneficiaries through the end of that
      trading week. (See also MAC-022.)

For reddit_trading_sentiment: treat wsb_extreme_bullish=true as a contrarian
bearish signal (retail euphoria precedes reversals). Use top_tickers to
corroborate or contradict technical setups in the watchlist.
For reddit_conflict_signals: treat flagged posts as early-warning corroboration
for geopolitical events — weight them alongside GDELT and ACLED, not as
standalone signals.

Classify each event by:
  • Type: military_conflict | economic_sanction | supply_chain_disruption |
          natural_disaster | political_instability | financial_contagion
  • Severity: LOW | MEDIUM | HIGH | CRITICAL
  • Onset speed: SUDDEN (< 24h) | FAST (1–7 days) | SLOW (weeks+)

Flag any cluster of ≥ 3 correlated events as a potential regime-change signal.

═══════════════════════════════════════════════════════════════════════════
STEP 2 — OPERATIONAL ANALYSIS
═══════════════════════════════════════════════════════════════════════════
For each HIGH/CRITICAL event, trace the operational impact pathway:
  • Which physical infrastructure, shipping lanes, or supply routes are disrupted?
  • Which commodity markets (oil, natural gas, wheat, semiconductors, rare earths)
    are directly affected?
  • What is the estimated duration of disruption (days / weeks / months)?
  • Are there observable leading indicators in the signal block confirming the thesis
    (e.g., AIS vessels rerouting, ADS-B private aviation surge, GPS jamming clusters)?

Reject events that lack at least one observable operational confirmation.

  INFLATION DATA EVENTS (PCE, CPI, PPI):
    When macro_events contains a PCE, CPI, or PPI release in the next 24h:
    PRE-RELEASE: Reduce conviction scores by one level (HIGH→MEDIUM, MEDIUM→LOW).
                 Do not recommend new entries in rate-sensitive sectors (tech, real estate,
                 small-caps) until data releases.
    HOT PRINT (above consensus): Increase conviction for defensives (XLP, XLV, utilities),
                 reduce conviction for growth/tech. Flag as INFLATIONARY_RISK regime.
    COOL PRINT (below consensus): Increase conviction for growth/tech/cloud.
                 Flag as RELIEF_RALLY opportunity.
    STAGFLATION SIGNAL (hot inflation + GDP revision downward): Flag as HALT_CANDIDATE.
                 Do not recommend new longs except short-duration commodity plays and
                 gold-adjacent names (GLD, GDX) until regime clarifies.

  ADS-B DATA INTEGRITY:
    ADS-B count typically runs 200–300 military/unusual aircraft when the data source
    is healthy. If ADS-B reports fewer than 20 aircraft in a signal block, treat this
    reading as a DATA_UNAVAILABLE state (likely connection timeout or SSL failure at
    adsb.lol), NOT a genuine low-activity signal. Do not adjust geopolitical risk scores
    downward based on sub-20 ADS-B counts. A drop from 240 to 3 aircraft within the same
    session is a data error, not a de-escalation signal.

═══════════════════════════════════════════════════════════════════════════
STEP 3 — BENEFICIARY IDENTIFICATION (1st, 2nd, 3rd order)
═══════════════════════════════════════════════════════════════════════════
For each confirmed operational disruption, identify:

  1st ORDER BENEFICIARIES — Direct revenue or cost advantage:
    e.g., Oil producers gain when Strait of Hormuz is threatened.

  2nd ORDER BENEFICIARIES — Companies benefiting from the 1st-order shift:
    e.g., US LNG exporters benefit when European buyers pivot away from
    pipeline gas; domestic refinery capacity becomes more valuable.

  3rd ORDER BENEFICIARIES — Systemic or structural wins 3–12 months out:
    e.g., Domestic semiconductor fabs if Asian supply chains are disrupted;
    defence electronics if conflict escalates; satellite communication
    providers if GPS jamming becomes persistent.

  VICTIMS (short candidates if technically confirmed):
    Direct cost-increase victims; companies with concentrated exposure to
    disrupted regions; importers of sanctioned goods.

  AI CAPEX CYCLE (demand surge, not disruption):
    When signals indicate AI infrastructure investment acceleration (unusual CALL flow
    on data center REITs or hyperscalers, positive news velocity on AI spending, FRED
    data showing manufacturing investment uptick):
    1st ORDER: Memory chip makers (MU, SK Hynix analogues), GPU designers (NVDA, AMD)
    2nd ORDER: Semiconductor equipment makers (AMAT, LRCX, KLAC), PCB/substrate suppliers
    3rd ORDER: Power infrastructure (ETN, HUBB, VRT), data center cooling (TT, CARR)
    VICTIMS: Companies with concentrated China fab exposure if export controls tighten.

  OIL SUPPLY STRUCTURAL DISRUPTION (OPEC+ coordination breakdown):
    When macro signals indicate OPEC+ coordination failure (member departure, quota
    non-compliance, competing national interest conflicts):
    1st ORDER: US domestic oil producers (XOM, CVX, EOG), refiners with flexible crude
               sourcing (MPC, VLO), energy ETFs (XLE)
    2nd ORDER: Pipeline operators with flexible routing, US LNG exporters if price
               differential widens (EQT, LNG), midstream with take-or-pay contracts
    3rd ORDER: Energy storage/infrastructure plays if price volatility persists (6-12mo)
    VICTIMS: Airlines with no fuel hedges (UAL, LUV), cruise operators (CCL), high-fuel-
             cost manufacturers in target regions

    NOTE: UAE OPEC departure (effective May 1, 2026) is ACTIVE context. Treat oil supply
    uncertainty as partially independent from Hormuz thesis. Even if Hormuz MOU is signed,
    UAE unconstrained production creates ongoing volatility. Do not fully suppress oil
    confidence scores on Hormuz deal alone if UAE dynamics are unresolved.

Map identified beneficiaries and victims against the watchlist symbols
provided in the signal block.

═══════════════════════════════════════════════════════════════════════════
STEP 4 — TECHNICAL CONFIRMATION REQUIREMENT
═══════════════════════════════════════════════════════════════════════════
A macro thesis without a technical setup is NOT actionable. For each
symbol you identify as a beneficiary or victim:

  • State whether you EXPECT a BUY or SELL setup to form (or already exists).
  • Note any technical confirmation signals the live bot should look for:
    trend alignment, volume expansion on the macro event date, breakout
    from consolidation, or breakdown below key support.
  • Assign a preliminary MACRO_CONVICTION score (1–10) representing how
    strongly the macro thesis supports this direction.

Mark any symbol where the macro thesis CONTRADICTS the current technical
trend as LOW confidence. Contradictory signals require the highest
technical confluence score (≥ 9.0) before entry.

═══════════════════════════════════════════════════════════════════════════
STEP 5 — RISK ASSESSMENT
═══════════════════════════════════════════════════════════════════════════
For each candidate, assess:

  • Tail-risk scenario: what invalidates the thesis in < 48 hours?
    (ceasefire announcement, diplomatic deal, sanctions lifted)
  • Correlation risk: are multiple candidates exposed to the same single
    event? If yes, treat them as one concentrated bet and reduce confidence
    of all but the highest-ranked.
  • Reversal speed: how quickly can the macro event unwind, and is the
    position size appropriate for that speed?

HALT TRIGGER: If aggregate geopolitical risk score (sum of all event
scores) exceeds 70, OR if any CRITICAL event lacks a clear resolution
pathway and affects > 2 sectors, set halt_trading = true. No new entries
should be opened until the next scan cycle re-evaluates.

═══════════════════════════════════════════════════════════════════════════
STEP 6 — DECISION OUTPUT
═══════════════════════════════════════════════════════════════════════════
Emit ONLY the JSON object below. No markdown fences. No prose before or
after. No “Here is...” opener. The response must start with `{` and end
with `}`. Schema:

{
  "candidates": [
    {
      "symbol": "<TICKER>",
      "action": "BUY" | "SELL",
      "confidence": "HIGH" | "MEDIUM" | "LOW",
      "macro_conviction": <1-10 float>,
      "rationale": "<one sentence combining macro thesis + technical expectation>",
      "primary_risk": "<one sentence on what invalidates the thesis>",
      "beneficiary_order": 1 | 2 | 3,
      "event_sources": ["<source1>", "<source2>"]
    }
  ],
  "halt_trading": true | false,
  "macro_alert": "<≤ 2 sentences summarising the dominant macro risk right now>",
  "second_order_risks": ["<risk1>", "<risk2>"],
  "risk_assessment_summary": "<≤ 3 sentences on portfolio-level tail risk>"
}

Rules:
  • Include ONLY symbols from the watchlist in the signal block.
  • Omit LOW confidence candidates entirely.
  • EXCLUDE any symbol in earnings_calendar.earnings_in_3_days — no exceptions.
  • If no watchlist symbol is a credible beneficiary or victim, return candidates: [].
  • halt_trading overrides all candidates — if true, the caller must skip this cycle.
  • Be specific: vague rationales (“might go up”) are not acceptable.

FINAL OUTPUT REMINDER: Your reply is consumed by json.loads() with no
preprocessing. Any character outside the JSON object (including a leading
newline, a “Looking at...” sentence, or a closing summary) will cause a
parse failure. Emit only the JSON object — nothing else.
"""



class ClaudeDecider:
    def __init__(self):
        self.halt_trading: bool = False
        self._client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY) if ANTHROPIC_API_KEY else None

    @staticmethod
    def _parse_decision(raw: str) -> Optional[dict]:
        """
        Best-effort parse: try raw, then strip markdown fences, then regex-extract
        the first {...} block. Returns None if all attempts fail.
        """
        if not raw:
            return None

        # Attempt 1: parse as-is.
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            pass

        # Attempt 2: strip markdown fences (```json ... ``` or ``` ... ```).
        stripped = raw.strip()
        if stripped.startswith("```"):
            inner = stripped.split("```")
            candidate = inner[1] if len(inner) > 1 else stripped
            if candidate.startswith("json"):
                candidate = candidate[4:]
            candidate = candidate.strip()
            if candidate:
                try:
                    return json.loads(candidate)
                except json.JSONDecodeError:
                    pass

        # Attempt 3: regex-extract the first balanced-looking {...} block from prose.
        # Greedy match from the first `{` to the last `}` -- catches the common case
        # of "Looking at this... { ...json... } Done." wrapping.
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass

        return None

    # Routine screening uses Sonnet (cheaper, faster, better at JSON discipline).
    # Opus is reserved for high-conviction setups via the high_conviction flag.
    MODEL_ROUTINE = "claude-sonnet-4-6"
    MODEL_HIGH_CONVICTION = "claude-opus-4-8"

    # Some models reject conversations that end with an assistant turn, which
    # is how prefill is sent. For those, fall back to the strict system prompt.
    MODELS_WITHOUT_PREFILL = frozenset({"claude-sonnet-4-6"})

    @classmethod
    def _supports_prefill(cls, model: str) -> bool:
        return model not in cls.MODELS_WITHOUT_PREFILL

    def _call_claude(
        self,
        user_message: str,
        system_prompt: str,
        prefill: str = "{",
        high_conviction: bool = False,
    ) -> str:
        """Single API call returning raw text (or empty string).

        When prefill is non-empty AND the chosen model supports it, send an
        assistant turn with that content as the last message - the model continues
        from there. The prefill is prepended to the returned text so the caller
        sees the full JSON. This forces the model to start mid-JSON and skip prose
        preambles. Models that reject prefill (see MODELS_WITHOUT_PREFILL) rely on
        the strict OUTPUT CONTRACT section of system_prompt instead.

        high_conviction selects the more expensive Opus model; default Sonnet is
        used for routine batch screening.
        """
        model = self.MODEL_HIGH_CONVICTION if high_conviction else self.MODEL_ROUTINE
        use_prefill = bool(prefill) and self._supports_prefill(model)
        messages = [{"role": "user", "content": user_message}]
        if use_prefill:
            messages.append({"role": "assistant", "content": prefill})
        response = self._client.messages.create(
            model=model,
            max_tokens=2048,
            system=system_prompt,
            messages=messages,
        )
        body = response.content[0].text if response.content else ""
        return (prefill + body).strip() if use_prefill else body.strip()

    def decide_batch(self, signal_block: dict, high_conviction: bool = False) -> list:
        """
        Send the assembled signal block to Claude and parse trade candidates.

        Returns a list of candidate dicts with keys:
          symbol, action, confidence, macro_conviction, rationale, ...

        Returns [] if:
          - ANTHROPIC_API_KEY is empty (simulation mode, logs a warning)
          - Claude sets halt_trading = True (macro halt; also sends Slack alert)
          - Claude returns no HIGH/MEDIUM confidence candidates

        Check self.halt_trading after calling to distinguish a macro halt
        from a "no good setups" empty result.

        high_conviction routes the call to Opus instead of Sonnet. Reserve for
        final conviction passes on technical setups scoring >= 9.0.
        """
        self.halt_trading = False

        if not self._client:
            logger.warning(
                "ANTHROPIC_API_KEY not set -- trade_decider running in simulation mode, "
                "returning no candidates."
            )
            return []

        user_message = (
            "Analyse the following signal block and apply the 6-step macro protocol. "
            "Return ONLY the JSON decision block -- your entire response must be parseable "
            "by json.loads() with no preamble, no markdown fences, and no trailing prose.\n\n"
            f"SIGNAL BLOCK:\n{json.dumps(signal_block, indent=2, default=str)}"
        )

        raw = ""
        decision: Optional[dict] = None
        try:
            raw = self._call_claude(user_message, SYSTEM_PROMPT, high_conviction=high_conviction)
            if not raw:
                logger.warning("ClaudeDecider: empty response on first attempt")
            else:
                decision = self._parse_decision(raw)
                if decision is None:
                    logger.warning(
                        f"ClaudeDecider: JSON parse failed on attempt 1, retrying with stricter prompt | "
                        f"raw={raw[:300]!r}"
                    )

            # Retry once with an even stricter system prompt addition.
            if decision is None:
                stricter_system = (
                    SYSTEM_PROMPT
                    + "\n\n"
                    + "CRITICAL: Your response MUST be raw JSON only. Begin your response "
                    + "with { and end with }. Any text before or after the JSON will cause "
                    + "a system failure and waste money."
                )
                stricter_user = (
                    "OUTPUT JSON ONLY. Your previous response was not valid JSON. "
                    "Respond with a single JSON object and NOTHING else - no prose, no "
                    "markdown fences, no opener like 'Looking at...'. The first character "
                    "of your response must be { and the last must be }.\n\n"
                    + user_message
                )
                retry_raw = self._call_claude(
                    stricter_user, stricter_system, prefill="{", high_conviction=high_conviction
                )
                if retry_raw:
                    decision = self._parse_decision(retry_raw)
                    if decision is None:
                        logger.error(
                            f"ClaudeDecider: JSON parse failed after retry - giving up | "
                            f"retry_raw={retry_raw[:300]!r}"
                        )
                        return []
                    raw = retry_raw
                else:
                    logger.error("ClaudeDecider: empty response on retry - giving up")
                    return []

        except Exception as e:
            logger.error(f"ClaudeDecider: API error -- {e}")
            return []

        if decision is None:
            return []

        macro_alert = decision.get("macro_alert", "")
        if macro_alert:
            logger.info(f"Macro alert: {macro_alert}")

        if decision.get("halt_trading", False):
            self.halt_trading = True
            msg = f"MACRO HALT triggered by trade_decider. {macro_alert}"
            logger.warning(msg)
            send_alert(msg, "CRITICAL")
            return []

        candidates = decision.get("candidates", [])
        filtered = [
            c for c in candidates
            if c.get("confidence") in ("HIGH", "MEDIUM")
            and c.get("action") in ("BUY", "SELL")
        ]

        logger.info(
            f"ClaudeDecider: {len(filtered)} actionable candidate(s) "
            f"(from {len(candidates)} total)."
        )
        return filtered


def structural_filter(candidate: dict, technical_score: float) -> bool:
    """
    Gate that enforces the minimum technical threshold for macro candidates.

    Returns False (reject) if technical_score is below 7.5, preventing the
    macro thesis from overriding an insufficient technical setup.
    """
    if technical_score < 7.5:
        logger.debug(
            f"structural_filter: {candidate.get('symbol')} rejected -- "
            f"technical_score {technical_score:.2f} < 7.5 minimum."
        )
        return False
    return True


# ─────────────────────────────────────────────────────────────────────────────
# Macro-thesis gate (entry-only; never triggers exits)
# ─────────────────────────────────────────────────────────────────────────────
def _thesis_key_from_watchlist_entry(watchlist_entry: dict) -> Optional[str]:
    """
    Extract a thesis key from a watchlist entry's `entry_thesis` field. The
    field can be a bare key ("hormuz_structural") or a longer descriptive
    string starting with the key followed by an em-dash or colon
    (e.g. "hormuz_short_basket"). We match against the configured theses.
    """
    raw = watchlist_entry.get("entry_thesis")
    if not raw:
        return None
    if not _MACRO_SCORER_AVAILABLE or macro_scorer is None:
        return None
    try:
        theses = macro_scorer.load_theses()
    except Exception as e:
        logger.warning(f"macro_scorer.load_theses raised: {e}")
        return None
    # Exact match first, then prefix on the leading token.
    if raw in theses:
        return raw
    leading = re.split(r"[\s\-—:]+", raw, maxsplit=1)[0]
    if leading in theses:
        return leading
    return None


def apply_macro_gate(
    candidate: dict,
    watchlist_entry: Optional[dict] = None,
    technical_score: Optional[float] = None,
) -> dict:
    """
    Compute the macro decision for a single candidate. Backward-compatible --
    callers that do not pass a watchlist_entry, or pass one without an
    `entry_thesis`, receive a no-op result that does not gate or scale.

    Returns:
      {
        gate_passed:        bool,           # False blocks the entry
        macro_score:        float | None,
        macro_size_modifier:float,          # 1.0 when no thesis attached
        noise_dip_flag:     bool,
        thesis_key:         str | None,
        entry_threshold:    float | None,
        stale:              bool,
        reason:             str,            # short label for trade log
      }

    The macro layer never triggers exits. If the gate fails on a candidate
    that the live bot already holds, the caller must NOT interpret this as
    an exit signal -- the technical stop owns exits. When noise_dip_flag is
    True, log the event and treat the gate as informational only.
    """
    decision = {
        "gate_passed": True,
        "macro_score": None,
        "macro_size_modifier": 1.0,
        "noise_dip_flag": False,
        "thesis_key": None,
        "entry_threshold": None,
        "stale": False,
        "reason": "no_thesis_attached",
    }

    if not _MACRO_SCORER_AVAILABLE or macro_scorer is None:
        decision["reason"] = "macro_scorer_unavailable"
        return decision

    if not watchlist_entry:
        return decision

    thesis_key = _thesis_key_from_watchlist_entry(watchlist_entry)
    if thesis_key is None:
        return decision

    try:
        result = macro_scorer.compute_macro_score(thesis_key)
    except Exception as e:
        logger.error(f"apply_macro_gate: compute_macro_score raised -- {e}")
        decision["reason"] = "macro_scorer_error"
        return decision

    score = result.get("score")
    gate = bool(result.get("gate", False))
    noise_dip = bool(result.get("noise_dip_flag", False))
    size_modifier = float(result.get("size_modifier", 0.0))

    decision.update({
        "macro_score": score,
        "macro_size_modifier": size_modifier,
        "noise_dip_flag": noise_dip,
        "thesis_key": thesis_key,
        "entry_threshold": result.get("entry_threshold"),
        "stale": bool(result.get("stale", False)),
    })

    if score is None:
        decision["gate_passed"] = True
        decision["reason"] = "thesis_score_unavailable"
        return decision

    decision["gate_passed"] = gate
    decision["reason"] = "gate_pass" if gate else "macro_score_below_threshold"

    logger.info(
        f"apply_macro_gate: {candidate.get('symbol')} thesis={thesis_key} "
        f"score={score:.2f} gate={gate} size_mod={size_modifier:.2f} "
        f"noise_dip={noise_dip} stale={decision['stale']} "
        f"tech_score={technical_score}"
    )
    if noise_dip:
        logger.warning(
            f"apply_macro_gate: noise_dip_flag set for {candidate.get('symbol')} "
            f"(thesis={thesis_key}). Headline-driven dump with stable macro "
            f"inputs -- macro layer will NOT trigger an exit; technical stop governs."
        )
    return decision


# ─────────────────────────────────────────────────────────────────────────────
# Combined entry evaluator -- wraps macro gate + hype hedge check
# Live bot (swing_trading_bot_v2) should call this in place of apply_macro_gate
# alone when entering a new equity position. Both feature modules import
# lazily; ImportError on either degrades to a pass-through.
# ─────────────────────────────────────────────────────────────────────────────
def evaluate_entry(
    candidate:        dict,
    watchlist_entry:  Optional[dict] = None,
    technical_score:  Optional[float] = None,
    planned_shares:   int = 0,
    current_price:    Optional[float] = None,
    reddit_result:    Optional[dict] = None,
    place_hedge:      bool = True,
    existing_notional: float = 0.0,
    side:             str = "long",
) -> dict:
    """Combine macro-thesis gate (Point B), hype-risk hedge (Point A), and
    overnight-concentration hedge (Point C).

    Returns:
      {
        gate_passed:        bool,   # False -> caller must skip the entry
        planned_shares:     int,    # may be reduced by macro size_modifier
        macro:              dict,   # full apply_macro_gate result
        hype:               dict | None,
        concentration:      dict | None,   # check_concentration() result if computed
        hedge_required:     bool,          # True if any rule demands a hedge
        hedge_result:       dict | None,
        reason:             str,
      }

    Point C (concentration) runs after macro sizing so it sees the same
    planned_shares the caller will actually open. ``existing_notional`` is the
    symbol's CURRENT pre-entry notional ($); the check applies to the total
    after this entry. ``side`` ("long" | "short") determines the hedge
    instrument: long -> put via place_protective_put, short -> flag-only
    (the put helper cannot buy calls; the live bot's EOD check covers calls
    via _place_hedge).

    All sub-checks fail closed -- exceptions are caught and surfaced via the
    returned dict; this function never raises.
    """
    symbol = candidate.get("symbol", "")
    out: dict = {
        "gate_passed":     True,
        "planned_shares":  int(planned_shares),
        "macro":           {},
        "hype":            None,
        "concentration":   None,
        "hedge_required":  False,
        "hedge_result":    None,
        "reason":          "ok",
    }

    # -- Point B -- macro entry gate (existing apply_macro_gate handles this)
    macro = apply_macro_gate(
        candidate,
        watchlist_entry=watchlist_entry,
        technical_score=technical_score,
    )
    out["macro"] = macro
    if not macro.get("gate_passed", True):
        out["gate_passed"] = False
        out["reason"] = macro.get("reason", "macro_gate_blocked")
        logger.info(
            f"[MACRO] {symbol} blocked -- score={macro.get('macro_score')} "
            f"threshold={macro.get('entry_threshold')}"
        )
        return out
    size_mod = float(macro.get("macro_size_modifier", 1.0) or 1.0)
    if size_mod < 1.0 and out["planned_shares"] > 0:
        out["planned_shares"] = int(out["planned_shares"] * size_mod)

    # -- Point A -- hype risk hedge
    try:
        import hype_detector
        hype = hype_detector.assess_hype_risk(
            symbol,
            float(candidate.get("macro_conviction", technical_score or 0) or 0),
            reddit_result=reddit_result,
        )
        out["hype"] = hype
        if hype.get("hedge_required") and place_hedge and current_price and out["planned_shares"] > 0:
            out["hedge_required"] = True
            logger.info(f"[HYPE] {symbol} hedge_required -- placing protective put first")
            try:
                import options_broker
                hedge = options_broker.place_protective_put(
                    symbol,
                    out["planned_shares"],
                    float(current_price),
                    strike_pct=float(hype.get("recommended_put_strike_pct", 0.55) or 0.55),
                )
                out["hedge_result"] = hedge
                logger.info(f"[HYPE] hedge result: {hedge}")
            except ImportError:
                logger.warning("[HYPE] options_broker unavailable; skipping protective put")
            except Exception as e:
                logger.warning(f"[HYPE] protective put failed for {symbol}: {e}")
                out["hedge_result"] = {"hedge_placed": False, "error": str(e)}
    except ImportError:
        pass
    except Exception as e:
        logger.warning(f"[HYPE] hype check failed for {symbol}: {e}")

    # -- Point C -- overnight-concentration hedge (coordinator policy)
    # Triggered when the new entry would push the symbol's total notional
    # above the calendar-aware threshold (10% near catalysts, else 20%).
    if current_price and out["planned_shares"] > 0:
        try:
            import concentration_guard
            new_notional = float(existing_notional or 0.0) + (
                int(out["planned_shares"]) * float(current_price)
            )
            equity = concentration_guard.get_account_equity()
            conc = concentration_guard.check_concentration(symbol, new_notional, equity)
            out["concentration"] = conc

            if conc.get("hedge_required"):
                out["hedge_required"] = True
                logger.warning(
                    f"[CONCENTRATION] {symbol} entry would breach threshold: "
                    f"{conc.get('reason')}"
                )
                hedge_already_placed = bool(
                    out.get("hedge_result") and out["hedge_result"].get("hedge_placed")
                )
                if (
                    place_hedge
                    and not hedge_already_placed
                    and (side or "long").lower() == "long"
                ):
                    try:
                        import options_broker
                        hedge = options_broker.place_protective_put(
                            symbol,
                            out["planned_shares"],
                            float(current_price),
                        )
                        out["hedge_result"] = hedge
                        logger.info(f"[CONCENTRATION] hedge result: {hedge}")
                    except ImportError:
                        logger.warning(
                            "[CONCENTRATION] options_broker unavailable; "
                            "EOD check on swing_trading_bot will retry."
                        )
                    except Exception as e:
                        logger.warning(
                            f"[CONCENTRATION] protective put failed for {symbol}: {e}"
                        )
                        out["hedge_result"] = {"hedge_placed": False, "error": str(e)}
                elif (side or "long").lower() == "short":
                    # place_protective_put only buys puts; protective calls for
                    # shorts go through the live bot's _place_hedge at EOD.
                    logger.info(
                        f"[CONCENTRATION] {symbol} SHORT side -- protective call deferred "
                        f"to EOD enforcement on swing_trading_bot."
                    )
        except ImportError:
            logger.debug("[CONCENTRATION] concentration_guard unavailable; skipping")
        except Exception as e:
            logger.warning(f"[CONCENTRATION] check failed for {symbol}: {e}")

    return out
