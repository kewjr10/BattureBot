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
PRIORITY: HIGH
DESCRIPTION: All four maritime chokepoint AIS fetches fail with `NameResolutionError: Failed to resolve 'api.aisstream.io'` on every scan cycle observed (2026-05-27). DNS resolution failure — not an API key issue. The Strait of Hormuz is an active crisis zone; maritime intelligence is unavailable exactly when it matters most.
CONTEXT: macro_sentinel.py — AIS fetch functions. Error: `requests.exceptions.ConnectionError: HTTPSConnectionPool: Max retries exceeded with url: ... Caused by NameResolutionError: <urllib3.connection.HTTPSConnection object>: Failed to resolve 'api.aisstream.io'`. Observed in trading_bot_v2.log all four scan cycles on 2026-05-27. Flagged by agent_macro as MAC-004.
EXPECTED OUTCOME: Determine whether (1) api.aisstream.io is reachable from this host, (2) the endpoint URL has changed, (3) aisstream.io has changed their API structure. If endpoint is defunct, document a replacement source candidate. Proposal only — no direct code changes.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-004: Reddit Sentiment Parser Silent Zero Output  [ASSIGNED BY COORDINATOR 2026-05-28]
PRIORITY: HIGH
DESCRIPTION: reddit_trading_sentiment returns `{'bullish': 0, 'bearish': 0, 'neutral': 0}` on every scan cycle despite 100 tickers being fetched successfully. `wsb_extreme_bullish=False` appears to work. Sentiment categories are silently broken — macro overlay receives no Reddit sentiment signal.
CONTEXT: macro_sentinel.py — `fetch_reddit_trading_sentiment()` function. Observed in all scan cycles 2026-05-27. 100 tickers are fetched (implying the API call succeeds), but the sentiment dict is all zeros. Likely a field extraction issue where the bullish/bearish/neutral counts are being parsed from the wrong response key, or the response schema changed.
EXPECTED OUTCOME: Identify the parse error in the sentiment category extraction. Propose a fix to correctly extract bullish/bearish/neutral counts from the actual API response structure. Proposal only — no direct edits.
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.

## Task C-005: Google Trends DATA_UNAVAILABLE Flag  [ASSIGNED BY COORDINATOR 2026-05-28]
PRIORITY: HIGH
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

## Task C-014: backtester.py — Add WHEEL layer simulation  [ASSIGNED BY COORDINATOR 2026-05-31]
PRIORITY: HIGH
DESCRIPTION: backtester.py has no WHEEL layer simulation. The WHEEL layer is a live CSP/CC
  options premium strategy. Without a backtester model, agent_wheel cannot produce KAIZEN gate
  checks (Sharpe/CAGR/drawdown). W-001 has been BLOCKED since Run 1 (2026-05-28), now 14
  consecutive blocked runs, with 5 consecutive de-schedule recommendations.
CONTEXT: grep "WHEEL|WheelLayer|wheel_layer|target_delta" backtester.py → 0 matches (confirmed
  multiple times by agent_wheel runs 1-14). backtester.py simulates SWING, HOLD, MOONSHOT, FOREX.
  A WHEEL model needs: sell CSP/CC premium logic, theta decay proxy, delta-parameterized contract
  selection, assignment/rolling mechanics. Simpler proxy acceptable (e.g., fixed premium yield per
  slot x signal days x win rate) if full options simulation is out of scope.
EXPECTED OUTCOME: Propose a minimal viable WHEEL simulation that allows target_delta (0.25 to 0.20
  or 0.30) to produce measurable Sharpe/CAGR/drawdown delta in backtest. Proposal only — design
  first, no code until coordinator approves approach.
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
PRIORITY: HIGH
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
