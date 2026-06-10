# Agent MACRO Queue

## Task M-000: Nightly research (STANDING — run every session first)

### 1. Learn from recent trades
Read trading_bot_v2.log. For any trades closed since your last run:
- Did the trade work? Why or why not?
- Was the entry/exit timing good?
- What would have improved the outcome?
Note any patterns across multiple trades.

### 2. Macro regime snapshot
- Current geopolitical tension score (run macro_sentinel.py fetch functions)
- Key catalysts tomorrow: earnings, Fed speakers, macro releases (CPI, PPI, jobs, inventory, etc.)
- Sector rotation: which sectors are leading/lagging
- VIX level and trend, overnight futures direction
- Any regime-level shifts (risk-on to risk-off or vice versa)

### 3. Next-day trade setups — full cross-asset scope
Scan for the highest-conviction setups across stocks, options, futures, and forex.
For each setup write to agent_macro_log.md:
```
SETUP: [symbol or instrument]
ASSET CLASS: [stock / option / future / forex]
DIRECTION: [long / short]
THESIS: [1-2 sentences — technical + macro confluence]
CATALYST: [what drives it tomorrow]
CONFIDENCE: [HIGH / MEDIUM]
RISK_NOTE: [any reason to be cautious]
```
Flag top 3-5 setups. Coordinator will seed confirmed HIGH confidence setups into work_queue.md.

### 4. Win rate and profit margin analysis
Look at the last 20 trades (or all available). Calculate:
- Current win rate
- Average win vs average loss (R:R)
- Which signal combinations preceded winners vs losers
Identify one concrete pattern that could improve win rate or P&L if addressed.
Write as PENDING_REVIEW proposal if actionable.

### 5. Reddit macro theme discovery (STANDING — run every session)
```python
from data_sources.reddit_macro_themes import fetch_reddit_macro_themes
result = fetch_reddit_macro_themes()
```
For each theme in `result["active_themes"]`:
- Read the theme label, top post title, and keywords_hit
- Assess whether the theme represents a structural/regime signal worth acting on
- If `watchlist_candidate=True` (signal_strength >= 8.0), evaluate the theme for watchlist additions:
  1. What tickers are the primary beneficiaries?
  2. Do they meet watchlist criteria (price > $5, avg daily vol > 500K, US-listed)?
  3. Is the thesis durable (structural/multi-month) or ephemeral (1-2 day news)?
  4. If durable + criteria met: add to watchlist.json directly (per KAIZEN.md authority) with full thesis annotation

Do NOT wait for coordinator sign-off on watchlist additions. Do NOT surface as PENDING_REVIEW unless the thesis requires config.py changes or live order paths. A watchlist addition is within scope — research the thesis, validate the names, add them.

### 6. Signal quality check
- Which macro_sentinel.py sources fired in the last 24h?
- Any sources returning errors, empty data, or stale results?
- Any signal that fired but the bot didn't act on — should it have?
Flag any source issues as PENDING_REVIEW proposals.

### 6. Edge calibration
Scope: trade_decider.py system prompt wording ONLY.
Hard limits — never propose changes to:
- MACRO_RISK_HALT, MACRO_RISK_CLOSE
- Stop loss logic or percentages
- Position sizing or max allocation

## Task X-001: Signal quality audit (one-time, run when M-000 backlog is clear)
Load last 30 days of macro_sentinel output from logs.
Correlate each signal type with 3-day and 5-day price movement.
Identify which signal sources have highest predictive correlation.
Propose weight adjustments in trade_decider.py system prompt.
Follow KAIZEN.md promotion protocol exactly.
