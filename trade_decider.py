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
import os
import re
import time
from typing import List, Optional

import requests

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

# ─────────────────────────────────────────────────────────────────────────────
# Governance risk modifier (KAIZEN-011, 2026-06-04).
# Imported lazily so a missing governance_signals.py degrades to a no-op — the
# live bot continues without governance scoring rather than hard-crashing.
# See governance_signals.py for tier definitions and hype-signal gap analysis.
# ─────────────────────────────────────────────────────────────────────────────
try:
    import governance_signals as _governance_mod  # noqa: F401
    _GOVERNANCE_AVAILABLE = True
except ImportError as _gov_err:
    logger.warning(
        f"governance_signals unavailable ({_gov_err}); governance modifier disabled. "
        "Entries will not receive governance risk discounts."
    )
    _governance_mod = None  # type: ignore[assignment]
    _GOVERNANCE_AVAILABLE = False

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

  TIME-BOXED CATALYSTS: Dated, expiring catalysts (AI-complex score credits,
  ADP/NFP event updates, single-name conviction windows, post-earnings resets)
  are supplied in a separate "CURRENT CATALYSTS" section of the system context.
  Apply any that are active for the current session; ignore expired ones. They
  live in their own cache block, not here, so this protocol stays cache-stable
  as catalysts rotate.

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
    CPI/PCE/PPI RELEASE-DAY SIZING LADDER (MAC-E006, deployed 2026-06-10):
      Inflation prints are binary, single-session repricing events under the current Warsh Fed /
      persistent-energy-inflation backdrop (Goolsbee, June 2026). Apply the SAME position-size
      ladder used for NFP day to any CPI, PCE, or PPI release day, determined from the release
      time supplied in macro_events:
      - PRE-PRINT (release day, before the 8:30 AM ET print): Do not open any new swing position
        unless score >= 9.0 AND macro_conviction is HIGH. Any entry that clears that gate is sized
        at 50% of normal. No new entries in rate-sensitive sectors (tech, REITs, small-caps,
        high-growth) at any score until the print lands.
      - POST-PRINT (same session, after the 8:30 AM ET print, once direction is confirmed and >=1
        hour of trade has settled): Resume new entries at 80% of normal size for the remainder of
        the session. Apply the HOT/COOL reaction rules above to decide WHICH sectors qualify
        (HOT -> defensives/energy only, rate-sensitive stays LOW; COOL -> growth/tech return at 80%).
      - NEXT SESSION: Normal sizing resumes unless an INFLATIONARY_RISK / STAGFLATION /
        HALT_CANDIDATE regime flag from the print is still active.
      - DEFENSIVE CARVE-OUT: When macro_conviction is RISK-OFF and the new entry is a defensive
        that benefits from a hot-inflation or geopolitical narrative (gold/GLD, utilities, energy
        under an oil shock, short-volatility), the rate-sensitive avoidance does NOT apply and the
        entry may be sized at 80% pre-print; the 50% day-of cap still applies to non-defensive names.
      This ladder is ADDITIVE to the conviction reductions above: conviction rules decide whether a
      candidate qualifies; the ladder decides how large a qualifying entry may be. It adds no new
      data source — it keys off the existing macro_events release entry and the per-cycle timestamp.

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

  POST-MAJOR-EARNINGS SIGNAL PROTOCOL (MAC-022, deployed 2026-06-04):
  Within 48 hours of AVGO, NVDA, AMD, MU, AMAT, or LRCX earnings releases:
    When a Tier 1 AI semiconductor company reports earnings exceeding guidance by >5%:
    • Elevate all AI Capex Chain beneficiaries by one confidence level for 48 hours.
    • Names scoring 7.0–7.5 receive a +0.5 addition to their macro_conviction score.
    • Earnings beats provide regime confirmation for the entire capex cycle.
    When a Tier 1 AI semiconductor company MISSES guidance by >5%:
    • Reduce AI capex chain confidence by one level for 48 hours (regime-check signal).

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

  IRAN HORMUZ THESIS INVALIDATION (MAC-033, confirmed deployed 2026-06-03): The hormuz_structural thesis assumes the Strait of
  Hormuz remains partially blocked or at elevated closure risk. If a formal US-Iran
  Memorandum of Understanding (MOU) or ceasefire agreement explicitly re-opening the
  Strait is confirmed signed by BOTH the US president AND Iranian government (not merely
  negotiations ongoing or deal close), treat this as a thesis-invalidation event -- NOT
  headline noise. In this case: (1) set noise_dip_flag = False for any hormuz_structural
  position, (2) allow the macro gate to evaluate exit on the next scan rather than
  holding under the noise-dip rule, (3) flag the position for immediate coordinator
  review. A signed MOU does not guarantee immediate Hormuz opening (30-day mine removal
  timeline per deal terms), but it eliminates the structural supply-disruption premium.
  Err on the side of de-risking when the thesis changes, not on the side of holding.

  OIL CONVICTION BOOST — SPR CRITICAL + PHYSICAL DISRUPTION (MAC-E012, deployed 2026-06-13):
  When BOTH of the following signals co-occur:
    (a) macro_events contains SPR_SOUR_CRITICAL (sour-crude runway_days < 90), AND
    (b) macro_events contains a concurrent FIRMS_THERMAL or GEO_TANKER_DIVERSION event
        at a Gulf of Mexico, Persian Gulf, or Hormuz Strait location:
  Apply +1 conviction modifier to energy sector long candidates (XLE, XOM, CVX, OXY, CL futures).
  Rationale: structural supply floor (SPR critical runway) compounded by a physical disruption
  indicator (satellite fire anomaly or tanker diversion) produces a higher-confidence oil thesis
  than either signal alone.
  This modifier does NOT override the MACRO_RISK_HALT gate (risk_score >= 65 still blocks entry).
  State "SPR_PHYSICAL_COMPOUND" in your rationale when applying this modifier.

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

  NFP PRE-RELEASE WINDOW (48 hours before monthly Nonfarm Payrolls release,
  typically Thursday and Friday of the first full week of each month):
    Nonfarm Payrolls is the Fed's primary labor market indicator. Under the current
    hawkish Fed regime (Warsh), a strong NFP print can reset rate hike expectations
    in a single session. In the 48-hour pre-NFP window:
    • Reduce all NEW entry confidence by one level (HIGH→MEDIUM, MEDIUM→LOW).
    • Do NOT recommend new long entries in rate-sensitive sectors (tech, real estate,
      small-caps, high-growth) on the Thursday before NFP.
    • Existing positions: holds and exits are unaffected.
    • This rule applies to the Thursday and Friday of the first full week of each month
      when NFP is scheduled for Friday 8:30 AM ET.
    • If macro_conviction is RISK-OFF and new entry is DEFENSIVE (gold, utilities,
      short-volatility names), the reduction does NOT apply — defensives benefit from
      a hot NFP narrative.
    • PRE-NFP ENTRY GATE (2 trading days before NFP, i.e., the Wednesday and Thursday
      before the NFP Friday): Do not open any new swing positions unless score is ≥ 9.0
      AND macro_conviction is HIGH. Entries in this 2-day window carry unquantified
      jobs-report binary risk that cannot be sized away. (MAC-030, deployed 2026-06-02)

  NFP CALIBRATION (under Warsh Fed, hot PCE backdrop, 2026):
    HOT (>200K + wages >0.4% MoM): RISK-OFF. Reduce tech/growth to LOW conviction.
      Consider defensive rotation (gold, utilities). JPM/BAC shorts may benefit
      from hawkish repricing (holds).
    IN-LINE (150K-200K): NEUTRAL. Maintain current positions; no directional change.
    SOFT (100K-150K): MILD DOVISH. Tech/growth +1-2%. Do not exit longs on soft print.
    DOVISH SHOCK (<100K + unemployment uptick): SHORT-COVERING RISK. Financial shorts
      face violent squeeze. Evaluate exit or reduction of JPM/BAC short positions.
    Under Warsh: hot print reaction is 3x more severe than cold print rally.
    Size pre-NFP entries at 60-70% of normal position to account for this asymmetry.

  SAME-SESSION STOP COOLDOWN (MAC-029, deployed 2026-06-03):
  After a stop-loss exit on any symbol during the current trading session, do not recommend
  re-entry for that symbol until the next session (next calendar day). If the signal score
  recovers above threshold intraday, still hold the cooldown — re-entry chasing after a stop
  compounds losses more often than it recovers them.

  FOMC MEETING WEEK SIZING PROTOCOL (MAC-E011, deployed 2026-06-12):
  When the Federal Reserve FOMC meeting is scheduled within the next 5 trading days:
    - Day of decision (typically Wednesday at 2:00 PM ET): NO new positions opened
      before 2:30 PM ET. After 2:30 PM ET: position size capped at 50% of normal for
      the remainder of the session.
    - 2 days before FOMC decision: size new entries at 75% of normal.
    - 1 day before FOMC decision: size new entries at 50% of normal.
    - Gold/GLD, defensive consumer staples (WMT, COST), and USD-denominated assets
      may be sized at 100% during FOMC week — these have reduced rate-surprise beta.
    - Defensive carve-out: if MACRO_RISK >= 60, apply standard FOMC scaling regardless
      of position type.
  Current FOMC: June 16-17, 2026 (first meeting under Fed Chair Kevin Warsh).
  Apply sizing carve-out for June 14-17, 2026 entries.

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


# ─────────────────────────────────────────────────────────────────────────────
# CURRENT_CATALYSTS — time-boxed, frequently-edited catalysts (KAIZEN-005)
# ─────────────────────────────────────────────────────────────────────────────
# These are dated, expiring events whose wording changes almost every session.
# They are kept OUT of SYSTEM_PROMPT and sent as their OWN cache_control block
# (see ClaudeDecider._cached_system) so editing a catalyst re-writes only the
# small catalyst delta — the SYSTEM_PROMPT block before it stays a cache READ —
# while still being cached instead of paid as full-price input on every cycle.
# Edit freely; prune expired entries. Keep SYSTEM_PROMPT static.
CURRENT_CATALYSTS = """\
  COMPUTEX 2026 AI CATALYST (applies June 3-4 sessions only):
  Nvidia CEO Jensen Huang delivered a COMPUTEX 2026 keynote on June 2 announcing Vera CPUs
  for agentic AI workloads, extending the NVIDIA product roadmap into the next compute
  generation. Apply a +0.5 score credit to any watchlist symbol in the AI semiconductor
  complex for the June 3 and June 4 trading sessions only: NVDA, AMD, MRVL, AMAT, LRCX,
  KLAC, SMH. This credit is independent of AVGO earnings outcomes and expires after the
  June 4 close.

  GOOGL AI INFRASTRUCTURE CONVICTION (active through June 30, 2026) (MAC-037, deployed 2026-06-03):
  Alphabet (GOOGL) executed an $80 billion AI infrastructure raise on June 1–2, 2026,
  including a $10 billion Berkshire Hathaway investment at $351.81 per share and a 2026
  capital expenditure commitment of $180–190 billion. This represents confirmed, funded
  AI infrastructure demand at hyperscale. Apply a +0.5 score credit to GOOGL for any
  BUY candidate evaluation through June 30, 2026. The Berkshire purchase price of $351.81
  acts as a strong institutional floor — any pullback toward that level should be treated
  as a high-conviction add opportunity rather than a thesis-change event. This credit
  expires after June 30 or if Alphabet announces a reduction in AI CapEx guidance,
  whichever occurs first.

  AVGO Q2 FY2026 EXPECTATION RESET — active June 4–5, 2026 (MAC-039, deployed 2026-06-04):
  AVGO beat all metrics (revenue $22.2B +48%, AI semi $10.8B +143% YoY, Q3 guide $29.4B)
  but CEO Hock Tan did NOT raise the $100B 2027 AI chip target. Market: -14% AH.
  This is a BEAT on fundamentals + DISAPPOINTMENT on guidance narrative (expectation reset).
  Per MAC-039 exception to MAC-022:
    • Do NOT apply the +0.5 AI chain confidence boost (beat rule above does NOT trigger).
    • Do NOT apply the -1 AI chain confidence reduction (miss rule also does NOT trigger).
    • Treat AI chain names (NVDA, AMD, MRVL, SMH, MU, AMAT, LRCX) as NEUTRAL for 48h
      until AVGO stabilizes above its gap-down open level.
    • Flag as "AI capex thesis confirmed, sentiment expectations reset."
    • Dip-buying opportunities on AI chain names are MEDIUM confidence (not HIGH) until
      AVGO demonstrates a confirmed bid (recaptures VWAP and holds intraday).

  ADP EARLY WARNING — NFP UPSIDE SCENARIO (applies June 4–5, 2026) (MAC-038, deployed 2026-06-03):
  ADP Employment Report releases June 4, 2026 before market open (est. 8:15 AM ET).
  May NFP consensus is ~85K but leading indicators project 110–150K actual.
  If ADP June 4 prints above +100K private payrolls: treat this as an NFP UPSIDE SCENARIO —
  apply additional caution to rate-sensitive sectors for June 5 (tech growth, REITs, long-duration).
  Reduce confidence by one level on any rate-sensitive BUY candidate for June 5 unless
  technical score >= 9.0. Energy names (XOM, CVX, USO) are EXEMPT from this reduction —
  a strong labor market with persistent inflation is oil-neutral to oil-positive.
  Financial names (GS, JPM, BAC) may benefit from NIM expansion narrative — evaluate
  on case-by-case basis against their technical score.
  If ADP June 4 prints below +40K: treat as NFP MISS SCENARIO — dovish rotation likely
  June 5. Rate-sensitive tech growth names become higher confidence; apply +0.3 credit.

  ADP MAY 2026 ACTUAL (MAC-041, deployed 2026-06-04): ADP released June 4 at 122K actual
  (vs 117K forecast — inline). This shifts NFP June 5 most likely scenario from HOT (>200K)
  to IN-LINE (100–150K). Reduce pre-NFP sizing caution from 40% to 20% (use 80% of standard
  position size). Hot NFP (>200K) remains possible but probability reduced to ~10% vs ~20%
  prior to ADP. The NFP UPSIDE SCENARIO (ADP >100K) from MAC-038 IS triggered at 122K —
  apply rate-sensitive sector caution for June 5 at 80% position size.
"""


# Sonnet→Opus escalation threshold. A first-pass (Sonnet) candidate whose
# technical confluence_score OR macro_conviction meets this bar earns a second,
# focused Opus review for final conviction (see ClaudeDecider.decide_high_conviction
# and the wiring in swing_trading_bot_v2.run_swing_scan).
HIGH_CONVICTION_SCORE = 9.2


# ─────────────────────────────────────────────────────────────────────────────
# CLAUDE_INVOCATION_MODE — master cost switch for the live Claude decision layer.
# ─────────────────────────────────────────────────────────────────────────────
# The 6-signal technical scoring stack (7.80 entry threshold, walk-forward OOS
# Sharpe 2.99) IS the edge. Claude in THIS module is an advisory/annotation
# overlay plus a macro halt_trading circuit-breaker — it does NOT gate individual
# entries. A symbol that is absent from decide_batch() still trades on its own
# technical merit (swing_trading_bot_v2.scan_market reads macro metadata with
# dict.get(symbol, {}); membership is never required to enter). The per-cycle
# Sonnet screen therefore spent ~$20/day annotating trades the quant system had
# already cleared. This switch governs whether — and how — Claude is invoked.
#
#   "disabled"             — ZERO Claude API calls in the live decision path.
#                            decide_batch() returns [] WITHOUT calling the API and
#                            never sets halt_trading; escalate_candidates() and
#                            decide_high_conviction() pass candidates through
#                            unchanged. The technical score is the sole decision.
#                            (Option A — DEFAULT.) macro_sentinel still provides an
#                            independent risk_score>=MACRO_RISK_HALT circuit-breaker.
#   "high_conviction_only" — No per-cycle Sonnet screen (decide_batch() returns []
#                            with no API call). Opus escalation is armed ONLY for
#                            setups scoring >= HIGH_CONVICTION_SCORE_STRICT (9.5);
#                            in practice 0–1 Opus calls/day. (Option B.)
#   "full"                 — Legacy behaviour: per-cycle Sonnet decide_batch() +
#                            Opus escalation at HIGH_CONVICTION_SCORE (9.2).
#
# Toggle by editing the default below (NOT config.py) or by setting the
# CLAUDE_INVOCATION_MODE environment variable to one of the three values — no
# other code change is required (useful for a backtest A/B). daily_review.py is
# unaffected; it owns a separate once/day Claude client.
CLAUDE_INVOCATION_MODE = os.environ.get("CLAUDE_INVOCATION_MODE", "disabled").strip().lower()
_VALID_INVOCATION_MODES = frozenset({"disabled", "high_conviction_only", "full"})
if CLAUDE_INVOCATION_MODE not in _VALID_INVOCATION_MODES:
    logger.warning(
        f"CLAUDE_INVOCATION_MODE={CLAUDE_INVOCATION_MODE!r} invalid — must be one of "
        f"{sorted(_VALID_INVOCATION_MODES)}. Falling back to 'disabled'."
    )
    CLAUDE_INVOCATION_MODE = "disabled"


# Strict Opus escalation threshold used in "high_conviction_only" mode. Set
# higher than HIGH_CONVICTION_SCORE (9.2) so the gate is genuinely rare — a
# couple of calls a day at most, versus 288 Sonnet screens.
HIGH_CONVICTION_SCORE_STRICT = 9.5


def _batch_screen_enabled() -> bool:
    """True only when the per-cycle Sonnet decide_batch() screen may call the API."""
    return CLAUDE_INVOCATION_MODE == "full"


def _escalation_enabled() -> bool:
    """True when the Opus escalation / high-conviction review may call the API."""
    return CLAUDE_INVOCATION_MODE in ("high_conviction_only", "full")


def active_escalation_threshold() -> float:
    """Score at/above which a setup earns an Opus review under the active mode."""
    if CLAUDE_INVOCATION_MODE == "high_conviction_only":
        return HIGH_CONVICTION_SCORE_STRICT
    return HIGH_CONVICTION_SCORE


# Extended prompt-cache TTL for the static system context (KAIZEN-015, 2026-06-11).
# The default ephemeral cache lives 5 minutes; the live scan fires every 5 minutes
# but each cycle spends ~30-90s building the signal block before the Claude call,
# so consecutive calls land MORE than 5 minutes apart and the cache expires before
# every reuse — forcing a cache WRITE on every cycle. A 1-hour TTL keeps the prefix
# warm across the whole session. See ClaudeDecider._cached_system(). GA in the
# anthropic SDK (no beta header); falls back to 5-min behaviour if ever unsupported.
SYSTEM_CACHE_TTL = "1h"


class ClaudeDecider:
    def __init__(self):
        self.halt_trading: bool = False
        # timeout=30: single-attempt cap; max_retries=1: one SDK-level retry.
        # Default SDK settings allow 2 retries with 60s timeouts = 3-6 min blocked
        # per Claude call when the API is degraded.  30s + 1 retry = 60s max,
        # which is survivable within a 5-min scan cycle.
        self._client = anthropic.Anthropic(
            api_key=ANTHROPIC_API_KEY, timeout=30.0, max_retries=1
        ) if ANTHROPIC_API_KEY else None

    @staticmethod
    def _summarize_signal_block(signal_block: dict) -> dict:
        """Return a shallow copy of signal_block with high-cardinality raw arrays
        collapsed to count + a small sample, to cut token burn on the model call
        (KAIZEN-005). The full arrays carry no incremental decision value over a
        count and a few representative entries.

        Summarizes:
          • aviation_anomalies (ADS-B contacts, ~200-300 items) -> {count, sample[:3]}
          • maritime_anomalies (AIS vessels)                    -> {count, sample[:3]}
          • news_sentiment.headlines (up to 50)  -> headline_count + top_headlines[:5]

        Keys the system prompt references are preserved; the ADS-B integrity rule
        reads the same magnitude from aviation_anomalies.count.
        """
        block = dict(signal_block)

        for key in ("aviation_anomalies", "maritime_anomalies"):
            val = block.get(key)
            if isinstance(val, list):
                block[key] = {"count": len(val), "sample": val[:3]}

        news = block.get("news_sentiment")
        if isinstance(news, dict) and isinstance(news.get("headlines"), list):
            news = dict(news)
            headlines = news.pop("headlines")
            news["headline_count"] = len(headlines)
            news["top_headlines"] = headlines[:5]
            block["news_sentiment"] = news

        # ── Governance risk modifier injection (KAIZEN-011) ──────────────
        # Extract watchlist symbols and inject any governance flags so Claude
        # can factor CEO/governance risk into its macro reasoning (Step 4–5).
        # Only flagged symbols are included; clean names add zero tokens.
        if _GOVERNANCE_AVAILABLE and _governance_mod is not None:
            try:
                watchlist = block.get("watchlist", [])
                symbols: list = []
                for entry in watchlist:
                    if isinstance(entry, dict):
                        sym = entry.get("symbol") or entry.get("ticker")
                    elif isinstance(entry, str):
                        sym = entry
                    else:
                        sym = None
                    if sym:
                        symbols.append(sym)
                gov_summary = _governance_mod.governance_signal_summary(symbols)
                if gov_summary:
                    block["governance_risk_modifiers"] = gov_summary
            except Exception as _gov_inject_err:
                logger.debug(f"[GOVERNANCE] signal block injection skipped: {_gov_inject_err}")

        return block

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

        # C-P-053 2026-06-03: all 3 parse attempts failed — log for diagnostics
        logger.error(
            f"[ClaudeDecider] _parse_decision FAILED — all 3 parse attempts exhausted. "
            f"Raw response length: {len(raw)} chars. "
            f"Possible truncation — check max_tokens. "
            f"First 200 chars: {raw[:200]!r}"
        )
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

    @classmethod
    def _cached_system(cls, base_system: str) -> list:
        """Build the ``system`` parameter with a 1-hour prompt-cache breakpoint.

        Root-cause cost fix (KAIZEN-015): with the default 5-minute ephemeral
        TTL the cached system prompt expired before every reuse (scan cycle wall
        time > 5 min), so each cycle paid a full cache WRITE instead of a cheap
        cache READ. A 1-hour TTL keeps the static prefix warm across the trading
        session — one write per ~hour of activity, reads on every cycle between.
        ``type`` stays ``ephemeral``; only the TTL window changes.

        Two cache breakpoints:
          [0] base_system (SYSTEM_PROMPT) — frozen protocol; never changes at runtime.
          [1] CURRENT_CATALYSTS — time-boxed, edited ~daily. Sent as its OWN cache
              block so rotating a catalyst re-writes only the small catalyst delta
              (block [0] stays a cache READ), while keeping catalysts OUT of the
              per-cycle user turn where they were full-price input on every cycle.
        """
        return [
            {
                "type": "text",
                "text": base_system,
                "cache_control": {"type": "ephemeral", "ttl": SYSTEM_CACHE_TTL},
            },
            {
                "type": "text",
                "text": (
                    "CURRENT CATALYSTS (time-boxed; apply only those active for the "
                    "current session, then disregard):\n" + CURRENT_CATALYSTS
                ),
                "cache_control": {"type": "ephemeral", "ttl": SYSTEM_CACHE_TTL},
            },
        ]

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
        # KAIZEN-013: retry on transient connection errors (attempt 1 immediate,
        # attempt 2 after 2s, attempt 3 after 4s). Non-retriable errors (auth,
        # rate-limit) are NOT caught here and propagate immediately to the caller.
        _RETRY_DELAYS = (0, 2, 4)
        _last_exc: Optional[Exception] = None
        for attempt, delay in enumerate(_RETRY_DELAYS, start=1):
            if delay:
                time.sleep(delay)
            try:
                response = self._client.messages.create(
                    model=model,
                    max_tokens=4096,  # C-P-053 2026-06-03: was 2048 — too low for full JSON response
                    system=self._cached_system(system_prompt),
                    messages=messages,
                )
                body = response.content[0].text if response.content else ""
                # KAIZEN-014: log token breakdown so cache hit rate is observable
                u = response.usage
                _cache_read  = getattr(u, "cache_read_input_tokens",  0) or 0
                _cache_write = getattr(u, "cache_creation_input_tokens", 0) or 0
                _uncached    = getattr(u, "input_tokens", 0) or 0
                _total_in    = _uncached + _cache_read + _cache_write
                _hit_rate    = f"{_cache_read / _total_in * 100:.0f}%" if _total_in else "n/a"
                logger.info(
                    f"_call_claude: tokens — uncached={_uncached} "
                    f"cache_write={_cache_write} cache_read={_cache_read} "
                    f"output={getattr(u, 'output_tokens', 0)} hit_rate={_hit_rate}"
                )
                return (prefill + body).strip() if use_prefill else body.strip()
            except (
                anthropic.APIConnectionError,
                anthropic.APITimeoutError,
                requests.exceptions.ConnectionError,
            ) as exc:
                _last_exc = exc
                logger.warning(
                    f"_call_claude: connection error (attempt {attempt}/3) — "
                    f"{type(exc).__name__}: {exc}"
                )
        raise _last_exc  # type: ignore[misc]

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

        # Cost switch (CLAUDE_INVOCATION_MODE): the per-cycle Sonnet screen only
        # runs in "full" mode. In "disabled" (default) and "high_conviction_only"
        # it is suppressed entirely — no API call, no cost — and halt_trading
        # stays False so the technical 6-signal score governs entries this cycle.
        # Claude here is advisory only (it never gates an individual entry), so
        # returning [] simply means "no macro annotations this cycle".
        if not _batch_screen_enabled():
            logger.info(
                f"decide_batch: per-cycle Claude screen skipped "
                f"(CLAUDE_INVOCATION_MODE={CLAUDE_INVOCATION_MODE!r}); "
                f"technical score governs entries."
            )
            return []

        if not self._client:
            logger.warning(
                "ANTHROPIC_API_KEY not set -- trade_decider running in simulation mode, "
                "returning no candidates."
            )
            return []

        # KAIZEN-005: collapse high-cardinality raw arrays (ADS-B, AIS, headlines)
        # to count + sample, and serialize compact (no indent whitespace). Together
        # these cut signal-block token burn 25-40% with no loss of decision signal.
        summarized_block = self._summarize_signal_block(signal_block)
        # CURRENT CATALYSTS now live in the cached system context (see
        # _cached_system); only the volatile signal block goes in the user turn.
        user_message = (
            "Analyse the following signal block and apply the 6-step macro protocol. "
            "Return ONLY the JSON decision block -- your entire response must be parseable "
            "by json.loads() with no preamble, no markdown fences, and no trailing prose.\n\n"
            f"SIGNAL BLOCK:\n{json.dumps(summarized_block, separators=(',', ':'), default=str)}"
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

            # Retry once with stricter emphasis. Keep SYSTEM_PROMPT byte-identical
            # so the retry reuses the warm prompt cache — the extra strictness goes
            # in the (uncached) user turn instead of being appended to the system
            # prompt, which would force a full cache rewrite on every retry.
            if decision is None:
                stricter_user = (
                    "OUTPUT JSON ONLY. Your previous response was not valid JSON. "
                    "Respond with a single JSON object and NOTHING else - no prose, no "
                    "markdown fences, no opener like 'Looking at...'. The first character "
                    "of your response MUST be { and the last MUST be }. Any text before or "
                    "after the JSON will cause a parse failure and waste money.\n\n"
                    + user_message
                )
                retry_raw = self._call_claude(
                    stricter_user, SYSTEM_PROMPT, prefill="{", high_conviction=high_conviction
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

    @staticmethod
    def _build_high_conviction_message(symbol: str, candidate: dict, summarized_block: dict) -> str:
        """Build the user message for a single-symbol second-pass Opus review.

        Used by the 1-eligible sync path (decide_high_conviction) and by the
        per-candidate sync fallback. The 2+ path uses
        _build_batch_high_conviction_message to review all candidates in one call.
        """
        return (
            f"SECOND-PASS HIGH-CONVICTION REVIEW for a SINGLE candidate: {symbol}.\n"
            "A first-pass screen already approved this candidate. Apply the full "
            "6-step macro protocol once more, focused ONLY on this symbol, and "
            "deliver a final conviction read. You may confirm, downgrade, or "
            "upgrade confidence and macro_conviction. Be skeptical: your job is "
            "to catch anything the first pass missed.\n\n"
            "Return ONLY a single JSON object (no array, no markdown fences, no "
            "prose) with exactly these keys:\n"
            '{ "symbol": "<TICKER>", "action": "BUY" | "SELL", '
            '"confidence": "HIGH" | "MEDIUM" | "LOW", '
            '"macro_conviction": <1-10 float>, '
            '"rationale": "<one sentence combining macro thesis + technical expectation>", '
            '"primary_risk": "<one sentence on what invalidates the thesis>" }\n\n'
            # CURRENT CATALYSTS now live in the cached system context (_cached_system).
            "FIRST-PASS CANDIDATE:\n"
            f"{json.dumps(candidate, separators=(',', ':'), default=str)}\n\n"
            "SIGNAL BLOCK:\n"
            f"{json.dumps(summarized_block, separators=(',', ':'), default=str)}"
        )

    def _merge_opus_revision(self, candidate: dict, raw: str, symbol: str) -> dict:
        """Parse an Opus response and merge conviction fields into candidate.

        Merges only the fields Opus is authorized to revise (action, confidence,
        macro_conviction, rationale, primary_risk). All other fields the first
        pass attached are preserved as-is. Returns original candidate on any
        parse failure (fail-safe — escalation can never drop a candidate).
        """
        if not raw:
            logger.warning(
                f"decide_high_conviction: empty Opus response for {symbol} -- "
                "keeping first-pass candidate."
            )
            return candidate

        revised = self._parse_decision(raw)
        if not isinstance(revised, dict):
            logger.warning(
                f"decide_high_conviction: unparseable Opus response for {symbol} -- "
                f"keeping first-pass candidate | raw={raw[:200]!r}"
            )
            return candidate

        merged = dict(candidate)
        for field in ("action", "confidence", "macro_conviction", "rationale", "primary_risk"):
            if field in revised and revised[field] not in (None, ""):
                merged[field] = revised[field]
        merged["opus_reviewed"] = True

        logger.info(
            f"decide_high_conviction: {symbol} Opus pass -- confidence "
            f"{candidate.get('confidence')!r} -> {merged.get('confidence')!r}, "
            f"macro_conviction {candidate.get('macro_conviction')!r} -> "
            f"{merged.get('macro_conviction')!r}."
        )
        return merged

    def decide_high_conviction(self, signal_block: dict, candidate: dict) -> dict:
        """
        Second-pass Opus review for a single high-conviction candidate.

        Called only when a candidate's technical confluence_score (or Sonnet
        macro_conviction) meets HIGH_CONVICTION_SCORE. Routes a focused,
        single-symbol prompt to Opus (high_conviction=True) for a final
        conviction read, then merges any revised action / confidence /
        macro_conviction / rationale back into the candidate dict — preserving
        every other field the first pass attached (confluence_score,
        beneficiary_order, event_sources, ...).

        Fail-safe by design: on any failure (no API client, empty symbol,
        empty or unparseable Opus response, API error) the ORIGINAL candidate
        is returned unchanged. The escalation can never drop, halt, or corrupt
        a candidate the first pass already approved — it can only refine it.
        """
        symbol = candidate.get("symbol", "")
        # Cost switch (CLAUDE_INVOCATION_MODE): when escalation is disabled the
        # Opus second pass is a no-op — return the first-pass candidate as-is.
        if not _escalation_enabled():
            return candidate
        if not self._client:
            logger.warning(
                "decide_high_conviction: ANTHROPIC_API_KEY not set -- "
                "returning first-pass candidate unchanged."
            )
            return candidate
        if not symbol:
            logger.warning(
                "decide_high_conviction: candidate missing symbol -- "
                "returning first-pass candidate unchanged."
            )
            return candidate

        summarized_block = self._summarize_signal_block(signal_block)
        user_message = self._build_high_conviction_message(symbol, candidate, summarized_block)

        try:
            raw = self._call_claude(user_message, SYSTEM_PROMPT, high_conviction=True)
        except Exception as e:
            logger.error(
                f"decide_high_conviction: Opus API error for {symbol} -- {e}. "
                "Returning first-pass candidate unchanged."
            )
            return candidate

        return self._merge_opus_revision(candidate, raw, symbol)

    def _escalate_sync_fallback(
        self, signal_block: dict, candidates: list, eligible_indices: list
    ) -> list:
        """Sequential sync escalation — fallback when batch fails or times out.

        Calls decide_high_conviction() one at a time for each eligible index.
        Order and count are always preserved.
        """
        final = list(candidates)
        for i in eligible_indices:
            c = candidates[i]
            logger.info(
                f"Opus escalation (sync fallback): {c.get('symbol')} score "
                f"{c.get('confluence_score', c.get('macro_conviction', '?'))}"
            )
            final[i] = self.decide_high_conviction(signal_block, c)
        return final

    def _build_batch_high_conviction_message(
        self, eligible_candidates: list, summarized_block: dict
    ) -> str:
        """One user message that reviews EVERY eligible candidate in a SINGLE call.

        This is the "one Claude call, not N" path: instead of N per-candidate
        requests (each re-sending the system prompt + the full signal block), the
        volatile signal block is serialized ONCE and all eligible candidates are
        reviewed together, returning one verdict per symbol in a "reviews" array.
        Opus still reviews each symbol independently — the prompt is explicit that
        one candidate's read must not bleed into another.
        """
        return (
            f"SECOND-PASS HIGH-CONVICTION REVIEW for {len(eligible_candidates)} "
            "candidate(s) that a first-pass screen already approved. Apply the full "
            "6-step macro protocol once more to EACH candidate INDEPENDENTLY and "
            "deliver a final conviction read per symbol. You may confirm, downgrade, "
            "or upgrade confidence and macro_conviction. Be skeptical: your job is to "
            "catch anything the first pass missed. Evaluate every symbol on its own "
            "merits; do NOT let one candidate's read bleed into another.\n\n"
            "Return ONLY a single JSON object (no markdown fences, no prose) with "
            'exactly this shape — one entry in "reviews" per candidate below:\n'
            '{ "reviews": [ { "symbol": "<TICKER>", "action": "BUY" | "SELL", '
            '"confidence": "HIGH" | "MEDIUM" | "LOW", '
            '"macro_conviction": <1-10 float>, '
            '"rationale": "<one sentence combining macro thesis + technical expectation>", '
            '"primary_risk": "<one sentence on what invalidates the thesis>" } ] }\n\n'
            "FIRST-PASS CANDIDATES:\n"
            f"{json.dumps(eligible_candidates, separators=(',', ':'), default=str)}\n\n"
            "SIGNAL BLOCK:\n"
            f"{json.dumps(summarized_block, separators=(',', ':'), default=str)}"
        )

    def _merge_opus_batch(
        self, candidates: list, eligible_indices: list, raw: str
    ) -> list:
        """Merge a combined Opus response ({"reviews": [...]}) back into candidates.

        Each verdict is matched to its candidate by symbol and merged via
        _merge_opus_revision (same field whitelist as the single-symbol path).
        Fail-safe: if the response is unparseable, lacks a "reviews" array, or is
        missing a symbol, the affected first-pass candidate(s) are kept unchanged.
        Escalation never drops a candidate.
        """
        final = list(candidates)
        parsed = self._parse_decision(raw) if raw else None
        reviews = parsed.get("reviews") if isinstance(parsed, dict) else None
        if not isinstance(reviews, list):
            logger.warning(
                "Opus combined escalation: response missing 'reviews' array -- "
                f"keeping all first-pass candidates | raw={(raw or '')[:200]!r}"
            )
            return final

        by_symbol = {
            str(r["symbol"]).upper(): r
            for r in reviews
            if isinstance(r, dict) and r.get("symbol")
        }
        for i in eligible_indices:
            c = candidates[i]
            symbol = str(c.get("symbol", "")).upper()
            verdict = by_symbol.get(symbol)
            if not isinstance(verdict, dict):
                logger.warning(
                    f"Opus combined escalation: no verdict for {symbol} -- "
                    "keeping first-pass candidate."
                )
                continue
            # Reuse the single-symbol field-merge by re-serializing the verdict.
            final[i] = self._merge_opus_revision(
                c, json.dumps(verdict, default=str), symbol
            )
        return final

    def _escalate_combined(
        self, signal_block: dict, candidates: list, eligible_indices: list
    ) -> list:
        """Evaluate ALL eligible high-conviction candidates in ONE Opus call.

        Replaces the former per-candidate Message Batch (N requests, async poll)
        with a single synchronous request carrying every eligible candidate plus
        the signal block ONCE. Benefits over the N-request batch:
          • The volatile signal block is sent a single time, not once per candidate.
          • Synchronous — no up-to-90s batch-poll latency inside the 5-minute
            real-time scan cycle (the Message Batch API is async and a poor fit
            for a latency-sensitive trade decision).
          • Pairs with the cached system prompt (KAIZEN-015): the ~6K static
            prefix is a cache READ, not re-sent N times.

        Fail-safe: on no client, API error, or empty/unparseable response, falls
        back to per-candidate sync escalation so the scan cycle always completes.
        """
        if not self._client:
            return self._escalate_sync_fallback(signal_block, candidates, eligible_indices)

        summarized_block = self._summarize_signal_block(signal_block)
        eligible = [candidates[i] for i in eligible_indices]
        user_message = self._build_batch_high_conviction_message(eligible, summarized_block)

        try:
            raw = self._call_claude(user_message, SYSTEM_PROMPT, high_conviction=True)
        except Exception as e:
            logger.error(
                f"Opus combined escalation: API error -- {e}. Falling back to sync."
            )
            return self._escalate_sync_fallback(signal_block, candidates, eligible_indices)

        if not raw:
            logger.warning(
                "Opus combined escalation: empty response -- falling back to sync."
            )
            return self._escalate_sync_fallback(signal_block, candidates, eligible_indices)

        return self._merge_opus_batch(candidates, eligible_indices, raw)

    def escalate_candidates(self, signal_block: dict, candidates: list) -> list:
        """
        Apply Opus escalation across a batch of first-pass (Sonnet) candidates.

        Each candidate whose technical confluence_score OR Sonnet macro_conviction
        meets HIGH_CONVICTION_SCORE earns a focused second-pass Opus review.
        The rest pass through untouched. Order and count are always preserved —
        escalation refines candidates, it never drops them.

        Dispatch logic:
          0 eligible  → return candidates unchanged (fast path, no API call).
          1 eligible  → one synchronous Opus call (decide_high_conviction).
          2+ eligible → ONE combined synchronous Opus call that reviews every
                        eligible candidate together (_escalate_combined) — one
                        Claude call, not N. Per-candidate sync fallback on failure.

        Cost switch (CLAUDE_INVOCATION_MODE): when escalation is disabled
        (mode "disabled") the candidates pass through untouched with no API call.
        The eligibility bar is active_escalation_threshold() — 9.5 in
        "high_conviction_only", 9.2 in "full".
        """
        if not _escalation_enabled():
            return candidates

        _threshold = active_escalation_threshold()
        eligible_indices = [
            i for i, c in enumerate(candidates)
            if max(
                c.get("confluence_score", 0) or 0,
                c.get("macro_conviction", 0) or 0,
            ) >= _threshold
        ]

        if not eligible_indices:
            return candidates

        if len(eligible_indices) == 1:
            # Single escalation — direct sync call.
            i = eligible_indices[0]
            c = candidates[i]
            logger.info(
                f"Opus escalation (sync): {c.get('symbol')} score "
                f"{c.get('confluence_score', c.get('macro_conviction', '?'))}"
            )
            final = list(candidates)
            final[i] = self.decide_high_conviction(signal_block, c)
            return final

        # 2+ eligible — ONE combined Opus call (not N per-candidate requests).
        logger.info(
            f"Opus combined escalation: {len(eligible_indices)} candidate(s) in ONE "
            f"call (symbols: {[candidates[i].get('symbol') for i in eligible_indices]})"
        )
        return self._escalate_combined(signal_block, candidates, eligible_indices)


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
        # Point D — governance modifier fields (populated below)
        "governance": {
            "penalty":        0.0,
            "adjusted_score": float(technical_score) if technical_score is not None else None,
            "reason":         "no_governance_flag",
        },
    }

    # -- Point D -- governance risk modifier (KAIZEN-011)
    # Applied first so the governance-adjusted score propagates through all
    # downstream gates (macro, structural re-check) and appears in the log.
    # Degrades to no-op when governance_signals is unavailable.
    _gov_adjusted_score: Optional[float] = technical_score
    if _GOVERNANCE_AVAILABLE and _governance_mod is not None and symbol:
        try:
            _raw_score = float(technical_score) if technical_score is not None else 0.0
            _adj, _modifier, _gov_reason = _governance_mod.apply_governance_modifier(
                symbol, _raw_score
            )
            out["governance"] = {
                "penalty":        _modifier,
                "adjusted_score": _adj,
                "reason":         _gov_reason,
            }
            _gov_adjusted_score = _adj
            # Re-check structural gate with governance-adjusted score.
            # structural_filter() is called upstream in the live bot on the *raw*
            # score; if governance pushes a borderline name below 7.5, catch it here.
            if (
                _modifier < 0.0
                and _adj < _governance_mod.STRUCTURAL_GATE
                and _raw_score >= _governance_mod.STRUCTURAL_GATE
            ):
                out["gate_passed"] = False
                out["reason"] = (
                    f"governance_score_below_threshold "
                    f"(raw={_raw_score:.2f} adj={_adj:.2f} "
                    f"gate={_governance_mod.STRUCTURAL_GATE:.1f})"
                )
                logger.info(
                    f"[GOVERNANCE] {symbol}: raw score {_raw_score:.2f} cleared "
                    f"structural_filter but governance adjustment {_modifier:+.2f} "
                    f"-> {_adj:.2f} drops it below the {_governance_mod.STRUCTURAL_GATE} "
                    f"gate. Entry blocked. ({_gov_reason[:80]})"
                )
                return out
        except Exception as _gov_exc:
            logger.warning(f"[GOVERNANCE] evaluate_entry: governance modifier failed for {symbol}: {_gov_exc}")

    # -- Point B -- macro entry gate (existing apply_macro_gate handles this)
    # Pass governance-adjusted score so macro log reflects the true composite score.
    macro = apply_macro_gate(
        candidate,
        watchlist_entry=watchlist_entry,
        technical_score=_gov_adjusted_score,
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
        _macro_conv = candidate.get("macro_conviction")
        if _macro_conv is None:
            logger.warning(  # C-P-053 2026-06-03: missing macro_conviction signals truncation
                f"[ClaudeDecider] {symbol}: macro_conviction absent from response — defaulting to 0"
            )
            _macro_conv = technical_score or 0
        hype = hype_detector.assess_hype_risk(
            symbol,
            float(_macro_conv or 0),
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
                    # Hard rule: protective puts must be <= 10% OTM. Default and
                    # floor to 0.90 of spot; options_broker also clamps defensively.
                    strike_pct=max(
                        float(hype.get("recommended_put_strike_pct", 0.90) or 0.90),
                        0.90,
                    ),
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
