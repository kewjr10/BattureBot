## $10K LIVE ACCOUNT CONSTRAINT MODEL

_Generated 2026-05-31 11:02 by `agents/scratch/sizing_10k_model.py` (research only -- no orders)._  
_Data: `data/*.csv` (Stooq, split-adj), latest bar/symbol. ATR(14) Wilder. Account=$10,000. Stop=2.0xATR. Notional cap=12%=$1,200 (current `position_size_pct`)._

**STATUS: PENDING_REVIEW** -- watchlist/sizing changes require coordinator sign-off.

### Headline

1. **The 12% notional cap ($1,200) binds before the risk budget on ALL 33 priced names.** At current prices you can never deploy enough notional to risk a full 2% per trade without breaching prudent concentration. Realized per-trade risk at the cap ranges **0.15%-1.44%** (median ~$62 ≈ 0.6%). The $10K book is **structurally under-risked vs. the $100K validation** -- the 1% vs 2.5% question is largely moot because neither is reachable for most names; the cap is the real sizer.
2. **The 100-share round-lot rule is dead at $10K.** Every name's 100-lot ($2,598-$107,979) exceeds the $1,200 cap. Must become a whole-share (odd-lot) rule.
3. **Fractional shares cannot rescue it.** Schwab Stock Slices are market-order-only (no resting stop), and the swing strategy is stop-based -- so high-priced names with coarse whole-share granularity must be **ETF-substituted**, not fractionalized.
4. **Options/hedging are unaffordable.** One put premium (~$100-400) = an entire position's risk budget. Disable single-name options/wheel until equity > ~$30K.

### 1. Per-symbol sizing matrix

`Max sh @cap` = whole shares the $1,200 cap allows. `Actual risk @cap` = that many shares x 2xATR (what you actually risk; note how far below $200/2% it sits).

| SYM | Price | ATR | ATR% | Risk/sh | Sh@1% | Sh@2.5% | Max sh @cap | Actual risk @cap | 100-lot $ | Verdict |
|-----|------:|----:|-----:|--------:|------:|--------:|------------:|-----------------:|----------:|:-------:|
| EQIX | 1079.79 | 21.20 | 2.0% | 42.41 | 2.4 | 5.9 | 1 | $42 (0.42%) | $107,979 | ETF-sub |
| LLY | 1065.00 | 30.18 | 2.8% | 60.37 | 1.7 | 4.1 | 1 | $60 (0.60%) | $106,500 | ETF-sub |
| GEV | 1038.74 | 44.43 | 4.3% | 88.87 | 1.1 | 2.8 | 1 | $89 (0.89%) | $103,874 | ETF-sub |
| GS | 996.73 | 25.43 | 2.5% | 50.87 | 2.0 | 4.9 | 1 | $51 (0.51%) | $99,673 | ETF-sub |
| MU | 751.00 | 47.41 | 6.3% | 94.82 | 1.1 | 2.6 | 1 | $95 (0.95%) | $75,100 | ETF-sub |
| SPY | 745.64 | 7.62 | 1.0% | 15.24 | 6.6 | 16.4 | 1 | $15 (0.15%) | $74,564 | ETF-sub |
| META | 610.26 | 15.34 | 2.5% | 30.68 | 3.3 | 8.1 | 1 | $31 (0.31%) | $61,026 | ETF-sub |
| AMD | 467.51 | 25.24 | 5.4% | 50.48 | 2.0 | 5.0 | 2 | $101 (1.01%) | $46,751 | ETF-sub |
| TSLA | 426.01 | 16.42 | 3.9% | 32.85 | 3.0 | 7.6 | 2 | $66 (0.66%) | $42,601 | ETF-sub |
| MSFT | 418.57 | 10.99 | 2.6% | 21.99 | 4.5 | 11.4 | 2 | $44 (0.44%) | $41,857 | ETF-sub |
| AVGO | 414.14 | 14.70 | 3.5% | 29.39 | 3.4 | 8.5 | 2 | $59 (0.59%) | $41,414 | ETF-sub |
| UNH | 388.47 | 9.24 | 2.4% | 18.47 | 5.4 | 13.5 | 3 | $55 (0.55%) | $38,847 | ETF-sub |
| GOOGL | 382.97 | 9.88 | 2.6% | 19.77 | 5.1 | 12.6 | 3 | $59 (0.59%) | $38,297 | ETF-sub |
| HD | 313.07 | 8.38 | 2.7% | 16.75 | 6.0 | 14.9 | 3 | $50 (0.50%) | $31,307 | ETF-sub |
| AAPL | 308.82 | 5.94 | 1.9% | 11.88 | 8.4 | 21.0 | 3 | $36 (0.36%) | $30,882 | ETF-sub |
| JPM | 306.38 | 6.01 | 2.0% | 12.02 | 8.3 | 20.8 | 3 | $36 (0.36%) | $30,638 | ETF-sub |
| CEG | 294.07 | 13.01 | 4.4% | 26.01 | 3.8 | 9.6 | 4 | $104 (1.04%) | $29,407 | keep |
| AMZN | 266.32 | 6.66 | 2.5% | 13.32 | 7.5 | 18.8 | 4 | $53 (0.53%) | $26,632 | keep |
| ADSK | 240.99 | 8.62 | 3.6% | 17.24 | 5.8 | 14.5 | 4 | $69 (0.69%) | $24,099 | keep |
| DDOG | 222.32 | 9.71 | 4.4% | 19.42 | 5.1 | 12.9 | 5 | $97 (0.97%) | $22,232 | keep |
| NVDA | 215.33 | 7.59 | 3.5% | 15.17 | 6.6 | 16.5 | 5 | $76 (0.76%) | $21,533 | keep |
| CVX | 191.43 | 4.66 | 2.4% | 9.32 | 10.7 | 26.8 | 6 | $56 (0.56%) | $19,143 | keep |
| XOM | 154.92 | 4.44 | 2.9% | 8.88 | 11.3 | 28.2 | 7 | $62 (0.62%) | $15,492 | keep |
| PLTR | 136.88 | 5.53 | 4.0% | 11.06 | 9.0 | 22.6 | 8 | $88 (0.88%) | $13,688 | keep |
| SBUX | 103.11 | 2.54 | 2.5% | 5.08 | 19.7 | 49.2 | 11 | $56 (0.56%) | $10,311 | keep |
| UAL | 99.96 | 4.36 | 4.4% | 8.73 | 11.5 | 28.7 | 12 | $105 (1.05%) | $9,996 | keep |
| DAL | 76.14 | 2.65 | 3.5% | 5.30 | 18.9 | 47.1 | 15 | $80 (0.80%) | $7,614 | keep |
| BAC | 51.80 | 1.08 | 2.1% | 2.15 | 46.5 | 116.3 | 23 | $49 (0.49%) | $5,180 | keep |
| NKE | 44.67 | 1.23 | 2.8% | 2.45 | 40.8 | 101.9 | 26 | $64 (0.64%) | $4,467 | keep |
| LUV | 40.86 | 1.63 | 4.0% | 3.27 | 30.6 | 76.5 | 29 | $95 (0.95%) | $4,086 | keep |
| SMCI | 35.58 | 2.19 | 6.1% | 4.37 | 22.9 | 57.2 | 33 | $144 (1.44%) | $3,558 | keep |
| CSGP | 33.95 | 1.59 | 4.7% | 3.18 | 31.5 | 78.7 | 35 | $111 (1.11%) | $3,395 | keep |
| CCL | 25.98 | 1.24 | 4.8% | 2.49 | 40.2 | 100.6 | 46 | $114 (1.14%) | $2,598 | keep |

**No local CSV (need a live quote before sizing):** XLF, XLE, XLV, SMH, QQQ, IWM, SNOW, IPAR, COTY, USO  
Note: 6 of these (XLF, XLE, XLV, SMH, QQQ, IWM) are exactly the low-priced ETF proxies recommended below -- they must be priced live, but as broad ETFs they are the *most* tradeable instruments at $10K (lower price, lower single-name risk).

### 2. What breaks at $10K

**(a) 100-share lots:** unaffordable for every name (see headline #2). Drop the rule.

**(b) Coarse-granularity names -> DROP / ETF-substitute.** The $1,200 cap allows only <= 3 whole shares, so risk moves in huge steps and the position is badly under-risked. Fractional can't fix this (no stop). Substitute the sector ETF:
  - EQIX ($1,080: 1 sh max, risk 0.42%) -> SPY
  - LLY ($1,065: 1 sh max, risk 0.60%) -> XLV
  - GEV ($1,039: 1 sh max, risk 0.89%) -> XLE
  - GS ($997: 1 sh max, risk 0.51%) -> XLF
  - MU ($751: 1 sh max, risk 0.95%) -> SMH
  - SPY ($746: 1 sh max, risk 0.15%) -> DROP
  - META ($610: 1 sh max, risk 0.31%) -> QQQ
  - AMD ($468: 2 sh max, risk 1.01%) -> SMH
  - TSLA ($426: 2 sh max, risk 0.66%) -> QQQ
  - MSFT ($419: 2 sh max, risk 0.44%) -> QQQ
  - AVGO ($414: 2 sh max, risk 0.59%) -> SMH
  - UNH ($388: 3 sh max, risk 0.55%) -> XLV
  - GOOGL ($383: 3 sh max, risk 0.59%) -> QQQ
  - HD ($313: 3 sh max, risk 0.50%) -> SPY
  - AAPL ($309: 3 sh max, risk 0.36%) -> QQQ
  - JPM ($306: 3 sh max, risk 0.36%) -> XLF

**(c) Position-cap-bound:** ALL priced names (cap < risk-budget shares). The 12% cap, not the 1%/2.5% risk budget, is the binding sizer everywhere.

**(d) Structurally under-risked (cap forces < 1% realized risk):** EQIX, LLY, GEV, GS, MU, SPY, META, TSLA, MSFT, AVGO, UNH, GOOGL, HD, AAPL, JPM, AMZN, ADSK, DDOG, NVDA, CVX, XOM, PLTR, SBUX, DAL, BAC, NKE, LUV (27/33 names).

**(e) Hedging / options budget.** A single equity put ~ $100-400 premium = the whole 1-2.5% risk budget of a position. The >20% concentration hedge rule is unworkable: you can't afford to hedge, so you must **cap concentration low enough that no hedge is needed**. CSPs need 100x strike collateral (a $30 name = $3,000 = 30% of the account; $200+ names impossible). Covered calls need 100 shares (> cap for every name). **Disable single-name options / wheel until equity > ~$30K.**

### 3. Recommended $10K position-sizing ruleset (PENDING_REVIEW)

Because the 12% cap already forces low per-trade risk, the small account does NOT need a low position count for safety -- aggregate risk stays modest even fully deployed. The real levers are share granularity, the dead round-lot rule, and no hedge.

- **Drop the 100-share round-lot rule** -> whole-share sizing: `shares = floor(min(risk_$/(2*ATR), 0.15*equity/price))`, rounded down.
- **No fractional shares on stopped entries** (Schwab Slices have no resting stop).
- **Raise the per-position cap 12% -> 15% ($1,500)** for the small account. This lets low-ATR%% names actually approach the risk target instead of sitting at 0.3-0.6%. Still modest single-name exposure.
- **Risk target 1.5% = $150** (not 2%). It is the highest target reachable for a meaningful share of names within a 15% cap; 2% would require >20%% concentration on typical 3%-ATR names. Allow up to 2.0% ($200) only for score>=9.0 entries.
- **Minimum position floor: $500 (5%).** Skip sub-$500 stubs -- granularity/rounding error dominates.
- **Max concurrent positions: 6** (down from 8). At ~15% each, 6 = ~90% deployed and ~3-5%% aggregate realized risk -- inside `max_portfolio_risk=0.06`. Going past 6 over-deploys a book you cannot hedge. `hold_max_positions=2`, `moonshot_max_positions=1`.
- **Hard 15% concentration cap, NO hedging** (replaces the >20% hedge trigger): prevent the exposure rather than insure it, since insurance is unaffordable.
- **Tilt the watchlist toward ETFs and sub-$150 names** so whole-share granularity is fine and single-name gap risk is diversified away (you can't hedge it).

### 4. Watchlist changes for a $10K account (PENDING_REVIEW)

**Keep (17 names -- >= 4 whole shares fit the cap, usable granularity):**
  - CEG, AMZN, ADSK, DDOG, NVDA, CVX, XOM, PLTR, SBUX, UAL, DAL, BAC, NKE, LUV, SMCI, CSGP, CCL

**Drop / replace with ETF proxy (16 coarse names):**
  - EQIX ($1,080) -> SPY
  - LLY ($1,065) -> XLV
  - GEV ($1,039) -> XLE
  - GS ($997) -> XLF
  - MU ($751) -> SMH
  - SPY ($746) -> DROP
  - META ($610) -> QQQ
  - AMD ($468) -> SMH
  - TSLA ($426) -> QQQ
  - MSFT ($419) -> QQQ
  - AVGO ($414) -> SMH
  - UNH ($388) -> XLV
  - GOOGL ($383) -> QQQ
  - HD ($313) -> SPY
  - AAPL ($309) -> QQQ
  - JPM ($306) -> XLF

**Add (priced live; the proxies that make a small account tradeable):** SMH (semis: NVDA/AMD/AVGO/MU/SMCI), QQQ or XLK (mega-cap tech: AAPL/MSFT/GOOGL/AMZN/META/TSLA), XLV (LLY/UNH), XLF (JPM/GS/BAC), XLE (XOM/CVX/CEG/GEV). XLF/XLE/XLV/SMH/QQQ/IWM are already in the watchlist but have no local CSV -- price them live before sizing.

### 5. Deliverable: `config_10k.py` (written to repo root; NOT wired; PENDING_REVIEW)

Keeps every % rule from `config.py`, adds dollar floors and small-account caps. Swap for `config.py` on Schwab migration ONLY after coordinator sign-off.
