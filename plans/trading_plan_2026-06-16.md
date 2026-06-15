# BattureBot Morning Conviction Plan -- 2026-06-16

> **DRY-RUN.** No orders were placed, cancelled, or modified.
> Based on **2026-06-16 session**, computed off **close data**, NOT live pre-market quotes.
> Generated 2026-06-15T15:32 off close data; plan is for the 2026-06-16 session.

## Account state
- Alpaca paper equity: $91,655.00
- OANDA practice NAV: $99,994.93
- Risk discipline: gross target $500/trade, capped at <= 2% equity risk at stop and a normal lot.

## Geo backdrop
- Hormuz: CLOSED (open=False), UKMTO advisory active=True, AIS gaps=15

## Picks

### 1. F (EQUITY) -- BUY
- Thesis: SWING BUY on F: EMA20>50>200 trend + rising MACD with confluence 9.00, expected ~1.77/sh move to 12% target.
- Instrument: F  |  Direction: BUY
- Entry: 14.79  (live Alpaca last trade)
- Expected move (proxy): 1.77480  -- daily ATR(14) PROXY (no intraday equity bars exist)
- Position size: 281 shares
- Stop: 13.8546   Target: 16.5648
- Expected gross P&L at target: $499
- Risk at stop: $263  (0.29% of equity)
- ** $500 target NOT reachable within caps -- capped gross $499 (short $1) due to rounding **
- Note: prices scaled x0.9906 (Stooq close 14.93 -> live 14.79)

### 2. XAG_USD (FOREX) -- SELL
- Thesis: Forex SELL on XAG_USD: daily + 4H aligned EMA trend, daily ATR(14) PROXY (no intraday FX bars used) expected move 8.74959 (geo risk-on backdrop: Hormuz closed / UKMTO advisory active).
- Instrument: XAG_USD  |  Direction: SELL
- Entry: 69.9605  (live OANDA mid)
- Expected move (proxy): 8.74959  -- daily ATR(14) PROXY (no intraday FX bars used)
- Position size: 57 units (0.57 lot)
- Stop: 75.21025   Target: 61.21091
- Expected gross P&L at target: $499
- Risk at stop: $299  (0.30% of equity)
- ** $500 target NOT reachable within caps -- capped gross $499 (short $1) due to rounding **
- Note: geo risk-on conflicts with metals short

## Current positions & stops

| Symbol | Qty | Side | Entry | Current | Unreal P&L | Stop | Take-profit |
|---|---|---|---|---|---|---|---|
| BAC | 165 | long | 55.72 | 55.87 | $25 | OCO (held) | 62.41, 57.8 |
| GS | 8 | long | 1081.50 | 1076.63 | $-39 | OCO (held) | 1182.28 |
| JPM | 29 | long | 318.99 | 319.60 | $18 | OCO (held) | 357.27, 333.01 |
| LLY | 8 | long | 1166.84 | 1130.03 | $-294 | OCO (held) | 1315.86 |
| SBUX | 90 | long | 102.18 | 101.46 | $-65 | OCO (held) | 107.6 |
| SSO | 70 | long | 66.29 | 68.77 | $174 | OCO (held) | 73.43 |

> Note: "OCO (held)" = position carries an OCO/bracket whose stop leg is held server-side and not surfaced by the open-orders feed; the protective stop still exists.
- All open positions are protected by a stop or OCO/bracket order.

## OANDA plan

- USD_JPY position: -50 units (short), avg entry 160.502, unrealized P&L $0.05
- Recommended next-session direction (USD_JPY): **LONG (reduced conviction)** -- daily EMA20>50 uptrend, but geo risk-off favors JPY safe-haven -- size down / wait for pullback.
- PLAN ONLY: no OANDA order is placed by this tool.

## Risk snapshot

- Account equity: $91,655.00
- Total LONG exposure: $50,086 (54.6% of equity)
- Largest single position: JPM $9,268 (10.1% of equity)

Sector concentration (by |market value|):
- Financials: $27,100 (29.6%)
- Consumer Disc: $9,131 (10.0%)
- Health Care: $9,040 (9.9%)
- Leveraged ETF: $4,814 (5.3%)

---
_PLAN ONLY. This tool does not trade. Verify live quotes before any manual execution._