# Kaizen Self-Repair Diagnosis — why overnight agents aren't autonomously fixing issues

**Author:** diagnostic session (research-only — no code/config/order changes made)
**Date:** 2026-06-03
**Scope:** Why the overnight kaizen agents are not catching and repairing issues autonomously.

---

> **⚠️ CORRECTION (2026-06-03, post-implementation).** Finding 1's root cause is
> **WRONG**. The "rate limits" are **false positives**, not shared-account
> starvation. The account has ample headroom (Claude Max); detections fired
> 15–97s after start and never produced a parsed reset time. Real cause: the old
> `Is-RateLimit` in `agent_runner.ps1` matched the *prose* "rate limit" / "Usage
> limit" that Claude emits while reading KAIZEN.md and the queue/log files, which
> discuss rate limits as a known issue. **Fix shipped:** `Is-RateLimit` now matches
> only the structured `rate_limit_event` (status ≠ "allowed"); plain-text matching
> removed. The proposed P0 "serialize the fleet" was therefore **not** the right
> fix and was reverted. See `agents/agent_kaizen_implementation_log.md`. Findings
> 2–5 (parser, apply-lane, governance contradiction, human-only blockers) stand
> and were addressed as P1–P4.

---

## TL;DR

The agents **are** running and the self-repair loop **does** work — but at near-zero throughput.
The dominant problem is **shared-account rate-limit starvation**: 8 persistent agent loops + the
coordinator all authenticate as the *same* Claude account and contend for one 5-hour usage window.
That window is exhausted almost immediately, after which **every** agent blind-sleeps ~5h01m. Net
autonomous work is a few minutes per 5-hour window, divided across 8 agents — and the one process
that actually *applies* fixes (the coordinator) is the most starved of all.

Three structural amplifiers make it worse: (1) the reset-time parser never matches the current CLI
output, so agents always wait the maximum 5h fallback instead of the true (often shorter) reset;
(2) only the coordinator may apply changes, and only **one per session**; and (3) `CLAUDE.md` tells
agents to "fix bugs when discovered, do not defer," while their runner prompts + `KAIZEN.md` tell
them "NEVER apply changes directly — proposals only." The explicit, repeated "proposals only"
instruction wins, so the bridge from *discovered issue* → *autonomous fix* is intentionally severed
for 7 of 8 agents and the 8th is rate-starved.

---

## What's actually broken (evidence)

### Finding 1 — PRIMARY: shared-account rate-limit starvation (~99% of wall-clock is sleep)

All eight runners invoke the same binary (`C:\Users\kewjr\.local\bin\claude.exe`) under one login.
Rate-limit hits per runner log (each hit = one ~5h sleep):

| Runner | Rate-limit hits | Clean exits |
|---|---|---|
| coordinator | 24 (of 25 attempts) | **1** |
| codebase | 65 (of 66 attempts) | **1** |
| edgar | 69 | — |
| moonshot | 71 | — |
| wheel | 69 | — |
| swing | 64 | — |
| hold | 63 | — |
| macro | 27 | — |

~452 rate-limit events total. The coordinator completed cleanly **once** in 25 tries; codebase
**once** in 66. Because a Claude subscription's usage window is account-wide, running 8 agents in
parallel does **not** multiply throughput — it burns the shared 5-hour budget 8× faster, then all
8 sleep simultaneously. The coordinator's own cadence shows it: it gets one short burst roughly
every 5 hours (12:40 → 17:54 → 02:10 → 07:22 → 12:38 → 18:33 on 6/2–6/3), each separated by a full
5h01m wait.

### Finding 2 — reset-time parser never matches; agents always wait the 5h fallback

Every single rate limit logs `No reset time parsed -- defaulting to 5h01m wait.` The runner's
`Parse-ResetTime` (regex `resets H:MMam (tz)`) and `Parse-ResetTimeUnix` (regex `"resetsAt": <unix>`)
do not match what the current CLI emits. Consequence: even when the real reset is sooner than 5h,
the agent sleeps the maximum 5h01m. The system never learns the true reset and always over-waits.

### Finding 3 — single-coordinator apply bottleneck + proposals-only design

`KAIZEN.md` is explicit: layer/codebase/macro/edgar agents are **proposals only**
("NEVER apply changes directly — proposals only, always flagged PENDING_REVIEW"). Only the
**coordinator** promotes a proposal to a deployed fix, and the Coordinator Protocol caps it at
**one parameter change per session** ("Never apply more than one change per session"). So:

- 7 agents can *discover* issues but cannot *fix* them.
- The 1 agent that can fix is the most rate-limited process in the fleet.
- Even when it runs, it ships ≤1 change before the next 5h sleep.

This is the "missing bridge between discovered issue and autonomous fix" — it isn't missing, it's a
single-lane bridge guarded by the slowest agent.

### Finding 4 — instruction contradiction (CLAUDE.md vs KAIZEN.md / runner prompts)

- `CLAUDE.md` (auto-loaded, highest priority): *"Fix bugs when discovered… Do not ask permission.
  Do not defer it. The only exception is bugs that require modifying `config.py` or live order paths."*
- `agent_runner.ps1` prompts + `KAIZEN.md`: *"NEVER apply changes directly — proposals only,
  flagged PENDING_REVIEW."*

The agent receives both. The runner prompt and KAIZEN are explicit, repeated, and role-scoped, so
they win — agents defer even the simple, reversible bug fixes that CLAUDE.md actually authorizes.
The two governance documents have never been reconciled.

### Finding 5 — a real class of issues is genuinely un-fixable by any agent (correctly escalated)

`work_queue_log.md` lists **12 outstanding user escalations**, headed by missing `ANTHROPIC_API_KEY`
(blocks AI scoring + the entire MOONSHOT layer). These are secrets / external-account / human-only
actions — no agent can or should self-fix them. They are correctly logged, but only to a file no
human is reading, so they look like "the agents aren't fixing things" when they're actually blocked
on a human.

### What IS working (so the loop is not dead)

The coordinator did deploy real fixes on 6/3 despite the starvation: MACD live/backtest alignment
(`score_trending` hist-sign gates), `C-P-053` (max_tokens 4096), `C-P-059` (startup jitter),
`E-001e` (Google Trends keywords), `C-P-039` (zombie cleanup). The machinery is sound; it's
throughput-starved, single-laned, and partly self-contradicting.

---

## Root-cause hypothesis (ranked)

1. **Concurrency on one account** is the throttle. 8 always-on loops guarantee the shared 5h window
   is exhausted instantly and the whole fleet sleeps. This alone explains ~99% idle time.
2. **Broken reset parsing** turns every limit into a worst-case 5h wait instead of the true reset.
3. **Apply-path is single-lane and coordinator-only**, and the coordinator is the most starved node,
   so proposals pile up faster than they drain.
4. **Governance contradiction** stops the 7 discovery agents from doing the cheap, safe fixes
   CLAUDE.md already permits.
5. A residual set of issues is **human-only** and just needs to be surfaced loudly, not "fixed."

---

## Proposed fix (prioritized, smallest blast radius first)

**P0 — Stop fleet-wide contention (biggest win, low effort).**
Serialize the agents. Replace 8 always-on loops with a single scheduler that runs **one agent at a
time** (or at most 1–2 concurrently), round-robin, with the **coordinator given priority** so the
apply-lane drains. Even better if available: point the agent fleet at a **separate account / API key**
from the live trading bot, so research never starves execution and vice-versa. This converts "8 agents
fighting over one window" into "one window, used deliberately."

**P1 — Fix the reset-time parser.** Capture one real current rate-limit message from a runner log /
stream-json event, update `Parse-ResetTime` / `Parse-ResetTimeUnix` to match the live format, and add
a regression test. Stop blind 5h waits; wake at the true reset. (This is squarely in agent_codebase's
scope and is a textbook `systematic-debugging` + `test-driven-development` task.)

**P2 — Widen the apply-lane safely.** Two complementary moves:
  - Let the coordinator apply **N independent, reversible, non-config, non-strategy fixes per session**
    (it currently caps at 1 to isolate causality — keep the 1-at-a-time rule **only** for strategy
    *parameter* changes that affect backtest comparability; mechanical/code-health fixes don't need it).
  - Authorize discovery agents to directly apply **reversible, in-scope, non-config, non-order, non-
    strategy-parameter** fixes (import errors, dead code, stale tags, doc drift) per CLAUDE.md, while
    keeping config.py / live-order paths / strategy params coordinator-gated. This is the explicit
    reconciliation of Finding 4.

**P3 — Reconcile the governance docs.** Add a short precedence note to both `CLAUDE.md` and
`KAIZEN.md` defining exactly which fix classes are self-apply vs coordinator-gated, so agents stop
receiving contradictory orders. (Coordinator sign-off required to change these — propose, don't edit.)

**P4 — Surface human-only blockers.** The 12 escalations (starting with `ANTHROPIC_API_KEY`) need a
push channel a human actually sees (the existing `alerts.log` / a desktop notification / a single
top-of-file `BLOCKERS.md`), not just a buried line in `work_queue_log.md`.

---

## Constraints honored by this diagnosis

- Research only: no source, `config.py`, watchlist, or order changes were made.
- Findings are sourced from live log inspection (timestamps ≤ minutes old), `schtasks` state, and the
  governance files (`CLAUDE.md`, `KAIZEN.md`, `agent_runner.ps1`), not from stale context.
- P0–P4 are proposals for coordinator/human sign-off; several touch `agent_runner.ps1` and the
  governance docs, which are outside any single layer agent's auto-apply scope.
