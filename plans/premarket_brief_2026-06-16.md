# Pre-Market Brief — Tuesday 2026-06-16 (08:45 ET)

## STATUS CHECKLIST

- [x] **Bot status: STOPPED** — NSSM BattureBot-Main = SERVICE_STOPPED. Expected overnight (auto-exit after 5PM ET). **MUST RESTART before 09:30 ET.**
- [ ] NSSM configured for 24/7? NO — service is AUTO_START/LocalSystem but RunLevel Limited blocks no-UAC restart. Needs admin or `schtasks /run /tn "batture-service-start"` (which also requires elevation). Poison pill only works on a RUNNING bot. **User must manually start or reboot.**
- [ ] GS exit ready: Script `_coordinator_gs_exit_f_entry.py` staged. NOT a live MOO order — script refuses to run unless `/v2/clock` is_open. Run at 09:30 ET.
- [ ] F entry ready: Bundled in same script. Fires AFTER GS fill. **Size needs adjustment** (see below).
- [x] Circuit breaker: **ORANGE** (-8.3% from peak ~$100K to $91,673). 50% sizing active.
- [x] Geo risk: Hormuz CLOSED, UKMTO advisory active, AIS gaps=17, straits.live DOWN. Iran deal doubts (CIA intelligence). Airlines/energy bias intact.
- [x] FOMC week: **Day 1 (Monday).** MAC-E011 active: 75% sizing today, 50% Tuesday, no new entries before 2:30 PM Wednesday. Gold/WMT/COST carve-out at 100%.

## CRITICAL ACTION ITEMS

### 1. RESTART BOT (BLOCKING)
Bot is stopped. No trading will occur without restart. Options:
- **Preferred:** User runs elevated `nssm start BattureBot-Main` or reboots (AUTO_START will pick it up)
- **Fallback:** `schtasks /run /tn "batture-service-start"` (needs admin)
- Verify after restart: tail `logs/trading_bot_v2.log` for fresh timestamps, confirm position hydration

### 2. F (Ford) ENTRY — SIZE CORRECTION REQUIRED
Plan says 281 shares. **Two sizing gates compound:**
- Circuit breaker ORANGE: 50% → 141 shares
- FOMC Day 1: 75% → 211 shares
- **Combined: 281 × 0.50 × 0.75 ≈ 105 shares** (conservative; if gates don't multiply, use 141)
- HEDGE REQUIRED: 30d realized vol > 60% annualized. Protective put or 50%-capped lot per hard rules.
- Entry after GS fill only (script handles sequencing)

### 3. GS EXIT AT OPEN
8 shares long @ $1,081.50 (unrealized -$37). Coordinator-approved market sell. Script handles gap-guard vs $1,007 stop. If GS gaps below stop, script skips F entry — financials breach persists at 44.5%.

## OVERNIGHT FINDINGS SUMMARY

| Finding | Status | Action |
|---------|--------|--------|
| C1 strategy deploy thesis REFUTED on account Sharpe (0.29 vs baseline 0.72) | PENDING coordinator decision | Do NOT flip live flags |
| TP corrections on JPM/BAC/SBUX/SSO | DONE (live) | New TPs = entry×1.12. GS skipped (exiting today) |
| N-016 SPY RVOL gate <0.25 promising but MDD worsens | GATED | Needs after-close stable re-run |
| N-017/N-018 RVOL gates | REJECTED | No action |
| Sector cap 20% optimal (quant backtest) | PENDING_REVIEW | Needs coordinator sign-off for live wiring |
| BAC/JPM/GS correlation 0.80-0.88 | CONFIRMED | GS exit today partially resolves |
| Bluesky/sentiment overnight scans | Ran (info only) | No HIGH signals surfaced |

## RISK SNAPSHOT

| Metric | Value |
|--------|-------|
| Alpaca equity | $91,673 |
| OANDA equity | $99,995 |
| Open positions | 6 equity + 1 FX |
| Long exposure | $50,111 (54.7% of equity) |
| Financials (JPM+BAC+GS) | $27,128 (29.6%) — breaches 20% cap |
| Post-GS-exit financials | $18,473 / ~$41K book = 44.5% — still above 40% |
| Post-GS+F financials | ~36.6% — clears 40% cap |
| Largest position | JPM $9,272 (10.1%) |
| Signal health | 9/11 OK; CrowdIntel=standby, SAR=stale, straits.live=DOWN |

### Position Book

| Symbol | Qty | Side | Entry | Unrealized | Stop | TP |
|--------|-----|------|-------|------------|------|-----|
| LLY | 8 | long | 1166.84 | -$285 | OCO | 1315.86 |
| SSO | 70 | long | 66.29 | +$165 | OCO | 74.24 |
| SBUX | 90 | long | 102.18 | -$48 | OCO | 114.44 |
| GS | 8 | long | 1081.50 | -$37 | OCO | **EXIT AT OPEN** |
| BAC | 165 | long | 55.72 | +$25 | OCO | 62.41 |
| JPM | 29 | long | 318.99 | +$15 | OCO | 357.27 |
| USD_JPY | -50 | short | 160.502 | +$0.07 | — | — |

## TOP RISK TODAY

**FOMC preview positioning + financials concentration.** Market may reprice rate expectations ahead of Wednesday decision. All three financials (JPM/BAC/GS) move as one during stress (correlation 0.87-0.94 in shocks). GS exit is mandatory but doesn't fully clear the breach — JPM+BAC alone = 44.5% post-exit. Only completing BOTH legs (GS out, F in) brings financials below 40%.

## XAG_USD SELL — NOT ACTIONABLE
OANDA account is FX-majors-only (coordinator issue #7 open). XAU/XAG return 404 INSTRUMENT_NOT_TRADEABLE. Skip.

---
_Generated 2026-06-16 08:45 ET. DRY-RUN — no orders placed. Bot restart is the single blocking item._
