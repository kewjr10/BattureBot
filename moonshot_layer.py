"""
moonshot_layer.py — MOONSHOT Options Execution Layer
=====================================================
Manages high-conviction long-call positions (score ≥ 8.5).
20% equity allocation, 25x synthetic leverage via 0.40-delta calls.
45-day max hold, 2x profit target, 50% stop, 21-DTE theta exit.

Paper mode only — BROKER_MODE must be "PAPER" or "BACKTEST".
"""

import json
import logging
import os
from datetime import datetime, date, timedelta
from math import floor
from typing import Optional

from options_broker import AlpacaOptionsBroker

logger = logging.getLogger(__name__)

MOON_MAX       = 1       # max concurrent moonshot positions
MOON_SCORE_MIN = 8.5     # minimum signal score to qualify
MOON_ALLOC     = 0.20    # 20% of equity per moonshot
MOON_STOP_PCT  = 0.50    # close when premium drops to 50% of entry
MOON_TARGET    = 2.00    # close when premium reaches 2x entry
MOON_DTE_EXIT  = 21      # close when DTE falls to 21 days (theta risk)
MOON_MAX_HOLD  = 45      # hard max hold in calendar days

# -----------------------------------------------------------------------------
# CRYPTO TRADING RULE (policy -- documented per coordinator direction 2026-06-15)
# -----------------------------------------------------------------------------
# DOCUMENTATION ONLY. This is NOT wired into check_entry/check_exits below, which
# trade long equity-option calls. A crypto execution path (short-equity / inverse
# ETF, intraday minutes-to-hours cadence, news-catalyst trigger) is a NEW order
# path and requires coordinator sign-off + build before any live use.
CRYPTO_TRADING_RULE = """
DEFAULT STANCE: crypto has no fundamental value (treat as a Ponzi). The ONLY
permitted crypto exposure is short-duration, purely-directional MOMENTUM around a
catalyst. Never a thesis long. Never hold crypto as a standing position.

SETUP: a crypto Hormuz-fee-settlement headline (Iran / Persian Gulf Strait
Authority / Trump / China / Tether) pumps a narrative and draws dumb-money inflow.

TRADE ("short HOLDS, not short directional" = short HOLDING PERIODS):
  - Ultra-short timeframe: minutes to hours. NEVER overnight.
  - Enter on the catalyst, ride the momentum, EXIT TO FIAT IMMEDIATELY.
  - The only objective is fiat conversion. Never hold crypto as a position.
  - Size PURELY on volatility + exit liquidity. NOT on thesis/conviction.
  - 24/7 crypto markets are a timing advantage for entering around news.

VEHICLES (to short the pump): inverse-BTC ETF BITI (buy-to-short: no borrow/locate,
  defined risk, no single-name squeeze) is cleanest; COIN (borrowable single-name
  fade); MSTR (max torque but max squeeze/borrow risk -- extreme discipline only).
  Alpaca CANNOT short BTC spot, so the tradeable short expressions are RTH-only --
  the 24/7 edge applies to entry timing, not the equity/ETF leg itself.

CATALYST TRIGGER (PRIMARY-SOURCE confirmed; a single unverified social post is NOT
  a trigger -- same discipline as geo_monitor.verify_geo_alert): (a) Iran/PGSA names
  crypto/stablecoin/USDT/BTC for fee settlement; (b) Trump/White House endorses it;
  (c) Iran/China announces crypto settlement for Gulf energy; (d) Tether/a major
  exchange announces a Gulf-energy settlement role.

TAIL SCENARIO THAT CHANGES THIS RULE: if oil CONSISTENTLY and RECURRINGLY settles
  Hormuz fees in crypto, that is the first commodity-backed non-state currency with
  genuine, high-volume, non-speculative demand (Hormuz ~= 20% of global oil supply).
  A permanent energy-trade bid would make it "a currency, not a Ponzi" -- and the
  tech-libertarian goal is precisely the destruction of sovereign monetary order
  (disaster for SWIFT, dollar hegemony, CB policy transmission). IF oil-crypto
  settlement becomes consistent and recurring, REVISIT this no-holds framework (a
  structural long may then be valid). UNTIL THEN: Ponzi; short-hold vol plays only.
"""

_POS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "moonshot_positions.json")


def _load_positions() -> list:
    try:
        os.makedirs(os.path.dirname(_POS_FILE), exist_ok=True)
        if os.path.exists(_POS_FILE):
            with open(_POS_FILE, "r") as fh:
                return json.load(fh)
    except Exception as e:
        logger.warning(f"moonshot_positions load error: {e}")
    return []


def _save_positions(positions: list) -> None:
    try:
        os.makedirs(os.path.dirname(_POS_FILE), exist_ok=True)
        with open(_POS_FILE, "w") as fh:
            json.dump(positions, fh, indent=2, default=str)
    except Exception as e:
        logger.error(f"moonshot_positions save error: {e}")


class MoonshotLayer:
    """
    Executes MOONSHOT long-call entries and exits.
    All orders paper-mode only. Fails gracefully if Alpaca options unavailable.
    """

    def __init__(self, broker: AlpacaOptionsBroker, equity_fn: callable):
        self.broker    = broker
        self.equity_fn = equity_fn
        self.positions: list = _load_positions()

    # ------------------------------------------------------------------
    # Entry
    # ------------------------------------------------------------------
    def check_entry(self, signal_block: dict, spy_bull: bool) -> Optional[dict]:
        """
        Gate-checks all conditions. Places one MOONSHOT call if all pass.
        Returns order dict or None.
        """
        if not spy_bull:
            logger.debug("MOONSHOT gate: SPY not bull — skipped.")
            return None

        if len(self.positions) >= MOON_MAX:
            logger.debug(f"MOONSHOT gate: already {len(self.positions)} position(s) — skipped.")
            return None

        # Find highest-scoring ticker in signal_block
        tickers = signal_block.get("tickers", {})
        if not tickers:
            return None

        best_symbol = None
        best_score  = 0.0
        for sym, data in tickers.items():
            score = data.get("score", 0.0) if isinstance(data, dict) else 0.0
            if score > best_score:
                best_score  = score
                best_symbol = sym

        if best_score < MOON_SCORE_MIN:
            logger.debug(f"MOONSHOT gate: best score {best_score:.1f} < {MOON_SCORE_MIN} — skipped.")
            return None

        # Earnings within 5 days?
        earnings_calendar = signal_block.get("earnings_calendar", {})
        if best_symbol in earnings_calendar:
            try:
                earn_date  = date.fromisoformat(str(earnings_calendar[best_symbol])[:10])
                days_away  = abs((earn_date - date.today()).days)
                if days_away <= 5:
                    logger.info(f"MOONSHOT gate: {best_symbol} earnings in {days_away}d — skipped.")
                    return None
            except Exception:
                pass

        # IV rank < 50%
        try:
            iv_rank = self.broker.get_iv_rank(best_symbol)
        except Exception as e:
            logger.warning(f"MOONSHOT IV rank error: {e}")
            iv_rank = 50.0

        if iv_rank >= 50.0:
            logger.info(f"MOONSHOT gate: {best_symbol} IV rank {iv_rank:.0f}% ≥ 50% — skipped (options expensive).")
            return None

        # Select contract
        contract = self.broker.select_contract(
            best_symbol,
            direction="call",
            target_delta=0.40,
            min_dte=30,
            max_dte=60,
            iv_rank=iv_rank,
        )
        if not contract:
            logger.warning(f"MOONSHOT: no suitable contract found for {best_symbol}.")
            return None

        # Get mid price from chain
        chain = self.broker.get_options_chain(best_symbol)
        mid_price = next(
            (c["mid"] for c in chain if c.get("contract") == contract),
            None,
        )
        if not mid_price or mid_price <= 0:
            logger.warning(f"MOONSHOT: could not get mid price for {contract}.")
            return None

        equity = self.equity_fn()
        qty    = max(1, floor((equity * MOON_ALLOC) / (mid_price * 100)))

        # Infer expiry from contract symbol or chain
        expiry = next(
            (c["expiry"] for c in chain if c.get("contract") == contract),
            None,
        )

        order = self.broker.place_options_order(contract, qty, side="buy")
        if order is None or order.get("id") in ("FAILED", "SIMULATED"):
            if order is not None:
                logger.error(
                    f"MOONSHOT: order not placed for {contract} — id={order.get('id')}, "
                    f"status={order.get('status')}. No position recorded."
                )
            return None

        position = {
            "symbol":          best_symbol,
            "contract":        contract,
            "qty":             qty,
            "entry_premium":   mid_price,
            "entry_date":      date.today().isoformat(),
            "expiry":          expiry or "",
            "score":           best_score,
            "iv_rank":         iv_rank,
        }
        self.positions.append(position)
        _save_positions(self.positions)

        logger.info(
            f"MOONSHOT ENTRY: {best_symbol} {contract} x{qty} | "
            f"premium={mid_price:.2f} | score={best_score:.1f} | IV rank={iv_rank:.0f}% | "
            f"order_id={order.get('id')}"
        )
        return order

    # ------------------------------------------------------------------
    # Exits
    # ------------------------------------------------------------------
    def check_exits(self, market_data: dict) -> list:
        """
        Check all open moonshot positions for exit conditions.
        Returns list of closed position dicts with pnl.
        market_data: dict keyed by OCC contract symbol -> {"mid": float}
        """
        closed = []
        remaining = []

        for pos in self.positions:
            contract       = pos.get("contract", "")
            entry_premium  = pos.get("entry_premium", 0.0)
            entry_date_str = pos.get("entry_date", date.today().isoformat())
            expiry_str     = pos.get("expiry", "")
            qty            = pos.get("qty", 1)

            try:
                entry_date = date.fromisoformat(entry_date_str[:10])
            except Exception:
                entry_date = date.today()

            days_held = (date.today() - entry_date).days

            # Days to expiry
            try:
                expiry_date  = date.fromisoformat(expiry_str[:10])
                days_to_exp  = (expiry_date - date.today()).days
            except Exception:
                days_to_exp  = 999

            # Get current mid price (guard against a non-dict market_data entry)
            _md_entry = market_data.get(contract)
            current_premium = _md_entry.get("mid") if isinstance(_md_entry, dict) else None
            if current_premium is None:
                # Try fetching from chain via symbol
                try:
                    symbol = pos.get("symbol", "")
                    chain  = self.broker.get_options_chain(symbol)
                    current_premium = next(
                        (c["mid"] for c in chain if c.get("contract") == contract),
                        entry_premium,
                    )
                except Exception:
                    current_premium = entry_premium

            # Determine exit reason
            exit_reason = None
            if current_premium <= entry_premium * MOON_STOP_PCT:
                exit_reason = "stop_50pct"
            elif current_premium >= entry_premium * MOON_TARGET:
                exit_reason = "target_2x"
            elif days_to_exp <= MOON_DTE_EXIT:
                exit_reason = "dte_21"
            elif days_held >= MOON_MAX_HOLD:
                exit_reason = "max_hold_45d"

            if exit_reason:
                order = self.broker.place_options_order(contract, qty, side="sell")
                pnl   = (current_premium - entry_premium) * qty * 100
                closed_pos = {**pos, "exit_premium": current_premium, "exit_reason": exit_reason,
                              "days_held": days_held, "pnl": round(pnl, 2)}
                closed.append(closed_pos)
                logger.info(
                    f"MOONSHOT EXIT: {pos.get('symbol')} {contract} | "
                    f"reason={exit_reason} | pnl=${pnl:+.2f} | days={days_held}"
                )
            else:
                remaining.append(pos)

        if len(remaining) != len(self.positions):
            self.positions = remaining
            _save_positions(self.positions)

        return closed
