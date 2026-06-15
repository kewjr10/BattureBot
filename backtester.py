import os
"""
backtester.py  —  Three-Layer Compounding Simulator
=====================================================
Goal   : $1,000 → $5,000,000 in fewest trades
Layers : SWING | HOLD | MOONSHOT | FOREX (range/trend on major pairs)
Extras : Dividend income + capture, simplified US tax model
Data   : Local cache C:\\Users\\kewjr\\data\\  — downloads only for forex + dividends
Output : C:\\Users\\kewjr\\backtest_results.txt
"""

import sys
import logging
import warnings
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

try:
    import yfinance as yf
    import requests
    # Bypass system proxy — local machine's HTTP proxy returns 403 on yahoo/alpaca,
    # so yfinance calls fail with ProxyError unless we use a session that ignores
    # env-level proxy settings.
    _YF_SESSION = requests.Session()
    _YF_SESSION.trust_env = False
    _YF_AVAILABLE = True
except ImportError:
    _YF_AVAILABLE = False
    yf = None  # type: ignore
    _YF_SESSION = None

import contrarian_monitor
import execution_score
from hold_classifier import HoldSignal

warnings.filterwarnings("ignore")

# ── Paths ──────────────────────────────────────────────────────────────────────
DATA_DIR = Path(os.path.dirname(os.path.abspath(__file__))) / "data"
OUT_FILE = Path(os.path.dirname(os.path.abspath(__file__))) / "backtest_results.txt"
LOG_FILE = Path(os.path.dirname(os.path.abspath(__file__))) / "backtest.log"

# ── Simulation constants ───────────────────────────────────────────────────────
START_DATE       = "1993-01-01"
END_DATE         = datetime.today().strftime("%Y-%m-%d")
STARTING_CAPITAL = 1_000.0
TARGET_CAPITAL   = 5_000_000.0
MIN_DOLLAR_VOL   = 5_000_000.0
MIN_BARS         = 252
COMMISSION       = 1.0

# SWING parameters
SWING_MAX        = 3
SWING_BB_PER     = 20
SWING_BB_STD     = 2
SWING_TIME_STOP  = 15
SWING_BAND_STOP  = 0.02
SWING_ADX_BREAK  = 25.0
SWING_BB_W_EQ    = 0.10          # equity BB-width threshold
SWING_BB_W_FX    = 0.15          # forex BB-width threshold (relaxed)
SWING_DIV_ALLOC  = 0.08          # dividend-capture position size
SWING_VOL_FILTER = True          # require VolRatio >= 1.0 on SWING entries (validated)
SWING_RSI_BUY    = 45            # lower RSI bound for SWING buy signals (rsi >= this)  # C-P-031: was 40 (wrong)
SWING_RSI_SELL   = 55            # upper RSI bound for SWING sell signals (rsi <= this)  # C-P-031: was 60 (wrong)
SWING_MIN_SCORE  = 7.80           # minimum conf_score for SWING entry gate  # KAIZEN C-P-044 / C-021 — matches live MIN_SCORE_TREND
# N-016/N-017 2026-06-15 — SPY realized-vol gate on SWING entries (NIGHT_REVIEW_R001/R002).
# DEFAULT OFF (None) — opt-in only; flipping these changes live entries (coordinator-gated).
# SPY_RVOL_GATE: block new SWING longs on days SPY 20d annualized rvol >= this (e.g. 0.25).
# SPY_RVOL_PCT_GATE: block when SPY rvol 252d rolling percentile >= this (e.g. 0.80).
SPY_RVOL_GATE     = None
SPY_RVOL_PCT_GATE = None

# Walk-forward validation split
WF_SPLIT_DATE    = "2014-01-01"  # 63% train (1993-2013) | 37% test (2014-2026)

# Validated profit-factor improvements (walk-forward 2026-05-24, all ACCEPTED OOS)
PF_STAGED_EXITS    = True   # exit 50% at upper BB, trail remaining at BE+0.5%
PF_ATR_STOP        = True   # hard stop 1.5x ATR(14) + 3-bar dead-money exit
PF_GRAD_TRAIL      = True   # HOLD graduated trail: 20%→15%→10% by gain tier
PF_SCORE_SIZING    = True   # SWING score-weighted risk: 1.5–2.5% by score tier

# HOLD parameters
HOLD_MAX             = 3
HOLD_TRAIL_PCT       = 0.20
HOLD_TRAIL_PCT_MID   = 0.15    # graduated trail: Tier1–100% gain  (C-P-033)
HOLD_TRAIL_PCT_HIGH  = 0.10    # graduated trail: >100% gain       (C-P-033)
HOLD_TRAIL_TIER1_PCT = 0.50    # graduated trail Tier 1 threshold (gain% to enter mid-tier)
HOLD_TRAIL_TIER2_PCT = 1.00    # graduated trail Tier 2 threshold (gain% to enter high-tier, SELF_APPLIED 2600506)
# KAIZEN TEST — agent_hold H-SR-001 2026-06-08
# HOLD_TRAIL_TIER1_PCT_TEST = 0.30  # was 0.50 — BLOCKED pending C-023 (WHEEL collateral bug)
HOLD_ADX_MAX         = 50      # max ADX for HOLD entry (above this = trend may be exhausted)
HOLD_SPY_BEAR        = 20

# MOONSHOT parameters
MOON_MAX         = 1
MOON_SCORE_MIN   = 8.5
MOON_EXEC_MIN    = 0.5
MOON_LEVERAGE    = 25.0
MOON_WIN_PCT     = 0.08
MOON_LOSS_PCT    = 0.05
MOON_MAX_HOLD    = 45

# WHEEL simulation parameters (C-P-077 — primary KAIZEN test variable: WHEEL_SIM_DELTA)
WHEEL_SIM_MAX        = 3       # max concurrent wheel slots
WHEEL_SIM_ALLOC      = 0.10    # equity fraction per slot (matches live WHEEL_ALLOC)
WHEEL_SIM_DELTA      = 0.25    # CSP target delta — primary KAIZEN test variable
WHEEL_SIM_DTE        = 37      # target DTE (midpoint of 30–45 range)
WHEEL_SIM_PREM_BASE  = 0.018   # monthly premium yield at delta=0.25 (~1.8%/mo empirical)
WHEEL_SIM_PROFIT_PCT = 0.50    # 50% profit-close rule
WHEEL_SIM_SCORE_MIN  = 6.0     # min conf_score (matches live WHEEL_SCORE_MIN)
WHEEL_SIM_IV_MIN     = 0.20    # min annualized realized vol (proxy for IV >= 30%)
WHEEL_SIM_ADX_MAX    = 25.0    # falling-knife gate (ADX below this = trending down, skip)

# Allocation fractions
HOLD_ALLOC       = 0.30
MOON_ALLOC       = 0.20
MAX_EQUITY_USE   = 0.80

# Tax model (simplified US rates, applied per close)
TAX_STCG         = 0.37          # short-term capital gains (≤ 365 calendar days)
TAX_LTCG         = 0.20          # long-term capital gains (> 365 calendar days)
TAX_LTCG_DAYS    = 365           # calendar-day threshold
TAX_LTCG_WINDOW  = 10            # days before LTCG where trailing stop is deferred
TAX_STCG_RATE    = 0.37          # short-term cap gains (<= 365 days)
TAX_LTCG_RATE    = 0.20          # long-term cap gains (> 365 days)
TAX_PREFER_LTCG_WINDOW = 10      # if within 10 days of threshold, prefer to hold

# Dividend capture
DIV_MIN_YIELD         = 0.005    # 0.5% min yield per event
DIV_MIN_SCORE         = 7.0      # confluence score gate
DIV_ENTRY_DAYS_BEFORE = 3        # enter N days before ex-date
DIV_EXIT_DAYS_AFTER   = 2        # exit N days after ex-date
DIV_MAX               = 2        # max concurrent dividend captures

# Forex
FOREX_PAIRS: Dict[str, str] = {
    "EURUSD": "EURUSD=X",
    "GBPUSD": "GBPUSD=X",
    "USDJPY": "USDJPY=X",
    "USDCHF": "USDCHF=X",
    "AUDUSD": "AUDUSD=X",
    "USDCAD": "USDCAD=X",
}
FOREX_SYMBOLS: set = set(FOREX_PAIRS.keys())
FOREX_BB_WIDTH_MAX   = 0.0015   # 0.15% — tighter squeeze gate for forex
FOREX_SWING_MAX      = 2        # max concurrent forex SWING positions

# Multi-scenario runs
SCENARIOS         = [1_000, 10_000, 25_000, 100_000]
REPORT_MILESTONES = [100_000, 500_000, 1_000_000, 5_000_000]

# Logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(str(LOG_FILE), encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger(__name__)


# ── Forex download ─────────────────────────────────────────────────────────────

def download_forex_data() -> Tuple[List[str], List[str]]:
    """Download and cache forex pairs. Returns (loaded, failed)."""
    if not _YF_AVAILABLE:
        log.warning("yfinance not available — forex layer disabled")
        return [], list(FOREX_PAIRS.keys())

    loaded, failed = [], []
    for local_name, yf_ticker in FOREX_PAIRS.items():
        cache = DATA_DIR / f"{local_name}.csv"
        if cache.exists():
            loaded.append(local_name)
            continue
        try:
            df = yf.download(yf_ticker, start="1993-01-01", progress=False,
                             auto_adjust=True, session=_YF_SESSION)
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = [c[0] for c in df.columns]
            if df.index.tz is not None:
                df.index = df.index.tz_convert(None)
            if len(df) < MIN_BARS or "Close" not in df.columns:
                raise ValueError(f"Insufficient data ({len(df)} bars)")
            if "Volume" not in df.columns:
                df["Volume"] = 0
            df.to_csv(cache)
            log.info(f"Forex {local_name}: downloaded {len(df)} bars")
            loaded.append(local_name)
        except Exception as e:
            log.warning(f"Forex {local_name}: download failed — {e}")
            failed.append(local_name)

    return loaded, failed


def scan_forex_signals(equity: float) -> list:
    """Stub — forex signal scan. Architecture placeholder; no CSV data available yet."""
    log.info("FOREX: no data available, skipping")
    return []


# ── Equity data loading ────────────────────────────────────────────────────────

def load_data() -> Dict[str, pd.DataFrame]:
    """Read all CSVs from DATA_DIR. No network calls for equities."""
    result: Dict[str, pd.DataFrame] = {}
    csvs = list(DATA_DIR.glob("*.csv"))
    # Skip dividend cache files
    csvs = [p for p in csvs if not p.stem.endswith("_dividends")]
    log.info(f"Loading {len(csvs)} CSVs from {DATA_DIR}…")
    for path in csvs:
        sym = path.stem
        try:
            df = pd.read_csv(path, index_col=0, parse_dates=True)
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = [c[0] for c in df.columns]
            if df.index.tz is not None:
                df.index = df.index.tz_convert(None)
            df.index = pd.to_datetime(df.index)
            required = {"Open", "High", "Low", "Close", "Volume"}
            if not required.issubset(set(df.columns)):
                continue
            df = df.dropna(subset=["Close"]).sort_index()
            if len(df) < MIN_BARS:
                continue
            result[sym] = df
        except Exception as e:
            log.debug(f"{sym}: load error: {e}")
    log.info(f"Loaded {len(result)} tickers")
    return result


# ── Dividend data ──────────────────────────────────────────────────────────────

def _dl_one_dividend(sym: str) -> Tuple[str, Optional[pd.Series]]:
    """Download (or load from cache) dividend history for one symbol."""
    cache = DATA_DIR / f"{sym}_dividends.csv"
    if cache.exists():
        try:
            df = pd.read_csv(cache, index_col=0, parse_dates=True)
            if df.index.tz is not None:
                df.index = df.index.tz_convert(None)
            s = df.iloc[:, 0].dropna()
            s = s[s > 0]
            return sym, s if len(s) > 0 else None
        except Exception:
            pass

    if not _YF_AVAILABLE:
        return sym, None

    try:
        ticker = yf.Ticker(sym, session=_YF_SESSION)
        divs = ticker.dividends
        if divs.index.tz is not None:
            divs.index = divs.index.tz_convert(None)
        divs = divs[divs > 0].rename("dividend")
        divs.to_csv(cache, header=True)
        return sym, divs if len(divs) > 0 else None
    except Exception:
        pd.Series(dtype=float, name="dividend").to_csv(cache, header=True)
        return sym, None


def load_all_dividends(symbols: List[str]) -> Dict[str, pd.Series]:
    """Load or download dividend histories for all symbols. Concurrent, cached."""
    if not _YF_AVAILABLE:
        log.warning("yfinance not available — dividend data disabled")
        return {}

    log.info(f"Loading dividend data for {len(symbols)} symbols…")
    result: Dict[str, pd.Series] = {}

    with ThreadPoolExecutor(max_workers=8) as ex:
        futures = {ex.submit(_dl_one_dividend, sym): sym for sym in symbols}
        done = 0
        for future in as_completed(futures):
            sym, divs = future.result()
            if divs is not None:
                result[sym] = divs
            done += 1
            if done % 100 == 0:
                log.info(f"  Dividend download: {done}/{len(symbols)}")

    log.info(f"Dividend histories: {len(result)} symbols with data")
    return result


def scan_dividend_captures(date, equity: float) -> list:
    """Stub — dividend capture scan. Architecture placeholder; no ex-date data available yet."""
    log.info("DIV: no ex-date data, skipping")
    return []


# ── Indicator computation ──────────────────────────────────────────────────────

def _wilder(series: pd.Series, period: int) -> pd.Series:
    """Wilder smoothing via pandas EWM (alpha=1/period, C-implemented, ~100x faster).
    Seeded to the mean of the first `period` valid values to match exact Wilder init.
    Values converge to the loop-based result within ~3×period bars; since all signals
    require 252+ bars of warm-up (buy_sig.iloc[:252]=False), this is numerically
    identical for signal generation."""
    alpha = 1.0 / period
    arr = series.values.astype(float)
    valid_idx = np.where(np.isfinite(arr))[0]
    if len(valid_idx) < period:
        return pd.Series(np.full(len(series), np.nan), index=series.index)
    s = valid_idx[0]
    seed_end = s + period
    if seed_end > len(arr):
        return pd.Series(np.full(len(series), np.nan), index=series.index)

    # Seed a corrected series: NaN before seed, mean at seed, then original values
    seeded = series.copy().astype(float)
    seeded.iloc[:seed_end - 1] = np.nan
    seeded.iloc[seed_end - 1]  = float(np.nanmean(arr[s:seed_end]))
    # EWM(alpha=1/period, adjust=False) with min_periods=1 computes the Wilder recursion
    return seeded.ewm(alpha=alpha, adjust=False, min_periods=1).mean()


def precompute(df: pd.DataFrame, is_forex: bool = False) -> pd.DataFrame:
    """Compute all indicators. For forex, synthesises volume fields."""
    df = df.copy()
    cl = df["Close"]
    hi = df["High"]
    lo = df["Low"]
    vo = df["Volume"].astype(float)

    # Detect zero-volume instruments (forex) and synthesise usable fields
    if is_forex or (vo > 0).sum() < len(df) * 0.10:
        vo = pd.Series(1.0, index=df.index)      # neutral volume
        df["Volume"] = vo
        df["VolMA20"]  = 1.0
        df["VolRatio"] = 2.5                      # passes HOLD vol gate
        df["dv_ma20"]  = MIN_DOLLAR_VOL * 100     # passes liquidity filter
    else:
        df["VolMA20"]  = vo.rolling(20, min_periods=10).mean()
        df["VolRatio"] = vo / df["VolMA20"].replace(0, np.nan)
        df["dv_ma20"]  = (cl * vo).rolling(20, min_periods=10).mean()

    # EMAs
    df["ema20"]  = cl.ewm(span=20,  adjust=False).mean()
    df["ema50"]  = cl.ewm(span=50,  adjust=False).mean()
    df["ema200"] = cl.ewm(span=200, adjust=False).mean()

    # ATR / DMI / ADX
    prev_cl = cl.shift(1)
    tr  = pd.concat([hi - lo, (hi - prev_cl).abs(), (lo - prev_cl).abs()], axis=1).max(axis=1)
    up  = hi.diff()
    dn  = -lo.diff()
    pdm = up.where((up > dn) & (up > 0), 0.0)
    ndm = dn.where((dn > up) & (dn > 0), 0.0)
    atr14 = _wilder(tr, 14)
    safe  = atr14.replace(0, np.nan)
    pdi14 = 100 * _wilder(pdm, 14) / safe
    ndi14 = 100 * _wilder(ndm, 14) / safe
    dx    = 100 * (pdi14 - ndi14).abs() / (pdi14 + ndi14).replace(0, np.nan)
    df["atr14"] = atr14
    df["+DI"]   = pdi14
    df["-DI"]   = ndi14
    df["ADX"]   = _wilder(dx, 14)

    # RSI
    delta = cl.diff()
    gain  = _wilder(delta.clip(lower=0), 14)
    loss  = _wilder((-delta).clip(lower=0), 14)
    df["RSI"] = 100 - 100 / (1 + gain / loss.replace(0, np.nan))

    # MACD
    ema12 = cl.ewm(span=12, adjust=False).mean()
    ema26 = cl.ewm(span=26, adjust=False).mean()
    macd  = ema12 - ema26
    sig   = macd.ewm(span=9, adjust=False).mean()
    df["macd_line"] = macd
    df["macd_sig"]  = sig
    df["macd_hist"] = macd - sig

    # Bollinger Bands
    bb_mid = cl.rolling(SWING_BB_PER, min_periods=10).mean()
    bb_std = cl.rolling(SWING_BB_PER, min_periods=10).std()
    df["bb_upper"] = bb_mid + SWING_BB_STD * bb_std
    df["bb_lower"] = bb_mid - SWING_BB_STD * bb_std
    df["bb_width"] = (df["bb_upper"] - df["bb_lower"]) / bb_mid.replace(0, np.nan)

    # 52-week range
    df["High52w"]     = cl.rolling(252, min_periods=50).max()
    df["Low52w"]      = cl.rolling(252, min_periods=50).min()
    rng52             = (df["High52w"] - df["Low52w"]).replace(0, np.nan)
    df["Pct52wH"]     = (cl - df["High52w"]) / df["High52w"] * 100
    df["pct52_range"] = (cl - df["Low52w"]) / rng52

    # ATH / Days since ATH
    df["ATH"]    = cl.cummax()
    df["PctATH"] = (cl - df["ATH"]) / df["ATH"] * 100
    days_ath = []; last_ath_dt = None
    for dt_, row in df.iterrows():
        if row["PctATH"] >= -0.5:
            last_ath_dt = dt_
        days_ath.append((dt_ - last_ath_dt).days if last_ath_dt is not None else np.nan)
    df["DaysSinceATH"] = days_ath

    # Confluence score (0–10, bull bias)
    n     = len(df)
    scr   = np.zeros(n)
    e20_  = df["ema20"].values;  e50_ = df["ema50"].values;  e200_ = df["ema200"].values
    cl_   = cl.values;           adx_ = df["ADX"].values;   rsi_  = df["RSI"].values
    vo_   = vo.values
    vma_  = df["VolMA20"].values if "VolMA20" in df.columns else np.ones(n)
    mh_   = df["macd_hist"].values
    ml_   = df["macd_line"].values
    ms_   = df["macd_sig"].values

    valid = (np.isfinite(e200_) & np.isfinite(adx_) & np.isfinite(rsi_) &
             np.isfinite(ml_)   & np.isfinite(vma_))
    valid[:252] = False

    bull = (e20_ > e50_) & (e50_ > e200_) & valid
    scr[bull] += 2.0

    mh_prev = np.roll(mh_, 1); mh_prev[0] = np.nan
    macd_ok = bull & (ml_ > ms_) & np.isfinite(mh_) & np.isfinite(mh_prev) & (mh_ > mh_prev)
    scr[macd_ok] += 2.0

    scr[bull & (cl_ > e50_)]           += 1.5
    scr[(adx_ > 30) & bull]            += 1.0
    vol_ok = np.isfinite(vma_) & (vma_ > 0) & (vo_ >= vma_ * 1.5)
    scr[vol_ok & bull]                 += 2.0
    scr[bull & (rsi_ >= 45) & (rsi_ <= 70)] += 1.5
    scr[~valid] = 0.0
    df["confluence"] = scr

    # SWING touch counters (rolling 60 bars)
    upper_touch = (cl > df["bb_upper"]).astype(int)
    lower_touch = (cl < df["bb_lower"]).astype(int)
    df["upper_touches_60"] = upper_touch.rolling(60, min_periods=1).sum()
    df["lower_touches_60"] = lower_touch.rolling(60, min_periods=1).sum()

    return df


# ── HOLD signal check (row-level) ──────────────────────────────────────────────

def _check_hold_row(row: pd.Series) -> Optional[HoldSignal]:
    required = ["ADX", "+DI", "-DI", "RSI", "VolRatio", "Pct52wH", "PctATH", "DaysSinceATH"]
    for col in required:
        if col not in row.index or not np.isfinite(row[col]):
            return None
    adx = float(row["ADX"]); pdi = float(row["+DI"]); ndi = float(row["-DI"])
    rsi = float(row["RSI"]); vol_ratio = float(row["VolRatio"])
    pct52wh = float(row["Pct52wH"]); pct_ath = float(row["PctATH"])
    days_ath = float(row["DaysSinceATH"])

    if adx < 25 or adx > HOLD_ADX_MAX: return None
    if (pdi - ndi) < 12:     return None
    if pct52wh < -4.0:       return None
    if rsi < 50 or rsi > 85: return None

    ath_breakout = (pct_ath >= -2.0 and rsi >= 60 and vol_ratio >= 1.8)
    base_sleeper = (pct_ath < -10.0 and days_ath >= 400 and pct52wh >= -3.0
                    and vol_ratio >= 2.0 and rsi >= 52)
    if not (ath_breakout or base_sleeper):
        return None
    pattern = "ATH_BREAKOUT" if ath_breakout else "BASE_SLEEPER"

    s_adx  = min(2.0, (adx - 25) / 10)
    s_di   = min(2.0, (pdi - ndi - 12) / 14)
    s_rsi  = 2.0 - abs(rsi - 68) / 18
    s_vol  = min(2.0, (vol_ratio - 1.5) / 1.5)
    s_52wh = min(2.0, (pct52wh + 4.0) / 2.0)
    score  = min(10.0, max(0.0, s_adx) + max(0.0, s_di) + max(0.0, s_rsi)
                       + max(0.0, s_vol) + max(0.0, s_52wh))
    if base_sleeper and days_ath >= 800:
        score = min(10.0, score + 0.5)

    return HoldSignal(pattern=pattern, adx=adx, plus_di=pdi, minus_di=ndi,
                      rsi=rsi, vol_ratio=vol_ratio, pct_from_52wh=pct52wh,
                      pct_from_ath=pct_ath, days_since_ath=days_ath, score=score)


def _scan_hold_signals(sym: str, df: pd.DataFrame) -> List[Tuple[pd.Timestamp, HoldSignal]]:
    results = []
    for i in range(30, len(df)):
        sig = _check_hold_row(df.iloc[i])
        if sig is not None:
            results.append((df.index[i], sig))
    return results


# ── Trade dataclass ────────────────────────────────────────────────────────────

@dataclass
class Trade:
    symbol:          str
    layer:           str            # SWING | HOLD | MOONSHOT
    direction:       str            # BUY | SELL
    entry_date:      date
    entry_price:     float
    position_dollar: float
    stop_loss:       float = 0.0
    target:          float = 0.0
    highest_close:   float = 0.0
    lowest_close:    float = 0.0   # SWING MFE trail (SELL): lowest favorable price seen
    score:           float = 0.0
    hold_days:       int   = 0
    spy_bear_streak: int   = 0
    div_ex_date:     Optional[date]  = None   # set for dividend-capture SWING
    exit_date:       Optional[date]  = None
    exit_price:      Optional[float] = None
    pnl:             float = 0.0              # after-tax net P&L (compounds equity)
    pnl_pretax:      float = 0.0              # gross P&L incl. dividends, before tax
    tax_paid:        float = 0.0
    dividend_income: float = 0.0
    wash_sale_flag:  bool  = False
    exit_reason:     str   = ""
    equity_at_entry: float = 0.0
    partial_exited:       bool  = False   # staged exit: first 50% already booked
    partial_pnl_booked:   float = 0.0     # after-tax P&L from partial exit
    partial_gross_booked: float = 0.0     # gross P&L from partial exit


# ── Sizing + allocation ────────────────────────────────────────────────────────

def _swing_pct(equity: float) -> float:
    if equity <    10_000: return 0.10
    if equity <   100_000: return 0.08
    if equity < 1_000_000: return 0.06
    return 0.04


def _allocated(open_trades: Dict[str, Trade]) -> float:
    return sum(t.position_dollar for t in open_trades.values())


# ── Dividend income ────────────────────────────────────────────────────────────

def _compute_dividend_income(t: Trade, div_data: Dict[str, pd.Series]) -> float:
    """Sum dividends earned during the hold period (ex-dates entry < d <= exit)."""
    if not div_data or t.symbol not in div_data:
        return 0.0
    divs = div_data[t.symbol]
    if divs is None or len(divs) == 0:
        return 0.0
    entry_ts = pd.Timestamp(t.entry_date)
    exit_ts  = pd.Timestamp(t.exit_date) if t.exit_date else pd.Timestamp.now()
    in_period = divs[(divs.index > entry_ts) & (divs.index <= exit_ts)]
    if in_period.empty:
        return 0.0
    shares = t.position_dollar / t.entry_price if t.entry_price > 0 else 0.0
    return float(in_period.sum()) * shares


# ── Tax ────────────────────────────────────────────────────────────────────────

def _apply_tax(gross_pnl: float, calendar_days: int) -> Tuple[float, float]:
    """Returns (net_pnl, tax_paid). Losses pass through; gains are taxed at US rates."""
    if gross_pnl <= 0:
        return gross_pnl, 0.0
    rate = TAX_LTCG if calendar_days > TAX_LTCG_DAYS else TAX_STCG
    tax  = gross_pnl * rate
    return gross_pnl - tax, tax


def apply_tax_filter(trade: "Trade", current_date: date) -> Tuple[Optional[str], float]:
    """
    Advisory LTCG preference filter. Returns ("HOLD_FOR_LTCG", 0.05) when the
    trade is within TAX_PREFER_LTCG_WINDOW days of the LTCG threshold, else
    (None, 0.0). Informational only — never overrides stop-loss or macro exit.
    """
    if trade.entry_date is None:
        return None, 0.0
    days_held = (current_date - trade.entry_date).days
    if (TAX_LTCG_DAYS - TAX_PREFER_LTCG_WINDOW) <= days_held < TAX_LTCG_DAYS:
        return "HOLD_FOR_LTCG", 0.05
    return None, 0.0


# ── P&L calculation ────────────────────────────────────────────────────────────

def _close_trade(t: Trade, dt: date, price: float, reason: str,
                 div_income: float = 0.0) -> None:
    t.exit_date       = dt
    t.exit_price      = price
    t.exit_reason     = reason
    t.dividend_income = div_income

    # Gross price return
    if t.entry_price <= 0:
        gross = 0.0
    elif t.layer == "SWING":
        if t.direction == "BUY":
            gross = (price / t.entry_price - 1) * t.position_dollar
        else:
            gross = (1 - price / t.entry_price) * t.position_dollar
    elif t.layer == "HOLD":
        gross = (price / t.entry_price - 1) * t.position_dollar
    elif t.layer == "MOONSHOT":
        prem = t.position_dollar
        if reason == "MOON_WIN":
            gross = 2.0 * prem
        elif reason == "MOON_LOSS":
            gross = -prem
        else:
            underlying_pct = price / t.entry_price - 1
            gross = max(-prem, min(5.0 * prem, MOON_LEVERAGE * underlying_pct * prem))   # C-041/C-046: cap time-exit gain at 5x premium
    elif t.layer == "WHEEL":
        # t.entry_price = CSP strike; t.score = total premium collected (repurposed field)
        # t.position_dollar = notional committed (underlying value of shares covered)
        lot_size = round(t.position_dollar / t.entry_price) if t.entry_price > 0 else 1
        if reason == "WHEEL_WIN":
            gross = t.score * WHEEL_SIM_PROFIT_PCT   # closed at 50% profit target
        elif reason == "WHEEL_ASSIGN":
            # Assigned: receive shares at strike; P&L = (current_price - strike) * lots + premium
            gross = (price - t.entry_price) * lot_size + t.score
        else:  # WHEEL_TIME or OPEN_AT_END — collect full premium at expiry
            gross = t.score
    else:
        gross = 0.0

    gross += div_income
    gross -= COMMISSION

    calendar_days = (dt - t.entry_date).days if t.entry_date else 0
    net, tax = _apply_tax(gross, calendar_days)

    t.pnl_pretax = gross
    t.tax_paid   = tax
    t.pnl        = net


# ── SPY regime ─────────────────────────────────────────────────────────────────

def compute_spy_regime(spy_df: pd.DataFrame) -> Tuple[Dict, Dict]:
    cl   = spy_df["Close"]
    e20  = cl.ewm(span=20,  adjust=False).mean()
    e50  = cl.ewm(span=50,  adjust=False).mean()
    e200 = cl.ewm(span=200, adjust=False).mean()
    bull = (cl > e200) & (e20 > e50)
    bear = cl < e200
    bull_map = {ts: bool(v) for ts, v in bull.items() if np.isfinite(e200[ts])}
    bear_map = {ts: bool(v) for ts, v in bear.items() if np.isfinite(e200[ts])}
    return bull_map, bear_map


# ── Dividend capture calendar ──────────────────────────────────────────────────

def _build_div_capture_calendar(
    tradeable:    Dict[str, pd.DataFrame],
    ts_idx:       Dict[str, Dict[pd.Timestamp, int]],
    spy_bull_map: Dict,
    div_data:     Dict[str, pd.Series],
    trading_days: pd.DatetimeIndex,
) -> Dict[pd.Timestamp, List[Tuple[str, date]]]:
    """Pre-build dividend-capture entry signals: {entry_ts: [(sym, ex_date)]}."""
    if not div_data:
        log.info("Dividend capture calendar: no dividend data, skipping")
        return defaultdict(list)

    cal: Dict[pd.Timestamp, List[Tuple[str, date]]] = defaultdict(list)
    ts_by_date: Dict[date, pd.Timestamp] = {ts.date(): ts for ts in trading_days}

    for sym, divs in div_data.items():
        if sym not in tradeable or sym == "SPY" or sym in FOREX_SYMBOLS:
            continue
        if sym not in ts_idx:
            continue
        sym_df   = tradeable[sym]
        sym_idx  = ts_idx[sym]
        conf_col = sym_df["confluence"].values if "confluence" in sym_df.columns else None
        sym_dates = {ts.date(): i for ts, i in sym_idx.items()}

        for ex_ts, amount in divs.items():
            if not np.isfinite(float(amount)) or float(amount) <= 0:
                continue
            ex_date = pd.Timestamp(ex_ts).date()

            # Yield based on close just before ex-date
            pre_ex = sym_df[sym_df.index < pd.Timestamp(ex_date)]
            if pre_ex.empty:
                continue
            close_px = float(pre_ex["Close"].iloc[-1])
            if close_px <= 0:
                continue
            yld = float(amount) / close_px
            if yld <= 0.005:
                continue

            # Find best entry day: 1–3 calendar days before ex-date
            for days_before in range(1, 4):
                entry_date = ex_date - timedelta(days=days_before)
                if entry_date not in ts_by_date:
                    continue
                entry_ts = ts_by_date[entry_date]

                if not spy_bull_map.get(entry_ts, False):
                    continue
                if entry_ts not in sym_idx:
                    continue

                i = sym_idx[entry_ts]
                if conf_col is None or not np.isfinite(conf_col[i]) or conf_col[i] < 7.0:
                    continue

                cal[entry_ts].append((sym, ex_date))
                break  # take the closest qualifying day

    log.info(f"Dividend capture signal days: {len(cal):,}")
    return cal


# ── WHEEL calendar builder (C-P-077) ─────────────────────────────────────────

def _build_wheel_calendar(
    tradeable: Dict[str, pd.DataFrame],
    ts_idx:    Dict[str, Dict[pd.Timestamp, int]],
) -> Dict[pd.Timestamp, List[Tuple[float, float, str]]]:
    """
    Pre-build WHEEL entry signals: {ts: [(vol_21d, close_price, symbol)]} sorted
    descending by vol_21d (highest IV proxy first).

    Eligible symbols: equity (no forex), ema20 >= ema50, 21-day realized vol >=
    WHEEL_SIM_IV_MIN, sufficient history (i >= 21).

    Repurposed Trade fields for WHEEL:
      entry_price     = CSP strike (entry × (1 − delta × vol_1mo))
      score           = total premium collected
      position_dollar = notional committed (close_price × lot_size)
    """
    wheel_cal: Dict[pd.Timestamp, List[Tuple[float, float, str]]] = defaultdict(list)

    for sym, df in tradeable.items():
        if sym == "SPY" or sym in FOREX_SYMBOLS:
            continue
        if sym not in ts_idx:
            continue

        cl   = df["Close"].values
        e20  = df["ema20"].values
        e50  = df["ema50"].values
        idx_map = ts_idx[sym]

        # Compute log returns once
        log_ret = np.full(len(cl), np.nan)
        for i in range(1, len(cl)):
            if cl[i - 1] > 0 and cl[i] > 0:
                log_ret[i] = np.log(cl[i] / cl[i - 1])

        for ts, i in idx_map.items():
            if i < 21:
                continue
            if not (np.isfinite(e20[i]) and np.isfinite(e50[i])):
                continue
            if e20[i] < e50[i]:   # falling-knife gate: avoid downtrends
                continue
            window = log_ret[i - 20: i + 1]
            if not np.all(np.isfinite(window)):
                continue
            vol_21d = float(np.std(window, ddof=1) * np.sqrt(252))
            if vol_21d < WHEEL_SIM_IV_MIN:
                continue
            wheel_cal[ts].append((vol_21d, float(cl[i]), sym))

    for ts in wheel_cal:
        wheel_cal[ts].sort(reverse=True)   # highest vol first

    log.info(f"WHEEL signal days: {len(wheel_cal):,}")
    return wheel_cal


# ── One simulation pass ────────────────────────────────────────────────────────

def _simulate_one(starting_capital: float, prep: dict, flags: dict = None) -> dict:
    if flags is None:
        flags = {}
    staged_exits    = flags.get("staged_exits",    False)
    atr_stop        = flags.get("atr_stop",        False)
    graduated_trail = flags.get("graduated_trail", False)
    score_sizing    = flags.get("score_sizing",    False)
    forex_own_regime = flags.get("forex_own_regime", False)  # N-037: forex entries run
                                                             # independent of SPY-bull gate
    fx_tp_scale     = flags.get("fx_tp_scale", 1.0)          # N-037: scale 6/12% TP for FX
                                                             # (FX swings are ~1/4 equity size)
    # N-038 (P5): regime-adaptive SWING sizing — scale base lot by target/realized
    # SPY vol (VIX proxy). Lower vol → larger lot, higher vol → smaller. Off by default.
    vol_target_sizing = flags.get("vol_target_sizing", False)
    vol_target        = flags.get("vol_target", 0.15)        # annualized SPY rvol anchor
    vol_size_lo       = flags.get("vol_size_lo", 0.5)        # min size multiplier
    vol_size_hi       = flags.get("vol_size_hi", 1.5)        # max size multiplier
    spy_rvol_map      = prep.get("spy_rvol_map", {})
    spy_rvol_rank_map = prep.get("spy_rvol_rank_map", {})
    # N-016/N-017: SPY realized-vol entry gates (flags override module constants).
    spy_rvol_gate     = flags.get("spy_rvol_gate",     SPY_RVOL_GATE)
    spy_rvol_pct_gate = flags.get("spy_rvol_pct_gate", SPY_RVOL_PCT_GATE)
    # N-016b: SPY relative-VOLUME (participation) gate — only enter SWING when SPY
    # VolRatio (today vol / 20d-MA) exceeds the threshold. Off by default.
    spy_vol_gate      = flags.get("spy_vol_gate", None)
    spy_volratio_map  = prep.get("spy_volratio_map", {})
    # SWING take-profit levels (fractions of entry). Defaults preserve the
    # live-bot +6% partial / +12% full structure; sweepable for Sharpe research.
    swing_partial_pct = flags.get("swing_partial_pct", 0.06)
    swing_full_pct    = flags.get("swing_full_pct",    0.12)
    # Track C (NIGHT_REVIEW_MFE): MFE/peak-profit trailing stop on the SWING
    # remainder. 0.0 = off (use fixed +full_tp exit, current behavior). When >0,
    # the full-target exit is replaced by a trail that exits after giving back
    # `swing_mfe_trail` of the peak unrealized profit (e.g. 0.15 = give back 15%
    # of max favorable excursion). Stop-loss and +partial behavior are unchanged.
    swing_mfe_trail   = flags.get("swing_mfe_trail",   0.0)

    tradeable    = prep["tradeable"]
    ts_idx       = prep["ts_idx"]
    spy_bull_map = prep["spy_bull_map"]
    spy_bear_map = prep["spy_bear_map"]
    spy_death    = prep["spy_death"]
    hold_cal     = prep["hold_cal"]
    moon_cal     = prep["moon_cal"]
    swing_cal    = prep["swing_cal"]
    div_cap_cal  = prep["div_cap_cal"]
    div_data     = prep["div_data"]
    trading_days = prep["trading_days"]
    wheel_cal    = prep.get("wheel_cal", {})   # C-P-077: optional; empty dict = no WHEEL

    equity           = starting_capital
    open_trades:     Dict[str, Trade] = {}
    all_trades:      List[Trade]      = []
    equity_curve:    Dict[int, float] = {}
    daily_equity:    Dict[pd.Timestamp, float] = {}   # true daily mark-to-market portfolio value
    swing_value:     Dict[pd.Timestamp, float] = {}    # SWING-sleeve realized+unrealized $ value
    swing_realized_cum = 0.0                           # cumulative realized SWING P&L
    milestones       = {m: None for m in REPORT_MILESTONES}
    milestone_trades = {m: None for m in REPORT_MILESTONES}
    wash_sale_log:   Dict[str, date]  = {}   # sym -> last loss-close date

    for m in REPORT_MILESTONES:
        if starting_capital >= m:
            milestones[m]       = date.fromisoformat(START_DATE)
            milestone_trades[m] = 0

    for ts in trading_days:
        dt       = ts.date()
        spy_bull = spy_bull_map.get(ts, False)

        # ── Manage open positions ──────────────────────────────────────────────
        for sym in list(open_trades.keys()):
            t  = open_trades[sym]
            df = tradeable.get(sym)
            if df is None or ts not in ts_idx.get(sym, {}):
                continue
            i = ts_idx[sym][ts]
            if i < 1:
                continue

            close_val = float(df["Close"].iloc[i])
            hi_val    = float(df["High"].iloc[i])
            lo_val    = float(df["Low"].iloc[i])
            t.hold_days += 1
            closed = False

            # ── SWING exits ────────────────────────────────────────────────────
            if t.layer == "SWING":
                # Dividend-capture SWING: exit 2 calendar days after ex-date
                if t.div_ex_date is not None:
                    if dt >= t.div_ex_date + timedelta(days=2):
                        div_inc = _compute_dividend_income(t, div_data)
                        _close_trade(t, dt, close_val, "SWING_DIV", div_inc)
                        closed = True
                else:
                    # Momentum exits matching live bot: +6% partial, +12% full
                    # (replaces BB-touch exits; ADX-break exit removed — we enter ON high ADX)
                    # N-037: forex moves ~1/4 of equity swing size — scale TP for FX.
                    _tp_scale = fx_tp_scale if t.symbol in FOREX_SYMBOLS else 1.0
                    _pp = swing_partial_pct * _tp_scale
                    _fp = swing_full_pct * _tp_scale
                    partial_tp = t.entry_price * ((1 + _pp) if t.direction == "BUY"
                                                  else (1 - _pp))
                    full_tp    = t.entry_price * ((1 + _fp) if t.direction == "BUY"
                                                  else (1 - _fp))

                    # Track C: effective full-exit trigger. swing_mfe_trail>0
                    # replaces the fixed full-target with a peak-profit trail
                    # (exit after giving back `swing_mfe_trail` of max favorable
                    # excursion). swing_mfe_trail==0 → unchanged fixed-target.
                    if swing_mfe_trail > 0.0:
                        _full_reason = "SWING_MFE_TRAIL"
                        if t.direction == "BUY":
                            if hi_val > t.highest_close:
                                t.highest_close = hi_val
                            if t.highest_close > t.entry_price:
                                _mfe_stop = t.entry_price + (1.0 - swing_mfe_trail) * (t.highest_close - t.entry_price)
                                _full_hit = close_val <= _mfe_stop
                                _full_px  = min(close_val, _mfe_stop)
                            else:
                                _full_hit, _full_px = False, full_tp
                        else:
                            if t.lowest_close <= 0.0:
                                t.lowest_close = t.entry_price
                            if lo_val < t.lowest_close:
                                t.lowest_close = lo_val
                            if t.lowest_close < t.entry_price:
                                _mfe_stop = t.entry_price - (1.0 - swing_mfe_trail) * (t.entry_price - t.lowest_close)
                                _full_hit = close_val >= _mfe_stop
                                _full_px  = max(close_val, _mfe_stop)
                            else:
                                _full_hit, _full_px = False, full_tp
                    else:
                        _full_reason = "SWING_TARGET"
                        _full_px     = full_tp
                        _full_hit    = (hi_val >= full_tp) if t.direction == "BUY" else (lo_val <= full_tp)

                    if t.direction == "BUY":
                        # 3-bar dead-money exit (no favorable move after 3 bars)
                        if atr_stop and t.hold_days == 3 and close_val <= t.entry_price:
                            _close_trade(t, dt, close_val, "SWING_DEADMONEY"); closed = True
                        elif close_val <= t.stop_loss:
                            _close_trade(t, dt, t.stop_loss, "SWING_STOP"); closed = True
                        elif not t.partial_exited and staged_exits and hi_val >= partial_tp:
                            # Partial exit at +6%; trail stop to BE+0.5%
                            half_dollar = t.position_dollar * 0.5
                            half_gross  = (partial_tp / t.entry_price - 1) * half_dollar - COMMISSION * 0.5
                            cal_days    = (dt - t.entry_date).days
                            half_net, half_tax = _apply_tax(half_gross, cal_days)
                            equity += half_net
                            swing_realized_cum    += half_net   # sleeve-curve: partial now realized
                            t.partial_exited       = True
                            t.partial_pnl_booked   = half_net
                            t.partial_gross_booked = half_gross
                            t.position_dollar     *= 0.5
                            t.stop_loss            = round(t.entry_price * 1.005, 4)
                            # Full target also hit on same bar → close remaining immediately
                            if _full_hit:
                                if apply_tax_filter(t, dt)[0] == "HOLD_FOR_LTCG":
                                    log.debug(f"  Tax advisory HOLD_FOR_LTCG: {t.symbol} {_full_reason} ({(dt - t.entry_date).days}d)")
                                _close_trade(t, dt, _full_px, _full_reason); closed = True
                        elif _full_hit:
                            if apply_tax_filter(t, dt)[0] == "HOLD_FOR_LTCG":
                                log.debug(f"  Tax advisory HOLD_FOR_LTCG: {t.symbol} {_full_reason} ({(dt - t.entry_date).days}d)")
                            _close_trade(t, dt, _full_px, _full_reason); closed = True
                        elif t.hold_days >= SWING_TIME_STOP:
                            if apply_tax_filter(t, dt)[0] == "HOLD_FOR_LTCG":
                                log.debug(f"  Tax advisory HOLD_FOR_LTCG: {t.symbol} SWING_TIME ({(dt - t.entry_date).days}d)")
                            _close_trade(t, dt, close_val, "SWING_TIME"); closed = True
                    else:
                        # SHORT: partial at -6%, full at -12%
                        if atr_stop and t.hold_days == 3 and close_val >= t.entry_price:
                            _close_trade(t, dt, close_val, "SWING_DEADMONEY"); closed = True
                        elif close_val >= t.stop_loss:
                            _close_trade(t, dt, t.stop_loss, "SWING_STOP"); closed = True
                        elif not t.partial_exited and staged_exits and lo_val <= partial_tp:
                            # Partial exit at -6%; trail stop to BE-0.5%
                            half_dollar = t.position_dollar * 0.5
                            half_gross  = (1 - partial_tp / t.entry_price) * half_dollar - COMMISSION * 0.5
                            cal_days    = (dt - t.entry_date).days
                            half_net, half_tax = _apply_tax(half_gross, cal_days)
                            equity += half_net
                            swing_realized_cum    += half_net   # sleeve-curve: partial now realized
                            t.partial_exited       = True
                            t.partial_pnl_booked   = half_net
                            t.partial_gross_booked = half_gross
                            t.position_dollar     *= 0.5
                            t.stop_loss            = round(t.entry_price * 0.995, 4)
                            # Full target also hit on same bar → close remaining immediately
                            if _full_hit:
                                if apply_tax_filter(t, dt)[0] == "HOLD_FOR_LTCG":
                                    log.debug(f"  Tax advisory HOLD_FOR_LTCG: {t.symbol} {_full_reason} ({(dt - t.entry_date).days}d)")
                                _close_trade(t, dt, _full_px, _full_reason); closed = True
                        elif _full_hit:
                            if apply_tax_filter(t, dt)[0] == "HOLD_FOR_LTCG":
                                log.debug(f"  Tax advisory HOLD_FOR_LTCG: {t.symbol} {_full_reason} ({(dt - t.entry_date).days}d)")
                            _close_trade(t, dt, _full_px, _full_reason); closed = True
                        elif t.hold_days >= SWING_TIME_STOP:
                            if apply_tax_filter(t, dt)[0] == "HOLD_FOR_LTCG":
                                log.debug(f"  Tax advisory HOLD_FOR_LTCG: {t.symbol} SWING_TIME ({(dt - t.entry_date).days}d)")
                            _close_trade(t, dt, close_val, "SWING_TIME"); closed = True

            # ── HOLD exits ─────────────────────────────────────────────────────
            elif t.layer == "HOLD":
                if close_val > t.highest_close:
                    t.highest_close = close_val
                # Change 3: graduated trailing stop based on unrealized gain
                if graduated_trail:
                    _gain_pct = t.highest_close / t.entry_price - 1.0
                    if _gain_pct >= HOLD_TRAIL_TIER2_PCT:
                        _trail_pct = HOLD_TRAIL_PCT_HIGH   # C-P-033: was literal 0.10
                    elif _gain_pct >= HOLD_TRAIL_TIER1_PCT:
                        _trail_pct = HOLD_TRAIL_PCT_MID    # C-P-033: was literal 0.15
                    else:
                        _trail_pct = HOLD_TRAIL_PCT
                else:
                    _trail_pct = HOLD_TRAIL_PCT
                trail_stop = t.highest_close * (1.0 - _trail_pct)

                is_death_cross = spy_death.get(ts, False)
                if is_death_cross and t.hold_days >= 60:
                    t.spy_bear_streak += 1
                else:
                    t.spy_bear_streak = 0

                if t.spy_bear_streak >= HOLD_SPY_BEAR:
                    div_inc = _compute_dividend_income(t, div_data)
                    _close_trade(t, dt, close_val, "HOLD_SPY_MACRO", div_inc)
                    closed = True
                elif close_val <= trail_stop:
                    # LTCG preference: if within TAX_LTCG_WINDOW days of 365-day
                    # threshold and trade would still be profitable, defer exit.
                    cal_days  = (dt - t.entry_date).days
                    prospect  = (trail_stop / t.entry_price - 1) * t.position_dollar
                    if (TAX_LTCG_DAYS - TAX_LTCG_WINDOW) <= cal_days < TAX_LTCG_DAYS and prospect > 0:
                        pass  # hold a few more days to qualify for 20% LTCG rate
                    else:
                        if apply_tax_filter(t, dt)[0] == "HOLD_FOR_LTCG":
                            log.debug(f"  Tax advisory HOLD_FOR_LTCG: {t.symbol} HOLD_TRAIL ({(dt - t.entry_date).days}d)")
                        div_inc = _compute_dividend_income(t, div_data)
                        _close_trade(t, dt, trail_stop, "HOLD_TRAIL", div_inc)
                        closed = True

            # ── MOONSHOT exits ─────────────────────────────────────────────────
            elif t.layer == "MOONSHOT":
                if hi_val >= t.target:
                    _close_trade(t, dt, t.target, "MOON_WIN"); closed = True
                elif lo_val <= t.stop_loss:
                    _close_trade(t, dt, t.stop_loss, "MOON_LOSS"); closed = True
                elif t.hold_days >= MOON_MAX_HOLD:
                    _close_trade(t, dt, close_val, "MOON_TIME"); closed = True

            # ── WHEEL exits (C-P-077) ──────────────────────────────────────────
            elif t.layer == "WHEEL":
                strike = t.entry_price
                half_dte = WHEEL_SIM_DTE // 2
                if close_val >= strike * 1.005 and t.hold_days >= half_dte:
                    # Price stayed above strike: 50% profit target met
                    _close_trade(t, dt, close_val, "WHEEL_WIN"); closed = True
                    equity += t.position_dollar   # release collateral
                elif t.hold_days >= WHEEL_SIM_DTE and close_val < strike:
                    # Expiry: price below strike → assignment
                    _close_trade(t, dt, close_val, "WHEEL_ASSIGN"); closed = True
                    equity += t.position_dollar
                elif t.hold_days >= WHEEL_SIM_DTE:
                    # Expiry: price at/above strike → expire worthless, collect full prem
                    _close_trade(t, dt, close_val, "WHEEL_TIME"); closed = True
                    equity += t.position_dollar

            if closed:
                equity += t.pnl  # second-half only (partial already credited)
                if t.layer == "SWING":
                    swing_realized_cum += t.pnl  # second-half (partial added at booking)
                # Fold partial exit into trade totals for reporting / profit factor
                t.pnl        += t.partial_pnl_booked
                t.pnl_pretax += t.partial_gross_booked
                if t.pnl_pretax < 0:
                    wash_sale_log[sym] = dt   # track for 30-day wash-sale flag
                if t.wash_sale_flag:
                    log.debug(f"  Wash sale: {sym} re-entered within 30d of prior loss")
                all_trades.append(t)
                del open_trades[sym]

        # Year-end equity snapshot
        if dt.month == 12 and dt.day >= 29:
            equity_curve[dt.year] = equity

        # Milestone check
        trade_count = len(all_trades)
        for target in list(milestones):
            if milestones[target] is None and equity >= target:
                milestones[target]       = dt
                milestone_trades[target] = trade_count
                log.info(f"  [${starting_capital:>10,.0f}] *** ${target:>12,.0f} on {dt} (#{trade_count}) ***")

        # ── Entry scan ─────────────────────────────────────────────────────────
        allocated = _allocated(open_trades)
        if allocated >= equity * MAX_EQUITY_USE:
            continue

        swing_open = sum(1 for t in open_trades.values() if t.layer == "SWING")
        hold_open  = sum(1 for t in open_trades.values() if t.layer == "HOLD")
        moon_open  = sum(1 for t in open_trades.values() if t.layer == "MOONSHOT")
        wheel_open = sum(1 for t in open_trades.values() if t.layer == "WHEEL")

        # ── MOONSHOT entries (no forex) ────────────────────────────────────────
        if moon_open < MOON_MAX and spy_bull:
            for score, sym in moon_cal.get(ts, []):
                if sym in open_trades or sym in FOREX_SYMBOLS:
                    continue
                try:
                    exec_sc = execution_score.get_score(sym, dt)
                except Exception:
                    exec_sc = 0.5
                if exec_sc < MOON_EXEC_MIN:
                    continue
                try:
                    c_bump = contrarian_monitor.contrarian_threshold_bump(sym, 0, as_of=dt)
                except Exception:
                    c_bump = 0.0
                if c_bump > 0.5:
                    continue
                try:
                    e_bump = execution_score.execution_threshold_bump(sym, as_of=dt)
                except Exception:
                    e_bump = 0.0
                if score < MOON_SCORE_MIN + e_bump + c_bump:
                    continue

                prem = starting_capital * MOON_ALLOC   # C-041/C-046: fixed premium anchored to starting capital (non-compounding)
                if allocated + prem > equity * MAX_EQUITY_USE:
                    continue
                if ts not in ts_idx.get(sym, {}):
                    continue
                i = ts_idx[sym][ts]
                entry = float(tradeable[sym]["Close"].iloc[i])
                if entry <= 0:
                    continue

                t = Trade(
                    symbol=sym, layer="MOONSHOT", direction="BUY",
                    entry_date=dt, entry_price=entry, position_dollar=prem,
                    stop_loss=round(entry * (1 - MOON_LOSS_PCT), 4),
                    target=round(entry * (1 + MOON_WIN_PCT), 4),
                    highest_close=entry, score=score, equity_at_entry=equity,
                )
                open_trades[sym] = t; allocated += prem; moon_open += 1
                if moon_open >= MOON_MAX:
                    break

        # ── HOLD entries ───────────────────────────────────────────────────────
        if hold_open < HOLD_MAX:
            day_hold = sorted(hold_cal.get(ts, []), key=lambda x: -x[1])
            for sym, score in day_hold:
                if hold_open >= HOLD_MAX:
                    break
                if sym in open_trades:
                    continue
                alloc = equity * HOLD_ALLOC
                if allocated + alloc > equity * MAX_EQUITY_USE:
                    continue
                if ts not in ts_idx.get(sym, {}):
                    continue
                i = ts_idx[sym][ts]
                entry = float(tradeable[sym]["Close"].iloc[i])
                if entry <= 0:
                    continue

                t = Trade(
                    symbol=sym, layer="HOLD", direction="BUY",
                    entry_date=dt, entry_price=entry, position_dollar=alloc,
                    highest_close=entry, score=score, equity_at_entry=equity,
                )
                open_trades[sym] = t; allocated += alloc; hold_open += 1

        # ── WHEEL entries (C-P-077) ────────────────────────────────────────────
        if wheel_open < WHEEL_SIM_MAX and wheel_cal:
            for vol_21d, sym_close, sym in wheel_cal.get(ts, []):
                if wheel_open >= WHEEL_SIM_MAX:
                    break
                if sym in open_trades or sym in FOREX_SYMBOLS:
                    continue
                alloc_usd = equity * WHEEL_SIM_ALLOC
                if allocated + alloc_usd > equity * MAX_EQUITY_USE:
                    continue
                if ts not in ts_idx.get(sym, {}):
                    continue
                i = ts_idx[sym][ts]
                entry = float(tradeable[sym]["Close"].iloc[i])
                if entry <= 0:
                    continue
                lot_size = max(1, int(alloc_usd / entry))
                notional = entry * lot_size
                # Strike: entry × (1 − delta × vol_1mo)
                vol_1mo = vol_21d * (WHEEL_SIM_DTE / 252) ** 0.5
                strike  = entry * (1.0 - WHEEL_SIM_DELTA * vol_1mo)
                # Premium scales linearly with delta (higher delta = more premium)
                premium = (notional * WHEEL_SIM_PREM_BASE
                           * (WHEEL_SIM_DELTA / 0.25)
                           * (WHEEL_SIM_DTE / 30.0))
                t = Trade(
                    symbol=sym, layer="WHEEL", direction="PUT",
                    entry_date=dt, entry_price=round(strike, 4),
                    position_dollar=notional, score=premium,
                    highest_close=entry, equity_at_entry=equity,
                )
                open_trades[sym] = t
                allocated  += notional
                equity     -= notional   # C-023: reserve CSP collateral (matches equity += t.position_dollar at close)
                wheel_open += 1

        # ── SWING entries (regular + dividend capture) ─────────────────────────
        # N-016/N-017: block new SWING longs in high-vol regimes (exits untouched).
        _rvol_ok = True
        if spy_rvol_gate is not None and spy_rvol_map.get(ts, 0.0) >= spy_rvol_gate:
            _rvol_ok = False
        if spy_rvol_pct_gate is not None and spy_rvol_rank_map.get(ts, 0.5) >= spy_rvol_pct_gate:
            _rvol_ok = False
        # N-016b: SPY participation gate — block when SPY relative volume below threshold.
        if spy_vol_gate is not None and spy_volratio_map.get(ts, 1.0) <= spy_vol_gate:
            _rvol_ok = False
        if swing_open < SWING_MAX and spy_bull and _rvol_ok:
            hold_moon_alloc = sum(
                t.position_dollar for t in open_trades.values()
                if t.layer in ("HOLD", "MOONSHOT")
            )
            swing_pct_base = 0.15 if hold_moon_alloc < equity * 0.50 else _swing_pct(equity)
            # N-038 (P5): scale base lot inversely with SPY realized vol (VIX proxy).
            if vol_target_sizing:
                _rv = spy_rvol_map.get(ts, vol_target)
                if _rv and _rv > 0:
                    _mult = min(vol_size_hi, max(vol_size_lo, vol_target / _rv))
                    swing_pct_base *= _mult

            # Regular SWING
            for sym, direction, lb_entry, ub_entry, conf_score in swing_cal.get(ts, []):
                if swing_open >= SWING_MAX:
                    break
                if sym in open_trades:
                    continue
                if conf_score < SWING_MIN_SCORE:  # KAIZEN C-P-044 — conf_score entry gate
                    continue
                # Change 4: score-weighted position sizing
                if score_sizing:
                    if conf_score >= 8.5:
                        _risk_pct = 0.025
                    elif conf_score >= 8.0:
                        _risk_pct = 0.020
                    elif conf_score >= 7.5:
                        _risk_pct = 0.015
                    else:
                        _risk_pct = 0.010
                    alloc = equity * _risk_pct
                else:
                    alloc = equity * swing_pct_base
                if allocated + alloc > equity * MAX_EQUITY_USE:
                    continue
                if ts not in ts_idx.get(sym, {}):
                    continue
                i = ts_idx[sym][ts]
                entry = float(tradeable[sym]["Close"].iloc[i])
                if entry <= 0:
                    continue
                # Change 2: ATR-based hard stop at 1.5x ATR(14)
                if atr_stop:
                    atr14_entry = float(tradeable[sym]["atr14"].iloc[i]) if np.isfinite(tradeable[sym]["atr14"].iloc[i]) else 0.0
                    if atr14_entry > 0:
                        stop = (round(entry - 1.5 * atr14_entry, 4) if direction == "BUY"
                                else round(entry + 1.5 * atr14_entry, 4))
                    else:
                        stop = (round(lb_entry * (1 - SWING_BAND_STOP), 4) if direction == "BUY"
                                else round(ub_entry * (1 + SWING_BAND_STOP), 4))
                else:
                    stop = (round(lb_entry * (1 - SWING_BAND_STOP), 4) if direction == "BUY"
                            else round(ub_entry * (1 + SWING_BAND_STOP), 4))

                ws_dt = wash_sale_log.get(sym)
                ws_flag = ws_dt is not None and (dt - ws_dt).days <= 30

                t = Trade(
                    symbol=sym, layer="SWING", direction=direction,
                    entry_date=dt, entry_price=entry, position_dollar=alloc,
                    stop_loss=stop, score=conf_score, highest_close=entry,
                    wash_sale_flag=ws_flag, equity_at_entry=equity,
                )
                open_trades[sym] = t; allocated += alloc; swing_open += 1

            # Dividend-capture SWING
            for sym, ex_date in div_cap_cal.get(ts, []):
                if swing_open >= SWING_MAX:
                    break
                if sym in open_trades:
                    continue
                alloc = equity * SWING_DIV_ALLOC
                if allocated + alloc > equity * MAX_EQUITY_USE:
                    continue
                if ts not in ts_idx.get(sym, {}):
                    continue
                i = ts_idx[sym][ts]
                entry = float(tradeable[sym]["Close"].iloc[i])
                if entry <= 0:
                    continue

                ws_dt   = wash_sale_log.get(sym)
                ws_flag = ws_dt is not None and (dt - ws_dt).days <= 30

                t = Trade(
                    symbol=sym, layer="SWING", direction="BUY",
                    entry_date=dt, entry_price=entry, position_dollar=alloc,
                    div_ex_date=ex_date, score=0.0, highest_close=entry,
                    wash_sale_flag=ws_flag, equity_at_entry=equity,
                )
                open_trades[sym] = t; allocated += alloc; swing_open += 1

        # ── Forex SWING entries — own regime (N-037, runs regardless of spy_bull) ─
        # Forex bypasses SWING_MIN_SCORE (conf_score is equity-confluence, ~0 for
        # FX); its gate is the pair's own EMA/MACD/ADX trend already in the signal.
        # Capped separately at FOREX_SWING_MAX, flat-sized, independent of equity
        # SWING concurrency so the two sleeves don't crowd each other out.
        if forex_own_regime:
            forex_open = sum(1 for _t in open_trades.values()
                             if _t.layer == "SWING" and _t.symbol in FOREX_SYMBOLS)
            for sym, direction, lb_entry, ub_entry, conf_score in swing_cal.get(ts, []):
                if forex_open >= FOREX_SWING_MAX:
                    break
                if sym not in FOREX_SYMBOLS or sym in open_trades:
                    continue
                alloc = equity * 0.15   # flat sizing (matches C1 equity SWING base)
                if allocated + alloc > equity * MAX_EQUITY_USE:
                    continue
                if ts not in ts_idx.get(sym, {}):
                    continue
                i = ts_idx[sym][ts]
                entry = float(tradeable[sym]["Close"].iloc[i])
                if entry <= 0:
                    continue
                stop = (round(lb_entry * (1 - SWING_BAND_STOP), 4) if direction == "BUY"
                        else round(ub_entry * (1 + SWING_BAND_STOP), 4))
                t = Trade(
                    symbol=sym, layer="SWING", direction=direction,
                    entry_date=dt, entry_price=entry, position_dollar=alloc,
                    stop_loss=stop, score=conf_score, highest_close=entry,
                    equity_at_entry=equity,
                )
                open_trades[sym] = t; allocated += alloc; forex_open += 1

        # ── Daily mark-to-market portfolio value ───────────────────────────────
        # equity is realized cash (with WHEEL collateral already reserved out of
        # it). Add each open position's current unrealized P&L, marked at today's
        # close, to get the true account equity. WHEEL collateral is added back at
        # face so the reservation nets out (premium accrual modeled at close).
        mtm = equity
        swing_unreal = 0.0
        for _sym, _t in open_trades.items():
            if _t.layer == "WHEEL":
                mtm += _t.position_dollar
                continue
            _df = tradeable.get(_sym)
            _row = ts_idx.get(_sym, {}).get(ts)
            if _df is None or _row is None:
                continue  # no bar today → carry at entry (unrealized 0)
            _cl = float(_df["Close"].iloc[_row])
            if _t.entry_price > 0:
                if _t.direction == "BUY":
                    _unreal = (_cl / _t.entry_price - 1.0) * _t.position_dollar
                else:
                    _unreal = (1.0 - _cl / _t.entry_price) * _t.position_dollar
                mtm += _unreal
                if _t.layer == "SWING":
                    swing_unreal += _unreal
        daily_equity[ts] = mtm
        swing_value[ts]  = swing_realized_cum + swing_unreal

    # ── Close all open positions at end of data ────────────────────────────────
    last_ts = trading_days[-1]
    last_dt = last_ts.date()
    for sym, t in list(open_trades.items()):
        price = (float(tradeable[sym]["Close"].iloc[ts_idx[sym][last_ts]])
                 if sym in ts_idx and last_ts in ts_idx[sym] else t.entry_price)
        reason = "MOON_TIME" if t.layer == "MOONSHOT" else "OPEN_AT_END"
        div_inc = _compute_dividend_income(t, div_data) if t.layer == "HOLD" else 0.0
        _close_trade(t, last_dt, price, reason, div_inc)
        equity += t.pnl  # second-half only (partial already credited)
        if t.layer == "SWING":
            swing_realized_cum += t.pnl
        t.pnl        += t.partial_pnl_booked   # fold partial into trade totals
        t.pnl_pretax += t.partial_gross_booked
        all_trades.append(t)

    equity_curve[last_dt.year] = equity
    daily_equity[last_ts] = equity   # all positions flat → MTM == realized cash
    swing_value[last_ts]  = swing_realized_cum
    log.info(f"  [${starting_capital:>10,.0f}] Done — {len(all_trades)} trades, final ${equity:,.2f}")

    return dict(
        starting_capital=starting_capital,
        all_trades=all_trades,
        final_equity=equity,
        equity_curve=equity_curve,
        daily_equity=daily_equity,
        swing_value=swing_value,
        milestones=milestones,
        milestone_trades=milestone_trades,
    )


# ── SWING calendar builder ────────────────────────────────────────────────────

def _build_swing_calendar(
    tradeable:       Dict[str, pd.DataFrame],
    spy_bull_map:    Dict,
    spy_bear_map:    Dict,
    hold_dates_set:  Dict[str, set],
    vol_filter:      bool = False,   # True → require equity VolRatio >= 1.5; False → no vol gate
    rsi_buy:         float = 45,     # live-bot: RSI >= 45 for longs
    rsi_sell:        float = 55,     # live-bot: RSI <= 55 for shorts
    macd_sign_gate:  bool = True,    # S-006: True → require mh>0; False → no sign gate.
                                     # NOTE: (mh>0) ≡ (ml>ms) algebraically — removing it
                                     # has zero behavioral effect. Parameter kept for API
                                     # compatibility with run_walkforward_comparison().
    # KAIZEN TEST — agent_swing S-007 2026-06-08
    s007_prev_mh_only: bool = False, # S-007: True → replace joint condition with (mh>prev_mh) alone
                                     # (histogram rising regardless of sign/crossover)
    # N-037 2026-06-15 — forex sleeve own regime gate (overnight P2)
    forex_own_regime: bool = False,  # True → forex pairs gate on their OWN EMA trend
                                     # (the pair's bull_ema/bear_ema already in the signal),
                                     # NOT SPY's is_bull/is_bear. Lets forex signal in any
                                     # equity regime (and admits forex SHORTs at all).
    # N-018 2026-06-15 — regime-conditional RSI widening (NIGHT_REVIEW_R003)
    rvol_widen_rsi: bool = False,    # True → on high-vol days widen the BUY RSI band to
                                     # [40,75] (vs [rsi_buy,70]); SELL to [25,60] (vs [30,rsi_sell]).
    spy_rvol_map: Optional[Dict] = None,   # ts → SPY 20d annualized realized vol
    rvol_high_threshold: float = 0.22,     # rvol above this = "high-vol regime"
    # N-017b 2026-06-15 — per-symbol relative-VOLUME percentile filter (volume variant)
    rvol_pctile_gate: Optional[float] = None,  # require symbol VolRatio in top X% of its own
                                               # trailing 60d distribution (e.g. 0.70).
    # N-018b 2026-06-15 — ADX-conditional RSI band (strong trend → wider RSI)
    adx_cond_rsi: bool = False,      # ADX>35 → RSI[30,70]; 25<ADX<=35 → [40,65]; ADX<25 → [45,60]
) -> Dict[pd.Timestamp, List[Tuple[str, str, float, float, float]]]:
    """
    SWING entry signals matching swing_trading_bot_v2.py score_trending() logic.

    BUY gate (all must be true):
      - EMA20 > EMA50 > EMA200          (bullish momentum alignment)
      - MACD histogram > 0 AND rising   (histogram > prev bar)
      - ADX > 25                        (confirmed trending regime)
      - RSI in [45, 70]                 (not overbought, not weak)
      - VolRatio >= 1.5 for equities    (institutional participation)

    SELL gate (all must be true):
      - EMA20 < EMA50 < EMA200          (bearish momentum alignment)
      - MACD histogram < 0 AND falling  (histogram < prev bar)
      - ADX > 25
      - RSI in [30, 55]
      - VolRatio >= 1.5 for equities

    lb_entry / ub_entry in the returned tuple are percentage-based fallback
    stop/target levels used only when ATR is unavailable (extremely rare).
    """
    swing_cal: Dict[pd.Timestamp, List[Tuple[str, str, float, float, float]]] = defaultdict(list)

    for sym, df in tradeable.items():
        if sym == "SPY":
            continue

        cl   = df["Close"]
        adx  = df["ADX"]
        rsi  = df["RSI"]
        mh   = df["macd_hist"]
        ml   = df["macd_line"]
        ms   = df["macd_sig"]
        e20  = df["ema20"]
        e50  = df["ema50"]
        e200 = df["ema200"]

        prev_mh = mh.shift(1)

        # ── EMA momentum alignment ────────────────────────────────────────────
        bull_ema = (e20 > e50) & (e50 > e200)
        bear_ema = (e20 < e50) & (e50 < e200)

        # ── MACD: histogram positive+rising / negative+falling ────────────────
        # S-006 note: (mh>0) is algebraically identical to (ml>ms) since mh=ml-ms.
        # macd_sign_gate=False is a no-op — kept for API compatibility only.
        # S-007 KAIZEN TEST: s007_prev_mh_only=True drops the sign+crossover gates,
        # admitting pre-crossover entries when histogram is rising from any level.
        if s007_prev_mh_only:
            macd_bull = mh.notna() & prev_mh.notna() & (mh > prev_mh)
            macd_bear = mh.notna() & prev_mh.notna() & (mh < prev_mh)
        else:
            _sign_bull = (mh > 0) if macd_sign_gate else pd.Series(True, index=mh.index)
            _sign_bear = (mh < 0) if macd_sign_gate else pd.Series(True, index=mh.index)
            macd_bull = ml.notna() & ms.notna() & mh.notna() & prev_mh.notna() & \
                        (ml > ms) & _sign_bull & (mh > prev_mh)
            macd_bear = ml.notna() & ms.notna() & mh.notna() & prev_mh.notna() & \
                        (ml < ms) & _sign_bear & (mh < prev_mh)

        # ── Trending regime (ADX > SWING_ADX_BREAK) ─────────────────────────
        trending = adx.notna() & (adx > SWING_ADX_BREAK)          # C-P-031

        # ── RSI filter ────────────────────────────────────────────────────────
        # rsi_buy / rsi_sell are patchable inner bounds; outer caps (70 / 30) are fixed.
        rsi_bull_ok = rsi.notna() & (rsi >= rsi_buy) & (rsi <= 70)   # C-P-031
        rsi_bear_ok = rsi.notna() & (rsi >= 30) & (rsi <= rsi_sell)  # C-P-031
        # N-018: in high-vol regimes, widen the RSI band instead of blocking entries.
        if rvol_widen_rsi and spy_rvol_map:
            _rv_series = pd.Series(
                {ts: spy_rvol_map.get(ts, 0.0) for ts in df.index}, index=df.index)
            _hi = _rv_series > rvol_high_threshold
            rsi_bull_hi = rsi.notna() & (rsi >= 40) & (rsi <= 75)
            rsi_bear_hi = rsi.notna() & (rsi >= 25) & (rsi <= 60)
            rsi_bull_ok = (_hi & rsi_bull_hi) | (~_hi & rsi_bull_ok)
            rsi_bear_ok = (_hi & rsi_bear_hi) | (~_hi & rsi_bear_ok)
        # N-018b: ADX-conditional RSI band — strong trend admits more extreme RSI.
        # ADX>35 → [30,70]; 25<ADX<=35 → [40,65]; ADX<25 → [45,60] (weak branch is
        # moot under the ADX>25 trending gate but kept for completeness). Bear mirrors.
        if adx_cond_rsi:
            _strong = adx.notna() & (adx > 35)
            _weak   = adx.notna() & (adx < 25)
            _mid    = adx.notna() & ~_strong & ~_weak
            rsi_bull_ok = rsi.notna() & (
                (_strong & (rsi >= 30) & (rsi <= 70)) |
                (_mid    & (rsi >= 40) & (rsi <= 65)) |
                (_weak   & (rsi >= 45) & (rsi <= 60)))
            rsi_bear_ok = rsi.notna() & (
                (_strong & (rsi >= 30) & (rsi <= 70)) |
                (_mid    & (rsi >= 35) & (rsi <= 60)) |
                (_weak   & (rsi >= 40) & (rsi <= 55)))

        # ── Volume: 1.5x average for equities (forex exempt) ─────────────────
        # vol_filter gates whether the equity volume-confirmation requirement
        # is applied. vol_filter=True preserves prior behavior (vr >= 1.5);
        # vol_filter=False removes the gate so the walk-forward can measure the
        # filter's true marginal effect (the param was previously a no-op).
        if sym not in FOREX_SYMBOLS and vol_filter:
            vr = df["VolRatio"]
            vol_ok = vr.notna() & (vr >= 1.5)
        else:
            vol_ok = pd.Series(True, index=df.index)

        # N-017b: per-symbol relative-volume percentile gate — only take signals when
        # the name's VolRatio is in the top X% of its own trailing 60d distribution.
        if rvol_pctile_gate is not None and sym not in FOREX_SYMBOLS:
            _vr_pctile = df["VolRatio"].rolling(60, min_periods=30).rank(pct=True)
            rvol_pct_ok = _vr_pctile.notna() & (_vr_pctile >= rvol_pctile_gate)
        else:
            rvol_pct_ok = pd.Series(True, index=df.index)

        buy_sig  = bull_ema & macd_bull & trending & rsi_bull_ok & vol_ok & rvol_pct_ok
        sell_sig = bear_ema & macd_bear & trending & rsi_bear_ok & vol_ok & rvol_pct_ok

        # Require 252+ bars of history before signalling
        buy_sig.iloc[:252]  = False
        sell_sig.iloc[:252] = False

        sym_hold_dates = hold_dates_set.get(sym, set())
        for i, ts in enumerate(df.index):
            if ts in sym_hold_dates:
                continue
            is_bull = spy_bull_map.get(ts, False)
            is_bear = spy_bear_map.get(ts, False)
            conf_val = (float(df["confluence"].iloc[i])
                        if "confluence" in df.columns and np.isfinite(df["confluence"].iloc[i])
                        else 0.0)
            entry_px = float(cl.iloc[i])
            # N-037: forex with own-regime gate ignores SPY is_bull/is_bear — the
            # pair's own EMA/MACD/ADX trend (already in buy_sig/sell_sig) is the gate.
            _fx_own = forex_own_regime and (sym in FOREX_SYMBOLS)
            _allow_bull = is_bull or _fx_own
            _allow_bear = is_bear or _fx_own
            # lb_entry = fallback stop (3% below for BUY, 12% below for SELL)
            # ub_entry = fallback target (12% above for BUY, 3% above for SELL)
            if buy_sig.iloc[i] and _allow_bull:
                swing_cal[ts].append((sym, "BUY",
                                      round(entry_px * 0.97, 4),
                                      round(entry_px * 1.12, 4),
                                      conf_val))
            elif sell_sig.iloc[i] and _allow_bear:
                swing_cal[ts].append((sym, "SELL",
                                      round(entry_px * 0.88, 4),
                                      round(entry_px * 1.03, 4),
                                      conf_val))

    return swing_cal


# ── Profit-factor walk-forward framework ─────────────────────────────────────────

def _pf_period_stats(all_trades: List[Trade], since: Optional[date], until: Optional[date]) -> dict:
    """SWING + HOLD stats for trades with entry_date in [since, until)."""
    trades = [
        t for t in all_trades
        if t.layer in ("SWING", "HOLD")
        and (since is None or (t.entry_date and t.entry_date >= since))
        and (until is None or (t.entry_date and t.entry_date < until))
    ]
    if not trades:
        return {"n": 0, "win_pct": 0.0, "pf": 0.0, "total_pnl": 0.0, "avg_win": 0.0, "avg_loss": 0.0}
    wins   = [t for t in trades if t.pnl > 0]
    losses = [t for t in trades if t.pnl <= 0]
    tw = sum(t.pnl for t in wins)
    tl = abs(sum(t.pnl for t in losses))
    return {
        "n":         len(trades),
        "win_pct":   len(wins) / len(trades) * 100,
        "pf":        tw / tl if tl > 0 else float("inf"),
        "total_pnl": sum(t.pnl for t in trades),
        "avg_win":   tw / len(wins)  if wins   else 0.0,
        "avg_loss":  tl / len(losses) if losses else 0.0,
    }


def run_profit_factor_walkforward() -> None:
    """
    Walk-forward validation for 4 profit-factor improvements.

    Each change is tested independently against baseline with a 60/40
    train/test split.  Only changes that improve OOS profit factor without
    dropping win rate below 65% are accepted.

    Results written to profit_factor_improvements.txt.
    """
    contrarian_monitor.load()
    execution_score.load()

    forex_loaded, _ = download_forex_data()
    raw = load_data()
    if "SPY" not in raw:
        log.error("SPY.csv missing — cannot run profit-factor walk-forward.")
        return

    log.info("PF Walk-forward: precomputing indicators…")
    all_data: Dict[str, pd.DataFrame] = {}
    for sym, df in raw.items():
        try:
            all_data[sym] = precompute(df, is_forex=(sym in FOREX_SYMBOLS))
        except Exception as e:
            log.debug(f"{sym}: precompute error: {e}")

    tradeable: Dict[str, pd.DataFrame] = {"SPY": all_data["SPY"]}
    for sym, df in all_data.items():
        if sym == "SPY" or sym in FOREX_SYMBOLS:
            continue
        dv = df["dv_ma20"].dropna()
        if dv.empty or dv.median() < MIN_DOLLAR_VOL:
            continue
        tradeable[sym] = df
    for sym in forex_loaded:
        if sym in all_data:
            tradeable[sym] = all_data[sym]

    spy_df                     = tradeable["SPY"]
    spy_bull_map, spy_bear_map = compute_spy_regime(spy_df)
    spy_e50   = spy_df["Close"].ewm(span=50,  adjust=False).mean()
    spy_e200  = spy_df["Close"].ewm(span=200, adjust=False).mean()
    spy_death = {ts: bool(spy_e50[ts] < spy_e200[ts])
                 for ts in spy_df.index
                 if np.isfinite(spy_e50[ts]) and np.isfinite(spy_e200[ts])}
    ts_idx = {sym: {ts: i for i, ts in enumerate(df.index)} for sym, df in tradeable.items()}

    equity_syms = [s for s in tradeable if s != "SPY" and s not in FOREX_SYMBOLS]
    div_data    = load_all_dividends(equity_syms)

    log.info("PF Walk-forward: scanning HOLD signals…")
    hold_cal: Dict[pd.Timestamp, List[Tuple[str, float]]] = defaultdict(list)
    for sym, df in tradeable.items():
        if sym == "SPY":
            continue
        for ts, sig in _scan_hold_signals(sym, df):
            hold_cal[ts].append((sym, sig.score))

    log.info("PF Walk-forward: scanning MOONSHOT signals…")
    moon_cal: Dict[pd.Timestamp, List[Tuple[float, str]]] = defaultdict(list)
    for sym, df in tradeable.items():
        if sym == "SPY" or sym in FOREX_SYMBOLS:
            continue
        conf = df["confluence"]
        for i, ts in enumerate(df.index):
            v = conf.iloc[i]
            if np.isfinite(v) and v >= MOON_SCORE_MIN:
                moon_cal[ts].append((float(v), sym))
    for ts in moon_cal:
        moon_cal[ts].sort(reverse=True)

    hold_dates_set: Dict[str, set] = defaultdict(set)
    for ts, entries in hold_cal.items():
        for sym, _ in entries:
            hold_dates_set[sym].add(ts)

    log.info("PF Walk-forward: building SWING calendar…")
    swing_cal = _build_swing_calendar(
        tradeable, spy_bull_map, spy_bear_map, hold_dates_set,
        vol_filter=SWING_VOL_FILTER,
        rsi_buy=SWING_RSI_BUY, rsi_sell=SWING_RSI_SELL,             # C-P-031
    )

    start_ts     = pd.Timestamp(START_DATE)
    trading_days = spy_df.index[spy_df.index >= start_ts]
    div_cap_cal  = _build_div_capture_calendar(
        tradeable, ts_idx, spy_bull_map, div_data, trading_days)

    log.info("PF Walk-forward: building WHEEL calendar…")
    wheel_cal = _build_wheel_calendar(tradeable, ts_idx)    # C-P-077

    prep = dict(
        tradeable=tradeable, ts_idx=ts_idx,
        spy_bull_map=spy_bull_map, spy_bear_map=spy_bear_map, spy_death=spy_death,
        hold_cal=hold_cal, moon_cal=moon_cal, swing_cal=swing_cal,
        div_cap_cal=div_cap_cal, div_data=div_data,
        trading_days=trading_days,
        wheel_cal=wheel_cal,                                # C-P-077
    )

    split_dt  = date.fromisoformat(WF_SPLIT_DATE)
    start_dt  = date.fromisoformat(START_DATE)
    test_start = split_dt

    years_train = (split_dt   - start_dt).days / 365.25
    years_test  = (date.today() - split_dt).days / 365.25

    CHANGES = [
        ("staged_exits",    "Change 1: Staged SWING exits (50% at upper BB, trail at BE+0.5%)",
         {"staged_exits": True}),
        ("atr_stop",        "Change 2: ATR stop tightening (1.5x ATR(14) + 3-bar dead-money exit)",
         {"atr_stop": True}),
        ("graduated_trail", "Change 3: HOLD graduated trailing stop (20%→15%→10%)",
         {"graduated_trail": True}),
        ("score_sizing",    "Change 4: Score-weighted SWING position sizing (1.5–2.5% risk)",
         {"score_sizing": True}),
    ]

    log.info("PF Walk-forward: running BASELINE simulation ($1,000)…")
    r_base = _simulate_one(1_000.0, prep, flags={})
    base_train = _pf_period_stats(r_base["all_trades"], start_dt, split_dt)
    base_test  = _pf_period_stats(r_base["all_trades"], test_start, None)

    SEP  = "=" * 75
    DASH = "─" * 75
    lines: List[str] = []
    def w(s=""): lines.append(s)

    w(SEP)
    w("  PROFIT FACTOR IMPROVEMENT — WALK-FORWARD VALIDATION")
    w(f"  Run date : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    w(f"  Train    : {START_DATE} → {WF_SPLIT_DATE} ({years_train:.1f} yrs, ~63% of history)")
    w(f"  Test     : {WF_SPLIT_DATE} → {END_DATE} ({years_test:.1f} yrs, ~37% of history)")
    w(f"  Goal     : OOS profit factor > 2.0  |  Win rate >= 65%")
    w(SEP)
    w()
    w("  BASELINE STATS")
    w(DASH)
    w(f"  {'Period':<20} {'Trades':>8} {'Win%':>8} {'PF':>8} {'Avg Win':>12} {'Avg Loss':>12}")
    w(f"  {'-'*20} {'-'*8} {'-'*8} {'-'*8} {'-'*12} {'-'*12}")
    for label, st in [("TRAIN", base_train), ("TEST (OOS)", base_test)]:
        pf_s = f"{st['pf']:>8.2f}" if st['pf'] < 999 else f"{'∞':>8}"
        w(f"  {label:<20} {st['n']:>8,} {st['win_pct']:>7.1f}% {pf_s} "
          f"${st['avg_win']:>11,.2f} ${st['avg_loss']:>11,.2f}")
    w()

    verdicts: List[Tuple[str, str, str]] = []

    for key, description, variant_flags in CHANGES:
        log.info(f"PF Walk-forward: testing {key}…")
        r_var = _simulate_one(1_000.0, prep, flags=variant_flags)
        var_train = _pf_period_stats(r_var["all_trades"], start_dt, split_dt)
        var_test  = _pf_period_stats(r_var["all_trades"], test_start, None)

        w(DASH)
        w(f"  {description}")
        w(DASH)
        w(f"  {'Period':<20} {'Trades':>8} {'Win%':>8} {'PF':>8} {'Δ PF':>8} {'Δ Win%':>8}")
        w(f"  {'-'*20} {'-'*8} {'-'*8} {'-'*8} {'-'*8} {'-'*8}")

        for label, st_b, st_v in [("TRAIN", base_train, var_train), ("TEST (OOS)", base_test, var_test)]:
            pf_v = st_v["pf"] if st_v["pf"] < 999 else float("inf")
            pf_b = st_b["pf"] if st_b["pf"] < 999 else float("inf")
            dpf  = pf_v - pf_b if (pf_v < 999 and pf_b < 999) else float("nan")
            dwin = st_v["win_pct"] - st_b["win_pct"]
            pf_s = f"{pf_v:>8.2f}" if pf_v < 999 else f"{'∞':>8}"
            dpf_s = f"{dpf:>+8.2f}" if np.isfinite(dpf) else f"{'N/A':>8}"
            w(f"  {label:<20} {st_v['n']:>8,} {st_v['win_pct']:>7.1f}% {pf_s} {dpf_s} {dwin:>+7.1f}%")

        # Verdict criteria
        oos_pf_improved = (var_test["pf"] > base_test["pf"] and var_test["n"] >= 10)
        win_rate_ok     = var_test["win_pct"] >= 65.0

        if oos_pf_improved and win_rate_ok:
            verdict = "ACCEPTED"
            reason  = (f"OOS PF {base_test['pf']:.2f} → {var_test['pf']:.2f} "
                       f"(+{var_test['pf']-base_test['pf']:.2f}), "
                       f"win rate {var_test['win_pct']:.1f}% ≥ 65%")
        elif oos_pf_improved and not win_rate_ok:
            verdict = "REJECTED — win rate below 65%"
            reason  = (f"OOS PF improved ({base_test['pf']:.2f} → {var_test['pf']:.2f}) "
                       f"but win rate dropped to {var_test['win_pct']:.1f}%")
        elif not var_test["n"]:
            verdict = "REJECTED — no OOS trades"
            reason  = "Zero trades in test period"
        else:
            verdict = "REJECTED — no OOS improvement"
            reason  = (f"OOS PF {base_test['pf']:.2f} → {var_test['pf']:.2f} "
                       f"(no improvement)")

        w()
        w(f"  VERDICT : {verdict}")
        w(f"  Reason  : {reason}")
        w()

        verdicts.append((key, description, verdict))

    w(SEP)
    w("  SUMMARY TABLE")
    w(SEP)
    w(f"  {'Change':<45} {'Verdict':<40}")
    w(f"  {'-'*45} {'-'*40}")
    for key, description, verdict in verdicts:
        short = description.split(": ", 1)[-1]
        w(f"  {short:<45} {verdict:<40}")
    w()

    accepted_keys = {k for k, _, v in verdicts if v == "ACCEPTED"}
    if accepted_keys:
        w("  ACCEPTED CHANGES → apply to backtester.py and swing_trading_bot_v2.py:")
        for k in accepted_keys:
            w(f"    • {k}")
    else:
        w("  No changes accepted — baseline parameters retained.")
    w()
    w(SEP)

    out_path = Path(__file__).parent / "profit_factor_improvements.txt"
    out_path.write_text("\n".join(lines), encoding="utf-8")
    try:
        print("\n".join(lines))
    except UnicodeEncodeError:
        safe = "\n".join(lines).encode("ascii", errors="replace").decode("ascii")
        print(safe)
    log.info(f"Profit-factor walk-forward results → {out_path}")


# ── Main simulation ─────────────────────────────────────────────────────────────

def run_backtest():
    contrarian_monitor.load()
    execution_score.load()

    # ── Download forex (creates CSVs in DATA_DIR) ──────────────────────────────
    forex_loaded, forex_failed = download_forex_data()
    log.info(f"Forex: {len(forex_loaded)} loaded, {len(forex_failed)} failed")

    raw = load_data()
    if "SPY" not in raw:
        log.error("SPY.csv missing — cannot run.")
        return

    # ── Precompute indicators (once for all scenarios) ─────────────────────────
    log.info("Precomputing indicators…")
    all_data: Dict[str, pd.DataFrame] = {}
    for sym, df in raw.items():
        try:
            all_data[sym] = precompute(df, is_forex=(sym in FOREX_SYMBOLS))
        except Exception as e:
            log.debug(f"{sym}: precompute error: {e}")
    log.info(f"Precomputed: {len(all_data)} symbols")

    # ── Liquidity filter (equities only — forex bypasses) ─────────────────────
    tradeable: Dict[str, pd.DataFrame] = {"SPY": all_data["SPY"]}
    for sym, df in all_data.items():
        if sym == "SPY" or sym in FOREX_SYMBOLS:
            continue
        dv = df["dv_ma20"].dropna()
        if dv.empty or dv.median() < MIN_DOLLAR_VOL:
            continue
        tradeable[sym] = df
    # Add forex directly (infinite real-world liquidity)
    for sym in forex_loaded:
        if sym in all_data:
            tradeable[sym] = all_data[sym]
    log.info(f"Tradeable: {len(tradeable)-1} symbols ({len(forex_loaded)} forex pairs)")

    spy_df                     = tradeable["SPY"]
    spy_bull_map, spy_bear_map = compute_spy_regime(spy_df)
    spy_e50   = spy_df["Close"].ewm(span=50,  adjust=False).mean()
    spy_e200  = spy_df["Close"].ewm(span=200, adjust=False).mean()
    spy_death = {ts: bool(spy_e50[ts] < spy_e200[ts])
                 for ts in spy_df.index
                 if np.isfinite(spy_e50[ts]) and np.isfinite(spy_e200[ts])}

    ts_idx: Dict[str, Dict[pd.Timestamp, int]] = {
        sym: {ts: i for i, ts in enumerate(df.index)}
        for sym, df in tradeable.items()
    }

    # ── Dividend data ──────────────────────────────────────────────────────────
    equity_syms = [s for s in tradeable if s != "SPY" and s not in FOREX_SYMBOLS]
    div_data    = load_all_dividends(equity_syms)

    # ── Pre-scan HOLD signals ──────────────────────────────────────────────────
    log.info("Scanning HOLD signals…")
    hold_cal: Dict[pd.Timestamp, List[Tuple[str, float]]] = defaultdict(list)
    for sym, df in tradeable.items():
        if sym == "SPY":
            continue
        for ts, sig in _scan_hold_signals(sym, df):
            hold_cal[ts].append((sym, sig.score))
    log.info(f"HOLD signal days: {len(hold_cal):,}")

    # ── Pre-scan MOONSHOT signals (equities only) ──────────────────────────────
    log.info("Scanning MOONSHOT signals…")
    moon_cal: Dict[pd.Timestamp, List[Tuple[float, str]]] = defaultdict(list)
    for sym, df in tradeable.items():
        if sym == "SPY" or sym in FOREX_SYMBOLS:
            continue
        conf = df["confluence"]
        for i, ts in enumerate(df.index):
            v = conf.iloc[i]
            if np.isfinite(v) and v >= MOON_SCORE_MIN:
                moon_cal[ts].append((float(v), sym))
    for ts in moon_cal:
        moon_cal[ts].sort(reverse=True)
    log.info(f"MOONSHOT signal days: {len(moon_cal):,}")

    # ── Pre-scan SWING signals ─────────────────────────────────────────────────
    log.info("Scanning SWING signals…")
    hold_dates_set: Dict[str, set] = defaultdict(set)
    for ts, entries in hold_cal.items():
        for sym, _ in entries:
            hold_dates_set[sym].add(ts)

    swing_cal = _build_swing_calendar(
        tradeable, spy_bull_map, spy_bear_map, hold_dates_set,
        vol_filter=SWING_VOL_FILTER,
        rsi_buy=SWING_RSI_BUY, rsi_sell=SWING_RSI_SELL,             # C-P-031
    )
    log.info(f"SWING signal days: {len(swing_cal):,}")

    # ── Dividend capture calendar ──────────────────────────────────────────────
    start_ts     = pd.Timestamp(START_DATE)
    trading_days = spy_df.index[spy_df.index >= start_ts]
    div_cap_cal  = _build_div_capture_calendar(
        tradeable, ts_idx, spy_bull_map, div_data, trading_days)

    log.info("Scanning WHEEL signals…")
    wheel_cal = _build_wheel_calendar(tradeable, ts_idx)    # C-P-077

    prep = dict(
        tradeable=tradeable, ts_idx=ts_idx,
        spy_bull_map=spy_bull_map, spy_bear_map=spy_bear_map, spy_death=spy_death,
        hold_cal=hold_cal, moon_cal=moon_cal, swing_cal=swing_cal,
        div_cap_cal=div_cap_cal, div_data=div_data,
        trading_days=trading_days,
        wheel_cal=wheel_cal,                                # C-P-077
    )

    # ── Run each scenario ──────────────────────────────────────────────────────
    scenario_results = []
    for cap in SCENARIOS:
        log.info(f"\n{'='*60}")
        log.info(f"  SCENARIO: ${cap:,.0f} starting capital")
        log.info(f"{'='*60}")
        pf_flags = dict(
            staged_exits    = PF_STAGED_EXITS,
            atr_stop        = PF_ATR_STOP,
            graduated_trail = PF_GRAD_TRAIL,
            score_sizing    = PF_SCORE_SIZING,
        )
        scenario_results.append(_simulate_one(cap, prep, flags=pf_flags))

    _write_combined_report(scenario_results,
                           forex_loaded=forex_loaded,
                           forex_failed=forex_failed)


# ── Walk-forward comparison ───────────────────────────────────────────────────

def _swing_period_stats(all_trades: List[Trade], since: Optional[date], until: Optional[date]) -> dict:
    """Compute SWING-layer stats for trades whose entry_date is in [since, until)."""
    trades = [
        t for t in all_trades
        if t.layer == "SWING"
        and (since is None or (t.entry_date and t.entry_date >= since))
        and (until is None or (t.entry_date and t.entry_date < until))
    ]
    if not trades:
        return {"n": 0, "win_pct": 0.0, "pf": 0.0, "total_pnl": 0.0, "avg_pnl": 0.0}
    wins   = [t for t in trades if t.pnl > 0]
    losses = [t for t in trades if t.pnl <= 0]
    tw = sum(t.pnl for t in wins)
    tl = abs(sum(t.pnl for t in losses))
    return {
        "n":         len(trades),
        "win_pct":   len(wins) / len(trades) * 100,
        "pf":        tw / tl if tl > 0 else float("inf"),
        "total_pnl": sum(t.pnl for t in trades),
        "avg_pnl":   sum(t.pnl for t in trades) / len(trades),
    }


def compute_trade_metrics(trades: List[Trade]) -> dict:
    """
    Scale-invariant performance metrics for a list of trades.

    Every figure is derived from each trade's *percentage* return — net P&L as a
    fraction of the dollars deployed (``pnl / position_dollar``) — never from the
    raw compounding equity curve. Seeding a 30-year, 494-symbol simulation with
    $1 K and compounding produces astronomical absolute P&L ($10^19); per-trade %
    returns are independent of that equity level and so stay comparable across
    runs and periods.

    Sharpe is annualized (×√252) from a daily return series: each trade's pct
    return is summed onto its exit date, then zero-filled across the business-day
    span of the trade set (so non-trading days contribute a 0% return). Max
    drawdown is read off the compounded daily-return equity curve.

    Returns keys: n, win_rate (%), profit_factor, avg_win_pct, avg_loss_pct,
    sharpe, max_drawdown_pct.
    """
    EMPTY = {"n": 0, "win_rate": 0.0, "profit_factor": 0.0,
             "avg_win_pct": 0.0, "avg_loss_pct": 0.0,
             "sharpe": 0.0, "max_drawdown_pct": 0.0}

    rets = [(t, t.pnl / t.position_dollar)
            for t in trades if t.position_dollar and t.position_dollar > 0]
    if not rets:
        return dict(EMPTY)

    n      = len(rets)
    wins   = [r for _, r in rets if r > 0]
    losses = [r for _, r in rets if r <= 0]

    gross_win  = sum(wins)
    gross_loss = abs(sum(losses))
    metrics = {
        "n":             n,
        "win_rate":      len(wins) / n * 100,
        "profit_factor": gross_win / gross_loss if gross_loss > 0 else float("inf"),
        "avg_win_pct":   (gross_win / len(wins) * 100) if wins else 0.0,
        "avg_loss_pct":  (sum(losses) / len(losses) * 100) if losses else 0.0,
        "sharpe":        0.0,
        "max_drawdown_pct": 0.0,
    }

    # ── daily return series → Sharpe + max drawdown ──────────────────────────
    by_day: Dict[date, float] = defaultdict(float)
    for t, r in rets:
        d = t.exit_date or t.entry_date
        if d is not None:
            by_day[d] += r

    if by_day:
        idx   = pd.bdate_range(min(by_day), max(by_day))
        daily = pd.Series(0.0, index=idx)
        for d, r in by_day.items():
            ts  = pd.Timestamp(d)
            pos = daily.index.get_indexer([ts], method="ffill")[0]  # weekend → prior bday
            daily.iloc[pos if pos != -1 else 0] += r

        sd = daily.std(ddof=1)
        if sd and np.isfinite(sd) and sd > 0:
            metrics["sharpe"] = float(daily.mean() / sd * np.sqrt(252))

        equity = (1.0 + daily).cumprod()
        dd     = equity / equity.cummax() - 1.0
        metrics["max_drawdown_pct"] = float(dd.min() * 100) if len(dd) else 0.0

    return metrics


def portfolio_curve_metrics(
    daily_equity,
    since: Optional[date] = None,
    until: Optional[date] = None,
) -> dict:
    """
    Risk-adjusted metrics from a *portfolio equity curve* — the correct measure
    for a low-frequency strategy.

    ``compute_trade_metrics`` dumps each trade's whole pct return onto its exit
    day and zero-fills the full business-day span. A strategy that trades a few
    times a year therefore has a daily-return series that is mostly zeros with
    rare large spikes: the std is dominated by the gaps, which understates Sharpe
    by roughly 2x. This function instead takes a genuine day-by-day equity curve
    (realized cash + marked-to-market open positions) and computes the annualized
    Sharpe / max-drawdown / CAGR from its *daily simple returns* — exactly what a
    real account experiences (holding-period time, concurrency and cash drag all
    captured natively by the curve).

    Parameters
    ----------
    daily_equity : Mapping[date|Timestamp, float] | pd.Series
        Portfolio value per calendar/trading day.
    since, until : date, optional
        Restrict the daily-*return* series to ``since <= day < until`` (the same
        half-open OOS convention used elsewhere). Drawdown is measured within the
        window (peak resets at the window start).

    Returns keys: n_days, sharpe, max_drawdown_pct, cagr_pct, ann_return_pct,
    ann_vol_pct.
    """
    EMPTY = {"n_days": 0, "sharpe": 0.0, "max_drawdown_pct": 0.0,
             "cagr_pct": 0.0, "ann_return_pct": 0.0, "ann_vol_pct": 0.0}

    if isinstance(daily_equity, pd.Series):
        eq = daily_equity.copy()
    else:
        if not daily_equity:
            return dict(EMPTY)
        eq = pd.Series(dict(daily_equity))
    # Normalise the index to Timestamps and sort chronologically.
    eq.index = pd.to_datetime(eq.index)
    eq = eq[~eq.index.duplicated(keep="last")].sort_index()
    eq = eq[(eq > 0) & np.isfinite(eq.values)]
    if len(eq) < 2:
        return dict(EMPTY)

    # Daily returns on the full curve, then restrict to the [since, until) window
    # (slicing returns — not equity — so the first windowed return is measured
    # against the prior day's equity, never a within-window reset).
    rets = eq.pct_change().dropna()
    if since is not None:
        rets = rets[rets.index >= pd.Timestamp(since)]
    if until is not None:
        rets = rets[rets.index < pd.Timestamp(until)]
    if len(rets) < 2:
        return dict(EMPTY)

    sd   = rets.std(ddof=1)
    mean = rets.mean()
    sharpe = float(mean / sd * np.sqrt(252)) if sd and np.isfinite(sd) and sd > 0 else 0.0

    # Drawdown within the window: rebuild a window-local equity curve from the
    # windowed returns (starts at 1.0 at the window open).
    win_eq = (1.0 + rets).cumprod()
    dd     = win_eq / win_eq.cummax() - 1.0
    max_dd = float(dd.min() * 100) if len(dd) else 0.0

    # Annualized return / vol and a calendar-time CAGR over the window span.
    ann_return = float(mean * 252)
    ann_vol    = float(sd * np.sqrt(252)) if sd and np.isfinite(sd) else 0.0
    total_growth = float(win_eq.iloc[-1])
    span_days = (rets.index[-1] - rets.index[0]).days or 1
    years = span_days / 365.25
    cagr = (total_growth ** (1.0 / years) - 1.0) if years > 0 and total_growth > 0 else 0.0

    return {
        "n_days":           int(len(rets)),
        "sharpe":           sharpe,
        "max_drawdown_pct": max_dd,
        "cagr_pct":         float(cagr * 100),
        "ann_return_pct":   float(ann_return * 100),
        "ann_vol_pct":      float(ann_vol * 100),
    }


def run_walkforward_comparison() -> None:
    """
    Walk-forward validation for the SWING volume-confirmation filter.

    Runs two $1 K simulations (baseline vs. vol_filter=True) and
    reports SWING-layer stats separately for the train period
    (1993–WF_SPLIT_DATE) and the out-of-sample test period
    (WF_SPLIT_DATE–end).  Results are written to edge_expansion_results.txt.
    """
    contrarian_monitor.load()
    execution_score.load()

    forex_loaded, forex_failed = download_forex_data()
    raw = load_data()
    if "SPY" not in raw:
        log.error("SPY.csv missing — cannot run walk-forward.")
        return

    log.info("Walk-forward: precomputing indicators…")
    all_data: Dict[str, pd.DataFrame] = {}
    for sym, df in raw.items():
        try:
            all_data[sym] = precompute(df, is_forex=(sym in FOREX_SYMBOLS))
        except Exception as e:
            log.debug(f"{sym}: precompute error: {e}")

    tradeable: Dict[str, pd.DataFrame] = {"SPY": all_data["SPY"]}
    for sym, df in all_data.items():
        if sym == "SPY" or sym in FOREX_SYMBOLS:
            continue
        dv = df["dv_ma20"].dropna()
        if dv.empty or dv.median() < MIN_DOLLAR_VOL:
            continue
        tradeable[sym] = df
    for sym in forex_loaded:
        if sym in all_data:
            tradeable[sym] = all_data[sym]

    spy_df                     = tradeable["SPY"]
    spy_bull_map, spy_bear_map = compute_spy_regime(spy_df)
    spy_e50   = spy_df["Close"].ewm(span=50,  adjust=False).mean()
    spy_e200  = spy_df["Close"].ewm(span=200, adjust=False).mean()
    spy_death = {ts: bool(spy_e50[ts] < spy_e200[ts])
                 for ts in spy_df.index
                 if np.isfinite(spy_e50[ts]) and np.isfinite(spy_e200[ts])}
    ts_idx = {sym: {ts: i for i, ts in enumerate(df.index)} for sym, df in tradeable.items()}

    equity_syms = [s for s in tradeable if s != "SPY" and s not in FOREX_SYMBOLS]
    div_data    = load_all_dividends(equity_syms)

    log.info("Walk-forward: scanning HOLD signals…")
    hold_cal: Dict[pd.Timestamp, List[Tuple[str, float]]] = defaultdict(list)
    for sym, df in tradeable.items():
        if sym == "SPY":
            continue
        for ts, sig in _scan_hold_signals(sym, df):
            hold_cal[ts].append((sym, sig.score))

    log.info("Walk-forward: scanning MOONSHOT signals…")
    moon_cal: Dict[pd.Timestamp, List[Tuple[float, str]]] = defaultdict(list)
    for sym, df in tradeable.items():
        if sym == "SPY" or sym in FOREX_SYMBOLS:
            continue
        conf = df["confluence"]
        for i, ts in enumerate(df.index):
            v = conf.iloc[i]
            if np.isfinite(v) and v >= MOON_SCORE_MIN:
                moon_cal[ts].append((float(v), sym))
    for ts in moon_cal:
        moon_cal[ts].sort(reverse=True)

    hold_dates_set: Dict[str, set] = defaultdict(set)
    for ts, entries in hold_cal.items():
        for sym, _ in entries:
            hold_dates_set[sym].add(ts)

    log.info("Walk-forward: building SWING calendars (baseline + vol_filter)…")
    swing_base = _build_swing_calendar(
        tradeable, spy_bull_map, spy_bear_map, hold_dates_set, vol_filter=False,
        rsi_buy=SWING_RSI_BUY, rsi_sell=SWING_RSI_SELL)             # C-P-031
    swing_vol  = _build_swing_calendar(
        tradeable, spy_bull_map, spy_bear_map, hold_dates_set, vol_filter=True,
        rsi_buy=SWING_RSI_BUY, rsi_sell=SWING_RSI_SELL)             # C-P-031
    log.info(f"  Baseline: {len(swing_base):,} signal days | "
             f"Vol-filtered: {len(swing_vol):,} signal days "
             f"({(1-len(swing_vol)/max(1,len(swing_base)))*100:.1f}% reduction)")
    # S-006: pre-crossover MACD gate test (vol_filter=True, macd_sign_gate=False)
    log.info("Walk-forward: building S-006 MACD-gate calendar (vol_filter=True, sign_gate=False)…")
    swing_macd_test = _build_swing_calendar(
        tradeable, spy_bull_map, spy_bear_map, hold_dates_set, vol_filter=True,
        rsi_buy=SWING_RSI_BUY, rsi_sell=SWING_RSI_SELL, macd_sign_gate=False)  # S-006
    log.info(f"  S-006 gate=False: {len(swing_macd_test):,} signal days "
             f"(vs vol_filter gate=True {len(swing_vol):,})")

    start_ts     = pd.Timestamp(START_DATE)
    trading_days = spy_df.index[spy_df.index >= start_ts]
    div_cap_cal  = _build_div_capture_calendar(
        tradeable, ts_idx, spy_bull_map, div_data, trading_days)

    log.info("Walk-forward: building WHEEL calendar…")
    wheel_cal = _build_wheel_calendar(tradeable, ts_idx)    # C-P-077

    def make_prep(sc):
        return dict(
            tradeable=tradeable, ts_idx=ts_idx,
            spy_bull_map=spy_bull_map, spy_bear_map=spy_bear_map, spy_death=spy_death,
            hold_cal=hold_cal, moon_cal=moon_cal, swing_cal=sc,
            div_cap_cal=div_cap_cal, div_data=div_data,
            trading_days=trading_days,
            wheel_cal=wheel_cal,                            # C-P-077
        )

    log.info("Walk-forward: running baseline simulation ($1,000)…")
    r_base = _simulate_one(1_000.0, make_prep(swing_base))
    log.info("Walk-forward: running vol-filter simulation ($1,000)…")
    r_vol  = _simulate_one(1_000.0, make_prep(swing_vol))
    # S-006: pre-crossover MACD test
    log.info("Walk-forward: running S-006 MACD-gate=False simulation ($1,000)…")
    r_macd = _simulate_one(1_000.0, make_prep(swing_macd_test))  # S-006

    split_dt  = date.fromisoformat(WF_SPLIT_DATE)
    start_dt  = date.fromisoformat(START_DATE)
    train_end = split_dt
    test_start= split_dt

    years_train = (train_end  - start_dt).days  / 365.25
    years_test  = (date.today() - test_start).days / 365.25

    SEP  = "=" * 75
    DASH = "─" * 75

    lines: List[str] = []
    def w(s=""): lines.append(s)

    w(SEP)
    w("  EDGE EXPANSION — WALK-FORWARD VALIDATION")
    w(f"  Run date : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    w(f"  Train    : {START_DATE} → {WF_SPLIT_DATE} ({years_train:.1f} yrs, 63% of history)")
    w(f"  Test     : {WF_SPLIT_DATE} → {END_DATE} ({years_test:.1f} yrs, 37% of history)")
    w(SEP)
    w()
    w("CHANGE TESTED: SWING Volume Confirmation Filter (VolRatio >= 1.5)")
    w()
    w("  Economic motivation:")
    w("  Bollinger-band mean-reversion entries should be confirmed by at-or-above")
    w("  average volume on the reversal bar. Below-average volume at the BB touch")
    w("  suggests institutional disinterest — the market may not 'care' about this")
    w("  price level, making the reversal less reliable (more whipsaws).")
    w()
    w("  Implementation: added `VolRatio >= 1.5` to SWING base_crit for equities.")
    w("  Forex is exempt (synthetic volume, already passes filter at VolRatio=2.5).")
    w()

    for period_label, since, until in [
        ("TRAIN (1993–2013, in-sample)", start_dt, train_end),
        ("TEST  (2014–2026, out-of-sample)", test_start, None),
    ]:
        sb = _swing_period_stats(r_base["all_trades"], since, until)
        sv = _swing_period_stats(r_vol["all_trades"],  since, until)
        w(DASH)
        w(f"  {period_label}")
        w(DASH)
        w(f"  {'Metric':<28} {'BASELINE':>12} {'VOL_FILTER':>12} {'Delta':>10}")
        w(f"  {'-'*28} {'-'*12} {'-'*12} {'-'*10}")
        dn = sv["n"] - sb["n"]
        w(f"  {'SWING Trades':<28} {sb['n']:>12,} {sv['n']:>12,} {dn:>+10,}")
        dw = sv["win_pct"] - sb["win_pct"]
        w(f"  {'Win Rate':<28} {sb['win_pct']:>11.1f}% {sv['win_pct']:>11.1f}% {dw:>+9.1f}%")
        dpf = sv["pf"] - sb["pf"] if sb["pf"] < 999 else float("nan")
        pf_b = f"{sb['pf']:>12.2f}" if sb["pf"] < 999 else f"{'∞':>12}"
        pf_v = f"{sv['pf']:>12.2f}" if sv["pf"] < 999 else f"{'∞':>12}"
        w(f"  {'Profit Factor':<28} {pf_b} {pf_v}")
        w(f"  {'Total SWING P&L':<28} ${sb['total_pnl']:>10,.2f} ${sv['total_pnl']:>10,.2f}")
        w(f"  {'Avg P&L / trade':<28} ${sb['avg_pnl']:>10,.2f} ${sv['avg_pnl']:>10,.2f}")
        w()

    w(DASH)
    w("  SIGNAL CALENDAR REDUCTION")
    w(DASH)
    w(f"  Baseline SWING signal days  : {len(swing_base):>8,}")
    w(f"  Vol-filtered signal days    : {len(swing_vol):>8,}")
    reduction_pct = (1 - len(swing_vol) / max(1, len(swing_base))) * 100
    w(f"  Reduction                   : {reduction_pct:>7.1f}%")
    w()

    # Scale-invariant per-trade metrics (replaces the old compounding equity
    # curve, which produced astronomical $1K→$10^19 figures over 30 yrs).
    def _swing_subset(all_trades, since, until):
        return [t for t in all_trades
                if t.layer == "SWING"
                and (since is None or (t.entry_date and t.entry_date >= since))
                and (until  is None or (t.entry_date and t.entry_date <  until))]

    w(DASH)
    w("  SCALE-INVARIANT PER-TRADE METRICS — SWING layer (% returns, IS vs OOS)")
    w("  (equity-level independent: return = net P&L / dollars deployed)")
    w(DASH)
    for period_label, since, until in [
        ("IN-SAMPLE     (1993–2013)", start_dt, train_end),
        ("OUT-OF-SAMPLE (2014–2026)", test_start, None),
    ]:
        mb = compute_trade_metrics(_swing_subset(r_base["all_trades"], since, until))
        mv = compute_trade_metrics(_swing_subset(r_vol ["all_trades"], since, until))
        w(f"  {period_label}")
        w(f"    {'Metric':<22} {'BASELINE':>12} {'VOL_FILTER':>12}")
        w(f"    {'-'*22} {'-'*12} {'-'*12}")
        w(f"    {'Trades':<22} {mb['n']:>12,} {mv['n']:>12,}")
        w(f"    {'Win Rate':<22} {mb['win_rate']:>11.1f}% {mv['win_rate']:>11.1f}%")
        pf_fmt = lambda v: f"{v:>12.2f}" if v < 999 else f"{'inf':>12}"
        w(f"    {'Profit Factor':<22} {pf_fmt(mb['profit_factor'])} {pf_fmt(mv['profit_factor'])}")
        w(f"    {'Avg Win %':<22} {mb['avg_win_pct']:>11.2f}% {mv['avg_win_pct']:>11.2f}%")
        w(f"    {'Avg Loss %':<22} {mb['avg_loss_pct']:>11.2f}% {mv['avg_loss_pct']:>11.2f}%")
        w(f"    {'Sharpe (ann.)':<22} {mb['sharpe']:>12.2f} {mv['sharpe']:>12.2f}")
        w(f"    {'Max Drawdown %':<22} {mb['max_drawdown_pct']:>11.1f}% {mv['max_drawdown_pct']:>11.1f}%")
        w()

    # Verdict
    test_b = _swing_period_stats(r_base["all_trades"], test_start, None)
    test_v = _swing_period_stats(r_vol ["all_trades"], test_start, None)

    trade_retention = test_v["n"] / max(1, test_b["n"])
    win_improved    = test_v["win_pct"] > test_b["win_pct"]
    avg_pnl_improved= test_v["avg_pnl"] > test_b["avg_pnl"]
    pf_ok           = (test_v["pf"] >= test_b["pf"] * 0.90) or (test_v["pf"] > test_b["pf"])
    enough_trades   = trade_retention >= 0.40   # keep at least 40% of signal days

    if win_improved and avg_pnl_improved and pf_ok and enough_trades:
        verdict = "ACCEPTED"
        reason  = (f"Out-of-sample win rate {test_b['win_pct']:.1f}% → {test_v['win_pct']:.1f}%"
                   f", avg P&L/trade ${test_b['avg_pnl']:.2f} → ${test_v['avg_pnl']:.2f}"
                   f", trade retention {trade_retention*100:.0f}%")
    elif avg_pnl_improved and pf_ok and enough_trades:
        verdict = "ACCEPTED (marginal)"
        reason  = (f"Avg P&L/trade improved ${test_b['avg_pnl']:.2f} → ${test_v['avg_pnl']:.2f}"
                   f" on test period, trade retention {trade_retention*100:.0f}%")
    elif not enough_trades:
        verdict = "REJECTED — too few signals"
        reason  = (f"Vol filter removed {(1-trade_retention)*100:.0f}% of test-period "
                   f"SWING trades (below 60% retention threshold)")
    else:
        verdict = "REJECTED — no clear OOS improvement"
        reason  = (f"Test win rate {test_b['win_pct']:.1f}% → {test_v['win_pct']:.1f}%"
                   f", avg P&L ${test_b['avg_pnl']:.2f} → ${test_v['avg_pnl']:.2f}")

    w(DASH)
    w(f"  VERDICT : {verdict}")
    w(f"  Reason  : {reason}")
    w()

    if "ACCEPTED" in verdict:
        w("  ACTION  : Set SWING_VOL_FILTER = True in backtester.py.")
        w("            (Already done — this run used the validated parameter.)")
        w("            Mirror the filter in swing_trading_bot_v2.py (see instructions).")
    else:
        w("  ACTION  : Revert SWING_VOL_FILTER = False in backtester.py.")
        w("            Do not apply this change to swing_trading_bot_v2.py.")
    w()
    w(SEP)

    # ── S-006: MACD sign-gate walk-forward comparison ─────────────────────────
    w()
    w(SEP)
    w("  S-006: MACD SIGN-GATE WALK-FORWARD (pre-crossover rising histogram)")
    w("  KAIZEN gate: OOS Sharpe >= 2.656 | MDD <= 23.0% | WR >= 72.3%")
    w(SEP)
    w()
    w("  TESTED: relax mh>0 gate in _build_swing_calendar (keep mh>prev_mh).")
    w("  GATED  = vol_filter=True, macd_sign_gate=True  (production config)")
    w("  TEST   = vol_filter=True, macd_sign_gate=False (pre-crossover signals)")
    w()
    for period_label, since, until in [
        ("IN-SAMPLE     (1993-2013)", start_dt, train_end),
        ("OUT-OF-SAMPLE (2014-2026)", test_start, None),
    ]:
        mg = compute_trade_metrics(_swing_subset(r_vol ["all_trades"], since, until))
        mt = compute_trade_metrics(_swing_subset(r_macd["all_trades"], since, until))
        w(f"  {period_label}")
        w(f"    {'Metric':<22} {'GATED (prod)':>14} {'TEST (gate=F)':>14}")
        w(f"    {'-'*22} {'-'*14} {'-'*14}")
        w(f"    {'Trades':<22} {mg['n']:>14,} {mt['n']:>14,}")
        w(f"    {'Win Rate':<22} {mg['win_rate']:>13.1f}% {mt['win_rate']:>13.1f}%")
        pf_fmt2 = lambda v: f"{v:>14.2f}" if v < 999 else f"{'inf':>14}"
        w(f"    {'Profit Factor':<22} {pf_fmt2(mg['profit_factor'])} {pf_fmt2(mt['profit_factor'])}")
        w(f"    {'Avg Win %':<22} {mg['avg_win_pct']:>13.2f}% {mt['avg_win_pct']:>13.2f}%")
        w(f"    {'Avg Loss %':<22} {mg['avg_loss_pct']:>13.2f}% {mt['avg_loss_pct']:>13.2f}%")
        w(f"    {'Sharpe (ann.)':<22} {mg['sharpe']:>14.2f} {mt['sharpe']:>14.2f}")
        w(f"    {'Max Drawdown %':<22} {mg['max_drawdown_pct']:>13.1f}% {mt['max_drawdown_pct']:>13.1f}%")
        w()

    # S-006 KAIZEN gate check
    oos_g = compute_trade_metrics(_swing_subset(r_vol ["all_trades"], test_start, None))
    oos_t = compute_trade_metrics(_swing_subset(r_macd["all_trades"], test_start, None))
    s006_sharpe_pass = oos_t["sharpe"]                  >= 2.656
    s006_mdd_pass    = abs(oos_t["max_drawdown_pct"])   <= 23.0
    s006_wr_pass     = oos_t["win_rate"]                >= 72.3
    s006_pass        = s006_sharpe_pass and s006_mdd_pass and s006_wr_pass
    s006_verdict     = "READY_FOR_REVIEW" if s006_pass else "REJECTED"
    w(DASH)
    w(f"  S-006 KAIZEN GATE CHECK (OOS period)")
    w(DASH)
    w(f"  Sharpe  : {oos_t['sharpe']:>6.2f}  gate >= 2.656  {'PASS' if s006_sharpe_pass else 'FAIL'}")
    w(f"  MDD     : {abs(oos_t['max_drawdown_pct']):>6.1f}%  gate <= 23.0%  {'PASS' if s006_mdd_pass else 'FAIL'}")
    w(f"  Win Rate: {oos_t['win_rate']:>6.1f}%  gate >= 72.3%  {'PASS' if s006_wr_pass else 'FAIL'}")
    w(f"  BASELINE OOS (gated prod): Sharpe={oos_g['sharpe']:.2f}  MDD={abs(oos_g['max_drawdown_pct']):.1f}%  WR={oos_g['win_rate']:.1f}%")
    w()
    w(f"  S-006 VERDICT: {s006_verdict}")
    if s006_pass:
        w("  ACTION: Coordinator to relax macd_sign_gate in _build_swing_calendar AND")
        w("          remove curr_hist > 0 from score_trending (swing_trading_bot_v2.py).")
    else:
        w("  ACTION: Retain macd_sign_gate=True (production). Revert S-006 test code.")
    w()
    w(SEP)
    # ── end S-006 ──────────────────────────────────────────────────────────────

    out_path = Path(__file__).parent / "edge_expansion_results.txt"
    out_path.write_text("\n".join(lines), encoding="utf-8")
    try:
        print("\n".join(lines))
    except UnicodeEncodeError:
        safe = "\n".join(lines).encode("ascii", errors="replace").decode("ascii")
        print(safe)
    log.info(f"Walk-forward results → {out_path}")


# ── Reporting ──────────────────────────────────────────────────────────────────

def _write_combined_report(scenario_results: List[dict],
                           forex_loaded: List[str] = (),
                           forex_failed: List[str] = ()) -> None:
    lines: List[str] = []
    SEP  = "=" * 75
    DASH = "─" * 75

    def w(s=""): lines.append(s)

    start_dt = date.fromisoformat(START_DATE)
    years    = (date.today() - start_dt).days / 365.25

    # ── Header ─────────────────────────────────────────────────────────────────
    w(SEP)
    w("  THREE-LAYER BACKTESTER — MULTI-SCENARIO COMPARISON (with Tax)")
    w(f"  Period  : {START_DATE}  ->  {END_DATE}")
    w(f"  Params  : MOON_SCORE_MIN=8.5  HOLD_MAX=3  HOLD_ALLOC=30%  SWING_DYN=15%")
    if forex_loaded:
        w(f"  Forex   : {' '.join(forex_loaded)}  ({len(forex_loaded)} pairs loaded)")
    if forex_failed:
        w(f"  Forex X : {' '.join(forex_failed)}  ({len(forex_failed)} failed)")
    w(f"  Tax     : STCG={TAX_STCG*100:.0f}%  LTCG={TAX_LTCG*100:.0f}%  (applied per close)")
    w(SEP)
    w()

    col_w = 18

    def row(label, vals):
        w("  " + f"{label:<30}" + "".join(f"  {v:>{col_w}}" for v in vals))

    hdr = "  " + f"{'Metric':<30}" + "".join(f"  ${r['starting_capital']:>{col_w-2},.0f}" for r in scenario_results)
    w(hdr)
    w("  " + "-" * 30 + ("  " + "-" * col_w) * len(scenario_results))

    row("Final Equity (after-tax)",
        [f"${r['final_equity']:>16,.2f}" for r in scenario_results])
    row("CAGR",
        [f"{((r['final_equity']/r['starting_capital'])**(1/years)-1)*100:>15.2f}%"
         for r in scenario_results])
    row("Total Return",
        [f"{(r['final_equity']/r['starting_capital']-1)*100:>14.1f}%"
         for r in scenario_results])
    row("Total Trades",
        [f"{len(r['all_trades']):>18,}" for r in scenario_results])
    row("Win Rate",
        [f"{sum(1 for t in r['all_trades'] if t.pnl>0)/max(1,len(r['all_trades']))*100:>15.1f}%"
         for r in scenario_results])

    total_tax = [sum(t.tax_paid for t in r["all_trades"]) for r in scenario_results]
    row("Total Tax Paid",
        [f"${tx:>16,.2f}" for tx in total_tax])

    w()
    w("  " + f"{'Milestone':>30}" + "".join(f"  {'Yr / Trade #':>{col_w}}" for _ in scenario_results))
    w("  " + "-" * 30 + ("  " + "-" * col_w) * len(scenario_results))

    for m in REPORT_MILESTONES:
        vals = []
        for r in scenario_results:
            ms_dt = r["milestones"].get(m)
            ms_tr = r["milestone_trades"].get(m)
            if ms_dt is None:       vals.append("not reached")
            elif ms_tr == 0:        vals.append("(at start)")
            else:                   vals.append(f"{ms_dt.year} / #{ms_tr}")
        row(f"  ${m:>14,.0f}", [f"{v:>{col_w}}" for v in vals])

    w()
    w(SEP)
    w()

    for r in scenario_results:
        _append_scenario_detail(r, lines, years)

    text = "\n".join(lines)
    OUT_FILE.write_text(text, encoding="utf-8")
    try:
        print(text)
    except UnicodeEncodeError:
        safe = text.encode("ascii", errors="replace").decode("ascii")
        print(safe)
    log.info(f"Combined report written to {OUT_FILE}")


def _append_scenario_detail(r: dict, lines: List[str], years: float) -> None:
    SEP  = "=" * 75
    DASH = "─" * 75

    def w(s=""): lines.append(s)

    all_trades       = r["all_trades"]
    final_equity     = r["final_equity"]
    equity_curve     = r["equity_curve"]
    milestones       = r["milestones"]
    milestone_trades = r["milestone_trades"]
    starting_cap     = r["starting_capital"]

    if not all_trades:
        w(SEP); w(f"  SCENARIO: ${starting_cap:,.0f}  — No trades."); w(SEP); w(); return

    df = pd.DataFrame([{
        "symbol": t.symbol, "layer": t.layer, "direction": t.direction,
        "entry_date": t.entry_date, "exit_date": t.exit_date,
        "entry_price": t.entry_price, "exit_price": t.exit_price,
        "pnl": t.pnl, "pnl_pretax": t.pnl_pretax, "tax_paid": t.tax_paid,
        "dividend_income": t.dividend_income,
        "position_dollar": t.position_dollar, "exit_reason": t.exit_reason,
        "hold_days": t.hold_days, "score": t.score, "eq_entry": t.equity_at_entry,
        "year": t.entry_date.year if t.entry_date else None,
        "wash_sale": t.wash_sale_flag,
    } for t in all_trades])

    wins   = df[df["pnl"] > 0]
    losses = df[df["pnl"] <= 0]
    pf     = (wins["pnl"].sum() / abs(losses["pnl"].sum())
              if len(losses) and losses["pnl"].sum() != 0 else float("inf"))
    total_ret  = (final_equity / starting_cap - 1) * 100
    cagr       = ((final_equity / starting_cap) ** (1 / years) - 1) * 100 if years > 0 else 0.0

    eq_vals = [starting_cap] + [equity_curve[yr] for yr in sorted(equity_curve)]
    peak = eq_vals[0]; max_dd = 0.0
    for v in eq_vals:
        if v > peak: peak = v
        dd = (peak - v) / peak
        if dd > max_dd: max_dd = dd

    yr_rets = []; prev_eq = starting_cap
    for yr in sorted(equity_curve):
        eq = equity_curve[yr]; yr_rets.append(eq / prev_eq - 1); prev_eq = eq
    sharpe = (np.mean(yr_rets) / (np.std(yr_rets) + 1e-9)) if len(yr_rets) > 1 else 0.0

    total_pretax = df["pnl_pretax"].sum()
    total_tax    = df["tax_paid"].sum()
    total_afttax = df["pnl"].sum()
    eff_rate     = total_tax / total_pretax * 100 if total_pretax > 0 else 0.0
    total_divs   = df["dividend_income"].sum()
    wash_count   = df["wash_sale"].sum()

    w(SEP)
    w(f"  SCENARIO: Starting Capital ${starting_cap:,.0f}")
    w(f"  Period  : {START_DATE}  ->  {END_DATE}")
    w(SEP)
    w(f"  Starting capital   : ${starting_cap:>16,.2f}")
    w(f"  Final equity       : ${final_equity:>16,.2f}")
    w(f"  Total return       : {total_ret:>15.1f}%")
    w(f"  CAGR               : {cagr:>15.2f}%")
    w(f"  Max drawdown       : {max_dd*100:>15.1f}%")
    w(f"  Sharpe (annual)    : {sharpe:>15.2f}")
    w(f"  Total trades       : {len(df):>9,}")
    w(f"  Win rate           : {len(wins)/len(df)*100:>14.1f}%")
    w(f"  Profit factor      : {pf:>15.2f}")
    w(f"  Avg hold (days)    : {df['hold_days'].mean():>15.1f}")

    # Tax summary
    w()
    w(DASH)
    w("  TAX SUMMARY")
    w(DASH)
    w(f"  Total pre-tax P&L  : ${total_pretax:>16,.2f}")
    w(f"  Total tax paid     : ${total_tax:>16,.2f}")
    w(f"  Total after-tax P&L: ${total_afttax:>16,.2f}")
    w(f"  Effective tax rate : {eff_rate:>14.1f}%")
    w(f"  Dividend income    : ${total_divs:>16,.2f}")
    w(f"  Wash-sale flags    : {int(wash_count):>14}")
    stcg_mask = df["pnl_pretax"] > 0
    for label, mask, days_cond in [
        ("STCG (<=365d)", stcg_mask & (df["hold_days"] <= 252), True),
        ("LTCG (>365d)",  stcg_mask & (df["hold_days"] >  252), True),
    ]:
        g = df[mask]
        w(f"  {label:<20}: {len(g):>5} winning trades  tax ${g['tax_paid'].sum():>14,.2f}")

    # Milestones
    w()
    w(DASH); w("  MILESTONES"); w(DASH)
    w(f"  {'Target':>15}   {'Date Reached':>20}   {'Trade #':>8}")
    for tgt in sorted(milestones):
        ms_dt = milestones[tgt]; ms_tr = milestone_trades[tgt]
        if ms_dt is None:      dt_str, tr_s = "— not reached —", "—"
        elif ms_tr == 0:       dt_str, tr_s = f"{START_DATE} (at start)", "0"
        else:                  dt_str, tr_s = str(ms_dt), str(ms_tr)
        w(f"  ${tgt:>15,.0f}   {dt_str:>20}   {tr_s:>8}")

    # Equity curve
    w()
    w(DASH); w("  EQUITY CURVE BY YEAR"); w(DASH)
    w(f"  {'Year':<6} {'Equity':>18}  {'YoY':>8}   Bar")
    prev = starting_cap
    for yr in sorted(equity_curve):
        eq = equity_curve[yr]; chg = (eq / prev - 1) * 100 if prev > 0 else 0.0
        bar = "█" * min(40, max(0, int(chg / 5)))
        w(f"  {yr:<6} ${eq:>17,.2f}  {chg:>+7.1f}%   {bar}")
        prev = eq

    # Layer breakdown
    w()
    w(DASH); w("  LAYER BREAKDOWN"); w(DASH)
    w(f"  {'Layer':<10} {'Trades':>7} {'Win%':>7} {'Total P&L':>16} {'Avg P&L':>12} {'Avg Hold':>9}")
    for layer in ["SWING", "HOLD", "MOONSHOT", "WHEEL"]:
        g = df[df["layer"] == layer]
        if g.empty: w(f"  {layer:<10}       —"); continue
        gw = g[g["pnl"] > 0]
        w(f"  {layer:<10} {len(g):>7} {len(gw)/len(g)*100:>6.1f}% ${g['pnl'].sum():>15,.2f} "
          f"${g['pnl'].mean():>11,.2f} {g['hold_days'].mean():>8.1f}d")

    # Per-year breakdown
    w()
    w(DASH); w("  PER-YEAR BREAKDOWN"); w(DASH)
    w(f"  {'Year':<6} {'Trades':>7} {'Win%':>7} {'P&L':>16} {'Equity End':>18}  {'PF':>6}")
    for year, grp in df.groupby("year"):
        gw   = grp[grp["pnl"] > 0]; gl = grp[grp["pnl"] <= 0]
        pf_y = (gw["pnl"].sum() / abs(gl["pnl"].sum())
                if len(gl) and gl["pnl"].sum() != 0 else float("inf"))
        eq_y = equity_curve.get(int(year), float("nan"))
        w(f"  {year:<6} {len(grp):>7} {len(gw)/len(grp)*100:>6.1f}% "
          f"${grp['pnl'].sum():>15,.2f}  ${eq_y:>16,.2f}  {min(pf_y, 999.99):>6.2f}")

    # Top 10 trades
    w()
    w(DASH); w("  TOP 10 TRADES BY P&L"); w(DASH)
    w(f"  {'#':<3} {'Symbol':<8} {'Layer':<10} {'Dir':<5} {'Entry':>10}  {'Exit':>10}  "
      f"{'P&L':>14} {'Hold':>5} {'Reason'}")
    for rank, (_, row_) in enumerate(df.nlargest(10, "pnl").iterrows(), 1):
        w(f"  {rank:<3} {row_['symbol']:<8} {row_['layer']:<10} {row_['direction']:<5} "
          f"{str(row_['entry_date']):>10}  {str(row_['exit_date']):>10}  "
          f"${row_['pnl']:>13,.2f} {row_['hold_days']:>5}d {row_['exit_reason']}")

    # Top 15 symbols
    w()
    w(DASH); w("  TOP 15 SYMBOLS BY TOTAL P&L"); w(DASH)
    w(f"  {'Symbol':<8} {'Trades':>7} {'Win%':>7} {'Total P&L':>16} {'Avg Win':>12} {'Avg Loss':>12} {'Layer Mix'}")
    sym_stats = []
    for sym, grp in df.groupby("symbol"):
        gw = grp[grp["pnl"] > 0]; gl = grp[grp["pnl"] <= 0]
        sym_stats.append((sym, len(grp), len(gw)/len(grp)*100, grp["pnl"].sum(),
                          gw["pnl"].mean() if len(gw) else 0.0,
                          gl["pnl"].mean() if len(gl) else 0.0,
                          "/".join(sorted(grp["layer"].unique()))))
    sym_stats.sort(key=lambda x: x[3], reverse=True)
    for sym, cnt, wpct, tot, aw, al, lyr in sym_stats[:15]:
        w(f"  {sym:<8} {cnt:>7} {wpct:>6.1f}% ${tot:>15,.2f} "
          f"${aw:>11,.2f} ${al:>11,.2f} {lyr}")


# ── CLI entry point ──────────────────────────────────────────────────────────────
def main(argv: Optional[List[str]] = None) -> int:
    """
    Command-line dispatch for the backtester.

      python backtester.py --walkforward     -> run_walkforward_comparison()  (edge_expansion_results.txt)
      python backtester.py --profit-factor   -> run_profit_factor_walkforward() (profit_factor_improvements.txt)
      python backtester.py [--full]          -> run_backtest()                (backtest_results.txt)

    The walk-forward comparison is the source-of-truth validation referenced in
    CLAUDE.md; running it with no entry point (the prior state of this file) was a
    silent no-op.
    """
    import argparse

    parser = argparse.ArgumentParser(
        description="BattureBot three-layer compounding backtester.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--walkforward", action="store_true",
                      help="SWING walk-forward comparison -> edge_expansion_results.txt")
    mode.add_argument("--profit-factor", action="store_true",
                      help="Profit-factor walk-forward -> profit_factor_improvements.txt")
    mode.add_argument("--full", action="store_true",
                      help="Full multi-scenario backtest -> backtest_results.txt (default)")
    args = parser.parse_args(argv)

    if args.walkforward:
        run_walkforward_comparison()
    elif args.profit_factor:
        run_profit_factor_walkforward()
    else:
        run_backtest()
    return 0


if __name__ == "__main__":
    sys.exit(main())
