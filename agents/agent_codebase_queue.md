# Agent CODEBASE Queue

## Task C-000: Scheduled task health check (STANDING — run every session first)
Check whether all BattureBot scheduled tasks fired at their expected times since your last run.

Tasks to verify:
- batture-trading-bot (DAILY 09:00)
- kaizen-edgar (DAILY 17:30)
- kaizen-swing (DAILY 18:30)
- kaizen-hold (DAILY 18:35)
- kaizen-moonshot (DAILY 18:40)
- kaizen-wheel (DAILY 18:45)
- kaizen-macro (DAILY 20:00)
- kaizen-codebase (DAILY 19:00)
- kaizen-coordinator (DAILY 02:00)
- batture-overnight (DAILY 01:30)

How to check:
1. Run: `schtasks /Query /FO CSV /V | ConvertFrom-Csv | Where-Object { $_.'Task Name' -match 'batture|kaizen' } | Select 'Task Name','Last Run Time','Last Result','Next Run Time'`
2. For any task with Last Result != 0 or Last Run Time = "N/A": investigate
3. Check corresponding log files in C:\Users\kewjr\BattureBot\logs\ for errors
4. For any task that didn't fire: diagnose why (missing executable, path error, user not logged in, etc.) and write a PENDING_REVIEW fix proposal to agent_codebase_log.md
5. For batture-trading-bot specifically: also check trading_bot_v2.log for startup errors

Write a brief health summary to agent_codebase_log.md every run, even if everything is green.

## Task C-001: API connection tests (run on first session and any time a new key is added)
Test every external data source in macro_sentinel.py. For each, run the fetch function directly
and report status: OK / EMPTY / ERROR / SKIPPED (no key).

Run from C:\Users\kewjr\BattureBot:
```
python -c "
import macro_sentinel as ms
print('GDELT:', ms.fetch_tension_score())
print('News:', ms.fetch_news_sentiment())
print('EIA:', ms.fetch_eia_energy())
print('FRED:', ms.fetch_fred_indicators())
print('Cloudflare:', ms.fetch_cloudflare_outages())
print('Reddit:', ms.fetch_reddit_trading_sentiment())
print('Google Trends:', ms.fetch_google_trends()[:1])
print('ACLED:', ms.fetch_acled_conflicts()[:1])
print('Alpaca (paper):', __import__('config').ALPACA_API_KEY[:6] + '...')
"
```

Also verify Alpaca connectivity:
```
python C:\Users\kewjr\BattureBot\check_trades.py
```

For any source returning ERROR: diagnose and write PENDING_REVIEW fix to agent_codebase_log.md.
For any source returning EMPTY: note whether it is expected (market closed, no events) or suspicious.
ACLED is currently returning 403 — known issue, account access pending. Log as KNOWN_ISSUE, skip.

## Task C-003: AIS Stream DNS Resolution Failure  [ASSIGNED BY COORDINATOR 2026-05-28]
STATUS: CLOSED 2026-06-10 (verified) — root cause was the defunct host `api.aisstream.io`
  (NXDOMAIN). Live code already corrected to `wss://stream.aisstream.io/v0/stream`
  (resolves 136.243.173.177); no `api.aisstream.io` refs remain anywhere. Live fetch
  returns 5 vessels at Taiwan Strait. DATA_UNAVAILABLE sentinel + DNS-failure classification
  (failures not cached, retry fresh) present. No action needed.
PRIORITY: HIGH (CLOSED)
DESCRIPTION: All four maritime chokepoint AIS fetches fail with `NameResolutionError: Failed to resolve 'api.aisstream.io'` on every scan cycle observed (2026-05-27). DNS resolution failure — not an API key issue. The Strait of Hormuz is an active crisis zone; maritime intelligence is unavailable exactly when it matters most.
CONTEXT: macro_sentinel.py — AIS fetch functions. Error: `requests.exceptions.ConnectionError: HTTPSConnectionPool: Max retries exceeded with url: ... Caused by NameResolutionError: <urllib3.connection.HTTPSConnection object>: Failed to resolve 'api.aisstream.io'`. Observed in trading_bot_v2.log all four scan cycles on 2026-05-27. Flagged by agent_macro as MAC-004.
EXPECTED OUTCOME: Determine whether (1) api.aisstream.io is reachable from this host, (2) the endpoint URL has changed, (3) aisstream.io has changed their API structure. If endpoint is defunct, document a replacement source candidate. Proposal only — no direct code changes.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-004: Reddit Sentiment Parser Silent Zero Output  [ASSIGNED BY COORDINATOR 2026-05-28]
STATUS: CLOSED 2026-06-10 — parser fix (directional_sentiment_available flag, Tradestie
  sentiment parsing, ApeWisdom merge) already in place and verified: ApeWisdom delivers 100
  tickers, 0/0 no longer misread as neutral. SELF_APPLIED + committed (e468649) signal_health
  tracking so the now-dark Tradestie source (api.tradestie.com server-side TLS failure, all
  clients) is visible on the dashboard + SIGNAL_SOURCE_STALE heartbeat. RESIDUAL (coordinator):
  Tradestie permanently dark → directional Reddit sentiment needs a REPLACEMENT source
  (agent_macro + brainstorming + sign-off). Graceful degradation in place; no live break.
PRIORITY: HIGH (CLOSED — residual escalated)
DESCRIPTION: reddit_trading_sentiment returns `{'bullish': 0, 'bearish': 0, 'neutral': 0}` on every scan cycle despite 100 tickers being fetched successfully. `wsb_extreme_bullish=False` appears to work. Sentiment categories are silently broken — macro overlay receives no Reddit sentiment signal.
CONTEXT: macro_sentinel.py — `fetch_reddit_trading_sentiment()` function. Observed in all scan cycles 2026-05-27. 100 tickers are fetched (implying the API call succeeds), but the sentiment dict is all zeros. Likely a field extraction issue where the bullish/bearish/neutral counts are being parsed from the wrong response key, or the response schema changed.
EXPECTED OUTCOME: Identify the parse error in the sentiment category extraction. Propose a fix to correctly extract bullish/bearish/neutral counts from the actual API response structure. Proposal only — no direct edits.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-005: Google Trends DATA_UNAVAILABLE Flag  [ASSIGNED BY COORDINATOR 2026-05-28]
STATUS: CLOSED 2026-06-10 (verified) — C-P-017 already implemented: fetch_google_trends()
  tracks attempted/failed/429 batch counts and returns
  [{"status":"DATA_UNAVAILABLE","reason":"429_rate_limited",...}] when ALL batches are
  429-throttled (lines 2391-2399). Matches the assigned outcome. No action needed.
PRIORITY: HIGH (CLOSED)
DESCRIPTION: `fetch_google_trends()` in macro_sentinel.py silently returns an empty list when all 5 regional queries receive consecutive 429 responses from Google. This is indistinguishable from "zero trend spikes detected" — the macro overlay receives no signal but also no indication that the data is unavailable. Under the current regime (hawkish Warsh, Iran deadlock), geopolitical trend spikes would be high-value signals. Silent failure masks their absence.
CONTEXT: Observed 2026-05-27 and 2026-05-28 — all 5 regional queries fail with `ResponseError('too many 429 error responses')`. Google is actively throttling the IP. Flagged by agent_macro as MAC-008 (2026-05-28 addendum).
EXPECTED OUTCOME: Propose a change to `fetch_google_trends()` (macro_sentinel.py) that (1) detects when all queries returned 429s and (2) returns a distinct sentinel value (e.g., `[{"status": "DATA_UNAVAILABLE", "reason": "429_rate_limited"}]`) rather than an empty list. This allows ClaudeDecider to treat the signal as missing data rather than confirmed silence. Proposal only — no direct code changes.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-002: Full code health check
CRITICAL: Read KAIZEN.md Codebase Agent Special Rules before proceeding.
Run in order:
1. python -c "import swing_trading_bot_v2, macro_sentinel, trade_decider, broker, notifier, daily_review, config, hold_classifier, execution_score, contrarian_monitor" — record any errors
2. pip list --outdated — flag any packages with known CVEs
3. Smoke test: bot init + all layer hasattr checks (moonshot/wheel/forex/futures)
4. Dead code scan: grep for functions defined but never called in *.py files
Classify all findings CRITICAL/HIGH/LOW.
Write ALL findings as PENDING_REVIEW proposals to agent_codebase_log.md.
NEVER modify any file directly. NEVER modify config.py under any circumstances.

## Task C-011: C-007 Targeted Diagnosis — SWING signal 833→3,551 root cause  [ASSIGNED BY COORDINATOR 2026-05-29]
PRIORITY: CRITICAL
DESCRIPTION: C-007 (assigned 2026-05-28) has not yet produced a diagnosis proposal. This task provides
  additional hypotheses for the 4.26x SWING signal inflation introduced by the 09:47am 2026-05-28 backtester.py
  modification. Coordinator code review identified 3 candidate root causes — test each and propose fix.

CANDIDATE CAUSES (test in order):

  1. SELL-side signals added in 09:47 modification (most likely — would roughly double+ signals):
     Run: buy_count = sum(1 for vs in swing_cal.values() for s in vs if s[1]=="BUY")
     Run: sell_count = sum(1 for vs in swing_cal.values() for s in vs if s[1]=="SELL")
     If SELL signals are large or dominate, the sell side was likely new/changed in 09:47 edit.
     Supporting evidence: spy_bear_map uses only `cl < e200` (no `e20<e50` requirement), which is
     more permissive than spy_bull_map `(cl>e200)&(e20>e50)` — would produce more SELL than BUY days.

  2. VolRatio threshold lowered (was 2.0x or higher, now hardcoded 1.5x at line 1150):
     If original was 2.0x, lowering to 1.5x admits substantially more signals across all tickers.

  3. MACD condition loosened (e.g., removed `mh > prev_mh` histogram-rising requirement):
     Test: what is signal count if you add `& (mh > prev_mh)` to macd_bull gate (already present).
     Verify line 1136: `(mh > prev_mh)` is present — confirm it was not previously absent.

EXPECTED OUTCOME:
  - Run backtester in test mode (or direct _build_swing_calendar call) with logging of BUY vs SELL counts.
  - Identify which gate change explains the 4x increase vs 2026-05-24 baseline of 833 signal days.
  - Propose the specific revert that restores ~833 signal days without removing intended signals.
  - Proposal only — no direct edits.

CONTEXT: backtester.py `_build_swing_calendar` (lines 1083-1184), `compute_spy_regime` (lines 605-614).
  The 09:47am 2026-05-28 modification is the only code change between 833 and 3,551 readings.
  No git history available — must diagnose from code logic and signal counting.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-006: backtester.py NameError — `n` not defined in `_append_scenario_detail`  [ASSIGNED BY AGENT_SWING 2026-05-28]
PRIORITY: CRITICAL
DESCRIPTION: `backtester.py` crashes on every run with `NameError: name 'n' is not defined` at line 2031 in `_append_scenario_detail`. The simulation runs to completion but the report writer aborts before `OUT_FILE.write_text()` — no metrics are ever persisted. All KAIZEN agents that depend on backtester.py for baseline/test metrics are BLOCKED.
CONTEXT: backtester.py line 2031:
  `w(f"  {layer:<10} {len(g):>7} {len(gw)/n(g)*100:>6.1f}%`
  `n` is used as a callable but is not defined in the function or any enclosing scope. The identical calculation on line 2043 uses `len(grp)` correctly. Root cause: `n(g)` is a typo for `len(g)`. Confirmed via systematic debugging — simulation completes (2063 trades), report writer crashes, file never written.
EXPECTED OUTCOME: Replace `n(g)` with `len(g)` on line 2031. Verify backtester runs end-to-end and writes `backtest_results.txt` with valid Sharpe/CAGR/DD/WinRate values.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-007: backtester.py SWING signal regression — 833 → 3,551 signal days  [ASSIGNED BY AGENT_SWING 2026-05-28]
PRIORITY: CRITICAL
DESCRIPTION: Between the 2026-05-24 production run (833 SWING signal days) and the 2026-05-28 run (3,551 signal days), SWING signals increased 4.26x with identical parameters (512 tickers, SWING_BB_PER=20, SWING_ADX_BREAK=25, SWING_RSI_BUY=40, SWING_VOL_FILTER=True). No config changes were made. backtester.py was last modified at 09:47am 2026-05-28. The inflated signals drive unrealistic trade counts (1,534 → 2,063) and astronomically large final equities, making backtester output unreliable for KAIZEN validation.
CONTEXT: `_build_swing_calendar` in backtester.py — the function that pre-scans SWING entries. Observed in backtest_kaizen_baseline.txt (today's run). Prior reliable run: backtest.log 2026-05-24 13:08. No git history available to diff. Signal days count from `len(swing_cal)` which counts unique trading dates. The SPY bull/bear maps, hold_dates_set, and ticker universe are the same — the difference must be in signal logic or data pre-processing introduced in the 09:47 modification.
EXPECTED OUTCOME: Identify what changed in backtester.py as of 09:47am 2026-05-28 that caused the 4x signal increase. Compare `_build_swing_calendar` logic and indicator pre-computation. Restore to behavior producing ~833 signal days or document why 3,551 is correct. Proposal only — no direct edits without coordinator approval.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-008: wheel_layer.py — Allocation math bug (alloc_per_slot divided by WHEEL_MAX)  [ASSIGNED BY COORDINATOR 2026-05-29]
PRIORITY: CRITICAL
DESCRIPTION: wheel_layer.py line 173 computes `alloc_per_slot = equity * WHEEL_ALLOC / WHEEL_MAX`. WHEEL_ALLOC = 0.10 is documented as "10% equity per wheel slot (30% total max)". Dividing by WHEEL_MAX=3 silently reduces each slot to 3.3% of equity instead of 10%, making total wheel exposure 10% instead of 30%. Wheel positions are 3x undersized — this is a silent capital allocation error, not a parameter tuning choice.
CONTEXT: wheel_layer.py line 29: `WHEEL_ALLOC = 0.10  # 10% equity per wheel slot (30% total max)`. Line 173: `alloc_per_slot = equity * WHEEL_ALLOC / WHEEL_MAX`. Flagged by agent_wheel night session N-002 (2026-05-29).
EXPECTED OUTCOME: Replace line 173 with `alloc_per_slot = equity * WHEEL_ALLOC`. Verify that with equity=$100,000, WHEEL_MAX=3, WHEEL_ALLOC=0.10, each slot receives $10,000 and total wheel exposure = $30,000. Proposal only — present for coordinator approval before editing.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-010: Compliance scanner 403 on stop/TP bracket legs  [ASSIGNED BY COORDINATOR 2026-05-29]
PRIORITY: HIGH
DESCRIPTION: trading_bot_v2.log 2026-05-28 14:32 shows compliance scanner failing to place stop/TP
  bracket legs for BAC, FXY, GLD, SMH with HTTP 403 Forbidden. Bot reports "3 remediated" (hedge
  orders via separate API call) but stop and TP legs are not placed. Positions have no stop protection.
CONTEXT: swing_trading_bot_v2.py compliance scanner section. Errors observed:
  [ERROR] COMPLIANCE: stop placement failed for BAC: 403 Client Error: Forbidden
  [ERROR] COMPLIANCE: TP placement failed for FXY: 403 Client Error: Forbidden
  [ERROR] COMPLIANCE: TP placement failed for GLD: 403 Client Error: Forbidden
  [ERROR] COMPLIANCE: stop placement failed for SMH: 403 Client Error: Forbidden
  This is distinct from the entry bracket order bug. This is a remediation order failure.
  The 403 is an authorization/policy rejection (not 422 unprocessable). Possible causes:
  wrong side field, exceeds position quantity, or unsupported order type for ETF/futures proxies.
EXPECTED OUTCOME: Read the compliance scan stop/TP order construction logic in swing_trading_bot_v2.py.
  Identify why Alpaca paper API returns 403 for these orders. Propose a specific fix. Proposal only.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-009: wheel_layer.py — called_away silent failure when equity API unavailable  [ASSIGNED BY COORDINATOR 2026-05-29]
PRIORITY: MEDIUM
DESCRIPTION: wheel_layer.py line 269: `if sym not in assigned_symbols and assigned_symbols:`. When equity_broker.get_all_positions() raises an exception (line 220), assigned_symbols = set() is falsy — the called_away branch never fires. This correctly prevents false positives, but there is no downstream signal that detection is unavailable. In real-money mode, if the equity API is consistently unavailable, a CC position that has been called away could remain open indefinitely, creating naked call risk.
CONTEXT: wheel_layer.py lines 218-270. The exception at line 220 logs a WARNING that positions could not be fetched, but the called_away guard at line 269 silently prevents detection without any additional signal. Flagged by agent_wheel night session N-002 (2026-05-29).
EXPECTED OUTCOME: When assigned_symbols is empty due to an exception (not just an empty portfolio), add a second WARNING log at the point of the called_away guard indicating that called_away detection is unavailable this cycle. Consider adding a boolean flag `equity_fetch_failed` set in the exception handler to distinguish the two cases. Proposal only — present for coordinator approval.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-012: backtester.py — Wire SWING dead-code constants into signal logic  [ASSIGNED BY COORDINATOR 2026-05-30]
PRIORITY: HIGH
DESCRIPTION: Three SWING constants are defined but never referenced in backtester.py signal logic.
  They cannot be tested via KAIZEN until they are wired in:
  - SWING_ADX_BREAK = 25.0 (line 65) — entry logic at line 1141 hardcodes `adx > 25` directly
  - SWING_RSI_BUY  = 40    (line 70) — entry logic at line 1144 hardcodes `rsi >= 45`
  - SWING_RSI_SELL = 60    (line 71) — entry logic at line 1145 hardcodes `rsi >= 30`/`rsi <= 55`
  This blocks agent_swing S-002 (ADX threshold testing, RSI window testing) until wired.
CONTEXT: backtester.py lines 65, 70-71 (definitions); lines 1141, 1144, 1145 (hardcoded literals
  that should reference the constants). Documented across agent_swing runs 1-7 (S-001).
  Coordinator decision: C-P-027 Option A adopted (2026-05-30) — official baseline is
  Sharpe=0.2008, CAGR=956.28%, DD=28.7%, WR=56.2%. Wiring unlocks S-002.
EXPECTED OUTCOME: Replace the three hardcoded literals with the module-level constants so that
  `bt.SWING_ADX_BREAK = <value>` / `bt.SWING_RSI_BUY = <value>` / `bt.SWING_RSI_SELL = <value>`
  actually affect backtest output. Propose the three-line substitution; no other logic changes.
  After wiring, agent_swing can test ADX thresholds (25→20, 25→30) and RSI bounds.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-011: backtester.py -- HOLD base trail literal prevents parameterized kaizen testing  [ASSIGNED BY AGENT_HOLD 2026-05-29]
PRIORITY: LOW
DESCRIPTION: In backtester.py line 827, the graduated trail base tier uses a hardcoded literal
`0.20` rather than the module-level constant `HOLD_TRAIL_PCT` (line 84). This means:
  1. HOLD_TRAIL_PCT is effectively dead code in production (PF_GRAD_TRAIL=True).
  2. Any KAIZEN test of the base trail width cannot be done by patching the module constant.
     agent_hold H-007 was blocked because `bt.HOLD_TRAIL_PCT = 0.25` has no effect.
  3. The graduated trail tiers (0.10, 0.15, 0.20) are all hardcoded -- none are constants.
CONTEXT: backtester.py line 827: `_trail_pct = 0.20` (inside `if graduated_trail:` block,
  `elif _gain_pct < 0.5` branch). Module constant `HOLD_TRAIL_PCT = 0.20` at line 84 is only
  used at line 829 (`else: _trail_pct = HOLD_TRAIL_PCT`) when graduated_trail=False.
EXPECTED OUTCOME: Replace hardcoded literals at lines 822-827 with module-level constants:
    HOLD_TRAIL_TIER_100 = 0.10   # trail pct when gain >= 100%
    HOLD_TRAIL_TIER_50  = 0.15   # trail pct when gain >= 50%
    HOLD_TRAIL_PCT      = 0.20   # base trail pct (gain < 50%) -- already defined
  Then the `if graduated_trail:` block uses these constants instead of literals.
  This makes all three tiers patchable for kaizen testing without modifying backtester.py.
CONSTRAINT: Proposals only -- follow KAIZEN.md Codebase Agent Special Rules.

## Task C-013: agent_runner.ps1 — Fix session UUID cross-contamination across agents  [ASSIGNED BY COORDINATOR 2026-05-30]
PRIORITY: CRITICAL
DESCRIPTION: Multiple kaizen agents (hold, macro, moonshot confirmed) fail because they pick up
  the same stale session UUID via `Get-MostRecentSession` or equivalent function in agent_runner.ps1.
  Two root-cause bugs documented in codebase log:
  (1) C-P-023: If rate-limit wait exceeds ~5 hours, the --resume session UUID becomes invalid
      (Anthropic expires it). The runner retries with the same stale UUID and exits code 1 in 3s.
      Fix: drop --resume and start fresh if elapsed > 3 hours since last valid response.
  (2) C-P-029: agent_hold and agent_macro both picked up the SAME UUID
      (c4697322-908e-4477-9070-d639c7bb0801) in the same session — a cross-agent contamination
      bug. Two different agents should never share a session JSONL file.
      Root cause: Get-MostRecentSession is not agent-scoped. It returns the most recent JSONL file
      globally, not per-agent. When agent_macro ran after agent_hold, it picked up hold's session.
      Fix: scope session lookup to the agent's own prior sessions (by prompt/system-prompt hash,
      or by writing a per-agent session pointer file at the start of each successful run).
CONTEXT: agent_runner.ps1 (session management / resume logic). C-P-023 and C-P-029 in
  agent_codebase_log.md. Confirmed victims: kaizen-hold (5/29), kaizen-macro (5/29, 5/30),
  kaizen-moonshot (5/29). kaizen-codebase and kaizen-swing succeeded because they ran first.
EXPECTED OUTCOME: (1) Stale-UUID timeout: detect elapsed > 3h → start new session instead of
  --resume. (2) Cross-agent isolation: session lookup must be scoped to the specific agent.
  After fix, all 6 kaizen agents should complete their runs independently without UUID collisions.
  Proposals only — present for coordinator approval before any edit to agent_runner.ps1.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-014: backtester.py — Add WHEEL layer simulation  [ASSIGNED BY COORDINATOR 2026-05-31 | ESCALATED CRITICAL 2026-06-06]
STATUS: CLOSED 2026-06-08 — C-P-077 design deployed; backtester.py has 45 WHEEL references including `_build_wheel_calendar()`, `WHEEL_SIM_DELTA` and all exit reasons. agent_wheel unblocked for W-001 testing.
PRIORITY: CRITICAL (CLOSED)
DESCRIPTION: backtester.py has no WHEEL layer simulation. The WHEEL layer is a live CSP/CC
  options premium strategy. Without a backtester model, agent_wheel cannot produce KAIZEN gate
  checks (Sharpe/CAGR/drawdown). W-001 has been BLOCKED since Run 1 (2026-05-28), now 32
  consecutive blocked runs (7 days since assignment, 0 proposals).
CONTEXT: grep "WHEEL|WheelLayer|wheel_layer|target_delta" backtester.py → 0 matches (confirmed
  multiple times by agent_wheel runs 1-32). backtester.py simulates SWING, HOLD, MOONSHOT, FOREX.
  A WHEEL model needs: sell CSP/CC premium logic, theta decay proxy, delta-parameterized contract
  selection, assignment/rolling mechanics. Simpler proxy acceptable (e.g., fixed premium yield per
  slot x signal days x win rate) if full options simulation is out of scope.
EXPECTED OUTCOME: Propose a minimal viable WHEEL simulation that allows target_delta (0.25 to 0.20
  or 0.30) to produce measurable Sharpe/CAGR/drawdown delta in backtest. Proposal only — design
  first, no code until coordinator approves approach. **This task MUST produce a design proposal
  this session. If coordinator Pass 25 arrives with no C-P-XXX proposal for this task, coordinator
  will design the model directly and bypass agent_codebase for this item.**
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-015: wheel_layer.py — Extract target_delta to WHEEL_CSP_DELTA module constant  [ASSIGNED BY COORDINATOR 2026-05-31]
PRIORITY: HIGH
DESCRIPTION: target_delta=0.25 is hardcoded as a literal in three separate locations in
  wheel_layer.py (lines 151, 297, 336). There is no module-level WHEEL_CSP_DELTA constant.
  This prevents KAIZEN Step 3 isolation — changing a single constant does not affect all three
  sites, making parameter testing unreliable.
CONTEXT: wheel_layer.py:
  line 151: target_delta=0.25  (check_entries CSP leg)
  line 297: target_delta=0.25  (assignment_to_cc CC leg)
  line 336: target_delta=0.25  (roll logic)
  Confirmed by agent_wheel in runs 1-14. No WHEEL_CSP_DELTA grep match found.
EXPECTED OUTCOME: Propose adding WHEEL_CSP_DELTA = 0.25 at module level (near line 29) and
  replacing all three hardcoded literals with WHEEL_CSP_DELTA. Zero-behavior-change refactor.
  Proposal only — do not edit until coordinator approves.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-016: morning_scan.py — ADX gate condition misaligned with backtester  [ASSIGNED BY COORDINATOR 2026-05-31]
PRIORITY: HIGH
DESCRIPTION: morning_scan.py _check_swing_row() uses adx_val >= 20 to admit trending entries.
  backtester.py line 1141 (after C-P-031) uses adx > SWING_ADX_BREAK (= 25). The live scan
  admits stocks with ADX 20-24 that would never qualify in the backtest. This is a live/backtest
  discrepancy — the bot enters trades that its own historical validation system would reject.
  C-P-037 filed in agent_codebase_log.md with proposed fix (one-line change).
CONTEXT: morning_scan.py _check_swing_row() — search for adx_val >= 20 or similar.
  backtester.py line 1141: trending = adx.notna() & (adx > SWING_ADX_BREAK).
  SWING_ADX_BREAK = 25.0 (backtester.py line 65). C-P-037 full proposal in codebase log.
EXPECTED OUTCOME: Locate the ADX gate in morning_scan.py. Confirm the discrepancy. Propose
  exact line change to align with adx > SWING_ADX_BREAK. Also propose how to share the
  constant between files to prevent future drift. Proposal only.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-017: options_broker.py — FAILED orders silently recorded as live positions  [ASSIGNED BY COORDINATOR 2026-05-31]
PRIORITY: MEDIUM
STATUS: CLOSED 2026-06-09 — C-P-038 DEPLOYED. moonshot_layer.py line 153 confirmed:
  `if order is None or order.get("id") in ("FAILED", "SIMULATED"):` — guard is present and correct.
  Verified by agent_moonshot (Pass 26) and coordinator code inspection today. No further action needed.
DESCRIPTION: options_broker.place_options_order() returns {"id": "FAILED", "status": "error"}
  on exception (lines 280-288) rather than None. moonshot_layer.check_entry() only guards
  if order is None (line 153). A failed/rejected order IS silently recorded as a live position
  in moonshot_positions.json. Next check_exits() cycle tries to sell a contract never bought.
  C-P-038 filed in agent_codebase_log.md.
CONTEXT: options_broker.py lines 280-288 (exception path returns FAILED dict).
  moonshot_layer.py line 153 (if order is None check). moonshot_positions.json is the live store.
EXPECTED OUTCOME: Propose guard change to check order.get("id") in ("FAILED", "SIMULATED")
  in addition to order is None. Also propose SIMULATED positions be flagged sim=True.
  Proposal only.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-018: agent_runner.ps1 — Zombie claude.exe process accumulation  [ASSIGNED BY COORDINATOR 2026-05-31]
PRIORITY: HIGH
DESCRIPTION: 57+ zombie claude.exe processes accumulate from kaizen agent runs. agent_runner.ps1
  uses & $CLAUDE_BIN @runArgs with no PID capture, so claude.exe child processes become orphans.
  Over 7 agents x 8 attempts = 57 zombies and growing. $agentRunStart (C-P-032, line 336) is
  available for timestamp-scoped cleanup. C-P-039 filed in codebase log with full 3-block proposal.
CONTEXT: agent_runner.ps1 line 337 (claude invocation, no Start-Process -PassThru).
  $agentRunStart at line 336. C-P-030 (CRITICAL) and C-P-039 in agent_codebase_log.md.
  One-time manual cleanup: Get-Process claude | Where MainWindowTitle -ne 'Claude' | Stop-Process -Force
EXPECTED OUTCOME: Review C-P-039 three-block proposal. Verify safety guards (PID snapshot,
  MainWindowTitle guard for interactive app, timestamp filter). Confirm no cross-agent kill risk.
  Proposal only — present for coordinator approval before any edit to agent_runner.ps1.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-019: moonshot_layer.py — Double get_options_chain() call per entry  [ASSIGNED BY COORDINATOR 2026-05-31]
PRIORITY: LOW
DESCRIPTION: moonshot_layer.check_entry() calls get_options_chain(symbol) at line 134 to
  fetch mid price and expiry. Then select_contract() internally calls get_options_chain(symbol)
  again at options_broker.py:201. Each call iterates up to 3 expirations with time.sleep(0.2)
  per expiry. Two full yfinance chain fetches per moonshot candidate = doubled rate exposure
  and ~1.2s extra latency per symbol scanned.
CONTEXT: moonshot_layer.py line 134 (first fetch); options_broker.py line 201 (second fetch
  inside select_contract()). Flagged by agent_moonshot sessions 4–13 (10 consecutive sessions).
EXPECTED OUTCOME: Propose either (a) passing the pre-fetched chain dict into select_contract()
  as an optional parameter, falling back to internal fetch if not provided, OR (b) caching the
  chain per-symbol within the entry check loop so the second call hits cache. Proposal only —
  no direct edits until coordinator approves approach.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-020: moonshot_layer.py — DTE-21 boundary causes silent $0 P&L on theta exits  [ASSIGNED BY COORDINATOR 2026-05-31]
PRIORITY: LOW
DESCRIPTION: get_options_chain() hard-codes a 20 DTE floor (options_broker.py:130).
  MOON_DTE_EXIT = 21 (moonshot_layer.py:27). When a position reaches 21-22 DTE and triggers
  a theta exit, check_exits() fetches the chain for current premium. A contract at exactly
  DTE=21 on expiry day may fall into the chain's 20-DTE gap boundary and be missing from the
  returned list. Fallback at moonshot_layer.py:219-220 substitutes entry_premium, reporting
  $0 P&L on a real exit. Rare but deterministic when it occurs.
CONTEXT: options_broker.py line 130 (20 DTE floor); moonshot_layer.py line 27 (MOON_DTE_EXIT=21);
  moonshot_layer.py lines 219-220 (entry_premium fallback). Flagged sessions 4-13 (10 sessions).
EXPECTED OUTCOME: Propose either (a) lowering the chain fetch floor to 14 DTE so DTE=21
  contracts are always included, OR (b) fetching current bid/ask by passing the contract
  symbol/ID directly rather than filtering by DTE. Proposal only.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-021: backtester.py — Add SWING_MIN_SCORE constant and entry gate  [ASSIGNED BY COORDINATOR 2026-05-31]
STATUS: CLOSED 2026-06-10 (verified) — already implemented as C-P-044: SWING_MIN_SCORE = 7.5
  (line 72) + gate `if conf_score < SWING_MIN_SCORE: continue` (line 1123) in _simulate_one.
  S-004 unblocked. No action needed.
PRIORITY: HIGH (CLOSED)
DESCRIPTION: backtester.py has no SWING_MIN_SCORE constant and no conf_score entry gate in
  _simulate_one. S-004 (agent_swing) is BLOCKED because bt.MIN_SCORE = 8.0 is structurally
  inert — never read by _simulate_one. The live bot gates entries at MIN_SCORE_TREND=7.5
  (swing_trading_bot_v2.py line 148, used at line 1925), creating a live-bot/backtester
  divergence: backtester admits all conf_scores; live bot rejects below 7.5.
CONTEXT: backtester.py — no SWING_MIN_SCORE constant exists (verified by agent_swing S-004
  run 1, 2026-05-31 via verify_min_score.py). _simulate_one entry loop (~lines 976-1025):
  conf_score used only for risk sizing, never as gate. SWING constants section lines 63-75.
  Initial value recommended: 7.5 (matches live-bot MIN_SCORE_TREND). Test sequence: 7.5→8.0
  and 7.5→7.0 to bracket optimum vs quant agent's finding.
EXPECTED OUTCOME: Propose:
  1. Add SWING_MIN_SCORE = 7.5 to SWING constants section (after line 71, near RSI constants)
  2. Add `if conf_score < SWING_MIN_SCORE: continue` in _simulate_one entry loop
     (immediately after `if sym in open_trades: continue`, ~line 981)
  Zero behavior change at 7.5 vs current permissive backtester is acceptable — confirms the
  wiring works before S-004 tests 8.0 and 7.0 variants. Proposal only.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-022: backtester.py — SWING_BB_PER and related constants are dead code  [ASSIGNED BY AGENT_SWING 2026-06-01]
PRIORITY: LOW
DESCRIPTION: SWING_BB_PER (line 61), SWING_BB_STD (line 62), SWING_BB_W_EQ (line 66),
  and SWING_BB_W_FX (line 67) are defined but never referenced outside precompute().
  The precomputed columns bb_upper, bb_lower, bb_width, upper_touches_60, lower_touches_60
  (lines 363-421) are computed but never read by _build_swing_calendar or _simulate_one.
  Exit logic uses fixed percentage targets (entry_price * 1.06 / 1.12), not BB bands.
  Testing SWING_BB_PER produces zero delta — confirmed by code inspection (no references
  outside precompute()). This blocks agent_swing from testing BB_PERIOD improvements.
  Discovered during agent_swing S-005 scope analysis (2026-06-01 run 15).
CONTEXT: backtester.py:
  line 61: SWING_BB_PER = 20
  line 62: SWING_BB_STD = 2
  line 66: SWING_BB_W_EQ = 0.10 (never used)
  line 67: SWING_BB_W_FX = 0.15 (never used)
  lines 363-421: bb_upper, bb_lower, bb_width, upper_touches_60, lower_touches_60 (all dead)
  _build_swing_calendar (lines 1083-1189): no reference to bb columns
  _simulate_one: no reference to bb columns
EXPECTED OUTCOME: Propose ONE of:
  A. Wire bb_width into _build_swing_calendar as an entry filter (e.g., require
     bb_width >= SWING_BB_W_EQ to filter out low-volatility squeeze conditions).
     This is a feature addition that makes SWING_BB_PER testable via KAIZEN.
  B. Add comments to precompute() clarifying that BB columns are retained for
     external callers (e.g., live bot, morning scan) but are not used in backtester
     simulation — and remove SWING_BB_W_EQ / SWING_BB_W_FX if truly unused everywhere.
  Classify approach A vs B by severity and value. Proposal only.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-023: swing_trading_bot_v2.py — TIME_STOP_DAYS=30 vs backtester optimum=15  [ASSIGNED BY AGENT_SWING 2026-06-01]
PRIORITY: MEDIUM
DESCRIPTION: Live bot uses TIME_STOP_DAYS=30 (swing_trading_bot_v2.py line 151).
  backtester.py SWING_TIME_STOP=15 was confirmed local optimum in S-005 (2026-06-01):
  - TIME_STOP=12: REJECTED (Sharpe -11.2%, DD +3.7pp, CAGR -3.3%)
  - TIME_STOP=15: BASELINE (local optimum)
  - TIME_STOP=20: REJECTED (Sharpe -1.4%, DD +11.1pp, CAGR -35.6%)
  Based on the 20-day result (DD=39.8%), 30 days would likely cause even more severe
  drawdown expansion. Live bot is holding stalled positions 2x longer than the
  backtester-validated optimum. This is a live-bot/backtester divergence.
CONTEXT: swing_trading_bot_v2.py line 151: TIME_STOP_DAYS = 30.
  backtester.py line 63: SWING_TIME_STOP = 15. S-005 run 2 results:
  kaizen_swing_s005_r2_results.txt. agent_swing_log.md run 15 (2026-06-01).
EXPECTED OUTCOME: Review the logic behind TIME_STOP_DAYS=30 in the live bot.
  Determine whether it was intentionally set differently from the backtester, or
  whether it was set before the backtester had a time-stop parameter. Propose
  whether TIME_STOP_DAYS should be reduced to 15 (or left at 30 with justification).
  Proposal only — no direct edits.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.


## Task C-024: backtester.py — Unreachable else branch in score-sizing block after SWING_MIN_SCORE gate  [ASSIGNED BY COORDINATOR 2026-06-01]
PRIORITY: LOW
DESCRIPTION: After deploying C-P-044 (SWING_MIN_SCORE=7.5 entry gate), the else branch
  in the score-weighted position sizing block (backtester.py ~line 993-994) is now
  unreachable dead code. The gate `if conf_score < SWING_MIN_SCORE: continue` ensures
  any execution that reaches the sizing block has conf_score >= 7.5. The else branch
  handles conf_score < 7.5 with _risk_pct = 0.010, which can never trigger.
CONTEXT: backtester.py _simulate_one entry loop.
  Line 983-984: `if conf_score < SWING_MIN_SCORE: continue` (new gate)
  Line 993-994: `else: _risk_pct = 0.010` (now unreachable — handles sub-7.5 scores)
  Flagged by code reviewer during C-P-044 review (2026-06-01).
EXPECTED OUTCOME: Propose ONE of:
  A. Add a comment to the else branch: `# unreachable after SWING_MIN_SCORE gate;
     retained as defensive fallback if gate is disabled` — documents the dead code
     without removing it (safe for future gate removal).
  B. Remove the else branch entirely if SWING_MIN_SCORE is considered permanent,
     and document the change in the commit message.
  No behavioral change in either case. Proposal only.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.


## Task C-025: position_monitor.py / bp_encumbrance — Hedge rounding-to-100 permanently blocks QQQ/SMH  [ASSIGNED BY COORDINATOR 2026-06-02]
STATUS: INVESTIGATED 2026-06-02 — C-P-052 PENDING_REVIEW filed in agent_codebase_log.md
PRIORITY: HIGH
DESCRIPTION: The BP_ENCUMBRANCE guard requires a protective hedge for any position
  whose notional value exceeds 20% of account equity. The hedge sizing math rounds
  to the nearest 100 shares (or 1 options contract = 100 shares). At current equity
  (~$98,551) and QQQ price (~$738), a 20% equity position = ~$19,710 notional =
  ~26 shares, well below 100. The hedge math rounds to 100 shares = 0 contracts,
  which is an impossible hedge requirement. Every QQQ and SMH entry attempt fails
  with this BP_ENCUMBRANCE rejection for the entire trading day. Also seen:
  available_bp goes deeply negative ($-55,756) because the encumbrance calculation
  for the rounded hedge exceeds the position value.
  Observed continuously on 2026-06-01: QQQ (~77 shares, ~$55-57K notional) rejected
  all day; SMH (~38 shares) rejected all day. SPY bracket orders also rejected due
  to deeply negative available_bp flowing from the encumbrance miscalculation.
CONTEXT: position_monitor.py (or bp_encumbrance module) — hedge contract sizing logic.
  Related agent_position_monitor_log.md entries: 2026-06-01 (all rejections).
  Also related: active_hedges.json DDOG260918P00070000 orphan entry still present
  (order ID: 464278ba-652b-43d2-9785-7e509430bf72 — user must cancel via Alpaca).
EXPECTED OUTCOME: Propose ONE of:
  A. Fractional hedge: allow partial contracts (0.25, 0.5) or skip hedge requirement
     when position_shares < 50 (below round-lot threshold where 1 contract meaningful).
  B. Raise encumbrance threshold: require hedge only when position covers 1+ full
     options contracts (i.e., position_shares >= 100), not at 20% equity.
  C. Stale-hedge cleanup: add a routine to purge active_hedges.json entries where
     the underlying position no longer exists (also resolves DDOG orphan pattern).
  Proposal(s) only — no direct code edits. Proposals to agent_codebase_log.md.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-026: trade_decider.py — ClaudeDecider JSON truncation causing parse failures  [ASSIGNED BY COORDINATOR 2026-06-02]
STATUS: DEPLOYED 2026-06-03 — C-P-053 applied by coordinator (max_tokens 2048→4096 + truncation logging). C-026 CLOSED.
PRIORITY: CRITICAL

## Task C-027: swing_trading_bot_v2.py — AAPL THRESHOLD TIE causes entry/exit loop on same scan cycle  [ASSIGNED BY COORDINATOR 2026-06-03]
STATUS: CLOSED 2026-06-05 — Verified in code: lines 3928-3933 of swing_trading_bot_v2.py document "The old score-tie and sub-threshold conviction-band exits were removed." Live score no longer drives any exit. No fix needed.
PRIORITY: HIGH (CLOSED)
DESCRIPTION: Bot log shows AAPL opening entry at score 8.0 and immediately closing "THRESHOLD TIE" within the same scan cycle, twice on June 2 (14:24:27 and 14:33:13 ET). Any symbol scoring exactly at the entry threshold boundary enters and immediately exits on every scan interval, generating real round-trip commissions every scan cycle.
CONTEXT: swing_trading_bot_v2.py — exit threshold evaluator. Exit logic likely uses score <= threshold rather than score < threshold, causing it to fire on score == threshold. Bot log ~14:24:27 and ~14:33:13 June 2, 2026. Flagged by agent_macro session 3 2026-06-02.
EXPECTED OUTCOME: Investigate the exit threshold comparison in swing_trading_bot_v2.py. If exit uses `score <= threshold` where it should use `score < threshold`, propose the single-character fix. Confirm the fix prevents same-cycle entry/exit for boundary scores. Proposal only — no direct edits.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-028: swing_trading_bot_v2.py — Add structured stop-trail and stop-exit logging  [ASSIGNED BY COORDINATOR 2026-06-03]
STATUS: CLOSED 2026-06-05 — Verified: _STOP_TRAIL_LOG_PATH/HEADER at lines 262-266, _STOP_AUTOPSY_LOG_PATH/HEADER at lines 263/316. logs/stop_trail_log.csv (98 rows, correct 14-col schema). logs/stop_autopsy_log.csv present. Both implemented and logging.
PRIORITY: MEDIUM (CLOSED)
DESCRIPTION: data/stop_autopsy_log.csv and data/stop_trail_log.csv do not exist. The overnight agent's N-003 calibration task has been silently empty for the entire project lifetime. Without these files, stop aggressiveness cannot be calibrated — we cannot determine whether stops are triggering too early, too late, or missing entirely. This is a structural gap in the KAIZEN feedback loop.
CONTEXT: swing_trading_bot_v2.py — stop-trail update path (_update_trailing_stops, monitor_positions BE-lock trigger) and stop-exit recording path (wherever stop_loss exits are logged to trade_log.jsonl). agent_macro overnight N-003 (2026-06-03). The agent_mac night session specified the exact schema needed.
EXPECTED OUTCOME: Propose code additions (NOT modifications to existing logic) that write:
  1. data/stop_trail_log.csv — on every stop tightening event: {symbol, date, trigger_price, prior_stop, new_stop, MFE_at_update, hold_days}
  2. data/stop_autopsy_log.csv — on every stop-loss exit: {symbol, entry_date, exit_date, entry_price, stop_exit_price, MFE_before_stop, eventual_5d_close}
  Eventual_5d_close can be written as NULL initially and back-filled by a separate utility if needed.
  Proposal only — no direct edits without coordinator sign-off.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-029: Codebase-wide VSCO → VSXY ticker reference check  [ASSIGNED BY COORDINATOR 2026-06-03]
STATUS: CLOSED 2026-06-03 — Coordinator grep of all .py files confirmed zero "VSCO" matches. No stale references exist in Python source. watchlist.json already uses VSXY. No code changes required.
PRIORITY: MEDIUM (CLOSED)

## Task C-030: swing_trading_bot_v2.py — Concentration guard 100-share round-lot blocking high-priced stocks  [ASSIGNED BY COORDINATOR 2026-06-03]
STATUS: CLOSED 2026-06-05 — Verified: lines 2171-2187 replaced min-lot guard with `int(equity * CONCENTRATION_CAP_PCT / price)`. Comment at 2172-2174 documents the old 100-share check was removed for high-priced names. Fractional lot sizing is live.
PRIORITY: HIGH (CLOSED)
DESCRIPTION: The bot's concentration guard requires a 100-share minimum lot for hedged positions. For stocks priced above ~$300/share, 100 shares exceeds account equity (~$98K), making any entry impossible. EQIX ($1,104/share) scored 10.5 on 2026-06-03 — the highest-conviction signal of the session — but was permanently blocked. GS ($1,037) scored 8.5 and was also blocked. The bot is systematically excluded from its best setups on high-priced names. On June 2-3, AAPL (at ~$314) was the only equity the bot could trade.
CONTEXT: swing_trading_bot_v2.py — concentration guard position sizing logic. Look for the 100-share round-lot requirement in the position sizing / hedge sizing path. Error message from agent_macro daytime 2026-06-03: "CONCENTRATION GUARD BLOCKS THIS ENTRY. At $1,104/share, a 100-share lot = $110,400 (>100% of $98K equity)." Also check: does Alpaca paper API support odd-lot equity orders (< 100 shares)? If yes, the fix is to compute max_shares = int(equity * 0.15 / price) and use that, with a minimum of 1 share. If Alpaca paper requires 100-share lots, document as permanent constraint.
EXPECTED OUTCOME: Propose ONE of:
  A. For stocks priced > $300/share: use max lot = int(equity * 0.15 / price), with floor of 1 share. Remove the 100-share minimum for the position itself (hedge may still require options contracts, but position should not be blocked by lot size).
  B. Confirm Alpaca paper requires 100-share round lots for all equity orders — if so, document as permanent constraint and propose removing high-priced stocks from the watchlist scope until equity grows.
  C. Verify if Alpaca paper supports fractional shares (many brokers allow this in paper mode). If yes, propose enabling fractional=True on position orders for stocks > $300/share.
  Proposals only — no direct edits without coordinator sign-off.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-031: logs/stop_trail_log.csv — schema reset after BattureBot-Main service stop  [ASSIGNED BY COORDINATOR 2026-06-03]
PRIORITY: LOW (CLOSED)
STATUS: CLOSED 2026-06-05 — Verified: logs/stop_trail_log.csv has 98 rows with correct 14-column header (timestamp,symbol,side,entry_price,current_price,unrealized_pct,current_stop,distance_to_stop_pct,distance_to_stop_atr,high_water_mark,pullback_from_hwm_pct,live_score,multiplier_used,conviction_state). File auto-created successfully. — coordinator archived corrupted file (moved to logs/stop_trail_log_archive_pre_20260603.csv and deleted the original). Bot will auto-create a new 14-column file on next stop-trail write event.
DESCRIPTION: stop_trail_log.csv had an old 11-column schema header (timestamp,symbol,side,entry_price,current_price,unrealized_pct,old_stop,new_stop,atr,multiplier,action_taken) from the BattureBot-Main service instance that was running old code since 2026-05-29. The current swing_trading_bot_v2.py writes 14 columns (_STOP_TRAIL_HEADER). The schema mismatch corrupted downstream N-003 overnight calibration reads. Root cause (C-P-057 double-instance) is now resolved — BattureBot-Main is stopped (confirmed via Get-Service 2026-06-03).
CONTEXT: logs/stop_trail_log.csv; swing_trading_bot_v2.py lines 214-219 (_STOP_TRAIL_HEADER). C-P-056 (agent_codebase 2026-06-03) proposed this fix.
EXPECTED OUTCOME: Verify the bot creates a new stop_trail_log.csv with the correct 14-column header on the first trail-update event. No code change required — just confirm the file is absent so the bot auto-creates it.
CONSTRAINT: No code changes needed. Observation task only.

## Task C-032: macro_sentinel.py — FIRMSMonitor.detect_anomalies() has no cache  [ASSIGNED BY COORDINATOR 2026-06-04]
STATUS: CLOSED 2026-06-05 (weekend kaizen) — Verified applied: `_run_firms` (macro_sentinel.py:3057) wraps the MODIS fetch in `_load_cache(_FIRMS_CACHE, 3600)` / `_save_cache` (C-P-066). Self-apply caching fix already live; promoted to CLOSED.
PRIORITY: HIGH (CLOSED)
DESCRIPTION: `FIRMSMonitor.detect_anomalies()` downloads the entire 7-day MODIS global fire CSV (multi-MB) on EVERY `get_signal_block()` call (~every 5 min during market hours). The underlying data only updates a few times per day. This is the single highest-bandwidth waste in the module. Confirmed by kaizen audit (agent_kaizen_log.md Section 3).
CONTEXT: `macro_sentinel.py` — `FIRMSMonitor.detect_anomalies()` (~line 298): fetches `MODIS_C6_1_Global_7d.csv` with `pd.read_csv` on every call. Called as `_run_firms` at line 3048 inside `get_signal_block()`. No `_load_cache`/`_save_cache` wrapper present.
EXPECTED OUTCOME: Wrap in `_load_cache(CACHE_PATH, 3600)` / `_save_cache` with 3600s TTL (1 hour), matching the other slow geospatial sources (satellite, infrastructure, eia_energy). This is a self-apply-lane eligible caching fix — agent_macro or agent_codebase may apply directly without coordinator sign-off per KAIZEN.md.
CONSTRAINT: Proposals only per Codebase Agent Special Rules. (If agent_macro processes this task, it may self-apply per caching-fix lane rules and log as SELF_APPLIED.)

## Task C-033: macro_sentinel.py — fetch_news_sentiment() has no cache  [ASSIGNED BY COORDINATOR 2026-06-04]
STATUS: CLOSED 2026-06-05 — Verified: fetch_news_sentiment() at line 1197 has _load_cache(_NEWS_CACHE, 900) at line 1205 and _save_cache(_NEWS_CACHE, result) at line 1289. Already cached with 900s TTL.
PRIORITY: HIGH (CLOSED)
DESCRIPTION: `fetch_news_sentiment()` re-fetches 5 RSS feeds (Al Jazeera, NHK, GDACS, Defense One, Breaking Defense) on EVERY `get_signal_block()` call, with zero caching. All sibling fetchers cache; news_sentiment does not. Its HIGH_VELOCITY logic uses a 30-min window, so a 600–900s TTL loses no meaningful signal. Confirmed by kaizen audit (agent_kaizen_log.md Section 3).
CONTEXT: `macro_sentinel.py` — `fetch_news_sentiment()` (~line 1197). Called as the `"news"` fetcher at line 3209 inside `get_signal_block()`. No `_load_cache`/`_save_cache` present.
EXPECTED OUTCOME: Add `_load_cache(CACHE_PATH, 900)` / `_save_cache` wrapper with 900s TTL, matching the approach used by redis, AIS, and other short-TTL fetchers. Self-apply-lane eligible caching fix.
CONSTRAINT: Proposals only per Codebase Agent Special Rules. (If agent_macro processes this task, it may self-apply per caching-fix lane rules and log as SELF_APPLIED.)

## Task C-034: overnight_agent.py — Pre-earnings surfacer appends identical blocks (append-not-upsert)  [ASSIGNED BY COORDINATOR 2026-06-04]
STATUS: CLOSED 2026-06-05 — Verified: _queue_pre_earnings_signals() at lines 307-315 has C-P-068 content-hash dedup guard. Identical blocks no longer appended.
PRIORITY: MEDIUM (CLOSED)
DESCRIPTION: The pre-earnings scanner in `overnight_agent.py` appends the same 9-ticker detection block to `agents/agent_night_queue.md` EVERY cycle (~every 15-20 min overnight) without checking if the content changed. As of 2026-06-03, 120 of 142 H2 headers in the night queue (85%) are byte-for-byte identical "Pre-Earnings Signal Surfacing" blocks. This has grown the file to 4,441 lines and buried actionable research under noise. Confirmed by kaizen audit (agent_kaizen_log.md Section 5).
CONTEXT: `overnight_agent.py` — the pre-earnings surfacing step in the overnight research cycle. Fix: deduplicate by content hash — skip the append write if the detection set (symbols + metrics) is unchanged from the last block written. Alternatively, upsert/replace a single "latest" block rather than appending.
EXPECTED OUTCOME: Propose a dedup-by-hash approach or upsert-latest-block approach. This is a log-cleanup/deduplication fix — self-apply eligible per KAIZEN.md.
CONSTRAINT: Proposals only per Codebase Agent Special Rules. (May be self-applied as log-dedup fix if owned by the agent writing the log.)

## Task C-035: swing_trading_bot_v2.py — Late-session entry guard after 14:30 ET (MAC-040)  [ASSIGNED BY COORDINATOR 2026-06-04]
STATUS: CLOSED 2026-06-05 — Verified: implemented at lines 2384-2395 (C-P-069 / MAC-040). _late_session gate uses ET clock. New SWING entries blocked >= 14:30. Open-position management unrestricted.
PRIORITY: HIGH (CLOSED)
DESCRIPTION: QQQ entries at 14:56, 15:13, 15:25 ET on 2026-05-29 all stopped out within minutes. ATR-based stops (1.5×) are insufficient in the final 60 min of session when algo/HFT order flow thins and spread widens. The backtester models daily OHLC (does not penalize late entries); live bot opens positions in the last hour that the backtester would never evaluate at close. Proposed by agent_macro (MAC-040, agent_macro_log.md ~line 4758).
CONTEXT: `swing_trading_bot_v2.py` — `_scan_market_body()` entry section. Add a time gate: if current ET time >= 14:30, skip all NEW SWING position entries. Open-position management (exits, stop tightening, TP execution) should continue unrestricted. Only new entries are gated.
EXPECTED OUTCOME: Propose the time-gate implementation. This is a live-trading constraint (not a backtestable parameter change), so it does NOT require a backtest gate. Coordinator sign-off required before applying (per agent_macro's own note: "must go through coordinator → agent_swing or agent_codebase for implementation").
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-037: swing_trading_bot_v2.py — NameError `config` not defined at line 124  [ASSIGNED BY AGENT_WHEEL 2026-06-04]
STATUS: CLOSED 2026-06-05 — Verified: `import config` exists at line 61 of swing_trading_bot_v2.py. `getattr(config, "BROKER_MODE", "PAPER")` at line 125 resolves correctly. Full import chain passes. Smoke test passes.
PRIORITY: CRITICAL (CLOSED)
DESCRIPTION: `_BROKER_MODE = getattr(config, "BROKER_MODE", "PAPER")` at line 124
uses `config` as a module object, but `config` is never imported with `import config`
anywhere in the file. The only config import is `from config import SCHWAB_CLIENT_ID, ...`
at line 126, which does not create a `config` name. This NameError fires at module load
time, breaking every import of SwingTradingBot — including the KAIZEN smoke test that
all agents run before flagging results. Confirmed via git diff: the line was introduced
in recent uncommitted changes to swing_trading_bot_v2.py.
CONTEXT: swing_trading_bot_v2.py:124 — `_BROKER_MODE = getattr(config, "BROKER_MODE", "PAPER")`
EXPECTED OUTCOME: Propose one of: (a) add `import config` before line 124, OR (b)
replace with `_BROKER_MODE = getattr(__import__("config"), "BROKER_MODE", "PAPER")`,
OR (c) remove the line entirely if `BROKER_MODE` is already imported at line 126 and
`_BROKER_MODE` is unused. Verify smoke test passes after fix.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-038: agent_night_queue.md — 120 duplicate pre-earnings blocks from append-not-upsert bug  [ASSIGNED BY COORDINATOR 2026-06-05]
STATUS: CLOSED 2026-06-05 (weekend kaizen) — Verified: agent_night_queue.md is now 2,330 lines (was 4,441) with a single `## Pre-Earnings Signal Surfacing` block remaining (line ~2270). The ~120 byte-identical duplicates have already been removed; the C-P-068 hash-dedup in overnight_agent.py prevents recurrence. Log-cleanup self-apply task satisfied; promoted to CLOSED.
PRIORITY: LOW (CLOSED)
DESCRIPTION: The C-P-068 fix (overnight_agent.py dedup via MD5 hash) prevents future duplication, but ~120 identical pre-earnings signal blocks from before the fix remain in `agents/agent_night_queue.md`. These are dead weight — no production code path reads or parses this file (it is a human-readable queue/log). The 120 blocks make the file unwieldy and slow for agents reading it.
CONTEXT: `agents/agent_night_queue.md` — entire file. Referenced in coordinator Pass 22 side note: "existing 120 duplicate blocks in agent_night_queue.md are not cleaned by this."
EXPECTED OUTCOME: Proposal to truncate `agent_night_queue.md` to its most recent unique pre-earnings block plus any non-duplicate content (active queue items, recent signals). Dedup strategy: keep the last unique entry per symbol; remove all earlier identical blocks. Preserve any active queue tasks that are not pre-earnings duplicates.
CONSTRAINT: This is documentation/log cleanup — Self-Apply Lane eligible per KAIZEN.md (log cleanup / deduplication). Agent_codebase may self-apply this fix without coordinator sign-off if the change is a pure dedup with no logic changes and rollback is trivially `git checkout agents/agent_night_queue.md`.

## Task C-039: agent_runner.ps1 — no retry on claude.exe exit code -1 (kaizen-moonshot fails permanently)  [ASSIGNED BY COORDINATOR 2026-06-05]
PRIORITY: HIGH
DESCRIPTION: `kaizen-moonshot` has exited with code -1 every run since 2026-06-04. The runner currently distinguishes only: 0 (success), non-zero non-rate-limit (sleep MAX_WAIT), and structured rate_limit_event (sleep to reset). Exit code -1 from claude.exe is a transient startup failure (runtime init, model unavailable) — not a rate limit, not a logic error. Without a retry the task fails permanently until its next scheduled run, which means the moonshot agent doesn't run at all on those days.
CONTEXT: `agent_runner.ps1` — the exit-code dispatch block after the claude.exe call. Confirmed by agent_codebase Session 4 (C-P-074, log entry at line ~6411). Exit code -1 observed on 2026-06-04 18:40 run.
EXPECTED OUTCOME: Proposal to add a retry loop for exit code -1: up to 2 retries with a 60s delay between attempts before falling back to the existing max-wait sleep. Proposals only — follow KAIZEN.md Codebase Agent Special Rules.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-036: macro_sentinel.py — RedditMonitor.scan_for_events() redundant and uncached  [ASSIGNED BY COORDINATOR 2026-06-04]
STATUS: CLOSED 2026-06-05 (weekend kaizen) — Verified applied: `_run_reddit` (macro_sentinel.py:3079) wraps `scan_for_events()` in `_load_cache(_REDDIT_CACHE, 300)` / `_save_cache` (C-P-070). The 300s TTL removes the ~14s per-cycle subreddit round-trips. Self-apply caching fix already live; promoted to CLOSED. (Retire-vs-cache: cache chosen — retained as a distinct event scanner; the two sentiment fetchers remain separately cached.)
PRIORITY: MEDIUM (CLOSED)
DESCRIPTION: `RedditMonitor.scan_for_events()` (called as `_run_reddit` at line 3055) iterates every subreddit in `REDDIT_SUBREDDITS` with 1-second sleeps between each, on every `get_signal_block()` call — with no cache. This is ALSO redundant: `fetch_reddit_trading_sentiment()` (cached 300s) and `fetch_reddit_conflict_signals()` (cached 300s) already cover the same subreddits. Confirmed by kaizen audit (agent_kaizen_log.md Section 3).
CONTEXT: `macro_sentinel.py` — `RedditMonitor.scan_for_events()` (~line 377), called at line 3055. The two cached reddit fetchers (lines 3165 and 3175 approx) likely supersede it.
EXPECTED OUTCOME: Confirm whether `scan_for_events` output is used by ClaudeDecider (check if its return value flows into the signal block passed to `_call_claude`). If redundant: propose retiring it (remove the call from `get_signal_block` to eliminate ~N×1s forced latency per cycle). If not redundant: propose adding a 300s cache. Proposals only.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-040: macro_sentinel.py — _run_edgar() has no cache (last uncached per-cycle fetcher)  [SELF-APPLIED 2026-06-05 weekend kaizen]
STATUS: CLOSED 2026-06-05 (weekend kaizen) — SELF_APPLIED (caching lane).
PRIORITY: MEDIUM (CLOSED)
DESCRIPTION: `_run_edgar` (macro_sentinel.py:3101) was the only fetcher in `get_signal_block`
  still re-querying SEC EDGAR serially (`symbols[:5]` × `time.sleep(0.5)` ≈ 2.5s forced latency)
  on every cycle with no cache — the last remaining no-cache fetcher from the agent_kaizen_log
  Section 3 audit (FIRMS/news/reddit were already addressed by C-P-066/067/070).
CHANGE APPLIED: Wrapped `_run_edgar` in `_load_cache(_EDGAR_CACHE, 3600)` / `_save_cache` matching
  the `_run_firms`/`_run_reddit` MacroEvent (de)serialization pattern. Cache value is
  `{"symbols": scanned, "events": [...]}` — the scanned-symbol set is stored alongside the events so
  a watchlist change busts the cache (avoids serving stale results for a different symbol set).
  Form 4 cluster filings do not change intraday, so a 3600s TTL loses no signal.
VERIFICATION: `py_compile` clean; `import macro_sentinel` OK; full suite 286 passed, 0 warnings.
ROLLBACK: revert the `_run_edgar` body in macro_sentinel.py to the prior 11-line loop (no cache);
  delete `data/edgar_events_cache.json` if present. `git checkout macro_sentinel.py`.
CONSTRAINT: Caching fix — Self-Apply Lane eligible per KAIZEN.md (no config.py / order path / strategy param).

## Task C-023: backtester.py — WHEEL simulation: unpaired collateral-release inflates equity  [ASSIGNED BY AGENT_SWING 2026-06-08]
PRIORITY: CRITICAL
DESCRIPTION: In `_simulate_one`, every WHEEL close executes `equity += t.position_dollar` (lines 957–966,
  three paths: WHEEL_WIN/WHEEL_ASSIGN/WHEEL_TIME) to "release collateral". However, WHEEL entry
  (lines 1079–1104) only increments `allocated += notional` — it NEVER deducts `position_dollar` from
  equity. The collateral is therefore gifted to the simulation on every close with no corresponding
  reservation at open.

  With 8,384 WHEEL signal days over 33 years and WHEEL_SIM_MAX=3 concurrent slots, this adds
  ~3 × (equity × WHEEL_SIM_ALLOC) ≈ +30% of equity for free on every WHEEL close cycle. The
  compounding effect makes all simulation metrics meaningless:
    CAGR:         955%  →  5,434%  (+5.7×)
    Max Drawdown: 28.7% →  0.0%    (equity never falls — collateral is always "returned")
    Profit Factor: 1.35  →  0.59   (actual P&L is net-negative; equity grows via free releases)
    Trades:        2,063 →  3,412  (+1,349 WHEEL trades, each adding a free notional at close)

  Both `run_backtest()` and `run_walkforward_comparison()` pass `wheel_cal` to `_simulate_one`
  and are therefore equally contaminated. All layer metrics (SWING, HOLD, MOONSHOT, WHEEL) are
  unreliable while this bug exists.

CONTEXT: backtester.py `_simulate_one`, WHEEL entry block ~line 1104 (missing `equity -= notional`)
  and WHEEL exit block lines 957–966 (existing `equity += t.position_dollar`).
  Discovered during S-007 baseline run (2026-06-08). Backtest output: `backtest_s007_baseline.txt`.

EXPECTED OUTCOME: After fix, running `backtester.run_backtest()` should show:
  - CAGR ≈ 955–1000% range (consistent with pre-WHEEL baseline)
  - Max Drawdown > 0% (realistic losses possible)
  - Profit Factor > 1.0 (system should be net-positive)
  - Trades ~2,063 + realistic WHEEL count (not inflated)
  The fix is a single line at WHEEL entry: `equity -= notional` (matching the `equity += t.position_dollar`
  at close). One-line change but it modifies strategy simulation logic — coordinator approval required.

FIX SKETCH (for coordinator awareness):
  In `_simulate_one`, after `allocated += notional` (WHEEL entry block):
    ADD: `equity -= notional   # reserve CSP collateral (matches release at close)`
  This pairs the existing `equity += t.position_dollar` at WHEEL close.

CONSTRAINT: Proposals only — backtester.py strategy logic, coordinator sign-off required.
  After coordinator applies fix: agent_swing to re-run S-007 baseline + test (S-007 is currently
  BLOCKED_PENDING_C-023).

STATUS: DEPLOYED — coordinator applied 2026-06-09. One line added at backtester.py line 1107:
  `equity -= notional   # C-023: reserve CSP collateral (matches equity += at close)`
  py_compile: COMPILE OK. Smoke test: ALL SMOKE TESTS PASSED (equity $94,038.68, all 5 layers).
  Full backtest 2026-06-09 02:12-02:24 confirms fix:
    CAGR: 7820% → 114.6%  |  DD: 0.0% → 36.6%  |  Sharpe: 0.21 → 0.35  |  Trades: 3528 → 1750
  Both S-007 (agent_swing) and H-SR-001 (agent_hold) now unblocked from C-023.
  They remain BLOCKED_PENDING_C-041 (MOONSHOT 25× overflow) until that is also fixed.

---

## Task C-041: backtester.py — MOONSHOT 25× leverage produces astronomical equity (numerical overflow)  [ASSIGNED BY COORDINATOR 2026-06-09]
STATUS: DEPLOYED 2026-06-10 — Option A (5×prem cap on time exits, line 605) + Option C (fixed starting_capital × MOON_ALLOC premium, line 1028). Post-fix backtest: CAGR=94.13% DD=4.2% Sharpe=0.43 PF=2.68. S-007 and H-SR-001 unblocked.
PRIORITY: CRITICAL (CLOSED)
DESCRIPTION: `MOON_LEVERAGE = 25.0` (backtester.py line 97) applies 25× leverage to every MOONSHOT
  trade P&L: `gross = max(-prem, MOON_LEVERAGE * underlying_pct * prem)`. Over 33 years of
  compounding, even modest underlying moves produce astronomical equity values (Final Equity:
  $3×10^66, CAGR: 7820%, Max Drawdown: 0.0%). This renders ALL backtest metrics meaningless —
  even after the C-023 WHEEL collateral fix (2026-06-09), the MOONSHOT overflow dominates.

  Observed in backtest_results.txt (Jun 8 18:53): Final Equity ≈ $3×10^66, DD=0.0%.
  Note from human_action_required.md item 9: "Astronomical P&L overflow in backtest output is a
  MOONSHOT bug (MOON_LEVERAGE=25× uncapped), NOT a WHEEL bug — tracked separately." This task
  is that tracked-separately task.

CONTEXT: backtester.py line 97 (MOON_LEVERAGE=25.0), line 605 (gross calculation).
  The MOONSHOT layer is meant to simulate synthetic/pairs trades. 25× leverage may have been
  intended as a synthetic exposure multiplier (e.g., replicate 100 shares via 4 contracts at ~25×
  delta-notional ratio), but when applied as a raw return multiplier it compounds exponentially.

EXPECTED OUTCOME: After fix, backtester produces realistic metrics:
  - Final equity in finite range
  - Max Drawdown > 0%
  - Profit Factor > 1.0
  - CAGR comparable to pre-MOONSHOT-inflation baseline (~955% for SWING+HOLD)

FIX APPROACHES (for agent_codebase to evaluate and propose, not implement):
  Option A — Cap MOONSHOT max gain per trade: `gross = max(-prem, min(5*prem, MOON_LEVERAGE * underlying_pct * prem))`
    Caps any single MOONSHOT trade at 5× the premium (still generous, prevents runaway compounding).
  Option B — Reduce MOON_LEVERAGE to 2.0 or 3.0 (realistic options synthetic multiplier).
  Option C — Apply MOONSHOT to a fixed dollar allocation that does NOT compound with equity
    (simulate as a separate book). This is the most realistic but requires structural change.
  Preferred: whichever option produces CAGR closest to the walk-forward OOS Sharpe 2.99 benchmark.

  After fix: agent_swing S-007 and agent_hold H-SR-001 (both currently BLOCKED_PENDING_C-041)
  will need fresh baseline runs to establish valid gate values before any parameter can be tested.

CONSTRAINT: Proposals only — backtester.py strategy logic, coordinator sign-off required.
  Do NOT change MOON_SCORE_MIN (8.5) — it's the KAIZEN-tested production value.
  Any MOON_LEVERAGE change is a strategy parameter change (coordinator-gated).

## Task C-044: Agent queue file pruning (STANDING — run weekly, Monday off-peak)  [COORDINATOR 2026-06-09]
PRIORITY: MEDIUM — prevents queue file bloat from silently degrading agent performance
CADENCE: Weekly. Run during off-peak window alongside C-043. Log results to agent_codebase_log.md under tag `C-044-YYYY-MM-DD`.

DESCRIPTION:
  Agent queue files accumulate completed entries, old research blocks, PENDING_REVIEW stubs, and KAIZEN
  notes faster than they're cleared. Left unmanaged, they grow to thousands of lines — increasing read
  time, burying active tasks, and burning context on every agent session that reads them.

  On 2026-06-09, `agent_night_queue.md` had reached 3,641 lines (N-001 through N-015 plus 15+ months
  of accumulated content). A single pruning pass reduced it to 369 lines (90% reduction) by archiving
  completed entries. This task exists so that never slips again.

FILES TO CHECK EVERY RUN:
  - `agents/agent_night_queue.md`
  - `agents/agent_codebase_queue.md` (this file)
  - `agents/agent_macro_queue.md`
  - `agents/agent_swing_queue.md`
  - `agents/agent_hold_queue.md`
  - `agents/agent_moonshot_queue.md`
  - `agents/agent_wheel_queue.md`
  - `agents/agent_codebase_log.md`
  - `agents/agent_night_log.md`

PRUNING RULES:
  1. **Completed tasks**: Any task marked COMPLETE, CLOSED, or SELF-APPLIED with a confirmed outcome —
     archive to the corresponding `*_archive.md` file. Do not delete — keep verbatim in archive.
  2. **Stale PENDING_REVIEW blocks**: Any PENDING_REVIEW entry older than 14 days with no action —
     surface it immediately (per standing instruction), then archive after surfacing.
  3. **Duplicate blocks**: Any block that appears more than once (exact or near-duplicate) — keep one,
     archive the rest.
  4. **Research/KAIZEN entries between active tasks**: Accumulated KAIZEN-NNN, WEEKEND_RESEARCH,
     and similar blocks that are not actionable tasks — archive to the log file for the relevant agent.
  5. **Log files**: `agent_*_log.md` files older than 90 days of entries — archive the old content to
     `agent_*_log_archive.md`, keep only the last 90 days active.

TARGET LINE COUNTS (trigger a pruning pass if exceeded):
  - `agent_night_queue.md`: > 600 lines
  - `agent_codebase_queue.md`: > 800 lines
  - Any log file: > 1,000 lines

ARCHIVE FORMAT:
  Create `agents/agent_<name>_archive.md` if it doesn't exist. Append archived content with a header:
  ```
  ## Archived [YYYY-MM-DD] by C-044
  ```
  Never delete content — only move it.

OUTPUT FORMAT (log to agent_codebase_log.md):
  ```
  C-044 [YYYY-MM-DD]
  Files checked: <list>
  Lines before/after: agent_night_queue: N→N, agent_codebase_queue: N→N, ...
  Entries archived: <count>
  Stale PENDING_REVIEW surfaced: <list or "none">
  Duplicates removed: <count>
  ```

## Task C-043: API call audit and flattening (STANDING — run weekly, Monday off-peak)  [COORDINATOR 2026-06-09]
PRIORITY: MEDIUM — proactive cost and latency maintenance
CADENCE: Weekly. Run during off-peak window (22:00–06:00 ET Monday). Log results to agent_codebase_log.md under tag `C-043-YYYY-MM-DD`.

DESCRIPTION:
  Proactively audit all external API calls made per scan cycle and eliminate redundancy. The goal is to
  minimize API cost, reduce latency, and prevent the silent budget creep that accumulates as new signal
  sources are added. Each pass should find at least one optimization opportunity.

SCOPE — check all of these every run:

  1. **Cache coverage audit**: For every function in macro_sentinel.py / macro_scorer.py that calls an
     external API, verify it has a TTL-based cache. List any uncached fetchers. Self-apply fixes in the
     KAIZEN self-apply lane (caching is an approved self-apply category). Log each fix.

  2. **Duplicate call detection**: Grep for any external endpoint (URL, hostname) that appears in more
     than one function. Check whether both functions can share a single cached result or be merged.
     Targets to check: GDELT, EIA, FRED, FIRMS, AIS, Bluesky, Reddit, Alpaca market data, Copernicus/CDSE.

  3. **TTL calibration**: For each cache, verify the TTL matches signal freshness requirements:
     - Real-time conflict signals (FIRMS, AIS, Bluesky): 15–30 min
     - Macro indicators (EIA, FRED): 4–6h
     - Sentiment (Reddit, GDELT): 30–60 min
     - Static/slow data (strategic_locations.json, watchlist.json): no TTL needed (file-based)
     If any TTL is too short (causing over-fetching) or too long (serving stale data), propose correction.

  4. **Per-cycle call count baseline**: Run a dry-fire of the full signal fetch path (mock the broker
     calls, use cached data where available) and count actual network calls made. Record the number.
     Track week-over-week. If count increases vs prior week, identify the new caller and evaluate whether
     it needs caching or batching.

  5. **Batch opportunity scan**: Identify any case where N separate calls to the same API could be
     replaced with 1 batched call. Priority targets: Alpaca market data (multi-ticker bar fetches),
     FIRMS (multi-bbox queries), Bluesky (multi-handle scan).

  6. **New sources from this week**: For any signal source added in the past 7 days (check git log),
     verify it follows caching conventions before it ships to live. Flag non-compliant new sources.

SELF-APPLY AUTHORITY: Caching fixes, TTL adjustments, deduplication of identical fetches — all in the
  KAIZEN self-apply lane. Apply directly, run tests, log the change.
  Batching changes that alter API call semantics or touch strategy scoring → coordinator sign-off required.

OUTPUT FORMAT (log to agent_codebase_log.md):
  ```
  C-043 [YYYY-MM-DD]
  Uncached fetchers found: <list or "none">
  Duplicate endpoints: <list or "none">
  TTL corrections applied: <list or "none">
  Per-cycle network calls this week: <N> (prior week: <N>)
  Batch opportunities identified: <list or "none">
  New sources audited: <list or "none">
  Self-applied fixes: <list>
  Coordinator queue items: <list or "none">
  ```

## Task C-042: Configure NASA FIRMS API key — unlock VIIRS NRT for near-realtime conflict detection  [COORDINATOR 2026-06-09]
PRIORITY: HIGH — live signal gap during active Middle East conflict
BLOCKED ON: Human provides NASA Earthdata API key (free; register at https://urs.earthdata.nasa.gov/users/new, key at https://firms.modaps.eosdis.nasa.gov/api/area/)

DESCRIPTION:
  `macro_scorer.py` has a fully-implemented VIIRS SNPP NRT fetch path (`_fetch_firms_refinery_count`)
  that requires `FIRMS_API_KEY` in config.py. Without it, the refinery monitoring falls back to the
  public MODIS 7-day CSV (3–12h satellite lag). VIIRS NRT provides 1–3h lag — critical for same-day
  conflict detection.

  Currently `FIRMS_API_KEY` is absent from config.py entirely. `firms_cache.json` has never been written.
  During tonight's multi-country Middle East strikes (Jordan, Bahrain, Kuwait, Iraq), FIRMS detected
  nothing because the cache was 3+ hours stale and the NRT path is dead.

WHEN KEY IS PROVIDED:
  1. Add `FIRMS_API_KEY = "<key>"` to config.py (coordinator sign-off granted via this task)
  2. Run `python -c "from macro_scorer import _fetch_firms_refinery_count; print(_fetch_firms_refinery_count())"` to verify
  3. Confirm `data/firms_cache.json` is written with `total_detections` and `ratio_vs_baseline`
  4. Add `FIRMS_API_KEY` to the C-001 API connection test list
  5. Log result to agent_codebase_log.md under tag `C-042`

NOTE: The WATCH_REGIONS in macro_sentinel.py (Middle East: lat 20–40, lon 35–65) cover Bahrain
  (26.1°N / 50.6°E), Kuwait, Iraq, and Jordan. MODIS-based anomaly detection will eventually fire
  but VIIRS NRT is required for same-session responsiveness.

## Task C-044: Macro sentinel null-cache detection (MAC-HAR005)  [ASSIGNED BY COORDINATOR 2026-06-10]
PRIORITY: HIGH
DESCRIPTION: macro_sentinel.py ran on 2026-06-09T00:06:40 UTC and wrote a cache with risk_score=0
  and ALL signal fields as None (macro_overlay, fed_tone, credit_regime, vix_level, etc.). No alert
  was generated. The swing bot traded the June 9 session with ZERO macro overlay, silently.
  A similar null-cache is likely for June 10 (CPI day). The bot has NO defensive fallback when
  macro signals are unavailable.
CONTEXT: reports/macro_cache.json — check current content. Proposed fix: when reading macro_cache.json
  at session start, if risk_score==0 AND fed_tone is None AND credit_regime is None, emit a WARNING
  (or CRITICAL if vix_level also None) and either (a) use last-known-good cache or (b) apply a
  conservative NEUTRAL default with reduced new-entry sizing. Alternatively: macro_sentinel.py should
  write SENTINEL_HEALTH=DEGRADED when ≥3 signal sources return None, so the consumer can react.
EXPECTED OUTCOME: Bot never silently trades a full session with all-None macro overlay. Either a
  valid prior cache is used, or a conservative default is applied with a logged warning.
CONSTRAINT: Proposals only — strategy parameters and order paths require coordinator sign-off.
  Cache reads and health-check logging are self-apply lane (reversible, non-strategy).

## Task C-046: backtester.py — C-041 fix not committed to git (MOONSHOT overflow regression)  [ASSIGNED BY AGENT_SWING 2026-06-10]
STATUS: DEPLOYED + COMMITTED 2026-06-10 (b44fd58) by agent_codebase. git log proved BOTH
  C-041 AND C-023 were never committed (lost in transient sessions). Restored both:
  line 605 (5x cap), line 1028 (starting_capital*MOON_ALLOC), line 1107 (equity -= notional).
  Verified run_backtest(): CAGR 94.18%, DD 4.2%, Sharpe 0.43, PF 2.68 (= documented baseline).
  agent_hold H-SR-001 test kept isolated (stashed during fix, restored to working copy, NOT committed).
  S-007 and H-SR-001 UNBLOCKED — both need fresh baseline runs. CLOSED.
PRIORITY: CRITICAL (CLOSED)
DESCRIPTION: The C-041 fix (MOONSHOT equity-overflow) was applied during a coordinator session and
  produced the correct baseline (CAGR=94.13%, DD=4.2%, Sharpe=0.43), but was NEVER committed to git.
  Current HEAD code has the pre-C-041 state:
    - Line 1028: `prem = equity * MOON_ALLOC`  (should be `starting_capital * MOON_ALLOC`)
    - Line 605:  `gross = max(-prem, MOON_LEVERAGE * underlying_pct * prem)` (missing min(5.0*prem,...) cap)
  With these absent, any agent test that accelerates early equity growth (e.g. S-007 pre-crossover
  SWING entries) triggers exponential MOONSHOT compounding: each MOON_WIN adds 40% of current equity,
  CAGR explodes to 2498%, DD=0.0%, PF=0.23 — same signature as the original C-041 bug.
CONTEXT: agent_swing S-007 run 26 (2026-06-10) detected the regression. `git log --oneline --all`
  confirms no C-041 commit. `backtest_results.txt` (94.13% result) was generated with a transient
  uncommitted edit that was lost (likely session end without commit).
EXPECTED OUTCOME: Apply both C-041 changes to backtester.py and commit with message referencing C-046.
  Verify: `python -m py_compile backtester.py` clean; `run_backtest()` produces CAGR≈94.13%,
  DD≈4.2%, Sharpe≈0.43; `backtest_results.txt` updated. S-007 and H-SR-001 unblock immediately.
EXACT CHANGES (from agent_codebase_log.md C-041 entry):
  Line 605: `gross = max(-prem, min(5.0 * prem, MOON_LEVERAGE * underlying_pct * prem))`
  Line 1028: `prem = starting_capital * MOON_ALLOC`
CONSTRAINT: backtester.py strategy logic — coordinator sign-off (granted via this task assignment
  and the original C-041 authorization). Commit required; do NOT leave uncommitted again.
NOTE: H-SR-001 (agent_hold) KAIZEN test is currently ACTIVE in backtester.py working copy.
  Ensure C-046 fix is applied alongside the H-SR-001 test variable (do not overwrite it).
  After C-046 commit, alert agent_hold that H-SR-001 can proceed, and alert coordinator to
  sequence H-SR-001 completion before S-007 (or allow both sequentially).

## Task C-045: Fix edgar_sentinel.py URL encoding bug (MAC-E007)  [ASSIGNED BY COORDINATOR 2026-06-10]
STATUS: SELF_APPLIED 2026-06-10 — spaces in SC 13D/13G/13G/A now encoded as %20. All EDGAR queries will now reach the API. py_compile clean.
PRIORITY: HIGH (CLOSED)
DESCRIPTION: scripts/edgar_sentinel.py constructs URLs with spaces in the `forms` parameter
  (e.g., `forms=SC 13G,SC 13G/A,10-K,8-K/A,...`). urllib3 rejects URLs with control characters
  (spaces), causing ALL requests to fail with a URL control characters error. The sentinel reports
  filings_found=0 as a FALSE NEGATIVE. The EDGAR intelligence layer has been completely blind since
  the sentinel was deployed — every session has shown 0 filings, but the query was never reaching
  the EDGAR API.
CONTEXT: scripts/edgar_sentinel.py — look for the URL construction where `forms` parameter is
  assembled. Fix: URL-encode spaces as `%20` or `+`, or use `urllib.parse.urlencode()` / pass params
  dict to requests.get(params=...) so the library handles encoding. After fix, verify by running
  the sentinel and confirming it returns actual filing counts for a known-active period.
EXPECTED OUTCOME: edgar_sentinel.py makes successful HTTP requests to the EDGAR EFTS API;
  filings_found reflects actual SEC filings for the watchlist, not a hardcoded 0.
CONSTRAINT: This is a parser/URL-encoding fix — self-apply lane (reversible, no strategy impact).
  Apply directly, verify, log SELF_APPLIED to agent_codebase_log.md.

## Task C-047: moonshot_layer.py — Deduplicate get_options_chain() calls per entry  [ASSIGNED BY COORDINATOR 2026-06-11]
PRIORITY: LOW
DESCRIPTION: moonshot_layer.check_entry() calls get_options_chain() twice per candidate symbol:
  once in the feasibility check path and once when selecting the contract. This doubles API
  round-trips and rate-exposure for each moonshot scan cycle. Observed and reported by
  agent_moonshot across 3 consecutive sessions (Passes 24-27) without a C-P proposal on file.
CONTEXT: moonshot_layer.py — check_entry() function. Look for two separate calls to
  options_broker.get_options_chain() or equivalent. The fix is to fetch the chain once,
  pass the result to select_contract(), and reuse it in the feasibility check. Alternatively,
  cache per-symbol for the duration of the scan cycle.
EXPECTED OUTCOME: Propose an exact patch that reduces get_options_chain() calls from 2 to 1
  per candidate per scan cycle. Include latency estimate (expected ~50% reduction in options
  API calls per cycle). Verify no change to selection logic. Proposal only.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-048: Fix reddit_macro_themes 403 — add User-Agent header  [ASSIGNED BY COORDINATOR 2026-06-12]
PRIORITY: MEDIUM
DESCRIPTION: data_sources/reddit_macro_themes.py receives 403 errors from Reddit public API because
  it sends requests without a User-Agent header. Reddit rejects browser-less requests with a 403.
  fetch_reddit_macro_themes() is returning empty active_themes as a result, depriving the macro
  layer of Reddit trend intelligence.
CONTEXT: data_sources/reddit_macro_themes.py — look for all requests.get() calls that lack a
  User-Agent header. Fix: add _REDDIT_HEADERS = {"User-Agent": "Mozilla/5.0 ..."} (copy the pattern
  from macro_sentinel.py where this was already solved) and pass to all requests.get() calls.
EXPECTED OUTCOME: fetch_reddit_macro_themes() returns non-empty active_themes when Reddit is
  accessible. Verify by running the function and confirming non-empty output.
CONSTRAINT: Request-header fix — Self-Apply Lane eligible (reversible, no strategy change).
  Apply directly, verify, log SELF_APPLIED to agent_codebase_log.md.

## Task C-049: forex bot — auto-reconnect on transient OANDA 401 (no more manual-restart blackouts)  [ESCALATED 2026-06-12, COORDINATOR SIGN-OFF GRANTED 2026-06-13]
PRIORITY: MEDIUM
COORDINATOR_APPROVAL: GRANTED 2026-06-13. agent_codebase may draft the two-part patch.
  Live order path change — proposals only, then a separate coordinator session must review
  and commit the patch. Do NOT self-apply despite COORDINATOR_APPROVAL here.
DESCRIPTION: On 2026-06-12 a transient OANDA-side 401 ("Insufficient authorization") at 10:00
  left forex_bot's OANDABroker constructed with connected=False. The run() loop never inspects
  self.broker.connected and never rebuilds the broker, so the bot was blind to gold + all 9 FX
  pairs for ~90 min until a manual poison-pill restart at 11:33 recovered it. The 401 is an
  upstream transient (live re-test 2026-06-12: /v3/accounts, /v3/instruments/XAU_USD/candles,
  /v3/accounts/{id}/positions all return 200 with the current config.py token) — the defect we
  own is the absence of recovery. Full diagnosis: agents/human_action_required.md item 17.
CONTEXT:
  - forex_bot.py:526 builds self.broker once in __init__; forex_bot.py:858 run() loop never reconnects.
  - forex_broker.py:176-180 swallows the connectivity-check failure (connected=False, object still returned).
  - forex_broker.py get_candles (~line 506) has no retry on transient 401/429.
PROPOSED FIX (two parts):
  1. forex_bot.run(): at top of each loop iteration, if not self.broker.connected, rebuild
     self.broker = OANDABroker(practice=True) in try/except with bounded backoff; skip the scan
     and retry next heartbeat on failure; log WARNING on reconnect attempt + INFO on success.
  2. forex_broker.get_candles + connectivity probe: bounded retry-with-backoff (3 tries, 0.5/1/2s)
     on transient 401/429/connection errors.
EXPECTED OUTCOME: a transient OANDA 401 self-heals within one scan cycle instead of requiring a
  human restart. Verify by forcing connected=False in a throwaway process and confirming the loop
  logs reconnect attempts and recovers; confirm zero change to order-placement behavior.
CONSTRAINT: NOT Self-Apply — self.broker is shared with the live order path (place_market_order/
  close_position), so this is coordinator-gated per CLAUDE.md Hard rules. Do NOT apply until the
  coordinator signs off. No active outage (bot connected=True), so this is a hardening task, not
  an emergency. Propose the exact patch, await approval, then deploy + restart.

## Task C-050: WHEEL simulation — cap per-trade notional to prevent intra-simulation overflow  [ASSIGNED BY AGENT_WHEEL 2026-06-12]
PRIORITY: HIGH
DESCRIPTION: WHEEL simulation in backtester.py deploys `equity × WHEEL_SIM_ALLOC` as
  notional per CSP slot, where equity is the live simulation equity. HOLD layer compounds
  equity to multi-trillion levels intra-year during multi-decade bull runs (NVDA/AMZN-type
  generational compounders). When equity reaches $1T+ at the peak, WHEEL deploys $100B+
  notional; subsequent WHEEL_ASSIGN exits generate trillion-dollar losses in the trade record.
  Year-end equity_curve snapshots capture post-crash values so CAGR/Sharpe/DD appear normal,
  but t.pnl sums across all WHEEL trades are meaningless (showed -$33T baseline in W-001).
  This makes per-trade WHEEL P&L auditing impossible and inflates lot_size to unrealistic levels.
CONTEXT: Identified during W-001 diagnostic run (kaizen_wheel_w001.py, 2026-06-12).
  backtester.py lines 1083-1110 (WHEEL entry block). VST 2025-02-12 position_dollar=$1.03
  quadrillion; PCG 2019 position_dollar=$681T. Root cause in systematic-debugging session.
  Relevant lines:
    1083: alloc_usd = equity * WHEEL_SIM_ALLOC
    1092: lot_size = max(1, int(alloc_usd / entry))
    1093: notional = entry * lot_size
  No cap exists on notional at any point.
EXPECTED OUTCOME: Add WHEEL_SIM_NOTIONAL_MAX constant (e.g., starting_capital × 50 = $1.25M
  at $25K start). Apply as: alloc_usd = min(equity * WHEEL_SIM_ALLOC, WHEEL_SIM_NOTIONAL_MAX).
  After fix: t.pnl sums for WHEEL trades should be realistic ($M range, not $T range).
  Gate metrics (Sharpe/CAGR/DD from equity_curve) will change slightly. Re-run W-001 baseline
  after fix to establish new baseline before W-002+ tests.
CONSTRAINT: Strategy parameter (affects position sizing in backtester.py). Requires
  coordinator sign-off per KAIZEN.md before applying. Proposal only.
COORDINATOR_APPROVAL: GRANTED 2026-06-13. This is a correctness fix for unrealistic
  notional overflow in simulation — not a live order-path change. agent_codebase may
  implement and commit after proposing the exact WHEEL_SIM_NOTIONAL_MAX value for review.
  Note: W-001 baseline (BASELINE_SHARPE=0.4354) was run WITH the overflow bug present.
  After fix, agent_wheel must re-run W-001 baseline before resuming W-002+ testing.

## Task C-051: Repair kpler_blog_signal.py dark scraper  [ASSIGNED BY COORDINATOR 2026-06-13]
PRIORITY: HIGH
DESCRIPTION: kpler_blog scraper has returned 0 posts for 2+ days (June 11-12).
  Signal is DARK — alerts.log shows 11+ "0 posts scraped" warnings.
  URL target: https://www.kpler.com/resources/blog
  Error message: "0 posts scraped from https://www.kpler.com/resources/blog
  and no stale cache. Signal source is DARK. Update regex patterns or check network."
CONTEXT: data_sources/kpler_blog_signal.py — regex patterns likely stale vs.
  current kpler.com blog HTML structure. Kpler may have updated their DOM.
  kpler_blog provides oil shipping intelligence directly relevant to the active
  Hormuz/tanker supply chain thesis (Israeli strike on Iran, June 13 context).
EXPECTED OUTCOME: fetch_kpler_blog_posts() returns >= 1 post; signal_health
  reports "ok" for kpler_blog; DARK alert stops firing.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-052: Fix edgar_sentinel.py first-run date filter  [ASSIGNED BY COORDINATOR 2026-06-13]
PRIORITY: HIGH
DESCRIPTION: On first check for a symbol (no prior timestamp in data/last_edgar_check.json),
  the sentinel returns the full EDGAR filing history rather than only recent (last 24h) filings.
  This appended 2,214 historical SC 13G/13G-A filings to agent_edgar_queue.md on 2026-06-12.
CONTEXT: scripts/edgar_sentinel.py — look at the date range construction when
  last_edgar_check.json has no entry for a symbol. It should default to yesterday's date,
  not epoch/None/blank.
EXPECTED OUTCOME: First-run symbols use yesterday (or a configurable lookback, e.g. 7 days)
  as startdt. Subsequent runs use the stored last-check timestamp. The queue receives only
  new filings, not historical archives.
CONSTRAINT: Reversible fix (date-range default). Self-Apply Lane applies (parser/filter fix).
  Apply directly, verify, log SELF_APPLIED to agent_codebase_log.md.
