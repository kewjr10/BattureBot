# BattureBot — Claude Code Project Notes

Three-layer compounding trading system: SWING (trend: EMA+MACD breakout) | HOLD (trend-following) | MOONSHOT (synthetic / pairs). Live on Alpaca paper (~$100K equity). Source-of-truth backtester is `backtester.py`; live bot is `swing_trading_bot_v2.py`.

SWING entry logic: A (TREND) confirmed better on OOS (2026-06-01). EMA20>50>200 + MACD histogram positive & rising, ADX>25 regime gate, RSI band, equity VolRatio>=1.5 (walk-forward OOS Sharpe 2.99 vs 2.42 for BB band-bounce). Backtester and live scan aligned — `morning_scan._check_swing_row` now mirrors `backtester._build_swing_calendar`.

## Agent Roster

Subagents live in `.claude/agents/` and are automatically available to every Claude session in this project. Invoke a subagent with the `Agent` tool, setting `subagent_type` to the agent's `name`.

### quant-analyst

Senior quantitative analyst, swing-horizon focus. Knows the BattureBot architecture, the 6-signal scoring stack, the 7.80 entry threshold, the Stooq data caveats, and the walk-forward infrastructure.

**Invoke `quant-analyst` when:**

- Running or interpreting any backtest (especially walk-forward)
- Researching a new signal, filter, or scoring change
- Validating a proposed strategy change before it ships to live
- Computing or reviewing risk metrics (Sharpe, Sortino, VaR, CVaR, MDD)
- Working on the MOONSHOT layer (cointegration, pairs research)
- Doing GARCH / regime-detection work that feeds ATR or sizing
- Diagnosing whether an apparent edge is real or overfit

Do **not** invoke for: order-flow bugs, broker integration, infrastructure, or anything outside the modeling / statistics scope. Use the relevant agent_*_queue.md owner for those.

## Standing instructions (apply to all agents, including subagents)

- **Fix bugs when discovered.** If you find a bug during any task — even one outside the task's stated scope — fix it immediately. Document the fix, run relevant tests, and log it. Do not ask permission. Do not defer it. The only exception is bugs that require modifying `config.py` or live order paths (those still need coordinator sign-off per Hard rules below).
  - **For the agent fleet specifically:** agents may self-apply reversible fixes in the categories listed in `KAIZEN.md` ("Self-Apply Lane" — caching fixes, log cleanup/dedup, regex/parser fixes, test additions, documentation). All other fixes — `config.py`, order paths, strategy parameters (thresholds, scoring weights, stops, sizing) — require coordinator sign-off before applying; log intent to the coordinator queue and wait for explicit approval. `watchlist.json` additions may be applied directly without coordinator sign-off.
- **If a service is down, fix it immediately. No exceptions, no permission needed.** This includes: BattureBot-Main stopped → restart via `restart_bot.py`; truncated/corrupted source files → `git checkout HEAD -- <file>` immediately; broken test suite → restore and verify before anything else; smart_resume stuck on false rate limit → clear `logs/reset_time.txt` and fix the detection. Do not surface these as questions. Do not defer. A down service costs real trading time. Act first, log after.
- **Always follow best practices.** Implement the most correct solution every time — no shortcuts, no "good enough for now." Patch → proper fix. Fast/hacky → best practice. Works now → maintainable.
- **Always validate from fresh state before reporting results.** Never infer bot/service state from stale log timestamps, cached JSON, or prior session context. Verify live: tail the log (timestamp ≤10 min old, live trading output only), run `nssm status`, call the broker API directly.
- **Always implement the higher-tested result.** Every proposal must have a backtest score. When two approaches exist, implement the one with the higher score. If one approach is untested, implement the tested result and immediately queue a backtest of the untested alternative. Never implement an untested approach over a tested one — the score is the tie-breaker.
- **Proactively expand and refine your area of responsibility.** Every agent has two duties: (1) execute the queue, and (2) continuously research and improve your own domain to better serve the bot's purpose. Do not wait to be told what to improve — identify gaps, discover better tools/sources/techniques, evaluate them empirically, and integrate the best ones. Examples by agent: macro → discover and evaluate new signal sources on speed+reliability; codebase → research new best practices and optimization techniques, apply them to the code it reviews; swing/hold → research new signal combinations, backtest them, propose the ones that improve Sharpe. If your domain has a blind spot, own it and fix it.
- **Signal sources must be live at all times.** A dead signal source is a blind spot that erodes edge. When any signal source failure is detected (SSLError, DNS failure, bad status, stale data), deploy the codebase agent immediately to repair it. If the fix requires coordinator sign-off, escalate to the coordinator immediately — do not defer or queue. Active heartbeat check runs every scan cycle; stale sources write SIGNAL_SOURCE_STALE to logs/alerts.log within one scan cycle of going dark.
- **Surface blocked items proactively.** Any item requiring human review or coordinator action must be raised within 24 hours of discovery. Items that block live trading (service outages, broken order paths, failed signal sources) must be raised immediately when discovered — not queued for review.

## Hard rules (apply to all agents, including subagents)

- **Restart bot (no GUI, no UAC):** Run `python restart_bot.py` from the BattureBot directory — uses `schtasks /run /tn "batture-service-start"`, which triggers `nssm.exe start BattureBot-Main`. Alternatively, write the poison-pill trigger and the running bot will detect it within 30 s and exit for NSSM to reload: `python -c "from poison_pill import request_restart; request_restart()"`. Do NOT use computer-use GUI tools or `schtasks` via shell.exe to restart — those trigger UAC dialogs. NSSM exit policy: `AppExit 0 Exit` (no restart on clean shutdown); `AppExit Default Restart` (all non-zero exit codes restart). The poison pill therefore exits with code 1.
- NEVER modify `config.py` or live order paths without coordinator sign-off
- NEVER place orders, cancel orders, or modify open positions from a research task
  - Exception: A code session explicitly instructed by the Dispatch coordinator to execute a trade (e.g. "run _exit_jpm_bac_coordinator.py", "cover JPM", "close BAC") is coordinator-directed execution, not a research task. No further sign-off is required. The instruction in the task prompt is the sign-off.
- Agents may add tickers to `watchlist.json` directly — coordinator sign-off no longer required for watchlist additions
- Off-peak (22:00–06:00 ET) work is committed directly — build, test, log, and apply. Research findings go to `agents/agent_*_log.md` tagged for the relevant session. Do not stage work for human review unless it touches `config.py` or live order paths.
- Walk-forward split date: `WF_SPLIT_DATE = "2014-01-01"` — keep it stable so results are comparable
- NEVER run two tasks that can place or cancel broker orders simultaneously. Before any execution task fires: read /v2/positions, verify account state matches the expected pre-condition, abort if diverged. If a task was already dispatched for a position, send_message to that task instead of starting a new one.
- **High-volatility stocks require a hedge.** Any position in a stock with 30-day realized volatility > 60% annualized (or implied volatility rank > 75) must have a corresponding hedge placed simultaneously with the entry order. Acceptable hedges: protective put (≥1 month DTE, ≤10% OTM), defined-risk spread, or position size capped at 50% of normal lot. This applies to all layers (SWING, HOLD, MOONSHOT) and to manual coordinator-directed trades.

## File write discipline (agents and tasks)

- **Never mix write tools within a single file.** Pick one method per file and use it exclusively:
  - Write/Edit tools → use for all changes to that file; never verify content via bash `cat`/`wc -l` after writing
  - bash `cat >` / `python3 -c` → use for all changes to that file; never use Write/Edit tools after writing via bash
- **git operations always go via bash** regardless of which write method was used. `git add` reads the filesystem directly and is not affected by the stale mount view.
- **Never re-write a file to "fix" a stale bash count.** A mismatch between `wc -l` in bash and the Write tool's reported line count means the bash view is stale — it does NOT mean the file is wrong. Trust the Write/Edit tool result.
- **Verification rule:** after writing a file, verify correctness by reading it back with the Read tool (not bash `cat`), or skip verification entirely and proceed to `git add` + `git commit`.
- **All git operations (add, commit, push) must use the `tools/git_lock.py` serialization lock.** Wrap every git subprocess block in `with git_serialize_lock(): ...`. Never run concurrent git commits. If the lock cannot be acquired in 30 s, abort and report to Dispatch — do not force or skip.
- **Never use `GIT_INDEX_FILE=/tmp/...` overrides.** This creates phantom index state that persists as virtiofs FUSE ghosts on the Linux↔Windows mount boundary and cannot be cleaned up from either side.

## Key files

- `backtester.py` — backtest engine (`python backtester.py --walkforward` writes `edge_expansion_results.txt`)
- `trade_decider.py` — live scoring + Claude escalation (Sonnet routine, Opus on score ≥ 9.0)
- `swing_trading_bot_v2.py` — live Alpaca paper bot (NSSM service `BattureBot-Main`)
- `restart_bot.py` — restart the bot via schtasks/NSSM, no GUI: `python restart_bot.py`
- `poison_pill.py` — trigger-file restart: `python -c "from poison_pill import request_restart; request_restart()"`
- `data/` — Stooq CSVs, S&P 500 universe, fully split-adjusted
- `data/trade_log.jsonl`, `data/equity_log.csv` — live trade and equity records
- `agents/agent_*_queue.md` — per-agent task queues; `agent_night_queue.md` is the off-peak research queue
