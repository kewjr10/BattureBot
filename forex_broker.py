"""
forex_broker.py -- OANDA FX/XAU practice-trading adapter for BattureBot.

Provides OANDABroker, a drop-in replacement for AlpacaBroker that speaks to
OANDA's practice REST API (api-fxpractice.oanda.com -- NEVER the live endpoint).

Credentials are read from config.py (OANDA_API_KEY and OANDA_ACCOUNT_ID).
If either is missing, the constructor raises RuntimeError pointing to
agents/human_action_required.md item 15.

Hard rules enforced in this file:
  - practice=True is the default; passing False only logs a warning and is
    overridden -- the live endpoint (api-fxtrade.oanda.com) is never used here.
  - SDK: oandapyV20 0.7.x  (pip install oandapyV20 --break-system-packages)
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

import pandas as pd

# -- Logging -------------------------------------------------------------------
_LOG_DIR = Path(__file__).resolve().parent / "logs"
try:
    _LOG_DIR.mkdir(exist_ok=True)
except OSError:
    pass  # non-fatal


class _RedactingFormatter(logging.Formatter):
    """Formatter that scrubs the OANDA account ID / API key from every line.

    oandapyV20 + requests embed the account-bearing URL (/v3/accounts/{id}/...)
    in connection-error strings, which then get logged verbatim via ``%s``. That
    wrote the account number to forex_broker.log thousands of times. Redacting at
    the formatter (not each call site) catches all current AND future log lines.
    Secrets are loaded lazily so import never hard-depends on config.
    """

    _secrets: Optional[list] = None

    def _load_secrets(self) -> list:
        if self._secrets is None:
            vals = []
            try:
                import config as _cfg  # noqa: PLC0415
                for name, mask in (("OANDA_ACCOUNT_ID", "<OANDA_ACCT>"),
                                   ("OANDA_API_KEY", "<OANDA_KEY>")):
                    v = getattr(_cfg, name, "")
                    if isinstance(v, str) and len(v) >= 8:
                        vals.append((v, mask))
            except Exception:
                pass
            self._secrets = vals
        return self._secrets

    def format(self, record: logging.LogRecord) -> str:
        s = super().format(record)
        for val, mask in self._load_secrets():
            if val in s:
                s = s.replace(val, mask)
        return s


logger = logging.getLogger(__name__)
if not logger.handlers:
    try:
        _fh = logging.FileHandler(_LOG_DIR / "forex_broker.log")
        _fh.setFormatter(
            _RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )
        logger.addHandler(_fh)
    except OSError:
        pass  # non-fatal
logger.setLevel(logging.DEBUG)

# -- oandapyV20 ----------------------------------------------------------------
try:
    import oandapyV20
    import oandapyV20.exceptions as oanda_exc
    from oandapyV20.endpoints import accounts as ep_accounts
    from oandapyV20.endpoints import instruments as ep_instruments
    from oandapyV20.endpoints import orders as ep_orders
    from oandapyV20.endpoints import positions as ep_positions
    from oandapyV20.endpoints import pricing as ep_pricing

    _OANDA_AVAILABLE = True
except ImportError:  # pragma: no cover
    _OANDA_AVAILABLE = False
    oanda_exc = None  # type: ignore[assignment]

# -- Instrument map ------------------------------------------------------------
# Maps display symbols used in BattureBot to OANDA API notation.
# DXY is a filter-only instrument -- not tradeable on OANDA.
INSTRUMENT_MAP: dict[str, Optional[str]] = {
    # Precious metals
    "XAUUSD": "XAU_USD",
    "XAGUSD": "XAG_USD",
    # 7 standard majors
    "EURUSD": "EUR_USD",
    "GBPUSD": "GBP_USD",
    "USDJPY": "USD_JPY",
    "AUDUSD": "AUD_USD",
    "USDCAD": "USD_CAD",
    "USDCHF": "USD_CHF",
    "NZDUSD": "NZD_USD",
    "DXY":    None,   # DXY = filter only; not tradeable; use USD basket approximation
}

_PRACTICE_ENVIRONMENT = "practice"
# _LIVE_ENVIRONMENT = "live"  -- referenced here only; never used in live code


# -- Custom exception ----------------------------------------------------------
class OANDAError(Exception):
    """Clean wrapper around oandapyV20.exceptions.V20Error with code + context."""

    def __init__(self, code: str, message: str, context: str = "") -> None:
        self.code = code
        self.message = message
        self.context = context
        suffix = " (context: {})".format(context) if context else ""
        super().__init__("OANDA error [{}]: {}{}".format(code, message, suffix))


# -- OANDABroker ---------------------------------------------------------------
class OANDABroker:
    """
    Practice-only OANDA broker adapter for BattureBot's Forex layer.

    Mirrors the AlpacaBroker interface (get_account, get_positions,
    place_market_order, etc.) so the Forex bot can swap brokers with minimal
    code changes.

    Credentials
    -----------
    Explicit args (api_key, account_id) take priority, then config.py.
    If both sources are empty, RuntimeError is raised pointing to
    agents/human_action_required.md item 15.

    Thread safety
    -------------
    oandapyV20.API is NOT thread-safe. Callers should serialise requests
    or instantiate one OANDABroker per thread.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        account_id: Optional[str] = None,
        practice: bool = True,
    ) -> None:
        if not _OANDA_AVAILABLE:
            raise ImportError(
                "oandapyV20 is not installed. "
                "Run: pip install oandapyV20 --break-system-packages"
            )

        # Credentials: explicit args > config.py > raise
        if not api_key or not account_id:
            try:
                import config as _cfg  # noqa: PLC0415
                api_key    = api_key    or getattr(_cfg, "OANDA_API_KEY",    "")
                account_id = account_id or getattr(_cfg, "OANDA_ACCOUNT_ID", "")
            except ImportError:
                pass

        # Normalise before validating: a stray trailing newline or surrounding
        # whitespace on a pasted token passes the truthiness check but produces a
        # malformed Authorization header, so the SDK 401s on every request with
        # no local error. Strip it here so a whitespace-only token fails loudly
        # at construction rather than as a mysterious 401 deep in get_candles.
        api_key    = (api_key    or "").strip()
        account_id = (account_id or "").strip()

        if not api_key or not account_id:
            raise RuntimeError(
                "OANDA credentials not set or empty/whitespace. "
                "Set non-empty OANDA_API_KEY and OANDA_ACCOUNT_ID in config.py -- "
                "see agents/human_action_required.md item 15."
            )

        self._api_key    = api_key
        self._account_id = account_id

        # Hard-enforce practice endpoint -- never connect to api-fxtrade.oanda.com
        if not practice:
            logger.warning(
                "practice=False was requested but overridden. "
                "Only the practice endpoint (api-fxpractice.oanda.com) is "
                "permitted in this adapter."
            )

        self._env    = _PRACTICE_ENVIRONMENT   # always "practice" -- never live
        self._client = oandapyV20.API(
            access_token=self._api_key,
            environment=self._env,
        )

        self.connected: bool  = False
        self.equity:    float = 0.0

        try:
            acct           = self.get_account()
            self.connected = True
            self.equity    = acct.get("equity", 0.0)
            logger.info("OANDA practice connected -- equity: %.2f", self.equity)
        except Exception as exc:
            logger.warning(
                "OANDA connectivity check failed (credentials set? practice server up?): %s",
                exc,
            )

    # -- Instrument helpers ----------------------------------------------------

    def _resolve_instrument(self, symbol: str) -> str:
        """Convert a display symbol (e.g. 'XAUUSD') to OANDA notation ('XAU_USD').

        Symbols in INSTRUMENT_MAP that map to None (e.g. DXY) raise
        OANDAError("NOT_TRADEABLE"). Unknown symbols are passed through
        unchanged on the assumption the caller already uses OANDA notation.
        """
        if symbol in INSTRUMENT_MAP:
            mapped = INSTRUMENT_MAP[symbol]
            if mapped is None:
                raise OANDAError(
                    "NOT_TRADEABLE",
                    "{} is not directly tradeable on OANDA. "
                    "Use it as a filter signal only.".format(symbol),
                    context=symbol,
                )
            return mapped
        return symbol  # already in OANDA format or unknown -- pass through

    def lots_to_units(self, lots: float) -> int:
        """Convert lots to OANDA units.

        For XAU_USD (and the BattureBot Forex layer generally):
          1 lot  = 100 units
          0.03 lots -> 3 units
          0.10 lots -> 10 units

        Returns an int (OANDA 'units' field is an integer string in the API).
        """
        return round(lots * 100)

    def units_to_lots(self, units: int) -> float:
        """Convert OANDA units back to lots. Inverse of lots_to_units."""
        return units / 100.0

    # -- Account ---------------------------------------------------------------

    def get_account(self) -> dict:
        """Return account summary as {'equity': float, 'cash': float, 'buying_power': float}.

        equity       -- NAV (net asset value, includes unrealised P&L)
        cash         -- balance (settled cash only)
        buying_power -- marginAvailable
        """
        try:
            r = ep_accounts.AccountDetails(self._account_id)
            self._client.request(r)
            acct = r.response["account"]
            equity       = float(acct.get("NAV",             acct.get("balance", 0.0)) or 0)
            cash         = float(acct.get("balance",         0.0)                       or 0)
            buying_power = float(acct.get("marginAvailable", equity)                    or 0)
            return {"equity": equity, "cash": cash, "buying_power": buying_power}
        except OANDAError:
            raise
        except Exception as exc:
            self._handle_error(exc, "get_account")

    # -- Positions -------------------------------------------------------------

    def get_positions(self) -> list:
        """Return a list of open positions.

        Each dict matches the AlpacaBroker position shape:
          symbol, qty, side, unrealized_pl, avg_entry_price
        """
        try:
            r = ep_positions.OpenPositions(self._account_id)
            self._client.request(r)
            raw    = r.response.get("positions", [])
            result = []
            for pos in raw:
                instrument  = pos.get("instrument", "")
                long_side   = pos.get("long",  {})
                short_side  = pos.get("short", {})
                long_units  = float(long_side.get("units",  0) or 0)
                short_units = float(short_side.get("units", 0) or 0)

                if long_units != 0:
                    units     = long_units
                    side      = "long"
                    unreal_pl = float(long_side.get("unrealizedPL", 0)  or 0)
                    avg_px    = float(long_side.get("averagePrice",  0) or 0)
                else:
                    units     = short_units
                    side      = "short"
                    unreal_pl = float(short_side.get("unrealizedPL", 0)  or 0)
                    avg_px    = float(short_side.get("averagePrice",  0) or 0)

                result.append({
                    "symbol":          instrument,
                    "qty":             units,
                    "side":            side,
                    "unrealized_pl":   unreal_pl,
                    "avg_entry_price": avg_px,
                })
            return result
        except OANDAError:
            raise
        except Exception as exc:
            self._handle_error(exc, "get_positions")

    # -- Pricing ---------------------------------------------------------------

    def get_price(self, instrument: str) -> dict:
        """Return current bid/ask/mid for an instrument.

        Returns {'bid': float, 'ask': float, 'mid': float}.
        """
        oanda_instrument = self._resolve_instrument(instrument)
        try:
            r = ep_pricing.PricingInfo(
                self._account_id,
                params={"instruments": oanda_instrument},
            )
            self._client.request(r)
            prices = r.response.get("prices", [])
            if not prices:
                raise OANDAError(
                    "NO_PRICE",
                    "No price data returned for {}".format(oanda_instrument),
                    context=oanda_instrument,
                )
            p   = prices[0]
            bid = float((p.get("bids") or [{}])[0].get("price", 0) or 0)
            ask = float((p.get("asks") or [{}])[0].get("price", 0) or 0)
            mid = (bid + ask) / 2.0
            try:
                import signal_health as _sh
                _sh.update_signal_health("oanda", "ok")
            except Exception:
                pass
            return {"bid": bid, "ask": ask, "mid": mid}
        except OANDAError:
            raise
        except Exception as exc:
            self._handle_error(exc, "get_price({})".format(oanda_instrument))

    # -- Orders ----------------------------------------------------------------

    def place_market_order(
        self,
        instrument: str,
        units: int,
        stop_loss:   Optional[float] = None,
        take_profit: Optional[float] = None,
    ) -> dict:
        """Place a MARKET order.

        units > 0 -> long; units < 0 -> short.
        stop_loss and take_profit are attached to the fill in a single request
        (OANDA supports this natively via stopLossOnFill / takeProfitOnFill).

        Returns {'id', 'status', 'filled_avg_price', 'instrument', 'units'}.
        """
        oanda_instrument = self._resolve_instrument(instrument)
        order_body: dict = {
            "type":         "MARKET",
            "instrument":   oanda_instrument,
            "units":        str(units),
            "timeInForce":  "FOK",
            "positionFill": "DEFAULT",
        }
        if stop_loss is not None:
            order_body["stopLossOnFill"]   = {"price": str(round(stop_loss,   5))}
        if take_profit is not None:
            order_body["takeProfitOnFill"] = {"price": str(round(take_profit, 5))}

        try:
            r = ep_orders.OrderCreate(self._account_id, data={"order": order_body})
            self._client.request(r)
            resp      = r.response
            fill_tx   = resp.get("orderFillTransaction") or {}
            create_tx = resp.get("orderCreateTransaction") or {}
            order_id  = fill_tx.get("id") or create_tx.get("id", "")
            fill_px   = float(fill_tx.get("price", 0) or 0)
            status    = "filled" if fill_tx else "pending"
            logger.info(
                "OANDA market order: %+d %s -> id=%s status=%s fill_px=%s",
                units, oanda_instrument, order_id, status, fill_px,
            )
            return {
                "id":               order_id,
                "status":           status,
                "filled_avg_price": fill_px,
                "instrument":       oanda_instrument,
                "units":            units,
            }
        except OANDAError:
            raise
        except Exception as exc:
            self._handle_error(exc, "place_market_order({}, {})".format(oanda_instrument, units))

    def place_stop_order(
        self,
        instrument: str,
        units: int,
        price: float,
        stop_loss:   Optional[float] = None,
        take_profit: Optional[float] = None,
    ) -> dict:
        """Place a STOP entry order that triggers when price is reached.

        units > 0 -> long entry; units < 0 -> short entry.
        Returns {'id', 'status', 'instrument', 'units', 'price'}.
        """
        oanda_instrument = self._resolve_instrument(instrument)
        order_body: dict = {
            "type":         "STOP",
            "instrument":   oanda_instrument,
            "units":        str(units),
            "price":        str(round(price, 5)),
            "timeInForce":  "GTC",
            "positionFill": "DEFAULT",
        }
        if stop_loss is not None:
            order_body["stopLossOnFill"]   = {"price": str(round(stop_loss,   5))}
        if take_profit is not None:
            order_body["takeProfitOnFill"] = {"price": str(round(take_profit, 5))}

        try:
            r = ep_orders.OrderCreate(self._account_id, data={"order": order_body})
            self._client.request(r)
            resp      = r.response
            create_tx = resp.get("orderCreateTransaction") or {}
            order_id  = create_tx.get("id", "")
            logger.info(
                "OANDA stop order: %+d %s @ %s -> id=%s",
                units, oanda_instrument, price, order_id,
            )
            return {
                "id":         order_id,
                "status":     "pending",
                "instrument": oanda_instrument,
                "units":      units,
                "price":      price,
            }
        except OANDAError:
            raise
        except Exception as exc:
            self._handle_error(
                exc, "place_stop_order({}, {}, {})".format(oanda_instrument, units, price)
            )

    def close_position(
        self,
        instrument: str,
        units: Optional[int] = None,
    ) -> dict:
        """Close all or partial position.

        units=None -> close the entire position (both long and short legs).
        units > 0  -> close that many long units.
        units < 0  -> close that many short units (value is ABS'd internally).

        Returns {'status', 'instrument', 'response'}.
        """
        oanda_instrument = self._resolve_instrument(instrument)
        if units is None:
            data = {"longUnits": "ALL", "shortUnits": "ALL"}
        elif units > 0:
            data = {"longUnits":  str(abs(units))}
        else:
            data = {"shortUnits": str(abs(units))}

        try:
            r = ep_positions.PositionClose(self._account_id, oanda_instrument, data=data)
            self._client.request(r)
            logger.info("OANDA close_position: %s units=%r", oanda_instrument, units)
            return {
                "status":     "closed",
                "instrument": oanda_instrument,
                "response":   r.response,
            }
        except OANDAError:
            raise
        except Exception as exc:
            self._handle_error(
                exc, "close_position({}, units={})".format(oanda_instrument, units)
            )

    def cancel_order(self, order_id: str) -> dict:
        """Cancel a pending order by ID.

        Returns {'id', 'status'}.
        """
        try:
            r = ep_orders.OrderCancel(self._account_id, order_id)
            self._client.request(r)
            logger.info("OANDA cancel_order: %s", order_id)
            return {"id": order_id, "status": "cancelled"}
        except OANDAError:
            raise
        except Exception as exc:
            self._handle_error(exc, "cancel_order({})".format(order_id))

    def get_open_orders(self) -> list:
        """Return all pending (open, GTC) orders.

        Each dict: {'id', 'type', 'instrument', 'units', 'price', 'state'}.
        """
        try:
            r = ep_orders.OrdersPending(self._account_id)
            self._client.request(r)
            raw = r.response.get("orders", [])
            return [
                {
                    "id":         o.get("id",         ""),
                    "type":       o.get("type",        ""),
                    "instrument": o.get("instrument",  ""),
                    "units":      int(float(o.get("units", 0) or 0)),
                    "price":      float(o.get("price", 0)   or 0),
                    "state":      o.get("state",       ""),
                }
                for o in raw
            ]
        except OANDAError:
            raise
        except Exception as exc:
            self._handle_error(exc, "get_open_orders")

    # -- Candles ---------------------------------------------------------------

    def get_candles(
        self,
        instrument:  str,
        granularity: str = "H1",
        count:       int = 200,
    ) -> pd.DataFrame:
        """Fetch OHLCV candles as a DataFrame.

        Columns: time (datetime64), open, high, low, close (float64), volume (int64).

        granularity options (subset): S5, M1, M5, M15, H1, H4, D, W, M
        count: number of candles to return (max ~5000 depending on granularity).

        Uses mid prices (average of bid and ask).
        """
        oanda_instrument = self._resolve_instrument(instrument)
        try:
            r = ep_instruments.InstrumentsCandles(
                oanda_instrument,
                params={
                    "granularity": granularity,
                    "count":       count,
                    "price":       "M",   # mid prices
                },
            )
            self._client.request(r)
            candles = r.response.get("candles", [])
            rows = []
            for c in candles:
                mid = c.get("mid") or {}
                rows.append({
                    "time":   c.get("time", ""),
                    "open":   float(mid.get("o", 0) or 0),
                    "high":   float(mid.get("h", 0) or 0),
                    "low":    float(mid.get("l", 0) or 0),
                    "close":  float(mid.get("c", 0) or 0),
                    "volume": int(c.get("volume", 0) or 0),
                })
            df = pd.DataFrame(rows, columns=["time", "open", "high", "low", "close", "volume"])
            if not df.empty:
                df["time"] = pd.to_datetime(df["time"])
            return df
        except OANDAError:
            raise
        except Exception as exc:
            self._handle_error(
                exc, "get_candles({}, {}, {})".format(oanda_instrument, granularity, count)
            )

    # -- Error handling --------------------------------------------------------

    def _handle_error(self, exc: Exception, context: str = "") -> None:
        """Log and re-raise, converting V20Error -> OANDAError for clean callers."""
        try:
            import signal_health as _sh
            _sh.update_signal_health("oanda", "error", f"{context}: {exc}")
        except Exception:
            pass
        if oanda_exc is not None and isinstance(exc, oanda_exc.V20Error):
            code = str(getattr(exc, "code", "UNKNOWN"))
            msg  = getattr(exc, "msg", str(exc))
            logger.error("OANDA V20Error in %s: [%s] %s", context, code, msg)
            raise OANDAError(code, msg, context=context)
        logger.error(
            "OANDA unexpected error in %s: %s: %s", context, type(exc).__name__, exc
        )
        raise exc
