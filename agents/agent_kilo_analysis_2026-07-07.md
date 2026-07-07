# Agent Kilo — Gap & Risk Analysis with Solutions
**Date:** 2026-07-07 · **Scope:** two questions — (1) what is this project still missing to be successful, (2) what is the biggest risk right now — with devised solutions. Remediation steps queued as H-010…H-016 in `agents/agent_hotel_queue.md`.

---

## Evidence base (fresh scan, this session)

- **Last repo commit before this session: 2026-06-15 22:28 ET** (`7799615`). Zero fleet commits in the 22 days since, despite KAIZEN's daily post-market schedule for every agent.
- **Live P&L (LIVE_ATTR_2026-06-15):** −$1,656 over 75 completed trades (May 27–Jun 15). Equity ~$92.4K vs ~$100K start. Non-churn trades show avg win $57 vs avg loss −$229 — *inverted* asymmetry for a trend-following system.
- **Objective-function mismatch (coordinator log, Jun 15):** C1 deploy scores sleeve Sharpe 2.38 but **account** Sharpe 0.29 vs baseline 0.72, compounding 5× slower. Coordinator "DECISION NEEDED" never resolved. A tested better stack exists (baseline + forex own-regime gate + vol-target sizing → account Sharpe 0.80–0.82).
- **Live-book violations pending sign-off since Jun 15 (N-036):** compressed take-profits on 5 open positions below entry×1.12 (root cause `swing_trading_bot_v2.py:4842-4860` — compliance never corrects pre-existing TPs); financials concentration 54.1% > 40% cap; armed F signal blocked; N-016 rvol gate awaiting after-close re-validation.
- **Unconfirmed live state:** `halt_trading=True` was set June 12–13 (risk_score=100, Israel–Iran); no record it was lifted. StartWhenAvailable=False on all monitor tasks remains an open CRITICAL human blocker. Whether C1 flags are flipped live is explicitly unknown in the coordinator log.

---

## Question 1 — What is the project still missing to be successful?

The bot's stated purpose is a **compounding account**. Two structural pieces are missing, and both were demonstrated (not hypothesized) by the fleet's own June findings:

### Gap A — No account-level objective wired into the improvement loop
Every KAIZEN gate scores proposals on backtest **sleeve** metrics (per-layer Sharpe/CAGR/DD). The C1 episode proved sleeve metrics can be anti-correlated with the actual goal: C1 "won" on sleeve Sharpe (2.38) by capping winners, and lost on the account curve (0.29 vs 0.72). Separately, live attribution shows the live book losing with inverted win/loss asymmetry — a failure mode sleeve backtests structurally hide and that only one ad-hoc attribution run ever surfaced. The improvement machine is optimizing a proxy, and the proxy diverges.

**Solution A (queued as H-013, H-014, H-015):**
1. **Codify the north star** (KAIZEN.md amendment, coordinator sign-off): every proposal must report account-curve Sharpe, CAGR, and MDD from the portfolio backtest (`_wf_portfolio.py` machinery); sleeve metrics become advisory. The standing rule "always implement the higher-tested result" then has an unambiguous score to compare.
2. **Resolve the C1 decision by that rule:** account Sharpe is the score → baseline + FX-regime-gate + vol-target (0.80–0.82) beats C1 (0.29). Determine whether C1 flags are live; if yes, propose rollback; if no, do not flip.
3. **Make live attribution recurring, not ad-hoc:** a scheduled weekly LIVE_ATTR job (extend `daily_review.py` or a new `live_attribution.py`) decomposing exit reasons, win/loss asymmetry, and slippage vs backtest expectation, writing to `agents/agent_live_attribution_log.md` and firing an alerts.log divergence warning when live asymmetry inverts or hit-rate drops beyond a band. This closes the loop: backtest promises → live verification → edge-decay detection.

### Gap B — No bounded decision throughput
Validated, P&L-relevant fixes sit in "awaiting sign-off" indefinitely: the TP-compliance defect and the concentration breach were fully diagnosed on June 15 with concrete remediations attached, and three weeks later nothing moved. The sign-off rule is correct for order-path changes, but there is no SLA and no escalation, so pending decisions decay silently.

**Solution B (queued as H-016):** a decision SLA — any item tagged awaiting sign-off that is older than 3 trading days is auto-escalated to `agents/human_action_required.md` with severity and a one-line cost-of-delay estimate. Additionally, **compliance-restoring** changes (bringing the live book back *into* already-approved policy, e.g. correcting TPs to the approved entry×1.12, trimming to the approved 40% cap) should be proposed as a new KAIZEN self-apply lane category — restoring policy is not a policy change.

---

## Question 2 — What is the biggest risk right now?

**The oversight pipeline is dead while the live book is unattended.** No agent has committed, logged, or (as far as the repo shows) observed the account since June 15. The system went dark in the worst possible configuration:

- monitors possibly not firing (StartWhenAvailable CRITICAL, open since June 1);
- a bot-start blocker noted the same night (June 15 pre-market commit);
- `halt_trading=True` possibly still latched — if so, zero trading for 3 weeks (pure opportunity cost); if not, trading with
- 5 positions carrying winner-capping TPs, a breached concentration cap, no confirmed hedge state, and possibly the slower C1 strategy.

Every other identified risk (TP defect, concentration, C1) is downstream of this one: they are known-but-unremediated *because* the pipeline is dark. Worse, the failure was silent — nothing in the architecture notices when the fleet itself stops. All watchdogs (`bot_watchdog.py`, `service_watchdog.py`, heartbeat checks) run **on the same machine** they are watching.

**Solution (queued as H-010, H-011, H-012):**
1. **Resume protocol (H-010, CRITICAL):** diagnose why the fleet stopped (runner, scheduler, machine, or API budget), restore it, then run a strictly read-only book reconciliation — positions, open orders, halt flag, C1 flag state, hedge coverage — and publish a fresh state-of-book snapshot before any write action.
2. **Off-machine deadman switch (H-011, CRITICAL):** a GitHub Actions scheduled workflow (runs on GitHub's infra, not the trading box) that checks hours-since-last-commit and hours-since-last `agents/*_log.md` update; if >24h on a weekday, it opens a GitHub issue and notifies the operator. The June outage lasted 22 days because every alarm lived on the machine that went quiet — the deadman must not share fate with the thing it watches.
3. **Execute the June 15 remediation backlog in order (H-012, HIGH):** (a) code fix (b) at `swing_trading_bot_v2.py:4848` so TP compliance self-heals existing positions (patch + test prepared; deployment under coordinator sign-off per order-path rule), (b) concentration trim proposal (GS rotation satisfies both the cap and the armed F entry), (c) after-close stable re-run of `_wf_rvol.py` for the N-016 gate decision.

---

## Priority order
H-010 (restore oversight) → H-011 (deadman, so this never silently recurs) → H-012 (book back into policy) → H-013 (C1 decision) → H-014/H-015 (account-level gates + recurring attribution) → H-016 (decision SLA).

*Agent Kilo, 2026-07-07*
