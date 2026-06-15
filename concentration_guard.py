"""
concentration_guard.py — Mandatory overnight hedge policy for concentrated positions.

POLICY (coordinator, 2026-05-29):
    A position whose notional exposure crosses a concentration threshold of
    account equity must carry an options hedge overnight. Stop-loss orders do
    NOT satisfy the policy at this concentration level — they offer no
    protection against after-hours gap risk.

    Threshold is calendar-aware:
        * 10% of equity when FOMC, earnings, or other scheduled catalyst is
          within 5 trading days
        * 20% of equity otherwise

    Hedge instrument:
        * Long position  -> protective put
        * Short position -> protective call

    EOD enforcement: positions above threshold without an options hedge at
    market close must (a) acquire a hedge, (b) be reduced below threshold, or
    (c) be closed. This module only signals — it never closes a position; the
    bot escalates to the coordinator if a hedge cannot be placed.

This module is pure logic + I/O reads. It places NO orders. Hedge placement
is delegated to `options_broker.place_protective_put()` and to the existing
`_place_hedge()` path on the live bot.
"""

from __future__ import annotations

import csv
import logging
import os
from datetime import date, datetime, timedelta
from typing import Optional

logger = logging.getLogger(__name__)


def _today_et() -> date:
    """Today's date in US/Eastern (the schedule the guard runs on).

    Falls back to the host-local date if the timezone helper is unavailable.
    A naive ``date.today()`` can be off by a day near midnight on a non-ET host,
    which shifts catalyst day-counts and the threshold window.
    """
    try:
        from batture_time import now_et
        return now_et().date()
    except Exception:
        return date.today()


# ── Paths ─────────────────────────────────────────────────────────────────────
_HERE           = os.path.dirname(os.path.abspath(__file__))
EQUITY_LOG_PATH = os.path.join(_HERE, "data", "equity_log.csv")

# ── Policy constants ──────────────────────────────────────────────────────────
THRESHOLD_NEAR_CATALYST     = 0.10   # 10% of equity when a catalyst is near
THRESHOLD_DEFAULT           = 0.20   # 20% of equity otherwise
CATALYST_WINDOW_TRADING_DAYS = 5     # "within 5 trading days" per policy

# Fallback equity if equity_log.csv is missing or unreadable. Matches the
# ~$100K paper-account size referenced in CLAUDE.md. Kept local on purpose so
# this module does not require a new constant in config.py.
DEFAULT_EQUITY_FALLBACK = 100_000.0


# ─────────────────────────────────────────────────────────────────────────────
# FOMC calendar — hardcoded next ~6 months from 2026-05-29.
#
# Source: Federal Reserve published 2026 FOMC calendar (statement-day, i.e.
# day 2 of each two-day meeting). Update annually; static is intentional so
# the guard never depends on a live FRED/Fed feed at EOD.
# ─────────────────────────────────────────────────────────────────────────────
FOMC_DATES: list[date] = [
    date(2026, 6, 17),
    date(2026, 7, 29),
    date(2026, 9, 16),
    date(2026, 10, 28),
    date(2026, 12, 9),
    date(2027, 1, 27),   # roll-forward buffer so check still fires near year-end
]


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────
def _trading_days_between(start: date, end: date) -> int:
    """Count business days from start (exclusive) to end (inclusive).

    Returns 0 if end <= start. Mon-Fri only — does not honor exchange holidays,
    which is acceptable for a 5-day window guard (errs on the conservative
    side: a holiday inside the window only makes the window appear shorter).
    """
    if end <= start:
        return 0
    count = 0
    cur = start
    while cur < end:
        cur += timedelta(days=1)
        if cur.weekday() < 5:
            count += 1
    return count


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────
def get_account_equity() -> float:
    """Return the latest account equity in dollars.

    Reads the last row of ``data/equity_log.csv`` (written by
    ``performance_tracker.append_equity_snapshot``). On any failure — missing
    file, unparseable row, zero equity — falls back to ``DEFAULT_EQUITY_FALLBACK``
    and logs a warning. Never raises.
    """
    if not os.path.exists(EQUITY_LOG_PATH):
        logger.warning(
            f"concentration_guard: equity_log.csv not found at {EQUITY_LOG_PATH} — "
            f"falling back to ${DEFAULT_EQUITY_FALLBACK:,.0f}"
        )
        return DEFAULT_EQUITY_FALLBACK

    last_equity: Optional[float] = None
    try:
        with open(EQUITY_LOG_PATH, "r", newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                raw = (row.get("equity") or "").strip()
                if not raw:
                    continue
                try:
                    last_equity = float(raw)
                except ValueError:
                    continue
    except Exception as e:
        logger.warning(f"concentration_guard: equity_log read failed — {e}")
        return DEFAULT_EQUITY_FALLBACK

    if last_equity is None or last_equity <= 0:
        logger.warning(
            f"concentration_guard: no usable equity row — "
            f"falling back to ${DEFAULT_EQUITY_FALLBACK:,.0f}"
        )
        return DEFAULT_EQUITY_FALLBACK
    return last_equity


def get_upcoming_catalysts(symbol: str, days_out: int = CATALYST_WINDOW_TRADING_DAYS) -> list[dict]:
    """Return scheduled catalysts within ``days_out`` trading days of today.

    Each returned dict: {"type": str, "date": date, "days_away": int}

    Catalyst sources:
        * ``FOMC_DATES``     — module-level hardcoded list
        * ``yfinance``       — ticker.calendar (next earnings); failures swallowed

    days_out is in TRADING DAYS (Mon-Fri, no holidays). Calendar lookups use
    business-day math so a Friday today with a Wednesday earnings call shows
    days_away=3, not 5.
    """
    return _collect_catalysts(symbol, days_out)[0]


def _collect_catalysts(symbol: str, days_out: int) -> tuple[list[dict], bool]:
    """Implementation behind ``get_upcoming_catalysts``.

    Returns ``(catalysts, earnings_lookup_ok)``. ``earnings_lookup_ok`` is False
    when the yfinance earnings lookup raised/was unavailable — the caller can
    then fail SAFE (tight threshold) instead of fail-open, because "no catalyst
    found" and "couldn't check for a catalyst" are very different risk states.
    """
    today = _today_et()
    out: list[dict] = []
    earnings_ok = True

    # ── FOMC (hardcoded, always available) ──────────────────────────────────
    for d in FOMC_DATES:
        days = _trading_days_between(today, d)
        if 0 < days <= days_out or (d == today):
            out.append({
                "type": "FOMC",
                "date": d,
                "days_away": days if d != today else 0,
            })

    # ── Earnings via yfinance ───────────────────────────────────────────────
    # Lazy import — yfinance is already a project dependency but failure here
    # must never block the guard. A failure flips earnings_ok to False so the
    # caller can apply the conservative threshold.
    try:
        import yfinance as yf
        ticker = yf.Ticker(symbol)
        try:
            cal = ticker.calendar
        except Exception as e:
            logger.debug(f"concentration_guard: ticker.calendar failed for {symbol}: {e}")
            earnings_ok = False
            cal = None
        earnings_dates = _extract_earnings_dates(cal)
        for ed in earnings_dates:
            days = _trading_days_between(today, ed)
            if 0 < days <= days_out or (ed == today):
                out.append({
                    "type": "earnings",
                    "date": ed,
                    "days_away": days if ed != today else 0,
                })
    except ImportError:
        logger.debug("concentration_guard: yfinance unavailable — skipping earnings check")
        earnings_ok = False
    except Exception as e:
        logger.debug(f"concentration_guard: earnings lookup failed for {symbol}: {e}")
        earnings_ok = False

    return out, earnings_ok


def _extract_earnings_dates(cal) -> list[date]:
    """Pull earnings dates out of yfinance's ``ticker.calendar`` response.

    The return shape varies by yfinance version: dict in 0.2.x, DataFrame in
    older releases, or ``None`` for tickers without an upcoming announcement.
    We normalise to a list of ``date`` objects.
    """
    if cal is None:
        return []
    dates: list[date] = []

    # Dict form: {"Earnings Date": [date, ...], ...}
    if isinstance(cal, dict):
        raw = cal.get("Earnings Date") or cal.get("earningsDate")
        if raw is None:
            return []
        items = raw if isinstance(raw, (list, tuple)) else [raw]
        for item in items:
            d = _coerce_date(item)
            if d is not None:
                dates.append(d)
        return dates

    # DataFrame form: row "Earnings Date" with one or two columns of values
    try:
        if hasattr(cal, "loc") and "Earnings Date" in getattr(cal, "index", []):
            row = cal.loc["Earnings Date"]
            try:
                values = list(row)
            except TypeError:
                values = [row]
            for v in values:
                d = _coerce_date(v)
                if d is not None:
                    dates.append(d)
    except Exception:
        pass
    return dates


def _coerce_date(value) -> Optional[date]:
    """Best-effort coercion of yfinance's mixed date/datetime/timestamp types."""
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    # pandas.Timestamp duck-types datetime, but guard for stringly-typed values too
    try:
        return datetime.fromisoformat(str(value)[:10]).date()
    except Exception:
        return None


def check_concentration(symbol: str, notional: float, equity: float) -> dict:
    """Decide whether a position is concentrated and requires an options hedge.

    Args:
        symbol:   underlying ticker (used only for catalyst lookup)
        notional: absolute dollar exposure of the position (qty * price)
        equity:   account equity in dollars

    Returns:
        {
            "concentrated":      bool,
            "pct_of_account":    float,   # notional / equity
            "threshold_used":    float,   # 0.10 or 0.20
            "catalyst_nearby":   bool,
            "catalyst_detail":   str,     # e.g. "FOMC 2026-06-17 (12 days)" or ""
            "hedge_required":    bool,
            "reason":            str,     # one-line human-readable summary
        }
    """
    if equity <= 0:
        return {
            "concentrated":    False,
            "pct_of_account":  0.0,
            "threshold_used":  THRESHOLD_DEFAULT,
            "catalyst_nearby": False,
            "catalyst_detail": "",
            "hedge_required":  False,
            "data_gap":        False,
            "reason":          "equity_unknown — guard inactive",
        }

    pct = float(abs(notional)) / float(equity)

    catalysts, earnings_ok = _collect_catalysts(symbol, days_out=CATALYST_WINDOW_TRADING_DAYS)
    catalyst_nearby = bool(catalysts)
    # Fail SAFE on a data gap: if the earnings lookup failed and no other
    # catalyst is known, use the tighter threshold rather than fail-open to the
    # looser default — a possibly-pre-earnings concentrated position must not
    # pass the guard just because we couldn't check. (Only matters in the
    # 10%–20% band; below 10% / above 20% the outcome is unchanged.)
    data_gap = (not earnings_ok) and (not catalyst_nearby)
    if catalyst_nearby:
        threshold = THRESHOLD_NEAR_CATALYST
    elif data_gap:
        threshold = THRESHOLD_NEAR_CATALYST
    else:
        threshold = THRESHOLD_DEFAULT

    if catalysts:
        nearest = min(catalysts, key=lambda c: c["days_away"])
        catalyst_detail = (
            f"{nearest['type']} {nearest['date'].isoformat()} "
            f"({nearest['days_away']} trading days)"
        )
    elif data_gap:
        catalyst_detail = "earnings lookup unavailable — conservative threshold"
    else:
        catalyst_detail = ""

    concentrated = pct >= threshold
    hedge_required = concentrated

    if not concentrated:
        reason = (
            f"below threshold: {pct:.1%} of equity < {threshold:.0%} cap "
            f"({'catalyst window' if catalyst_nearby else 'standard window'})"
        )
    else:
        reason = (
            f"CONCENTRATED: {pct:.1%} of equity >= {threshold:.0%} cap"
            + (f" ({catalyst_detail})" if catalyst_nearby else "")
            + " — overnight options hedge required"
        )

    return {
        "concentrated":    concentrated,
        "pct_of_account":  pct,
        "threshold_used":  threshold,
        "catalyst_nearby": catalyst_nearby,
        "catalyst_detail": catalyst_detail,
        "hedge_required":  hedge_required,
        "data_gap":        data_gap,
        "reason":          reason,
    }


def intraday_concentration_check(
    positions: list[dict],
    equity: float,
    *,
    write_signals: bool = False,
) -> list[dict]:
    """Time-of-day-agnostic concentration check for ``position_monitor.py``.

    Identical filter logic to ``eod_concentration_check`` (>20% single
    position by default, >10% if FOMC / earnings within 5 trading days);
    the only difference is intent. ``position_monitor.py`` runs on
    Windows Task Scheduler at 08:30, 12:30, and 15:00 ET, so the EOD
    function's name was misleading — this alias makes the intraday hook
    explicit and lets the monitor call it without grepping for "EOD".

    ``write_signals=True`` writes a HEDGE entry to
    ``data/pending_exits.json`` for each actionable position so the
    autonomous executor can pick it up. The action is "HEDGE", reason
    encodes the concentration percentage and the threshold breached.
    Default is False so callers that only want the actionable list
    (tests, dry-runs) get no side effects.

    Threshold policy:
        * 20% of equity for a single position (no nearby catalyst)
        * 10% of equity if FOMC / earnings within 5 trading days
    """
    actionable = eod_concentration_check(positions, equity)
    if not actionable or not write_signals:
        return actionable

    # Late import — signal_exit lives in the live bot module and we want
    # this module importable without the heavy bot stack (e.g. CI). If the
    # import fails we still return the actionable list so the caller can
    # log the breach.
    try:
        from swing_trading_bot_v2 import signal_exit
    except Exception as e:
        logger.warning(
            f"intraday_concentration_check: signal_exit unavailable ({e}); "
            f"actionable hedges NOT queued — caller must surface manually."
        )
        return actionable

    for item in actionable:
        symbol = item.get("symbol", "")
        if not symbol:
            continue
        check = item.get("check") or {}
        pct = float(check.get("pct_of_account", 0.0))
        thr = float(check.get("threshold_used", 0.0))
        try:
            qty_int = int(item.get("qty", 0) or 0)
        except Exception:
            qty_int = 0
        reason = (
            f"NOTIONAL_{pct * 100:.1f}PCT_OVER_{thr * 100:.0f}PCT_CAP"
        )
        try:
            signal_exit(
                symbol=symbol,
                reason=reason,
                qty=qty_int,
                action="HEDGE",
            )
        except Exception as e:
            logger.error(
                f"intraday_concentration_check: signal_exit failed for "
                f"{symbol}: {e}"
            )
    return actionable


def eod_concentration_check(positions: list[dict], equity: float) -> list[dict]:
    """Filter open positions to those that REQUIRE action before market close.

    Args:
        positions: list of dicts with at least:
            symbol           : ticker
            notional         : float, absolute dollars
            side             : "long" | "short"
            has_options_hedge: bool (does an options leg exist for this name?)
        equity:    account equity in dollars

    Returns:
        list of position-action dicts for positions that are concentrated AND
        unhedged. Each entry adds:
            check            : the check_concentration() dict
            hedge_instrument : "put" (long) | "call" (short)
            action_required  : one of "hedge" | "reduce" | "close" choices
                               summarised for the operator
    """
    actionable: list[dict] = []
    for pos in positions:
        symbol            = pos.get("symbol", "")
        notional          = float(pos.get("notional", 0.0) or 0.0)
        side              = (pos.get("side", "long") or "long").lower()
        has_options_hedge = bool(pos.get("has_options_hedge", False))

        if not symbol or notional <= 0:
            continue

        check = check_concentration(symbol, notional, equity)
        if not check["concentrated"]:
            continue
        if has_options_hedge:
            logger.info(
                f"concentration_guard: {symbol} concentrated but hedge present — no action"
            )
            continue

        instrument = "put" if side == "long" else "call"
        actionable.append({
            **pos,
            "check":            check,
            "hedge_instrument": instrument,
            "action_required":  (
                f"place_protective_{instrument} | OR reduce notional below "
                f"{check['threshold_used']:.0%} | OR close position"
            ),
        })
        logger.warning(
            f"concentration_guard: {symbol} UNHEDGED + CONCENTRATED "
            f"({check['pct_of_account']:.1%} vs {check['threshold_used']:.0%} cap"
            + (f", {check['catalyst_detail']}" if check['catalyst_nearby'] else "")
            + ") — overnight hedge required"
        )

    return actionable
