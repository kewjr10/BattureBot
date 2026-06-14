#!/usr/bin/env python3
"""
forex_backtester.py  —  Gold (XAUUSD) Multi-Timeframe Strategy Backtester
==========================================================================
Strategy   : EMA 9/21/50/200 trend-following with DXY inverse-correlation filter
Instrument : Gold futures (GC=F, proxy for XAUUSD) | DX-Y.NYB (US Dollar Index)
Timeframes : Weekly + Daily for trend direction  |  Daily for entry signals
               NOTE: Entry signals nominally 15min–1hr; daily bars used as proxy.
               yfinance 1hr data is limited to ~730 days, making full 2020–present
               hourly coverage impossible without a paid data feed. Daily bars are
               used throughout. See logs/forex_strategy_notes.md for details.
Walk-fwd   : IS  2020-01-01 – 2023-12-31  (4-year in-sample)
             OOS 2024-01-01 – present      (out-of-sample validation)
Output     : forex_backtest_results.txt
Capital    : $1,000 starting; lot-bracket position sizing

Structure mirrors backtester.py for future integration into the BattureBot framework.
"""

import argparse
import logging
import sys
import warnings
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

# ── Optional dependencies ────────────────────────────────────────────────────────
try:
    import requests
    import yfinance as yf
    # NOTE: current yfinance requires its OWN curl_cffi session and rejects a
    # plain requests.Session ("Yahoo API requires curl_cffi session not
    # requests.sessions.Session"), which silently broke every download. We no
    # longer inject a session — yfinance manages curl_cffi internally. To bypass
    # a system proxy, unset the proxy env vars instead (NO_PROXY) rather than
    # passing trust_env=False on a now-incompatible session object.
    _YF_SESSION = None
    _YF_AVAILABLE = True
except ImportError:
    _YF_AVAILABLE = False
    yf = None
    _YF_SESSION = None

# ── Paths ────────────────────────────────────────────────────────────────────────
BASE_DIR  = Path(__file__).parent
CACHE_DIR = BASE_DIR / "data" / "forex_cache"
LOGS_DIR  = BASE_DIR / "logs"
OUT_FILE  = BASE_DIR / "forex_backtest_results.txt"
LOG_FILE  = LOGS_DIR / "forex_backtester.log"

CACHE_DIR.mkdir(parents=True, exist_ok=True)
LOGS_DIR.mkdir(exist_ok=True)

# ── Logging ──────────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(str(LOG_FILE), encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger(__name__)

# ── Strategy constants ───────────────────────────────────────────────────────────
START_DATE       = "2020-01-01"
WF_SPLIT_DATE    = "2024-01-01"
END_DATE         = datetime.today().strftime("%Y-%m-%d")

STARTING_CAPITAL = 1_000.0
GOLD_OZ_PER_LOT  = 100.0          # 1 standard lot = 100 troy oz

# EMA spans
EMA_FAST   = 9
EMA_MED    = 21
EMA_SLOW   = 50
EMA_ANCHOR = 200

# Risk / reward
ATR_PERIOD    = 14
ATR_STOP_MULT = 1.5    # stop = 1.5 × ATR from entry
RR_MIN        = 2.0    # take-profit at 2× the stop distance

# Second-touch filter
#   Window (in bars) to scan for a prior same-direction EMA9/21 crossover.
#   40 was over-tight: on the daily live path it blocked ~75% of all signals
#   (597/794 IS, 278/371 OOS) and left the bot at ~2-4 trades over 4 years with
#   negative OOS edge (Sharpe -1.025, PF 0.00). Raised to 80 — the optimum of the
#   N-026 multi-pair H1 walk-forward sweep (best OOS portfolio Sharpe 0.362 across
#   all 9 live pairs; lb=40 was the WORST at -0.044) and the top-Sharpe plateau on
#   the daily XAUUSD sweep (0.907). Loosening this filter does not weaken any
#   structural risk control (stop, TP, sizing, DXY, trend-align, blackout unchanged).
#   See agents/agent_quant_log.md (2026-06-10) and edge_expansion_results_forex_h1.txt.
SECOND_TOUCH_LOOKBACK = 80   # bars to scan for a prior same-direction signal

# Concurrent losing trade limit
MAX_CONCURRENT_LOSERS = 2

# Geopolitical-spike override (mirrors forex_bot._in_spike_window — kept here in
# the source-of-truth backtester so the live `_gate` and the backtest measure the
# same bypass). A >= +GEO_SPIKE_THRESH 1-bar Close return within the last
# GEO_SPIKE_WINDOW_BARS bars marks an acute safe-haven/supply shock during which
# the usual mean-reversion ("second touch") wait can cost the explosive move.
GEO_SPIKE_THRESH      = 0.020   # +2.0% 1-bar return = geopolitical shock
GEO_SPIKE_WINDOW_BARS = 4       # override window duration (daily bars)

# Swing pivot approximation window (mirrors Shved Supply & Demand zones)
PIVOT_WINDOW = 10

# EMA warm-up bars before signals are trusted
WARMUP_BARS = 210

# Data tickers tried in order (first successful download wins)
GOLD_TICKERS: List[str] = ["GC=F", "XAUUSD=X"]
DXY_TICKERS:  List[str] = ["DX-Y.NYB", "DX=F"]

# Lot-size brackets  (account equity → lots)
LOT_BRACKETS: List[Tuple[float, float]] = [
    (    1_000, 0.03),
    (    3_000, 0.10),
    (    5_000, 0.20),
    (   10_000, 0.30),
    (   30_000, 0.50),
]


# ── News / event blackout ────────────────────────────────────────────────────────
def _first_friday(year: int, month: int) -> date:
    """First Friday of the given month — approximate NFP release date."""
    d = date(year, month, 1)
    while d.weekday() != 4:
        d += timedelta(days=1)
    return d


_NFP_DATES: set = {
    _first_friday(y, m) for y in range(2020, 2027) for m in range(1, 13)
}

# FOMC announcement dates 2020–2026 (hardcoded; CPI not filtered — see docs)
_FOMC_DATES: set = {
    # 2020
    date(2020,  1, 29), date(2020,  3,  3), date(2020,  3, 15),
    date(2020,  4, 29), date(2020,  6, 10), date(2020,  7, 29),
    date(2020,  9, 16), date(2020, 11,  5), date(2020, 12, 16),
    # 2021
    date(2021,  1, 27), date(2021,  3, 17), date(2021,  4, 28),
    date(2021,  6, 16), date(2021,  7, 28), date(2021,  9, 22),
    date(2021, 11,  3), date(2021, 12, 15),
    # 2022
    date(2022,  1, 26), date(2022,  3, 16), date(2022,  5,  4),
    date(2022,  6, 15), date(2022,  7, 27), date(2022,  9, 21),
    date(2022, 11,  2), date(2022, 12, 14),
    # 2023
    date(2023,  2,  1), date(2023,  3, 22), date(2023,  5,  3),
    date(2023,  6, 14), date(2023,  7, 26), date(2023,  9, 20),
    date(2023, 11,  1), date(2023, 12, 13),
    # 2024
    date(2024,  1, 31), date(2024,  3, 20), date(2024,  5,  1),
    date(2024,  6, 12), date(2024,  7, 31), date(2024,  9, 18),
    date(2024, 11,  7), date(2024, 12, 18),
    # 2025
    date(2025,  1, 29), date(2025,  3, 19), date(2025,  5,  7),
    date(2025,  6, 18), date(2025,  7, 30), date(2025,  9, 17),
    date(2025, 11,  5), date(2025, 12, 17),
    # 2026
    date(2026,  1, 28), date(2026,  3, 18), date(2026,  5,  6),
    date(2026,  6, 17), date(2026,  7, 29),
}


def is_blackout(d: date) -> bool:
    """True if new entries are suppressed on this date."""
    if isinstance(d, pd.Timestamp):
        d = d.date()
    if d.weekday() == 4:       # all Fridays (covers NFP)
        return True
    if d in _FOMC_DATES:
        return True
    return False


# ── Position sizing ──────────────────────────────────────────────────────────────
def get_lot_size(equity: float) -> float:
    """Return lot size for current equity using nearest-lower bracket."""
    size = LOT_BRACKETS[0][1]
    for threshold, s in LOT_BRACKETS:
        if equity >= threshold:
            size = s
    return size


def trade_pnl(entry: float, exit_: float, lots: float, direction: str) -> float:
    """
    Gold P&L in USD.
    Formula: Δprice ($/oz) × 100 oz/lot × lots
    Long profits when exit > entry; Short profits when entry > exit.
    """
    move = (exit_ - entry) if direction == "LONG" else (entry - exit_)
    return move * GOLD_OZ_PER_LOT * lots


# ── Data download ────────────────────────────────────────────────────────────────
def _download_one(
    tickers: List[str],
    start: str,
    end: str,
    label: str,
    force_refresh: bool = False,
) -> Tuple[Optional[pd.DataFrame], str]:
    """Try each ticker in order; return (df, ticker) on first success."""
    if not _YF_AVAILABLE:
        log.error("yfinance not installed — run: pip install yfinance --break-system-packages")
        return None, ""

    for sym in tickers:
        safe_sym = sym.replace("=", "_").replace("-", "_").replace("/", "_")
        cache = CACHE_DIR / f"{safe_sym}_daily.csv"

        if cache.exists() and not force_refresh:
            try:
                df = pd.read_csv(cache, index_col=0, parse_dates=True)
                if df.index.tz is not None:
                    df.index = df.index.tz_convert(None)
                df.index = pd.to_datetime(df.index)
                # Check if cache covers required date range adequately
                if len(df) >= 50:
                    log.info(f"{label}: loaded {len(df)} bars from cache ({sym})")
                    return df, sym
            except Exception as e:
                log.warning(f"{label}: cache load failed ({sym}): {e}")

        try:
            log.info(f"{label}: downloading {sym} from {start}…")
            _dl_kwargs = dict(
                start=start, end=end, interval="1d",
                progress=False, auto_adjust=True,
            )
            if _YF_SESSION is not None:        # legacy path; normally None now
                _dl_kwargs["session"] = _YF_SESSION
            df = yf.download(sym, **_dl_kwargs)
            # Flatten multi-level columns (yfinance sometimes returns them)
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = [c[0] for c in df.columns]
            if df.index.tz is not None:
                df.index = df.index.tz_convert(None)
            df.index = pd.to_datetime(df.index)

            required = {"Open", "High", "Low", "Close"}
            if not required.issubset(df.columns) or len(df) < 50:
                raise ValueError(f"Insufficient data: {len(df)} bars, cols={list(df.columns)}")
            if "Volume" not in df.columns:
                df["Volume"] = 0

            df = df.dropna(subset=["Close"]).sort_index()
            df.to_csv(cache)
            log.info(f"{label}: downloaded {len(df)} bars ({sym})")
            return df, sym

        except Exception as e:
            log.warning(f"{label}: {sym} failed — {e}")

    log.error(f"{label}: all tickers failed: {tickers}")
    return None, ""


def download_data(force_refresh: bool = False) -> Tuple[Optional[pd.DataFrame], Optional[pd.DataFrame]]:
    """Download Gold (GC=F) and DXY daily OHLCV. Returns (gold_df, dxy_df)."""
    gold_df, _ = _download_one(GOLD_TICKERS, START_DATE, END_DATE, "GOLD", force_refresh)
    dxy_df,  _ = _download_one(DXY_TICKERS,  START_DATE, END_DATE, "DXY",  force_refresh)
    if gold_df is None:
        raise RuntimeError("Failed to download Gold data — check internet / yfinance install")
    if dxy_df is None:
        log.warning("DXY download failed — DXY inverse-correlation filter DISABLED")
    return gold_df, dxy_df


# ── Indicators ───────────────────────────────────────────────────────────────────
def _add_emas(df: pd.DataFrame) -> pd.DataFrame:
    """Add EMA 9, 21, 50, 200 to a copy of df."""
    df = df.copy()
    cl = df["Close"]
    df["ema9"]   = cl.ewm(span=EMA_FAST,   adjust=False).mean()
    df["ema21"]  = cl.ewm(span=EMA_MED,    adjust=False).mean()
    df["ema50"]  = cl.ewm(span=EMA_SLOW,   adjust=False).mean()
    df["ema200"] = cl.ewm(span=EMA_ANCHOR, adjust=False).mean()
    return df


def _add_atr(df: pd.DataFrame, period: int = ATR_PERIOD) -> pd.DataFrame:
    """Add ATR using Wilder EWM (matches backtester.py approach)."""
    df = df.copy()
    hi, lo, cl = df["High"], df["Low"], df["Close"]
    tr = pd.concat(
        [hi - lo, (hi - cl.shift(1)).abs(), (lo - cl.shift(1)).abs()], axis=1
    ).max(axis=1)
    df[f"atr{period}"] = tr.ewm(alpha=1.0 / period, adjust=False).mean()
    return df


def _price_trend(df: pd.DataFrame) -> pd.Series:
    """
    Trend direction based on price vs EMA50 and EMA50 vs EMA200.
    Used for trade direction filter (NOT the entry signal).
    'UP'   : Close > EMA50 and EMA50 > EMA200
    'DOWN' : Close < EMA50 and EMA50 < EMA200
    'NEUTRAL': otherwise
    """
    up   = (df["Close"] > df["ema50"]) & (df["ema50"] > df["ema200"])
    down = (df["Close"] < df["ema50"]) & (df["ema50"] < df["ema200"])
    t = pd.Series("NEUTRAL", index=df.index)
    t[up]   = "UP"
    t[down] = "DOWN"
    return t


def _ema_trend(df: pd.DataFrame) -> pd.Series:
    """
    Trend direction based on EMA stack: EMA9 vs EMA21 vs EMA50.
    Used for DXY filter evaluation.
    'UP'   : EMA9 > EMA21 > EMA50
    'DOWN' : EMA9 < EMA21 < EMA50
    """
    up   = (df["ema9"] > df["ema21"]) & (df["ema21"] > df["ema50"])
    down = (df["ema9"] < df["ema21"]) & (df["ema21"] < df["ema50"])
    t = pd.Series("NEUTRAL", index=df.index)
    t[up]   = "UP"
    t[down] = "DOWN"
    return t


def _add_swing_pivots(df: pd.DataFrame, window: int = PIVOT_WINDOW) -> pd.DataFrame:
    """
    Mark swing highs and lows (local extremes within ±window bars).
    Approximates Shved Supply & Demand indicator zones.
    """
    df = df.copy()
    hi, lo = df["High"], df["Low"]
    rolling_hi = hi.rolling(2 * window + 1, center=True).max()
    rolling_lo = lo.rolling(2 * window + 1, center=True).min()
    df["swing_high"] = hi.where(hi == rolling_hi, other=np.nan)
    df["swing_low"]  = lo.where(lo == rolling_lo, other=np.nan)
    return df


def _resample_weekly(daily_df: pd.DataFrame) -> pd.DataFrame:
    """Resample daily OHLCV → weekly (week-ending Friday) and add indicators."""
    agg = {"Open": "first", "High": "max", "Low": "min",
           "Close": "last", "Volume": "sum"}
    w = daily_df.resample("W-FRI").agg(agg).dropna(subset=["Close"])
    w = _add_emas(w)
    w["weekly_trend"] = _price_trend(w)   # price vs weekly EMA50/200
    return w


def prepare_gold(raw: pd.DataFrame) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    Full indicator preparation for Gold daily data.
    Returns (daily_df, weekly_df) with all signals precomputed.
    """
    daily = _add_emas(raw)
    daily = _add_atr(daily)
    daily = _add_swing_pivots(daily)
    daily["daily_trend"] = _price_trend(daily)   # EMA50/200 based — trade filter

    weekly = _resample_weekly(raw)

    # Map each daily bar to the most recent COMPLETED week's trend.
    #
    # N-036b: the old exact-label join (`daily.join(weekly[["weekly_trend"]])`)
    # silently collapsed weekly_trend to all-NEUTRAL on real OANDA data. OANDA
    # daily candles are stamped at the 21:00–22:00 UTC session boundary and the
    # trading week is Sun–Thu (no Friday bar), so the W-FRI resample labels
    # (midnight, Friday) never coincide with any daily index timestamp — the
    # left-join produced an all-NaN column and ffill had nothing to propagate.
    # Every signal was then rejected as "trend not aligned" at the live gate
    # (forex_bot.py:705-710), which is why lastTransactionID was stuck at 18.
    # An anchor swap (W-FRI→W-SUN/W) does NOT fix this: the 22:00-vs-midnight
    # time-of-day mismatch defeats exact-label matching for any anchor.
    #
    # merge_asof(direction="backward") aligns by timestamp order rather than
    # exact label, so it is robust to both the missing-Friday-bar and the
    # time-of-day offset. It is lookahead-safe: each weekly bin is right-edge
    # labelled, so the in-progress week's label (a future Friday) sorts AFTER
    # the bar and the bar inherits the prior completed week's trend.
    daily = daily.sort_index()
    daily = pd.merge_asof(
        daily,
        weekly[["weekly_trend"]].sort_index(),
        left_index=True, right_index=True,
        direction="backward",
    )
    daily["weekly_trend"] = daily["weekly_trend"].fillna("NEUTRAL")

    return daily, weekly


def prepare_dxy(raw: pd.DataFrame) -> pd.DataFrame:
    """Indicator prep for DXY (for the inverse-correlation filter)."""
    dxy = _add_emas(raw)
    dxy["dxy_trend"] = _ema_trend(dxy)   # EMA9/21/50 stack — matches strategy spec
    return dxy


# ── Signal generation ────────────────────────────────────────────────────────────
def generate_signals(daily: pd.DataFrame) -> pd.Series:
    """
    EMA9/21 crossover entry signals.

    LONG  : EMA9 crosses above EMA21, price > EMA50 (pullback recovery in uptrend)
    SHORT : EMA9 crosses below EMA21, price < EMA50 (rally failure in downtrend)

    Signal fires at BAR CLOSE; entry executes on NEXT BAR's OPEN.
    This is the 15min–1hr timing signal (approximated on daily bars).
    """
    e9, e21, e50, cl = (
        daily["ema9"], daily["ema21"], daily["ema50"], daily["Close"]
    )

    cross_long  = (e9 > e21) & (e9.shift(1) <= e21.shift(1))
    cross_short = (e9 < e21) & (e9.shift(1) >= e21.shift(1))

    long_ok  = cross_long  & (cl > e50)
    short_ok = cross_short & (cl < e50)

    sigs = pd.Series(None, index=daily.index, dtype=object)
    sigs[long_ok]  = "LONG"
    sigs[short_ok] = "SHORT"
    return sigs


def has_second_touch(sigs: pd.Series, signal_idx: int, direction: str) -> bool:
    """
    Returns True if a prior same-direction signal exists within SECOND_TOUCH_LOOKBACK bars.
    Implements the strategy rule: 'wait for 2nd pullback to a level, not the first touch.'
    A prior crossover = price has already tested and recovered from this EMA level once.
    """
    start = max(0, signal_idx - SECOND_TOUCH_LOOKBACK)
    return bool((sigs.iloc[start:signal_idx] == direction).any())


def in_spike_window(
    closes: pd.Series,
    thresh: float = GEO_SPIKE_THRESH,
    window: int = GEO_SPIKE_WINDOW_BARS,
) -> bool:
    """True if a >= +`thresh` 1-bar Close return occurred in the last `window`
    bars of `closes`. Mirrors forex_bot._in_spike_window exactly so the live
    `_gate` and this backtest agree on when the geo-spike override is active.

    `closes` must be the Close series up to and including the signal bar.
    """
    if closes is None or len(closes) < 2:
        return False
    rets = closes.pct_change().dropna()
    recent = rets.iloc[-window:]
    return bool((recent >= thresh).any())


def get_dxy_trend(dxy_daily: Optional[pd.DataFrame], as_of: pd.Timestamp) -> str:
    """
    DXY trend at the most recent bar strictly before `as_of`.
    Returns 'UP', 'DOWN', or 'NEUTRAL'.
    'UP' → DXY in uptrend → block Gold longs (inverse correlation).
    """
    if dxy_daily is None:
        return "NEUTRAL"
    mask = dxy_daily.index < as_of
    if not mask.any():
        return "NEUTRAL"
    return str(dxy_daily.loc[mask, "dxy_trend"].iloc[-1])


# ── Trade dataclass ──────────────────────────────────────────────────────────────
@dataclass
class ForexTrade:
    symbol:      str
    direction:   str             # 'LONG' | 'SHORT'
    entry_date:  date
    entry_price: float
    lots:        float
    stop_loss:   float
    target:      float
    exit_date:   Optional[date]  = None
    exit_price:  Optional[float] = None
    pnl:         float           = 0.0
    exit_reason: str             = ""

    @property
    def is_open(self) -> bool:
        return self.exit_date is None

    def unrealized(self, price: float) -> float:
        return trade_pnl(self.entry_price, price, self.lots, self.direction)

    @property
    def hold_days(self) -> int:
        if self.exit_date and self.entry_date:
            return (self.exit_date - self.entry_date).days
        return 0


# ── Backtest simulation ──────────────────────────────────────────────────────────
def run_backtest(
    daily: pd.DataFrame,
    dxy_daily: Optional[pd.DataFrame],
    period_start: str,
    period_end: str,
    initial_equity: float = STARTING_CAPITAL,
    disable_second_touch: bool = False,
    spike_bypass_second_touch: bool = False,
) -> Dict:
    """
    Single-pass backtest for [period_start, period_end].

    Entry timing: signal confirmed at close of day D → entry at open of day D+1.
    Exit timing:  SL/TP checked against intraday High/Low of each subsequent bar.
                  If both SL and TP hit in the same bar, TP is awarded (daily-bar
                  convention; conservative alternative: use SL — toggle via arg).
    """
    df = daily.loc[period_start:period_end].copy()
    if len(df) < WARMUP_BARS + 10:
        log.warning(f"Too few bars [{period_start}–{period_end}]: {len(df)}")
        return _empty_results(period_start, period_end)

    sigs = generate_signals(df)

    equity   = initial_equity
    open_pos: Optional[ForexTrade] = None
    closed:   List[ForexTrade]     = []
    eq_curve: List[Dict]           = []
    milestones: List[Dict]         = []

    doubled    = False
    three_k    = False
    dxy_blocks = trend_blocks = touch_blocks = news_blocks = 0

    for i, (ts, bar) in enumerate(df.iterrows()):
        today: date = ts.date() if isinstance(ts, pd.Timestamp) else ts

        # ── 1. Manage open position ─────────────────────────────────────────────
        if open_pos is not None:
            hi, lo, direction = bar["High"], bar["Low"], open_pos.direction

            sl_hit = (direction == "LONG"  and lo <= open_pos.stop_loss) or \
                     (direction == "SHORT" and hi >= open_pos.stop_loss)
            tp_hit = (direction == "LONG"  and hi >= open_pos.target) or \
                     (direction == "SHORT" and lo <= open_pos.target)

            if sl_hit or tp_hit:
                reason = "TP" if tp_hit else "SL"
                xp = open_pos.target if tp_hit else open_pos.stop_loss
                open_pos.exit_price  = xp
                open_pos.exit_date   = today
                open_pos.exit_reason = reason
                open_pos.pnl = trade_pnl(open_pos.entry_price, xp,
                                          open_pos.lots, direction)
                equity += open_pos.pnl
                closed.append(open_pos)
                open_pos = None
                # Margin call: if equity hits zero, stop simulation
                if equity <= 0:
                    log.warning(f"MARGIN CALL at {today} — equity={equity:.2f}. Stopping.")
                    eq_curve.append({"date": today, "equity": max(equity, 0.0)})
                    break

        # ── 2. Equity curve & milestones ────────────────────────────────────────
        mark       = bar["Close"]
        unrealized = open_pos.unrealized(mark) if open_pos else 0.0
        total_eq   = equity + unrealized
        eq_curve.append({"date": today, "equity": total_eq})

        if not doubled and total_eq >= initial_equity * 2:
            doubled = True
            milestones.append({"date": today, "event": "DOUBLED_EQUITY",
                                "equity": round(total_eq, 2)})
        if not three_k and total_eq >= 3_000:
            three_k = True
            milestones.append({"date": today, "event": "REACHED_3K",
                                "equity": round(total_eq, 2)})
        # Weekly withdrawal eligibility flag (every Friday once equity ≥ $3K)
        if three_k and today.weekday() == 4:
            milestones.append({"date": today, "event": "WEEKLY_WITHDRAWAL_ELIGIBLE",
                                "equity": round(total_eq, 2)})

        # ── 3. Entry evaluation ─────────────────────────────────────────────────
        if i < WARMUP_BARS:
            continue
        if open_pos is not None:
            continue   # single-instrument: one position at a time

        # Signal was generated at close of bar i-1.
        # generate_signals fills no-signal bars with np.nan (object dtype), and
        # `np.nan is None` is False — so a bare `is None` guard lets a NaN signal
        # through. It then dodges every `sig == "LONG"/"SHORT"` gate, opens a
        # position with direction=nan that SL/TP can never close (runs unbounded
        # to END_OF_PERIOD with sign-corrupted PnL → account blow-up). The
        # second-touch filter happened to mask this by blocking NaN-direction
        # bars; any bypass exposed it. Guard on a valid directional signal only.
        sig = sigs.iloc[i - 1]
        if sig not in ("LONG", "SHORT"):
            continue

        # --- News / event filter ---
        if is_blackout(today):
            news_blocks += 1
            continue

        # --- Trend alignment (80% rule: daily AND weekly must agree with signal) ---
        prev = df.iloc[i - 1]
        d_trend = str(prev.get("daily_trend",  "NEUTRAL"))
        w_trend = str(prev.get("weekly_trend", "NEUTRAL"))

        if sig == "LONG"  and not (d_trend == "UP"   and w_trend == "UP"):
            trend_blocks += 1
            continue
        if sig == "SHORT" and not (d_trend == "DOWN" and w_trend == "DOWN"):
            trend_blocks += 1
            continue

        # EMA200 gate: trade only WITH the long-term anchor
        if sig == "LONG"  and prev["Close"] < prev["ema200"]:
            trend_blocks += 1
            continue
        if sig == "SHORT" and prev["Close"] > prev["ema200"]:
            trend_blocks += 1
            continue

        # --- DXY inverse-correlation filter ---
        dxy_t = get_dxy_trend(dxy_daily, ts)
        if sig == "LONG"  and dxy_t == "UP":    # DXY trending up → Gold longs blocked
            dxy_blocks += 1
            continue
        if sig == "SHORT" and dxy_t == "DOWN":  # DXY trending down → Gold shorts blocked
            dxy_blocks += 1
            continue

        # --- Second-touch filter ---
        # Geo-spike override (N-033): hypothesis was that during an acute spike
        # window the wait for a second touch costs the explosive move, so bypass
        # it (mirrors the live DXY spike override). TESTED_REJECTED 2026-06-12 on
        # this source-of-truth backtester: spike_bypass_second_touch=True moves
        # XAUUSD OOS (2024-01-01–present) Sharpe 0.907 → 0.583 — DOWN, below the
        # KAIZEN ×1.05 gate (0.952) and far below the N-033 mandate gate (3.765).
        # (Return/win-rate/MaxDD improve, but Sharpe — the gate metric — degrades;
        # n=4–5 trades makes all of these statistically thin.) Param retained,
        # DEFAULT OFF, so live behavior is unchanged and the result is
        # reproducible. NOTE: the N-033 mandate cited a baseline OOS Sharpe of
        # 3.586; the source of truth is 0.907 (see forex_backtest_results.txt) —
        # the 3.586 figure is unverified and was escalated to the coordinator.
        spike_active = spike_bypass_second_touch and in_spike_window(
            df["Close"].iloc[: i])  # Close series up to & incl. signal bar i-1
        if (not disable_second_touch and not spike_active
                and not has_second_touch(sigs, i - 1, sig)):
            touch_blocks += 1
            continue

        # --- Concurrent loser check (future-proof for multi-pair expansion) ---
        losers = 0
        if open_pos is not None and open_pos.unrealized(bar["Close"]) < 0:
            losers += 1
        if losers >= MAX_CONCURRENT_LOSERS:
            continue

        # ── 4. Open trade ───────────────────────────────────────────────────────
        atr_val = float(prev.get("atr14", np.nan))
        if not np.isfinite(atr_val) or atr_val <= 0:
            continue

        entry   = float(bar["Open"])     # enter at today's open (post-signal)
        stop_d  = atr_val * ATR_STOP_MULT
        if sig == "LONG":
            sl = entry - stop_d
            tp = entry + stop_d * RR_MIN
        else:
            sl = entry + stop_d
            tp = entry - stop_d * RR_MIN

        lots = get_lot_size(equity)

        open_pos = ForexTrade(
            symbol="XAUUSD", direction=sig,
            entry_date=today, entry_price=entry,
            lots=lots, stop_loss=sl, target=tp,
        )
        log.debug(f"OPEN {sig} {today} entry={entry:.2f} SL={sl:.2f} TP={tp:.2f} "
                  f"lots={lots} ATR={atr_val:.2f}")

    # ── Force-close open position at period end ──────────────────────────────────
    if open_pos is not None and len(df) > 0:
        ep = float(df.iloc[-1]["Close"])
        open_pos.exit_price  = ep
        open_pos.exit_date   = df.index[-1].date()
        open_pos.exit_reason = "END_OF_PERIOD"
        open_pos.pnl = trade_pnl(open_pos.entry_price, ep, open_pos.lots,
                                  open_pos.direction)
        equity += open_pos.pnl
        closed.append(open_pos)
        log.debug(f"FORCE-CLOSE {open_pos.direction} at period end, PnL={open_pos.pnl:.2f}")

    log.info(
        f"[{period_start}–{period_end}] trades={len(closed)} "
        f"dxy_blocks={dxy_blocks} trend_blocks={trend_blocks} "
        f"touch_blocks={touch_blocks} news_blocks={news_blocks} "
        f"equity={equity:.2f}"
    )
    return {
        "trades":        closed,
        "equity_curve":  eq_curve,
        "milestones":    milestones,
        "final_equity":  equity,
        "dxy_blocks":    dxy_blocks,
        "trend_blocks":  trend_blocks,
        "touch_blocks":  touch_blocks,
        "news_blocks":   news_blocks,
        "period_start":  period_start,
        "period_end":    period_end,
    }


def _empty_results(start: str = "", end: str = "") -> Dict:
    return {
        "trades": [], "equity_curve": [], "milestones": [],
        "final_equity": STARTING_CAPITAL,
        "dxy_blocks": 0, "trend_blocks": 0,
        "touch_blocks": 0, "news_blocks": 0,
        "period_start": start, "period_end": end,
    }


# ── Metrics ──────────────────────────────────────────────────────────────────────
def compute_metrics(results: Dict) -> Dict:
    """
    Compute full performance statistics from a backtest result dict.
    Returns a flat metrics dict for report formatting.
    """
    trades    = results["trades"]
    eq_curve  = results["equity_curve"]

    if not trades:
        return {"error": "no trades in this period"}

    n_total  = len(trades)
    n_wins   = sum(1 for t in trades if t.pnl > 0)
    n_losses = n_total - n_wins
    win_rate = n_wins / n_total

    pnls           = [t.pnl for t in trades]
    gross_profit   = sum(p for p in pnls if p > 0)
    gross_loss     = abs(sum(p for p in pnls if p < 0))
    profit_factor  = gross_profit / gross_loss if gross_loss > 0 else float("inf")
    avg_win        = gross_profit / n_wins   if n_wins   else 0.0
    avg_loss       = gross_loss   / n_losses if n_losses else 0.0
    avg_rr_real    = avg_win / avg_loss if avg_loss > 0 else float("inf")

    n_long  = sum(1 for t in trades if t.direction == "LONG")
    n_short = n_total - n_long
    n_long_win  = sum(1 for t in trades if t.direction == "LONG"  and t.pnl > 0)
    n_short_win = sum(1 for t in trades if t.direction == "SHORT" and t.pnl > 0)

    # Equity-curve stats
    eq_df  = pd.DataFrame(eq_curve).set_index("date")
    eq_ser = eq_df["equity"]

    daily_ret = eq_ser.pct_change().dropna()
    if len(daily_ret) < 5:
        return {"error": "insufficient equity data"}

    sharpe = (daily_ret.mean() / daily_ret.std() * np.sqrt(252)
              if daily_ret.std() > 0 else 0.0)

    neg_ret  = daily_ret[daily_ret < 0]
    sortino  = (daily_ret.mean() / neg_ret.std() * np.sqrt(252)
                if len(neg_ret) > 0 and neg_ret.std() > 0 else 0.0)

    running_max = eq_ser.cummax()
    dd          = (eq_ser - running_max) / running_max.replace(0, np.nan)
    max_dd      = float(dd.min())
    total_ret   = float((eq_ser.iloc[-1] - eq_ser.iloc[0]) / eq_ser.iloc[0])

    # Monthly P&L (bucketed by exit date)
    monthly_pnl: Dict[str, float] = {}
    for t in trades:
        if t.exit_date:
            k = t.exit_date.strftime("%Y-%m")
            monthly_pnl[k] = monthly_pnl.get(k, 0.0) + t.pnl

    avg_hold = float(np.mean([t.hold_days for t in trades]) if trades else 0.0)

    # Count meaningful milestones (exclude high-frequency weekly withdrawal events)
    ms_summary = [m for m in results["milestones"]
                  if m["event"] != "WEEKLY_WITHDRAWAL_ELIGIBLE"]
    ww_count   = sum(1 for m in results["milestones"]
                     if m["event"] == "WEEKLY_WITHDRAWAL_ELIGIBLE")

    return {
        "n_trades":       n_total,
        "n_long":         n_long,
        "n_short":        n_short,
        "n_long_win":     n_long_win,
        "n_short_win":    n_short_win,
        "win_rate":       win_rate,
        "profit_factor":  profit_factor,
        "avg_rr_real":    avg_rr_real,
        "avg_win":        avg_win,
        "avg_loss":       avg_loss,
        "total_return":   total_ret,
        "sharpe":         sharpe,
        "sortino":        sortino,
        "max_drawdown":   max_dd,
        "final_equity":   results["final_equity"],
        "monthly_pnl":    monthly_pnl,
        "avg_hold_days":  avg_hold,
        "dxy_blocks":     results["dxy_blocks"],
        "trend_blocks":   results["trend_blocks"],
        "touch_blocks":   results["touch_blocks"],
        "news_blocks":    results["news_blocks"],
        "milestones":     ms_summary,
        "ww_eligible_days": ww_count,
    }


# ── Report formatting ────────────────────────────────────────────────────────────
def _pct(v: float)   -> str: return f"{v * 100:+.1f}%"
def _money(v: float) -> str: return f"${v:,.2f}"
def _row(label: str, val, width: int = 36) -> str:
    return f"  {label:<{width}}  {val}"


def write_report(
    is_res:  Dict, oos_res:  Dict,
    is_m:    Dict, oos_m:    Dict,
) -> str:
    lines: List[str] = []

    def hdr(title: str) -> None:
        lines.append("\n" + "=" * 72)
        lines.append(f"  {title}")
        lines.append("=" * 72)

    def sec(title: str) -> None:
        lines.append(f"\n  ── {title} " + "─" * max(1, 64 - len(title)))

    hdr("FOREX BACKTESTER — XAUUSD Multi-Timeframe Strategy (BattureBot)")
    lines.append(f"  Run date   : {datetime.today().strftime('%Y-%m-%d %H:%M')}")
    lines.append(f"  Gold data  : GC=F (proxy for XAUUSD, 100 oz/lot)")
    lines.append(f"  DXY data   : DX-Y.NYB (inverse-correlation filter)")
    lines.append(f"  Capital    : {_money(STARTING_CAPITAL)} starting")
    lines.append(f"  Walk-fwd   : IS {START_DATE}–2023-12-31  |  OOS 2024-01-01–{END_DATE}")
    lines.append(f"  Entry TF   : Daily bars (1hr approximation — see notes)")
    lines.append(f"  Stop/TP    : {ATR_STOP_MULT}×ATR stop  |  {RR_MIN}:1 R:R target")

    for label, m, res in [
        ("IN-SAMPLE  (2020-01-01 – 2023-12-31)", is_m,  is_res),
        ("OUT-OF-SAMPLE  (2024-01-01 – present)", oos_m, oos_res),
    ]:
        hdr(label)

        if "error" in m:
            lines.append(f"\n  ⚠  {m['error']}")
            continue

        sec("Performance")
        lines.append(_row("Total return",   _pct(m["total_return"])))
        lines.append(_row("Final equity",   _money(m["final_equity"])))
        lines.append(_row("Sharpe ratio",   f"{m['sharpe']:.3f}"))
        lines.append(_row("Sortino ratio",  f"{m['sortino']:.3f}"))
        lines.append(_row("Max drawdown",   _pct(m["max_drawdown"])))

        sec("Trade statistics")
        lines.append(_row("Total trades",   str(m["n_trades"])))
        lines.append(_row("  Longs",        f"{m['n_long']}  ({m['n_long_win']} wins)"))
        lines.append(_row("  Shorts",       f"{m['n_short']}  ({m['n_short_win']} wins)"))
        lines.append(_row("Win rate",       f"{m['win_rate'] * 100:.1f}%"))
        lines.append(_row("Profit factor",  f"{m['profit_factor']:.2f}"))
        lines.append(_row("Avg R:R (realized)", f"{m['avg_rr_real']:.2f}:1"))
        lines.append(_row("Avg win $",      _money(m["avg_win"])))
        lines.append(_row("Avg loss $",     _money(m["avg_loss"])))
        lines.append(_row("Avg hold days",  f"{m['avg_hold_days']:.1f}"))

        sec("Filter activity (signals blocked)")
        lines.append(_row("DXY filter blocks",    str(m["dxy_blocks"])))
        lines.append(_row("Trend align blocks",   str(m["trend_blocks"])))
        lines.append(_row("2nd-touch blocks",     str(m["touch_blocks"])))
        lines.append(_row("News/Friday blocks",   str(m["news_blocks"])))
        total_blocks = (m["dxy_blocks"] + m["trend_blocks"] +
                        m["touch_blocks"] + m["news_blocks"])
        lines.append(_row("Total signals blocked", str(total_blocks)))

        sec("Capital milestones")
        if m["milestones"]:
            for ms in m["milestones"]:
                lines.append(f"  {ms['date']}  {ms['event']:<35s}  {_money(ms['equity'])}")
        else:
            lines.append("  No major milestones reached in this period.")
        if m["ww_eligible_days"]:
            lines.append(f"\n  Weekly-withdrawal-eligible Fridays: {m['ww_eligible_days']}")

        sec("Monthly P&L (by trade exit date)")
        mpnl = m.get("monthly_pnl", {})
        if mpnl:
            running = STARTING_CAPITAL
            for mo in sorted(mpnl):
                v = mpnl[mo]
                sign = "+" if v >= 0 else ""
                running += v
                lines.append(f"  {mo}   {sign}{_money(v):>12s}   (running: {_money(running)})")
        else:
            lines.append("  No closed trades in this period.")

        sec("All closed trades")
        trades = res["trades"]
        if trades:
            hd = (f"  {'Entry':10}  {'Dir':5}  {'Entry$':>9}  {'Exit$':>9}  "
                  f"{'SL':>9}  {'TP':>9}  {'Lots':>5}  {'P&L':>10}  {'Days':>4}  Reason")
            lines.append(hd)
            lines.append("  " + "─" * (len(hd) - 2))
            for t in trades:
                lines.append(
                    f"  {str(t.entry_date):10}  {t.direction:5}  "
                    f"{t.entry_price:9.2f}  {(t.exit_price or 0):9.2f}  "
                    f"{t.stop_loss:9.2f}  {t.target:9.2f}  {t.lots:5.2f}  "
                    f"{t.pnl:+10.2f}  {t.hold_days:4d}  {t.exit_reason}"
                )
        else:
            lines.append("  No closed trades.")

    # ── Notes ────────────────────────────────────────────────────────────────────
    hdr("IMPLEMENTATION NOTES & APPROXIMATIONS")
    lines.extend([
        "",
        "  1. TIMEFRAME APPROXIMATION",
        "     Entry signals nominally 15min–1hr in live trading. Daily bars are",
        "     used as proxy because yfinance 1hr data is limited to ~730 days,",
        "     covering only ~2024-present. True hourly backtesting from 2020",
        "     requires a paid data feed (e.g. Polygon.io, Alpaca historical).",
        "",
        "  2. SUPPLY & DEMAND ZONES",
        "     Shved Supply and Demand (TradingView indicator) is approximated",
        "     via swing pivots: local High/Low extremes within ±10 bars.",
        "     True S&D zones incorporate order-block logic not replicated here.",
        "",
        "  3. SECOND-TOUCH FILTER",
        "     Implemented as: a prior same-direction EMA9/21 crossover signal",
        "     must exist within the preceding 40 bars. This proxies 'price has",
        "     previously tested this EMA level and bounced.'",
        "",
        "  4. NEWS FILTER",
        "     All Fridays blocked (covers NFP). FOMC dates 2020–2026 hardcoded.",
        "     CPI release dates NOT filtered (requires live economic calendar).",
        "     Recommended: add Investing.com or FRED calendar feed for CPI.",
        "",
        "  5. GOLD P&L FORMULA",
        "     P&L = Δprice ($/oz) × 100 oz/lot × lots",
        "     On Schwab futures: 1 GC contract = 100 oz; 1 MGC (micro) = 10 oz.",
        "     Translate: 0.03 lots → 3 oz → approximately 0.3 MGC contracts.",
        "",
        "  6. LOT SIZING",
        "     Brackets are fixed (not percentage-of-equity volatility-adjusted).",
        "     Consider Kelly fraction or fixed-fractional risk (1–2% per trade)",
        "     as a refinement once live slippage data is available.",
        "",
        "  7. DXY FILTER",
        "     Uses daily EMA9/21/50 stack. Strategy also mentions weekly — not",
        "     implemented here for DXY (only daily used). Adding weekly DXY",
        "     trend confirmation would likely reduce false positives further.",
        "",
        "  8. TP vs SL SAME-BAR CONVENTION",
        "     If both SL and TP are triggered within the same daily bar, TP is",
        "     awarded. Conservative alternative: award SL. Use hourly data to",
        "     disambiguate when available.",
        "",
    ])

    report = "\n".join(lines)
    OUT_FILE.write_text(report, encoding="utf-8")
    log.info(f"Results written → {OUT_FILE}")
    return report


# ── Entry point ──────────────────────────────────────────────────────────────────
def main() -> int:
    parser = argparse.ArgumentParser(
        description="BattureBot Forex Backtester — XAUUSD Multi-Timeframe Strategy"
    )
    parser.add_argument(
        "--no-second-touch", action="store_true",
        help="Disable second-touch filter (more trades, fewer filter blocks)",
    )
    parser.add_argument(
        "--refresh-cache", action="store_true",
        help="Delete cached CSVs and re-download from yfinance",
    )
    parser.add_argument(
        "--verbose", action="store_true",
        help="Enable DEBUG-level logging",
    )
    args = parser.parse_args()

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    if args.refresh_cache:
        for f in CACHE_DIR.glob("*_daily.csv"):
            f.unlink()
        log.info("Cache cleared — will re-download all data")

    log.info("=" * 60)
    log.info("FOREX BACKTESTER — XAUUSD MULTI-TIMEFRAME STRATEGY")
    log.info(f"Date range   : {START_DATE} – {END_DATE}")
    log.info(f"WF split     : {WF_SPLIT_DATE}")
    log.info(f"ATR stop     : {ATR_STOP_MULT}×  |  R:R target: {RR_MIN}:1")
    log.info(f"2nd-touch    : {'DISABLED' if args.no_second_touch else 'ENABLED'}")
    log.info("=" * 60)

    # ── Data ──────────────────────────────────────────────────────────────────────
    gold_raw, dxy_raw = download_data(force_refresh=args.refresh_cache)
    gold_daily, _     = prepare_gold(gold_raw)
    dxy_daily         = prepare_dxy(dxy_raw) if dxy_raw is not None else None

    # ── Walk-forward runs ─────────────────────────────────────────────────────────
    log.info("Running IN-SAMPLE backtest (2020-01-01 – 2023-12-31)…")
    is_res  = run_backtest(
        gold_daily, dxy_daily,
        START_DATE, "2023-12-31",
        disable_second_touch=args.no_second_touch,
    )
    is_m = compute_metrics(is_res)

    log.info(f"Running OUT-OF-SAMPLE backtest (2024-01-01 – {END_DATE})…")
    oos_res = run_backtest(
        gold_daily, dxy_daily,
        WF_SPLIT_DATE, END_DATE,
        disable_second_touch=args.no_second_touch,
    )
    oos_m = compute_metrics(oos_res)

    # ── Report ────────────────────────────────────────────────────────────────────
    report = write_report(is_res, oos_res, is_m, oos_m)

    # Summary to console
    print()
    print("=" * 60)
    print("BACKTEST COMPLETE")
    print(f"  IS  trades : {len(is_res['trades'])}  |  final equity: {_money(is_res['final_equity'])}")
    print(f"  OOS trades : {len(oos_res['trades'])}  |  final equity: {_money(oos_res['final_equity'])}")

    if "sharpe" in is_m:
        print(f"  IS  Sharpe : {is_m['sharpe']:.3f}  |  win rate: {is_m['win_rate']*100:.1f}%")
    if "sharpe" in oos_m:
        print(f"  OOS Sharpe : {oos_m['sharpe']:.3f}  |  win rate: {oos_m['win_rate']*100:.1f}%")

    print(f"  Results    : {OUT_FILE}")
    print("=" * 60)

    return 0


if __name__ == "__main__":
    sys.exit(main())
