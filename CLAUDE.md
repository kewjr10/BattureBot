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

## Hard rules (apply to all agents, including subagents)

- NEVER modify `config.py` or live order paths without coordinator sign-off
- NEVER place orders, cancel orders, or modify open positions from a research task
  - Exception: A code session explicitly instructed by the Dispatch coordinator to execute a trade (e.g. "run _exit_jpm_bac_coordinator.py", "cover JPM", "close BAC") is coordinator-directed execution, not a research task. No further sign-off is required. The instruction in the task prompt is the sign-off.
- NEVER add tickers to `watchlist.json` directly — propose to coordinator
- All off-peak (22:00–06:00 ET) research output is `PENDING_REVIEW` in `agents/agent_*_log.md`
- Walk-forward split date: `WF_SPLIT_DATE = "2014-01-01"` — keep it stable so results are comparable
- NEVER run two tasks that can place or cancel broker orders simultaneously. Before any execution task fires: read /v2/positions, verify account state matches the expected pre-condition, abort if diverged. If a task was already dispatched for a position, send_message to that task instead of starting a new one.

## Key files

- `backtester.py` — backtest engine (`python backtester.py --walkforward` writes `edge_expansion_results.txt`)
- `trade_decider.py` — live scoring + Claude escalation (Sonnet routine, Opus on score ≥ 9.0)
- `swing_trading_bot_v2.py` — live Alpaca paper bot
- `data/` — Stooq CSVs, S&P 500 universe, fully split-adjusted
- `data/trade_log.jsonl`, `data/equity_log.csv` — live trade and equity records
- `agents/agent_*_queue.md` — per-agent task queues; `agent_night_queue.md` is the off-peak research queue
