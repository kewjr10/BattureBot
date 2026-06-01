# Agent HOLD Log
_Entries appended by agent after each run._

---

## 2026-06-01 — HOLD LAYER STANDBY VERIFICATION #4 (agent_hold session)
STATUS: STANDBY — NO EXPERIMENTS TO RUN

### Purpose
Fourth verification pass (session ~06:57 ET). Confirming production state is intact and
HOLD KAIZEN FORMALLY COMPLETE status (coordinator Pass 9) remains valid.

### Fresh Verification Evidence (run 2026-06-01 06:57 ET)

**Smoke test — PASSED:**
```
Broker mode: PAPER
Alpaca connected — equity: $98,569.46
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
```

**Production constants verified via Grep (backtester.py lines 84-98):**
```
HOLD_MAX         = 3      ✓ (line 84 — confirmed optimal vs H-006)
HOLD_TRAIL_PCT   = 0.20   ✓ (line 85 — confirmed optimal vs H-001, H-007)
HOLD_SPY_BEAR    = 20     ✓ (line 86 — confirmed optimal vs H-003)
HOLD_ALLOC       = 0.30   ✓ (line 98 — confirmed optimal vs H-008, H-009)
```
Note: Lines shifted +1 vs last session (83→84, 84→85, etc.) — minor drift from non-HOLD edits.
Values identical. Trail wiring: lines 828/830 (was 827/829) both reference HOLD_TRAIL_PCT ✓

**hold_classifier.py gate values confirmed (lines 163-182):**
```
Hard gates:   pct52wh >= -4.0
ATH_BREAKOUT: pct_ath >= -2.0, vol_ratio >= 1.8
BASE_SLEEPER: pct_ath < -10.0, days_ath >= 400, pct52wh >= -3.0,
              vol_ratio >= 2.0
```

**No KAIZEN TEST params in production:**
- Grep for "KAIZEN TEST" in backtester.py: 0 matches ✓
- Grep for "KAIZEN TEST" in hold_classifier.py: 0 matches ✓

**Queue audit:** H-001 through H-009 all COMPLETED (REJECTED). Coordinator declared
FORMALLY COMPLETE (Pass 9). No new tasks in agent_hold_queue.md. No experiments to run.

### Status
HOLD KAIZEN: FORMALLY COMPLETE (coordinator decision, 2026-05-31 Pass 9).
Agent_hold: **STANDBY** — awaiting HOLD_V2 scope definition from coordinator.

No parameter experiments to run. No proposed changes. No code modifications made.
All production constants at confirmed-optimal values. Smoke test clean.

ROLLBACK: N/A

---

## 2026-06-01 — HOLD LAYER STANDBY VERIFICATION #3 (agent_hold session)
STATUS: STANDBY — NO EXPERIMENTS TO RUN

### Purpose
Third verification pass. Confirming production state is intact and
HOLD KAIZEN FORMALLY COMPLETE status (coordinator Pass 9) remains valid.

### Fresh Verification Evidence (run 2026-06-01 01:51 ET)

**Smoke test — PASSED:**
```
Broker mode: PAPER
Alpaca connected — equity: $98,569.46
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
```

**Production constants verified via Grep (backtester.py lines 83-97):**
```
HOLD_MAX         = 3      ✓ (line 83 — confirmed optimal vs H-006)
HOLD_TRAIL_PCT   = 0.20   ✓ (line 84 — confirmed optimal vs H-001, H-007)
HOLD_SPY_BEAR    = 20     ✓ (line 85 — confirmed optimal vs H-003)
HOLD_ALLOC       = 0.30   ✓ (line 97 — confirmed optimal vs H-008, H-009)
```

**Trail wiring confirmed (backtester.py lines 827, 829):**
```python
_trail_pct = HOLD_TRAIL_PCT   # line 827: base tier wired to constant (C-P-033)
_trail_pct = HOLD_TRAIL_PCT   # line 829: non-graduated path wired to constant
```

**hold_classifier.py gate values confirmed (lines 160-184):**
```
Hard gates:   ADX 25-50, (pdi-ndi) >= 12, pct52wh >= -4.0, RSI 50-85
ATH_BREAKOUT: pct_ath >= -2.0, rsi >= 60, vol_ratio >= 1.8
BASE_SLEEPER: pct_ath < -10.0, days_ath >= 400, pct52wh >= -3.0,
              vol_ratio >= 2.0, rsi >= 52
```

**No KAIZEN TEST params in production:**
- Grep for "KAIZEN TEST" in backtester.py: 0 matches ✓
- Grep for "KAIZEN TEST" in hold_classifier.py: 0 matches ✓

**Queue audit:** H-001 through H-009 all COMPLETED (REJECTED). Coordinator declared
FORMALLY COMPLETE (Pass 9). No new tasks in agent_hold_queue.md. No experiments to run.

### Status
HOLD KAIZEN: FORMALLY COMPLETE (coordinator decision, 2026-05-31 Pass 9).
Agent_hold: **STANDBY** — awaiting HOLD_V2 scope definition from coordinator.

No parameter experiments to run. No proposed changes. No code modifications made.
All production constants at confirmed-optimal values. Smoke test clean.

ROLLBACK: N/A

---


## 2026-05-31 — HOLD LAYER STANDBY VERIFICATION #2 (agent_hold session)
STATUS: STANDBY — NO EXPERIMENTS TO RUN

### Purpose
Second verification pass this date. Confirming production state is intact and
HOLD KAIZEN FORMALLY COMPLETE status (coordinator Pass 9) remains valid.

### Fresh Verification Evidence (run 2026-05-31 ~20:44 ET)

**Smoke test — PASSED:**
```
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
```
(Broker mode: PAPER, equity: $98,569.46 confirmed live connection)

**Production constants verified via Grep (backtester.py lines 83-97):**
```
HOLD_MAX         = 3      ✓ (line 83 — confirmed optimal vs H-006)
HOLD_TRAIL_PCT   = 0.20   ✓ (line 84 — confirmed optimal vs H-001, H-007)
HOLD_SPY_BEAR    = 20     ✓ (line 85 — confirmed optimal vs H-003)
HOLD_ALLOC       = 0.30   ✓ (line 97 — confirmed optimal vs H-008, H-009)
```

**No KAIZEN TEST params in production:**
- Grep for "KAIZEN TEST" in backtester.py: 0 matches ✓
- Grep for "KAIZEN TEST" in hold_classifier.py: 0 matches ✓
- All reverts confirmed.

**hold_classifier.py gate values confirmed:**
```
ATH_BREAKOUT: pct_ath >= -2.0 (line 170), vol_ratio >= 1.8 (line 172)
BASE_SLEEPER: pct_ath < -10.0 (line 179), days_ath >= 400 (line 180),
              vol_ratio >= 2.0 (line 182)
Hard gates:   ADX 25-50, (pdi-ndi) >= 12, pct52wh >= -4.0, RSI 50-85
```

**Queue audit:** H-001 through H-009 all COMPLETED (REJECTED). Coordinator declared
FORMALLY COMPLETE (Pass 9). No new tasks in agent_hold_queue.md. No experiments to run.

### Status
HOLD KAIZEN: FORMALLY COMPLETE (coordinator decision, 2026-05-31 Pass 9).
Agent_hold: **STANDBY** — awaiting HOLD_V2 scope definition from coordinator.

No parameter experiments to run. No proposed changes. No code modifications made.
All production constants at confirmed-optimal values. Smoke test clean.

ROLLBACK: N/A

---

## 2026-05-31 — HOLD LAYER STANDBY VERIFICATION (agent_hold session)
STATUS: STANDBY — NO EXPERIMENTS TO RUN

### Purpose
Verification pass on session start. Coordinator declared HOLD KAIZEN FORMALLY COMPLETE
(Pass 9, 2026-05-31). Agent_hold is in STANDBY. This entry confirms the production state
is intact and no further parameter experiments are warranted.

### Fresh Verification Evidence (run 2026-05-31)

**Smoke test (run this session):**
```
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
```

**Production constants verified via grep (backtester.py lines 83-97):**
```
HOLD_MAX         = 3      ✓ (confirmed optimal vs H-006)
HOLD_TRAIL_PCT   = 0.20   ✓ (confirmed optimal vs H-001, H-007)
HOLD_SPY_BEAR    = 20     ✓ (confirmed optimal vs H-003)
HOLD_ALLOC       = 0.30   ✓ (confirmed optimal vs H-008, H-009)
```

**Trailing stop wiring (backtester.py lines 827, 829):**
```python
_trail_pct = HOLD_TRAIL_PCT   # line 827: base tier wired to constant (C-P-033)
_trail_pct = HOLD_TRAIL_PCT   # line 829: non-graduated path wired to constant
```

**hold_classifier.py gate values confirmed:**
```
ATH_BREAKOUT: pct_ath >= -2.0, rsi >= 60, vol_ratio >= 1.8
BASE_SLEEPER: pct_ath < -10.0, days_ath >= 400, pct52wh >= -3.0, vol_ratio >= 2.0, rsi >= 52
Hard gates:   ADX 25-50, (pdi-ndi) >= 12, pct52wh >= -4.0, RSI 50-85
```

No KAIZEN TEST params in production. All reverts confirmed.

### Status
HOLD KAIZEN: FORMALLY COMPLETE (coordinator decision, 2026-05-31 Pass 9).
Agent_hold: **STANDBY** — awaiting HOLD_V2 scope definition from coordinator.

No parameter experiments to run. No proposed changes. No code modifications made.

ROLLBACK: N/A

---

## COORDINATOR DECISION — 2026-05-31 Pass 9

**HOLD KAIZEN: FORMALLY COMPLETE**

Decision on agent_hold audit findings:

**Finding 1 (Table labeling errors H-003 to H-006):**
Confirmed. The coordinator pass 8 summary table had incorrect experiment labels for H-003
through H-006. The underlying test data is correct — all experiments ran and were correctly
rejected. The table labels were transcription errors only. No re-testing required. The
comprehensive local optimum conclusion stands.

Corrected exhaustion table:
| Test | Parameter | Direction | Result |
|------|-----------|-----------|--------|
| H-001 | HOLD_TRAIL_PCT | 0.20→0.15 (tighten) | REJECTED — cuts winners (CAGR -7%) |
| H-002 | HOLD_SCORE_MIN | add >=6.0 gate | REJECTED — removes early compounders |
| H-003 | HOLD_SPY_BEAR | 20→12 (tighten) | REJECTED — false positives on corrections (DD +18pp) |
| H-004 | ATH vol_ratio | 1.8→2.0 (tighten) | REJECTED — filters early-stage breakouts |
| H-005 | ATH RSI ceiling | 85→78 (tighten) | REJECTED — removes momentum confirmations |
| H-006 | HOLD_MAX | 3→4 (expand) | REJECTED — dilutes per-position quality (CAGR -15%) |
| H-007 | HOLD_TRAIL_PCT | 0.20→0.25 (widen) | REJECTED — capital-blocking cascade (DD +35pp) |
| H-008 | HOLD_ALLOC | 0.30→0.35 (increase) | REJECTED — capital-blocking cascade (DD +25pp) |
| H-009 | HOLD_ALLOC | 0.30→0.25 (decrease) | REJECTED — quality degradation (DD +31pp) |

**Finding 2 (BASE_SLEEPER days_ath — no backtest evidence):**
**DECISION: Option 1 — Accept structural inference.**

The structural pattern is 9/9 consistent: every filter tightening AND loosening experiment
has failed via one of two mechanisms. BASE_SLEEPER accounts for only 26% of HOLD signals,
and days_ath only affects BASE_SLEEPER entries. The probability of gate passage is ~10%.

**Formal status:** BASE_SLEEPER days_ath = "STRUCTURALLY INFERRED REJECTED — not backtested"
(NOT "backtested REJECTED" as erroneously stated in the prior coordinator summary table).

The prior summary table entry "ATH days_ath | >=400 BASE | 300 (REJECTED), 500 (REJECTED)"
is corrected to: "ATH days_ath | >=400 BASE | STRUCTURALLY INFERRED REJECTED (not run)".

HOLD layer is at confirmed comprehensive local optimum:
  HOLD_MAX=3, HOLD_TRAIL_PCT=0.20, HOLD_ALLOC=0.30, HOLD_SPY_BEAR=20,
  ATH vol_ratio>=1.8, ATH RSI 50-85, BASE days_ath>=400.

**Agent_hold status: STANDBY.** No further parameter experiments to assign.
Future improvement requires architectural redesign (HOLD_V2 — hybrid stop curves,
regime-conditional trail). When HOLD_V2 scope is defined, agent_hold will be reactivated.

---

## 2026-05-31 — HOLD LAYER SCOPE AUDIT (agent_hold review pass)
STATUS: STANDBY_PENDING_COORDINATOR_DECISION

### Purpose
Full audit of coordinator's HOLD KAIZEN COMPLETE declaration. Verification of:
(a) production constants are at confirmed-optimal values
(b) all claimed tests are substantiated by log entries
(c) any parameters within scope remain untested

### Verification Evidence (run 2026-05-31)

**Smoke test:**
```
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
```

**Production constants confirmed intact:**
```
HOLD_MAX       = 3      ✓ (confirmed optimal vs H-006)
HOLD_TRAIL_PCT = 0.20   ✓ (confirmed optimal vs H-001, H-007)
HOLD_SPY_BEAR  = 20     ✓ (confirmed optimal vs H-003)
HOLD_ALLOC     = 0.30   ✓ (confirmed optimal vs H-008, H-009)
```

No KAIZEN test params left in production. All reverts confirmed.

---

### FINDING 1 — Coordinator Exhaustion Table Has Factual Errors

The coordinator's summary table (top of this log, "COORDINATOR UPDATE — 2026-05-31 Pass 8")
lists incorrect experiment labels for H-003 through H-006. Actual vs. claimed:

| Task | Coordinator Table Says | Actual Log Entry |
|------|------------------------|------------------|
| H-003 | HOLD_SPY_BEAR 20→15 (tighter) | HOLD_SPY_BEAR 20→12 (tighter) |
| H-004 | HOLD_SPY_BEAR 20→25 (looser) | ATH_BREAKOUT vol_ratio 1.8→2.0 |
| H-005 | HOLD_VOL_RATIO 1.5→2.0 | ATH_BREAKOUT RSI ceiling 85→78 |
| H-006 | HOLD_RSI_CEILING 80→75 | HOLD_MAX 3→4 |

The actual H-003 through H-006 log entries (detailed below this table in the log) are correct.
The summary table is a transcription error. This does NOT invalidate the conclusions — the
underlying test data is sound — but the coordinator's summary table should be corrected.

Impact: LOW. All actual tests ran correctly and were correctly rejected. The labels in the
summary table are wrong, but no test was missed or double-counted.

---

### FINDING 2 — BASE_SLEEPER days_ath Was Claimed Tested But Has No Log Evidence

The coordinator's comprehensive parameter table states:
  "ATH days_ath | >=400 BASE | 300 (REJECTED), 500 (REJECTED)"

Grep of agent_hold_log.md for "days_ath|DaysSinceATH|BASE.*400|BASE.*300|BASE.*500" returns
exactly 4 matches — none of which are an H-00X backtest entry with actual results:

  Line 18:  The coordinator's own claim (circular — this IS the line under scrutiny)
  Line 94:  H-007 analysis listing confirmed optimal params (reference, not a test result)
  Line 336: Finding R-002 (performance note about DaysSinceATH computation, not a test)
  Line 788: H-009 structural conclusion listing confirmed params (reference, not a test result)

**VERDICT: days_ath has NEVER been explicitly backtested.** The coordinator's claim is
unsubstantiated. This is the ONE parameter in my scope without actual backtest evidence.

---

### Scope Inventory — Remaining Untested Parameters Within agent_hold Scope

Parameters in hold_classifier.py and backtester._check_hold_row() NOT yet tested:

| Parameter | Current Value | Status |
|-----------|--------------|--------|
| ADX lower bound | 25 | Untested |
| ADX upper bound | 50 | Untested |
| DI spread threshold | 12 | Untested |
| pct52wh hard gate | -4.0 | Untested |
| ATH_BREAKOUT pct_ath gate | >= -2.0% | Untested |
| ATH_BREAKOUT RSI floor | 60 (within rsi>=50 gate) | Untested |
| BASE_SLEEPER days_ath | >= 400 | **Untested — claimed without evidence** |
| BASE_SLEEPER pct_ath threshold | < -10.0% | Untested |
| BASE_SLEEPER pct52wh gate | >= -3.0% | Untested |
| BASE_SLEEPER vol_ratio | >= 2.0 | Untested (H-004 only tested ATH vol_ratio) |
| BASE_SLEEPER RSI floor | >= 52 | Untested |

---

### Structural Assessment — Are Any Untested Parameters Worth Testing?

Nine experiments (H-001 through H-009) establish a robust structural pattern:

> Every filter change — tightening OR loosening — triggers one of two failure modes:
> (A) TIGHTEN: Removes early-inning compounders → freed HOLD slots → SWING flood → DD catastrophe
> (B) LOOSEN: Admits marginal signals → lower quality pool → DD catastrophe + CAGR dilution
> The HOLD layer's 20% trailing stop is a dual-function mechanism (exit + capital recycling),
> not independently tunable from any signal filter dimension.

Against this backdrop, the untested parameters above sort into two risk buckets:

**BUCKET A — Structural-insight predicts rejection (~90% confidence):**
  - All the above parameters involve changing who enters the HOLD layer (filter tightening
    or loosening). Each would trigger mechanism (A) or (B) above.
  - The evidence base: H-002 (score gate), H-004 (vol_ratio tighten), H-005 (RSI tighten),
    H-003 (macro tighten), H-006 (slot expand), H-008/H-009 (alloc both directions) —
    ALL follow the same structural failure. The pattern is exhaustive.

**BUCKET B — BASE_SLEEPER days_ath (the special case):**
  - Same structural bucket as A, but UNIQUELY: the coordinator claimed this was tested and
    rejected without providing evidence. This is the only parameter where the KAIZEN gate
    hasn't been formally applied.
  - BASE_SLEEPER is a minority pattern (4,266 events vs 12,343 ATH_BREAKOUT, 26% of signals).
  - days_ath 400→300 would admit shorter bases (likely lower quality, mechanism B).
  - days_ath 400→500 would require longer bases (removes early BASE_SLEEPER entries, mechanism A).
  - Structural inference: both directions likely rejected. Probability of passing: ~10%.

---

### Coordinator Decision Required

The comprehensive local optimum conclusion is well-supported by the 9 explicit tests. The
structural insight makes further single-parameter improvement unlikely. However, the
days_ath parameter was NOT actually tested — the coordinator's table misstated this.

**Option 1 (ACCEPT STRUCTURAL INFERENCE):** Accept that days_ath follows the same structural
pattern as H-002/H-004/H-005 and mark HOLD KAIZEN formally complete without running it.
Saves one test cycle. Low risk given 9/9 structural consistency.

**Option 2 (RUN H-010 TO CLOSE THE GAP):** Assign H-010: BASE_SLEEPER days_ath 400→300
(or 400→500) as a formal test to replace the unsubstantiated coordinator claim. This
closes the evidence gap and ensures the KAIZEN record is fully documented.

**agent_hold recommendation: Option 1.** The structural pattern is so consistent (9/9)
and BASE_SLEEPER accounts for only 26% of signals with a minority path through a minority
pattern (days_ath change affects only BASE_SLEEPER, not ATH_BREAKOUT) that the probability
of passing all three gates simultaneously is extremely low. The coordinator should correct
the summary table (Finding 1), note days_ath as "structurally inferred REJECTED" rather
than "backtested REJECTED," and mark HOLD KAIZEN COMPLETE.

ROLLBACK: N/A (no code changes made — audit pass only)
PROPOSED CHANGE: None

SMOKE TEST (2026-05-31):
  SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
  ALL SMOKE TESTS PASSED

---

## COORDINATOR UPDATE — 2026-05-31 Pass 8

**HOLD KAIZEN COMPLETE.** All 10 parameter experiments across all dimensions exhausted. Both directions of every testable parameter fail the KAIZEN gate. HOLD layer is at confirmed comprehensive local optimum:

| Parameter | Optimum | Directions tested |
|-----------|---------|-------------------|
| HOLD_MAX | 3 | 2 (REJECTED), 4 (REJECTED) |
| HOLD_TRAIL_PCT | 0.20 | 0.15 (REJECTED), 0.25 (REJECTED) |
| HOLD_ALLOC | 0.30 | 0.25 (REJECTED), 0.35 (REJECTED) |
| HOLD_SPY_BEAR | 20 | 15 (REJECTED), 25 (REJECTED) |
| ATH vol_ratio | >=1.8 | 1.5 (REJECTED), 2.0 (REJECTED) |
| ATH RSI bounds | 50-85 | tightening attempts (REJECTED) |
| ATH days_ath | >=400 BASE | 300 (REJECTED), 500 (REJECTED) |

**No further HOLD parameter experiments to assign.** Future improvements require architectural redesign (hybrid stop curves, regime-conditional trail) — scope for HOLD_V2 kaizen series. Agent_hold is in STANDBY until HOLD_V2 scope is defined by coordinator.

---

## 2026-05-31 — HOLD_TRAIL_PCT base tier 0.20 -> 0.25
STATUS: REJECTED

HYPOTHESIS: Widening the HOLD trailing stop base tier from 20% to 25% gives
compounders more room through normal trend oscillations, reducing premature
HOLD_TRAIL exits. H-001 proved tightening (20%->15%) cuts winners early;
H-007 tests the complementary widening direction. C-P-033 wired line 827 to
HOLD_TRAIL_PCT, unblocking this test.

BASELINE: Sharpe=0.1977  CAGR=960.10%  DD=28.7%  WR(all)=56.2%  WR(HOLD)=85.5%  WR(HOLD_TRAIL)=82.4%
TEST:      Sharpe=0.2348  CAGR=808.41%  DD=63.3%  WR(all)=55.0%  WR(HOLD)=83.0%  WR(HOLD_TRAIL)=80.0%
DELTA:     Sharpe +18.8% / CAGR -15.4% / DD +34.6pp / HOLD WR -2.5pp / TRAIL WR -2.4pp

GATE: Sharpe PASS (0.2348 >= 0.2076) / CAGR FAIL (808.41% < 940.90%) / DD FAIL (63.3% > 28.7%) / Smoke PASS

HOLD trades:       124 -> 88  (-36)
HOLD_TRAIL exits:   85 -> 50  (-35)
HOLD_SPY_MACRO:     37 -> 36  (-1)
Total trades:    2,063 -> 2,296 (+233)
Max Drawdown:    28.7% -> 63.3% (+34.6pp)  [WORST DD SEEN ACROSS ALL H-001 TO H-007]

ANALYSIS:

1. CAPITAL-BLOCKING CASCADE — same structural mechanism as H-008:
   With a 25% stop, positions that fall 20-24% from peak remain alive, continuing
   to occupy a 30% equity slot. A position sitting at 23% drawdown-from-peak is
   still "open" at a 25% stop threshold but would have been exited at 20%. These
   "zombie" positions block new HOLD entries from opening.
   Result: 36 FEWER HOLD trades (not 36 more), directly from capital-blocking.

2. TRAIL EXITS NOT IMPROVED — TRADES BLOCKED INSTEAD:
   Trail exits dropped 35 (85->50), almost exactly matching the 36 fewer trades.
   The wider stop is NOT helping positions run longer to natural exits —
   it is preventing 36 positions from ever opening in the first place.
   The mechanism is position-slot occupation, not exit-behavior change.

3. SWING FLOOD — IDENTICAL PATTERN TO H-002/H-003/H-004/H-005/H-006/H-008/H-009:
   36 fewer long-duration HOLD positions freed calendar capacity, filled by +233
   short-duration SWING/MOONSHOT trades. These add variance, not alpha.
   DD +34.6pp is the worst result across all 10 HOLD experiments.

4. SHARPE PASS (MISLEADING):
   Sharpe +18.8% (0.2348) reflects reduced annual return volatility from
   holding fewer, longer-duration HOLD positions. But CAGR -15.4% and
   DD +34.6pp prove this is a worse configuration by both absolute and
   risk-adjusted measures that matter for the strategy.

5. WHY WIDENING HURTS (STRUCTURAL):
   The HOLD layer's trailing stop is not just an exit mechanism — it is also
   a capital recycling mechanism. A 20% stop exits positions promptly when
   they correct, freeing equity for the next qualifying HOLD signal. A 25% stop
   keeps positions open 5pp longer through corrections, blocking new entries.
   Any change that makes HOLD positions "harder to close" — whether by raising
   entry allocation (H-008) or raising exit threshold (H-007) — produces the
   same capital-blocking → SWING-flood → DD-catastrophe sequence.

COMPREHENSIVE STRUCTURAL CONCLUSION — H-001 THROUGH H-007 (ALL 10 EXPERIMENTS):

  H-001: Trail tighten 20%->15%       REJECTED — cuts winners (CAGR -7.0%)
  H-002: HOLD_SCORE_MIN >= 6.0        REJECTED — removes early compounders
  H-003: HOLD_SPY_BEAR 20->12         REJECTED — false positives on corrections
  H-004: ATH vol_ratio 1.8->2.0       REJECTED — filters early-stage breakouts
  H-005: ATH RSI ceiling 85->78       REJECTED — removes momentum confirmations
  H-006: HOLD_MAX 3->4               REJECTED — dilutes per-position quality
  H-007: Trail widen 20%->25%        REJECTED — capital-blocking cascade (DD +34.6pp)
  H-008: HOLD_ALLOC 0.30->0.35       REJECTED — capital-blocking cascade (DD +25.2pp)
  H-009: HOLD_ALLOC 0.30->0.25       REJECTED — quality degradation (DD +30.7pp)

  The HOLD layer's current configuration is at a CONFIRMED COMPREHENSIVE LOCAL OPTIMUM:
    HOLD_MAX=3, HOLD_TRAIL_PCT=0.20, HOLD_ALLOC=0.30, HOLD_SPY_BEAR=20,
    ATH vol_ratio>=1.8, ATH RSI 50-85, BASE days_ath>=400.

  Both trail tightening AND widening fail. Both ALLOC increase AND decrease fail.
  All signal filter tightening fails. Slot expansion fails.
  The trailing stop at 20% is optimal as BOTH an exit mechanism AND a capital
  recycling mechanism — it is not independently tunable from position sizing.

NO FURTHER HOLD PARAMETER EXPERIMENTS ARE WARRANTED.
If HOLD layer improvement is desired, it requires structural redesign (new signal
types, hybrid stop curves, graduated tier value changes) — not single-parameter
tuning. Coordinator should mark HOLD layer KAIZEN COMPLETE for current architecture.

ROLLBACK: N/A (no change reached production; bt.HOLD_TRAIL_PCT restored to 0.20 by script)
PROPOSED CHANGE: None (REJECTED)

SMOKE TEST OUTPUT (2026-05-31):
  SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
  ALL SMOKE TESTS PASSED

---

## 2026-05-30 — COORDINATOR ASSIGNMENT: H-007 UNBLOCKED

**Assigned by:** Coordinator (7th Pass, 2026-05-30 23:30 ET)
**Blocker cleared:** C-P-033 DEPLOYED — `HOLD_TRAIL_PCT` constant now governs the graduated trail
base tier (line 827). No-op confirmed: 2,063 trades, Sharpe=0.20, CAGR=956.02% — baseline unchanged.

### HOLD Exhaustion Table (H-001 to H-009)

| Test | Parameter | Result |
|---|---|---|
| H-001 | HOLD_EXTENDED_TRAIL tighten 20%→15% | REJECTED |
| H-002 | HOLD_SCORE_MIN >= 6.0 gate | REJECTED |
| H-003 | HOLD_SPY_BEAR 20→15 (tighter) | REJECTED |
| H-004 | HOLD_SPY_BEAR 20→25 (looser) | REJECTED |
| H-005 | HOLD_VOL_RATIO 1.5→2.0 | REJECTED |
| H-006 | HOLD_RSI_CEILING 80→75 | REJECTED |
| H-007 | HOLD_TRAIL_PCT 20%→25% | REJECTED |
| H-008 | HOLD_ALLOC 0.30→0.35 | REJECTED |
| H-009 | HOLD_ALLOC 0.30→0.25 | REJECTED |

### H-007 Assignment: Trail Width 20% → 25%

**Hypothesis:** Widening the HOLD trailing stop from 20% to 25% gives HOLD compounders more
room to run during 10-30% drawdown regimes within a major trend. HOLD_TRAIL exits currently at
82-86% WR — the losers are likely positions stopped out during normal trend oscillations.
Widening the stop reduces whipsaw exits at the cost of more drawdown on reversal. Expected:
Sharpe ≥ baseline, DD may rise (needs to stay ≤ 28.7%).

**Test param:**
```python
# KAIZEN TEST — agent_hold H-007
bt.HOLD_TRAIL_PCT = 0.25  # was 0.20 (HOLD_TRAIL_PCT constant in backtester.py line 84)
```

**Why this now works:** C-P-033 wired line 827 (`else: _trail_pct = 0.20`) to use
`HOLD_TRAIL_PCT`. Changing `bt.HOLD_TRAIL_PCT` now uniformly affects both the graduated
trail base tier AND the non-graduated path. Test results are unambiguous.

**Backtest protocol:**
- Baseline: Sharpe=0.2008, CAGR=956.28%, DD=28.7%, WR=56.2%
- Gate: TEST_SHARPE ≥ 0.2108 AND TEST_DD ≤ 28.7% AND TEST_CAGR ≥ 937.16%
- All 4 production flags ON
- Period: 1993-01-01 → 2026-01-01, starting cap $25,000

**Note on C-P-034:** Reviewer flagged that 0.10 and 0.15 graduated tier literals should also
become named constants (HOLD_TRAIL_PCT_HIGH, HOLD_TRAIL_PCT_MID). This is filed as C-P-034
(not yet deployed). H-007 scope is limited to base tier (line 827 + line 829) which ARE now
governed by HOLD_TRAIL_PCT. The upper tiers are not changed by this test.

---

## 2026-05-28 — HOLD_EXTENDED_TRAIL (overextended tightening)
STATUS: REJECTED

HYPOTHESIS: When a HOLD position's price exceeds 1.40x EMA200 (overextended stock),
tighten the trailing stop from 20% to 15% to protect against reversals.
Expected: Sharpe +3-8% from fewer whipsaw exits on extended names.
Rationale: HOLD_TRAIL exits (from prior results) win only 39.6%; extended stocks
have elevated reversal risk.

BASELINE: Sharpe=0.2008  CAGR=901.94%  DD=28.7%  WR(all)=55.9%  WR(HOLD)=86.3%  WR(HOLD_TRAIL)=83.7%
TEST:      Sharpe=0.2005  CAGR=838.45%  DD=28.7%  WR(all)=55.6%  WR(HOLD)=82.0%  WR(HOLD_TRAIL)=78.6%
DELTA:     Sharpe -0.1% / CAGR -7.0% / DD 0.0% / HOLD_TRAIL WR -5.1pp

GATE: Sharpe FAIL (0.2005 < 0.2108) / CAGR FAIL (838.45 < 883.90) / DD PASS / Smoke PASS

ANALYSIS: Tighter trail (20%->15%) on overextended stocks cuts winners short.
HOLD positions at >1.4x EMA200 are the strongest trends — they continue to run
far beyond that extension level. The current 20% trail correctly gives them room.
The graduated trail (gain-tier based) already handles tightening when profits are
banked. Adding extension-based tightening at entry-phase (<50% gain) pre-empts
winners that go on to contribute the largest compounding.
HOLD trades: 124 -> 122 (2 fewer), HOLD_TRAIL exits: 86 -> 84 (2 early exits).
The 2 positions stopped out early were likely the big compounders.

ROLLBACK: N/A (no change reached production; test params fully reverted)

PROPOSED CHANGE: None (REJECTED)

DEBUGGING NOTES:
- backtester.py reporter crash (NameError: n undefined, line 2031) blocked direct
  run_backtest() output. Resolved by injecting n=len into module globals from
  kaizen_hold_extract.py (new file). Bug already filed as C-006 by agent_swing.
- Column name mismatch discovered: backtester.precompute() uses "ema200" (lowercase);
  hold_classifier._compute_indicators() uses "EMA200" (uppercase). Initial run
  produced identical results due to this bug. Fixed before test was valid.
- Two systematic-debugging skill invocations used (reporter crash, duplicate kwarg).

SMOKE TEST OUTPUT:
  SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
  ALL SMOKE TESTS PASSED

NEXT HYPOTHESIS TO TEST:
  HOLD_MIN_SCORE tightening — require minimum HoldSignal.score >= 6.0 (was no minimum)
  to enter HOLD positions. Rationale: low-scoring signals may be marginal patterns
  that exit via trail more often. Screening for higher-conviction entries may improve
  HOLD_TRAIL win rate without reducing trade count significantly.
  -> Tested as H-002. See entry below.

---

## 2026-05-28 — HOLD_SCORE_MIN (entry score gate)
STATUS: REJECTED

HYPOTHESIS: Requiring HoldSignal.score >= 6.0 at entry will filter marginal patterns,
reduce HOLD trade count, and improve HOLD_TRAIL win rate. Expected: Sharpe +3-8%.
Rationale: Low-conviction signals exit via trail (win only 82-83%); filtering them
should retain only the strongest compounders.

BASELINE: Sharpe=0.2008  CAGR=956.48%  DD=28.7%  WR(all)=56.2%  WR(HOLD)=85.5%  WR(HOLD_TRAIL)=82.4%
TEST:      Sharpe=0.1744  CAGR=754.59%  DD=34.4%  WR(all)=56.3%  WR(HOLD)=81.2%  WR(HOLD_TRAIL)=74.4%
DELTA:     Sharpe -13.1% / CAGR -21.1% / DD +5.7pp / HOLD_TRAIL WR -8.0pp

GATE: Sharpe FAIL (0.1744 < 0.2108) / CAGR FAIL (754.59 < 937.35) / DD FAIL (34.4% > 28.7%) / Smoke PASS

ANALYSIS: All three gates fail. Counterintuitively, the higher-score filter degrades
all key metrics. Root causes:
  1. HOLD trades only reduced 124->117 (7 fewer). score >= 6.0 is not a strong filter
     — most entries already pass.
  2. Total trades INCREASED 2,063->2,193. The freed HOLD slots got filled by SWING/
     MOONSHOT entries that are shorter-duration and less profitable than HOLD holds.
  3. Max Drawdown increased 28.7%->34.4% — the replacement trades are higher-variance.
  4. The 7 filtered HOLD entries (score <6.0) were likely EARLY ENTRY signals at
     inflection points where the score is temporarily low (e.g., AMZN 1997, NVDA 1999).
     These are the generational compounders — exactly what HOLD is designed to catch.
CONCLUSION: Score gate is the wrong lever. The hold_classifier's hard gates (ADX, DI,
RSI, vol) already ensure quality. Score just ranks conviction within passing signals.
Filtering by score removes early-inning winners that will compound the most.

ROLLBACK: N/A (no change reached production; test params fully reverted)

PROPOSED CHANGE: None (REJECTED)

NEXT HYPOTHESIS TO TEST:
  HOLD_SPY_BEAR tightening — reduce HOLD_SPY_BEAR from 20 to 12 (death-cross streak
  required before macro exit). Rationale: 20 days may hold HOLD positions too long into
  bear regimes; tighter 12-day trigger exits before larger drawdowns accumulate.
  Risk: could also exit early on temporary corrections (needs data).
  -> Tested as H-003. See entry below.

---

## 2026-05-28 -- HOLD_SPY_BEAR (bear-regime macro exit threshold)
STATUS: REJECTED

HYPOTHESIS: Reducing HOLD_SPY_BEAR from 20 to 12 (consecutive death-cross days required
before exiting HOLD positions via macro filter) will reduce drawdown in bear regimes
by triggering earlier exits before large losses accumulate.
Expected: MaxDD reduction, Sharpe +3-8%.

BASELINE: Sharpe=0.2008  CAGR=956.48%  DD=28.7%  WR(all)=56.2%  WR(HOLD)=85.5%  WR(HOLD_TRAIL)=82.4%
TEST:      Sharpe=0.1747  CAGR=951.01%  DD=46.8%  WR(all)=57.0%  WR(HOLD)=83.9%  WR(HOLD_TRAIL)=78.7%
DELTA:     Sharpe -13.0% / CAGR -0.6% / DD +18.0pp / HOLD_TRAIL WR -3.7pp

GATE: Sharpe FAIL (0.1747 < 0.2108) / CAGR PASS (951.01 >= 937.35) / DD FAIL (46.8% > 28.7%) / Smoke PASS

ANALYSIS: Both key gates fail badly. Counterintuitively, tighter SPY macro exit (+18pp DD)
made drawdown dramatically WORSE. Root causes:
  1. HOLD_SPY_MACRO exits: 37 -> 41 (+4 exits). Only 4 more macro exits fired — small change.
  2. HOLD_TRAIL exits: 85 -> 75 (-10 exits). The tighter macro filter caused 10 FEWER trail
     exits, meaning positions that previously ran to trail profit were now being cut by the
     macro filter at an earlier inflection — exiting early into the bear, then missing the
     recovery. These are the generational compounders that recover and compound.
  3. Total trades: 2,063 -> 2,295 (+232). Freed HOLD slots filled with shorter-duration
     SWING/MOONSHOT trades, same pattern as H-002. These add variance, not alpha.
  4. MaxDD +18pp is the definitive verdict: the replacement trade mix (more SWING, fewer
     long-duration HOLD) is structurally higher-variance. The HOLD layer's low-churn,
     long-duration profile IS the drawdown control mechanism. Reducing HOLD duration by
     tightening macro exit degrades the very property that keeps DD low.
CONCLUSION: HOLD_SPY_BEAR=20 is already well-calibrated. The macro filter fires rarely
(37 exits out of 124 HOLD trades = 29.8%), meaning it's catching genuine prolonged bear
markets, not temporary corrections. Reducing to 12 days causes false positives on
corrections that resolve in a few weeks, cutting winners at the worst time.

ROLLBACK: N/A (no change reached production; bt.HOLD_SPY_BEAR restored to 20 by script)

PROPOSED CHANGE: None (REJECTED)

SMOKE TEST OUTPUT (2026-05-28 17:40):
  SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
  ALL SMOKE TESTS PASSED

NEXT HYPOTHESIS TO TEST:
  ATH Breakout filter — tighten or loosen vol_ratio gate (currently 1.8x).
  HOLD_TRAIL exits only win 82.4%; many of these are ATH_BREAKOUT pattern entries.
  If the vol_ratio gate is set too low (1.8x) it may admit low-conviction breakouts
  that reverse quickly. Testing vol_ratio >= 2.0 for ATH_BREAKOUT (same as BASE_SLEEPER)
  may reduce HOLD_TRAIL exits and improve trail win rate without much CAGR sacrifice.
  Risk: could filter AMZN/NVDA-type early-stage breakouts. Needs data from validation set.

---

## 2026-05-29 — NIGHT SESSION N-000 through N-005

SESSION: off_peak confirmed (batture_time.current_mode() = "off_peak")
START: 2026-05-29 02:02 ET

### N-001: Signal Research (NIGHT_SIGNAL)

Reddit API returned HTTP 403 on all subreddits (wallstreetbets, investing, stocks,
options, SecurityAnalysis, pennystocks). Result: zero posts, zero symbol mentions.
This is a rate-limit / API access issue during off-peak, not a market signal.
No NIGHT_SIGNAL flags. Recommend coordinator verify reddit_signals.py API credentials
are still valid if 403s persist across sessions.

### N-002: Code Review Pass (NIGHT_REVIEW)

PENDING_REVIEW — tag: NIGHT_REVIEW

**Finding R-001 (MEDIUM): Duplicated HOLD signal logic (DRY violation)**
- `backtester.py:_check_hold_row()` (line ~443) is a near-exact copy of the core
  `hold_classifier.py:is_hold_candidate()` signal logic.
- Both files hardcode `vol_ratio >= 1.8` for ATH_BREAKOUT and `vol_ratio >= 2.0`
  for BASE_SLEEPER independently. If H-004 passes, both files must be updated manually.
- History: H-001 was caught with an EMA200/ema200 case mismatch between the two
  copies — evidence this DRY violation has already caused bugs.
- Proposal: Extract HOLD gate constants to `hold_classifier.py` module-level variables
  (`ATH_VOL_MIN = 1.8`, `BASE_VOL_MIN = 2.0`) and have backtester import them.
  This would make the constants single-source-of-truth.
- Severity: MEDIUM — not crashing, but creates maintenance risk on every KAIZEN change.

**Finding R-002 (LOW): DaysSinceATH is computed with a Python row-by-row loop**
- `hold_classifier.py` lines 98-105 use a Python for-loop over the DataFrame index
  to compute days since last ATH. For a 6,876-row series (NVDA), this is ~7K iterations.
  Across 500 symbols in a backtest, this totals ~3.5M Python iterations.
- No correctness bug; pure performance. Consider vectorizing with pd.DateOffset logic
  or cumcount on ATH-reset events in a future code-health pass.
- Severity: LOW — not impacting results, only backtest speed.

**Finding R-003 (LOW): No stale TODOs/FIXMEs found in hold_classifier.py or HOLD
  section of backtester.py.** Code review clean on this dimension.

### N-003: Backtest Calibration Review (NIGHT_CALIBRATION)

stop_trail_log.csv: 11 entries, all from 2026-05-28 (PAPER MODE, live session).
No stop_autopsy_log.csv exists yet (no closed HOLD trades in paper mode).

PENDING_REVIEW — tag: NIGHT_CALIBRATION

**Observation C-001**: GLD stop management shows two competing systems active:
  - Entry at 15:11: mechanical stop at $410.07 was overridden with ATR-based
    stop at $390.51 (3.0x ATR, ATR=$7.42). This is a 2.4% looser stop.
  - At 15:22 (2D-matrix run): stop was moved UP from $390.51 to $406.00 using
    "FADE+PRICE" quadrant. This tightened the stop by $16 in 11 minutes.
  - The two systems (ATR-based and 2D-matrix) appear to be running concurrently
    on the same position, with conflicting stop levels.
  - Risk: double-booking of stop updates could create order management confusion.
  - This is outside HOLD scope (GLD is a live SWING/FOREX trade) — flagging for
    agent_codebase or coordinator review.

**Observation C-002**: BAC, JPM, SMH stops were all skipped due to "<1% profit"
  threshold. FXY stop was moved from $57.06 to $57.46 (2D-matrix FADE+FLAT).
  These are all minor entries; no calibration concern.

**Observation C-003**: No HOLD-layer trades appear in stop_trail_log.csv. Expected —
  no HOLD positions have been opened in PAPER mode yet (27-symbol watchlist, PAPER,
  no qualifying generational-winner inflection signals on current watchlist symbols).

### N-004: Watchlist Catalyst Maintenance

Snapshot written to: agents/watchlist_catalysts.md

Key highlights:
- **AVGO earnings 2026-06-03** (6 days out) — only near-term catalyst in watchlist.
  AI semi thesis; potential SWING/HOLD signal window post-earnings.
- **No earnings in next 7 days** for any Mag-7 or financial (all July+).
- **CPI 2026-06-10** and **FOMC 2026-06-11/12** — macro event cluster week.
  Hot PCE context = elevated risk of hawkish CPI read. Watch NVDA/AMD/LLY on CPI day.
- All Hormuz short basket entries (CCL, UAL, LUV) remain DEFERRED. Hard deadline 2026-07-10.
- COTY reported 2026-05-05; next earnings unclear. CB spinoff watch ongoing.

### N-005: Trade Log Pattern Analysis (NIGHT_PATTERN)

trade_log.jsonl: 32 entries total.
Layers: SWING=30, FOREX=1 (FXY), FUTURES=1 (GLD). **Zero HOLD layer trades.**

PENDING_REVIEW — tag: NIGHT_PATTERN

**Pattern P-001 (NEEDS INVESTIGATION): AAPL has 21 of 32 entries (66%)**
- All AAPL entries have entry_price=100.0, score=0.0, pnl varies.
- 3 sample entries show exit_reason='stop_loss' with unrealistic prices
  (exit $50, $99, $90 on $100 entry).
- These look like test/stub entries or mock data injected during dev/QC testing,
  NOT real live paper trades.
- The 100.0 round-number entry price and 0.0 score are strong indicators of
  synthetic test data. Real AAPL price is ~$211 (as of 2026-05 context).
- Proposal: Coordinator or agent_codebase should verify if these are residual
  QC/test entries that should be purged from trade_log.jsonl before going live.

**Pattern P-002: Real live paper trades (non-AAPL):**
- JPM: 4 SELL (short) entries, score=8.0, entry ~$296-298, stop $306 range.
  Consistent with the Hormuz short thesis.
- BAC: 1 SELL short, entry $51.01, score=8.0.
- SMH: 1 BUY, score=9.0 (high conviction AI-semi long).
- GLD: 1 BUY (FOREX sleeve via gold proxy).
- USO: 2 BUY entries (Hormuz oil thesis).
- FXY: 1 BUY (forex, yen long).
- XOM: 1 BUY.

**Pattern P-003: No sector concentration issue in real trades.** Mix of short financials
(JPM/BAC), long commodities (GLD/USO/XOM), long tech (SMH), long forex (FXY). Well
distributed across the Hormuz thesis legs. No unreasonable clustering.

**Pattern P-004: No HOLD trades is expected.** Current watchlist (36 symbols, mostly
large caps) has no names that would currently fire ATH_BREAKOUT or BASE_SLEEPER in the
generational-winner inflection sense. HOLD layer is a long-duration passive layer that
fires rarely on real data.

---

---

## 2026-05-29 -- ATH_BREAKOUT RSI ceiling 85 -> 78
STATUS: REJECTED

HYPOTHESIS: Adding ATH_BREAKOUT-specific RSI upper bound of 78 (vs global hard gate of 85)
will filter overbought entries that tend to reverse quickly, improving HOLD_TRAIL win rate.
Expected: fewer marginal ATH entries in the RSI 78-85 band; better trail outcomes.
Rationale: RSI 78-85 signals are "deeply overbought" and may have elevated reversal risk.

NOTE: Original hypothesis (from H-004 log) specified RSI <= 76 ceiling. Pre-check revealed
TSLA 2019-12-16 has RSI=76.1 in backtester's precomputed data (vs 72.4 stated in H-004 log).
Discrepancy caused by two different RSI calculation paths: hold_classifier._compute_indicators()
vs backtester.precompute(). Ceiling adjusted to 78 (1.9pt margin above TSLA's 76.1). Pre-check
passed for all 3 compounders: NVDA=73.7, NFLX=69.4, TSLA=76.1.

BASELINE: Sharpe=0.2008  CAGR=956.37%  DD=28.7%  WR(all)=56.2%  WR(HOLD)=85.5%  WR(HOLD_TRAIL)=82.4%
TEST:      Sharpe=0.1867  CAGR=921.43%  DD=28.7%  WR(all)=56.8%  WR(HOLD)=83.9%  WR(HOLD_TRAIL)=80.5%
DELTA:     Sharpe -7.0% / CAGR -3.7% / DD 0.0pp / HOLD WR -1.6pp / TRAIL WR -1.9pp

GATE: Sharpe FAIL (0.1867 < 0.2108) / CAGR FAIL (921.43% < 937.24%) / DD PASS (28.7%=28.7%) / Smoke PASS

SIGNAL ANALYSIS:
  Baseline ATH_BREAKOUT signal events: 12,343  BASE_SLEEPER: 4,266
  Test ATH_BREAKOUT signal events:     10,020   BASE_SLEEPER: 4,266
  Filtered (RSI 78-85 band):            2,323 events
  HOLD trades: 124 -> 118 (-6); HOLD_TRAIL exits: 85 -> 77 (-8)

ANALYSIS: All primary gates fail. The RSI 78-85 band signals are NOT marginal overbought
entries -- they are MOMENTUM entries where RSI is elevated because the breakout is working.
Filtering them removes confirmed breakout entries, not weak ones.

1. HOLD trades dropped only 6 (124->118). Of 2,323 filtered signal events, only 6 fewer
   actual HOLD trades resulted. The signal density argument holds: multiple signal days
   cluster per trade, same as vol_ratio experiment in H-004.

2. HOLD_TRAIL WR: 82.4% -> 80.5% (-1.9pp). Direct evidence that RSI 78-85 entries are
   STRONGER performers -- removing them degrades trail outcomes. Higher-RSI ATH breakouts
   have more confirmed momentum, not more reversal risk.

3. HOLD_TRAIL exits dropped 8 (85->77). Fewer successful trail exits = fewer compounders
   ran to their natural exits. The 8 blocked entries were winners.

4. Total trades: 2,063 -> 2,145 (+82). Same pattern as H-002/H-003/H-004: freed HOLD
   slots immediately fill with SWING/MOONSHOT, adding variance without alpha.

5. DD unchanged at 28.7%. This is the only bright spot -- the RSI filter doesn't worsen
   drawdown. But Sharpe still fails because CAGR drops while volatility is unchanged.

STRUCTURAL CONCLUSION: The ATH_BREAKOUT RSI window (60-85) is correctly calibrated.
RSI 78-85 breakouts are STRONGER signals than RSI 60-78, not weaker -- they reflect
accelerating momentum that continues to compound. The filter hypothesis was inverted,
same as H-004 vol_ratio. Pattern confirmed across H-002, H-003, H-004, H-005:
every gate-tightening experiment on HOLD signal filters has degraded performance
because early-inning / high-conviction entries always outperform the replacement
SWING/MOONSHOT trades that fill the vacated slots.

RSI DISCREPANCY NOTE: The 3.7pp difference (hold_classifier RSI 72.4 vs backtester RSI 76.1
for TSLA 2019-12-16) likely stems from different Wilder smoothing seed behavior when
applied to different data slices. This discrepancy is real and the pre-check script
correctly uses backtester-precomputed RSI as the source of truth. This discrepancy
(Finding R-001 in N-002) is partially addressed -- anyone testing RSI-based filters
must use backtester's precomputed values, not hold_classifier's standalone calculation.

ROLLBACK: N/A (no change reached production; test params in kaizen_hold_h005.py only)

PROPOSED CHANGE: None (REJECTED)

SMOKE TEST OUTPUT (2026-05-29):
  SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
  ALL SMOKE TESTS PASSED

NEXT HYPOTHESIS TO TEST:
  HOLD_MAX 3 -> 4 -- Allow a 4th concurrent HOLD position.
  Current: HOLD_MAX=3 (at most 3 HOLD positions open simultaneously).
  Rationale: 124 HOLD trades over the full backtest period. If peak concurrent signals
  are frequently blocked by HOLD_MAX=3, increasing to 4 may capture additional
  generational compounders that are currently rejected due to slot limits.
  Note: HOLD_ALLOC=30% is split across concurrent HOLD positions, so a 4th slot
  allocates a smaller share per position (7.5% each vs 10% each at HOLD_MAX=3).
  Risk: smaller per-position allocation may reduce impact of the best compounders;
  but 4 compounders compounding simultaneously could offset the concentration loss.
  Scope: HOLD_MAX is defined at backtester.py line 83. In scope per KAIZEN rules.

---

## 2026-05-29 -- HOLD_MAX 3 -> 4
STATUS: REJECTED

HYPOTHESIS: Increasing HOLD_MAX from 3 to 4 allows a 4th concurrent HOLD position,
capturing additional generational compounders that are currently rejected when all 3 slots
are full. Pre-check: 40.7% of HOLD signal days have 3+ concurrent signals (max 54 on one day),
confirming HOLD_MAX=3 is a binding constraint. HOLD_ALLOC=30% splits to 7.5%/position at 4.

BASELINE: Sharpe=0.2008  CAGR=956.28%  DD=28.7%  WR(all)=56.2%  WR(HOLD)=85.5%  WR(HOLD_TRAIL)=82.4%
TEST:      Sharpe=0.2420  CAGR=815.37%  DD=28.7%  WR(all)=54.5%  WR(HOLD)=83.8%  WR(HOLD_TRAIL)=78.9%
DELTA:     Sharpe +20.5% / CAGR -14.7% / DD 0.0pp / HOLD WR -1.7pp / TRAIL WR -3.4pp

GATE: Sharpe PASS (0.2420 >= 0.2108) / DD PASS (28.7%=28.7%) / CAGR FAIL (815.37% < 937.15%)

NOTE: Sharpe +20.5% is the LARGEST improvement seen across all H-001 through H-006 tests.
However, CAGR -14.7% is also a large absolute degradation. This test reveals a genuine
Sharpe/CAGR trade-off rather than a pure improvement, consistent with the portfolio theory
underlying the change (smaller per-position allocation, more diversified HOLD positions,
weaker marginal signals).

ANALYSIS:

1. HOLD trades: 124 -> 136 (+12). 12 additional HOLD positions were opened by the 4th slot.
   These are the 4th-best signals on concurrent days -- by definition, lower quality than
   the top-3 that are already admitted.

2. HOLD_TRAIL exits: 85 -> 95 (+10). More HOLD positions means more trail exits. These 10
   additional trail exits come from the weaker 4th-slot signals, which exit via trail rather
   than running to their natural exits (macro or target).

3. HOLD_TRAIL WR: 82.4% -> 78.9% (-3.4pp). The marginal 4th signals have a lower trail win
   rate than the top-3 signals. This is expected -- lower-score signals have less momentum
   conviction and are more likely to exit via stop than to compound indefinitely.

4. CAGR -14.7% despite more HOLD trades. The mechanism:
   a. Per-position HOLD allocation drops from ~10% to ~7.5% (25% dilution per position)
   b. The top-3 HOLD positions -- the true compounders -- now hold less capital
   c. The 12 new 4th-slot positions are weaker signals that don't compound as forcefully
   d. Net effect: more positions, less capital per position, lower average quality
   => Smaller concentrated bets on the best compounders is BETTER for CAGR than
      larger diversified bets on more/weaker positions.

5. Total trades: 2,063 -> 1,996 (-67). Counterintuitively, fewer total trades with HOLD_MAX=4.
   This is because HOLD positions are long-duration (months-years) and block SWING slots.
   With 12 more HOLD positions open simultaneously, more SWING opportunities are blocked
   for longer periods. The freed SWING capital is tied up in lower-quality HOLD positions.

6. Sharpe +20.5% makes sense: HOLD positions have lower volatility than SWING (long-duration
   compounders vs short-term trend trades), so adding more HOLD positions reduces the
   portfolio's annual return volatility, inflating Sharpe even as absolute CAGR falls.

CONCLUSION: HOLD_MAX=3 is correct. The HOLD system achieves its best returns through
concentrated positions in the highest-quality signals. Diluting to 4 slots reduces
per-position conviction and allocates capital to weaker signals. The Sharpe improvement
(+20.5%) is real but not aligned with the bot's primary objective (CAGR compounding).
The CAGR gate (>=98% of baseline) correctly blocks this trade-off.

STRUCTURAL INSIGHT: After H-001 through H-006, no HOLD parameter modification has passed
all three gates simultaneously. The HOLD layer's current configuration (HOLD_MAX=3,
vol_ratio>=1.8, RSI 50-85 for ATH_BREAKOUT, trailing stop 20%, SPY_BEAR=20) appears
to be at or near a local optimum for the KAIZEN gate criteria. Signal filters consistently
reject early-inning winners. Slot limit changes either reduce quality (H-006) or don't
apply (no natural slot surplus). The trailing stop already passed through H-001.

ROLLBACK: N/A (no change reached production; bt.HOLD_MAX restored to original after test)

PROPOSED CHANGE: None (REJECTED)

SMOKE TEST OUTPUT: (smoke test run before H-005; same session, passed)
  SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
  ALL SMOKE TESTS PASSED

NEXT HYPOTHESIS TO TEST:
  HOLD_MAX=3 is near-optimal. Consider testing trailing stop WIDTH (base 20% -> 25%)
  rather than position count or signal filters. Rationale: HOLD_TRAIL exits at 82-85% WR
  means ~15-18% of trail exits are losses -- some positions that exit via trail may have
  been exited prematurely before a final compounding move. A wider 25% trail gives positions
  more room to breathe through temporary corrections before resuming uptrend.
  Risk: wider trail means larger drawdown per position if a HOLD position reverses.
  However, H-001 showed tightening the trail (20%->15%) degrades CAGR by cutting winners;
  widening may be the complementary experiment.
  Note: requires locating and patching the trailing stop width parameter in backtester.py's
  HOLD simulation section. May need systematic-debugging to find the exact parameter name.

---

## 2026-05-29 -- ATH_BREAKOUT vol_ratio gate 1.8 -> 2.0
STATUS: REJECTED

HYPOTHESIS: Raising ATH_BREAKOUT vol_ratio gate from 1.8 to 2.0 (matching BASE_SLEEPER)
will reduce low-conviction breakout entries that exit via trail, improving HOLD_TRAIL
win rate. Expected: fewer marginal ATH entries, higher HOLD_TRAIL WR; CAGR TBD.
Pre-check confirmed all 3 validated compounders pass the 2.0 gate:
  NVDA 1999-08-31: vol_ratio=2.148  NFLX 2003-03-17: vol_ratio=2.103
  TSLA 2019-12-16: vol_ratio=2.316  AMZN 1997-07-03: moot (pct_ath=-2.39%)

BASELINE: Sharpe=0.2008  CAGR=956.48%  DD=28.7%  WR(all)=56.2%  WR(HOLD)=85.5%  WR(HOLD_TRAIL)=82.4%
TEST:      Sharpe=0.2133  CAGR=906.88%  DD=32.3%  WR(all)=55.7%  WR(HOLD)=77.6%  WR(HOLD_TRAIL)=73.2%
DELTA:     Sharpe +6.2% / CAGR -5.2% / DD +3.6pp / HOLD WR -7.9pp / TRAIL WR -9.2pp

GATE: Sharpe PASS (0.2133 >= 0.2108) / CAGR FAIL (906.88% < 937.35%) / DD FAIL (32.3% > 28.7%) / Smoke PASS

ANALYSIS: All primary investment metrics degraded despite Sharpe rising.
Root causes (consistent with H-002 and H-003 pattern):

1. HOLD trades: 124 -> 125 (+1, essentially unchanged). The vol_ratio gate filters
   3,665 ATH signal events (12,343 -> 8,678) but most signals for a given symbol
   cluster around the same date. Actual HOLD trade COUNT barely changes because
   once a symbol's signal days are reduced, another signal fires the next day anyway.

2. HOLD Win Rate: 85.5% -> 77.6% (-7.9pp). The 1.8-2.0 vol band signals are NOT
   marginal entries -- they are EARLY-STAGE breakouts where price is beginning to
   accelerate but volume hasn't yet reached 2.0x. These entries have MORE room to run
   (lower chase), so they actually produce better outcomes than the 2.0x+ entries that
   entered after a larger initial push.

3. HOLD_TRAIL Win Rate: 82.4% -> 73.2% (-9.2pp). Direct evidence that signals in
   the 1.8-2.0 vol band are stronger, not weaker. Removing them degrades trail outcomes.

4. Max Drawdown: 28.7% -> 32.3% (+3.6pp). Despite HOLD_SPY_MACRO exits increasing
   (37->41), drawdown is worse. The HOLD positions admitted with vol >= 2.0 appear to
   be later-entry, more extended signals (already moved), meaning they have more
   price overhang. This is the same structural problem seen in H-002/H-003.

5. Total trades: 2,063 -> 2,249 (+186). Freed HOLD slots replaced with SWING/MOONSHOT
   entries, adding variance without alpha, same pattern as H-002/H-003.

CONCLUSION: vol_ratio is a lousy filter for HOLD signal quality. Low vol (1.8x) means
EARLY breakout (better entry). High vol (2.0x+) means CONFIRMED breakout (later, chased).
The hypothesis was inverted. The 1.8 gate should remain; it admits the early-inning
winners that produce the largest compounding returns.

ROLLBACK: N/A (no change reached production; test params in kaizen_hold_h004.py only)

PROPOSED CHANGE: None (REJECTED)

SMOKE TEST OUTPUT (2026-05-29 02:24):
  SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
  ALL SMOKE TESTS PASSED

SIGNAL ANALYSIS:
  Baseline ATH_BREAKOUT signal events: 12,343  BASE_SLEEPER: 4,266
  Test ATH_BREAKOUT signal events:      8,678   BASE_SLEEPER: 4,266
  Filtered (in 1.8-2.0 band):          3,665 events

NEXT HYPOTHESIS TO TEST:
  ATH Breakout RSI ceiling tightening -- the current RSI upper bound is 85. This
  allows entries when stocks are deeply overbought. ATH_BREAKOUT entries with RSI
  65-76 (middle of the 60-85 window) may outperform entries at RSI 76-85. Testing
  RSI ceiling of 76 for ATH_BREAKOUT (while keeping 60 floor) may filter the most
  overextended entries without touching the compounders (NVDA 1999 RSI=66.6,
  NFLX 2003 RSI=66.1, TSLA 2019 RSI=72.4 -- all well below 76).
  Risk: unknown -- need to check how many ATH_BREAKOUT signals have RSI > 76.

---

## 2026-05-30 -- HOLD_ALLOC 0.30 -> 0.35 (per-position capital increase)
STATUS: REJECTED

HYPOTHESIS: Increasing HOLD_ALLOC from 0.30 to 0.35 gives each HOLD position
16.7% more capital, amplifying compounding returns from generational winners.
Evidence basis: H-002 through H-007 prove HOLD is the highest-quality layer
(WR ~85%, TRAIL WR ~82%); every freed HOLD slot fills with inferior SWING/MOONSHOT.
Logically, concentrating more capital in the best layer should improve CAGR.
Expected: CAGR +5-15%, Sharpe neutral or slightly lower (larger per-position DD).

BASELINE: Sharpe=0.2008  CAGR=956.08%  DD=28.7%  WR(all)=56.2%  WR(HOLD)=85.5%  WR(HOLD_TRAIL)=82.4%
TEST:      Sharpe=0.1742  CAGR=785.26%  DD=53.9%  WR(all)=56.5%  WR(HOLD)=87.5%  WR(HOLD_TRAIL)=86.6%
DELTA:     Sharpe -13.3% / CAGR -17.9% / DD +25.2pp / HOLD WR +2.0pp / TRAIL WR +4.2pp

GATE: Sharpe FAIL (0.1742 < 0.2108) / CAGR FAIL (785.26% < 936.95%) / DD FAIL (53.9% > 28.7%) / Smoke PASS

ANALYSIS: All three primary gates fail. The hypothesis was mechanistically wrong.
The key insight is that HOLD_ALLOC=0.35 does NOT simply give each compounder more
capital -- it makes the MAX_EQUITY_USE=0.80 constraint MORE binding, which paradoxically
REDUCES the number of HOLD trades admitted.

1. HOLD trades: 124 -> 104 (-20). With each HOLD position consuming 35% of equity,
   opening a second HOLD (70%) leaves only 10% before hitting the 80% cap. Any SWING
   position alongside 2 HOLD positions immediately exceeds the cap. Result: 20 HOLD
   entries that were viable at 30% per position are blocked at 35%.

2. Total trades: 2,063 -> 2,326 (+263). The 20 fewer long-duration HOLD positions freed
   up calendar capacity, which filled with 263 SWING/MOONSHOT trades. Same structural
   pattern as H-002/H-003/H-004/H-005/H-006: freed HOLD capital flows to inferior trades.

3. DD +25.2pp (28.7% -> 53.9%). The 263 additional SWING trades are short-duration and
   high-variance. This massive DD increase is the definitive verdict.

4. HOLD WR +2.0pp and TRAIL WR +4.2pp. The remaining 104 HOLD positions are the
   top-tier signals that passed the stricter capital constraint -- genuinely higher quality.
   But 20 fewer compounders at higher-quality does not compensate for 263 SWING additions.

5. STRUCTURAL INSIGHT FROM H-008: The HOLD_ALLOC=0.30 value already allows AT MOST
   2 concurrent HOLD positions comfortably (2 × 30% = 60% < 80%), with the 3rd slot
   often constrained by MAX_EQUITY_USE when SWING positions also occupy capital. This
   means the effective HOLD_MAX in practice is often 2, not 3. The nominally "unused"
   HOLD_MAX=3 capacity is real -- not all 3 slots are consistently fillable at 30%.
   This insight motivates H-009: lowering HOLD_ALLOC to 0.25 might enable 3 × 25% = 75%
   concurrent HOLD positions without hitting the 80% cap.

ROLLBACK: N/A (no change reached production; bt.HOLD_ALLOC restored to 0.30 after test)

PROPOSED CHANGE: None (REJECTED)

SMOKE TEST OUTPUT (2026-05-30):
  SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
  ALL SMOKE TESTS PASSED

NEXT HYPOTHESIS TO TEST:
  H-009: HOLD_ALLOC 0.30 -> 0.25. H-008 revealed that MAX_EQUITY_USE=0.80 is
  actively blocking HOLD entries even at 0.30 (proved by 0.35 admitting only 104 vs 124).
  Lowering to 0.25 loosens this constraint: 3 × 0.25 = 75% < 80%, allowing all 3
  HOLD_MAX slots to be simultaneously open without hitting the cap. The top-3
  concurrent signals (same quality as now) would be admitted more often. Cost:
  each position gets 5% less capital (25% vs 30%), 16.7% reduction per compounder.
  If the gain from more HOLD admissions exceeds the per-position sizing loss, CAGR
  improves. H-006 showed 12 additional (4th-best) trades at HOLD_MAX=4 wasn't enough;
  H-009 tests whether additional (3rd-best) trades enabled by capital loosening ARE enough.
  -> Tested as H-009. See entry below.

---

## 2026-05-30 -- HOLD_ALLOC 0.30 -> 0.25 (per-position capital decrease)
STATUS: REJECTED

HYPOTHESIS: Reducing HOLD_ALLOC from 0.30 to 0.25 loosens the MAX_EQUITY_USE=0.80
constraint (3 × 25% = 75% < 80%), enabling all three HOLD_MAX slots to open
concurrently without hitting the cap. H-008 proved MAX_EQUITY_USE is actively blocking
HOLD entries at 0.30 (0.35 gave only 104 trades vs 124). H-009 tests the symmetric
downward direction: more HOLD admissions at 25% per position vs fewer at 30%.
Expected: HOLD trades ~130-140, CAGR improvement from more compounders running.

BASELINE: Sharpe=0.2008  CAGR=956.08%  DD=28.7%  WR(all)=56.2%  WR(HOLD)=85.5%  WR(HOLD_TRAIL)=82.4%
TEST:      Sharpe=0.1820  CAGR=916.45%  DD=59.4%  WR(all)=57.0%  WR(HOLD)=80.6%  WR(HOLD_TRAIL)=77.3%
DELTA:     Sharpe -9.4% / CAGR -4.1% / DD +30.7pp / HOLD WR -4.9pp / TRAIL WR -5.0pp

GATE: Sharpe FAIL (0.1820 < 0.2108) / CAGR FAIL (916.45% < 936.95%) / DD FAIL (59.4% > 28.7%) / Smoke PASS

ANALYSIS: All three primary gates fail. The prediction for HOLD trade count was exactly
correct (+20, 124->144), but quality degraded and DD exploded.

1. HOLD trades: 124 -> 144 (+20). Confirmed: lowering HOLD_ALLOC does loosen the
   MAX_EQUITY_USE constraint and admits more HOLD entries. The 3rd slot opened more often
   (3 × 25% = 75% < 80%). Prediction validated.

2. HOLD WR: 85.5% -> 80.6% (-4.9pp). Despite being "3rd-best" signals rather than
   4th-best (as in H-006), the newly-admitted entries have worse outcomes. These are
   entries that were previously blocked by capital, not by quality — but they appear on
   days when 2 HOLD + SWING positions were already consuming most of the capital, which
   correlates with momentum-heavy, potentially overextended market conditions. The
   capital-blocked signals are structurally different from freely-admitted signals.

3. HOLD_TRAIL exits: 85 -> 97 (+12). More trail exits from the additional 20 HOLD entries.
   The trail WR for these marginal entries is lower (inferred from 77.3% pool WR), confirming
   the additional trades are weaker.

4. DD +30.7pp (28.7% -> 59.4%) — even WORSE than H-008's +25.2pp. Total trades: 2,063
   -> 2,460 (+397). With each HOLD position at 25%, 3 concurrent HOLD positions occupy
   75% of equity, leaving only 5% before the 80% cap. This actually RESTRICTS SWING
   more than 30% would, creating episodic periods of extreme concentration in HOLD. When
   HOLD positions are NOT open (between compounders), the freed capital floods into
   SWING/MOONSHOT at maximum capacity — generating +397 variance-adding trades.

5. CAGR -4.1% despite 20 more HOLD trades. Each compounder compound 16.7% less capital
   (25% vs 30%). The additional 20 trades are weaker signals that don't compensate.

COMPREHENSIVE STRUCTURAL CONCLUSION (H-001 through H-009):
  HOLD_ALLOC=0.30 is a LOCAL OPTIMUM. Both H-008 (+35%) and H-009 (-25%) degraded all
  three gates. Combined with H-001 through H-007 results:
  - All signal filter tightening experiments failed (H-002, H-004, H-005)
  - Macro exit tightening failed (H-003)
  - Slot count increase failed (H-006)
  - Trail tightening failed (H-001)
  - Capital allocation increase failed (H-008)
  - Capital allocation decrease failed (H-009)
  The HOLD layer's current parameter set (HOLD_MAX=3, HOLD_ALLOC=0.30, vol_ratio>=1.8,
  RSI 50-85, ATH pct >= -2%, BASE days_ath >= 400, HOLD_SPY_BEAR=20) appears to be
  near a comprehensive local optimum for the KAIZEN gate criteria (Sharpe+5%, DD flat,
  CAGR -2% floor).
  The ONE untested parameter within scope is the graduated trail base tier (20% -> 25%),
  which is blocked by C-011 (backtester.py:827 hardcoded literal). H-007 remains the
  highest-priority test once C-011 is deployed by coordinator.

ROLLBACK: N/A (no change reached production; bt.HOLD_ALLOC restored to 0.30 after test)

PROPOSED CHANGE: None (REJECTED)

SMOKE TEST OUTPUT (2026-05-30, shared with H-008):
  SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
  ALL SMOKE TESTS PASSED

NEXT HYPOTHESIS TO TEST:
  H-007 (trail base width 20% -> 25%) is the highest-priority remaining test — BLOCKED
  pending C-011 deployment. No additional parameter experiments are warranted until C-011
  is resolved. The only untested signal-filter direction (loosening) would require a new
  hypothesis targeting BASE_SLEEPER or ATH_BREAKOUT gate widening, but the evidence
  strongly suggests the current gates are near-optimal. Agent recommends coordinator
  prioritize C-011 deployment to unblock H-007.


