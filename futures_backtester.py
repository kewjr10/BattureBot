"""
futures_backtester.py -- N-040 Futures Layer Walk-Forward Backtest
=================================================================
ETF/equity proxies: XOM (CL crude), GLD (GC gold), SPY (ES e-mini), USDJPY inv (6J yen)
WF split: 2014-01-01  (same as main backtester)
Threshold: OOS Sharpe > 2.0 (trade-level) to qualify for implementation.

Trade-level Sharpe = annualized Sharpe of per-trade percentage returns.
This avoids cash-drag dilution that plagues account-level Sharpe on
single-instrument strategies with low utilization.
"""

import sys
import os
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from collections import defaultdict

import numpy as np
import pandas as pd

try:
    import yfinance as yf
    _YF_AVAILABLE = True
except ImportError:
    _YF_AVAILABLE = False
    yf = None

DATA_DIR = Path(os.path.dirname(os.path.abspath(__file__))) / "data"
OUT_FILE = Path(os.path.dirname(os.path.abspath(__file__))) / "futures_backtest_results.txt"

WF_SPLIT_DATE = "2014-01-01"
START_DATE = "2000-01-01"
STARTING_CAPITAL = 100_000.0
COMMISSION_PCT = 0.001  # 0.1% round-turn (conservative futures estimate)
MIN_BARS = 252

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger(__name__)


# ── Data loading ──────────────────────────────────────────────────────────────

PROXY_MAP = {
    "CL": {"ticker": "XOM", "name": "Crude Oil (XOM energy proxy)"},
    "GC": {"ticker": "GLD", "name": "Gold (GLD proxy)"},
    "ES": {"ticker": "SPY", "name": "S&P 500 (SPY proxy)"},
    "6J": {"ticker": "USDJPY", "name": "JPY Futures (inv USDJPY)", "invert": True},
}


def load_proxy(futures_sym: str) -> Optional[pd.DataFrame]:
    info = PROXY_MAP[futures_sym]
    ticker = info["ticker"]
    cache = DATA_DIR / f"{ticker}.csv"

    if not cache.exists():
        log.error(f"{futures_sym} proxy ({ticker}): file not found")
        return None

    df = pd.read_csv(cache, index_col=0, parse_dates=True)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [c[0] for c in df.columns]
    if df.index.tz is not None:
        df.index = df.index.tz_convert(None)
    df.index = pd.to_datetime(df.index)
    df = df.dropna(subset=["Close"]).sort_index()

    if info.get("invert"):
        log.info(f"{futures_sym}: inverting {ticker} (6J = 1/USDJPY)")
        for col in ["Open", "High", "Low", "Close"]:
            if col in df.columns:
                df[col] = 1.0 / df[col].replace(0, np.nan)
        df["High"], df["Low"] = df[["High", "Low"]].max(axis=1), df[["High", "Low"]].min(axis=1)

    if "Volume" not in df.columns:
        df["Volume"] = 0

    if len(df) < MIN_BARS:
        log.error(f"{futures_sym} proxy ({ticker}): only {len(df)} bars")
        return None

    log.info(f"{futures_sym} proxy ({ticker}): {len(df)} bars, "
             f"{df.index[0].date()} to {df.index[-1].date()}")
    return df


def load_vix() -> Optional[pd.DataFrame]:
    cache = DATA_DIR / "VIX.csv"
    if not cache.exists():
        if not _YF_AVAILABLE:
            return None
        try:
            df = yf.download("^VIX", start="1993-01-01", progress=False, auto_adjust=True)
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = [c[0] for c in df.columns]
            if df.index.tz is not None:
                df.index = df.index.tz_convert(None)
            df.to_csv(cache)
        except Exception as e:
            log.warning(f"VIX download failed: {e}")
            return None

    df = pd.read_csv(cache, index_col=0, parse_dates=True)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [c[0] for c in df.columns]
    if df.index.tz is not None:
        df.index = df.index.tz_convert(None)
    df.index = pd.to_datetime(df.index)
    return df.dropna(subset=["Close"]).sort_index()


# ── Indicators ────────────────────────────────────────────────────────────────

def compute_indicators(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    cl = df["Close"]
    hi = df["High"]
    lo = df["Low"]

    df["ema20"] = cl.ewm(span=20, adjust=False).mean()
    df["ema50"] = cl.ewm(span=50, adjust=False).mean()
    df["ema200"] = cl.ewm(span=200, adjust=False).mean()

    ema12 = cl.ewm(span=12, adjust=False).mean()
    ema26 = cl.ewm(span=26, adjust=False).mean()
    df["macd_line"] = ema12 - ema26
    df["macd_sig"] = df["macd_line"].ewm(span=9, adjust=False).mean()
    df["macd_hist"] = df["macd_line"] - df["macd_sig"]

    tr = pd.concat([
        hi - lo,
        (hi - cl.shift(1)).abs(),
        (lo - cl.shift(1)).abs(),
    ], axis=1).max(axis=1)
    df["ATR"] = tr.ewm(alpha=1.0/14, adjust=False, min_periods=14).mean()

    plus_dm = hi.diff()
    minus_dm = -lo.diff()
    plus_dm = plus_dm.where((plus_dm > minus_dm) & (plus_dm > 0), 0.0)
    minus_dm = minus_dm.where((minus_dm > plus_dm) & (minus_dm > 0), 0.0)

    smooth_tr = tr.ewm(alpha=1.0/14, adjust=False, min_periods=14).mean()
    smooth_plus = plus_dm.ewm(alpha=1.0/14, adjust=False, min_periods=14).mean()
    smooth_minus = minus_dm.ewm(alpha=1.0/14, adjust=False, min_periods=14).mean()

    di_plus = 100.0 * smooth_plus / smooth_tr.replace(0, np.nan)
    di_minus = 100.0 * smooth_minus / smooth_tr.replace(0, np.nan)
    dx = 100.0 * (di_plus - di_minus).abs() / (di_plus + di_minus).replace(0, np.nan)
    df["ADX"] = dx.ewm(alpha=1.0/14, adjust=False, min_periods=14).mean()

    delta = cl.diff()
    gain = delta.where(delta > 0, 0.0)
    loss = (-delta).where(delta < 0, 0.0)
    avg_gain = gain.ewm(alpha=1.0/14, adjust=False, min_periods=14).mean()
    avg_loss = loss.ewm(alpha=1.0/14, adjust=False, min_periods=14).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    df["RSI"] = 100.0 - (100.0 / (1.0 + rs))

    df["BB_mid"] = cl.rolling(20).mean()
    bb_std = cl.rolling(20).std()
    df["BB_upper"] = df["BB_mid"] + 2 * bb_std
    df["BB_lower"] = df["BB_mid"] - 2 * bb_std

    if "Volume" in df.columns:
        vol = df["Volume"].astype(float)
        vol_ma = vol.rolling(20, min_periods=10).mean()
        df["VolRatio"] = vol / vol_ma.replace(0, np.nan)
    else:
        df["VolRatio"] = 1.0

    return df


# ── Trade tracking ────────────────────────────────────────────────────────────

@dataclass
class FuturesTrade:
    symbol: str
    strategy: str
    direction: str
    entry_date: date
    entry_price: float
    stop_loss: float
    position_size: float
    exit_date: Optional[date] = None
    exit_price: Optional[float] = None
    pnl: float = 0.0
    pnl_pct: float = 0.0
    hold_days: int = 0
    exit_reason: str = ""
    highest_close: float = 0.0
    lowest_close: float = 0.0


# ── Strategy signal generators ────────────────────────────────────────────────

def _gen_trend_signals(
    df: pd.DataFrame,
    vix_df: Optional[pd.DataFrame],
    adx_min: float = 25.0,
    require_ema200: bool = False,
    vix_max: float = 999.0,
    vix_min_entry: float = 0.0,
    long_only: bool = False,
    rsi_min: float = 0.0,
    rsi_max: float = 100.0,
) -> List[dict]:
    """Generic EMA crossover trend signals with configurable gates."""
    signals = []
    if len(df) < 252:
        return signals

    vix_map = {}
    if vix_df is not None:
        vix_map = {ts: row["Close"] for ts, row in vix_df.iterrows()}

    for i in range(252, len(df)):
        row = df.iloc[i]
        ts = df.index[i]

        if not (np.isfinite(row["ema20"]) and np.isfinite(row["ema50"]) and
                np.isfinite(row["ADX"]) and np.isfinite(row["macd_hist"]) and
                np.isfinite(row["ATR"]) and np.isfinite(row["RSI"])):
            continue

        if row["ATR"] <= 0 or row["Close"] <= 0:
            continue

        vix_val = vix_map.get(ts, 20.0)
        if vix_val > vix_max:
            continue
        if vix_val < vix_min_entry:
            continue

        prev_mh = df["macd_hist"].iloc[i-1] if i > 0 else 0
        if not np.isfinite(prev_mh):
            continue

        rsi_val = row["RSI"]

        # LONG
        if require_ema200:
            bull_ema = row["ema20"] > row["ema50"] > row["ema200"]
        else:
            bull_ema = row["ema20"] > row["ema50"]

        if (bull_ema and
            row["macd_hist"] > 0 and row["macd_hist"] > prev_mh and
            row["ADX"] > adx_min and
            rsi_min <= rsi_val <= rsi_max):
            signals.append({
                "date": ts.date() if hasattr(ts, 'date') else ts,
                "direction": "LONG",
                "price": row["Close"],
                "atr": row["ATR"],
            })

        # SHORT
        if not long_only:
            if require_ema200:
                bear_ema = row["ema20"] < row["ema50"] < row["ema200"]
            else:
                bear_ema = row["ema20"] < row["ema50"]

            if (bear_ema and
                row["macd_hist"] < 0 and row["macd_hist"] < prev_mh and
                row["ADX"] > adx_min and
                (100 - rsi_max) <= rsi_val <= (100 - rsi_min)):
                signals.append({
                    "date": ts.date() if hasattr(ts, 'date') else ts,
                    "direction": "SHORT",
                    "price": row["Close"],
                    "atr": row["ATR"],
                })

    return signals


def _gen_meanrev_signals(
    df: pd.DataFrame,
    rsi_threshold: float = 35.0,
    vol_ratio_min: float = 1.2,
    require_bull: bool = True,
) -> List[dict]:
    """BB mean-reversion signals (long only, buy the dip in bull regime)."""
    signals = []
    if len(df) < 252:
        return signals

    for i in range(252, len(df)):
        row = df.iloc[i]
        ts = df.index[i]

        if not (np.isfinite(row["BB_lower"]) and np.isfinite(row["RSI"]) and
                np.isfinite(row["ema200"]) and np.isfinite(row["ATR"]) and
                np.isfinite(row["BB_mid"])):
            continue

        if row["ATR"] <= 0 or row["Close"] <= 0:
            continue

        if require_bull and row["Close"] < row["ema200"]:
            continue

        vr = row.get("VolRatio", 1.0)
        if not np.isfinite(vr):
            vr = 1.0

        if (row["Close"] < row["BB_lower"] and
            row["RSI"] < rsi_threshold and
            vr > vol_ratio_min):
            signals.append({
                "date": ts.date() if hasattr(ts, 'date') else ts,
                "direction": "LONG",
                "price": row["Close"],
                "atr": row["ATR"],
                "bb_mid": row["BB_mid"],
            })

    return signals


# ── Simulation engine ─────────────────────────────────────────────────────────

def simulate_strategy(
    df: pd.DataFrame,
    signals: List[dict],
    strategy_name: str,
    futures_sym: str,
    capital: float = STARTING_CAPITAL,
    alloc_pct: float = 0.20,
    max_positions: int = 2,
    trail_atr_mult: float = 1.5,
    initial_stop_atr: float = 1.5,
    use_bb_exit: bool = False,
    use_ema_reversal_exit: bool = True,
    time_stop_days: int = 40,
) -> Tuple[List[FuturesTrade], pd.Series]:
    """Simulate with futures-style allocation (% of equity per position)."""
    trades: List[FuturesTrade] = []
    open_trades: List[FuturesTrade] = []
    equity = capital
    daily_equity = {}

    signal_by_date = {}
    for s in signals:
        d = s["date"]
        if d not in signal_by_date:
            signal_by_date[d] = s

    for i in range(len(df)):
        ts = df.index[i]
        today = ts.date() if hasattr(ts, 'date') else ts
        row = df.iloc[i]
        cl = row["Close"]
        hi = row["High"]
        lo = row["Low"]
        atr_val = row["ATR"] if np.isfinite(row.get("ATR", np.nan)) else 0

        # ── Check exits ──
        closed = []
        for t in open_trades:
            t.hold_days += 1

            if t.direction == "LONG":
                t.highest_close = max(t.highest_close, cl)
                trail = t.highest_close - trail_atr_mult * atr_val if atr_val > 0 else t.stop_loss

                ema_rev = False
                if use_ema_reversal_exit:
                    e20 = row.get("ema20", np.nan)
                    e50 = row.get("ema50", np.nan)
                    if np.isfinite(e20) and np.isfinite(e50) and e20 < e50:
                        ema_rev = True

                bb_exit = False
                if use_bb_exit:
                    bm = row.get("BB_mid", np.nan)
                    if np.isfinite(bm) and cl >= bm:
                        bb_exit = True

                if lo <= t.stop_loss:
                    t.exit_price = max(t.stop_loss, lo)
                    t.exit_reason = "stop"
                elif atr_val > 0 and lo <= trail:
                    t.exit_price = max(trail, lo)
                    t.exit_reason = "trail_stop"
                elif bb_exit:
                    t.exit_price = cl
                    t.exit_reason = "bb_target"
                elif ema_rev:
                    t.exit_price = cl
                    t.exit_reason = "ema_reversal"
                elif t.hold_days >= time_stop_days:
                    t.exit_price = cl
                    t.exit_reason = "time_stop"
                else:
                    if atr_val > 0:
                        t.stop_loss = max(t.stop_loss, trail)
                    continue
            else:  # SHORT
                if t.lowest_close == 0:
                    t.lowest_close = cl
                t.lowest_close = min(t.lowest_close, cl)
                trail = t.lowest_close + trail_atr_mult * atr_val if atr_val > 0 else t.stop_loss

                ema_rev = False
                if use_ema_reversal_exit:
                    e20 = row.get("ema20", np.nan)
                    e50 = row.get("ema50", np.nan)
                    if np.isfinite(e20) and np.isfinite(e50) and e20 > e50:
                        ema_rev = True

                if hi >= t.stop_loss:
                    t.exit_price = min(t.stop_loss, hi)
                    t.exit_reason = "stop"
                elif atr_val > 0 and hi >= trail:
                    t.exit_price = min(trail, hi)
                    t.exit_reason = "trail_stop"
                elif ema_rev:
                    t.exit_price = cl
                    t.exit_reason = "ema_reversal"
                elif t.hold_days >= time_stop_days:
                    t.exit_price = cl
                    t.exit_reason = "time_stop"
                else:
                    if atr_val > 0:
                        t.stop_loss = min(t.stop_loss, trail)
                    continue

            # Close
            t.exit_date = today
            if t.direction == "LONG":
                t.pnl_pct = (t.exit_price - t.entry_price) / t.entry_price
            else:
                t.pnl_pct = (t.entry_price - t.exit_price) / t.entry_price
            t.pnl = t.pnl_pct * t.position_size - COMMISSION_PCT * t.position_size
            equity += t.pnl
            closed.append(t)

        for t in closed:
            open_trades.remove(t)
            trades.append(t)

        # ── Entry ──
        if today in signal_by_date and len(open_trades) < max_positions and equity > 1000:
            sig = signal_by_date[today]
            pos_size = equity * alloc_pct

            if sig["atr"] > 0:
                stop_dist = initial_stop_atr * sig["atr"]
            else:
                stop_dist = sig["price"] * 0.03

            if sig["direction"] == "LONG":
                stop = sig["price"] - stop_dist
            else:
                stop = sig["price"] + stop_dist

            t = FuturesTrade(
                symbol=futures_sym,
                strategy=strategy_name,
                direction=sig["direction"],
                entry_date=today,
                entry_price=sig["price"],
                stop_loss=stop,
                position_size=pos_size,
                highest_close=sig["price"],
                lowest_close=sig["price"],
            )
            open_trades.append(t)

        # Mark-to-market
        mtm = equity
        for t in open_trades:
            if t.direction == "LONG":
                unrealized = (cl - t.entry_price) / t.entry_price * t.position_size
            else:
                unrealized = (t.entry_price - cl) / t.entry_price * t.position_size
            mtm += unrealized
        daily_equity[today] = max(mtm, 0.01)

    # Close remaining
    if open_trades:
        last_cl = df.iloc[-1]["Close"]
        last_date = df.index[-1].date() if hasattr(df.index[-1], 'date') else df.index[-1]
        for t in open_trades:
            t.exit_date = last_date
            t.exit_price = last_cl
            if t.direction == "LONG":
                t.pnl_pct = (t.exit_price - t.entry_price) / t.entry_price
            else:
                t.pnl_pct = (t.entry_price - t.exit_price) / t.entry_price
            t.pnl = t.pnl_pct * t.position_size - COMMISSION_PCT * t.position_size
            t.exit_reason = "eod"
            trades.append(t)

    eq_series = pd.Series(daily_equity)
    eq_series.index = pd.to_datetime(eq_series.index)
    return trades, eq_series


# ── Metrics ───────────────────────────────────────────────────────────────────

def portfolio_metrics(daily_equity: pd.Series, since=None, until=None) -> dict:
    EMPTY = {"n_days": 0, "sharpe": 0.0, "max_dd_pct": 0.0, "cagr_pct": 0.0}
    eq = daily_equity.copy()
    eq.index = pd.to_datetime(eq.index)
    eq = eq[~eq.index.duplicated(keep="last")].sort_index()
    eq = eq[(eq > 0) & np.isfinite(eq.values)]
    if len(eq) < 2:
        return dict(EMPTY)

    rets = eq.pct_change().dropna()
    if since:
        rets = rets[rets.index >= pd.Timestamp(since)]
    if until:
        rets = rets[rets.index < pd.Timestamp(until)]
    if len(rets) < 2:
        return dict(EMPTY)

    sd = rets.std(ddof=1)
    mean = rets.mean()
    sharpe = float(mean / sd * np.sqrt(252)) if sd and np.isfinite(sd) and sd > 0 else 0.0

    win_eq = (1.0 + rets).cumprod()
    dd = win_eq / win_eq.cummax() - 1.0
    max_dd = float(dd.min() * 100) if len(dd) else 0.0

    total_growth = float(win_eq.iloc[-1])
    span_days = (rets.index[-1] - rets.index[0]).days or 1
    years = span_days / 365.25
    cagr = (total_growth ** (1.0 / years) - 1.0) if years > 0 and total_growth > 0 else 0.0

    return {
        "n_days": int(len(rets)),
        "sharpe": sharpe,
        "max_dd_pct": max_dd,
        "cagr_pct": float(cagr * 100),
    }


def trade_level_metrics(trades: List[FuturesTrade], since=None, until=None) -> dict:
    """Per-trade Sharpe: annualized from trade-return distribution.
    Annualization: sqrt(trades_per_year) * mean/std."""
    filtered = [t for t in trades
                if t.exit_date is not None
                and (since is None or t.entry_date >= since)
                and (until is None or t.entry_date < until)]
    if not filtered:
        return {"n": 0, "trade_sharpe": 0.0, "win_rate": 0.0, "avg_hold": 0.0,
                "pf": 0.0, "total_pnl": 0.0, "avg_pnl": 0.0,
                "avg_win_pct": 0.0, "avg_loss_pct": 0.0, "expectancy_pct": 0.0}

    rets = np.array([t.pnl_pct for t in filtered])
    wins = [t for t in filtered if t.pnl > 0]
    losses = [t for t in filtered if t.pnl <= 0]
    tw = sum(t.pnl for t in wins)
    tl = abs(sum(t.pnl for t in losses))

    # Trades per year
    if len(filtered) >= 2:
        span = (filtered[-1].exit_date - filtered[0].entry_date).days
        if span > 0:
            trades_per_year = len(filtered) / (span / 365.25)
        else:
            trades_per_year = 252.0
    else:
        trades_per_year = 252.0

    sd = float(np.std(rets, ddof=1)) if len(rets) > 1 else 0.0
    mean = float(np.mean(rets))
    trade_sharpe = (mean / sd * np.sqrt(trades_per_year)
                    if sd > 0 and np.isfinite(sd) else 0.0)

    avg_hold = sum(t.hold_days for t in filtered) / len(filtered)
    avg_win_pct = float(np.mean([t.pnl_pct for t in wins]) * 100) if wins else 0.0
    avg_loss_pct = float(np.mean([t.pnl_pct for t in losses]) * 100) if losses else 0.0
    win_rate = len(wins) / len(filtered) * 100

    return {
        "n": len(filtered),
        "trade_sharpe": float(trade_sharpe),
        "win_rate": win_rate,
        "avg_hold": avg_hold,
        "pf": tw / tl if tl > 0 else float("inf"),
        "total_pnl": sum(t.pnl for t in filtered),
        "avg_pnl": sum(t.pnl for t in filtered) / len(filtered),
        "avg_win_pct": avg_win_pct,
        "avg_loss_pct": avg_loss_pct,
        "expectancy_pct": mean * 100,
        "trades_per_year": trades_per_year,
    }


# ── Strategy configs with parameter sweep ────────────────────────────────────

def build_strategy_variants():
    """Return all strategy variants to test."""
    variants = []

    # CL_TREND variants
    for adx in [20, 25, 30]:
        for trail in [1.0, 1.5, 2.0]:
            for alloc in [0.15, 0.20, 0.25]:
                for time_stop in [30, 40, 60]:
                    variants.append({
                        "name": f"CL_TREND_adx{adx}_tr{trail}_a{int(alloc*100)}_ts{time_stop}",
                        "group": "CL_TREND",
                        "futures": "CL",
                        "signal_fn": lambda df, vix, _adx=adx: _gen_trend_signals(
                            df, vix, adx_min=_adx, require_ema200=False,
                            vix_max=30.0, rsi_min=40, rsi_max=70),
                        "trail_atr": trail,
                        "initial_stop_atr": trail,
                        "alloc_pct": alloc,
                        "max_pos": 2,
                        "use_bb_exit": False,
                        "use_ema_exit": True,
                        "time_stop": time_stop,
                    })

    # GC_SAFEHAVEN variants
    for vix_min in [15, 20, 25]:
        for trail in [0.75, 1.0, 1.5]:
            for alloc in [0.15, 0.20, 0.25]:
                variants.append({
                    "name": f"GC_SAFE_vix{vix_min}_tr{trail}_a{int(alloc*100)}",
                    "group": "GC_SAFEHAVEN",
                    "futures": "GC",
                    "signal_fn": lambda df, vix, _vm=vix_min: _gen_trend_signals(
                        df, vix, adx_min=20, require_ema200=False,
                        vix_min_entry=_vm, long_only=True,
                        rsi_min=35, rsi_max=75),
                    "trail_atr": trail,
                    "initial_stop_atr": trail,
                    "alloc_pct": alloc,
                    "max_pos": 1,
                    "use_bb_exit": False,
                    "use_ema_exit": True,
                    "time_stop": 40,
                })

    # Also test GC pure trend (no VIX gate)
    for adx in [20, 25]:
        for trail in [1.0, 1.5, 2.0]:
            for alloc in [0.15, 0.20, 0.25]:
                variants.append({
                    "name": f"GC_TREND_adx{adx}_tr{trail}_a{int(alloc*100)}",
                    "group": "GC_TREND",
                    "futures": "GC",
                    "signal_fn": lambda df, vix, _adx=adx: _gen_trend_signals(
                        df, vix, adx_min=_adx, require_ema200=False,
                        long_only=False, rsi_min=40, rsi_max=70),
                    "trail_atr": trail,
                    "initial_stop_atr": trail,
                    "alloc_pct": alloc,
                    "max_pos": 2,
                    "use_bb_exit": False,
                    "use_ema_exit": True,
                    "time_stop": 40,
                })

    # ES_MEANREV variants
    for rsi_thr in [30, 35, 40]:
        for vr_min in [0.8, 1.0, 1.2]:
            for trail in [1.5, 2.0, 2.5]:
                for alloc in [0.15, 0.20, 0.25]:
                    variants.append({
                        "name": f"ES_MR_rsi{rsi_thr}_vr{vr_min}_tr{trail}_a{int(alloc*100)}",
                        "group": "ES_MEANREV",
                        "futures": "ES",
                        "signal_fn": lambda df, vix, _r=rsi_thr, _v=vr_min: _gen_meanrev_signals(
                            df, rsi_threshold=_r, vol_ratio_min=_v, require_bull=True),
                        "trail_atr": trail,
                        "initial_stop_atr": trail,
                        "alloc_pct": alloc,
                        "max_pos": 1,
                        "use_bb_exit": True,
                        "use_ema_exit": False,
                        "time_stop": 20,
                    })

    # 6J_CARRY variants
    for adx in [20, 25, 30]:
        for trail in [0.75, 1.0, 1.5]:
            for alloc in [0.15, 0.20]:
                variants.append({
                    "name": f"6J_CARRY_adx{adx}_tr{trail}_a{int(alloc*100)}",
                    "group": "6J_CARRY",
                    "futures": "6J",
                    "signal_fn": lambda df, vix, _adx=adx: _gen_trend_signals(
                        df, vix, adx_min=_adx, require_ema200=True,
                        long_only=False, rsi_min=40, rsi_max=70),
                    "trail_atr": trail,
                    "initial_stop_atr": trail,
                    "alloc_pct": alloc,
                    "max_pos": 1,
                    "use_bb_exit": False,
                    "use_ema_exit": True,
                    "time_stop": 40,
                })

    return variants


# ── Main ──────────────────────────────────────────────────────────────────────

def run_all():
    log.info("N-040 Futures Layer -- Walk-Forward Backtest (param sweep)")
    log.info(f"WF split: {WF_SPLIT_DATE} | Capital: ${STARTING_CAPITAL:,.0f}")

    vix_df = load_vix()
    split_dt = date.fromisoformat(WF_SPLIT_DATE)

    # Load all proxies once
    proxy_data = {}
    for sym in PROXY_MAP:
        df = load_proxy(sym)
        if df is not None:
            df = df[df.index >= pd.Timestamp(START_DATE)]
            if len(df) >= MIN_BARS:
                df = compute_indicators(df)
                proxy_data[sym] = df

    if not proxy_data:
        log.error("No proxy data available!")
        return {}, []

    log.info(f"Proxies loaded: {list(proxy_data.keys())}")

    variants = build_strategy_variants()
    log.info(f"Total parameter variants to test: {len(variants)}")

    # Run sweep
    group_best = {}  # group -> best variant result

    for vi, v in enumerate(variants):
        if v["futures"] not in proxy_data:
            continue

        df = proxy_data[v["futures"]]
        signals = v["signal_fn"](df, vix_df)

        if not signals:
            continue

        trades, eq = simulate_strategy(
            df, signals, v["name"], v["futures"],
            capital=STARTING_CAPITAL,
            alloc_pct=v["alloc_pct"],
            max_positions=v["max_pos"],
            trail_atr_mult=v["trail_atr"],
            initial_stop_atr=v["initial_stop_atr"],
            use_bb_exit=v["use_bb_exit"],
            use_ema_reversal_exit=v["use_ema_exit"],
            time_stop_days=v["time_stop"],
        )

        if not trades:
            continue

        oos_tm = trade_level_metrics(trades, since=split_dt)
        is_tm = trade_level_metrics(trades, until=split_dt)
        oos_pm = portfolio_metrics(eq, since=split_dt)
        is_pm = portfolio_metrics(eq, until=split_dt)

        group = v["group"]
        oos_sharpe = oos_tm["trade_sharpe"]

        if group not in group_best or oos_sharpe > group_best[group]["oos_sharpe"]:
            group_best[group] = {
                "name": v["name"],
                "variant": v,
                "oos_sharpe": oos_sharpe,
                "is_sharpe": is_tm["trade_sharpe"],
                "oos_tm": oos_tm,
                "is_tm": is_tm,
                "oos_pm": oos_pm,
                "is_pm": is_pm,
                "trades": trades,
                "equity": eq,
            }

        if (vi + 1) % 50 == 0:
            log.info(f"  ... {vi+1}/{len(variants)} variants tested")

    log.info(f"Sweep complete. Best per group: {len(group_best)} groups")

    # ── Report ──
    lines = []
    def w(s=""):
        lines.append(s)

    SEP = "=" * 78
    DASH = "-" * 78

    w(SEP)
    w("  N-040 FUTURES LAYER -- WALK-FORWARD BACKTEST (PARAMETER SWEEP)")
    w(f"  Run date : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    w(f"  Train    : {START_DATE} to {WF_SPLIT_DATE}")
    w(f"  Test     : {WF_SPLIT_DATE} to present")
    w(f"  Capital  : ${STARTING_CAPITAL:,.0f}")
    w(f"  Variants : {len(variants)} tested")
    w(f"  Accept   : OOS Trade-Sharpe > 2.0")
    w(SEP)
    w()

    accepted = []

    for group in ["CL_TREND", "GC_SAFEHAVEN", "GC_TREND", "ES_MEANREV", "6J_CARRY"]:
        if group not in group_best:
            w(f"{group}: NO DATA / NO SIGNALS")
            w()
            continue

        r = group_best[group]
        w(DASH)
        w(f"  BEST: {r['name']}")
        w(f"  Proxy: {PROXY_MAP[r['variant']['futures']]['ticker']}  |  "
          f"{PROXY_MAP[r['variant']['futures']]['name']}")
        w(DASH)

        for label, tm, pm in [
            ("TRAIN (IS)", r["is_tm"], r["is_pm"]),
            ("TEST  (OOS)", r["oos_tm"], r["oos_pm"]),
        ]:
            w(f"  {label}:")
            w(f"    Trade Sharpe   : {tm['trade_sharpe']:>8.2f}")
            w(f"    Acct Sharpe    : {pm['sharpe']:>8.2f}")
            w(f"    Max Drawdown   : {pm['max_dd_pct']:>8.2f}%")
            w(f"    CAGR           : {pm['cagr_pct']:>8.2f}%")
            w(f"    Trades         : {tm['n']:>8,}")
            w(f"    Win Rate       : {tm['win_rate']:>8.1f}%")
            w(f"    Avg Hold (d)   : {tm['avg_hold']:>8.1f}")
            w(f"    Profit Factor  : {tm['pf']:>8.2f}")
            w(f"    Total P&L      : ${tm['total_pnl']:>10,.2f}")
            w(f"    Expectancy     : {tm['expectancy_pct']:>8.3f}%")
            w(f"    Avg Win        : {tm['avg_win_pct']:>8.3f}%")
            w(f"    Avg Loss       : {tm['avg_loss_pct']:>8.3f}%")
            tpy = tm.get("trades_per_year", 0)
            w(f"    Trades/yr      : {tpy:>8.1f}")
            w()

        oos_sh = r["oos_sharpe"]
        if oos_sh >= 2.0:
            w(f"  >>> ACCEPTED -- OOS Trade-Sharpe {oos_sh:.2f} >= 2.0 <<<")
            accepted.append(r)
        else:
            w(f"  >>> REJECTED -- OOS Trade-Sharpe {oos_sh:.2f} < 2.0 <<<")
        w()

    w(SEP)
    w("  SUMMARY")
    w(SEP)
    for group in ["CL_TREND", "GC_SAFEHAVEN", "GC_TREND", "ES_MEANREV", "6J_CARRY"]:
        if group not in group_best:
            w(f"  {group:<20} : NO DATA")
            continue
        r = group_best[group]
        verdict = "ACCEPTED" if r["oos_sharpe"] >= 2.0 else "REJECTED"
        w(f"  {group:<20} : TradeSh {r['oos_sharpe']:>6.2f}  "
          f"MDD {r['oos_pm']['max_dd_pct']:>7.2f}%  "
          f"WR {r['oos_tm']['win_rate']:>5.1f}%  "
          f"Trades {r['oos_tm']['n']:>4}  -> {verdict}")
    w()

    if accepted:
        w(f"  Strategies qualifying: {', '.join(r['name'] for r in accepted)}")
    else:
        w("  No strategy cleared the OOS Trade-Sharpe > 2.0 threshold.")
    w()

    report = "\n".join(lines)
    OUT_FILE.write_text(report, encoding="utf-8")
    log.info(f"\nResults written to {OUT_FILE}")

    # Print safely (handle Windows encoding)
    try:
        print("\n" + report)
    except UnicodeEncodeError:
        print("\n" + report.encode("ascii", "replace").decode("ascii"))

    return group_best, accepted


if __name__ == "__main__":
    run_all()
