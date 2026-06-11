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

Do NOT wait for coordinator sign-off on watchlist addition
---

## Task MAC-AIS-002: DEPLOYED — Tanker-aware AIS anomaly detection ✓ 2026-06-11

**Commit:** TBD (pending git commit)
**Builds on:** MAC-ADSB-001 (military base departure surge detector)
**Files:** `macro_sentinel.py`, `tests/test_ais_tanker_avoidance.py`, `tools/backtest_tanker_avoidance.py`

### Summary

Upgraded `fetch_ais_anomalies()` from a naive presence detector (all vessels, type="Unknown") to a **tanker avoidance absence detector** — the leading indicator for Hormuz/Bab el-Mandeb supply disruption events.

**Thesis:** Commercial tanker operators have private risk intelligence and divert ships 24-72h before public announcements. A sustained count drop at a strategic chokepoint precedes the crude supply disruption announcement by enough time for a profitable long entry in CL futures, XLE, or XOP.

### What shipped

- **ShipStaticData subscription** added alongside PositionReport (AISstream.io); vessel type extracted from `Message.ShipStaticData.Type`
- **IMO type 80-89 tanker classification** — crude, product, chemical, gas, LNG
- **MMSI→ship_type persistence** across sessions in `data/ais_vessel_types.json` (vessels don't change type)
- **Rolling 72-scan tanker baseline** per chokepoint (288-entry max, ~24h at 5-min scans), stored in `data/ais_tanker_baseline.json`
- **Static floor per chokepoint** prevents false alerts before history builds (Hormuz:4, Bab:2, Suez:2, Taiwan:1)
- **GEO_TANKER_DIVERSION event type**: fires when `tanker_count < rolling_baseline × (1 − 0.35)`
- **AVOIDANCE_THRESH = 0.35** (35% below baseline = diversion alert)
- Collection window extended 12s→15s; position records now carry `"is_tanker": bool`, `"type": ship_type_id`

### Tradeable signal

| Trigger | Direction | Instruments |
|---------|-----------|-------------|
| GEO_TANKER_DIVERSION (Hormuz) | LONG | CL futures, XLE, XOP |
| GEO_TANKER_DIVERSION (Bab el-Mandeb) | LONG | CL futures, XLE, XOP |
| Sustained avoidance >24h | Add/hold | CL, tanker equities (FRO, STNG, DHT) |

Cape of Good Hope reroute confirmation (adds ~14d transit, ~$1M/voyage) is the **public** signal — by then entry timing has passed.

### Validation

- **13/13 tests passing** — `pytest tests/test_ais_tanker_avoidance.py`
- **Backtest harness**: `tools/backtest_tanker_avoidance.py` — tests 2019 Persian Gulf tanker war (Fujairah sabotage May 12, Front Altair/Kokuka Jun 13, Stena Impero Jul 19) + 2023-12 Houthi/Bab el-Mandeb onset + 2024-01 sustained avoidance. **Must run on Windows bot machine** (OpenSky API proxy-blocked from Linux sandbox).

**Status:** DEPLOYED 2026-06-11. Backtest validation pending (run `python tools\backtest_tanker_avoidance.py` on bot machine).
