"""
wheel_layer.py — Wheel Options Income Layer
============================================
Sell Cash-Secured Puts → if assigned, sell Covered Calls.
Targets 1-3% monthly premium on committed capital.

Cycle:
  CSP (delta 0.25, 30-45 DTE)
    → 50% profit close OR roll at 21 DTE
    → Assignment → CC leg (delta 0.25, 30-45 DTE)
      → 50% profit close OR roll at 21 DTE
      → Called away → look for new CSP

Paper mode only.
"""

import json
import logging
import os
from datetime import date
from math import floor
from typing import Optional

from options_broker import AlpacaOptionsBroker

logger = logging.getLogger(__name__)

WHEEL_MAX    = 3      # max concurrent wheel cycles
WHEEL_ALLOC  = 0.10  # 10% equity per wheel slot (30% total max)
WHEEL_SCORE_MIN  = 6.0
WHEEL_SUPPORT_PCT = 0.03   # stock must be within 3% of 20-day support
WHEEL_IV_MIN      = 30.0   # minimum IV rank to justify selling premium
WHEEL_PROFIT_CLOSE = 0.50  # buy-to-close when premium at 50% of credit
WHEEL_ROLL_DTE    = 21     # roll when DTE reaches this
WHEEL_TARGET_DELTA = 0.25  # target option delta for CSP/CC contract selection

# ── Guard parameters (added 2026-06-01) ──────────────────────────────────────
WHEEL_MIN_CASH_PCT   = 0.60   # activation gate: idle cash must exceed 60% of equity
WHEEL_CSP_MIN_APR    = 0.12   # yield floor: min annualized premium for cash-secured puts
WHEEL_CC_MIN_APR     = 0.10   # yield floor: min annualized premium for covered calls
WHEEL_SPREAD_HAIRCUT = 0.10   # net credit haircut vs mid when bid/ask unavailable (≈ spread cost)
WHEEL_TREND_ADX      = 25.0   # trend filter: ADX above this + downtrend = falling knife
WHEEL_TREND_LOOKBACK = 5      # trend filter: bars back for the downtrend check

_POS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "wheel_positions.json")


def _load_positions() -> list:
    try:
        os.makedirs(os.path.dirname(_POS_FILE), exist_ok=True)
        if os.path.exists(_POS_FILE):
            with open(_POS_FILE, "r") as fh:
                return json.load(fh)
    except Exception as e:
        logger.warning(f"wheel_positions load error: {e}")
    return []


def _save_positions(positions: list) -> None:
    try:
        os.makedirs(os.path.dirname(_POS_FILE), exist_ok=True)
        with open(_POS_FILE, "w") as fh:
            json.dump(positions, fh, indent=2, default=str)
    except Exception as e:
        logger.error(f"wheel_positions save error: {e}")


def _near_support(symbol: str, threshold_pct: float = WHEEL_SUPPORT_PCT) -> bool:
    """
    Returns True if current price is within threshold_pct of 20-day low (support proxy).
    Uses yfinance. Falls back to True on error (conservative: allow entry attempt).
    """
    try:
        import yfinance as yf
        hist = yf.download(symbol, period="1mo", interval="1d", progress=False)
        if hist.empty:
            return True
        if hasattr(hist.columns, 'levels'):
            hist.columns = [c[0].lower() for c in hist.columns]
        else:
            hist.columns = [c.lower() for c in hist.columns]
        support = float(hist["low"].tail(20).min())
        close   = float(hist["close"].iloc[-1])
        pct_away = (close - support) / close
        return pct_away <= threshold_pct
    except Exception as e:
        logger.warning(f"near_support check error ({symbol}): {e}")
        return True


class WheelLayer:
    """
    Manages CSP and CC legs of the wheel strategy.
    equity_broker is the existing broker instance for detecting equity assignments.
    """

    def __init__(self, broker: AlpacaOptionsBroker, equity_broker, equity_fn: callable):
        self.broker        = broker
        self.equity_broker = equity_broker
        self.equity_fn     = equity_fn
        self.positions: list = _load_positions()

    # ------------------------------------------------------------------
    # Guard helpers (added 2026-06-01)
    # ------------------------------------------------------------------
    def _fetch_daily(self, symbol: str):
        """Daily OHLC bars via the equity broker's market-data path. None on failure."""
        try:
            if hasattr(self.equity_broker, "get_market_data"):
                df = self.equity_broker.get_market_data(symbol)
                if df is not None and not df.empty and "close" in df.columns:
                    return df
        except Exception as e:
            logger.debug(f"WHEEL: market data fetch failed for {symbol}: {e}")
        return None

    def _open_equity_positions(self) -> int:
        """Count open stock positions in the equity account (excludes options).

        Defensive across broker shapes (alpaca-py objects vs Schwab dicts).
        Returns -1 if it cannot be determined — the caller treats -1 as 'not flat'.
        """
        try:
            if hasattr(self.equity_broker, "get_all_positions"):
                positions = self.equity_broker.get_all_positions() or []
                return sum(1 for p in positions
                           if len(getattr(p, "symbol", "") or "") <= 10)
            if hasattr(self.equity_broker, "get_positions"):
                positions = self.equity_broker.get_positions() or []
                n = 0
                for p in positions:
                    if isinstance(p, dict):
                        sym = p.get("symbol") or (p.get("instrument") or {}).get("symbol", "")
                    else:
                        sym = getattr(p, "symbol", "")
                    if sym and len(sym) <= 10:
                        n += 1
                return n
        except Exception as e:
            logger.warning(f"WHEEL: equity position count failed: {e}")
            return -1
        return 0

    def _idle_cash(self):
        """Best-effort idle cash. Tries get_account() cash/buying_power, then
        get_account_balance(). Returns None when undeterminable."""
        try:
            if hasattr(self.equity_broker, "get_account"):
                acct = self.equity_broker.get_account()
                if isinstance(acct, dict):
                    for k in ("cash", "buying_power"):
                        if acct.get(k) is not None:
                            return float(acct[k])
                else:
                    for k in ("cash", "buying_power"):
                        v = getattr(acct, k, None)
                        if v is not None:
                            return float(v)
        except Exception as e:
            logger.debug(f"WHEEL: get_account cash read failed: {e}")
        try:
            if hasattr(self.equity_broker, "get_account_balance"):
                return float(self.equity_broker.get_account_balance())
        except Exception as e:
            logger.debug(f"WHEEL: get_account_balance failed: {e}")
        return None

    def _spy_confirmed_bear(self) -> bool:
        """True only when SPY is in a *confirmed* downtrend (close<EMA200 and EMA20<EMA50).

        Mirrors the bot's _spy_is_bull regime inputs (SPY daily + EMAs); a
        neutral/sideways tape is NOT bear. Conservative: returns False when data
        is insufficient, so a data gap never silently blocks the wheel.
        """
        df = self._fetch_daily("SPY")
        if df is None or len(df) < 200:
            return False
        try:
            close = df["close"]
            e20  = close.ewm(span=20,  adjust=False).mean().iloc[-1]
            e50  = close.ewm(span=50,  adjust=False).mean().iloc[-1]
            e200 = close.ewm(span=200, adjust=False).mean().iloc[-1]
            spy_c = float(close.iloc[-1])
            bear = (spy_c < e200) and (e20 < e50)
            logger.debug(
                f"WHEEL regime: SPY close={spy_c:.2f} EMA50={e50:.2f} "
                f"EMA200={e200:.2f} → {'BEAR' if bear else 'not-bear'}"
            )
            return bool(bear)
        except Exception as e:
            logger.debug(f"WHEEL: SPY bear check failed: {e}")
            return False

    def _activation_gate_ok(self) -> bool:
        """All three must hold to deploy new wheel capital this cycle:
        (1) swing equity book flat, (2) idle cash > 60% of equity,
        (3) SPY not in a confirmed bear regime."""
        n_equity = self._open_equity_positions()
        if n_equity != 0:
            logger.info(f"WHEEL gate: skip — equity book not flat (open equity positions={n_equity}).")
            return False

        try:
            equity = float(self.equity_fn() or 0.0)
        except Exception:
            equity = 0.0
        cash = self._idle_cash()
        if equity <= 0 or cash is None or cash <= equity * WHEEL_MIN_CASH_PCT:
            logger.info(
                f"WHEEL gate: skip — idle cash {cash} not > {WHEEL_MIN_CASH_PCT:.0%} of equity {equity}."
            )
            return False

        if self._spy_confirmed_bear():
            logger.info("WHEEL gate: skip — SPY in confirmed bear regime.")
            return False
        return True

    def _adx_last(self, df):
        """Latest ADX, reusing the bot's TechnicalAnalysis.adx. None on failure."""
        try:
            from swing_trading_bot_v2 import TechnicalAnalysis
            return float(TechnicalAnalysis.adx(df).iloc[-1])
        except Exception as e:
            logger.debug(f"WHEEL: ADX compute failed: {e}")
            return None

    def _trend_filter_ok(self, symbol: str) -> bool:
        """Falling-knife guard. Skip (False) when price < EMA50, OR when
        ADX > 25 and price is in a 5-bar downtrend (close < close 5 bars ago).
        Conservative: allow (True) when data is insufficient — matches _near_support."""
        df = self._fetch_daily(symbol)
        if df is None or len(df) < 50:
            return True
        try:
            close = df["close"]
            price = float(close.iloc[-1])
            ema50 = float(close.ewm(span=50, adjust=False).mean().iloc[-1])
            if price < ema50:
                logger.debug(f"WHEEL trend: skip {symbol} — price {price:.2f} < EMA50 {ema50:.2f}.")
                return False
            if len(close) > WHEEL_TREND_LOOKBACK:
                downtrend = price < float(close.iloc[-1 - WHEEL_TREND_LOOKBACK])
                adx_val = self._adx_last(df)
                if downtrend and adx_val is not None and adx_val > WHEEL_TREND_ADX:
                    logger.debug(
                        f"WHEEL trend: skip {symbol} — ADX {adx_val:.1f} > "
                        f"{WHEEL_TREND_ADX} in {WHEEL_TREND_LOOKBACK}-bar downtrend."
                    )
                    return False
        except Exception as e:
            logger.debug(f"WHEEL: trend filter error ({symbol}): {e}")
            return True
        return True

    def _net_credit_after_spread(self, contract_data: dict, mid: float) -> float:
        """Conservative net credit a *seller* captures, net of bid-ask.
        Uses bid if the chain exposes it; otherwise haircuts mid."""
        bid = contract_data.get("bid")
        ask = contract_data.get("ask")
        try:
            if bid is not None and ask is not None and float(ask) > 0:
                return max(0.0, float(bid))   # seller realistically fills near bid
        except (TypeError, ValueError):
            pass
        return max(0.0, float(mid) * (1.0 - WHEEL_SPREAD_HAIRCUT))

    def _annualized_premium(self, net_credit: float, strike: float, dte) -> float:
        """Annualized premium yield on committed capital (credit/strike scaled to 365d)."""
        try:
            strike = float(strike)
            if strike <= 0:
                return 0.0
            dte = max(int(dte), 1)
            return (float(net_credit) / strike) * (365.0 / dte)
        except Exception:
            return 0.0

    def _meets_yield_floor(self, contract_data: dict, floor: float) -> bool:
        """True if the contract's annualized premium (after spread) clears `floor`."""
        net = self._net_credit_after_spread(contract_data, contract_data.get("mid", 0.0))
        apr = self._annualized_premium(net, contract_data.get("strike", 0.0),
                                       contract_data.get("dte", 0))
        return apr >= floor

    # ------------------------------------------------------------------
    # Candidate Scanning
    # ------------------------------------------------------------------
    def scan_candidates(self, signal_blocks: list) -> list:
        """
        Filter signal_blocks for wheel-eligible candidates.
        Returns list of {symbol, score, iv_rank, support_level}.
        """
        active_symbols = {p.get("symbol") for p in self.positions}
        candidates = []

        for block in signal_blocks:
            tickers = block.get("tickers", {}) if isinstance(block, dict) else {}
            for sym, data in tickers.items():
                if sym in active_symbols:
                    continue
                score = data.get("score", 0.0) if isinstance(data, dict) else 0.0
                if score < WHEEL_SCORE_MIN:
                    continue
                if not _near_support(sym):
                    continue
                # Guard 3: trend filter — never sell puts into a falling knife.
                if not self._trend_filter_ok(sym):
                    continue
                try:
                    iv_rank = self.broker.get_iv_rank(sym)
                except Exception:
                    iv_rank = 0.0
                if iv_rank < WHEEL_IV_MIN:
                    continue
                candidates.append({
                    "symbol":   sym,
                    "score":    score,
                    "iv_rank":  iv_rank,
                })

        return candidates

    # ------------------------------------------------------------------
    # Entries
    # ------------------------------------------------------------------
    def check_entries(self, candidates: list) -> list:
        """
        Open new CSP positions up to WHEEL_MAX.
        Returns list of opened position dicts.
        """
        # Guard 1: activation gate — only deploy when swing is flat, cash is
        # plentiful, and SPY is not in a confirmed bear regime.
        if not self._activation_gate_ok():
            return []

        opened = []
        slots  = WHEEL_MAX - len(self.positions)
        if slots <= 0:
            return []

        equity = self.equity_fn()

        for candidate in candidates[:slots]:
            sym     = candidate["symbol"]
            iv_rank = candidate.get("iv_rank", 50.0)

            contract = self.broker.select_contract(
                sym,
                direction="put",
                target_delta=WHEEL_TARGET_DELTA,
                min_dte=30,
                max_dte=45,
                iv_rank=iv_rank,
            )
            if not contract:
                logger.warning(f"WHEEL: no CSP contract found for {sym}.")
                continue

            chain    = self.broker.get_options_chain(sym)
            contract_data = next((c for c in chain if c.get("contract") == contract), None)
            if not contract_data:
                continue

            mid_price = contract_data.get("mid", 0.0)
            strike    = contract_data.get("strike", 0.0)
            expiry    = contract_data.get("expiry", "")

            if strike <= 0 or mid_price <= 0:
                continue

            # Guard 2: yield floor — skip CSPs below the annualized premium floor.
            if not self._meets_yield_floor(contract_data, WHEEL_CSP_MIN_APR):
                logger.debug(
                    f"WHEEL yield floor: skip {sym} CSP — annualized premium "
                    f"below {WHEEL_CSP_MIN_APR:.0%} (after spread)."
                )
                continue

            # Size: max exposure = strike * 100 * qty per contract (cash-secured)
            alloc_per_slot = equity * WHEEL_ALLOC  # per-slot allocation (WHEEL_ALLOC is per-slot, not total)
            qty = max(1, floor(alloc_per_slot / (strike * 100)))

            order = self.broker.place_options_order(contract, qty, side="sell")
            if order is None:
                continue

            position = {
                "symbol":     sym,
                "leg":        "CSP",
                "contract":   contract,
                "qty":        qty,
                "credit":     mid_price,
                "entry_date": date.today().isoformat(),
                "expiry":     expiry,
                "strike":     strike,
                "iv_rank":    iv_rank,
            }
            self.positions.append(position)
            opened.append(position)

            logger.info(
                f"WHEEL CSP OPEN: {sym} {contract} x{qty} STO | "
                f"credit={mid_price:.2f} strike={strike:.2f} expiry={expiry} | "
                f"order_id={order.get('id')}"
            )

        if opened:
            _save_positions(self.positions)

        return opened

    # ------------------------------------------------------------------
    # Exits and Rolls
    # ------------------------------------------------------------------
    def check_exits_and_rolls(self, market_data: dict) -> list:
        """
        Check all wheel positions for profit close, roll, assignment, or call-away.
        market_data: dict keyed by OCC contract symbol -> {"mid": float}
        Returns list of closed/rolled position dicts.
        """
        closed_or_rolled = []
        remaining = []

        # Detect equity assignments (stock appeared in account after CSP)
        assigned_symbols = set()
        try:
            if hasattr(self.equity_broker, "get_all_positions"):
                equity_positions = self.equity_broker.get_all_positions()
                assigned_symbols = {p.symbol for p in equity_positions
                                    if not (len(p.symbol) > 10)}  # short symbols = equity
        except Exception as e:
            logger.warning(f"WHEEL: could not fetch equity positions for assignment check: {e}")

        for pos in self.positions:
            contract    = pos.get("contract", "")
            credit      = pos.get("credit", 0.0)
            leg         = pos.get("leg", "CSP")
            qty         = pos.get("qty", 1)
            expiry_str  = pos.get("expiry", "")
            sym         = pos.get("symbol", "")
            strike      = pos.get("strike", 0.0)

            # Current mid price
            current_mid = market_data.get(contract, {}).get("mid", None)
            if current_mid is None:
                try:
                    chain       = self.broker.get_options_chain(sym)
                    current_mid = next(
                        (c["mid"] for c in chain if c.get("contract") == contract),
                        credit,
                    )
                except Exception:
                    current_mid = credit

            # DTE
            try:
                expiry_date = date.fromisoformat(expiry_str[:10])
                dte = (expiry_date - date.today()).days
            except Exception:
                dte = 999

            action = None

            if leg == "CSP":
                # Assignment check: stock appeared in equity positions
                if sym in assigned_symbols:
                    action = "assignment_to_cc"
                    logger.info(f"WHEEL: {sym} assigned! Transitioning CSP → CC leg.")
                elif current_mid <= credit * WHEEL_PROFIT_CLOSE:
                    action = "profit_close"
                elif dte <= WHEEL_ROLL_DTE:
                    action = "roll"

            elif leg == "CC":
                # Called away: stock no longer in equity positions
                if sym not in assigned_symbols and assigned_symbols:
                    action = "called_away"
                    logger.info(f"WHEEL: {sym} called away. Looking for new CSP.")
                elif current_mid <= credit * WHEEL_PROFIT_CLOSE:
                    action = "profit_close"
                elif dte <= WHEEL_ROLL_DTE:
                    action = "roll"

            if action == "profit_close" or action == "called_away":
                # Buy-to-close (for CSP/CC we sold)
                try:
                    self.broker.place_options_order(contract, qty, side="buy")
                except Exception as e:
                    logger.error(f"WHEEL BTC error: {e}")
                pnl = (credit - current_mid) * qty * 100
                result = {**pos, "action": action, "exit_mid": current_mid,
                          "pnl": round(pnl, 2)}
                closed_or_rolled.append(result)
                logger.info(
                    f"WHEEL {leg} CLOSE: {sym} {contract} | action={action} | "
                    f"pnl=${pnl:+.2f}"
                )

            elif action == "assignment_to_cc":
                # Transition: open CC leg on the assigned shares
                try:
                    new_contract = self.broker.select_contract(
                        sym, direction="call",
                        target_delta=WHEEL_TARGET_DELTA, min_dte=30, max_dte=45
                    )
                    if new_contract:
                        chain = self.broker.get_options_chain(sym)
                        cc_data = next(
                            (c for c in chain if c.get("contract") == new_contract), None
                        )
                        # Guard 2: yield floor — don't open a CC below the floor.
                        if cc_data and not self._meets_yield_floor(cc_data, WHEEL_CC_MIN_APR):
                            logger.debug(
                                f"WHEEL yield floor: skip {sym} CC — annualized premium "
                                f"below {WHEEL_CC_MIN_APR:.0%} (after spread)."
                            )
                            cc_data = None  # route through existing 'no chain data' path
                        if cc_data:
                            self.broker.place_options_order(new_contract, qty, side="sell")
                            new_pos = {
                                "symbol":     sym,
                                "leg":        "CC",
                                "contract":   new_contract,
                                "qty":        qty,
                                "credit":     cc_data.get("mid", 0.0),
                                "entry_date": date.today().isoformat(),
                                "expiry":     cc_data.get("expiry", ""),
                                "strike":     cc_data.get("strike", strike),
                            }
                            remaining.append(new_pos)
                            logger.info(
                                f"WHEEL CC OPEN: {sym} {new_contract} x{qty} STO | "
                                f"credit={cc_data.get('mid', 0):.2f}"
                            )
                        else:
                            logger.warning(f"WHEEL: could not open CC for {sym} — no chain data.")
                    else:
                        logger.warning(f"WHEEL: could not select CC contract for {sym}.")
                except Exception as e:
                    logger.error(f"WHEEL assignment_to_cc error ({sym}): {e}")
                closed_or_rolled.append({**pos, "action": action})

            elif action == "roll":
                # Buy-to-close current, sell-to-open next expiry
                try:
                    self.broker.place_options_order(contract, qty, side="buy")
                    new_contract = self.broker.select_contract(
                        sym,
                        direction="put" if leg == "CSP" else "call",
                        target_delta=WHEEL_TARGET_DELTA, min_dte=30, max_dte=45
                    )
                    if new_contract:
                        chain = self.broker.get_options_chain(sym)
                        new_data = next(
                            (c for c in chain if c.get("contract") == new_contract), None
                        )
                        # Guard 2: yield floor — don't roll into sub-floor premium.
                        _roll_floor = WHEEL_CSP_MIN_APR if leg == "CSP" else WHEEL_CC_MIN_APR
                        if new_data and not self._meets_yield_floor(new_data, _roll_floor):
                            logger.debug(
                                f"WHEEL yield floor: skip {sym} {leg} roll — annualized "
                                f"premium below {_roll_floor:.0%} (after spread)."
                            )
                            new_data = None  # route through existing 'no replacement' path
                        if new_data:
                            self.broker.place_options_order(new_contract, qty, side="sell")
                            new_pos = {
                                **pos,
                                "contract":   new_contract,
                                "credit":     new_data.get("mid", credit),
                                "entry_date": date.today().isoformat(),
                                "expiry":     new_data.get("expiry", ""),
                                "strike":     new_data.get("strike", strike),
                            }
                            remaining.append(new_pos)
                            logger.info(
                                f"WHEEL ROLL: {sym} {leg} {contract} → {new_contract} | "
                                f"new_credit={new_data.get('mid', 0):.2f}"
                            )
                        else:
                            logger.warning(f"WHEEL: no replacement contract to roll into for {sym}.")
                    else:
                        logger.warning(f"WHEEL: roll contract selection failed for {sym}.")
                except Exception as e:
                    logger.error(f"WHEEL roll error ({sym}): {e}")
                closed_or_rolled.append({**pos, "action": "rolled"})

            else:
                remaining.append(pos)

        if closed_or_rolled:
            self.positions = remaining
            _save_positions(self.positions)

        return closed_or_rolled
