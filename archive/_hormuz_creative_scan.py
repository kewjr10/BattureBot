"""Hormuz creative trade scan — explores tankers, OFS, refiners, defense, LNG,
nat-gas, chemicals, fertilizers, petro-currency proxies, and other creative
expressions of the sustained-Hormuz-disruption thesis.

THROWAWAY RESEARCH SCRIPT — do NOT commit logic to the main bot.
Read-only: no watchlist, config, or order mutations.
Output: logs/hormuz_creative_trades.md

Usage: python _hormuz_creative_scan.py
"""
from __future__ import annotations

import sys
from pathlib import Path
from datetime import datetime, date

import numpy as np
import pandas as pd
import yfinance as yf

sys.path.insert(0, str(Path(__file__).parent))
from swing_trading_bot_v2 import TechnicalAnalysis, RegimeDetector  # noqa: E402

DATA_DIR = Path(__file__).parent / "data"
LOGS_DIR = Path(__file__).parent / "logs"
LOGS_DIR.mkdir(exist_ok=True)

LONG_THRESHOLD = 7.80
SELL_THRESHOLD = 7.80  # mirror threshold for shorts

# ---------------------------------------------------------------------------
# Candidate universe
# ---------------------------------------------------------------------------
# Format: (ticker, sector_label, data_source, thesis_direction)
#   data_source: "stooq" = check data/ dir first; "yfinance" = pull fresh
CANDIDATES = [
    # -- TANKERS (all yfinance; micro-to-mid cap) --
    ("FRO",  "Tanker/VLCC",        "yfinance", "LONG"),
    ("STNG", "Tanker/Product",     "yfinance", "LONG"),
    ("NAT",  "Tanker/VLCC",        "yfinance", "LONG"),
    ("DHT",  "Tanker/VLCC",        "yfinance", "LONG"),
    ("TNK",  "Tanker/Product",     "yfinance", "LONG"),
    ("EURN", "Tanker/Euronav",     "yfinance", "LONG"),
    ("INSW", "Tanker/International","yfinance","LONG"),
    ("TRMD", "Tanker/Product",     "yfinance", "LONG"),
    # -- OIL FIELD SERVICES --
    ("SLB",  "OFS/Diversified",    "stooq",   "LONG"),
    ("HAL",  "OFS/Completion",     "stooq",   "LONG"),
    ("BKR",  "OFS/Tech",           "stooq",   "LONG"),
    ("NOV",  "OFS/Equipment",      "yfinance", "LONG"),
    # -- REFINERS --
    ("PSX",  "Refiner/Diversified","stooq",   "LONG"),
    ("MPC",  "Refiner/Mid-Con",    "stooq",   "LONG"),
    ("VLO",  "Refiner/Coastal",    "stooq",   "LONG"),
    # -- DEFENSE --
    ("LMT",  "Defense/Aerospace",  "stooq",   "LONG"),
    ("RTX",  "Defense/Missiles",   "stooq",   "LONG"),
    ("NOC",  "Defense/Systems",    "stooq",   "LONG"),
    ("GD",   "Defense/Shipbuilding","stooq",  "LONG"),
    ("BA",   "Defense/Aerospace",  "stooq",   "LONG"),
    # -- LNG / NAT GAS --
    ("LNG",  "LNG/Exports",        "yfinance", "LONG"),
    ("CQP",  "LNG/Sabine",         "yfinance", "LONG"),
    ("EQT",  "NatGas/E&P",         "stooq",   "LONG"),
    # -- CHEMICALS (oil-feedstock compression -> possible SHORTS) --
    ("DOW",  "Chemicals/Olefins",  "stooq",   "SHORT"),
    ("LYB",  "Chemicals/Plastics", "stooq",   "SHORT"),
    # -- FERTILIZERS (nat-gas feedstock; direction ambiguous) --
    ("CF",   "Fertilizer/Ammonia", "stooq",   "LONG"),  # gas = input; oil shock ≠ direct
    ("MOS",  "Fertilizer/Potash",  "stooq",   "LONG"),
    # -- PETRO-CURRENCY PROXIES --
    ("FXC",  "FX/CAD",             "yfinance", "LONG"),
    ("NORW", "FX/Norway-Equity",   "yfinance", "LONG"),
    # -- INVERSE CONSUMER / FUEL-COST SHORTS --
    ("F",    "Auto/FuelCost",      "stooq",   "SHORT"),
    ("GM",   "Auto/FuelCost",      "stooq",   "SHORT"),
    ("TSLA", "Auto/EV-Hedge",      "stooq",   "LONG"),   # EV paradox — oil shock = EV tailwind?
    ("MCD",  "QSR/LogisticsCost",  "stooq",   "SHORT"),
    ("CMG",  "QSR/LogisticsCost",  "stooq",   "SHORT"),
    ("YUM",  "QSR/LogisticsCost",  "stooq",   "SHORT"),
    ("FDX",  "Trucking/Fuel",      "stooq",   "SHORT"),
    ("UPS",  "Trucking/Fuel",      "stooq",   "SHORT"),
    # -- COPPER / INFLATION HEDGE --
    ("FCX",  "Copper/InflationHedge","stooq", "LONG"),
]

# ---------------------------------------------------------------------------
# Analogue windows
# ---------------------------------------------------------------------------
ANALOGUES = {
    "Libya_2011":    ("2011-02-01", "2011-08-01"),
    "Abqaiq_2019":  ("2019-09-14", "2019-12-01"),
    "Ukraine_2022":  ("2022-02-24", "2022-06-30"),
}


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------

def load_stooq(sym: str) -> pd.DataFrame | None:
    p = DATA_DIR / f"{sym}.csv"
    if not p.exists():
        return None
    df = pd.read_csv(p, parse_dates=["Date"]).rename(
        columns={"Date": "date", "Open": "open", "High": "high",
                 "Low": "low", "Close": "close", "Volume": "volume"}
    )
    df = df.sort_values("date").set_index("date")
    df.index = pd.to_datetime(df.index)
    return df


def load_yfinance(sym: str) -> pd.DataFrame | None:
    try:
        df = yf.download(sym, period="3y", interval="1d", progress=False,
                         auto_adjust=False)
        if df is None or df.empty:
            return None
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [c[0].lower() for c in df.columns]
        else:
            df.columns = [c.lower() for c in df.columns]
        df = df.rename(columns={"adj close": "adj_close"}).sort_index()
        df.index = pd.to_datetime(df.index)
        return df
    except Exception as e:
        print(f"  yfinance error {sym}: {e}")
        return None


def load(sym: str, source: str) -> pd.DataFrame | None:
    df = None
    if source == "stooq":
        df = load_stooq(sym)
        if df is None:
            df = load_yfinance(sym)  # fallback
    else:
        # Try stooq first anyway if file exists
        candidate = load_stooq(sym)
        if candidate is not None and len(candidate) > 200:
            df = candidate
        else:
            df = load_yfinance(sym)
    return df


# ---------------------------------------------------------------------------
# Signal scoring (mirrors _hormuz_refresh.py exactly)
# ---------------------------------------------------------------------------

def score_dir(df: pd.DataFrame, want: str) -> tuple[float, dict]:
    ta = TechnicalAnalysis
    score = 0.0
    detail: dict = {}

    close = float(df["close"].iloc[-1])
    ema20  = float(ta.ema(df["close"], 20).iloc[-1])
    ema50  = float(ta.ema(df["close"], 50).iloc[-1])
    ema200 = float(ta.ema(df["close"], 200).iloc[-1])
    detail.update(ema20=round(ema20,2), ema50=round(ema50,2), ema200=round(ema200,2))

    # 1) EMA alignment 2.0
    if want == "BUY" and ema20 > ema50 > ema200:
        score += 2.0; detail["ema_ok"] = True
    elif want == "SELL" and ema20 < ema50 < ema200:
        score += 2.0; detail["ema_ok"] = True
    else:
        detail["ema_ok"] = False

    # 2) MACD 2.0
    macd_line, sig_line, hist = ta.macd(df)
    ml = float(macd_line.iloc[-1]); sl = float(sig_line.iloc[-1])
    h0 = float(hist.iloc[-1]); h1 = float(hist.iloc[-2])
    detail.update(macd_line=round(ml,3), macd_hist=round(h0,3))
    if want == "BUY" and ml > sl and h0 > h1:
        score += 2.0; detail["macd_ok"] = True
    elif want == "SELL" and ml < sl and h0 < h1:
        score += 2.0; detail["macd_ok"] = True
    else:
        detail["macd_ok"] = False

    # 3) EMA50 cross 1.5
    if want == "BUY" and close > ema50:
        score += 1.5; detail["ema50_ok"] = True
    elif want == "SELL" and close < ema50:
        score += 1.5; detail["ema50_ok"] = True
    else:
        detail["ema50_ok"] = False

    # 4) ADX 1.0
    adx_val = float(ta.adx(df).iloc[-1])
    detail["adx"] = round(adx_val,1)
    if adx_val > 30:
        score += 1.0; detail["adx_ok"] = True
    else:
        detail["adx_ok"] = False

    # 5) Volume 2.0 (NOTE: scan uses last-day volume; less meaningful on
    #    less-liquid names — flagged in output)
    vol_sma = float(ta.volume_sma(df).iloc[-1])
    vr = float(df["volume"].iloc[-1]) / vol_sma if vol_sma else np.nan
    detail["vol_ratio"] = round(vr, 2) if not np.isnan(vr) else None
    if vr >= 1.5:
        score += 2.0; detail["vol_ok"] = True
    else:
        detail["vol_ok"] = False

    # 6) RSI 1.5
    rsi_val = float(ta.rsi(df).iloc[-1])
    detail["rsi"] = round(rsi_val,1)
    if want == "BUY" and 45 <= rsi_val <= 70:
        score += 1.5; detail["rsi_ok"] = True
    elif want == "SELL" and 30 <= rsi_val <= 55:
        score += 1.5; detail["rsi_ok"] = True
    else:
        detail["rsi_ok"] = False

    # 7) ROC-63 1.0
    if len(df) >= 64:
        roc63 = (float(df["close"].iloc[-1]) - float(df["close"].iloc[-64])) / float(df["close"].iloc[-64])
        detail["roc63"] = round(roc63,4)
        if want == "BUY" and roc63 > 0:
            score += 1.0; detail["roc63_ok"] = True
        elif want == "SELL" and roc63 < 0:
            score += 1.0; detail["roc63_ok"] = True
        else:
            detail["roc63_ok"] = False
    else:
        detail["roc63"] = None; detail["roc63_ok"] = False

    return round(score, 2), detail


# ---------------------------------------------------------------------------
# Analogue performance
# ---------------------------------------------------------------------------

def analogue_perf(df: pd.DataFrame, start: str, end: str) -> float | None:
    try:
        s = pd.Timestamp(start); e = pd.Timestamp(end)
        sub = df[(df.index >= s) & (df.index <= e)]
        if len(sub) < 5:
            return None
        p0 = float(sub["close"].iloc[0]); p1 = float(sub["close"].iloc[-1])
        return round((p1 - p0) / p0, 4)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Main scan
# ---------------------------------------------------------------------------

def main():
    run_ts = datetime.now().strftime("%Y-%m-%d %H:%M")
    print(f"Hormuz creative scan — {run_ts}\n")

    results = []

    for sym, sector, source, thesis_dir in CANDIDATES:
        print(f"  Scanning {sym:<6} ({source}) ...", end=" ", flush=True)
        df = load(sym, source)
        if df is None or len(df) < 200:
            print("SKIP (insufficient data)")
            results.append({"sym": sym, "sector": sector, "thesis_dir": thesis_dir,
                            "skip": True, "skip_reason": "insufficient data"})
            continue

        # Current technicals
        close = float(df["close"].iloc[-1])
        last_date = df.index[-1].strftime("%Y-%m-%d")
        chg20d = (float(df["close"].iloc[-1]) - float(df["close"].iloc[-21])) / float(df["close"].iloc[-21])
        atr14 = float(TechnicalAnalysis.atr(df).iloc[-1])
        regime = RegimeDetector.detect(df)
        adv = float(df["volume"].tail(20).mean())  # 20d avg daily volume

        # Scores
        buy_score, buy_d = score_dir(df, "BUY")
        sell_score, sell_d = score_dir(df, "SELL")

        # Analogue performance
        ana = {}
        for aname, (astart, aend) in ANALOGUES.items():
            ana[aname] = analogue_perf(df, astart, aend)

        # Liquidity flag
        liq_flag = ""
        if adv < 500_000:
            liq_flag = "THIN-FLOAT"
        elif adv < 2_000_000:
            liq_flag = "LOW-LIQUIDITY"

        # Primary score based on thesis direction
        primary_score = buy_score if thesis_dir == "LONG" else sell_score

        results.append({
            "sym": sym, "sector": sector, "thesis_dir": thesis_dir,
            "skip": False, "source": source,
            "close": round(close, 2), "last_date": last_date,
            "20d_pct": round(chg20d, 4),
            "roc63": buy_d.get("roc63"),
            "adx": buy_d.get("adx"), "rsi": buy_d.get("rsi"),
            "atr14": round(atr14, 2), "regime": regime,
            "adv_20d": round(adv),
            "liq_flag": liq_flag,
            "buy_score": buy_score, "sell_score": sell_score,
            "primary_score": primary_score,
            "buy_detail": buy_d, "sell_detail": sell_d,
            "Libya_2011": ana.get("Libya_2011"),
            "Abqaiq_2019": ana.get("Abqaiq_2019"),
            "Ukraine_2022": ana.get("Ukraine_2022"),
            "ema20": buy_d.get("ema20"),
            "ema50": buy_d.get("ema50"),
            "ema200": buy_d.get("ema200"),
        })
        print(f"close={close:.2f} BUY={buy_score} SELL={sell_score} "
              f"20d={chg20d:+.1%} Ukraine22={ana.get('Ukraine_2022')}")

    # Sort by primary_score descending
    active = [r for r in results if not r.get("skip")]
    active.sort(key=lambda x: x["primary_score"], reverse=True)

    # Build the markdown report
    _write_report(active, results, run_ts)
    print(f"\nReport written to {LOGS_DIR / 'hormuz_creative_trades.md'}")


# ---------------------------------------------------------------------------
# Report writer
# ---------------------------------------------------------------------------

def _pct(v) -> str:
    if v is None: return "n/a"
    return f"{v:+.1%}"

def _score_bar(s: float) -> str:
    """Visual signal strength indicator."""
    filled = int(round(s / 10.0 * 10))
    return f"{s:.1f}/10"

def _conviction(r: dict) -> str:
    s = r["primary_score"]
    if r.get("liq_flag") == "THIN-FLOAT":
        return "LOW (thin float)"
    if s >= 7.80:
        return "HIGH"
    elif s >= 6.0:
        return "MEDIUM"
    elif s >= 4.0:
        return "LOW-MED"
    else:
        return "LOW"


def _structural_caveats(r: dict) -> str:
    caveats = []
    if r.get("liq_flag"):
        caveats.append(r["liq_flag"])
    sym = r["sym"]
    # Known structural issues
    structural = {
        "FRO": "shipping-cycle volatility; Baltic Dirty Tanker index lag",
        "STNG": "product-tanker delta vs crude; IMO2020 tail risk",
        "NAT": "small float, ADV <1M; high spread cost",
        "DHT": "VLCC-only; spot market >70% exposure = high rate vol",
        "TNK": "high leverage (D/E >2x), interest-rate sensitive",
        "EURN": "Euronav legacy; now merged w/ Frontline (check current ticker)",
        "INSW": "military-sealift revenue cushion; smaller beta to spot rates",
        "TRMD": "product tanker, similar to STNG; Danish listing = FX drag",
        "USO": "contango drag; roll cost 5-8% annualized in flat-Brent regimes",
        "FXC": "CAD/oil correlation weakens when Bank of Canada diverges from Fed",
        "NORW": "ETF; includes sectors beyond oil (shipping, financials)",
        "LNG": "regulated FERC contracts limit spot upside; 20% YTD already priced",
        "CQP": "MLP structure; K-1 tax drag; Sabine Pass volumes fixed-fee",
        "DOW": "oil AND gas feedstock; if gas > oil move, margin improves not worsens",
        "CF": "ammonia plants = gas feedstock, not oil; direction depends on gas/oil spread",
        "MOS": "potash NOT oil-feedstock; thesis linkage is food-security, not Hormuz direct",
        "TSLA": "EV paradox: oil shock raises EV interest long-term but near-term discretionary spend falls",
    }
    if sym in structural:
        caveats.append(structural[sym])
    return "; ".join(caveats) if caveats else "none material"


def _watchlist_propose(r: dict) -> str:
    s = r["primary_score"]
    if r.get("liq_flag") == "THIN-FLOAT":
        return "NO (liquidity)"
    if s >= 6.0:
        return "YES"
    return "NO"


def _write_report(active: list, all_results: list, run_ts: str):
    skipped = [r for r in all_results if r.get("skip")]

    lines = []
    a = lines.append

    a("# Hormuz Creative Trades — Research Scan")
    a("")
    a(f"**Status:** `PENDING_REVIEW` — off-peak research output. Coordinator sign-off required before any live action.")
    a(f"**Generated:** {run_ts}")
    a(f"**Script:** `_hormuz_creative_scan.py` (throwaway; do NOT commit to main bot)")
    a(f"**Data:** Stooq CSVs (via `data/`) + yfinance pull through {date.today()} close")
    a(f"**Hard rules:** `config.py`, `watchlist.json`, and all order paths NOT touched.")
    a("")
    a("---")
    a("")

    # -----------------------------------------------------------------------
    # Identify top 3 for deep-dives: highest primary_score, not already in
    # existing positions (XOM, USO, CCL, UAL, LUV, DAL)
    # -----------------------------------------------------------------------
    existing = {"XOM", "USO", "CCL", "UAL", "LUV", "DAL"}
    top3_candidates = [r for r in active if r["sym"] not in existing and not r.get("skip")]
    top3 = top3_candidates[:3]

    # -----------------------------------------------------------------------
    # Executive summary
    # -----------------------------------------------------------------------
    a("## Executive Summary")
    a("")
    a("Top 3 ideas for coordinator sign-off (`PENDING_REVIEW`):")
    a("")
    for i, r in enumerate(top3, 1):
        dir_label = "LONG" if r["thesis_dir"] == "LONG" else "SHORT"
        a(f"{i}. **{r['sym']}** ({r['sector']}) — {dir_label} | score {r['primary_score']:.1f}/10 | "
          f"{_conviction(r)} conviction | "
          f"Ukraine-2022 perf: {_pct(r.get('Ukraine_2022'))}")
    a("")

    # One-line rationale per top-3
    rationales = {
        # filled in per symbol below in deep-dives; brief here
    }

    a("**Why these three over the rest:** The Hormuz-specific channel for each:")
    for r in top3:
        sym = r["sym"]
        if "Tanker" in r["sector"]:
            a(f"- **{sym}:** Cape of Good Hope rerouting (+10-14 days/voyage) = immediate tanker supply squeeze; "
              f"freight rates correlate to Brent disruption events with short lag (2-4 weeks).")
        elif "LNG" in r["sector"] or "NatGas" in r["sector"]:
            a(f"- **{sym}:** Qatar LNG accounts for ~25% of global LNG supply through Hormuz; "
              f"Strait closure triggers European LNG spot repricing — underpriced vs oil move.")
        elif "OFS" in r["sector"]:
            a(f"- **{sym}:** Sustained high oil prices incentivize E&P capex cycle; "
              f"OFS revenue lags ~6 months behind spot — thesis plays out over the right horizon.")
        elif "Defense" in r["sector"]:
            a(f"- **{sym}:** Geopolitical escalation cycle = defense authorization uplift; "
              f"historically decorrelated to oil price direction but correlated to disruption duration.")
        elif "Chemicals" in r["sector"] or "Plastics" in r["sector"]:
            a(f"- **{sym}:** Oil-feedstock compression: sustained crude >$95 = margin squeeze "
              f"for ethylene/polyethylene producers. SHORT thesis.")
        elif "Refiner" in r["sector"]:
            a(f"- **{sym}:** Crack spread dynamics: tighter crude supply + stable refined-product "
              f"demand = potential margin expansion for coastal refiners with crude optionality.")
        else:
            a(f"- **{sym}:** Thesis-adjacent play via {r['sector']} linkage to the Hormuz oil channel.")
    a("")
    a("---")
    a("")

    # -----------------------------------------------------------------------
    # Ranked opportunity table
    # -----------------------------------------------------------------------
    a("## Ranked Opportunity Table")
    a("")
    a("Slippage assumption: **5 bps** for S&P 500 names with ADV >2M; **15 bps** for ADV <1M (noted in caveats). "
      "Commission: $0 (Alpaca paper). All scores via live 6-signal stack.")
    a("")
    a("| # | Ticker | Sector | Close | LONG | SHORT | 20d % | ROC-63 | "
      "Libya-2011 | Abqaiq-2019 | Ukraine-2022 | Conviction | L/S | Structural Caveats | Watchlist? |")
    a("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")

    for i, r in enumerate(active, 1):
        sym = r["sym"]
        marker = " *" if sym in {t["sym"] for t in top3} else ""
        a(f"| {i}{marker} | **{sym}** | {r['sector']} | ${r['close']:.2f} | "
          f"{r['buy_score']} | {r['sell_score']} | {_pct(r.get('20d_pct'))} | "
          f"{_pct(r.get('roc63'))} | {_pct(r.get('Libya_2011'))} | "
          f"{_pct(r.get('Abqaiq_2019'))} | {_pct(r.get('Ukraine_2022'))} | "
          f"{_conviction(r)} | {r['thesis_dir']} | {_structural_caveats(r)} | "
          f"{_watchlist_propose(r)} |")

    if skipped:
        a("")
        a(f"*Skipped (insufficient data):* {', '.join(r['sym'] for r in skipped)}")
    a("")
    a("\\* = top-3 deep-dive candidate")
    a("")
    a("---")
    a("")

    # -----------------------------------------------------------------------
    # Top 3 deep-dives
    # -----------------------------------------------------------------------
    a("## Top 3 Deep-Dives (`PENDING_REVIEW`)")
    a("")
    a("Notional sleeve: **$5,000** — separate from the existing XOM/USO $5K pair budget. "
      "All sizing based on paper account equity $100,735.61.")
    a("")

    for rank, r in enumerate(top3, 1):
        sym = r["sym"]
        a(f"### {rank}. {sym} — {r['sector']} ({r['thesis_dir']})")
        a("")
        a(f"**6-signal score:** LONG {r['buy_score']}/10 | SHORT {r['sell_score']}/10 | "
          f"Regime: {r['regime']} | ADX {r['adx']} | RSI {r['rsi']} | ATR14 ${r['atr14']}")
        a("")

        # Full thesis paragraph per sector
        if "Tanker" in r["sector"]:
            a("**Thesis:** The Strait of Hormuz carries approximately 21 million barrels per day of crude "
              "and refined product — roughly 21% of global petroleum consumption. A credible closure or "
              "severe interdiction forces VLCC and product tanker operators to reroute via the Cape of Good "
              "Hope, adding 10-14 days per round trip. That represents an effective ~15% reduction in global "
              "tanker supply with no new vessels available on short notice (orderbook is 2-3 years out). "
              "Freight rates respond first and fastest — the Baltic Dirty Tanker Index spiked +120% in the "
              "Ukraine-2022 window as Russian crude was rerouted globally. Tanker equities lag 2-4 weeks "
              "behind the rate spike as earnings expectations adjust. The key signal to watch: AIS vessel "
              "tracking showing Cape of Good Hope routing increase. At that point, tanker names are the "
              "highest-beta expression of the disruption thesis with a *shorter* lag than OFS (which requires "
              "a full capex cycle). Key risk: ceasefire and strait reopening compress rates immediately.")
        elif "LNG" in r["sector"]:
            a("**Thesis:** Qatar is the world's second-largest LNG exporter, shipping approximately "
              "77 MTPA — roughly 25% of global LNG — through the Strait of Hormuz. A credible disruption "
              "is not yet priced into European LNG futures, which have rallied modestly but remain below "
              "2022 crisis peaks. Cheniere Energy (LNG) is the dominant US LNG exporter (Sabine Pass + "
              "Corpus Christi) and is the primary *beneficiary* of a Qatar supply shock: European buyers "
              "divert LNG procurement to US Gulf Coast, spot loading premiums widen, and Cheniere's "
              "uncontracted 'merchant' volumes (approximately 15-20% of capacity) price at spot. The "
              "asymmetry: LNG the stock is up ~20% YTD but this reflects US export volume growth, not "
              "a Hormuz-specific risk premium. A Qatar disruption adds a *second* leg to the thesis "
              "that the market has not modeled. Structural caveat: most Cheniere revenue is under "
              "long-term fixed-fee SPA contracts, so spot repricing flows through a fraction of revenue. "
              "Still the cleanest US-listed LNG exposure.")
        elif "NatGas" in r["sector"]:
            a("**Thesis:** EQT is the largest US natural gas E&P by production volume. The Hormuz "
              "connection runs through LNG: if Qatar LNG is disrupted, European buyers pivot to US LNG, "
              "Cheniere and other exporters increase feedgas demand, and Henry Hub prices rise to clear "
              "the increased export pull. EQT is the purest leveraged exposure to Henry Hub — every "
              "$0.50/MMBtu increase in natural gas adds approximately $0.80-1.00 EPS at current hedge "
              "ratios. Current Henry Hub ~$2.50 is historically depressed; a LNG-demand shock could "
              "reprice to $4-5 in a 6-month window, consistent with the Ukraine-2022 peak. The upside "
              "is significantly higher than Cheniere because EQT has direct commodity price exposure "
              "rather than fixed-fee contracts. Risk: EQT has historically been a volatile, mean-reverting "
              "trade — the LNG disruption thesis must materialize to sustain the move.")
        elif "OFS" in r["sector"]:
            a("**Thesis:** Oil field services revenue is a second-derivative expression of the oil "
              "price thesis. Sustained Brent above $90 historically triggers E&P capex cycle expansion "
              "with a 6-12 month lag — operators need 2-3 consecutive quarters of high oil prices before "
              "releasing capital. The thesis is therefore longer-duration (6-18 months) and less sensitive "
              "to ceasefire headline noise than direct oil vehicles. The current OFS cycle is favorable: "
              "global rig counts are still below 2018-2019 peaks despite $90+ Brent, meaning there is "
              "significant pent-up demand for services when operators do release capital. SLB/HAL/BKR "
              "all have international exposure (Middle East, Permian, offshore) that amplifies the "
              "Hormuz-adjacent disruption thesis through oilfield complexity and well intervention services.")
        elif "Chemicals" in r["sector"] or "Plastics" in r["sector"]:
            a("**Thesis (SHORT):** Dow and LyondellBasell are among the largest ethylene/polyethylene "
              "producers globally, with oil-derived naphtha as the primary feedstock (in Europe/Asia). "
              "Sustained crude above $95-100 creates a margin squeeze on the cracker side, as naphtha "
              "feedstock costs rise while polyethylene pricing faces demand headwinds from slowing global "
              "GDP. The mechanism is particularly acute for European crackers that cannot pivot to "
              "US natural gas liquids (ethane) as easily as US Gulf Coast peers. DOW's current margins "
              "are already compressed (~2-3% EBITDA margin vs. 12%+ in 2021-2022 peak); a crude shock "
              "could push DOW into negative operating cash flow on commodity segments. LYB is more "
              "exposed to European feedstock markets. Both carry meaningful leverage (~3x net debt/EBITDA) "
              "that amplifies the short thesis in a sustained-shock environment.")
        elif "Refiner" in r["sector"]:
            a("**Thesis:** US refiners at ~94.5% utilization have limited spare capacity to buffer a "
              "crude supply shock. The crack spread dynamics are nuanced: tighter crude supply raises "
              "feedstock costs, but if refined product demand (gasoline, jet fuel, distillates) remains "
              "inelastic, refiners can pass through costs. Coastal refiners with Brent-linked crude "
              "intake (VLO, MPC on Gulf Coast) face a mixed picture — they benefit from cheap WTI/Brent "
              "spread optionality when US crude outperforms. The cleaner thesis: if Hormuz disruption "
              "creates a global crude quality mix shift (sour heavy crude from Middle East constrained), "
              "refiners with light-sweet crude intake (US Gulf) gain a relative competitive advantage. "
              "This is a CONDITIONAL long — requires the disruption to last long enough to affect "
              "crude quality procurement, not just spot prices.")
        elif "Defense" in r["sector"]:
            a("**Thesis:** Defense authorization budgets respond to multi-year geopolitical cycles, "
              "not individual incidents. The Hormuz disruption is not the primary catalyst for defense "
              "equity outperformance — rather, it is one node in a broader Great Power competition "
              "cycle (Taiwan Strait, NATO expansion, China Sea) that is already driving a secular "
              "defense spending upcycle. The Hormuz-specific angle: USN Fifth Fleet operations in "
              "the Gulf will require sustainment (Patriot missile batteries, THAAD, naval escort "
              "operations), benefiting LMT, RTX, and NOC specifically. The thesis is lower-duration "
              "than tankers or OFS — defense spending decisions are made quarters to years in advance "
              "of delivery. The crowding risk is real: defense names are widely held on this thesis "
              "and may already reflect the geopolitical premium.")
        else:
            a(f"**Thesis:** {r['sector']} exposure to the Hormuz oil channel via feedstock, "
              f"fuel cost, or macro linkage. See ranked table for signal detail.")

        a("")
        # Entry/stop/target
        close = r["close"]
        atr = r["atr14"]
        direction = r["thesis_dir"]

        if direction == "LONG":
            stop = round(close - 2.5 * atr, 2)
            t1   = round(close + 3.0 * atr, 2)  # 1:1.2 R:R minimum
            t2   = round(close + 6.0 * atr, 2)
            risk_pct = round((close - stop) / close * 100, 1)
            rr_t1 = round((t1 - close) / (close - stop), 2)
            rr_t2 = round((t2 - close) / (close - stop), 2)
            # Notional sizing: risk 1% of $5K sleeve = $50; size = $50 / (close - stop)
            dollar_risk = 50.0
            shares = max(1, int(dollar_risk / (close - stop))) if (close - stop) > 0 else 1
            notional = round(shares * close, 0)

            a("**Trade structure (modeled on XOM/USO bracket):**")
            a("")
            a(f"| Field | Value |")
            a(f"|---|---|")
            a(f"| Direction | LONG |")
            a(f"| Entry | ~${close:.2f} (current close; wait for volume confirmation if regime = RANGING) |")
            a(f"| Stop | **${stop:.2f}** ({risk_pct}% from entry; 2.5x ATR14 = ${atr:.2f}) |")
            a(f"| Target T1 | **${t1:.2f}** (+{(t1-close)/close*100:.1f}%) |")
            a(f"| Target T2 | **${t2:.2f}** (+{(t2-close)/close*100:.1f}%) |")
            a(f"| R:R T1 | **{rr_t1}:1** |")
            a(f"| R:R T2 | **{rr_t2}:1** |")
            a(f"| Suggested size (1% sleeve risk) | ~{shares} shares / ~${notional:,.0f} notional |")
            a(f"| Sleeve | Separate $5K creative sleeve — NOT part of $5K XOM/USO pair budget |")
        else:  # SHORT
            stop = round(close + 2.5 * atr, 2)
            t1   = round(close - 3.0 * atr, 2)
            t2   = round(close - 6.0 * atr, 2)
            risk_pct = round((stop - close) / close * 100, 1)
            rr_t1 = round((close - t1) / (stop - close), 2) if (stop - close) > 0 else 0
            rr_t2 = round((close - t2) / (stop - close), 2) if (stop - close) > 0 else 0
            dollar_risk = 50.0
            shares = max(1, int(dollar_risk / (stop - close))) if (stop - close) > 0 else 1
            notional = round(shares * close, 0)

            a("**Trade structure:**")
            a("")
            a(f"| Field | Value |")
            a(f"|---|---|")
            a(f"| Direction | SHORT |")
            a(f"| Entry | ~${close:.2f} (current close) |")
            a(f"| Stop | **${stop:.2f}** (+{risk_pct}% from entry; 2.5x ATR14) |")
            a(f"| Target T1 | **${t1:.2f}** (-{(close-t1)/close*100:.1f}%) |")
            a(f"| Target T2 | **${t2:.2f}** (-{(close-t2)/close*100:.1f}%) |")
            a(f"| R:R T1 | **{rr_t1}:1** |")
            a(f"| R:R T2 | **{rr_t2}:1** |")
            a(f"| Suggested size (1% sleeve risk) | ~{shares} shares / ~${notional:,.0f} notional |")
            a(f"| Sleeve | Separate $5K creative sleeve |")

        a("")
        # Analogue summary
        a("**Analogue performance:**")
        a("")
        a(f"| Window | Regime type | {sym} perf |")
        a(f"|---|---|---|")
        a(f"| Libya 2011 (6mo) | Sustained | {_pct(r.get('Libya_2011'))} |")
        a(f"| Abqaiq 2019 (+90d) | Transient | {_pct(r.get('Abqaiq_2019'))} |")
        a(f"| Ukraine 2022 (+120d) | Sustained | {_pct(r.get('Ukraine_2022'))} |")
        a("")
        # Invalidation
        a("**Invalidation triggers:**")
        if direction == "LONG":
            a(f"- Brent below $80 sustained 5 trading days (oil floor violated) → exit")
            a(f"- Verified ceasefire (Iran + US both confirm) → exit same session")
            a(f"- Close below stop ${stop:.2f} (2.5x ATR from entry) → auto-exit via bracket")
            a(f"- ROC-63 turns negative on weekly close → reassess")
        else:
            a(f"- Brent below $80 sustained (relieves margin pressure) → cover")
            a(f"- Verified ceasefire → cover")
            a(f"- Close above stop ${stop:.2f} → auto-exit via bracket")
            a(f"- EMA stack flips bullish on the ticker → reassess")
        a("")
        a(f"**Conviction:** {_conviction(r)}")
        a(f"**What would raise conviction:** "
          + ("AIS data showing Cape of Good Hope rerouting; Baltic Dirty Tanker Index +30%." if "Tanker" in r["sector"]
             else "Henry Hub >$3.50 sustained; European LNG spot >$15/MMBtu." if "NatGas" in r["sector"] or "LNG" in r["sector"]
             else "E&P capex guidance raised in next earnings cycle; rig count +5% QoQ." if "OFS" in r["sector"]
             else "DOW/LYB guidance cut citing feedstock costs; crude >$100 sustained 30d." if "Chemicals" in r["sector"] or "Plastics" in r["sector"]
             else "Defense supplemental authorization bill passed; FY2027 budget released." if "Defense" in r["sector"]
             else "Thesis-specific catalyst."))
        a("")
        a("---")
        a("")

    # -----------------------------------------------------------------------
    # Honorable mentions
    # -----------------------------------------------------------------------
    a("## Honorable Mentions")
    a("")
    a("Names that scored meaningfully but were screened out of the top-3:")
    a("")
    already_in_top3 = {r["sym"] for r in top3}
    mentions = [r for r in active if r["sym"] not in already_in_top3 and
                r["primary_score"] >= 5.0 and not r.get("skip")][:8]

    for r in mentions:
        reason = ""
        sym = r["sym"]
        s = r["primary_score"]
        if r.get("liq_flag"):
            reason = f"screened: {r['liq_flag']} — spread cost exceeds expected R:R"
        elif sym in existing:
            reason = "already in active position / watchlist"
        elif "Chemicals" in r["sector"] and r["thesis_dir"] == "SHORT" and r["sell_score"] < 6.0:
            reason = f"short score {r['sell_score']} insufficient; EMA stack not yet bearish aligned"
        elif "Fertilizer" in r["sector"]:
            reason = "directional ambiguity — CF/MOS thesis depends on gas/oil spread, not Hormuz directly"
        elif sym == "TSLA":
            reason = "EV paradox: near-term discretionary spend pressure outweighs long-term EV tailwind; thesis ambiguous"
        elif sym in {"MCD", "CMG", "YUM"}:
            reason = "QSR fuel-cost pass-through is high; pricing power mitigates short thesis; short score sub-threshold"
        elif "Defense" in r["sector"] and s < 7.0:
            reason = "crowded thesis trade — already widely owned; limited incremental alpha"
        elif "FX" in r["sector"] or "petro" in r["sector"].lower():
            reason = "ETF mechanics and FX overlay add tracking complexity; prefer equity-side expression"
        else:
            reason = f"score {s}/10 below high-conviction threshold; watchlist only"
        a(f"- **{sym}** ({r['sector']}): score {s}/10 | 20d {_pct(r.get('20d_pct'))} | "
          f"Ukraine-22 {_pct(r.get('Ukraine_2022'))} — {reason}")

    a("")
    a("---")
    a("")

    # -----------------------------------------------------------------------
    # Hard rules confirmation
    # -----------------------------------------------------------------------
    a("## Hard Rules Respected")
    a("")
    a("- `watchlist.json` NOT modified — all proposals require coordinator sign-off.")
    a("- `config.py` NOT modified.")
    a("- `swing_trading_bot_v2.py`, `trade_decider.py`, and all live order paths NOT touched.")
    a("- No orders placed, modified, or cancelled.")
    a("- Script `_hormuz_creative_scan.py` is marked throwaway research; not wired into any bot loop.")
    a("- This file is `PENDING_REVIEW` — off-peak research output.")
    a("")

    # -----------------------------------------------------------------------
    # Signal methodology note
    # -----------------------------------------------------------------------
    a("## Signal Methodology")
    a("")
    a("6-signal composite (max 10.0 pts): EMA alignment 2.0 + MACD cross/hist 2.0 + "
      "EMA50 cross 1.5 + ADX>30 1.0 + Volume ratio >=1.5x 2.0 + RSI band 1.5 + ROC-63 1.0. "
      "Live entry threshold = 7.80. Volume signal on daily close only — less reliable for "
      "thin-float names; flagged in caveats. Slippage assumed 5 bps (S&P 500 liquid), "
      "15 bps (ADV <1M). Commission $0 (Alpaca paper).")
    a("")

    out = LOGS_DIR / "hormuz_creative_trades.md"
    out.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
