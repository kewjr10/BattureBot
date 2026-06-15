"""
futures_layer.py — Micro-Futures Exposure via Leveraged ETF Proxies
====================================================================
# UPGRADE PATH: When BROKER_MODE == "LIVE" and Schwab futures API is confirmed,
# replace ETF orders with /MES and /MNQ contract orders via thinkorswim API.
# Account must have futures trading enabled (separate application from Schwab).
# ETF proxy layer stays active in PAPER mode indefinitely.

Futures ETF map:
  spy_bull  → SSO   (2× S&P 500)    spy_bear  → SPXS  (3× inverse S&P)
  qqq_bull  → TQQQ  (3× QQQ)        qqq_bear  → SQQQ  (3× inverse QQQ)
  gold_bull → GLD                   oil_bull  → USO
  bond_bull → TLT

Constraints:
  - Leveraged ETF max hold = 10 days (decay risk)
  - No inverse ETF positions when macro_risk < 40 (don't fight bull trend)
  - 5% equity per position, max 2 concurrent (10% total)
  - Confidence threshold = 0.65
"""

import json
import logging
import os
from datetime import date
from math import floor
from typing import Optional

logger = logging.getLogger(__name__)

FUTURES_ETF_MAP = {
    "spy_bull":  "SSO",
    "spy_bear":  "SPXS",
    "qqq_bull":  "TQQQ",
    "qqq_bear":  "SQQQ",
    "gold_bull": "GLD",
    "oil_bull":  "USO",
    "bond_bull": "TLT",
}

FUTURES_ALLOC     = 0.05    # 5% per position
FUTURES_MAX       = 2       # max 2 concurrent
FUTURES_CONF_MIN  = 0.65    # minimum confidence to enter
FUTURES_STOP_PCT  = 0.04    # -4% stop
FUTURES_TARGET_PCT = 0.08   # +8% target
FUTURES_MAX_HOLD  = 10      # max days (leveraged ETF decay)
MACRO_RISK_INVERSE_BLOCK = 40.0  # no inverse ETF below this macro risk

# N-034: hard backstop against entering leveraged LONGS into an elevated-macro-risk
# regime. The primary cure is the blind-spot floor in macro_sentinel (which keeps
# macro_risk from falsely reading 0); this is defense-in-depth at the single entry
# chokepoint. Safe-haven proxies (GLD/TLT) are intentionally NOT listed — you WANT
# those when macro risk is high.
MACRO_RISK_LEVERAGED_LONG_BLOCK = 40.0
LEVERAGED_LONG_ETFS = {
    "SSO", "TQQQ", "UPRO", "QLD", "SPUU", "SPXL", "TNA", "UDOW", "SOXL",
}

_POS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "futures_positions.json")


def _load_positions() -> list:
    try:
        os.makedirs(os.path.dirname(_POS_FILE), exist_ok=True)
        if os.path.exists(_POS_FILE):
            with open(_POS_FILE, "r") as fh:
                return json.load(fh)
    except Exception as e:
        logger.warning(f"futures_positions load error: {e}")
    return []


def _save_positions(positions: list) -> None:
    try:
        os.makedirs(os.path.dirname(_POS_FILE), exist_ok=True)
        with open(_POS_FILE, "w") as fh:
            json.dump(positions, fh, indent=2, default=str)
    except Exception as e:
        logger.error(f"futures_positions save error: {e}")


def _get_price(etf: str) -> Optional[float]:
    try:
        import yfinance as yf
        hist = yf.download(etf, period="1d", interval="1d", progress=False)
        if hist.empty:
            return None
        if hasattr(hist.columns, 'levels'):
            hist.columns = [c[0].lower() for c in hist.columns]
        else:
            hist.columns = [c.lower() for c in hist.columns]
        return float(hist["close"].iloc[-1])
    except Exception as e:
        logger.warning(f"futures price fetch error ({etf}): {e}")
        return None


class FuturesLayer:
    """
    Leveraged ETF proxy layer for futures-equivalent directional exposure.
    Real micro-futures (/MES, /MNQ) deferred until Schwab futures account confirmed.
    """

    def __init__(self, broker, equity_fn: callable):
        self.broker    = broker
        self.equity_fn = equity_fn
        self.positions: list = _load_positions()

    # ------------------------------------------------------------------
    # Signal Generation
    # ------------------------------------------------------------------
    def get_futures_signals(self, macro_data: dict, spy_trend: str) -> list:
        """
        Generate futures-proxy signals from macro data and SPY trend.
        Returns list of {etf, signal_key, direction, confidence, rationale}.
        """
        signals = []
        macro_risk = float(macro_data.get("risk_score", 50.0))
        vix = float(macro_data.get("vix", 20.0))

        # Bullish regime signals
        if macro_risk < 30 and spy_trend == "bull":
            signals.append({
                "etf": "SSO", "signal_key": "spy_bull",
                "direction": "buy", "confidence": 0.70,
                "rationale": f"Low macro risk ({macro_risk:.0f}) + SPY bull → S&P exposure",
            })
            if macro_risk < 20:
                signals.append({
                    "etf": "TQQQ", "signal_key": "qqq_bull",
                    "direction": "buy", "confidence": 0.68,
                    "rationale": f"Very low macro risk ({macro_risk:.0f}) → QQQ leverage",
                })

        # Defensive/hedge signals (inverse ETFs — only when macro_risk >= threshold)
        if macro_risk > 60:
            if macro_risk >= MACRO_RISK_INVERSE_BLOCK:
                signals.append({
                    "etf": "SPXS", "signal_key": "spy_bear",
                    "direction": "buy", "confidence": min(0.65 + (macro_risk - 60) / 100, 0.85),
                    "rationale": f"High macro risk ({macro_risk:.0f}) → S&P hedge",
                })

        # Gold on geopolitical shocks
        geo_events = macro_data.get("geopolitical_events", [])
        if geo_events and len(geo_events) >= 2:
            signals.append({
                "etf": "GLD", "signal_key": "gold_bull",
                "direction": "buy", "confidence": 0.67,
                "rationale": f"Geopolitical shock ({len(geo_events)} events) → gold safe-haven",
            })

        # Bonds: flight-to-safety when VIX elevated and macro_risk high
        if vix > 25 and macro_risk > 50:
            signals.append({
                "etf": "TLT", "signal_key": "bond_bull",
                "direction": "buy", "confidence": 0.66,
                "rationale": f"VIX={vix:.0f} + macro_risk={macro_risk:.0f} → bond safe-haven",
            })

        # Oil: low VIX + growth signal
        if vix < 15 and macro_risk < 30 and spy_trend == "bull":
            signals.append({
                "etf": "USO", "signal_key": "oil_bull",
                "direction": "buy", "confidence": 0.65,
                "rationale": f"Low VIX ({vix:.0f}) + risk-on → oil exposure",
            })

        # Deduplicate by ETF
        by_etf: dict = {}
        for sig in signals:
            etf = sig["etf"]
            if etf not in by_etf or sig["confidence"] > by_etf[etf]["confidence"]:
                by_etf[etf] = sig

        return sorted(by_etf.values(), key=lambda s: s["confidence"], reverse=True)

    # ------------------------------------------------------------------
    # Entries
    # ------------------------------------------------------------------
    def check_entries(self, macro_data: dict, spy_trend: str) -> list:
        """
        Place up to FUTURES_MAX leveraged ETF orders for qualifying signals.
        Returns list of opened positions.
        """
        opened = []
        active_etfs = {p.get("etf") for p in self.positions}
        slots  = FUTURES_MAX - len(self.positions)
        if slots <= 0:
            return []

        macro_risk = float(macro_data.get("risk_score", 50.0))
        signals    = self.get_futures_signals(macro_data, spy_trend)
        equity     = self.equity_fn()

        for sig in signals:
            if slots <= 0:
                break
            if sig["confidence"] < FUTURES_CONF_MIN:
                continue
            etf = sig["etf"]
            if etf in active_etfs:
                continue

            # Block inverse ETFs in low-risk environments
            is_inverse = "bear" in sig["signal_key"]
            if is_inverse and macro_risk < MACRO_RISK_INVERSE_BLOCK:
                logger.debug(
                    f"FUTURES: blocking inverse {etf} — macro_risk {macro_risk:.0f} < "
                    f"{MACRO_RISK_INVERSE_BLOCK}"
                )
                continue

            # N-034: block leveraged LONG entries when macro risk is elevated.
            # A false-zero macro_risk previously let SSO/TQQQ enter during an active
            # geo shock ("Low macro risk (0)"); this is the hard backstop.
            if etf in LEVERAGED_LONG_ETFS and macro_risk > MACRO_RISK_LEVERAGED_LONG_BLOCK:
                logger.info(
                    f"[FUTURES] macro_risk={macro_risk:.0f} > "
                    f"{MACRO_RISK_LEVERAGED_LONG_BLOCK:.0f} — blocking leveraged "
                    f"long entry {etf}"
                )
                continue

            price = _get_price(etf)
            if not price or price <= 0:
                continue

            qty = max(1, floor(equity * FUTURES_ALLOC / price))

            try:
                result = self.broker.place_order(etf, qty, "buy") \
                    if hasattr(self.broker, "place_order") \
                    else {"status": "simulated", "id": "SIMULATED"}
            except Exception as e:
                logger.error(f"FuturesLayer order error ({etf}): {e}")
                result = {"status": "error", "id": "ERROR"}

            # Validate broker acceptance before recording the position. The order
            # result was previously discarded, so a rejected/errored order was
            # still tracked as an open position and logged as a successful
            # "FUTURES ENTRY" (phantom position). Skip recording on any
            # non-accepted status.
            _status = str(result.get("status", "")).lower()
            if _status in ("error", "rejected", "canceled", "cancelled", "expired"):
                logger.warning(
                    f"FUTURES ENTRY ABORTED: {etf} x{qty} order not accepted "
                    f"(status={_status or 'unknown'}) — position not recorded"
                )
                continue

            position = {
                "etf":         etf,
                "signal_key":  sig["signal_key"],
                "qty":         qty,
                "entry_price": price,
                "entry_date":  date.today().isoformat(),
                "confidence":  sig["confidence"],
                "rationale":   sig["rationale"],
            }
            self.positions.append(position)
            active_etfs.add(etf)
            opened.append(position)
            slots -= 1

            logger.info(
                f"FUTURES ENTRY: {etf} x{qty} | price={price:.2f} | "
                f"conf={sig['confidence']:.2f} | {sig['rationale']}"
            )

        if opened:
            _save_positions(self.positions)
        return opened

    # ------------------------------------------------------------------
    # Exits
    # ------------------------------------------------------------------
    def check_exits(self, market_data: dict = None) -> list:
        """
        Check futures ETF positions for stop/target/max-hold exits.
        Leveraged ETFs have max hold of 10 days (decay risk).
        market_data: optional dict keyed by ETF -> {"price": float}.
        Returns list of closed positions.
        """
        closed = []
        remaining = []

        for pos in self.positions:
            etf          = pos.get("etf", "")
            entry_price  = pos.get("entry_price", 0.0)
            qty          = pos.get("qty", 1)
            entry_date_str = pos.get("entry_date", date.today().isoformat())

            try:
                entry_date = date.fromisoformat(entry_date_str[:10])
            except Exception:
                entry_date = date.today()

            days_held = (date.today() - entry_date).days

            # Current price
            if market_data and etf in market_data:
                current = market_data[etf].get("price", None)
            else:
                current = _get_price(etf)

            if not current or entry_price <= 0:
                remaining.append(pos)
                continue

            pct_chg = (current - entry_price) / entry_price

            exit_reason = None
            if days_held >= FUTURES_MAX_HOLD:
                exit_reason = f"max_hold_{FUTURES_MAX_HOLD}d"
            elif pct_chg <= -FUTURES_STOP_PCT:
                exit_reason = f"stop_{FUTURES_STOP_PCT*100:.0f}pct"
            elif pct_chg >= FUTURES_TARGET_PCT:
                exit_reason = f"target_{FUTURES_TARGET_PCT*100:.0f}pct"

            if exit_reason:
                try:
                    self.broker.place_order(etf, qty, "sell") \
                        if hasattr(self.broker, "place_order") else None
                except Exception as e:
                    logger.error(f"FuturesLayer exit error ({etf}): {e}")
                pnl = (current - entry_price) * qty
                result = {**pos, "exit_price": current, "exit_reason": exit_reason,
                          "pnl": round(pnl, 2), "days_held": days_held}
                closed.append(result)
                logger.info(
                    f"FUTURES EXIT: {etf} | reason={exit_reason} | "
                    f"entry={entry_price:.2f} exit={current:.2f} pnl=${pnl:+.2f} days={days_held}"
                )
            else:
                remaining.append(pos)

        if closed:
            self.positions = remaining
            _save_positions(self.positions)

        return closed
