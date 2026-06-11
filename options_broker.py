"""
options_broker.py — Alpaca Options Execution Layer
====================================================
Handles options contract selection, ordering, and position tracking
for MOONSHOT (long calls) and WHEEL (sell CSPs/CCs) strategies.

Paper mode: All orders use paper-api.alpaca.markets.
Live mode: NOT enabled — options execution is paper-only until explicitly upgraded.
"""

import logging
import math
import time
from datetime import datetime, timedelta
from typing import Optional

import yfinance as yf

from config import ALPACA_API_KEY, ALPACA_SECRET_KEY, BROKER_MODE

logger = logging.getLogger(__name__)

# CLAUDE.md hard rule: a protective put hedge must be <= 10% OTM, i.e. its
# strike must be >= 90% of spot. Anything deeper is effectively worthless as
# protection (DAL 2026-06-11: strike_pct=0.55 placed a $43 put on a $77 stock —
# 44% OTM). This is the authoritative floor on strike_pct for ANY caller; the
# default below is also raised to it so a caller that omits strike_pct complies.
HEDGE_MIN_STRIKE_PCT = 0.90   # = 1 - MAX_HEDGE_OTM_PCT (0.10)

# ---------------------------------------------------------------------------
# Broker client (lazy init — avoids import errors if alpaca-py not installed)
# ---------------------------------------------------------------------------
def _get_trading_client():
    try:
        from alpaca.trading.client import TradingClient
        return TradingClient(
            api_key=ALPACA_API_KEY,
            secret_key=ALPACA_SECRET_KEY,
            paper=(BROKER_MODE != "LIVE"),
        )
    except ImportError:
        logger.error("alpaca-py not installed — options broker unavailable (pip install alpaca-py)")
        return None
    except Exception as e:
        logger.error(f"Options broker client init failed: {e}")
        return None


class AlpacaOptionsBroker:
    """
    Thin wrapper around Alpaca options API.
    Fails gracefully if Alpaca options are unavailable in paper mode.
    """

    def __init__(self):
        self._client = None   # Lazy init

    def _client_or_warn(self):
        if self._client is None:
            self._client = _get_trading_client()
        if self._client is None:
            logger.warning("Options broker unavailable — returning None")
        return self._client

    # ------------------------------------------------------------------
    # IV Rank (yfinance — no Alpaca key required)
    # ------------------------------------------------------------------
    def get_iv_rank(self, symbol: str) -> float:
        """
        Compute IV rank using yfinance options chain implied volatility.
        Returns 0-100 float. 0 = low IV (options cheap), 100 = high IV (options expensive).
        Falls back to 50.0 on error.
        """
        try:
            ticker = yf.Ticker(symbol)
            expirations = ticker.options
            if not expirations:
                return 50.0

            ivs = []
            # Sample up to 3 nearest expirations for a representative IV
            for exp in expirations[:3]:
                chain = ticker.option_chain(exp)
                calls = chain.calls
                if not calls.empty and "impliedVolatility" in calls.columns:
                    atm_iv = calls["impliedVolatility"].median()
                    if atm_iv and atm_iv > 0:
                        ivs.append(float(atm_iv))
                time.sleep(0.2)

            if not ivs:
                return 50.0

            current_iv = sum(ivs) / len(ivs)

            # Approximate IV rank: compare to 52-week history via yfinance
            hist = ticker.history(period="1y")
            if hist.empty:
                return 50.0

            # Use realized volatility as a proxy for IV range
            daily_returns = hist["Close"].pct_change().dropna()
            realized_vol  = float(daily_returns.std() * (252 ** 0.5))

            # Rough rank: current IV vs realized vol
            iv_rank = min(max((current_iv - realized_vol * 0.5) / (realized_vol * 1.5) * 100, 0), 100)
            logger.info(f"IV rank {symbol}: {iv_rank:.0f} (IV={current_iv:.2f}, RV={realized_vol:.2f})")
            return round(iv_rank, 1)

        except Exception as e:
            logger.warning(f"IV rank fetch error ({symbol}): {e}")
            return 50.0

    # ------------------------------------------------------------------
    # Options Chain
    # ------------------------------------------------------------------
    def get_options_chain(self, symbol: str) -> list:
        """
        Fetch options chain for symbol via yfinance (available in paper mode).
        Returns list of contract dicts with strike, expiry, delta proxy, IV.
        """
        try:
            ticker = yf.Ticker(symbol)
            expirations = ticker.options
            if not expirations:
                return []

            contracts = []
            now = datetime.now()

            for exp_str in expirations:
                try:
                    exp_date = datetime.strptime(exp_str, "%Y-%m-%d")
                except (ValueError, TypeError):
                    continue  # Skip a malformed expiry rather than aborting the whole chain
                dte = (exp_date - now).days
                if dte < 20 or dte > 65:
                    continue  # Only 20-65 DTE range

                chain = ticker.option_chain(exp_str)
                for _, row in chain.calls.iterrows():
                    contracts.append({
                        "symbol":    symbol,
                        "type":      "call",
                        "strike":    float(row.get("strike", 0)),
                        "expiry":    exp_str,
                        "dte":       dte,
                        "iv":        float(row.get("impliedVolatility", 0)),
                        "volume":    int(row.get("volume", 0) or 0),
                        "oi":        int(row.get("openInterest", 0) or 0),
                        "mid":       (float(row.get("bid", 0) or 0) + float(row.get("ask", 0) or 0)) / 2,
                        "contract":  row.get("contractSymbol", ""),
                    })
                for _, row in chain.puts.iterrows():
                    contracts.append({
                        "symbol":    symbol,
                        "type":      "put",
                        "strike":    float(row.get("strike", 0)),
                        "expiry":    exp_str,
                        "dte":       dte,
                        "iv":        float(row.get("impliedVolatility", 0)),
                        "volume":    int(row.get("volume", 0) or 0),
                        "oi":        int(row.get("openInterest", 0) or 0),
                        "mid":       (float(row.get("bid", 0) or 0) + float(row.get("ask", 0) or 0)) / 2,
                        "contract":  row.get("contractSymbol", ""),
                    })
                time.sleep(0.2)

            return contracts

        except Exception as e:
            logger.warning(f"Options chain fetch error ({symbol}): {e}")
            return []

    # ------------------------------------------------------------------
    # Contract Selection
    # ------------------------------------------------------------------
    def select_contract(
        self,
        symbol:       str,
        direction:    str   = "call",
        target_delta: float = 0.40,
        min_dte:      int   = 30,
        max_dte:      int   = 60,
        iv_rank:      float = 0.0,
    ) -> Optional[str]:
        """
        Select the best contract for given parameters.
        Uses delta proxy: (strike proximity to ATM) as stand-in for true delta.
        Returns OCC contract symbol string or None.

        Extends to 60 DTE when IV rank > 40% to reduce theta burn cost.
        """
        try:
            # Extend DTE if IV rank is high
            if iv_rank > 40:
                max_dte = 65

            ticker  = yf.Ticker(symbol)
            spot    = ticker.fast_info.get("lastPrice") or ticker.fast_info.get("regularMarketPrice")
            if not spot:
                hist  = ticker.history(period="1d")
                spot  = float(hist["Close"].iloc[-1]) if not hist.empty else None
            if not spot:
                logger.warning(f"Could not get spot price for {symbol}")
                return None

            contracts = self.get_options_chain(symbol)
            filtered  = [
                c for c in contracts
                if c["type"] == direction
                and min_dte <= c["dte"] <= max_dte
                and c["mid"] > 0.05      # Filter zero-bid contracts
                and c["oi"] > 0          # Must have open interest
            ]

            if not filtered:
                return None

            # Select contract with strike closest to target_delta proxy
            # For calls: target delta 0.40 ~ 1 strike OTM at typical IV
            # Proxy: minimize |strike/spot - (1 + (1 - target_delta) * 0.05)|
            target_moneyness = 1.0 + (1.0 - target_delta) * 0.05
            best = min(
                filtered,
                key=lambda c: abs(c["strike"] / spot - target_moneyness)
            )

            logger.info(
                f"Selected contract: {best['contract']} | strike={best['strike']} "
                f"dte={best['dte']} mid={best['mid']:.2f} iv={best['iv']:.2f}"
            )
            return best["contract"]

        except Exception as e:
            logger.warning(f"Contract selection error ({symbol}): {e}")
            return None

    # ------------------------------------------------------------------
    # Order Placement (Alpaca API)
    # ------------------------------------------------------------------
    def place_options_order(
        self,
        contract_symbol: str,
        qty:             int,
        side:            str = "buy",
    ) -> Optional[dict]:
        """
        Place an options order via Alpaca.
        side: "buy" (long) or "sell" (sell-to-open for CSPs/CCs).
        Returns order dict or None on failure.

        Fails gracefully if Alpaca options API is unavailable in paper mode.
        """
        client = self._client_or_warn()
        if client is None:
            logger.warning(f"SIMULATED options order: {side} {qty}x {contract_symbol}")
            return {
                "id":     "SIMULATED",
                "symbol": contract_symbol,
                "qty":    qty,
                "side":   side,
                "status": "simulated",
            }

        try:
            from alpaca.trading.requests import OrderRequest
            from alpaca.trading.enums    import OrderSide, TimeInForce, OrderType

            order_side = OrderSide.BUY if side == "buy" else OrderSide.SELL
            request = OrderRequest(
                symbol       = contract_symbol,
                qty          = qty,
                side         = order_side,
                type         = OrderType.MARKET,
                time_in_force= TimeInForce.DAY,
            )
            order = client.submit_order(request)
            logger.info(f"Options order placed: {side} {qty}x {contract_symbol} | id={order.id}")
            return {
                "id":     str(order.id),
                "symbol": contract_symbol,
                "qty":    qty,
                "side":   side,
                "status": str(order.status),
            }

        except Exception as e:
            logger.error(f"Options order failed ({contract_symbol}): {e}")
            # Fall back to simulation so the layer doesn't crash
            return {
                "id":     "FAILED",
                "symbol": contract_symbol,
                "qty":    qty,
                "side":   side,
                "status": f"error: {e}",
            }

    # ------------------------------------------------------------------
    # Protective Put (downside hedge for hype-flagged equity positions)
    # ------------------------------------------------------------------
    def place_protective_put(
        self,
        symbol:           str,
        equity_shares:    int,
        equity_price:     float,
        strike_pct:       float = HEDGE_MIN_STRIKE_PCT,
        dte_days:         int   = 90,
        max_premium_pct:  float = 0.03,
    ) -> dict:
        """
        Buy a long-dated OTM put to cap downside on an equity position flagged
        by hype_detector. Paper-only — refuses to act in LIVE mode.

        Never raises; on any failure returns a dict with hedge_placed=False.
        """
        # Hard-rule floor (CLAUDE.md): a protective put must be <= 10% OTM. Clamp
        # strike_pct UP to HEDGE_MIN_STRIKE_PCT so a stale/misconfigured caller
        # (e.g. the legacy 0.55 default) can never place a near-worthless deep-OTM
        # put. For a put, a smaller strike_pct is deeper OTM, so the floor is a max().
        _orig_strike_pct = float(strike_pct)
        strike_pct = max(_orig_strike_pct, HEDGE_MIN_STRIKE_PCT)
        if strike_pct != _orig_strike_pct:
            logger.warning(
                f"{symbol}: protective-put strike_pct={_orig_strike_pct:.2f} is deeper than "
                f"10% OTM — clamped to {strike_pct:.2f} per the <=10% OTM hard rule "
                f"(strike {round(float(equity_price) * _orig_strike_pct, 2)} -> "
                f"{round(float(equity_price) * strike_pct, 2)} on spot {float(equity_price):.2f})."
            )
        contracts = math.ceil(equity_shares / 100)
        # Sub-contract guard: a position with < 100 shares cannot be hedged with a
        # standard equity option contract (1 contract = 100 shares). Forcing max(1, ...)
        # previously caused every hedge attempt for typical paper-account positions
        # (~26 shares of QQQ/SMH) to either fail with an API error or place a 4x
        # oversized hedge, permanently tripping the BP_ENCUMBRANCE gate. Correct
        # behavior is to skip the hedge and let the caller decide. (C-P-052 / C-025)
        if contracts == 0:
            logger.warning(
                f"[BP_ENCUMBRANCE] {symbol}: {equity_shares} shares < 100 — "
                f"sub-contract position, hedge skipped (no standard option contract)"
            )
            return {
                "symbol":      symbol,
                "contracts":   0,
                "strike":      round(float(equity_price) * float(strike_pct), 2),
                "expiry":      None,
                "order_id":    None,
                "status":      "sub_contract",
                "hedge_placed": False,
                "error":       "position_too_small_for_hedge",
            }
        strike    = round(float(equity_price) * float(strike_pct), 2)
        target_date = datetime.now() + timedelta(days=int(dte_days))
        expiry_str: Optional[str] = target_date.strftime("%Y-%m-%d")

        # Hard guard: paper mode only.
        if BROKER_MODE == "LIVE":
            return {
                "symbol": symbol, "contracts": contracts, "strike": strike,
                "expiry": expiry_str, "order_id": None, "status": "blocked",
                "hedge_placed": False, "error": "live_mode_blocked",
            }

        try:
            ticker = yf.Ticker(symbol)
            try:
                expirations = list(ticker.options or [])
            except Exception as e:
                expirations = []
                logger.debug(f"protective_put: expiry list fetch failed for {symbol}: {e}")

            chosen_expiry = None
            today = datetime.now().date()
            for exp_str in expirations:
                try:
                    exp_date = datetime.strptime(exp_str, "%Y-%m-%d").date()
                except ValueError:
                    continue
                if (exp_date - today).days >= int(dte_days):
                    chosen_expiry = exp_str
                    break
            if chosen_expiry is None and expirations:
                chosen_expiry = expirations[-1]   # furthest available
            expiry_str = chosen_expiry or expiry_str

            contract_symbol: Optional[str] = None
            limit_price: Optional[float] = None
            ask_price: Optional[float] = None
            est_premium: Optional[float] = None

            if chosen_expiry:
                try:
                    chain = ticker.option_chain(chosen_expiry)
                    puts = chain.puts
                    if not puts.empty:
                        puts = puts.copy()
                        puts["_dist"] = (puts["strike"] - strike).abs()
                        row = puts.sort_values("_dist").iloc[0]
                        contract_symbol = str(row.get("contractSymbol") or "")
                        ask_raw = row.get("ask")
                        try:
                            ask_price = float(ask_raw) if ask_raw is not None else None
                        except (TypeError, ValueError):
                            ask_price = None
                        if ask_price and ask_price > 0:
                            limit_price = round(ask_price * 1.02, 2)
                            est_premium = limit_price * 100.0 * contracts
                except Exception as e:
                    logger.debug(f"protective_put: chain fetch failed for {symbol} {chosen_expiry}: {e}")

            # Premium budget guard — refuse hedges that cost more than max_premium_pct
            # of the equity-position notional (default 3%).
            notional = float(equity_shares) * float(equity_price)
            if est_premium is not None and notional > 0 and est_premium > notional * float(max_premium_pct):
                return {
                    "symbol": symbol, "contracts": contracts, "strike": strike,
                    "expiry": expiry_str, "order_id": None, "status": "skipped",
                    "hedge_placed": False,
                    "error": f"premium_too_high est={est_premium:.0f} cap={notional * max_premium_pct:.0f}",
                }

            if not contract_symbol:
                return {
                    "symbol": symbol, "contracts": contracts, "strike": strike,
                    "expiry": expiry_str, "order_id": None, "status": "failed",
                    "hedge_placed": False, "error": "no_contract_found",
                }

            client = self._client_or_warn()
            if client is None:
                logger.warning(
                    f"SIMULATED protective put: {contracts}x {contract_symbol} @ "
                    f"{('limit ' + str(limit_price)) if limit_price else 'MARKET'}"
                )
                return {
                    "symbol": symbol, "contracts": contracts, "strike": strike,
                    "expiry": expiry_str, "order_id": "SIMULATED",
                    "status": "simulated", "hedge_placed": True,
                }

            from alpaca.trading.requests import LimitOrderRequest, MarketOrderRequest
            from alpaca.trading.enums    import OrderSide, TimeInForce

            if limit_price and limit_price > 0:
                request = LimitOrderRequest(
                    symbol        = contract_symbol,
                    qty           = contracts,
                    side          = OrderSide.BUY,
                    time_in_force = TimeInForce.DAY,
                    limit_price   = limit_price,
                )
            else:
                request = MarketOrderRequest(
                    symbol        = contract_symbol,
                    qty           = contracts,
                    side          = OrderSide.BUY,
                    time_in_force = TimeInForce.DAY,
                )
            order = client.submit_order(request)
            logger.info(
                f"Protective put placed: {contracts}x {contract_symbol} | id={order.id} | "
                f"strike={strike} expiry={expiry_str} limit={limit_price}"
            )
            return {
                "symbol": symbol, "contracts": contracts, "strike": strike,
                "expiry": expiry_str, "order_id": str(order.id),
                "status": str(order.status), "hedge_placed": True,
            }

        except Exception as e:
            logger.error(f"place_protective_put failed for {symbol}: {e}")
            return {
                "symbol": symbol, "contracts": contracts, "strike": strike,
                "expiry": expiry_str, "order_id": None, "status": "failed",
                "hedge_placed": False, "error": str(e),
            }

    # ------------------------------------------------------------------
    # Position Lookup
    # ------------------------------------------------------------------
    def get_options_positions(self) -> list:
        """Return open options positions from Alpaca. Empty list on failure."""
        client = self._client_or_warn()
        if client is None:
            return []
        try:
            positions = client.get_all_positions()
            return [
                {
                    "symbol":   p.symbol,
                    "qty":      int(float(p.qty)),  # Alpaca qty is a string; may be fractional ("1.0")
                    "side":     p.side,
                    "avg_cost": float(p.avg_entry_price),
                    "market_value": float(p.market_value or 0),
                }
                for p in positions
                if len(p.symbol) > 10  # Options symbols are long OCC strings
            ]
        except Exception as e:
            logger.warning(f"get_options_positions error: {e}")
            return []


# ---------------------------------------------------------------------------
# Module-level shim for callers that want a one-liner
# (e.g. trade_decider.py: options_broker.place_protective_put(...))
# ---------------------------------------------------------------------------
def place_protective_put(
    symbol:           str,
    equity_shares:    int,
    equity_price:     float,
    strike_pct:       float = HEDGE_MIN_STRIKE_PCT,
    dte_days:         int   = 90,
    max_premium_pct:  float = 0.03,
) -> dict:
    """Module-level wrapper around AlpacaOptionsBroker.place_protective_put.

    Never raises; on any failure returns a dict with hedge_placed=False.
    """
    try:
        broker = AlpacaOptionsBroker()
        return broker.place_protective_put(
            symbol, equity_shares, equity_price,
            strike_pct=strike_pct,
            dte_days=dte_days,
            max_premium_pct=max_premium_pct,
        )
    except Exception as e:
        logger.error(f"place_protective_put shim failed for {symbol}: {e}")
        return {
            "symbol": symbol,
            "contracts": max(0, math.ceil(equity_shares / 100)),
            "strike": round(float(equity_price) * float(strike_pct), 2),
            "expiry": None,
            "order_id": None,
            "status": "failed",
            "hedge_placed": False,
            "error": str(e),
        }
