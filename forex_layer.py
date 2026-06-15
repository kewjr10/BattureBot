"""
forex_layer.py — FOREX Exposure via ETF Proxies
================================================
Trades liquid FX ETFs to express currency directional views.
Alpaca paper does not support true FX pairs.
When Schwab live mode is added, upgrade to real FX pairs.

ETF map:
  usd_bull → UUP   usd_bear → UDN
  eur_bull → FXE   gbp_bull → FXB   jpy_bull → FXY

Allocation: 5% equity per position, max 3 concurrent (15% total).
"""

import json
import logging
import os
from datetime import date
from math import floor
from typing import Optional

logger = logging.getLogger(__name__)

FOREX_ETF_MAP = {
    "usd_bull": "UUP",
    "usd_bear": "UDN",
    "eur_bull": "FXE",
    "gbp_bull": "FXB",
    "jpy_bull": "FXY",
}

FOREX_ALLOC      = 0.05   # 5% per position
FOREX_MAX        = 3      # max 3 concurrent FX positions
FOREX_CONF_MIN   = 0.60   # minimum confidence to enter
FOREX_STOP_PCT   = 0.03   # -3% stop
FOREX_TARGET_PCT = 0.05   # +5% target

_POS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "forex_positions.json")


def _load_positions() -> list:
    try:
        os.makedirs(os.path.dirname(_POS_FILE), exist_ok=True)
        if os.path.exists(_POS_FILE):
            with open(_POS_FILE, "r") as fh:
                return json.load(fh)
    except Exception as e:
        logger.warning(f"forex_positions load error: {e}")
    return []


def _save_positions(positions: list) -> None:
    try:
        os.makedirs(os.path.dirname(_POS_FILE), exist_ok=True)
        with open(_POS_FILE, "w") as fh:
            json.dump(positions, fh, indent=2, default=str)
    except Exception as e:
        logger.error(f"forex_positions save error: {e}")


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
        logger.warning(f"forex price fetch error ({etf}): {e}")
        return None


class ForexLayer:
    """
    ETF-based currency exposure layer.
    broker: existing AlpacaBroker (equity orders for ETF positions).
    """

    def __init__(self, broker, equity_fn: callable):
        self.broker    = broker
        self.equity_fn = equity_fn
        self.positions: list = _load_positions()

    # ------------------------------------------------------------------
    # Signal Generation
    # ------------------------------------------------------------------
    def get_forex_signals(self, macro_data: dict) -> list:
        """
        Parse macro_sentinel output for FX directional signals.
        Returns list of {etf, direction, signal_key, confidence, rationale}.
        """
        signals = []

        try:
            # DXY trend: macro_sentinel may carry dxy_trend key
            dxy_trend = str(macro_data.get("dxy_trend") or "").lower()
            if "bull" in dxy_trend or "strengthen" in dxy_trend:
                signals.append({
                    "etf": "UUP", "signal_key": "usd_bull",
                    "direction": "buy", "confidence": 0.65,
                    "rationale": f"DXY trend: {dxy_trend}",
                })
            elif "bear" in dxy_trend or "weaken" in dxy_trend:
                signals.append({
                    "etf": "UDN", "signal_key": "usd_bear",
                    "direction": "buy", "confidence": 0.65,
                    "rationale": f"DXY trend: {dxy_trend}",
                })

            # Rate differential signals
            rate_diff = macro_data.get("rate_differential", {})
            if rate_diff.get("fed_hawkish") and rate_diff.get("ecb_dovish"):
                signals.append({
                    "etf": "UUP", "signal_key": "usd_bull",
                    "direction": "buy", "confidence": 0.70,
                    "rationale": "Fed hawkish vs ECB dovish → USD strength",
                })
            if rate_diff.get("ecb_hawkish") and not rate_diff.get("fed_hawkish"):
                signals.append({
                    "etf": "FXE", "signal_key": "eur_bull",
                    "direction": "buy", "confidence": 0.65,
                    "rationale": "ECB hawkish → EUR strength",
                })

            # Geopolitical safe-haven: JPY
            geo_events = macro_data.get("geopolitical_events", [])
            if geo_events and len(geo_events) >= 2:
                signals.append({
                    "etf": "FXY", "signal_key": "jpy_bull",
                    "direction": "buy", "confidence": 0.62,
                    "rationale": f"Geopolitical safe-haven demand ({len(geo_events)} events)",
                })

            # GBP: BoJ divergence or BoE hawkishness
            boe_hawkish = macro_data.get("boe_hawkish", False)
            if boe_hawkish:
                signals.append({
                    "etf": "FXB", "signal_key": "gbp_bull",
                    "direction": "buy", "confidence": 0.62,
                    "rationale": "BoE hawkish stance → GBP strength",
                })

        except Exception as e:
            logger.warning(f"ForexLayer signal generation error: {e}")

        # Deduplicate by ETF — keep highest confidence
        by_etf: dict = {}
        for sig in signals:
            etf = sig["etf"]
            if etf not in by_etf or sig["confidence"] > by_etf[etf]["confidence"]:
                by_etf[etf] = sig

        ranked = sorted(by_etf.values(), key=lambda s: s["confidence"], reverse=True)
        return ranked

    # ------------------------------------------------------------------
    # Entries
    # ------------------------------------------------------------------
    def check_entries(self, macro_data: dict) -> list:
        """
        For top FX signal above confidence threshold, place ETF order.
        Returns list of opened position dicts.
        """
        opened = []
        active_etfs = {p.get("etf") for p in self.positions}
        slots = FOREX_MAX - len(self.positions)
        if slots <= 0:
            return []

        signals = self.get_forex_signals(macro_data)
        equity  = self.equity_fn()

        for sig in signals:
            if slots <= 0:
                break
            if sig["confidence"] < FOREX_CONF_MIN:
                continue
            etf = sig["etf"]
            if etf in active_etfs:
                continue

            price = _get_price(etf)
            if not price or price <= 0:
                continue

            qty = max(1, floor(equity * FOREX_ALLOC / price))

            try:
                result = self.broker.place_bracket_order_simple(etf, qty, "buy") \
                    if hasattr(self.broker, "place_bracket_order_simple") \
                    else self.broker.place_order(etf, qty, "buy") \
                    if hasattr(self.broker, "place_order") \
                    else {"status": "simulated", "id": "SIMULATED"}
            except Exception as e:
                logger.error(f"ForexLayer order error ({etf}): {e}")
                result = {"status": "error", "id": "ERROR"}

            # Validate broker acceptance before recording the position. The order
            # result was previously discarded, so a rejected/errored order was
            # still tracked as an open position and logged as a successful
            # "FOREX ENTRY" (phantom position). Skip recording on any non-accepted
            # status.
            _status = str(result.get("status", "")).lower()
            if _status in ("error", "rejected", "canceled", "cancelled", "expired"):
                logger.warning(
                    f"FOREX ENTRY ABORTED: {etf} x{qty} order not accepted "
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
                "direction":   sig["direction"],
            }
            self.positions.append(position)
            active_etfs.add(etf)
            opened.append(position)
            slots -= 1

            logger.info(
                f"FOREX ENTRY: {etf} x{qty} | price={price:.2f} | "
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
        Check forex ETF positions for stop/target/signal-reversal exits.
        market_data: optional dict keyed by ETF symbol -> {"price": float}.
        Returns list of closed position dicts.
        """
        closed = []
        remaining = []

        for pos in self.positions:
            etf          = pos.get("etf", "")
            entry_price  = pos.get("entry_price", 0.0)
            qty          = pos.get("qty", 1)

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
            if pct_chg <= -FOREX_STOP_PCT:
                exit_reason = f"stop_{FOREX_STOP_PCT*100:.0f}pct"
            elif pct_chg >= FOREX_TARGET_PCT:
                exit_reason = f"target_{FOREX_TARGET_PCT*100:.0f}pct"

            if exit_reason:
                try:
                    self.broker.place_order(etf, qty, "sell") \
                        if hasattr(self.broker, "place_order") else None
                except Exception as e:
                    logger.error(f"ForexLayer exit order error ({etf}): {e}")
                pnl = (current - entry_price) * qty
                result = {**pos, "exit_price": current, "exit_reason": exit_reason,
                          "pnl": round(pnl, 2)}
                closed.append(result)
                logger.info(
                    f"FOREX EXIT: {etf} | reason={exit_reason} | "
                    f"entry={entry_price:.2f} exit={current:.2f} pnl=${pnl:+.2f}"
                )
            else:
                remaining.append(pos)

        if closed:
            self.positions = remaining
            _save_positions(self.positions)

        return closed
