# BattureBot Kaizen Analysis
**Date:** 2026-05-27  
**Scope:** All 11 source files — swing_trading_bot_v2.py, backtester.py, macro_sentinel.py, trade_decider.py, hold_classifier.py, execution_score.py, contrarian_monitor.py, daily_review.py, notifier.py, config.py, watchlist.json

---

## 1. Model Gaps

The core trading logic in the live bot and the backtester are two entirely different strategies. The live bot's SWING layer looks for EMA crossovers, MACD trend confirmation, and ADX-gated trending regimes. The backtester's SWING logic uses a Bollinger Band squeeze entry with mean-reversion exits. These are not variations on a theme — they are opposite market philosophies (momentum vs. mean reversion) with incompatible entry and exit conditions. The $1K-to-$5M headline result from the backtester says nothing about how the live bot will behave, because it has never been backtested. Every time someone cites that number as evidence the system works, they are describing a strategy that no longer runs.

The MOONSHOT layer compounds this problem. In backtester.py (around lines 569–576), a MOON_WIN unconditionally returns `2.0 * prem` and a MOON_LOSS returns `-prem`, as fixed constants regardless of the underlying move, time to expiration, or implied volatility. Real options don't pay out that way. The `MOON_LEVERAGE = 25.0` multiplier appears in a fallback branch, meaning the primary P&L engine runs on synthetic fixed outcomes. When the backtester reports strong returns from MOONSHOT, it is measuring a lottery ticket with predetermined payoffs, not an options strategy.

The HOLD layer has an allocation math problem. `HOLD_ALLOC = 0.30` with `HOLD_MAX = 3` allows the bot to deploy 30% of equity into each of three HOLD positions simultaneously. That is 90% of equity in long-term holds. The SWING, WHEEL, MOONSHOT, FOREX, and FUTURES layers compete for the remaining 10%. The system is designed as a multi-strategy ensemble but is structurally capable of being a concentrated long-only equity fund with a vestigial options overlay. No portfolio construction logic prevents this from happening.

The fixed exit targets of 6% (take-profit) and stop at 1.5× ATR assume mean volatility. A VIX-20 market and a VIX-45 market both get the same 6% target and the same stop multiplier. The bot has an ADX-based regime detector that distinguishes TRENDING from RANGING, but no equivalent detector that adjusts profit targets for volatility expansion. In high-volatility regimes, 6% is noise; in low-volatility regimes, it is generous. The targets should be regime-aware.

The scale-in logic in `monitor_positions()` (around lines 1551–1554 of swing_trading_bot_v2.py) updates `pos.position_size += pos.half_shares` in memory but contains no `self.broker.place_order()` call for the second lot. The position is tracked as double its actual size in the bot's memory, but the broker account has not received a second fill. Every subsequent P&L calculation, stop calculation, and risk calculation based on `pos.position_size` is wrong for scaled-in positions.

Correlation between simultaneous positions is never tracked. The watchlist holds 10 of 27 symbols in tech and semiconductors (AAPL, MSFT, NVDA, GOOGL, AMZN, META, AMD, AVGO, SMH, MU). The bot can legally open concurrent SWING positions in NVDA, SMH, and AMD — three instruments that move almost identically — while treating each as an independent position for sizing purposes. The risk math assumes independence that does not exist.

---

## 2. Signal Quality

The macro signal pipeline in macro_sentinel.py is a mixed bag, and the bad parts are treated with the same weight as the good parts.

GDELT is the worst offender. The free API has aggressive rate limiting, a 4-hour cache TTL, and a global cooldown that fires on any 429 response regardless of which endpoint triggered it. More fundamentally, the score calculation (`volume × 5 + tone × 5`) rewards stories that generate high article volume. A scandal covered by 200 outlets gets the same GDELT score as a genuine military escalation covered by 200 outlets. Routine quarterly earnings commentary can spike GDELT tone scores. Passing these numbers into a geopolitical risk aggregator as equivalent to ACLED conflict events is category confusion.

The NASA FIRMS wildfire integration is similarly crude. The inference chain is: "fire cluster in a politically sensitive region → possible conflict or infrastructure destruction." Wildfire seasons in California, Australia, and the Amazon basin will trigger this pattern every summer with no corresponding equity market impact. The signal has no validation mechanism to check whether prior fire detections produced any market-relevant events.

Reddit sentiment collection in macro_sentinel.py uses unauthenticated public `.json` endpoints. Reddit has previously restricted and broken unauthenticated API access without warning, and currently has rate limits for unauthenticated requests that are significantly lower than the authenticated API. The engagement scoring formula (`score + comments × 3`) privileges viral posts. A meme post with 10,000 upvotes and 300 comments scores far higher than a substantive analysis with 200 upvotes and 20 comments. That is not sentiment analysis; it is virality tracking.

The ADS-B military aircraft detection uses callsign prefix matching against a short list of military prefixes (e.g., "RCH", "JAKE", "EVAC"). This will false-positive on civilian aircraft with callsigns that share prefixes and will entirely miss military aircraft flying under non-standard or foreign callsigns. The endpoint (`adsb.lol/v2/mil`) requires no API key and has no SLA — it is a hobbyist feed. Treating it as a reliable early-warning signal for military activity is a significant overreach.

The GPS jamming detection collects AIS data for 12 seconds via WebSocket. Maritime AIS data changes on roughly a 3-minute reporting interval for vessels underway. Twelve seconds of WebSocket data captures almost nothing; this is effectively a point-in-time snapshot that will frequently return no vessels at all, not because there are no vessels, but because the polling window is far too short.

The EDGAR insider cluster detection in macro_sentinel.py groups filings by `period_of_report` date and counts unique dates to approximate cluster selling. This is not counting unique insiders — many insiders at the same company routinely file for the same reporting period. A single planned selling window at a company will produce multiple filings all sharing the same `period_of_report`, inflating the "cluster" count without indicating anything materially different from a single insider transaction.

The options flow fetcher uses yfinance's `stock.options` data. yfinance options data is delayed, incomplete, and pulled from a single expiration date (the nearest available). Institutional unusual activity systematically concentrates in LEAPS and mid-dated contracts (3–6 months out), which this implementation ignores entirely. Using nearest-expiration options volume to infer institutional positioning is measuring the wrong thing.

The EIA and FRED integrations are the only genuinely reliable components in the signal pipeline. They connect to stable government APIs with consistent schemas, configured keys, and predictable data formats. Everything else carries meaningful reliability risk.

---

## 3. Risk Architecture

The single most dangerous architectural flaw is that trailing stops exist only in memory. In `monitor_positions()`, the trailing stop logic correctly tightens `pos.stop_loss` in three tiers as the position gains (20%→15%→10%). But after updating `pos.stop_loss`, the code never cancels the original GTC stop-loss order at the broker and submits a replacement at the new level. The stop-loss that was submitted as a bracket order at entry remains sitting at the original entry-minus-1.5×ATR price indefinitely. If a position rallies 15% and then reverses, the "trailing stop" the bot believes it has enforced will not trigger in the market. The position must fall all the way back to the original entry stop before the broker executes anything. The trailing stop feature is entirely inoperative in live trading.

The daily circuit breaker has a restart vulnerability. `daily_start_equity` is captured at the first scan of each trading day (line 977 of swing_trading_bot_v2.py). If the bot crashes and restarts mid-day — which is plausible given the operational fragility described below — the new baseline is set to the current (already-reduced) equity. A bot that was down 4% when it restarted can now absorb another 5% loss before halting, for a total realized loss of nearly 9% in a single day with no circuit breaker ever firing.

The options hedge implementation in `_place_hedge()` calls `self.broker._api.submit_order()` directly, bypassing the broker abstraction layer. If BROKER_MODE is changed from PAPER (Alpaca) to LIVE (Schwab), this call will fail with an AttributeError because SchwabBroker exposes a different interface than AlpacaBroker. The hedge silently breaks on live deployment and there is no test to catch it.

The HOLD allocation can crowd out the entire portfolio, as described in Model Gaps. There is no cross-layer position limit. The system has no mechanism to prevent simultaneous full allocation from HOLD (90%), SWING, and any other layer from exceeding 100% of equity. Position sizing math per layer does not check total deployed capital across layers.

The scale-in second lot (no broker order) means the bot tracks a phantom position. If the bot restarts, the phantom half-lot is gone because it is only in memory — the bot will then believe the position was entered at a smaller size than the broker actually shows, creating a P&L discrepancy that will grow with each restart.

---

## 4. Backtester Integrity

The headline result — $1,000 growing to $5,000,000 — is produced by a backtester that simulates a different strategy from the one that runs live. This is the fundamental issue, and everything else is secondary to it.

The backtester's SWING logic uses Bollinger Band squeezes and mean-reversion entries. The live bot's SWING logic uses EMA alignment, MACD confirmation, ADX trend regime filtering, and RSI momentum gates. These two strategies do not share an entry signal, an exit signal, or a market regime bias. The "walk-forward validation" — an 1993–2013 training split and 2014–2026 test split — therefore validates only the backtester's BB-reversion system, not the live bot. The walk-forward result cannot be used to argue that the live bot has positive expectancy.

The commission model is `COMMISSION = 1.00` per trade with no slippage. For a position that enters and exits, that is $2 round-trip. Schwab charges zero commissions on equities, but the actual cost of a trade is the bid-ask spread and market impact. For liquid large-caps this is modest, but for any position exceeding a few hundred shares, market impact is real. More importantly, option hedges have bid-ask spreads of 5–30 cents per contract multiplied by 100 shares, and the backtester does not model options spread costs at all. The $2 flat commission makes the system look more profitable than it is.

Fills occur at close price. A system that generates entry signals after scanning daily bars and executes at that day's closing price is using information from the trading day in which it executes. In a real market, closing prices are not known until the close. This introduces look-ahead bias: the backtester can "buy" at the close that confirms the signal, whereas a live bot would need to buy the next morning's open, typically at a higher price for a breakout signal.

The CSV-based data universe has an undocumented provenance. yfinance downloads with `auto_adjust=True` (the default) retrospectively restate all historical prices for splits and dividends. This means that an early price for NVDA in 1995 has been adjusted through dozens of subsequent splits and is not the price anyone could have traded at in 1995. The adjusted close prices used for signal generation in the backtester are not tradeable historical prices; they are accounting artifacts. A strategy that backtests with adjusted prices but live-trades with real prices will behave differently at every split and dividend event.

The dividend capture and forex strategy layers in the backtester are explicitly stubs — `scan_dividend_captures()` and `scan_forex_signals()` both log "no data, skipping" and return empty lists. The returns attributed to "all layers combined" in the backtester therefore come entirely from SWING, HOLD, and MOONSHOT. Reporting a multi-layer system backtest while two layers are disabled misrepresents the complexity of what was actually tested.

The five "validated improvements" noted in backtester comments were developed after seeing the full historical dataset, including the post-2014 test period. Parameters tuned on a dataset are not validated by re-measuring on that same dataset. True out-of-sample validation requires that parameter choices were locked before any data from the test period was ever examined. That condition cannot be verified and, given the iterative development history, almost certainly was not met.

---

## 5. Self-Improvement Loop

The self-improvement loop described in daily_review.py is not a loop. It is a one-way pipe. `run_daily_review()` sends the trade log to Claude, Claude writes recommendations to `data/daily_review_YYYY-MM-DD.txt`, and the file is created. There is no mechanism to read that file back, parse the recommendations, or update any parameter in the bot. The "self-improvement" requires a human to read the text file, interpret the recommendation, and manually edit Python source code. This is not automation; it is report generation.

The path for the trade log is wrong. The docstring at line 9 of daily_review.py specifies `C:\Users\kewjr\data\trade_log.jsonl`. The actual path is computed at line 41 as `os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "trade_log.jsonl")`, which resolves to `C:\Users\kewjr\BattureBot\data\trade_log.jsonl`. If the bot previously wrote trade records to the hardcoded path from the docstring, daily_review.py will analyze an empty or nonexistent file and generate recommendations based on no data. If the review has ever been run, it may have been running on a phantom log.

The review function sends the entire trade log to Claude on every run. After six months of daily trading, the log could contain thousands of entries. Context window costs for claude-opus-4-6 at approximately $15/MTok input will grow linearly with log size. The function also does no temporal windowing — Claude sees every trade ever made, not just the recent ones most relevant to current market conditions and strategy tuning. A rolling 30-day window would give better signal at lower cost.

The recommendation categories that Claude is prompted to produce include "specific parameter adjustments." Claude is being asked to recommend numeric changes to `MIN_CONFLUENCE_SCORE`, `STOP_LOSS_ATR_MULT`, and similar constants. Without seeing the actual parameter values, the current market regime, or the source code structure, these recommendations will be generic at best. They cannot be applied automatically because they reference named constants that may or may not exist in their suggested form.

---

## 6. Operational Fragility

The bot has a crash-on-startup bug. In swing_trading_bot_v2.py, there are two `if __name__ == "__main__":` blocks. The first (around line 1843) instantiates the bot and calls its startup methods. The second (around line 1915) calls `main()`, which does not exist anywhere in the file. The second block will raise a NameError immediately on startup. Whether the first block's bot actually starts depends on execution order, but in standard Python execution the second block would execute after the first and crash the process before the event loop completes. The bot as shipped does not start cleanly.

The Schwab OAuth token lifecycle is not managed in the visible code. OAuth access tokens typically expire after 30 minutes to a few hours. The Schwab API will begin returning 401 errors when the token expires, and there is no retry-with-refresh logic visible in the broker implementation. A bot that begins the trading day at 9:30 AM with a valid token may be trading without a valid token by 11:00 AM with no notification.

The bot's scheduling is handled by the Python `schedule` library running inside a blocking `while True` loop. This means the bot is a single long-running process. If the process dies — due to an exception, a Windows update, or a network error that is not caught — it stops trading with no automatic restart. Windows Task Scheduler, which would handle restarts and run-on-boot, is not configured. The bot relies entirely on staying alive indefinitely.

Slack and Gmail alert credentials are empty strings in config.py. Every call to `send_alert()` for a CRITICAL event will silently succeed (the function catches exceptions internally) but deliver no notification outside the local log file. The first time a MACRO HALT is triggered or a position blows through its stop, no human will know until they manually read a log file. The alert infrastructure is present but inoperative.

Every CRITICAL alert creates a new `GmailNotifier()` instance and opens a new SMTP connection. In the worst case — a macro halt that generates rapid repeated alerts across the 5-minute scan cycle — this creates many sequential SMTP connection attempts to smtp.gmail.com port 587. Each attempt will fail silently (credentials empty) but still consume the connection timeout. This has no practical impact until Gmail credentials are filled in, at which point it could trigger Gmail's rate limiting or account lockout for too-frequent authentication attempts.

The `execution_score.py` and `contrarian_monitor.py` modules both auto-execute on import. contrarian_monitor.py's `load()` at line 781 triggers `_auto_populate()`, which calls yfinance to fetch prices for every ticker being monitored. This means that importing `contrarian_monitor` anywhere — including in tests or tooling — makes live network requests. Import-time side effects of this magnitude are operationally dangerous: they introduce latency, they fail silently when the network is unavailable, and they make it impossible to use the module in environments where network access is restricted.

---

## 7. Engineering Approach

There are no tests anywhere in the codebase. Not unit tests, not integration tests, not smoke tests. The scale-in bug (phantom position size), the trailing stop bug (stops not updated at broker), and the nonexistent `main()` function are all detectable with trivial tests that could have been written in an afternoon. The absence of any test infrastructure means every change to the codebase is validated only by running the entire live bot — a method that exposes real capital to untested code.

hold_classifier.py's validation section tests exactly five hand-picked historical examples: NVDA 1999, MNST 2002, AMZN 1997, NFLX 2003, and TSLA 2019. These are some of the most famous multi-decade compounders in market history. There are no failure cases. There are no near-misses (stocks that looked like compounders but weren't). Testing a long-only classifier only on confirmed winners tells you nothing about its false-positive rate, which for a "hold for years" classifier is the number that matters most. A classifier that passes NVDA 1999 and TSLA 2019 is not validated; it is cherry-picked.

`structural_filter()` in trade_decider.py is defined (lines 288–301) but never imported or called anywhere in swing_trading_bot_v2.py or any other file. The macro confluence gating it implements — rejecting candidates with technical scores below 7.5 — is therefore not applied to any trade. This is a safety mechanism written and then forgotten.

All secrets are stored in a single flat Python file with no access controls. config.py contains credentials for Schwab (a live brokerage with real money), Anthropic (a paid API with billing), ACLED (email and password in plaintext), and Alpaca (paper trading). The `# CREDENTIAL FILE — DO NOT OVERWRITE OR REGENERATE` comment acknowledges the sensitivity but provides no protection. There is no `.gitignore` verified in this analysis, no environment variable indirection, and no secrets management (e.g., Windows Credential Manager, AWS Secrets Manager, or even a `.env` file with `python-dotenv`). If this repository is ever accidentally pushed to a public or shared location, all credentials are immediately compromised.

The `EXPECTED_ACCOUNT_SUFFIX` live-trading safety check is disabled by an empty string. The comment says "last 4 digits of live Schwab account number; '' skips check." This means the safety check that prevents the bot from accidentally connecting to the wrong Schwab account is currently off. When `TRADING_MODE` is changed to `"LIVE"`, there is no safeguard.

The `watchlist.json` has `"must_be_optionable": false` in its criteria, but the WHEEL, MOONSHOT, and hedge layers all require options availability. SPY, QQQ, and IWM are highly optionable ETFs but are explicitly inappropriate for the HOLD classifier (which looks for early-stage compounders) and the MOONSHOT layer (which is sized for concentrated bets). No filtering logic prevents the bot from attempting to run a MOONSHOT options strategy on an index ETF.

The 37% concentration of watchlist symbols in tech and semiconductors (AAPL, MSFT, NVDA, GOOGL, AMZN, META, AMD, AVGO, SMH, MU out of 27 symbols) reflects portfolio construction by asset familiarity rather than risk diversification. Seven of those ten symbols have correlations above 0.7 with each other in most market regimes. The bot can legally open positions in all of them simultaneously with no cross-symbol exposure check.

---

## 8. Highest-Leverage Next Actions

**Fix the trailing stop update bug first.** This is a live capital risk issue on every open position. After updating `pos.stop_loss` in `monitor_positions()`, the code must cancel the existing GTC stop-loss order at the broker and submit a replacement at the new level. Without this fix, the trailing stop feature provides no protection. The fix requires two broker API calls per trailing update: a cancel on the old order ID (which needs to be stored on the position object) and a new limit/stop submission. Until this is done, all open positions are exposed to the full gap from entry to the original stop, not the tighter trailing level.

**Fix the phantom scale-in position size.** At the point where `pos.position_size += pos.half_shares` is executed, add `self.broker.place_order(...)` for the second lot. Alternatively, remove the scale-in logic entirely until it can be correctly implemented with a real order. A bot that believes it owns twice as many shares as it does will misjudge its P&L, its stop size in dollars, and its portfolio exposure on every subsequent calculation.

**Backtest the actual live strategy.** The BB-reversion backtester is misleading. Rewrite or parameterize the backtester's SWING entry logic to match the live bot: EMA alignment, MACD histogram confirmation, ADX > 25 regime filter, RSI 50–75 range, volume expansion. Only after the backtester and the live bot share the same signal logic does the backtester's result mean anything about the live bot's expected performance.

**Fix the crash-on-startup bug.** Remove or rename the duplicate `if __name__ == "__main__":` block that calls the nonexistent `main()` function. Wrap startup in a proper `def main():` function and call it from a single entry-point block. Write a smoke test that imports the module and verifies the entry point resolves.

**Activate `structural_filter()`.** Import `structural_filter` from `trade_decider` into `swing_trading_bot_v2.py` and call it on every macro candidate before passing it to the execution queue. The function already exists and encodes the right logic (reject candidates below 7.5 technical score). It is simply not being used.

**Window the daily review to recent trades.** In `daily_review.py`, limit the trade log sent to Claude to the last 30 trading days. This reduces API cost, improves signal-to-noise in Claude's analysis, and caps context window growth. Separately, build even a minimal mechanism to read the recommendations back: at minimum, have the review output a structured JSON with specific parameter names and proposed values that a human can review and apply with one command rather than reconstructing from a prose text file.

**Replace the GDELT volume/tone score with something more discriminating.** GDELT raw article volume rewards media saturation, not geopolitical severity. At minimum, weight GDELT signals by the novelty of the event (first occurrence of a conflict cluster versus ongoing coverage) and cap the maximum contribution of any single GDELT signal to the aggregate risk score. Longer term, consider replacing it with a curated source (ACLED is already in the stack and is more reliable) and treating GDELT as a corroboration signal rather than a primary input.

**Enforce cross-layer portfolio limits.** Add a `deployed_equity_pct()` method that sums all open positions across all layers and prevent any new entry if total deployment would exceed a hard ceiling (e.g., 80% of equity). This addresses the HOLD crowding problem and the sector concentration problem simultaneously, without requiring per-layer allocation redesign.

**Secrets hygiene.** Move all credentials out of config.py and into environment variables or a secrets manager. The minimum viable change is `os.environ.get("SCHWAB_CLIENT_ID")` with a required-check at startup that raises a clear error if any required secret is missing. This does not fix the underlying risk of credentials in the codebase history, but it stops new secrets from being hardcoded going forward. Enable `EXPECTED_ACCOUNT_SUFFIX` before any live trading is attempted.

---

*Report generated from full source analysis of all 11 BattureBot files. No credential values were displayed or logged in the preparation of this report.*
