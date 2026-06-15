# BattureBot Morning Conviction Plan -- 2026-06-16

> **DRY-RUN.** No orders were placed, cancelled, or modified.
> Based on **2026-06-16 session**, computed off **close data**, NOT live pre-market quotes.
> Generated 2026-06-15T16:12 off close data; plan is for the 2026-06-16 session.

## Account state
- Alpaca paper equity: $91,689.70
- OANDA practice NAV: $99,994.92
- Risk discipline: gross target $500/trade, capped at <= 2% equity risk at stop AND <= 20% notional/concentration (MIN of all).
- Framework: INTRADAY is primary (held intraday, flattened 15:30 ET via trailing stop ~0.35xATR, sized to $500 at 0.35xATR); SWING (>3% stop cushion + confluence >= 7.8) held multi-day toward a 12% TP. Expected intraday move = 0.35xATR (conservative), NOT full ATR/12% TP.

## Geo backdrop
- Hormuz: CLOSED (open=False), UKMTO advisory active=True, AIS gaps=17

## Picks

### 1. F -- **SWING** BUY (EQUITY)
- Classification: **SWING**  (stop cushion 6.3%, confluence 9.00)
- Thesis: SWING BUY on F: EMA20>50>200 trend + rising MACD with confluence 9.00 and a 6.3% stop cushion -- held multi-day toward a 12% target (~1.77/sh).
- Direction: BUY
- Entry: 14.79  (live Alpaca last trade)
- Daily ATR(14): 0.62  -- daily ATR(14) PROXY (no intraday equity bars exist)
- Position size: 281 shares
- Stop: 13.8546 (ATR-based)   Target: 16.5648 (entry x 1.12, 12% TP)
- Primary exit: 12% take-profit (multi-day hold); ATR-based stop.
- Expected gross P&L at 12% target: $499  |  at 0.5xATR intraday move: $88
- Risk at stop: $263  (0.29% of equity)
- Notional: $4,156  (4.5% of equity)
- **$500 NOT reachable within caps -- capped to 281 shares (gross $499, notional 4.5% equity) due to rounding**
- Note: prices scaled x0.9906 (Stooq close 14.93 -> live 14.79)
- Note: HEDGE REQUIRED -- 30d realized vol > 60% annualized (ATR proxy); project hard rule mandates a protective put / defined-risk hedge or a 50%-capped lot placed alongside this SWING entry

### 2. XAG_USD -- **INTRADAY** SELL (FOREX)
- Classification: **INTRADAY**  (stop cushion 7.5%)
- Thesis: INTRADAY SELL on XAG_USD: daily + 4H aligned EMA trend; single-session capture ~0.35xATR (1.22494), flattened by 15:30 ET via trailing stop. daily ATR(14) PROXY (no intraday FX bars used) (geo risk-on backdrop: Hormuz closed / UKMTO advisory active).
- Direction: SELL
- Entry: 69.971  (live OANDA mid)
- Daily ATR(14): 3.49984  -- daily ATR(14) PROXY (no intraday FX bars used)
- Position size: 100 units (1.00 lot)
- Expected intraday move (0.35xATR, conservative): 1.22494  |  favorable (0.5xATR): 1.74992
- Primary exit: **TRAILING STOP** ~1.22494 (0.35xATR); hard time-exit **15:30 ET** -- NO 12% take-profit (capital not held overnight).
- Expected gross P&L: $122 at 0.35xATR  |  $175 at 0.5xATR (favorable)
- Risk at stop: $122  (0.12% of equity)
- Notional: $6,997  (7.0% of equity)
- Size capped by: 1-lot cap
- **$500 NOT reachable within caps -- capped to 100 units (gross $122, notional 7.0% equity) due to 1-lot cap**
- Note: geo risk-on conflicts with metals short

## Current positions & stops

| Symbol | Qty | Side | Entry | Current | Unreal P&L | Stop | Take-profit |
|---|---|---|---|---|---|---|---|
| BAC | 165 | long | 55.72 | 55.93 | $35 | OCO (held) | 62.41, 57.8 |
| GS | 8 | long | 1081.50 | 1078.48 | $-24 | OCO (held) | 1182.28 |
| JPM | 29 | long | 318.99 | 320.04 | $30 | OCO (held) | 357.27, 333.01 |
| LLY | 8 | long | 1166.84 | 1129.71 | $-297 | OCO (held) | 1315.86 |
| SBUX | 90 | long | 102.18 | 101.46 | $-65 | OCO (held) | 114.44, 107.6 |
| SSO | 70 | long | 66.29 | 68.77 | $174 | OCO (held) | 74.24, 73.43 |

> Note: "OCO (held)" = position carries an OCO/bracket whose stop leg is held server-side and not surfaced by the open-orders feed; the protective stop still exists.
- All open positions are protected by a stop or OCO/bracket order.

## OANDA plan

- USD_JPY position: -50 units (short), avg entry 160.502, unrealized P&L $0.05
- Recommended next-session direction (USD_JPY): **LONG (reduced conviction)** -- daily EMA20>50 uptrend, but geo risk-off favors JPY safe-haven -- size down / wait for pullback.
- PLAN ONLY: no OANDA order is placed by this tool.

## Risk snapshot

- Account equity: $91,689.70
- Total LONG exposure: $50,111 (54.7% of equity)
- Largest single position: JPM $9,272 (10.1% of equity)

Sector concentration (by |market value|):
- Financials: $27,128 (29.6%)
- Consumer Disc: $9,131 (10.0%)
- Health Care: $9,038 (9.9%)
- Leveraged ETF: $4,814 (5.3%)

---
_PLAN ONLY. This tool does not trade. Verify live quotes before any manual execution._