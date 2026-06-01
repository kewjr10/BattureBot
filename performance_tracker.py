"""
performance_tracker.py — Live portfolio performance metrics for BattureBot.

PURPOSE
-------
The bot already logs per-trade P&L (trade_log.jsonl) and renders an EOD HTML
status (daily_status.py), but it has no persistent daily equity series and
no risk-adjusted return metric. Without those, neither a human reviewer nor
the daily_review.py Claude prompt can tell whether good P&L came from real
edge or from leverage / volatility / luck.

This module fills that gap with three responsibilities:

  1. **append_equity_snapshot()** — append today's EOD equity, cash and
     portfolio_value to data/equity_log.csv. Idempotent: if today's row is
     already present, do nothing.

  2. **compute_sharpe()** — read equity_log.csv, compute the annualized
     Sharpe ratio of daily returns using the current 3-month T-bill yield
     (FRED series DGS3MO) as the risk-free rate. Returns None when fewer
     than 5 data points are available (anything less is statistical noise).

  3. **compute_trade_sharpe()** — a per-trade Sharpe-like "trade quality"
     ratio computed directly from trade_log.jsonl closed trades. Unlike the
     equity-series Sharpe this is NOT annualized — it is mean(pnl_pct) /
     std(pnl_pct) over closed trades, a unitless measure of consistency.

DESIGN NOTES
------------
- We deliberately avoid importing pandas here. equity_log.csv is at most a
  few thousand rows over the bot's lifetime; the stdlib csv module is
  sufficient and keeps this module importable in lightweight contexts
  (e.g. notifier scripts, tests).

- The risk-free rate is cached at data/risk_free_rate_cache.json with a
  24-hour TTL, mirroring the cache pattern used in macro_sentinel.py. We do
  NOT reuse fred_cache.json because that file is owned by
  fetch_fred_indicators() and overwritten on every macro scan.

- Sharpe convention used: annualized = (mean(r_daily) - rf_daily) /
  std(r_daily) * sqrt(252), where rf_daily = rf_annual / 252. This is the
  standard "ex-post" Sharpe used by most portfolio software.
"""

from __future__ import annotations

import csv
import json
import logging
import math
import os
import time
from datetime import date as _date
from typing import Optional

import requests

logger = logging.getLogger(__name__)

# ── Paths ─────────────────────────────────────────────────────────────────────
_HERE             = os.path.dirname(os.path.abspath(__file__))
EQUITY_LOG_PATH   = os.path.join(_HERE, "data", "equity_log.csv")
TRADE_LOG_PATH    = os.path.join(_HERE, "data", "trade_log.jsonl")
RF_CACHE_PATH     = os.path.join(_HERE, "data", "risk_free_rate_cache.json")

# ── Constants ─────────────────────────────────────────────────────────────────
EQUITY_LOG_HEADER = ["date", "equity", "cash", "portfolio_value"]
TRADING_DAYS      = 252                 # business days per year, US equities
MIN_EQUITY_POINTS = 5                   # below this Sharpe is noise
MIN_TRADE_POINTS  = 5                   # below this trade Sharpe is noise
RF_CACHE_TTL_SEC  = 86_400              # 24h is plenty for a T-bill rate
RF_FALLBACK_RATE  = 0.045               # safety fallback if FRED is down and no cache

_FRED_DGS3MO_URL = "https://api.stlouisfed.org/fred/series/observations"


# ──────────────────────────────────────────────────────────────────────────────
# 1. EOD equity snapshot — append to data/equity_log.csv
# ──────────────────────────────────────────────────────────────────────────────

def append_equity_snapshot(
    snapshot_date: str,
    equity: float,
    cash: float,
    portfolio_value: float,
    path: str = EQUITY_LOG_PATH,
) -> bool:
    """Append a single EOD equity row to ``equity_log.csv``.

    Writes the header on first call. Idempotent: if a row with
    ``snapshot_date`` already exists in the file, this is a no-op and the
    function returns ``False``. This protects against duplicate rows when the
    daily report is regenerated (e.g. manually rerun after-hours).

    Parameters
    ----------
    snapshot_date :
        ISO date string ``YYYY-MM-DD`` for the row being written.
    equity :
        Total account equity at snapshot time (cash + positions, mark-to-market).
    cash :
        Free cash balance.
    portfolio_value :
        Market value of held positions only (equity - cash for a long-only
        cash account; Alpaca exposes this directly as ``portfolio_value``).
    path :
        Override the file path. Used by tests; production callers should
        leave this at the default.

    Returns
    -------
    bool
        ``True`` if a new row was appended, ``False`` if ``snapshot_date``
        was already present (idempotency hit) or on write failure.
    """
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)

        # Idempotency check — scan existing dates if file exists.
        if os.path.exists(path):
            existing_dates = _read_existing_dates(path)
            if snapshot_date in existing_dates:
                logger.info(
                    f"equity_log: snapshot for {snapshot_date} already present — skipping."
                )
                return False
            write_header = False
        else:
            write_header = True

        with open(path, "a", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            if write_header:
                writer.writerow(EQUITY_LOG_HEADER)
            writer.writerow([
                snapshot_date,
                f"{float(equity):.2f}",
                f"{float(cash):.2f}",
                f"{float(portfolio_value):.2f}",
            ])
        logger.info(
            f"equity_log: appended {snapshot_date} equity=${equity:,.2f} "
            f"cash=${cash:,.2f} pv=${portfolio_value:,.2f}"
        )
        return True
    except Exception as e:
        logger.error(f"equity_log: failed to append snapshot — {e}")
        return False


def _read_existing_dates(path: str) -> set:
    """Return the set of ``date`` values currently in ``equity_log.csv``.

    Used by :func:`append_equity_snapshot` for the idempotency check. Returns
    an empty set on any read error so the caller treats the file as fresh.
    """
    dates: set = set()
    try:
        with open(path, "r", newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                d = (row.get("date") or "").strip()
                if d:
                    dates.add(d)
    except Exception:
        pass
    return dates


def _read_equity_series(path: str = EQUITY_LOG_PATH) -> list:
    """Load ``equity_log.csv`` into a list of ``(date_str, equity_float)`` tuples.

    Rows are returned sorted by date ascending. Malformed rows are silently
    skipped. Returns ``[]`` if the file does not exist.
    """
    if not os.path.exists(path):
        return []
    out: list = []
    try:
        with open(path, "r", newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                d = (row.get("date") or "").strip()
                if not d:
                    continue
                try:
                    eq = float(row.get("equity", ""))
                except (TypeError, ValueError):
                    continue
                out.append((d, eq))
    except Exception as e:
        logger.warning(f"equity_log: read failed — {e}")
        return []
    out.sort(key=lambda x: x[0])
    return out


# ──────────────────────────────────────────────────────────────────────────────
# 2. Risk-free rate — FRED DGS3MO (3-month T-bill), 24h cached
# ──────────────────────────────────────────────────────────────────────────────

def _fetch_risk_free_rate(
    cache_path: str = RF_CACHE_PATH,
    ttl_seconds: int = RF_CACHE_TTL_SEC,
) -> float:
    """Return the current 3-month T-bill yield (FRED DGS3MO) as a decimal.

    Example: a quote of "4.52" from FRED is returned as ``0.0452``.

    Caching: the result is persisted at ``data/risk_free_rate_cache.json``
    and reused for ``ttl_seconds`` (default 24h). On FRED failure with a
    stale cache present, the stale cache value is returned. On cold-start
    failure with no cache and no FRED_API_KEY, ``RF_FALLBACK_RATE`` (4.5%)
    is returned so Sharpe can still be computed.

    Why DGS3MO: the 3-month Treasury bill is the canonical short-term
    risk-free rate used in academic and industry Sharpe calculations.
    macro_sentinel.py already wires FRED auth, so this reuses that key.
    """
    # ── Try fresh cache ──────────────────────────────────────────────────
    cached = _load_rf_cache(cache_path, ttl_seconds)
    if cached is not None:
        return cached

    # ── Lazy import — avoid circular import with config at module-load time
    try:
        from config import FRED_API_KEY
    except Exception:
        FRED_API_KEY = ""

    if not FRED_API_KEY:
        stale = _load_rf_cache(cache_path, ttl_seconds=10**12)  # ignore TTL
        if stale is not None:
            logger.warning("risk_free_rate: no FRED_API_KEY — using stale cache.")
            return stale
        logger.warning(
            f"risk_free_rate: no FRED_API_KEY and no cache — "
            f"falling back to {RF_FALLBACK_RATE:.3f}."
        )
        return RF_FALLBACK_RATE

    try:
        resp = requests.get(
            _FRED_DGS3MO_URL,
            params={
                "series_id":  "DGS3MO",
                "api_key":    FRED_API_KEY,
                "sort_order": "desc",
                "limit":      5,           # latest few; FRED publishes "." for holidays
                "file_type":  "json",
            },
            timeout=15,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"FRED HTTP {resp.status_code}")
        observations = resp.json().get("observations", [])
        rate_pct: Optional[float] = None
        for obs in observations:
            raw = obs.get("value", ".")
            if raw not in (".", ""):
                rate_pct = float(raw)
                break
        if rate_pct is None:
            raise RuntimeError("FRED returned no usable DGS3MO observations")
        rate_decimal = rate_pct / 100.0
        _save_rf_cache(cache_path, rate_decimal)
        logger.info(f"risk_free_rate: DGS3MO={rate_pct:.2f}% (decimal={rate_decimal:.4f})")
        return rate_decimal
    except Exception as e:
        logger.warning(f"risk_free_rate: FRED fetch failed — {e}")
        stale = _load_rf_cache(cache_path, ttl_seconds=10**12)
        if stale is not None:
            return stale
        return RF_FALLBACK_RATE


def _load_rf_cache(path: str, ttl_seconds: int) -> Optional[float]:
    """Return cached risk-free rate if file exists and is younger than ``ttl_seconds``.

    Pass an absurd ``ttl_seconds`` (e.g. ``10**12``) to read regardless of age
    — used as a last-ditch fallback when a live FRED fetch fails.
    """
    try:
        if not os.path.exists(path):
            return None
        if time.time() - os.path.getmtime(path) >= ttl_seconds:
            return None
        with open(path, "r", encoding="utf-8") as fh:
            payload = json.load(fh)
        val = payload.get("rate")
        if val is None:
            return None
        return float(val)
    except Exception:
        return None


def _save_rf_cache(path: str, rate_decimal: float) -> None:
    """Persist the risk-free rate (as a decimal) with a fetch timestamp."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(
                {"rate": float(rate_decimal), "fetched_at": time.time()},
                fh,
            )
    except Exception as e:
        logger.warning(f"risk_free_rate: cache write failed — {e}")


# ──────────────────────────────────────────────────────────────────────────────
# 3. Sharpe on the equity series
# ──────────────────────────────────────────────────────────────────────────────

def compute_sharpe(
    path: str = EQUITY_LOG_PATH,
    min_points: int = MIN_EQUITY_POINTS,
    risk_free_rate: Optional[float] = None,
) -> Optional[dict]:
    """Annualized Sharpe ratio of the daily equity series.

    Formula
    -------
    ``r_t = equity_t / equity_{t-1} - 1``   (simple daily returns)
    ``rf_daily = rf_annual / 252``
    ``sharpe  = (mean(r_t) - rf_daily) / std(r_t, ddof=1) * sqrt(252)``

    We use the **sample** standard deviation (``ddof=1``) because the equity
    series is a sample drawn from the bot's unknown return-generating
    process — the population sigma is what we are estimating.

    Returns
    -------
    dict | None
        ``None`` if fewer than ``min_points`` equity rows are available
        (need ``min_points`` rows → ``min_points - 1`` returns, anything
        less is noise) or if return std == 0 (would divide by zero — e.g.
        equity has been perfectly flat). Otherwise::

            {
              "sharpe":               float,   # annualized
              "n_returns":            int,     # number of daily returns
              "mean_daily_return":    float,   # arithmetic mean
              "std_daily_return":     float,   # sample stdev
              "annualized_return":    float,   # mean * 252 (approx, not compounded)
              "risk_free_rate":       float,   # annual decimal used
              "first_date":           str,     # first equity row date
              "last_date":            str,     # last equity row date
            }

    Parameters
    ----------
    risk_free_rate :
        Override the FRED lookup. Tests should pass a fixed rate so the
        math is deterministic; production should pass ``None``.
    """
    series = _read_equity_series(path)
    if len(series) < min_points:
        logger.info(
            f"compute_sharpe: {len(series)} equity points "
            f"< min_points={min_points} — returning None."
        )
        return None

    dates    = [d for d, _ in series]
    equities = [e for _, e in series]

    # Daily simple returns (length = n - 1)
    returns: list = []
    for prev, curr in zip(equities[:-1], equities[1:]):
        if prev <= 0:
            # Negative or zero equity is broken data — skip this transition.
            continue
        returns.append(curr / prev - 1.0)

    n = len(returns)
    if n < min_points - 1:
        return None

    mean_r = sum(returns) / n
    # Sample (ddof=1) variance
    if n < 2:
        return None
    var_r = sum((r - mean_r) ** 2 for r in returns) / (n - 1)
    std_r = math.sqrt(var_r)
    if std_r == 0:
        logger.info("compute_sharpe: zero return variance — Sharpe undefined.")
        return None

    rf_annual = _fetch_risk_free_rate() if risk_free_rate is None else risk_free_rate
    rf_daily  = rf_annual / TRADING_DAYS

    sharpe = (mean_r - rf_daily) / std_r * math.sqrt(TRADING_DAYS)

    return {
        "sharpe":            sharpe,
        "n_returns":         n,
        "mean_daily_return": mean_r,
        "std_daily_return":  std_r,
        "annualized_return": mean_r * TRADING_DAYS,
        "risk_free_rate":    rf_annual,
        "first_date":        dates[0],
        "last_date":         dates[-1],
    }


# ──────────────────────────────────────────────────────────────────────────────
# 4. Per-trade Sharpe proxy — "trade quality" from trade_log.jsonl
# ──────────────────────────────────────────────────────────────────────────────

def compute_trade_sharpe(
    trade_log_path: str = TRADE_LOG_PATH,
    min_trades: int = MIN_TRADE_POINTS,
) -> Optional[dict]:
    """Per-trade Sharpe proxy from closed trades in ``trade_log.jsonl``.

    Reads only **closed** trades (rows that have both ``exit_date`` and
    ``pnl_pct``) — open positions and entry-only event rows are skipped.

    Formula
    -------
    ``mean(pnl_pct) / std(pnl_pct, ddof=1)``

    This is NOT annualized. Trades are episodic events, not regularly-spaced
    samples, so no ``sqrt(N)`` factor applies. The number is a unitless
    "edge-to-noise" ratio: > 0.5 is typically healthy for swing strategies,
    > 1.0 is excellent.

    Returns
    -------
    dict | None
        ``None`` if fewer than ``min_trades`` closed trades, or if the
        pnl_pct standard deviation is zero. Otherwise::

            {
              "trade_sharpe": float,   # mean / std
              "n_trades":     int,
              "mean_pnl_pct": float,
              "std_pnl_pct":  float,
              "win_rate":     float,   # fraction of trades with pnl_pct > 0
            }
    """
    if not os.path.exists(trade_log_path):
        return None

    pnls: list = []
    try:
        with open(trade_log_path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                # Only closed trades.
                if not rec.get("exit_date"):
                    continue
                if "pnl_pct" not in rec:
                    continue
                try:
                    pnls.append(float(rec["pnl_pct"]))
                except (TypeError, ValueError):
                    continue
    except Exception as e:
        logger.warning(f"trade_log: read failed — {e}")
        return None

    n = len(pnls)
    if n < min_trades:
        return None

    mean_p = sum(pnls) / n
    var_p  = sum((p - mean_p) ** 2 for p in pnls) / (n - 1)
    std_p  = math.sqrt(var_p)
    if std_p == 0:
        return None

    wins = sum(1 for p in pnls if p > 0)

    return {
        "trade_sharpe": mean_p / std_p,
        "n_trades":     n,
        "mean_pnl_pct": mean_p,
        "std_pnl_pct":  std_p,
        "win_rate":     wins / n,
    }


# ──────────────────────────────────────────────────────────────────────────────
# 5. Convenience formatter — used by daily_status.py HTML and daily_review.py prompt
# ──────────────────────────────────────────────────────────────────────────────

def format_sharpe_summary(
    equity_sharpe: Optional[dict],
    trade_sharpe:  Optional[dict],
) -> str:
    """Render a one-line, plain-text summary of both Sharpe measures.

    Designed to be cheap and safe to drop into either an HTML cell (after
    html-escaping) or a Claude prompt. Returns the string ``"Sharpe:
    insufficient data"`` when neither measure is computable.
    """
    parts: list = []
    if equity_sharpe is not None:
        parts.append(
            f"Equity Sharpe (ann.) = {equity_sharpe['sharpe']:.2f} "
            f"over {equity_sharpe['n_returns']} daily returns "
            f"({equity_sharpe['first_date']} → {equity_sharpe['last_date']}, "
            f"rf={equity_sharpe['risk_free_rate']*100:.2f}%)"
        )
    if trade_sharpe is not None:
        parts.append(
            f"Trade Sharpe (mean/std of pnl_pct) = {trade_sharpe['trade_sharpe']:.2f} "
            f"over {trade_sharpe['n_trades']} closed trades "
            f"(win rate {trade_sharpe['win_rate']*100:.1f}%)"
        )
    return " | ".join(parts) if parts else "Sharpe: insufficient data"


# ──────────────────────────────────────────────────────────────────────────────
# CLI — quick local check: `python performance_tracker.py`
# ──────────────────────────────────────────────────────────────────────────────

def _cli() -> None:
    """Print current Sharpe metrics. For ad-hoc operator use."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    es = compute_sharpe()
    ts = compute_trade_sharpe()
    print(format_sharpe_summary(es, ts))
    if es is not None:
        print(json.dumps(es, indent=2))
    if ts is not None:
        print(json.dumps(ts, indent=2))


if __name__ == "__main__":
    _cli()
