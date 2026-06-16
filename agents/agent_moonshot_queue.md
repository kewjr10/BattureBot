# Agent MOONSHOT Queue

## Task M-001: Baseline metrics snapshot  [COMPLETED 2026-05-28 — REJECTED]
Run backtester.py and record MOONSHOT layer baseline metrics.
Test: MOON_SCORE_MIN at 8.0 vs 8.5 (current) vs 9.0.
RESULT: All variants rejected. 8.0 — Sharpe/CAGR/DD all fail. 9.0 — Sharpe and DD fail (CAGR +25%).
BLOCKED_ON: C-006 (report writer crash), C-007 (4x signal inflation). Re-test when both resolved.

## Task M-002: Re-test MOON_SCORE_MIN=9.0  [CLOSED 2026-05-30 — REJECTED]
Completed in session 10 (2026-05-30 post-market). MOON_SCORE_MIN=9.0 REJECTED.
  Sharpe=0.1988 (required ≥0.2108) — FAIL
  CAGR=1195.77% (required ≥937.16%) — PASS
  DD=55.84% (required ≤28.7%) — FAIL
C-007-artifact hypothesis DISPROVEN: DD=55.84% identical in clean and C-007 environments.
Structural cause: fewer moonshot fills → SWING/HOLD run without 20%-alloc cap governor.
Full sweep complete: 8.0 REJECTED, 8.5 BASELINE (optimum), 9.0 REJECTED (twice).
MOON_SCORE_MIN=8.5 confirmed structural optimum. No further testing warranted.
Coordinator 7th pass (2026-05-30 23:30) confirmed CLOSED.

## Task M-003: Paper trading review — target_delta / DTE range / IV rank threshold  [PENDING]
target_delta=0.40, min_dte=30/max_dte=60, IV_rank_threshold=50% in moonshot_layer.py
cannot be validated via backtester (not modeled — backtester uses 25x synthetic leverage).
When at least 10 live paper trades have been logged via Alpaca paper account, review
win rate and avg P&L by contract type to assess whether adjusting these parameters
improves outcomes. Collect data from moonshot_positions.json and Alpaca paper trade history.
VERIFIED BLOCKED: 2026-05-29 (session 9, after-hours) — moonshot_positions.json does not
  exist, 0 paper trades. ANTHROPIC_API_KEY not set → trade_decider simulation mode.
RE-VERIFIED BLOCKED: 2026-06-12 (agent_hold cross-check per coordinator direction) —
  moonshot_positions.json exists but is empty ([]). ANTHROPIC_API_KEY still not set.
  Bot remains in simulation mode; 0 live moonshot paper trades logged as of 2026-06-12.
RE-VERIFIED BLOCKED: 2026-06-13 (session 29) — moonshot_positions.json still empty (0 entries);
  trade_log.jsonl 168 entries / 0 MOONSHOT; ANTHROPIC_API_KEY still not set.
  +7 new SWING/HOLD entries since 2026-06-11 confirm bot IS running — moonshot-only blocker is API key.
  Unblock requires: set ANTHROPIC_API_KEY in environment AND wait for ≥10 live fills.
RE-VERIFIED BLOCKED: 2026-06-14 (daily post-market) — moonshot_positions.json 0 entries;
  trade_log.jsonl 168 entries / 0 MOONSHOT; ANTHROPIC_API_KEY still not set.
  paper equity $92,416.37 (SWING/HOLD drawdown, no moonshot exposure).
  Unblock requires: set ANTHROPIC_API_KEY in environment AND wait for >=10 live fills.
RE-VERIFIED BLOCKED: 2026-06-15 (daily post-market) — moonshot_positions.json 0 entries;
  trade_log.jsonl 171 entries (+3 SWING/HOLD since 2026-06-14) / 0 MOONSHOT; ANTHROPIC_API_KEY still not set.
  paper equity $91,672.68 (SWING/HOLD only, no moonshot exposure).
  Unblock requires: set ANTHROPIC_API_KEY in environment AND wait for >=10 live fills.

## Task M-004: Crypto Hormuz-settlement CATALYST momentum play (catalyst-gated candidate)  [PENDING / COORDINATOR SIGN-OFF]
Added 2026-06-15 (geo interrupt). Premarket brief 2026-06-16 -> GEO UPDATE -> settlement-rail section.

FRAMING: NOT a thesis long. Crypto = no fundamental value; this is a narrative/momentum trade on
the dumb-money flow into a catalyst, with a tight exit. Politically enabled (no top-down block:
Trump crypto interests + pro-crypto platform + donor base wanting dollar-hegemony erosion), so a
crypto Hormuz-fee-settlement signal would draw flow with no establishment fade.

DO NOT add these tickers to watchlist.json. The MOONSHOT layer auto-buys a 30-60 DTE call on the
top-scoring watchlist name; a routine add risks an unintended call-buy on bot restart, and the
IV<50% gate blocks exactly when a catalyst spikes IV. This needs a NEW catalyst-triggered entry
path (news detector -> short-duration momentum entry -> tight exit) = order-path change = coordinator
sign-off. MOONSHOT has no news-catalyst hook today.

ENTRY TRIGGERS (need >=1, PRIMARY-SOURCE confirmed; a single unverified social post is NOT a trigger):
  (a) Iran / Persian Gulf Strait Authority names crypto/stablecoin/USDT/BTC for fee settlement
  (b) Trump / White House endorses crypto for the mechanism
  (c) Iran or China announces crypto settlement for Gulf energy
  (d) Tether / a major exchange announces a Gulf-energy settlement role

INSTRUMENTS (momentum beta): MSTR / COIN (cleanest flow beta), MARA / RIOT (miner torque),
  BTC/USD (Alpaca-native direct), IBIT (lower-vol). On a catalyst IV spike prefer spot/equity or
  defined-risk over a naked long call.

EXIT (tight, mandatory): time-stop 1-3 sessions; trailing stop ~8-10% / ~1x ATR; take profit into
  the spike; IMMEDIATE exit if the catalyst is denied/walked back; NO conviction add, NO hold past
  the narrative window. Miners RV >60% -> hedge or 50%-cap lot per hard rule.

NEXT STEP: coordinator decision on whether to wire a catalyst-triggered momentum entry path; if
  approved, queue a backtest/score pass on MSTR + COIN + IBIT (momentum, short-hold) before any
  watchlist addition.

### M-004 UPDATE (2026-06-15, coordinator direction): SHORT framework + tail scenario
CORRECTION: the play is to SHORT the catalyst pump, not momentum-long. "short HOLDS, not short
directional" = short HOLDING PERIODS (minutes-hours, NEVER overnight); enter on catalyst, exit to
fiat immediately; size on volatility + exit liquidity (not thesis); the only objective is fiat
conversion; never hold crypto as a standing position. 24/7 crypto = entry-timing edge only.

BEST VEHICLE (short the pump): BITI (inverse-BTC ETF, buy-to-short -- no borrow/locate, defined
risk, no single-name squeeze) = cleanest; COIN (borrowable single-name fade); MSTR (max torque but
max squeeze/borrow risk). NOTE: Alpaca cannot short BTC spot, so the tradeable shorts are RTH-only.

CANONICAL RULE now documented in moonshot_layer.py -> CRYPTO_TRADING_RULE (policy doc, not wired).

TAIL SCENARIO (changes the rule): if oil settles Hormuz fees in crypto CONSISTENTLY/RECURRINGLY,
that is the first commodity-backed non-state currency with genuine recurring demand (Hormuz ~20% of
global oil) -> "a currency, not a Ponzi" -> REVISIT the no-holds/short-only framework (structural
long may become valid). Until then: Ponzi, short-hold vol plays only.

### M-004 UPDATE 2 (2026-06-15): BTC-only catalyst watch + spike monitor built
NARROWED: BTC ONLY. USDT is pegged -> no play. Watch for a BTC spike on any Hormuz
crypto-settlement headline or Trump/Iran fee-framework announcement. Don't chase --
WAIT for the spike, enter on momentum, out fast, EXIT TO FIAT SAME SESSION. BTC is
~-37.5% YTD (bear trend), so the SPIKE is the trade, not a directional hold.

MONITOR BUILT: btc_catalyst_monitor.py (standalone, MONITOR ONLY -- never trades).
Polls Coinbase BTC/USD spot, detects a >=5%/1h move (env-tunable BTC_SPIKE_PCT /
BTC_SPIKE_WINDOW), writes BTC_SPIKE to logs/alerts.log + logs/btc_catalyst.log.
Run: `python btc_catalyst_monitor.py --once` (schtasks) or bare for the daemon.
6 unit tests on the pure compute_spike core, all green. Live smoke: BTC ~$66,347.
Scheduling the task needs admin -> human_action_required (new item).

DIRECTION FLAG FOR COORDINATOR: two expressions exist and the instructions evolved --
(1) SHORT the dumb-money pump via equities/inverse ETF (BITI/COIN/MSTR), vs
(2) BTC-spot LONG momentum scalp into the spike, exit to fiat same session (the
latest "BTC only / exit to fiat" reading; note Alpaca cannot short BTC spot, so a
BTC-only expression is necessarily a long scalp). The monitor is direction-agnostic
(flags up OR down spikes). Coordinator to confirm long-scalp vs short-fade before
any wiring. Nothing is wired; both remain coordinator-gated.
