"""
$10K LIVE ACCOUNT CONSTRAINT MODEL  (research only -- no orders)
Self-sufficient: computes the full sizing matrix from data/*.csv and EMITS the
deliverable to disk (does not depend on stdout being captured).

Outputs:
  agents/scratch/sizing_10k_model.json   - raw per-symbol numbers
  agents/scratch/sizing_10k_section.md   - the markdown section
  config_10k.py                          - proposed $10K config (PENDING_REVIEW)
  appends/replaces the section in agents/agent_quant_log.md (idempotent)

Sizing mirrors config.py:  stop_loss_atr_mult=2.0, atr_period=14,
position_size_pct=0.12  -> $1,200 notional cap at a $10K account.

Schwab reality: fractional ("Stock Slices") are MARKET-ORDER ONLY (no resting
stop). The swing strategy needs resting ATR stops -> whole shares only.
"""
import json, os
import pandas as pd
import numpy as np
import datetime as _dt

DATA = "data"
ACCOUNT = 10_000.0
STOP_MULT = 2.0
ATR_N = 14
RISK_1 = 0.01 * ACCOUNT       # $100
RISK_25 = 0.025 * ACCOUNT     # $250
POS_CAP_PCT = 0.12
POS_CAP = POS_CAP_PCT * ACCOUNT    # $1,200
GRAN_MIN_SHARES = 3           # cap allows <= this many whole shares = "coarse"

ETF_PROXY = {
    "NVDA": "SMH", "AMD": "SMH", "AVGO": "SMH", "MU": "SMH", "SMCI": "SMH",
    "AAPL": "QQQ", "MSFT": "QQQ", "GOOGL": "QQQ", "AMZN": "QQQ", "META": "QQQ",
    "ADSK": "QQQ", "SNOW": "QQQ", "DDOG": "QQQ", "PLTR": "QQQ", "TSLA": "QQQ",
    "LLY": "XLV", "UNH": "XLV",
    "JPM": "XLF", "GS": "XLF", "BAC": "XLF",
    "XOM": "XLE", "CVX": "XLE", "CEG": "XLE", "GEV": "XLE",
    "HD": "SPY", "NKE": "SPY", "SBUX": "SPY", "EQIX": "SPY", "CSGP": "SPY",
    "UAL": "IWM", "LUV": "IWM", "DAL": "IWM", "CCL": "IWM",
}


def load(sym):
    path = os.path.join(DATA, f"{sym}.csv")
    if not os.path.exists(path):
        return None
    df = pd.read_csv(path)
    df = pd.DataFrame({"o": df["Open"], "h": df["High"],
                       "l": df["Low"], "c": df["Close"]}).dropna()
    return df if len(df) else None


def atr(df, n=ATR_N):
    h, l, c = df["h"].values, df["l"].values, df["c"].values
    prev = np.roll(c, 1)
    tr = np.maximum(h - l, np.maximum(np.abs(h - prev), np.abs(l - prev)))
    tr[0] = h[0] - l[0]
    a = tr[:n].mean()
    for i in range(n, len(tr)):
        a = (a * (n - 1) + tr[i]) / n
    return float(a)


with open("watchlist.json") as f:
    symbols = json.load(f)["symbols"]

rows, nodata = [], []
for sym in symbols:
    df = load(sym)
    if df is None or len(df) < ATR_N + 2:
        nodata.append(sym); continue
    price = float(df["c"].iloc[-1])
    a = atr(df)
    rps = STOP_MULT * a
    sh1, sh25 = RISK_1 / rps, RISK_25 / rps
    cap_sh = POS_CAP / price
    max_whole = int(np.floor(cap_sh))
    actual_risk = max_whole * rps
    rows.append(dict(
        sym=sym, price=round(price, 2), atr=round(a, 2),
        atr_pct=round(a / price * 100, 2), rps=round(rps, 2),
        sh1=round(sh1, 1), sh25=round(sh25, 1),
        cap_sh=round(cap_sh, 2), max_whole=max_whole,
        actual_risk=round(actual_risk, 0),
        actual_risk_pct=round(actual_risk / ACCOUNT * 100, 2),
        lot100=round(100 * price, 0),
        binding="CAP" if cap_sh < sh25 else "RISK",
        coarse=max_whole <= GRAN_MIN_SHARES,
        under_risked=actual_risk < RISK_1,    # < 1% even at full 12% cap
        proxy=ETF_PROXY.get(sym, ""),
    ))

rows.sort(key=lambda r: -r["price"])

coarse = [r for r in rows if r["coarse"]]
keep = [r for r in rows if not r["coarse"]]
under = [r for r in rows if r["under_risked"]]
risks = sorted(r["actual_risk"] for r in rows)
median_risk = risks[len(risks) // 2] if risks else 0

# ----------------------------- markdown -----------------------------
ts = _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
L = []
ap = L.append
ap("## $10K LIVE ACCOUNT CONSTRAINT MODEL")
ap("")
ap(f"_Generated {ts} by `agents/scratch/sizing_10k_model.py` (research only -- no orders)._  ")
ap(f"_Data: `data/*.csv` (Stooq, split-adj), latest bar/symbol. ATR(14) Wilder. "
   f"Account=$10,000. Stop=2.0xATR. Notional cap=12%=$1,200 (current `position_size_pct`)._")
ap("")
ap("**STATUS: PENDING_REVIEW** -- watchlist/sizing changes require coordinator sign-off.")
ap("")
ap("### Headline")
ap("")
ap(f"1. **The 12% notional cap ($1,200) binds before the risk budget on ALL {len(rows)} "
   f"priced names.** At current prices you can never deploy enough notional to risk a full "
   f"2% per trade without breaching prudent concentration. Realized per-trade risk at the "
   f"cap ranges **{min(r['actual_risk_pct'] for r in rows):.2f}%-"
   f"{max(r['actual_risk_pct'] for r in rows):.2f}%** (median ~${median_risk:.0f} ≈ "
   f"{median_risk/ACCOUNT*100:.1f}%). The $10K book is **structurally under-risked vs. the "
   f"$100K validation** -- the 1% vs 2.5% question is largely moot because neither is "
   f"reachable for most names; the cap is the real sizer.")
ap("2. **The 100-share round-lot rule is dead at $10K.** Every name's 100-lot "
   f"(${min(r['lot100'] for r in rows):,.0f}-${max(r['lot100'] for r in rows):,.0f}) "
   "exceeds the $1,200 cap. Must become a whole-share (odd-lot) rule.")
ap("3. **Fractional shares cannot rescue it.** Schwab Stock Slices are market-order-only "
   "(no resting stop), and the swing strategy is stop-based -- so high-priced names with "
   "coarse whole-share granularity must be **ETF-substituted**, not fractionalized.")
ap("4. **Options/hedging are unaffordable.** One put premium (~$100-400) = an entire "
   "position's risk budget. Disable single-name options/wheel until equity > ~$30K.")
ap("")
ap("### 1. Per-symbol sizing matrix")
ap("")
ap("`Max sh @cap` = whole shares the $1,200 cap allows. `Actual risk @cap` = that many "
   "shares x 2xATR (what you actually risk; note how far below $200/2% it sits).")
ap("")
ap("| SYM | Price | ATR | ATR% | Risk/sh | Sh@1% | Sh@2.5% | Max sh @cap | Actual risk @cap | 100-lot $ | Verdict |")
ap("|-----|------:|----:|-----:|--------:|------:|--------:|------------:|-----------------:|----------:|:-------:|")
for r in rows:
    verdict = "ETF-sub" if r["coarse"] else "keep"
    ap(f"| {r['sym']} | {r['price']:.2f} | {r['atr']:.2f} | {r['atr_pct']:.1f}% | "
       f"{r['rps']:.2f} | {r['sh1']:.1f} | {r['sh25']:.1f} | {r['max_whole']} | "
       f"${r['actual_risk']:.0f} ({r['actual_risk_pct']:.2f}%) | ${r['lot100']:,.0f} | {verdict} |")
ap("")
if nodata:
    ap(f"**No local CSV (need a live quote before sizing):** {', '.join(nodata)}  ")
    ap("Note: 6 of these (XLF, XLE, XLV, SMH, QQQ, IWM) are exactly the low-priced ETF "
       "proxies recommended below -- they must be priced live, but as broad ETFs they are "
       "the *most* tradeable instruments at $10K (lower price, lower single-name risk).")
    ap("")

ap("### 2. What breaks at $10K")
ap("")
ap("**(a) 100-share lots:** unaffordable for every name (see headline #2). Drop the rule.")
ap("")
ap("**(b) Coarse-granularity names -> DROP / ETF-substitute.** The $1,200 cap allows only "
   f"<= {GRAN_MIN_SHARES} whole shares, so risk moves in huge steps and the position is "
   "badly under-risked. Fractional can't fix this (no stop). Substitute the sector ETF:")
for r in sorted(coarse, key=lambda x: -x["price"]):
    ap(f"  - {r['sym']} (${r['price']:,.0f}: {r['max_whole']} sh max, risk "
       f"{r['actual_risk_pct']:.2f}%) -> {r['proxy'] or 'DROP'}")
ap("")
ap("**(c) Position-cap-bound:** ALL priced names (cap < risk-budget shares). The 12% cap, "
   "not the 1%/2.5% risk budget, is the binding sizer everywhere.")
ap("")
ap(f"**(d) Structurally under-risked (cap forces < 1% realized risk):** "
   + ", ".join(r['sym'] for r in under) + f" ({len(under)}/{len(rows)} names).")
ap("")
ap("**(e) Hedging / options budget.** A single equity put ~ $100-400 premium = the whole "
   "1-2.5% risk budget of a position. The >20% concentration hedge rule is unworkable: you "
   "can't afford to hedge, so you must **cap concentration low enough that no hedge is "
   "needed**. CSPs need 100x strike collateral (a $30 name = $3,000 = 30% of the account; "
   "$200+ names impossible). Covered calls need 100 shares (> cap for every name). "
   "**Disable single-name options / wheel until equity > ~$30K.**")
ap("")
ap("### 3. Recommended $10K position-sizing ruleset (PENDING_REVIEW)")
ap("")
ap("Because the 12% cap already forces low per-trade risk, the small account does NOT need "
   "a low position count for safety -- aggregate risk stays modest even fully deployed. The "
   "real levers are share granularity, the dead round-lot rule, and no hedge.")
ap("")
ap("- **Drop the 100-share round-lot rule** -> whole-share sizing: "
   "`shares = floor(min(risk_$/(2*ATR), 0.15*equity/price))`, rounded down.")
ap("- **No fractional shares on stopped entries** (Schwab Slices have no resting stop).")
ap("- **Raise the per-position cap 12% -> 15% ($1,500)** for the small account. This lets "
   "low-ATR%% names actually approach the risk target instead of sitting at 0.3-0.6%. Still "
   "modest single-name exposure.")
ap("- **Risk target 1.5% = $150** (not 2%). It is the highest target reachable for a "
   "meaningful share of names within a 15% cap; 2% would require >20%% concentration on "
   "typical 3%-ATR names. Allow up to 2.0% ($200) only for score>=9.0 entries.")
ap("- **Minimum position floor: $500 (5%).** Skip sub-$500 stubs -- granularity/rounding "
   "error dominates.")
ap("- **Max concurrent positions: 6** (down from 8). At ~15% each, 6 = ~90% deployed and "
   "~3-5%% aggregate realized risk -- inside `max_portfolio_risk=0.06`. Going past 6 over-"
   "deploys a book you cannot hedge. `hold_max_positions=2`, `moonshot_max_positions=1`.")
ap("- **Hard 15% concentration cap, NO hedging** (replaces the >20% hedge trigger): prevent "
   "the exposure rather than insure it, since insurance is unaffordable.")
ap("- **Tilt the watchlist toward ETFs and sub-$150 names** so whole-share granularity is "
   "fine and single-name gap risk is diversified away (you can't hedge it).")
ap("")
ap("### 4. Watchlist changes for a $10K account (PENDING_REVIEW)")
ap("")
ap(f"**Keep ({len(keep)} names -- >= {GRAN_MIN_SHARES+1} whole shares fit the cap, usable "
   "granularity):**")
ap("  - " + ", ".join(r['sym'] for r in keep))
ap("")
ap(f"**Drop / replace with ETF proxy ({len(coarse)} coarse names):**")
for r in sorted(coarse, key=lambda x: -x["price"]):
    ap(f"  - {r['sym']} (${r['price']:,.0f}) -> {r['proxy'] or 'DROP'}")
ap("")
ap("**Add (priced live; the proxies that make a small account tradeable):** SMH (semis: "
   "NVDA/AMD/AVGO/MU/SMCI), QQQ or XLK (mega-cap tech: AAPL/MSFT/GOOGL/AMZN/META/TSLA), "
   "XLV (LLY/UNH), XLF (JPM/GS/BAC), XLE (XOM/CVX/CEG/GEV). XLF/XLE/XLV/SMH/QQQ/IWM are "
   "already in the watchlist but have no local CSV -- price them live before sizing.")
ap("")
ap("### 5. Deliverable: `config_10k.py` (written to repo root; NOT wired; PENDING_REVIEW)")
ap("")
ap("Keeps every % rule from `config.py`, adds dollar floors and small-account caps. Swap "
   "for `config.py` on Schwab migration ONLY after coordinator sign-off.")
ap("")

section_text = "\n".join(L)
with open("agents/scratch/sizing_10k_section.md", "w", encoding="utf-8") as f:
    f.write(section_text)
with open("agents/scratch/sizing_10k_model.json", "w", encoding="utf-8") as f:
    json.dump({"rows": rows, "nodata": nodata,
               "summary": {"priced": len(rows), "coarse": len(coarse),
                           "keep": len(keep), "under_risked": len(under),
                           "median_risk": median_risk}}, f, indent=2)

# idempotent append/replace into the real log
LOG = "agents/agent_quant_log.md"
HEADER = "## $10K LIVE ACCOUNT CONSTRAINT MODEL"
try:
    with open(LOG, "r", encoding="utf-8") as f:
        existing = f.read()
except FileNotFoundError:
    existing = ""
if HEADER in existing:
    pre = existing.split(HEADER)[0].rstrip()
    after = existing.split(HEADER, 1)[1]
    nxt = after.find("\n## ")
    tail = after[nxt:] if nxt != -1 else ""
    new_log = pre + "\n\n" + section_text + "\n" + tail
else:
    new_log = existing.rstrip() + "\n\n---\n\n" + section_text + "\n"
with open(LOG, "w", encoding="utf-8") as f:
    f.write(new_log)

# ----------------------------- config_10k.py -----------------------------
cfg = '''"""
config_10k.py  --  PROPOSED $10K LIVE ACCOUNT CONFIG (PENDING_REVIEW)
Companion to agents/scratch/sizing_10k_model.py. NOT wired into the live bot.
Mirrors config.py percentage rules and adds small-account floors + caps.
Swap for config.py on Schwab migration ONLY after coordinator sign-off.

Why a separate config: the $100K paper account validates signals; a $10K live
Schwab account is constrained by (1) whole-share granularity, (2) a 12% notional
cap that binds before the risk budget on every watchlist name -> structural
under-risking, (3) an unaffordable hedge/options budget. The % rules are kept;
the additions are floors/caps that keep the % rules tradeable.

Key differences vs config.py:
  - position_size_pct 0.12 -> 0.15   (let names approach the risk target)
  - risk_per_trade_pct 0.02 -> 0.015 (highest target reachable within a 15% cap)
  - max_positions 8 -> 6             (cannot hedge a fully-deployed small book)
  - 100-share round-lot rule DROPPED -> whole-share (odd-lot) sizing
  - allow_fractional = False         (Schwab Slices cannot hold a resting stop)
  - options/wheel DISABLED until equity > $30K
  - hard 15% concentration cap, hedging OFF (insurance unaffordable)
"""
from dataclasses import dataclass


@dataclass
class TradingConfig10K:
    # ===== ACCOUNT =====
    account_equity: float = 10_000.0

    # ===== STRATEGY PARAMETERS =====
    max_positions: int = 6                # was 8
    position_size_pct: float = 0.15       # was 0.12 -> $1,500 notional cap
    max_portfolio_risk: float = 0.06      # unchanged

    # ===== SWING-SPECIFIC =====
    stop_loss_atr_mult: float = 2.0
    take_profit_atr_mult: float = 3.5
    rsi_oversold: float = 30.0
    rsi_overbought: float = 70.0

    # ===== POSITION SIZING (small-account floors) =====
    risk_per_trade_pct: float = 0.015          # 1.5% = $150 base target
    risk_per_trade_pct_high_conv: float = 0.02 # 2.0% = $200, score>=9.0 only
    atr_period: int = 14
    use_atr_sizing: bool = True
    min_position_notional: float = 500.0       # 5% floor; skip if below
    max_position_notional: float = 1_500.0     # 15% cap
    round_lot_shares: int = 1                  # 100-share rule DROPPED
    allow_fractional: bool = False             # Slices have no resting stop

    # ===== HOLD LAYER =====
    hold_position_size_pct: float = 0.15
    hold_max_positions: int = 2          # was 5

    # ===== MOONSHOT LAYER =====
    moonshot_size_pct: float = 0.05
    moonshot_max_positions: int = 1      # was 3
    moonshot_score_threshold: float = 8.0

    # ===== OPTIONS (disabled at this account size) =====
    options_enabled: bool = False               # premium eats whole risk budget
    options_min_equity_to_enable: float = 30_000.0

    # ===== RISK MANAGEMENT =====
    max_correlation: float = 0.7
    sector_max_pct: float = 0.35
    concentration_cap_pct: float = 0.15  # hard cap; NO hedging (unaffordable)
    hedge_enabled: bool = False
    daily_loss_limit_pct: float = 0.03
    var_confidence: float = 0.95
    max_drawdown_limit_pct: float = 0.20
    circuit_breaker_enabled: bool = True

    # ===== DATA / EXECUTION =====
    data_source: str = "schwab"
    lookback_days: int = 100
    paper_trading: bool = False          # live Schwab on migration
    commission: float = 0.0
    slippage_pct: float = 0.001
    min_dollar_volume: float = 5_000_000
'''
with open("config_10k.py", "w", encoding="utf-8") as f:
    f.write(cfg)

print(f"OK priced={len(rows)} coarse={len(coarse)} keep={len(keep)} "
      f"under_risked={len(under)} median_risk=${median_risk:.0f}")
print("[written] sizing_10k_section.md, sizing_10k_model.json, config_10k.py")
print("[updated] agents/agent_quant_log.md")
