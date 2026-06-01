# Agent NIGHT Queue (off-peak research mode)

This queue is appended to your agent prompt automatically when the runner
detects off-peak hours (22:00-06:00 ET). It REPLACES live-market tasks --
your job during these hours is research, refinement, and calibration, NOT
trading execution.

If you read this queue but it is currently market hours or after-hours,
STOP reading here and fall back to your normal agent queue.

---

## N-000: Hourly hygiene (run first every off-peak session)

1. Confirm current_mode == "off_peak" via:
   `python -c "import batture_time; print(batture_time.current_mode())"`
   If it does not print "off_peak", stop and fall back to your normal queue.
2. Log session start with timestamp to your agent log.

## N-001: Signal research

Scan for new theses across Reddit, news, and macro sources. Do NOT modify
config.py or live-trading parameters.

- For symbols in watchlist.json, run:
  `python -c "import reddit_signals as r, json; print(json.dumps(r.symbol_scan('SYMBOL'), indent=2))"`
- For trend scan across all watchlist symbols:
  `python -c "import reddit_signals as r, json; from json import load; w=load(open('watchlist.json'))['symbols']; print(json.dumps(r.trend_scan(w), indent=2))"`
- Flag any HIGH-conviction setup in your agent log with the tag NIGHT_SIGNAL.
- If a Reddit author repeatedly makes good calls in your reading, propose
  adding them to data/reddit_trusted_authors.json (proposal only -- the
  macro agent owns the trusted-authors file).

## N-002: Code review pass

Review recent changes to bot files. Look for:

- Off-by-one or boundary bugs in time logic
- Stale TODO/FIXME tags
- Dead branches that no path can reach
- Inconsistent error handling between similar fetchers
- Hardcoded constants that should reference config.py

Write findings to your agent log under tag NIGHT_REVIEW. NEVER modify
files directly -- proposals only, flagged PENDING_REVIEW.

## N-003: Backtest calibration review

Inspect the stop-management logs for calibration issues:

- Read stop_autopsy_log.csv (if it exists) -- which stops triggered, how
  far from the eventual high, and were any premature?
- Read stop_trail_log.csv (if it exists) -- is the trailing curve too
  aggressive or too loose? Compute simple stats (median MFE-at-stop,
  median MAE-at-stop).
- Flag patterns where stops are leaving money on the table or letting
  losers run too far.

Write proposals to your agent log under tag NIGHT_CALIBRATION. Stops
themselves are out of scope per agent_macro_queue.md hard limits, but
you may propose data-driven adjustments for the coordinator to review.

## N-004: Watchlist catalyst maintenance

For each symbol in watchlist.json:

- Upcoming earnings date (next 14 days)
- Upcoming macro events that could move it (Fed meetings, CPI/PPI, sector
  catalysts)
- Any pending SEC filings (8-K, S-1, S-4) flagged by EDGAR

Write a watchlist_catalysts.md snapshot to agents/ so the morning scan
can pick it up. One block per symbol, short and structured.

## N-005: Pattern exploration in trade_log

Read trade_log.json (or trading_bot_v2.log if no JSON log exists). Look
for repeating patterns:

- Time-of-day buckets that consistently win or lose
- Signal combinations that precede winners
- Symbols where the bot is reliably right or reliably wrong
- Sector concentration -- are wins clustered in one sector?

Report findings in your agent log under tag NIGHT_PATTERN.

## N-006: Turnaround CEO scanner

Scan for small/mid-cap turnaround setups where a new CEO with a trackable
prior success has just taken over a beaten-down name in a strategic sector.
All findings are written to logs/turnaround_watchlist.md -- proposals
only, never auto-added to watchlist.json.

Eligibility criteria (ALL must match):

- CEO change announced in the last 60 days
- New CEO has a trackable prior success (verifiable exit, prior turnaround,
  or operating role at a notable company)
- Company is in defense, AI, energy, or advanced manufacturing
- Stock is down 40%+ from its 52-week high OR price-to-book < 1.0
- Any pivot / strategic-review / restructuring announcement is on record

Reddit pattern match (use reddit_signals.trend_scan on r/pennystocks,
r/stocks, r/SecurityAnalysis, and r/investing -- pennystocks coverage is
required for the turnaround universe):

- "new CEO" + "track record"
- "defense contract" + small/mid cap
- "pivot" + sector keywords (AI, defense, energy, advanced manufacturing)

Write each match to logs/turnaround_watchlist.md with fields:

- company
- ticker
- CEO name
- prior company
- thesis summary
- Reddit post link
- date found (ISO date)
- unlock_thesis (see N-007 vocabulary)

Flag any high-conviction match in your agent log with the tag
NIGHT_TURNAROUND. Do NOT add tickers to watchlist.json directly -- the
coordinator owns the watchlist file.

## N-007: Sum-of-parts unlock layer

For every name flagged in N-006 (and any existing watchlist symbol that
fits the profile), assess whether a sum-of-parts unlock is the core
thesis. Score each symbol against:

- Multiple separable business segments
- "Strategic review", "spinoff", or "exploring alternatives" language in
  recent filings (8-K, DEF 14A) or news
- Sum-of-parts valuation > current market cap by 30%+
- Short squeeze potential (high short interest + days-to-cover > 5)

Assign one unlock_thesis value per symbol:

- spinoff_candidate     -- formal spin announced or under board review
- sum_of_parts_discount -- SoP > market cap by 30%+, no formal action yet
- divestiture_pending   -- one or more segments under strategic review
- none                  -- no identifiable unlock catalyst

Persist the unlock_thesis tag on watchlist entries via the coordinator
(propose the field change in your agent log under tag NIGHT_UNLOCK). The
trade_decider can then weight unlock-eligible names differently.

---

## Model tiering (off-peak research)

The agent runner is tiered by task urgency and signal value:

- Overnight research (this queue, N-001 through N-007): claude-haiku-4-5
- Intraday agents (macro, swing, hold, moonshot, wheel): claude-sonnet-4-6
- High-conviction reasoning cycles (composite score >= 9.0 in
  trade_decider): claude-opus-4-7

Stay on Haiku for the entire overnight session unless you explicitly
escalate a finding to the coordinator for high-conviction review.

## Delegation: strategy research goes to the quant-analyst subagent

Any overnight task that involves backtest analysis, signal research,
parameter tuning, risk-metric computation (Sharpe / VaR / CVaR / MDD),
walk-forward validation, GARCH or regime work, or pairs / cointegration
research on the MOONSHOT layer MUST be delegated to the `quant-analyst`
subagent (defined in `.claude/agents/quant-analyst.md`).

Invoke it via the Agent tool with `subagent_type: quant-analyst`. Pass
the specific question, the relevant file paths, and what you've already
ruled out. Treat its findings as PENDING_REVIEW just like any other
overnight output -- the coordinator decides whether to ship.

Tasks that stay in this queue (do NOT delegate): log scanning (N-005),
catalyst maintenance (N-004), Reddit/news scraping (N-001), turnaround
CEO scanning (N-006/N-007), and code-review style passes (N-002). The
quant-analyst is for statistics and strategy, not text mining.

---

## Rules during off-peak mode

- NEVER place orders or modify open positions
- NEVER modify config.py
- NEVER modify any file in the RISK or STOP scope (see agent_macro_queue.md
  hard limits)
- NEVER add tickers to watchlist.json directly -- propose to coordinator
- ALL outputs are written to your agent_*_log.md as PENDING_REVIEW
- The coordinator agent triages overnight findings the next session

---

### Watchlist Proposal: DELL

**Status:** PENDING_REVIEW -- awaiting coordinator sign-off before any
watchlist.json change. Do NOT add directly.

**Date proposed:** 2026-05-29

**Ticker:** DELL (Dell Technologies)

**Rationale:**

- After-hours earnings reaction on 2026-05-29: ~40% pop on the print.
- A move of that magnitude on an earnings catalyst typically front-runs
  the next 1-3 sessions of price discovery and is a high-probability
  candidate for a mean-reversion fade once the initial gap-fill flow
  subsides.
- Coordinator wants DELL evaluated as a tradable name on the SWING layer
  rather than a one-off discretionary look.

**Layer recommendation to evaluate:** SWING

- Primary thesis: BB mean-reversion / post-pop fade. Watch for stretch
  above the upper Bollinger band on the daily, RSI > 70, and a failed
  retest of the gap-up high as the entry trigger for a short / fade.
- Secondary consideration: if the pop holds and consolidates above the
  gap, the same name could flip to a HOLD-layer trend-continuation
  candidate. Flag for re-evaluation by the HOLD agent if SWING fade
  thesis fails within 5 sessions.

**Pre-add checks the coordinator should run before approving:**

- Confirm DELL is in the S&P 500 universe and has clean Stooq history
  (`data/`) -- avoid the data discrepancy issues noted in project memory.
- Run `backtester.py` on DELL over the last 5y with the standard SWING
  config to confirm the 6-signal scoring stack behaves on this name and
  that the 7.80 entry threshold is not pathologically over/under-fit.
- Walk-forward split (`WF_SPLIT_DATE = "2014-01-01"`) -- confirm DELL has
  sufficient pre-split-date history; Dell re-listed in 2018 after the
  EMC deal, so the WF in-sample window will be thin. This is a known
  caveat to weigh before approval.
- Verify there is no near-term earnings/macro overlap that would conflict
  with N-004 catalyst maintenance.

**Owner:** coordinator (watchlist.json change) / quant-analyst (backtest
validation per CLAUDE.md delegation rules).

---
<!-- PENDING_REVIEW | 2026-05-29T01:37:56.824237-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-29T01:37:56.823892-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=149.9%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---

## PENDING_REVIEW — SpaceX IPO trade thesis (flagged 2026-05-29)

**Source:** https://www.reddit.com/r/wallstreetbets/comments/1scr07m/how_im_playing_the_spacex_ipo_for_a_possible_400/?sort=top

**Task:** Read and summarize the trade thesis. Assess: (1) what instruments are proposed, (2) whether any watchlist-eligible equities are implicated (e.g. SPCE, related launch/space ETFs, Starlink adjacents), (3) signal strength and credibility of the top-voted comments. Flag any HIGH_CONVICTION setup with tag NIGHT_SIGNAL. Do not add tickers to watchlist directly — propose to coordinator.

**Status:** PENDING_REVIEW

---

## WEEKEND_RESEARCH — Macro + opportunity scan (2026-05-29)

**Status:** PENDING_REVIEW — research only, read-only, no orders, no config/watchlist changes.
**Mode:** weekend off-peak. All items below are proposals for coordinator triage Monday (2026-06-01).
**Data sources:** prices/technicals via yfinance (1y daily, auto-adjusted, pulled 2026-05-29); macro/SpaceX via web search. Reddit primary source was **inaccessible** (see §1 caveat).

### 1. SpaceX IPO thesis — assessment

> **Source-integrity caveat:** The requested WSB thread (`/comments/1scr07m/`) could **not** be retrieved — reddit.com and all mirrors (old.reddit, etc.) are blocked from this harness. The thesis below is **reconstructed from corroborating financial coverage**, not from the post itself. Treat the "thesis" and "sentiment/vote" lines as INFERRED, not verified. Do not represent comment vote counts as confirmed.

**(a) Core trade thesis (inferred / consensus retail framing).** SpaceX has filed its S-1 (reported ~2026-05-20) to list on **Nasdaq under ticker SPCX**, pricing reported ~**June 11**, first trade ~**June 12, 2026**, at a target valuation of **~$1.75T–$2T** raising **$80B+** — potentially the largest IPO in history. The "~400%" retail framing is the standard pre-IPO-proxy play: buy a closed-end fund / ETF that holds SpaceX at a stale private mark *before* the IPO forces a mark-to-market re-rate, and (in the WSB version) express it through **OTM call options** on those proxies for leverage. The wager is that a $1.75T+ public print re-rates the proxies' NAV sharply upward.

**(b) Instruments proposed (from corroborating coverage of the same trade).**
- **DXYZ** (Destiny Tech100, closed-end) — SpaceX ~14.5% of portfolio; trades at a large premium to NAV.
- **XOVR** (ERShares Private-Public Crossover ETF) — SpaceX ~23% of fund (near single-stock proxy). Notably has *lagged* (~-2% YTD vs S&P +~9–10%).
- **Stack Capital Group** (~32% SpaceX) — thinly traded.
- Sympathy / "space complex" momentum names: **RKLB** (Rocket Lab), **ASTS** (AST SpaceMobile, +8% on the wave), **SPCE** (Virgin Galactic).
- Direct retail allocation: a slice of the IPO is reportedly being sold at IPO price via Robinhood / Fidelity / Schwab.
- WSB leverage layer (inferred): short-dated OTM calls on DXYZ/XOVR.

**(c) Sentiment / votes.** UNVERIFIED — thread not retrievable. Broader tape sentiment is euphoric/bullish on space ETFs into the IPO; the notable contrarian signal is mainstream analysts warning **mega-IPOs (SpaceX, OpenAI) could mark a market top.**

**(d) Watchlist-eligible equities implicated.** **None of the direct proxies are on our watchlist** and most fail our criteria (DXYZ/XOVR are concentrated/premium-to-NAV vehicles; SPCE/RKLB/ASTS are not in the book). The **only watchlist-eligible indirect expression is GOOGL** — Alphabet holds a ~7% legacy stake in SpaceX, so a blockbuster mark is a (small, immaterial-to-cap) tailwind/headline beneficiary. This is a *thematic footnote*, not a sizing thesis.

**Verdict: NOT HIGH_CONVICTION.** Reasons: (i) primary source unverifiable; (ii) the cleanest vehicles (DXYZ/XOVR) carry premium-to-NAV + concentration risk and XOVR has actually *underperformed* despite the hype — the "re-rate" may already be partly priced; (iii) buying hyped pre-IPO proxies into an event analysts flag as a potential top is poor risk/reward; (iv) nothing actionable on the current watchlist except a tenuous GOOGL footnote. **Recommend: monitor SPCX listing mechanics (Jun 11–12); do NOT chase proxies. No NIGHT_SIGNAL tag.**

### 2. Macro context — week of June 1–5, 2026

Heavy data week, back-loaded into a Friday jobs print, with a marquee semi earnings mid-week. The whole tape sits at/near all-time highs going in.

| Day | Event | Why it matters to the book |
|-----|-------|----------------------------|
| Mon Jun 1 | **ISM Manufacturing PMI (May)**, S&P Global Mfg PMI final, Construction Spending (Apr). Earnings: HPE | Manufacturing read; soft print pressures cyclicals/energy |
| Tue Jun 2 | **JOLTS Job Openings (Apr)**. Earnings: Palo Alto (PANW), Ulta, Dollar General; CrowdStrike (CRWD) this wk | Labor-demand tell ahead of NFP; software tone-setter |
| Wed Jun 3 | **ISM Services PMI (May)**, ADP (likely). ⭐ **Broadcom (AVGO) earnings AFTER CLOSE** | **AVGO is on our watchlist & at all-time high** — binary event risk; AI-capex bellwether for NVDA/AMD/SMH/AVGO |
| Thu Jun 4 | Jobless claims, trade balance | Secondary |
| Fri Jun 5 | ⭐⭐ **Nonfarm Payrolls / Employment Situation (May), 8:30 ET** | The week's dominant catalyst; sets rate-cut odds into the mid-June FOMC |

**Cross-currents affecting current watchlist:**
- **Tech/QQQ:** QQQ/SPY/SMH at ATHs, RSI mid/high-60s — trend intact but *extended into* a NFP + AVGO-earnings gauntlet. AVGO print (Wed PM) is the AI-capex tell for the whole semi sleeve (NVDA, AMD, SMH, MU). **Headwind = event density + ATH stretch; tailwind = AI-capex momentum (SNOW/DDOG/PLTR/CRDO/AI-power complex still bid).**
- **Energy (XOM/CVX/XLE/USO):** rolling over — all below MA50, USO -12% in 20d, RSI low-50s. Oil-spike/Hormuz thesis is cooling on the tape; the pending CCL/UAL/LUV short basket and SLB/MPC/EQT longs remain in *wait-for-trigger* limbo. NFP-driven USD move is the swing factor.
- **Airlines (UAL/DAL/LUV):** strong (UAL RSI 70, DAL at ATH RSI 71) — i.e., the Hormuz *short* basket is still offside (relief-rallied); DAL long still extended vs its $78–79 pullback trigger. No new action; consistent with existing deferrals.
- **Financials (JPM/GS/BAC/XLF):** mixed — GS at ATH (RSI 75, overbought), JPM/BAC/XLF flat-to-soft. Rate path from NFP is the driver.
- **Seasonality headwind:** June is historically the weakest month in a **midterm-election year** (2026 is one); Street base case is short-term consolidation. Argues for smaller size / waiting for the Friday print.

### 3. Watchlist technical scan — top 3 opportunities flagged for Monday

Full 41-symbol technical pull retained in working notes (price / 52wH-L / %-from-high / RSI / vs-MA50 / vs-MA200 / 5d & 20d returns). Highlights:
- **Overbought — do NOT chase:** SNOW (RSI 92.6, +54% 5d post-earnings), DDOG (85.5), AAPL (84.3, at ATH), LLY (80.5), GS (75.6, ATH). MU (+88% 20d) and AMD (+46% 20d) are parabolic.
- **Weak / falling-knife — avoid:** ADSK (RSI 36, posR 12, below MAs), CEG (-28% off high, below both MAs), HD (posR 16), COTY ($2.13, distressed — M&A watch only).

**Top 3 actionable setups (Monday 2026-06-01):**

1. **GOOGL — dip-in-uptrend (SWING + thematic).** ~$380, only -5.5% off ATH, but **RSI 35.0** (deeply oversold for a name +9.4% above MA50 / +26.9% above MA200, posR 91). RSI that low on an otherwise dominant trend is a classic buy-the-dip. Secondary kicker: ~7% SpaceX stake → SPCX-listing headline sympathy (footnote, not the thesis). *Highest-conviction of the three.* Caveat: broad-tape NFP risk Fri.

2. **SBUX — oversold mean-reversion (textbook SWING / BB layer).** ~$99, **RSI 30.2**, sitting right on a rising MA50 (v50 +0.2%) and +9.9% above MA200. Classic oversold bounce at support — the cleanest fit for the BB mean-reversion SWING engine. Entry trigger: reclaim/hold of MA50 on a daily close; invalidation = decisive MA50 break.

3. **GEV — post-pullback in AI-power secular uptrend (HOLD layer).** ~$968, -15.8% off high, **RSI 38.8**, pulled back to just below MA50 (v50 -3.3%) while still +29.5% above MA200. AI-data-center power thesis intact (Coatue position). Watch **MA50 reclaim (~$1,001)** as the continuation trigger; no near-term earnings landmine.

**Catalyst watch (not an entry):** **AVGO** — at ATH, RSI 57.8 (room), but **earnings Wed Jun 3 after close** = binary. Do not initiate ahead of the print; re-evaluate the reaction for a SWING fade or HOLD continuation. **NVDA** — coiling (RSI 46, above both MAs, -10% off high); watch for a breakout setup, levered to the AVGO read.

**HIGH_CONVICTION setups:** **None this scan.** Whole book is at/near ATHs into a NFP + AVGO-earnings week with bearish midterm-June seasonality — disciplined call is smaller size and let Friday's print clear before adding. GOOGL is the strongest single setup but still sits behind the macro gauntlet.

**Owner:** coordinator (any watchlist/scoring action) / quant-analyst (if any setup is escalated for backtest validation per CLAUDE.md delegation rules).

---
<!-- PENDING_REVIEW | WEEKEND_RESEARCH 2026-05-29 -->

---

## WEEKEND_RESEARCH Canada recession macro (2026-05-29)

**Status:** PENDING_REVIEW — research only, read-only. No orders, no config, no watchlist changes.
**Mode:** weekend off-peak. Proposals for coordinator triage Monday (2026-06-01).
**Data sources:** macro/FX/oil via web search (pulled 2026-05-29/30); watchlist technicals referenced from the §3 technical pull in the prior WEEKEND_RESEARCH block above (yfinance, 2026-05-29). Direct-revenue exposure is directional/qualitative — exact Canada-revenue percentages not individually quantified here.

> **PREMISE CORRECTION (most important finding — read first).** The task premise rests on two assumptions the live data does **not** support. Trading the watchlist off the original framing would be trading a flawed macro picture:
>
> 1. **"Technical recession" is real on the headline but contested.** StatCan (2026-05-29) confirms Q1 2026 real GDP **−0.1% annualized** — but that is a **flat QoQ** print magnified by annualization, on top of a downward-revised −1.0% Q4 2025. Economists are openly pushing back on the recession label; Capital Economics calls it **"trade-induced"** and **"likely already over,"** with **Q2 2026 tracking a solid rebound driven by *rising oil & gas activity.*** This is NOT a clean, deepening-recession signal.
> 2. **The "BoC dovish pivot → widening rate differential" thesis (task items 4) is not the consensus.** The BoC has **held at 2.25% for four straight meetings**; major-bank economists broadly expect a **June 10 HOLD**, and at least one desk flags *hike* risk. Core inflation cooling to 5-yr lows reinforces *some* dovish lean, but the base case is on-hold, not cutting. USD/CAD strength (~1.38, a six-week CAD low, range 1.34–1.38) is **modest, range-bound, and driven more by the Fed's hawkish lean than by BoC dovishness.** There is no aggressive-easing-cycle tailwind to trade.
>
> Net: treat "Canada recession" as a **soft, contested, possibly-already-over growth wobble with a modest CAD-weak / oil-supportive Q2 setup** — not a risk-off macro regime change. This *downgrades* the urgency of every item below.

### 1. Direct Canada exposure (watchlist symbols)

Ranked by materiality of Canadian revenue/operations:

| Symbol | Canada exposure | Direction of recession impact |
|--------|-----------------|-------------------------------|
| **XOM** | **Most material on the book** — majority stake (~69.6%) in **Imperial Oil** (oil sands Kearl/Cold Lake + Canadian refining/retail). | Mild headwind on CAD translation + Canadian volumes; *partly offset* by the Q2 oil/gas-activity rebound that's driving the GDP recovery. Net ~neutral. |
| **CVX** | Oil-sands (Athabasca AOSP ~20%) + Canadian gas. Smaller than XOM. | Same direction as XOM, smaller magnitude. |
| **SLB** | **Direct Canadian OFS revenue** (land drilling/completions) + Canadian E&P-capex sensitivity. | **Most negatively exposed** — see §3. Direct revenue line + thesis both lean on Canadian/intl capex. |
| **MPC** | US mid-con refiner; **consumes Canadian heavy crude (WCS) as feedstock.** | **Beneficiary, not a risk** — see §3/§4. Wide/widening WCS-WTI discount (~$16/bbl in Apr 2026; AER base case ~$12) = cheap feedstock. |
| **HD** | ~180+ Canadian stores; CAD revenue + Canadian-consumer beta. | Mild headwind (translation + discretionary softness), immaterial to total. |
| **SBUX** | ~1,400 Canadian stores; consumer-discretionary read. | Mild headwind — see §5. |
| Minor / negligible | NKE, DAL/UAL (transborder routes), EQIX (Toronto DCs), GEV (Canadian grid customers, e.g. Hydro-Québec) | Immaterial. |
| **Zero direct** | Mega-cap tech (AAPL/MSFT/GOOGL/AMZN/META/NVDA/AMD/AVGO/SMH/MU), JPM/GS/BAC/XLF (US-centric), CEG (US nuclear), EQT (US Appalachia), UNH/LLY/XLV (US healthcare) | n/a |

**Materials:** the book has **no pure materials/miners** — so the classic "Canada recession hits materials" channel has no direct watchlist expression.

### 2. Macro spillover → watchlist technical read

Channels, scored against the *corrected* (soft/contested) backdrop:

- **USD strength / CAD weakness:** real but modest (USD/CAD ~1.38, range-bound). A strong-ish USD is a **mild translation headwind for the mega-cap multinationals** (AAPL/MSFT/GOOGL/etc.) and a **headwind for USD-priced commodities** (reinforces the energy roll-over, §3). It is **not** a regime-level risk-off trigger at these levels.
- **Risk-off rotation:** weakly supported at best — Canada-specific, contested, and the broad US tape sits at/near ATHs (per prior pull: SPY/QQQ/SMH ATHs, RSI mid-60s). To the extent any rotation materializes, it favors the **defensives already on the book (XLV/UNH/LLY)** over the **parabolic high-beta semis (MU +88% 20d, AMD +46% 20d)** flagged as overbought in the prior pull. This *reinforces* the existing "don't chase the parabolic names" call rather than creating a new trade.
- **Lower commodity demand:** **partially contradicted** by the data — the Canadian Q2 rebound is being *led by* oil & gas activity, and WTI 2026 base case ~$68/bbl is a soft-but-stable, not collapsing, oil tape. The energy weakness on our tape (XOM/CVX/XLE below MA50, USO −12% 20d in the prior pull) is better explained by the **Hormuz ceasefire relief / supply-premium bleed** than by a Canada-demand signal.

### 3. Energy thesis check — SLB / MPC / EQT (Hormuz longs)

**Verdict: a Canadian recession WEAKENS the energy *long* trade on net — it does NOT strengthen it.** The Hormuz longs are a **supply-shock** thesis; a recession is a **demand-side negative**. The two partially offset, and the tape already shows the demand/relief side winning (energy rolling over). Critically, **WTI base case ~$68/bbl sits well under the structural frame of the longs' Brent-<$80 invalidation** — the soft-oil macro means these longs are fighting the base case, and a Canada-demand narrative raises the odds of tripping `Brent_below_80_5d`. All three are still `pending_entry`/`pending_pullback` (nothing entered), so this is a **discipline/risk flag, not a position to defend.**

Per name:
- **SLB — most negatively exposed.** Direct Canadian OFS revenue *plus* the capex-lag thesis both weaken if oil stays soft and Canadian E&P trims spend. Recession compounds an already-cooling OFS setup.
- **EQT — least affected, arguably marginally helped.** Thesis is Qatar-LNG/geopolitical (supply), not oil demand. A Canadian recession pressuring AECO gas is marginally supportive for US Henry-Hub competitiveness. But signal score is only 3.5 with explicit binary-regime dependency — stays in wait-for-trigger.
- **MPC — the offsetting beneficiary.** A Canadian recession + rising Canadian production into soft domestic demand keeps the **WCS-WTI discount wide** (~$16/bbl Apr 2026; AER base ~$12), i.e. **cheaper heavy feedstock → wider crack spreads** for a US mid-con refiner. *Caveat:* if the slowdown broadens into refined-product demand, cracks compress — so this is a modest, conditional tailwind, not a green light. MPC is the most insulated of the three.

**Recommendation:** keep SLB/MPC/EQT in wait-for-trigger limbo; **strictly honor the Brent-<$80 / ceasefire invalidations** — the recession backdrop makes a demand-driven trip of those lines more likely. No entry urgency.

### 4. USD-strength beneficiaries on the watchlist

**Honest answer: there is no clean long-USD equity expression on this watchlist, and the premise's mechanism (BoC cutting → differential widens) is not the live setup (BoC on hold).** Manufacturing a "USD play" here would be reaching.

- Mega-cap multinationals (AAPL/MSFT/GOOGL/META/etc.) are **net losers** of a stronger USD (foreign-revenue translation drag).
- Commodities/energy (XOM/CVX/XLE/USO) are **net losers** of a stronger USD.
- **The one genuine, mechanism-grounded USD/CAD beneficiary on the book is MPC** (covered in §3): a weaker CAD cheapens Canadian heavy-crude feedstock for a US refiner. This is the cleanest "Canada-weak" expression available — and it's already on the watchlist via the Hormuz sleeve.
- Defensives (XLV/UNH/LLY) benefit *relatively* in any USD-strong/risk-off tilt, but that's a rotation argument, not a USD-revenue tailwind.

### 5. Impact on the GOOGL / SBUX / GEV Monday setups

The prior block flagged all three as oversold dip-buys and explicitly **declined to tag any HIGH_CONVICTION** into the NFP (Fri Jun 5) + AVGO-earnings (Wed Jun 3) + weak-midterm-June-seasonality gauntlet. The Canada overlay does not change that posture — it mostly **reinforces caution**:

- **GOOGL** (RSI 35, dip-in-uptrend): Canada immaterial to revenue. Strong-USD is a mild translation headwind; risk-off mildly pressures high-multiple tech. **Thesis intact, still the strongest of the three.** Marginal incremental caution only.
- **SBUX** (RSI 30.2, BB mean-reversion): the **one setup the Canada read genuinely touches.** SBUX has direct Canadian store exposure *and* is the most consumer-discretionary-sensitive name of the three — exactly what a North-American consumer-softness read pressures. The technical oversold-bounce trade is still valid, but the **fundamental tailwind is modestly worse.** Tighten invalidation (decisive MA50 break) and prefer smaller size.
- **GEV** (RSI 38.8, AI-power continuation): thesis is **secular AI-datacenter power capex — structurally insulated** from a Canadian cyclical wobble. Modest Canadian grid exposure is immaterial. **Neutral.** Watch MA50 reclaim (~$1,001) per prior block.

### HIGH_CONVICTION setup adjustments

**No new HIGH_CONVICTION *entry* setups from this analysis.** The Canada recession is a soft, contested, possibly-already-over macro wobble — a confirming headwind, not a trade trigger. Tagging the two conviction-level items, both **risk/discipline adjustments, not entries:**

- **`HIGH_CONVICTION_RISK` — energy longs invalidation discipline.** The Canada-recession demand narrative + soft-oil base case (WTI ~$68) materially raises the probability of tripping the **Brent-<$80** invalidation on SLB/MPC/EQT. Action: hold all three at wait-for-trigger; do **not** relax the Brent/ceasefire invalidations. SLB carries the added direct-Canadian-revenue headwind.
- **`HIGH_CONVICTION_RISK` — SBUX setup downgrade.** Of the three Monday setups, SBUX is the only one with a genuine Canada/consumer-discretionary fundamental headwind layered onto the technical oversold bounce. Action: keep as a valid SWING mean-reversion candidate but **smaller size + tighter invalidation**; do not promote toward HIGH_CONVICTION.

**Note for coordinator:** the single most actionable takeaway is the **premise correction** at the top — the book should not trade a "BoC dovish pivot / deepening recession" narrative, because the data shows BoC on hold (June 10) and the recession contested/likely-already-over with an oil-&-gas-led Q2 rebound.

**Owner:** coordinator (any watchlist/scoring action) / quant-analyst (if any item is escalated for backtest validation per CLAUDE.md delegation rules).

**Sources:** [BNN Bloomberg — Q1 GDP technical recession](https://www.bnnbloomberg.ca/business/economics/2026/05/29/canada-slips-into-technical-recession-as-economy-stalls-in-q1-statcan/) · [BOE Report — economists pour cold water on recession talk](https://boereport.com/2026/05/29/economists-pour-cold-water-on-recession-talk-after-canadas-economy-stalls-in-q1/) · [CBC — technical recession](https://www.cbc.ca/news/business/recession-gdp-may-2026-statscan-9.7216352) · [Mortgage Professional — GDP miss & next BoC call](https://www.mpamag.com/ca/mortgage-industry/industry-trends/what-canadas-gdp-miss-means-for-the-next-boc-rate-call/577144) · [Trading Economics — CAD ~1.382, six-week low](https://tradingeconomics.com/canada/currency) · [BOE Report — WCS discount widens as US crude soars](https://boereport.com/2026/04/07/discount-on-western-canada-select-widens-as-us-crude-soars/) · [AER — WCS price/differential 2026 forecast](https://www.aer.ca/data-and-performance-reports/statistical-reports/alberta-energy-outlook-st98/prices-and-capital-expenditure/crude-oil-prices/western-canadian-select)

---
<!-- PENDING_REVIEW | WEEKEND_RESEARCH Canada recession macro 2026-05-29 -->


---
<!-- PENDING_REVIEW | 2026-05-29T22:12:02.862665-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-29T22:12:02.862296-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-29T22:12:07.487485-04:00 -->
## Bluesky Credibility Discovery
Generated: 2026-05-29T22:12:07.486123-04:00

_All entries are PENDING_REVIEW. Coordinator must evaluate before any handle is added to signal feeds._

### Follow-Graph (one hop) — 50 new candidate(s)
- `klong.bsky.social` (follows `wsj.com`)
- `laurajnelson.bsky.social` (follows `wsj.com`)
- `joyuwang.bsky.social` (follows `wsj.com`)
- `richardrubindc.bsky.social` (follows `wsj.com`)
- `lizessleywhyte.bsky.social` (follows `wsj.com`)
- `micahmaidenberg.bsky.social` (follows `wsj.com`)
- `suneengel.bsky.social` (follows `wsj.com`)
- `noslouch.bsky.social` (follows `wsj.com`)
- `mjluxmoore.bsky.social` (follows `wsj.com`)
- `kimberleykao.bsky.social` (follows `wsj.com`)
- `joshualeokirby.bsky.social` (follows `wsj.com`)
- `ebernsteinwsj.bsky.social` (follows `wsj.com`)
- `austinramzy.bsky.social` (follows `wsj.com`)
- `briannaabbott.bsky.social` (follows `wsj.com`)
- `amrithramkumar.bsky.social` (follows `wsj.com`)
- `daltonian.bsky.social` (follows `wsj.com`)
- `bylizyoung.bsky.social` (follows `wsj.com`)
- `bzcohen.bsky.social` (follows `wsj.com`)
- `theofrancis.bsky.social` (follows `wsj.com`)
- `lingling-wei.bsky.social` (follows `wsj.com`)
  ... and 30 more (see bluesky_credible_accounts.json)

To grant credibility: edit `data/bluesky_credible_accounts.json` and change `status` from `PENDING_REVIEW` to `credible`.  Coordinator approval required.

---
<!-- PENDING_REVIEW | 2026-05-29T22:28:15.054365-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-29T22:28:15.054016-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-29T22:51:26.998393-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-29T22:51:26.997844-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-29T23:07:36.677965-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-29T23:07:36.677620-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-29T23:30:38.980415-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-29T23:30:38.980067-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-29T23:46:46.615141-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-29T23:46:46.614790-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T00:09:51.466912-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T00:09:51.466570-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T00:25:58.452875-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T00:25:58.452530-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T00:49:09.001307-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T00:49:09.001024-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T01:05:18.335171-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T01:05:18.334814-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T01:28:29.789273-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T01:28:29.788878-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T01:44:36.931095-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T01:44:36.930795-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T02:07:44.644549-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T02:07:44.644264-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T02:23:51.317312-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T02:23:51.316956-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T02:46:58.675658-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T02:46:58.675312-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T03:03:09.310305-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T03:03:09.309972-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T03:26:20.571224-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T03:26:20.570946-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T03:42:29.006503-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T03:42:29.006132-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T04:05:39.746528-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T04:05:39.746174-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T04:21:48.651940-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T04:21:48.651598-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T04:44:53.602784-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T04:44:53.602474-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T05:00:54.827314-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T05:00:54.827010-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T05:23:57.658676-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T05:23:57.658365-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T05:40:00.333041-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T05:40:00.332710-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T06:02:53.400811-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T06:02:53.400454-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.984 vs proxy=1.266, breach=56.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.859 vs proxy=0.437, breach=96.5%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T22:11:47.899151-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T22:11:47.898842-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T22:27:57.116362-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T22:27:57.116004-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | DEFENSE SECTOR 2026-05-30 -->

## PENDING_REVIEW defense sector watchlist proposals (2026-05-30)

**Status:** PENDING_REVIEW — research only. NO orders, NO config changes, NO
watchlist.json edits made. Every item below requires **coordinator sign-off**
before any watchlist.json change (per CLAUDE.md hard rules).
**Mode:** off-peak research. **Date:** 2026-05-30.
**Owner:** coordinator (watchlist/scoring action) / quant-analyst (US-prime
scoring already run — see §3 — and any rolling-correlation follow-up).

**Context / thesis under evaluation:** User is long EUAD (European defense ETF)
profitably since the Nov-2024 US election. Thesis: US potentially reducing NATO
commitments / pivoting away from Europe → European nations forced to self-fund
re-armament → European defense names outperform regardless of US political
posture, with a Ukraine tactical-nuke tail as a near-term escalation catalyst.
**Current watchlist has zero defense coverage** — this proposal evaluates how to
add it within Alpaca's tradeability constraints.

> **HEADLINE FINDING (read first).** All six requested European single names
> (Rheinmetall, BAE, Thales, Leonardo, Saab, Kongsberg) trade in the US **only
> as OTC / pink-sheet ADRs** (RNMBY, BAESY, THLLY, FINMY, SAABY, KBGGY).
> **Alpaca does not allow opening new OTC positions**, and watchlist `_criteria`
> explicitly bans OTC. **None of the six are addable or tradeable on the paper
> account.** The cleanest — and essentially only — liquid, Alpaca-accessible,
> watchlist-eligible expression of the European-rearmament thesis is the
> **EUAD ETF** (Cboe BZX-listed), with **SHLD** (Global X Defense Tech, global
> mix) as a more-liquid complementary vehicle. The user's existing instrument
> (EUAD) is therefore the correct one; the question is whether to formalize it
> (plus US primes) on the watchlist.

---

### 1. EUAD analysis — is it the right vehicle?

| Field | Value |
|---|---|
| Name | Select STOXX Europe Aerospace & Defense ETF |
| Issuer | Tuttle Capital Management (Spinnaker ETF Series) |
| Listing | **Cboe BZX** → **Alpaca-tradeable ✓** (US-exchange-listed, not OTC) |
| Inception | 2024-10-22 (≈19 months of history) |
| Index | STOXX Europe Total Market Aerospace & Defense |
| AUM | ~$1.15B–$1.3B (sources differ; verify on issuer fact sheet) |
| Expense ratio | **0.50%** (one data feed shows 0.01% — that is a **glitch**; true ER is 0.50%) |
| Holdings | **~15 names, top-10 ≈ 94% of assets** (highly concentrated): Airbus, Rheinmetall, BAE, Thales, Leonardo, Saab, Rolls-Royce, Safran, Kongsberg |
| 2025 return | **≈ +72.5%** (boom year) |
| TTM | ≈ +19% |
| **2026 YTD** | **≈ –4%** |
| Last quarter | **≈ –15.5%** (consolidation / de-rating after the 2025 run) |

**Read:** EUAD is a *legitimate, liquid, Alpaca-accessible* pure-play on European
aero/defense and is **the right vehicle** given the OTC constraint on single
names. Caveats for the coordinator: (a) **concentration risk** — top-10 ≈ 94%, so
EUAD is effectively a basket of ~10 names (Rheinmetall + BAE dominate the thesis);
(b) **headline-reactive** — any ceasefire/budget-delay/procurement-slip pulls the
whole group; (c) it is **mid-consolidation in 2026** (–15.5% last quarter) after a
parabolic 2025, so it is *not* a momentum entry today. A Nov-2024 entry remains
deeply in profit even after the pullback.

**Holdings-weight discrepancy to verify:** one feed lists top holdings at only
~3.0–3.5% each (Rolls-Royce 3.46%, Leonardo 3.29%, Safran 3.21%, Rheinmetall
3.09%), which is **inconsistent** with "top-10 = 94%, 15 holdings." Coordinator
should pull the issuer fact sheet to confirm true weights before sizing — the
concentration assumption materially affects single-name (Rheinmetall) beta.

**Better / alternative vehicles:**
- **SHLD (Global X Defense Tech)** — global defense-tech, deliberately mixes US
  primes + the European names actually receiving new EU budget. +~15% YTD / +~49%
  TTM, 0.50% ER, **more liquid than EUAD**, US-listed → **Alpaca-OK**. Less "pure
  Europe" but smoother and captures the same rearmament wave. Strong complement.
- **WDEF (WisdomTree Europe Defence)** — less concentrated, wider breadth (UK 31% /
  France 28% / Germany 16%), but **tiny AUM/liquidity** and **US-listing status
  needs verification** before it could pass watchlist `_criteria` (min 500k ADV).
  Do not propose until liquidity confirmed.

---

### 2. European single names — scored, ranked, and tradeability-checked

**Critical column: every one fails the Alpaca / watchlist OTC ban.** Fundamentals
shown for thesis context only — none are executable on the paper account.

| Name | Local | US ADR | Alpaca? | Price / note | 2026 YTD* | Fwd P/E | Rev growth | Consensus |
|---|---|---|---|---|---|---|---|---|
| Rheinmetall | RHM.DE | **RNMBY (OTC)** | **NO** | €1,293 (off €2,008 52wH) | **down** (de-rating) | ~28x | +27%/yr 3yr fcst | **Strong Buy** (18B/3H/0S), PT €1,969 |
| BAE Systems | BA.L | **BAESY (OTC)** | **NO** | — | +16%* | ~21x | mid-single-digit | Buy (10B/6H/2S), PT 2,297 GBp |
| Thales | HO.PA | **THLLY (OTC)** | **NO** | — | +16%* | — | — | Buy-tilt |
| Leonardo | LDO.MI | **FINMY (OTC)** | **NO** | — | +13%* | — | — | Buy-tilt |
| Saab | SAAB-B.ST | **SAABY (OTC)** | **NO** | — | +13%* | — | — | Buy-tilt |
| Kongsberg | KOG.OL | **KBGGY (OTC)** | **NO** | — | +10%* | ~28x | — | Hold/Buy |

\* The +10% to +16% YTD figures are **stale (early-2025 dated)** in available
sources, not current 2026 YTD — and they **conflict** with the sector-level read
that the **Stoxx Europe Aero & Defence index is –1.2% YTD 2026**. Treat the
European single-name YTDs as *directionally "had a huge 2025, consolidating in
2026,"* not as precise current numbers. **Because none are tradeable, precise
single-name YTD/P/E is moot for execution** — exposure is obtained via EUAD/SHLD.

**Ranking for thesis purity (NOT for direct trading — informational):**
1. **Rheinmetall** — most direct Ukraine/ammunition/tank beneficiary; largest
   thesis beta; but most expensively valued and de-rating in 2026 (Q1 miss, +150%
   in 2025 / +400% 3yr already priced in). It is a top EUAD holding → owning EUAD
   = owning Rheinmetall beta without the OTC problem.
2. **BAE** — broadest, cheapest (fwd P/E ~21), steadiest; top EUAD holding.
3. Saab / Kongsberg — Nordic, high-growth, smaller weight.
4. Thales / Leonardo — electronics/radar & Italian; both in EUAD.

---

### 3. US defense primes — scored on the live 6-signal stack (quant-analyst)

Delegated to `quant-analyst` per CLAUDE.md. Source of truth:
`swing_trading_bot_v2.py` `SignalScorer.score_trending()`. Scratch:
`agents/scratch/defense_scorer_20260530.py`.

**Two documentation flags surfaced:**
- **Threshold:** live code is **`MIN_SCORE_TREND = 7.5`** (line 148), not the 7.80
  in CLAUDE.md. Dynamic `contrarian_threshold_bump()` / `execution_threshold_bump()`
  can raise it live — a 7.5–8.0 score may still be rejected. *Coordinator: confirm
  whether CLAUDE.md (7.80) or code (7.5) is canonical and reconcile.*
- **Signal count:** code implements **7 signals, max 11.0**, not "6-signal, 0–10."
  Doc lag, not a bug.

**Data caveat:** Stooq CSVs are **as-of 2026-05-22 (6-trading-day lag)**; today is
2026-05-30. GD's EMA gap is thin enough (1.14 pts) that its state may have changed
— **verify current price before any GD decision.**

| Component | LMT | RTX | NOC | GD |
|---|---|---|---|---|
| **Composite score** | **0.0** | **0.0** | **7.0** | **0.0** |
| Direction | none (EMA unaligned) | none (EMA unaligned) | **SELL** (bearish stack) | none (EMA unaligned) |
| Distance to 7.5 | –7.5 | –7.5 | –0.5 | –7.5 |
| Close (05-22) | $533 | $177 | $556 | $343 |
| RSI | 60.6 | 59.8 | 42.2 | 41.8 |
| ROC-63 | –18.9% | –12.0% | –23.4% | –1.3% |
| EMA20 vs EMA50 | below (gap 26.8 / 4.8%) | below (gap 6.4 / 3.5%) | bearish-aligned | **below by only 1.14 / 0.33%** |
| Triggered? | No | No | No (near short) | No |

**Ranking by proximity to a LONG trigger (the thesis direction):**
- **GD — closest to a long setup.** EMA20 is only 1.14 pts (0.33%) under EMA50; MACD
  histogram rising, ADX 34.6 aligned. BUT even on the EMA cross the projected score
  is ~6.5 (still < 7.5) — it also needs a volume surge (currently 0.49×) OR RSI > 45
  + ROC-63 turning positive. A 2–3 week rally would get there organically. **GD is
  the US name to monitor most closely.**
- **RTX — secondary watch.** 3.5% from EMA cross; MACD already bullish, ADX
  borderline; needs a multi-week move. 3–4 week horizon.
- **LMT — furthest.** Messiest EMA structure (EMA200 sandwiched); ~4.8% gap;
  3–6 weeks of upside needed despite RSI 60.6. (Note: web sources show LMT ≈ +30%
  YTD 2026 — the Stooq composite reads "unaligned" because LMT ran up earlier in
  2026 then pulled back into May, hence the negative ROC-63. Not a contradiction.)
- **NOC — DO NOT ADD for the long thesis.** Score 7.0 is a near-trigger **SHORT**
  (bearish EMA stack, ROC-63 –23.4%, ADX 70.6). Including NOC in a long
  rearmament watchlist would be thesis-contradictory. If anything it is a
  SWING-short candidate, separate from this thesis.

**GD one-line verdict:** worth adding to watchlist for monitoring (closest to a
long trigger of the four) — but expect it will *not* fire immediately without a
volume surge or RSI/ROC-63 recovery on top of the imminent EMA cross.

---

### 4. EUAD vs individual names — instrument-map recommendation & correlation

**For the geopolitical signal module's event→instrument map: use EUAD (primary)
+ SHLD (corroborator), NOT individual European names** — because the individual
names are not executable on Alpaca. Recommended mapping:
- Event node *"European rearmament / NATO 5% spend / US-NATO decoupling"* →
  **long EUAD** (1st-order European defense), **SHLD** as global-defense confirmer.
- Event node *"Ukraine escalation / tactical-nuke tail"* → **long EUAD** (purest
  European-rearmament expression); note this scenario would *also* spike US primes
  short-term, so it is not a clean Europe-only signal — EUAD remains the cleanest
  European leg.

**Correlation (qualitative — exact coefficient NOT computed this pass):**
- **EUAD ↔ Rheinmetall / BAE: very high.** EUAD *is* the basket; Rheinmetall and
  BAE are top holdings. Owning EUAD ≈ owning a diversified slice of exactly these
  names. (This is why single-name access is not needed for the thesis.)
- **EUAD ↔ US primes (LMT/RTX/NOC): positive but decoupling in 2026.** Both carry
  "defense beta," but the 2026 tape diverged hard — EUAD –4% YTD while LMT ≈ +30%,
  RTX ≈ +7%. Rolling correlation has been *falling* as Europe de-rates and US
  re-rates.
- **Follow-up for quant-analyst (if coordinator wants a number):** compute the
  trailing 60/120-day rolling correlation of EUAD daily returns vs (a) RNMBY/BAESY
  OTC ADR returns and (b) LMT / ITA, using EUAD's ~19-month history. Flag: EUAD has
  only existed since Oct-2024, so any long-window correlation is short-sample.

---

### 5. The Trump/Europe divergence thesis — does it help both, hurt US, or create a spread?

**Verdict: it is a structural *relative tilt toward Europe*, not a clean
US-hurt/Europe-help binary — and in 2026 the tape has temporarily run the
*opposite* way.**

- **Helps BOTH in absolute terms.** Trump's NATO-commitment reduction (Pentagon
  cutting ~⅓–½ of strategic-bomber/fighter/naval assets earmarked for NATO crisis
  response; Indo-Pacific/China pivot) is pushing allies to a **5% GDP** defense
  target by 2035 → total Western defense outlays rise → demand floor for *all*
  primes. US primes also retain the Pentagon budget + the China-facing Indo-Pacific
  reallocation.
- **But the *marginal* euro tilts to European suppliers.** Buy-European mandates
  are the crux of the user's thesis and they are **real**: the EU plan targets
  **55% of weapons purchases from European/Ukrainian makers by 2030**, and
  Germany's near-term procurement reportedly routes **only ~8% to US suppliers**
  (down from being one of Washington's biggest buyers). So **incremental European
  budget disproportionately accrues to the EUAD basket**, while US primes lean on
  Pentagon/FMS/Indo-Pacific. This *validates the user's long-Europe structural leg.*
- **Spread-trade opportunity? Yes in theory, but currently offside.** The clean
  expression of the thesis is **long EUAD (overweight European) vs US primes**.
  However, in 2026 the spread has gone the *wrong way for that pair* (EUAD –4%,
  LMT +30%) as Europe consolidates from an overbought 2025 and US primes re-rate
  from being laggards. A "long EUAD / short LMT" pair **today fights momentum**.
  Recommendation: hold the **long-EUAD core** (structural thesis intact), and only
  consider the *relative* overweight-Europe leg once the European consolidation
  shows signs of completing (EUAD basing / momentum turn) — do not chase the spread
  while US primes have momentum.
- **Tactical-nuke / US-supports-Russia tail:** most bullish for European names
  (forced self-sufficiency + sovereignty premium; EUAD is the vehicle), modest
  near-term lift for US primes too, with a *longer-term* risk to US primes' European
  FMS pipeline if buy-European hardens — partially offset by Indo-Pacific demand.

---

### PROPOSALS for coordinator (all require sign-off; nothing added)

1. **ADD `EUAD` to watchlist** — primary, Alpaca-tradeable European-rearmament
   expression; aligns with the user's existing position and fills the zero-defense
   coverage gap. **Layer: HOLD** (secular trend-following) as the core thesis
   vehicle; **SWING** secondarily — the –15.5% last-quarter pullback could set up a
   BB mean-reversion entry once it stops falling. Pre-add checks: confirm ADV ≥ 500k
   and pull issuer fact sheet to resolve the holdings-weight discrepancy (§1).
2. **ADD `SHLD` to watchlist** — more-liquid, global-defense complement that still
   captures European rearmament + US primes in one ticker. Layer: HOLD.
3. **ADD `GD` to watchlist (monitor)** — closest US prime to a long trigger; not
   firing yet (needs EMA cross + vol/RSI/ROC-63 confirmation). **Verify current
   price** (Stooq lag). Layer: SWING/HOLD on trigger.
4. **WATCH `RTX`** — secondary US watch (3–4 week horizon); add if/when EMA cross
   + momentum align.
5. **`LMT` — monitor only** for now (furthest from a long trigger on the stack
   despite a strong YTD; pulled back into May).
6. **`NOC` — DO NOT add for the long thesis.** Technically a near-trigger SHORT;
   route to the SWING-short workflow separately if desired, not to this thesis.
7. **DO NOT add** the six European single names (RNMBY/BAESY/THLLY/FINMY/SAABY/
   KBGGY) — **OTC, non-tradeable on Alpaca, banned by watchlist `_criteria`.**
   Exposure is obtained via EUAD/SHLD.
8. **Doc-debt for coordinator:** reconcile the **7.5 vs 7.80** threshold and the
   **6- vs 7-signal / 0–10 vs 0–11** descriptions between CLAUDE.md and
   `swing_trading_bot_v2.py`.
9. **Optional quant-analyst follow-up:** compute EUAD rolling correlation vs
   RNMBY/BAESY and LMT/ITA (§4) if a hard number is wanted for the instrument map.

**Sources:** [Cbonds — EUAD profile](https://cbonds.com/etf/231811/) ·
[etfdb — EUAD](https://etfdb.com/etf/EUAD/) ·
[247WallSt — European rearmament ETFs (EUAD/SHLD/WDEF)](https://247wallst.com/investing/2026/04/24/european-defense-rearmament-is-reshaping-markets-these-3-etfs-capture-the-shift/) ·
[CNBC — European defense stocks cooling (2026-05-30)](https://www.cnbc.com/2026/05/30/defense-stocks-consolidation-rheinmetall-saab-renk.html) ·
[Simply Wall St — Rheinmetall](https://simplywall.st/stocks/de/capital-goods/etr-rhm/rheinmetall-shares) ·
[Investing.com — BAESY ADR (OTC)](https://www.investing.com/equities/bae-systems-plc) ·
[Alpaca forum — no OTC/PINK support](https://forum.alpaca.markets/t/request-for-support-for-otc-pink-equities/4018) ·
[Courthouse News — €860B EU plan freezes out US contractors](https://courthousenews.com/europes-860-billion-defense-plan-freezes-out-us-contractors/) ·
[Fox News — Pentagon slashes NATO combat commitments](https://www.foxnews.com/politics/pentagon-slashes-nato-combat-commitments-trump-pushes-europe-defend-itself) ·
[TIKR — LMT +30% in 2026](https://www.tikr.com/blog/lockheed-martin-is-up-30-in-2026-heres-whats-driving-the-rally) ·
[NATO — 5% commitment](https://www.nato.int/en/what-we-do/introduction-to-nato/defence-expenditures-and-natos-5-commitment)

---
<!-- PENDING_REVIEW | DEFENSE SECTOR 2026-05-30 -->
_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T22:51:10.416218-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T22:51:10.415893-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T23:08:16.216987-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T23:08:16.216645-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T23:31:34.324647-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T23:31:34.324281-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T23:48:35.813551-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-30T23:48:35.813234-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T00:11:55.869828-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T00:11:55.869489-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T00:29:01.530133-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T00:29:01.529776-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T00:52:34.928225-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T00:52:34.927901-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T01:09:38.440313-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T01:09:38.439967-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T01:33:04.599823-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T01:33:04.599439-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T01:50:08.855891-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T01:50:08.855598-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T02:13:32.410289-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T02:13:32.409928-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T02:30:34.255439-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T02:30:34.255119-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T02:53:59.451265-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T02:53:59.450930-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T03:11:01.508709-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T03:11:01.508359-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T03:34:27.483908-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T03:34:27.483546-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T03:51:32.910244-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T03:51:32.909937-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T04:14:57.688378-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T04:14:57.688083-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T04:32:01.299189-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T04:32:01.298832-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T04:55:26.288805-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T04:55:26.288492-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T05:12:28.457418-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T05:12:28.457132-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T05:36:02.559021-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T05:36:02.558690-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T05:53:04.976687-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T05:53:04.976387-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.031 vs proxy=1.266, breach=60.5%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.578 vs proxy=0.366, breach=58.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.882 vs proxy=0.437, breach=101.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | HIGH PRIORITY | Schwab migration checklist 2026-05-31 -->
## PENDING_REVIEW — [HIGH PRIORITY] Schwab live migration checklist

**Status:** PENDING_REVIEW — coordinator sign-off required before ANY config or
live-order-path change (CLAUDE.md hard rule).
**Priority:** HIGH — gates the Alpaca paper → Schwab live transition.
**Date:** 2026-05-31
**Document:** [`docs/schwab_migration_checklist.md`](../docs/schwab_migration_checklist.md)

Comprehensive, code-grounded checklist for migrating from **Alpaca paper (~$100K)**
to **Schwab live (~$5K)**. Documentation only — no code changed. Covers: config
changes (the two-gate `BROKER_MODE`+`TRADING_MODE`, account-suffix tripwire,
hard-coded paper URLs), broker build-out, position sizing at 20x smaller scale,
Schwab-only features, the testing gate, and the cutover/rollback procedure.

**Coordinator must review these blocking findings before any go-live:**

1. **CRITICAL — `SchwabBroker` is missing ~10 methods the live bot calls every
   cycle** (`place_bracket_order`, `submit_oco_order`, `submit_stop_order`,
   `cancel_order_by_id`, `get_open_orders`, `get_filled_orders`,
   `wait_for_qty_available`, `get_option_contracts`, `submit_options_order`,
   `place_bracket_order_simple`). As written, `BROKER_MODE="LIVE"` would
   `AttributeError` on the first SWING entry. Migration is **not** a config flip.
2. **Options blocked live** — the `live_mode_blocked` guard in `options_broker.py`
   silently disables protective puts in LIVE, and the options client would route
   to **Alpaca live**, not Schwab. Decision needed: build Schwab options vs.
   scope phase-1 to equities-only.
3. **Sizing at $5K** — re-sync live equity (default seed is $750;
   `concentration_guard` fallback is **$100K**); the round-to-100-shares skip path
   and the 3% option-premium cap will reject most trades at $5K.
4. **Futures (GC/CL/ES/6J/6S)** — net-new build; full-size margins exceed the
   whole $5K account. Recommend deferring real futures, keeping ETF proxies.

**Owner:** coordinator (config / live-order sign-off). No action is authorized
from this document until the §5 testing gate passes and the §2 build is merged.

---
<!-- PENDING_REVIEW | 2026-05-31T22:12:26.036241-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T22:12:26.035956-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.086 vs proxy=1.266, breach=64.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.633 vs proxy=0.366, breach=73.1%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.906 vs proxy=0.437, breach=107.1%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T22:28:44.785299-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T22:28:44.785018-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.086 vs proxy=1.266, breach=64.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.633 vs proxy=0.366, breach=73.1%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.906 vs proxy=0.437, breach=107.1%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T22:53:02.056688-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T22:53:02.056319-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.086 vs proxy=1.266, breach=64.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.633 vs proxy=0.366, breach=73.1%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.906 vs proxy=0.437, breach=107.1%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T23:09:16.582592-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T23:09:16.582249-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.086 vs proxy=1.266, breach=64.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.633 vs proxy=0.366, breach=73.1%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.906 vs proxy=0.437, breach=107.1%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T23:33:29.626903-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T23:33:29.626628-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.086 vs proxy=1.266, breach=64.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.633 vs proxy=0.366, breach=73.1%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.906 vs proxy=0.437, breach=107.1%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-31T23:49:42.554872-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-05-31T23:49:42.554523-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.086 vs proxy=1.266, breach=64.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.633 vs proxy=0.366, breach=73.1%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.906 vs proxy=0.437, breach=107.1%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-01T00:13:55.051501-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-01T00:13:55.051149-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.086 vs proxy=1.266, breach=64.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.633 vs proxy=0.366, breach=73.1%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.906 vs proxy=0.437, breach=107.1%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-01T00:30:06.897066-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-01T00:30:06.896706-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.086 vs proxy=1.266, breach=64.8%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.633 vs proxy=0.366, breach=73.1%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.906 vs proxy=0.437, breach=107.1%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-01T00:54:16.602288-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-01T00:54:16.601985-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-01T01:10:32.929027-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-01T01:10:32.928747-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-01T01:34:45.436563-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-01T01:34:45.436217-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-01T01:50:56.916378-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-01T01:50:56.916008-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-01T02:15:07.568042-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-01T02:15:07.567481-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-01T02:31:18.050414-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-01T02:31:18.050058-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-01T02:56:17.966488-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-01T02:56:17.966166-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-01T03:12:35.194427-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-01T03:12:35.194081-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-01T03:37:00.692615-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-01T03:37:00.692281-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-01T03:53:15.992665-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-01T03:53:15.992373-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-01T04:17:47.769713-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-01T04:17:47.769363-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-01T04:34:04.863237-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-01T04:34:04.862881-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-01T04:58:32.819139-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-01T04:58:32.818853-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-01T05:14:52.697620-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-01T05:14:52.697260-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - analyst cluster (1 raises, max PT raise=78.6%)
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-01T05:39:26.878621-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-01T05:39:26.878270-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - analyst cluster (1 raises, max PT raise=78.6%)
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-01T05:55:44.529997-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-01T05:55:44.529676-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=131.0%, reddit=bearish_and_quiet)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=84.9%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - analyst cluster (1 raises, max PT raise=78.6%)
  - sentiment divergence (ytd=231.8%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.0%, reddit=bearish_and_quiet)
- **RKLB** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=88.8%, reddit=bearish_and_quiet)
- **SPCE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.2%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._
