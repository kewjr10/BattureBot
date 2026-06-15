"""
broker.py — Broker abstraction layer for the Batture Trading Bot.

BrokerMode selects which backend is used (config.BROKER_MODE):
  BACKTEST     → SimBroker    (pure in-memory, no network I/O)
  PAPER        → AlpacaBroker (Alpaca paper-trading endpoint)
  SCHWAB_PAPER → SchwabBroker (Schwab paperMoney / thinkorswim practice)
  LIVE         → SchwabBroker (Schwab live account — REAL MONEY)
"""

import logging
import time
import requests
from typing import Optional
from uuid import uuid4

import config
from schwab_auth import SchwabTokenManager

logger = logging.getLogger(__name__)


def _raise_alpaca(resp: requests.Response, action: str) -> None:
    """Raise an HTTPError that includes the JSON body so logs are actionable."""
    if resp.ok:
        return
    try:
        body = resp.json()
    except Exception:
        body = {"text": resp.text}
    raise requests.HTTPError(
        f"{resp.status_code} {action} failed: {body}", response=resp
    )


_RETRY_STATUS_CODES = {429, 500, 502, 503, 504}
_RETRY_MAX_ATTEMPTS = 3
_RETRY_BASE_DELAY = 1.0


def _retry_request(method: str, url: str, headers: dict,
                   action: str = "", broker_label: str = "Alpaca",
                   **kwargs) -> requests.Response:
    """HTTP request with exponential backoff on transient failures (429/5xx)."""
    for attempt in range(1, _RETRY_MAX_ATTEMPTS + 1):
        try:
            resp = requests.request(method, url, headers=headers, **kwargs)
        except (requests.ConnectionError, requests.Timeout) as exc:
            if attempt == _RETRY_MAX_ATTEMPTS:
                raise
            delay = _RETRY_BASE_DELAY * (2 ** (attempt - 1))
            logger.warning(
                f"{broker_label} {action} attempt {attempt}/{_RETRY_MAX_ATTEMPTS} "
                f"connection error: {exc} — retrying in {delay:.1f}s"
            )
            time.sleep(delay)
            continue

        if resp.status_code not in _RETRY_STATUS_CODES:
            return resp

        if attempt == _RETRY_MAX_ATTEMPTS:
            return resp

        retry_after = resp.headers.get("Retry-After")
        if retry_after:
            try:
                delay = min(float(retry_after), 10.0)
            except ValueError:
                delay = _RETRY_BASE_DELAY * (2 ** (attempt - 1))
        else:
            delay = _RETRY_BASE_DELAY * (2 ** (attempt - 1))

        logger.warning(
            f"{broker_label} {action} attempt {attempt}/{_RETRY_MAX_ATTEMPTS} "
            f"returned {resp.status_code} — retrying in {delay:.1f}s"
        )
        time.sleep(delay)

    return resp


def _alpaca_request(method: str, url: str, headers: dict,
                    action: str = "", **kwargs) -> requests.Response:
    """Alpaca-specific retry wrapper (backward compat)."""
    return _retry_request(method, url, headers, action=action,
                          broker_label="Alpaca", **kwargs)


# ── Mode constants ────────────────────────────────────────────────────────────
class BrokerMode:
    BACKTEST     = "BACKTEST"
    PAPER        = "PAPER"
    SCHWAB_PAPER = "SCHWAB_PAPER"
    LIVE         = "LIVE"


# ── SimBroker — pure in-memory simulation ────────────────────────────────────
class SimBroker:
    """No-network paper broker. Fills every order immediately at price 0.0."""

    def __init__(self, starting_equity: float = 10_000.0):
        self.equity    = starting_equity
        self.positions: dict = {}
        self.orders:    list = []

    def place_order(self, symbol: str, qty: int, side: str, order_type: str = "market") -> dict:
        order_id = str(uuid4())
        logger.info(f"[SIM] {side} {qty} {symbol} ({order_type})")
        self.orders.append({"id": order_id, "symbol": symbol, "qty": qty, "side": side})
        return {"id": order_id, "status": "filled", "filled_qty": qty, "filled_avg_price": 0.0}

    def place_bracket_order(self, symbol: str, qty: int, side: str,
                            stop_price: float, take_profit_price: float) -> dict:
        logger.info(f"[SIM] bracket {side} {qty} {symbol} stop={stop_price} tp={take_profit_price}")
        return self.place_order(symbol, qty, side)

    def get_positions(self) -> dict:
        return self.positions

    def get_account(self) -> dict:
        return {"equity": self.equity, "buying_power": self.equity * 2}

    def cancel_all(self):
        self.orders.clear()
        logger.info("[SIM] All orders cancelled.")


# ── AlpacaBroker — Alpaca paper trading ──────────────────────────────────────
class AlpacaBroker:
    """Alpaca paper-trading endpoint (https://paper-api.alpaca.markets)."""

    BASE_URL = "https://paper-api.alpaca.markets"

    def __init__(self):
        # Safety invariant: AlpacaBroker is the PAPER broker ONLY. Live
        # (real-money) routing goes exclusively through SchwabBroker, which
        # enforces its own TRADING_MODE == "LIVE" double-guard. Asserting the
        # paper host here makes it impossible for a future edit (or a
        # misconfigured BROKER_MODE) to silently point AlpacaBroker at the live
        # Alpaca endpoint without that guard.
        assert "paper-api.alpaca.markets" in self.BASE_URL, (
            "AlpacaBroker must use the Alpaca paper endpoint; live routing is "
            "Schwab-only and requires config.TRADING_MODE == 'LIVE'."
        )
        self._headers = {
            "APCA-API-KEY-ID":     getattr(config, "ALPACA_API_KEY",    ""),
            "APCA-API-SECRET-KEY": getattr(config, "ALPACA_SECRET_KEY", ""),
            "Content-Type":        "application/json",
        }
        self._CACHE_TTL = 30.0
        self._positions_cache = None
        self._positions_cache_ts = 0.0
        self._account_cache = None
        self._account_cache_ts = 0.0
        self._tradable_cache: dict = {}
        self.connected = False
        self.equity = 0.0          # Set on successful connect; 0 means not yet synced
        try:
            acct = self.get_account()
            self.connected = True
            self.equity = float(acct.get('equity', 0.0))
            logger.info(f"Alpaca connected — equity: {self.equity}")
        except Exception as e:
            logger.warning(f"Alpaca connectivity check failed (check credentials): {e}")

    def place_order(self, symbol: str, qty: int, side: str,
                    order_type: str = "market",
                    time_in_force: str = "gtc") -> dict:
        payload = {
            "symbol":        symbol,
            "qty":           str(qty),
            "side":          side.lower(),
            "type":          order_type.lower(),
            "time_in_force": time_in_force.lower(),
        }
        resp = _alpaca_request(
            "POST", f"{self.BASE_URL}/v2/orders",
            headers=self._headers,
            action=f"submit order {symbol} {order_type}",
            json=payload, timeout=10,
        )
        _raise_alpaca(resp, f"submit order {payload.get('symbol')} {payload.get('type')}")
        self.invalidate_position_cache()
        self.invalidate_account_cache()
        data = resp.json()
        return {
            "id":               data.get("id", ""),
            "status":           data.get("status", ""),
            "filled_qty":       int(data.get("filled_qty") or 0),
            "filled_avg_price": float(data.get("filled_avg_price") or 0.0),
        }

    def place_bracket_order(self, symbol: str, qty: int, side: str,
                            stop_price: float, take_profit_price: float) -> dict:
        payload = {
            "symbol":        symbol,
            "qty":           str(qty),
            "side":          side.lower(),
            "type":          "market",
            "time_in_force": "gtc",
            "order_class":   "bracket",
            "take_profit":   {"limit_price": str(round(take_profit_price, 2))},
            "stop_loss":     {"stop_price":  str(round(stop_price, 2))},
        }
        resp = _alpaca_request(
            "POST", f"{self.BASE_URL}/v2/orders",
            headers=self._headers,
            action=f"place_bracket_order {symbol}",
            json=payload, timeout=10,
        )
        _raise_alpaca(resp, f"place_bracket_order {symbol}")
        self.invalidate_position_cache()
        self.invalidate_account_cache()
        data = resp.json()
        logger.info(
            f"Alpaca bracket order submitted: {side} {qty} {symbol} "
            f"stop={stop_price} tp={take_profit_price} → {data.get('id')} [{data.get('status')}]"
        )
        return {
            "id":               data.get("id", ""),
            "status":           data.get("status", ""),
            "filled_qty":       int(data.get("filled_qty") or 0),
            "filled_avg_price": float(data.get("filled_avg_price") or 0.0),
        }

    def get_filled_orders(self) -> list:
        """Return recently filled orders from Alpaca (up to 50)."""
        try:
            resp = _alpaca_request(
                "GET", f"{self.BASE_URL}/v2/orders",
                headers=self._headers,
                action="get_filled_orders",
                params={"status": "filled", "limit": 50},
                timeout=10,
            )
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            logger.warning(f"Alpaca get_filled_orders error: {e}")
            return []

    def get_open_orders(self) -> list:
        """Return currently open orders from Alpaca (up to 500)."""
        resp = _alpaca_request(
            "GET", f"{self.BASE_URL}/v2/orders",
            headers=self._headers,
            action="get_open_orders",
            params={"status": "open", "limit": 500},
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json()

    def place_limit_order(self, symbol: str, qty: int, side: str,
                          limit_price: float, time_in_force: str = "gtc") -> dict:
        payload = {
            "symbol":        symbol,
            "qty":           str(qty),
            "side":          side.lower(),
            "type":          "limit",
            "limit_price":   str(round(limit_price, 2)),
            "time_in_force": time_in_force.lower(),
        }
        resp = _alpaca_request(
            "POST", f"{self.BASE_URL}/v2/orders",
            headers=self._headers,
            action=f"place_limit_order {symbol}",
            json=payload, timeout=10,
        )
        _raise_alpaca(resp, f"submit order {payload.get('symbol')} {payload.get('type')}")
        data = resp.json()
        return {
            "id":               data.get("id", ""),
            "status":           data.get("status", ""),
            "filled_qty":       int(data.get("filled_qty") or 0),
            "filled_avg_price": float(data.get("filled_avg_price") or 0.0),
        }

    def get_positions(self) -> list:
        now = time.monotonic()
        if (self._positions_cache is not None
                and now - self._positions_cache_ts < self._CACHE_TTL):
            return self._positions_cache
        resp = _alpaca_request(
            "GET", f"{self.BASE_URL}/v2/positions",
            headers=self._headers,
            action="get_positions",
            timeout=10,
        )
        resp.raise_for_status()
        result = resp.json()
        self._positions_cache = result
        self._positions_cache_ts = now
        return result

    def invalidate_position_cache(self) -> None:
        """Force next get_positions() to hit the API (after order placement)."""
        self._positions_cache = None

    def get_account(self) -> dict:
        now = time.monotonic()
        if (self._account_cache is not None
                and now - self._account_cache_ts < self._CACHE_TTL):
            return self._account_cache
        resp = _alpaca_request(
            "GET", f"{self.BASE_URL}/v2/account",
            headers=self._headers,
            action="get_account",
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()
        result = {
            "equity":       float(data.get("equity", 0.0)),
            "buying_power": float(data.get("buying_power", 0.0)),
        }
        self._account_cache = result
        self._account_cache_ts = now
        return result

    def invalidate_account_cache(self) -> None:
        """Force next get_account() to hit the API (after order placement)."""
        self._account_cache = None

    def cancel_all(self):
        resp = _alpaca_request(
            "DELETE", f"{self.BASE_URL}/v2/orders",
            headers=self._headers,
            action="cancel_all",
            timeout=10,
        )
        if resp.status_code not in (200, 207):
            logger.warning(f"Alpaca cancel_all returned {resp.status_code}")
        else:
            logger.info("Alpaca: all open orders cancelled.")

    def cancel_order_by_id(self, order_id: str) -> None:
        resp = _alpaca_request(
            "DELETE", f"{self.BASE_URL}/v2/orders/{order_id}",
            headers=self._headers,
            action=f"cancel_order {order_id[:8]}",
            timeout=10,
        )
        if resp.status_code not in (200, 204):
            resp.raise_for_status()

    def submit_stop_order(self, symbol: str, qty: int, side: str,
                          stop_price: float, time_in_force: str = "gtc") -> dict:
        payload = {
            "symbol":        symbol,
            "qty":           str(qty),
            "side":          side.lower(),
            "type":          "stop",
            "stop_price":    str(round(stop_price, 2)),
            "time_in_force": time_in_force.lower(),
        }
        resp = _alpaca_request(
            "POST", f"{self.BASE_URL}/v2/orders",
            headers=self._headers,
            action=f"submit_stop_order {symbol}",
            json=payload, timeout=10,
        )
        _raise_alpaca(resp, f"submit_stop_order {symbol}")
        data = resp.json()
        return {
            "id":               data.get("id", ""),
            "status":           data.get("status", ""),
            "filled_qty":       int(data.get("filled_qty") or 0),
            "filled_avg_price": float(data.get("filled_avg_price") or 0.0),
        }

    def submit_oco_order(self, symbol: str, qty: int, side: str,
                         stop_price: float, limit_price: float,
                         time_in_force: str = "gtc") -> dict:
        """
        Submit an OCO (one-cancels-other) order with stop + take-profit legs
        that share the position's qty reservation.
        Returns: {id, status, stop_leg_id, limit_id}.
        """
        payload = {
            "symbol":        symbol,
            "qty":           str(qty),
            "side":          side.lower(),
            "type":          "limit",
            "time_in_force": time_in_force.lower(),
            "order_class":   "oco",
            "take_profit":   {"limit_price": str(round(limit_price, 2))},
            "stop_loss":     {"stop_price":  str(round(stop_price, 2))},
        }
        resp = _alpaca_request(
            "POST", f"{self.BASE_URL}/v2/orders",
            headers=self._headers,
            action=f"submit_oco_order {symbol}",
            json=payload, timeout=10,
        )
        _raise_alpaca(resp, f"submit_oco_order {symbol}")
        data = resp.json()
        legs = data.get("legs") or []
        stop_leg_id = ""
        for leg in legs:
            if (leg.get("type") or "").lower() == "stop":
                stop_leg_id = leg.get("id", "")
                break
        return {
            "id":          data.get("id", ""),
            "limit_id":    data.get("id", ""),
            "stop_leg_id": stop_leg_id,
            "status":      data.get("status", ""),
        }

    def wait_for_qty_available(self, symbol: str, max_wait: float = 5.0,
                               poll_interval: float = 0.4) -> bool:
        """
        Poll the position until qty_available == |qty| (i.e. no held orders).
        Returns True if the reservation cleared in time, False on timeout.
        """
        deadline = time.monotonic() + max_wait
        while time.monotonic() < deadline:
            try:
                resp = _alpaca_request(
                    "GET", f"{self.BASE_URL}/v2/positions/{symbol}",
                    headers=self._headers,
                    action=f"wait_qty_avail {symbol}",
                    timeout=10,
                )
                if resp.status_code == 404:
                    return True
                if resp.ok:
                    pos = resp.json()
                    qty_total = abs(int(float(pos.get("qty", 0) or 0)))
                    qty_avail = abs(int(float(pos.get("qty_available", 0) or 0)))
                    if qty_avail >= qty_total:
                        return True
            except Exception:
                pass
            time.sleep(poll_interval)
        return False

    def get_option_contracts(self, underlying: str, option_type: str,
                             min_strike: float, max_strike: float,
                             min_expiry: str, max_expiry: str,
                             limit: int = 100) -> list:
        """Look up tradable option contracts in a strike/expiry window."""
        params = {
            "underlying_symbols":   underlying,
            "type":                 option_type.lower(),
            "strike_price_gte":     str(round(min_strike, 2)),
            "strike_price_lte":     str(round(max_strike, 2)),
            "expiration_date_gte":  min_expiry,
            "expiration_date_lte":  max_expiry,
            "status":               "active",
            "limit":                limit,
        }
        resp = _alpaca_request(
            "GET", f"{self.BASE_URL}/v2/options/contracts",
            headers=self._headers,
            action=f"get_option_contracts {underlying}",
            params=params, timeout=10,
        )
        _raise_alpaca(resp, f"get_option_contracts {underlying}")
        return resp.json().get("option_contracts", []) or []

    def submit_options_order(self, occ_symbol: str, qty: int, side: str,
                             order_type: str = "market",
                             time_in_force: str = "day",
                             limit_price: Optional[float] = None) -> dict:
        """Submit an options order."""
        payload = {
            "symbol":        occ_symbol,
            "qty":           str(qty),
            "side":          side.lower(),
            "type":          order_type.lower(),
            "time_in_force": time_in_force.lower(),
        }
        if order_type.lower() == "limit":
            if limit_price is None:
                raise ValueError(
                    "submit_options_order: limit_price required when order_type='limit'"
                )
            payload["limit_price"] = str(round(float(limit_price), 2))
        resp = _alpaca_request(
            "POST", f"{self.BASE_URL}/v2/orders",
            headers=self._headers,
            action=f"submit_options_order {occ_symbol}",
            json=payload, timeout=10,
        )
        _raise_alpaca(resp, f"submit_options_order {occ_symbol}")
        data = resp.json()
        return {
            "id":               data.get("id", ""),
            "status":           data.get("status", ""),
            "filled_qty":       int(data.get("filled_qty") or 0),
            "filled_avg_price": float(data.get("filled_avg_price") or 0.0),
        }

    def is_tradable(self, symbol: str) -> bool:
        """Check if a symbol is tradable on Alpaca (not delisted/halted).
        Cached for 1 hour since tradability rarely changes intraday."""
        now = time.monotonic()
        cached = self._tradable_cache.get(symbol)
        if cached is not None and now - cached[1] < 3600:
            return cached[0]
        try:
            resp = _alpaca_request(
                "GET", f"{self.BASE_URL}/v2/assets/{symbol}",
                headers=self._headers,
                action=f"is_tradable {symbol}",
                timeout=5,
            )
            if not resp.ok:
                result = False
            else:
                asset = resp.json()
                result = (
                    asset.get("tradable", False)
                    and asset.get("status", "") == "active"
                )
        except Exception:
            result = True
        self._tradable_cache[symbol] = (result, now)
        return result


# ── SchwabBroker — Schwab trading (live and paperMoney) ──────────────────────
class SchwabBroker:
    """
    Full-interface Schwab broker adapter.  Supports both paperMoney (practice)
    and live (REAL MONEY) environments via the same Schwab Developer API — the
    only difference is which accountHash is used.

    Args:
        practice: True  -> paperMoney / thinkorswim sandbox
                           Reads config.SCHWAB_PAPER_ACCOUNT_HASH.
                           See human_action_required.md item 16 for setup.
                  False -> live account -- REAL MONEY.
                           Reads config.SCHWAB_ACCOUNT_ID.
                           Requires config.TRADING_MODE == 'LIVE'.

    Implements the full BattureBot broker interface:
        get_account / get_positions / get_open_orders
        place_order / place_market_order / place_limit_order /
        place_stop_order / place_bracket_order
        cancel_order / cancel_all / close_position
        place_forex_order (raises NotImplementedError -- use OANDABroker)
        get_forex_price / get_quote / get_quotes / get_candles
        cancel_order_by_id / submit_stop_order / get_filled_orders  (Alpaca-compat aliases)
    """

    TRADER_URL     = "https://api.schwabapi.com/trader/v1"
    MARKETDATA_URL = "https://api.schwabapi.com/marketdata/v1"

    # ── Construction ──────────────────────────────────────────────────────────

    def __init__(self, practice: bool = True):
        self._practice = practice

        # Live-trading guard -- must be explicit opt-in
        if not practice and getattr(config, "TRADING_MODE", "") != "LIVE":
            raise RuntimeError(
                "SchwabBroker(practice=False) requires config.TRADING_MODE = 'LIVE'. "
                "Use practice=True for Schwab paperMoney."
            )

        self._token_manager = SchwabTokenManager(
            config.SCHWAB_CLIENT_ID, config.SCHWAB_CLIENT_SECRET
        )

        if practice:
            account_hash = getattr(config, "SCHWAB_PAPER_ACCOUNT_HASH", "")
            if not account_hash:
                raise RuntimeError(
                    "SCHWAB_PAPER_ACCOUNT_HASH is not set in config.py. "
                    "See human_action_required.md item 16 for setup instructions."
                )
            self._account_hash = account_hash
        else:
            self._account_hash = config.SCHWAB_ACCOUNT_ID
            expected_suffix = getattr(config, "EXPECTED_ACCOUNT_SUFFIX", "")
            if expected_suffix:
                acct_number = self._fetch_account_number()
                tail = acct_number[-4:] if len(acct_number) >= 4 else acct_number
                if not acct_number.endswith(expected_suffix):
                    raise RuntimeError(
                        f"Account suffix mismatch: expected ...{expected_suffix}, "
                        f"got ...{tail}. Aborting for safety."
                    )
            logger.warning("*" * 60)
            logger.warning("*** LIVE TRADING ACTIVE -- REAL MONEY AT RISK ***")
            logger.warning("*" * 60)

        mode_str = "paperMoney" if practice else "LIVE"
        logger.info(f"SchwabBroker: initialising in {mode_str} mode.")

        self._CACHE_TTL = 30.0
        self._positions_cache = None
        self._positions_cache_ts = 0.0
        self._account_cache = None
        self._account_cache_ts = 0.0

        self.connected = False
        self.equity = 0.0
        try:
            acct = self.get_account()
            self.connected = True
            self.equity = float(acct.get("equity", 0.0))
            logger.info(f"Schwab connected ({mode_str}) -- equity: ${self.equity:,.2f}")
        except Exception as e:
            logger.warning(f"SchwabBroker connectivity check failed: {e}")

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _get_headers(self) -> dict:
        token = self._token_manager.get_access_token()
        if not token:
            raise RuntimeError("No valid Schwab access token. Run: python schwab_auth.py")
        return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    def _schwab_get(self, url: str, action: str = "", **kwargs) -> requests.Response:
        """GET with retry/backoff (matches AlpacaBroker resilience)."""
        return _retry_request("GET", url, self._get_headers(),
                              action=action, broker_label="Schwab", **kwargs)

    def _schwab_post(self, url: str, action: str = "", **kwargs) -> requests.Response:
        """POST with retry/backoff."""
        return _retry_request("POST", url, self._get_headers(),
                              action=action, broker_label="Schwab", **kwargs)

    def _schwab_delete(self, url: str, action: str = "", **kwargs) -> requests.Response:
        """DELETE with retry/backoff."""
        return _retry_request("DELETE", url, self._get_headers(),
                              action=action, broker_label="Schwab", **kwargs)

    def invalidate_position_cache(self) -> None:
        self._positions_cache = None

    def invalidate_account_cache(self) -> None:
        self._account_cache = None

    @staticmethod
    def _raise_schwab(resp: requests.Response, action: str) -> None:
        """Raise HTTPError with JSON body included so logs are actionable."""
        if resp.ok:
            return
        try:
            body = resp.json()
        except Exception:
            body = {"text": resp.text}
        raise requests.HTTPError(
            f"{resp.status_code} Schwab {action} failed: {body}", response=resp
        )

    @staticmethod
    def _extract_order_id(resp: requests.Response) -> str:
        """
        Schwab returns the order ID in the Location header on 201:
          .../accounts/{hash}/orders/{orderId}
        Falls back to JSON body if the header is absent.
        """
        location = resp.headers.get("Location", "")
        if location:
            return location.rstrip("/").split("/")[-1]
        try:
            return str(resp.json().get("orderId", ""))
        except Exception:
            return ""

    @staticmethod
    def _order_stub(resp: requests.Response) -> dict:
        """Normalised pending-order response dict for every submission."""
        return {
            "id":               SchwabBroker._extract_order_id(resp),
            "status":           "pending",
            "filled_qty":       0,
            "filled_avg_price": 0.0,
        }

    @staticmethod
    def _equity_leg(symbol: str, qty: int, instruction: str) -> dict:
        """Build a single orderLegCollection entry for an equity order."""
        return {
            "instruction": instruction.upper(),
            "quantity":    qty,
            "instrument":  {"symbol": symbol, "assetType": "EQUITY"},
        }

    def _fetch_account_number(self) -> str:
        """Fetch the plain account number (used only for suffix validation)."""
        try:
            resp = self._schwab_get(
                f"{self.TRADER_URL}/accounts/accountNumbers",
                action="fetch_account_number",
                timeout=10,
            )
            resp.raise_for_status()
            accounts = resp.json()
            if accounts:
                return str(accounts[0].get("accountNumber", ""))
        except Exception as e:
            logger.error(f"SchwabBroker: could not fetch account number: {e}")
        return ""

    # ── Account ───────────────────────────────────────────────────────────────

    def get_account(self) -> dict:
        """Return {equity, cash, buying_power}."""
        now = time.monotonic()
        if (self._account_cache is not None
                and now - self._account_cache_ts < self._CACHE_TTL):
            return self._account_cache
        resp = self._schwab_get(
            f"{self.TRADER_URL}/accounts/{self._account_hash}",
            action="get_account",
            timeout=10,
        )
        self._raise_schwab(resp, "get_account")
        bal = (resp.json()
               .get("securitiesAccount", {})
               .get("currentBalances", {}))
        result = {
            "equity":       float(bal.get("equity", 0.0)),
            "cash":         float(bal.get("cashBalance", 0.0)),
            "buying_power": float(bal.get("buyingPower", 0.0)),
        }
        self._account_cache = result
        self._account_cache_ts = now
        return result

    def get_positions(self) -> list:
        """
        Return normalised position dicts:
          {symbol, qty, side, unrealized_pl, avg_entry_price, asset_type}
        qty is positive for long, negative for short.
        """
        now = time.monotonic()
        if (self._positions_cache is not None
                and now - self._positions_cache_ts < self._CACHE_TTL):
            return self._positions_cache
        resp = self._schwab_get(
            f"{self.TRADER_URL}/accounts/{self._account_hash}",
            action="get_positions",
            params={"fields": "positions"},
            timeout=10,
        )
        self._raise_schwab(resp, "get_positions")
        raw = (resp.json()
               .get("securitiesAccount", {})
               .get("positions", [])) or []

        result = []
        for pos in raw:
            instr     = pos.get("instrument", {})
            long_qty  = float(pos.get("longQuantity",  0))
            short_qty = float(pos.get("shortQuantity", 0))
            net_qty   = long_qty - short_qty
            result.append({
                "symbol":          instr.get("symbol", ""),
                "qty":             net_qty,
                "side":            "long" if net_qty >= 0 else "short",
                "unrealized_pl":   float(pos.get("currentDayProfitLoss", 0.0)),
                "avg_entry_price": float(pos.get("averagePrice", 0.0)),
                "asset_type":      instr.get("assetType", "EQUITY"),
            })
        self._positions_cache = result
        self._positions_cache_ts = now
        return result

    def get_open_orders(self) -> list:
        """Return all currently working orders for the account."""
        resp = self._schwab_get(
            f"{self.TRADER_URL}/accounts/{self._account_hash}/orders",
            action="get_open_orders",
            params={"status": "WORKING"},
            timeout=10,
        )
        self._raise_schwab(resp, "get_open_orders")
        return resp.json() or []

    # ── Order placement ───────────────────────────────────────────────────────

    def _submit_order(self, order_body: dict) -> dict:
        """POST an order; raise on error; return normalised response dict."""
        resp = self._schwab_post(
            f"{self.TRADER_URL}/accounts/{self._account_hash}/orders",
            action=f"submit_order({order_body.get('orderType', '?')})",
            json=order_body,
            timeout=10,
        )
        self._raise_schwab(resp, f"submit_order({order_body.get('orderType', '?')})")
        self.invalidate_position_cache()
        self.invalidate_account_cache()
        return self._order_stub(resp)

    def place_order(self, symbol: str, qty: int, side: str,
                    order_type: str = "market") -> dict:
        """
        Low-level order -- backward-compatible with AlpacaBroker.place_order.
        Prefer place_market_order / place_limit_order for new code.
        """
        _type_map = {"market": "MARKET", "limit": "LIMIT", "stop": "STOP"}
        schwab_type = _type_map.get(order_type.lower(), order_type.upper())
        instruction = "BUY" if side.lower() in ("buy", "long") else "SELL"
        body = {
            "orderType":          schwab_type,
            "session":            "NORMAL",
            "duration":           "DAY",
            "orderStrategyType":  "SINGLE",
            "orderLegCollection": [self._equity_leg(symbol, qty, instruction)],
        }
        result = self._submit_order(body)
        logger.info(f"Schwab order: {side.upper()} {qty} {symbol} ({order_type}) -> {result['id']}")
        return result

    def place_market_order(self, symbol: str, qty: int, side: str) -> dict:
        """Market order -- fills at current market price."""
        return self.place_order(symbol, qty, side, order_type="market")

    def place_limit_order(self, symbol: str, qty: int, side: str,
                          limit_price: float, time_in_force: str = "day") -> dict:
        """Limit order at limit_price. time_in_force: 'day' | 'gtc'."""
        instruction = "BUY" if side.lower() in ("buy", "long") else "SELL"
        _tif = {"day": "DAY", "gtc": "GOOD_TILL_CANCEL", "ioc": "FILL_OR_KILL"}
        duration = _tif.get(time_in_force.lower(), time_in_force.upper())
        body = {
            "orderType":          "LIMIT",
            "session":            "NORMAL",
            "duration":           duration,
            "price":              round(float(limit_price), 2),
            "orderStrategyType":  "SINGLE",
            "orderLegCollection": [self._equity_leg(symbol, qty, instruction)],
        }
        result = self._submit_order(body)
        logger.info(
            f"Schwab limit: {side.upper()} {qty} {symbol} @ {limit_price} "
            f"({time_in_force}) -> {result['id']}"
        )
        return result

    def place_stop_order(self, symbol: str, qty: int, side: str,
                         stop_price: float) -> dict:
        """Stop-market order -- activates when price reaches stop_price."""
        instruction = "BUY" if side.lower() in ("buy", "long") else "SELL"
        body = {
            "orderType":          "STOP",
            "session":            "NORMAL",
            "duration":           "GOOD_TILL_CANCEL",
            "stopPrice":          round(float(stop_price), 2),
            "orderStrategyType":  "SINGLE",
            "orderLegCollection": [self._equity_leg(symbol, qty, instruction)],
        }
        result = self._submit_order(body)
        logger.info(
            f"Schwab stop: {side.upper()} {qty} {symbol} stop @ {stop_price} -> {result['id']}"
        )
        return result

    def place_bracket_order(self, symbol: str, qty: int, side: str,
                            stop_loss: float, take_profit: float) -> dict:
        """
        TRIGGER + OCO bracket order.

        Submits a market entry; on fill a child OCO activates:
          - stop-loss leg  (STOP)
          - take-profit leg (LIMIT)

        side = 'buy'  -> entry BUY,  exits SELL
        side = 'sell' -> entry SELL_SHORT, exits BUY_TO_COVER
        """
        is_long     = side.lower() in ("buy", "long")
        entry_instr = "BUY"        if is_long else "SELL_SHORT"
        exit_instr  = "SELL"       if is_long else "BUY_TO_COVER"

        sl_leg = {
            "orderStrategyType": "SINGLE",
            "orderType":         "STOP",
            "session":           "NORMAL",
            "duration":          "GOOD_TILL_CANCEL",
            "stopPrice":         round(float(stop_loss), 2),
            "orderLegCollection": [self._equity_leg(symbol, qty, exit_instr)],
        }
        tp_leg = {
            "orderStrategyType": "SINGLE",
            "orderType":         "LIMIT",
            "session":           "NORMAL",
            "duration":          "GOOD_TILL_CANCEL",
            "price":             round(float(take_profit), 2),
            "orderLegCollection": [self._equity_leg(symbol, qty, exit_instr)],
        }
        body = {
            "orderStrategyType":  "TRIGGER",
            "session":            "NORMAL",
            "duration":           "DAY",
            "orderType":          "MARKET",
            "orderLegCollection": [self._equity_leg(symbol, qty, entry_instr)],
            "childOrderStrategies": [{
                "orderStrategyType":    "OCO",
                "childOrderStrategies": [sl_leg, tp_leg],
            }],
        }
        result = self._submit_order(body)
        logger.info(
            f"Schwab bracket: {side.upper()} {qty} {symbol} "
            f"stop={stop_loss} tp={take_profit} -> {result['id']}"
        )
        return result

    # ── Order management ──────────────────────────────────────────────────────

    def cancel_order(self, order_id: str) -> dict:
        """Cancel a single order by its Schwab order ID. Returns {} on success."""
        resp = self._schwab_delete(
            f"{self.TRADER_URL}/accounts/{self._account_hash}/orders/{order_id}",
            action=f"cancel_order({order_id})",
            timeout=10,
        )
        self._raise_schwab(resp, f"cancel_order({order_id})")
        self.invalidate_position_cache()
        self.invalidate_account_cache()
        logger.info(f"Schwab: cancelled order {order_id}")
        return {}

    def cancel_all(self) -> None:
        """
        Cancel all open/working orders.
        Schwab has no bulk-cancel endpoint; iterates over get_open_orders().
        """
        try:
            orders = self.get_open_orders()
        except Exception as e:
            logger.error(f"Schwab cancel_all: get_open_orders failed: {e}")
            return

        cancelled = failed = 0
        for order in orders:
            oid = str(order.get("orderId", ""))
            if not oid:
                continue
            try:
                self.cancel_order(oid)
                cancelled += 1
            except Exception as e:
                logger.warning(f"Schwab cancel_order({oid}) failed: {e}")
                failed += 1

        logger.info(
            f"Schwab cancel_all: {cancelled} cancelled, {failed} failed "
            f"({len(orders)} open orders found)"
        )

    def close_position(self, symbol: str, qty: Optional[float] = None) -> dict:
        """
        Flatten an open position with a market order.
        If qty is None, the full position is closed.
        """
        positions = self.get_positions()
        pos_map = {p["symbol"]: p for p in positions}

        if symbol not in pos_map:
            logger.warning(f"Schwab close_position: no open position for {symbol}")
            return {"id": "", "status": "no_position", "filled_qty": 0,
                    "filled_avg_price": 0.0}

        pos = pos_map[symbol]
        close_qty = int(abs(qty if qty is not None else pos["qty"]))
        if close_qty == 0:
            logger.warning(f"Schwab close_position: resolved qty=0 for {symbol}")
            return {"id": "", "status": "zero_qty", "filled_qty": 0,
                    "filled_avg_price": 0.0}

        close_side = "sell" if pos["side"] == "long" else "buy"
        result = self.place_market_order(symbol, close_qty, close_side)
        logger.info(
            f"Schwab close_position: {close_side.upper()} {close_qty} {symbol} -> {result['id']}"
        )
        return result

    # ── Forex ─────────────────────────────────────────────────────────────────

    def place_forex_order(self, instrument: str, units: float, side: str,
                          stop_loss: Optional[float] = None,
                          take_profit: Optional[float] = None) -> dict:
        """
        NOT SUPPORTED -- Schwab does not offer FX spot trading.
        Use OANDABroker (forex_broker.py) for the Forex layer.
        """
        raise NotImplementedError(
            "SchwabBroker does not support FX spot orders. "
            "Use OANDABroker (forex_broker.py) for the Forex layer."
        )

    def get_forex_price(self, instrument: str) -> dict:
        """
        Return {instrument, bid, ask, mid} via Schwab's quote endpoint.
        Works for any Schwab-listed symbol; FX pairs may not be available.
        """
        q = self.get_quote(instrument)
        bid = q.get("bid", 0.0)
        ask = q.get("ask", 0.0)
        mid = round((bid + ask) / 2.0, 5) if (bid or ask) else q.get("last", 0.0)
        return {"instrument": instrument, "bid": bid, "ask": ask, "mid": mid}

    # ── Market data ───────────────────────────────────────────────────────────

    def get_quotes(self, symbols: list) -> dict:
        """
        Return {symbol: {bid, ask, last, volume}} for each requested symbol.
        Uses GET /marketdata/v1/quotes?symbols=SYM1,SYM2,...
        """
        resp = self._schwab_get(
            f"{self.MARKETDATA_URL}/quotes",
            action=f"get_quotes({symbols})",
            params={"symbols": ",".join(symbols), "fields": "quote"},
            timeout=10,
        )
        self._raise_schwab(resp, f"get_quotes({symbols})")
        result = {}
        for sym, data in resp.json().items():
            q = data.get("quote", {})
            result[sym] = {
                "bid":    float(q.get("bidPrice", 0.0)),
                "ask":    float(q.get("askPrice", 0.0)),
                "last":   float(q.get("lastPrice") or q.get("mark", 0.0)),
                "volume": int(q.get("totalVolume", 0)),
            }
        return result

    def get_quote(self, symbol: str) -> dict:
        """Return {bid, ask, last, volume} for a single symbol."""
        return self.get_quotes([symbol]).get(
            symbol, {"bid": 0.0, "ask": 0.0, "last": 0.0, "volume": 0}
        )

    def get_candles(self, instrument: str, period_type: str = "day",
                    period: int = 1, frequency_type: str = "minute",
                    frequency: int = 5):
        """
        Fetch OHLCV price history via Schwab's pricehistory endpoint.
        Returns a pd.DataFrame: time, open, high, low, close, volume.
        time is UTC-aware datetime (Schwab returns Unix milliseconds).

        Args:
            instrument:     Ticker symbol, e.g. 'AAPL'
            period_type:    'day' | 'month' | 'year' | 'ytd'
            period:         Number of period_type units to return
            frequency_type: 'minute' | 'daily' | 'weekly' | 'monthly'
            frequency:      Bars per frequency_type unit (e.g. 5 for 5-min bars)
        """
        import pandas as pd

        resp = self._schwab_get(
            f"{self.MARKETDATA_URL}/pricehistory",
            action=f"get_candles({instrument})",
            params={
                "symbol":        instrument,
                "periodType":    period_type,
                "period":        period,
                "frequencyType": frequency_type,
                "frequency":     frequency,
            },
            timeout=20,
        )
        self._raise_schwab(resp, f"get_candles({instrument})")
        candles = resp.json().get("candles", []) or []

        if not candles:
            return pd.DataFrame(
                columns=["time", "open", "high", "low", "close", "volume"]
            )

        df = pd.DataFrame(candles)
        df["time"] = pd.to_datetime(df["datetime"], unit="ms", utc=True)
        return df[["time", "open", "high", "low", "close", "volume"]].reset_index(drop=True)

    # ── OCO / trailing / qty-available ─────────────────────────────────────

    def submit_oco_order(self, symbol: str, qty: int, side: str,
                         stop_price: float, limit_price: float,
                         time_in_force: str = "gtc") -> dict:
        """
        Submit an OCO (one-cancels-other) order: a stop-loss leg and a
        take-profit (limit) leg that share the position's qty reservation.

        Returns: {id, status, stop_leg_id, limit_id} — compatible with
        AlpacaBroker.submit_oco_order.
        """
        instruction = "SELL" if side.lower() in ("sell", "short") else "BUY"
        sl_leg = {
            "orderStrategyType": "SINGLE",
            "orderType":         "STOP",
            "session":           "NORMAL",
            "duration":          "GOOD_TILL_CANCEL",
            "stopPrice":         round(float(stop_price), 2),
            "orderLegCollection": [self._equity_leg(symbol, qty, instruction)],
        }
        tp_leg = {
            "orderStrategyType": "SINGLE",
            "orderType":         "LIMIT",
            "session":           "NORMAL",
            "duration":          "GOOD_TILL_CANCEL",
            "price":             round(float(limit_price), 2),
            "orderLegCollection": [self._equity_leg(symbol, qty, instruction)],
        }
        body = {
            "orderStrategyType":    "OCO",
            "childOrderStrategies": [sl_leg, tp_leg],
        }
        resp = self._schwab_post(
            f"{self.TRADER_URL}/accounts/{self._account_hash}/orders",
            action=f"submit_oco_order {symbol}",
            json=body,
            timeout=10,
        )
        self._raise_schwab(resp, f"submit_oco_order {symbol}")
        parent_id = self._extract_order_id(resp)
        logger.info(
            f"Schwab OCO: {side.upper()} {qty} {symbol} "
            f"stop={stop_price} tp={limit_price} -> {parent_id}"
        )
        return {
            "id":          parent_id,
            "limit_id":    parent_id,
            "stop_leg_id": parent_id,
            "status":      "pending",
        }

    def place_trailing_stop_order(self, symbol: str, qty: int, side: str,
                                  trail_offset: float,
                                  trail_type: str = "percent") -> dict:
        """
        Trailing-stop order.  Schwab supports both dollar and percentage offsets.

        Args:
            trail_offset: The offset value (e.g. 2.0 for 2% or $2).
            trail_type:   'percent' or 'dollar'.
        """
        instruction = "SELL" if side.lower() in ("sell", "short") else "BUY"
        body = {
            "orderType":          "TRAILING_STOP",
            "session":            "NORMAL",
            "duration":           "GOOD_TILL_CANCEL",
            "orderStrategyType":  "SINGLE",
            "orderLegCollection": [self._equity_leg(symbol, qty, instruction)],
            "stopPriceLinkBasis": "MARK",
            "stopPriceLinkType":  "PERCENT" if trail_type == "percent" else "VALUE",
            "stopPriceOffset":    round(float(trail_offset), 2),
        }
        result = self._submit_order(body)
        logger.info(
            f"Schwab trailing stop: {side.upper()} {qty} {symbol} "
            f"trail={trail_offset} ({trail_type}) -> {result['id']}"
        )
        return result

    def wait_for_qty_available(self, symbol: str, max_wait: float = 5.0,
                               poll_interval: float = 0.4) -> bool:
        """
        Poll until the symbol has no working orders holding its qty.
        Schwab has no 'qty_available' field, so we poll open orders for the
        symbol instead.  Returns True once clear, False on timeout.
        """
        deadline = time.monotonic() + max_wait
        while time.monotonic() < deadline:
            try:
                orders = self.get_open_orders()
                blocking = [
                    o for o in orders
                    if any(
                        leg.get("instrument", {}).get("symbol") == symbol
                        for leg in o.get("orderLegCollection", [])
                    )
                ]
                if not blocking:
                    return True
            except Exception:
                pass
            time.sleep(poll_interval)
        return False

    # ── Options ──────────────────────────────────────────────────────────────

    def get_option_contracts(self, underlying: str, option_type: str,
                             min_strike: float, max_strike: float,
                             min_expiry: str, max_expiry: str,
                             limit: int = 100) -> list:
        """
        Look up tradable option contracts via Schwab's chains endpoint.
        Returns a list of dicts compatible with AlpacaBroker.get_option_contracts.

        Each dict: {symbol (OCC), underlying_symbol, type, strike_price,
                     expiration_date, status}
        """
        params = {
            "symbol":      underlying,
            "contractType": option_type.upper(),  # CALL | PUT
            "strike":       f"{min_strike}",
            "strikeCount":  50,
            "range":        "ALL",
            "fromDate":     min_expiry,
            "toDate":       max_expiry,
        }
        resp = self._schwab_get(
            f"{self.MARKETDATA_URL}/chains",
            action=f"get_option_contracts {underlying}",
            params=params,
            timeout=15,
        )
        self._raise_schwab(resp, f"get_option_contracts {underlying}")

        contracts = []
        data = resp.json()
        map_key = "putExpDateMap" if option_type.upper() == "PUT" else "callExpDateMap"
        exp_map = data.get(map_key, {})

        for exp_date_str, strikes in exp_map.items():
            for strike_str, chain_list in strikes.items():
                for c in chain_list:
                    strike_val = float(c.get("strikePrice", 0))
                    if strike_val < min_strike or strike_val > max_strike:
                        continue
                    contracts.append({
                        "symbol":            c.get("symbol", ""),
                        "underlying_symbol": underlying,
                        "type":              option_type.lower(),
                        "strike_price":      strike_val,
                        "expiration_date":   c.get("expirationDate", ""),
                        "status":            "active",
                        "bid":               float(c.get("bid", 0)),
                        "ask":               float(c.get("ask", 0)),
                        "last":              float(c.get("last", 0)),
                        "open_interest":     int(c.get("openInterest", 0)),
                    })
                    if len(contracts) >= limit:
                        return contracts
        return contracts

    def submit_options_order(self, occ_symbol: str, qty: int, side: str,
                             order_type: str = "market",
                             time_in_force: str = "day",
                             limit_price: Optional[float] = None) -> dict:
        """
        Submit an options order via Schwab.
        occ_symbol: standard OCC symbol (e.g. 'AAPL  260717P00200000')
        side: 'buy' → BUY_TO_OPEN, 'sell' → SELL_TO_CLOSE
        """
        _side_map = {
            "buy":            "BUY_TO_OPEN",
            "buy_to_open":    "BUY_TO_OPEN",
            "buy_to_close":   "BUY_TO_CLOSE",
            "sell":           "SELL_TO_CLOSE",
            "sell_to_close":  "SELL_TO_CLOSE",
            "sell_to_open":   "SELL_TO_OPEN",
        }
        instruction = _side_map.get(side.lower(), side.upper())
        _type_map = {"market": "MARKET", "limit": "LIMIT"}
        schwab_type = _type_map.get(order_type.lower(), order_type.upper())
        _tif_map = {"day": "DAY", "gtc": "GOOD_TILL_CANCEL"}
        duration = _tif_map.get(time_in_force.lower(), time_in_force.upper())

        body = {
            "orderType":          schwab_type,
            "session":            "NORMAL",
            "duration":           duration,
            "orderStrategyType":  "SINGLE",
            "orderLegCollection": [{
                "instruction": instruction,
                "quantity":    qty,
                "instrument":  {
                    "symbol":    occ_symbol.strip(),
                    "assetType": "OPTION",
                },
            }],
        }
        if schwab_type == "LIMIT":
            if limit_price is None:
                raise ValueError("limit_price required for limit option orders")
            body["price"] = round(float(limit_price), 2)

        result = self._submit_order(body)
        logger.info(
            f"Schwab option: {instruction} {qty} {occ_symbol} ({order_type}) -> {result['id']}"
        )
        return result

    # ── Futures ──────────────────────────────────────────────────────────────

    # Schwab futures symbol format: same slash-prefixed roots used in
    # thinkorswim (e.g. /GCQ26, /ESU26, /CLN26, /6JU26, /6SU26).
    # Month codes: F=Jan G=Feb H=Mar J=Apr K=May M=Jun
    #              N=Jul Q=Aug U=Sep V=Oct X=Nov Z=Dec
    # assetType = "FUTURE" in the orderLegCollection.

    FUTURES_MULTIPLIERS = {
        "/GC": 100,    "/MGC": 10,     # gold
        "/CL": 1000,   "/MCL": 100,    # crude oil
        "/ES": 50,     "/MES": 5,      # S&P 500 E-mini / micro
        "/NQ": 20,     "/MNQ": 2,      # Nasdaq E-mini / micro
        "/6J": 12_500_000,              # Japanese yen
        "/6S": 125_000,                 # Swiss franc
    }

    @staticmethod
    def _futures_leg(symbol: str, qty: int, instruction: str) -> dict:
        """Build a single orderLegCollection entry for a futures order."""
        return {
            "instruction": instruction.upper(),
            "quantity":    qty,
            "instrument":  {"symbol": symbol, "assetType": "FUTURE"},
        }

    def place_futures_order(self, symbol: str, qty: int, side: str,
                            order_type: str = "market",
                            limit_price: Optional[float] = None,
                            stop_price: Optional[float] = None) -> dict:
        """
        Place a futures order.  symbol must be the full Schwab futures symbol
        including month/year (e.g. '/GCQ26', '/MESU26').

        The Schwab account must have futures trading enabled (separate
        application from equities).
        """
        instruction = "BUY" if side.lower() in ("buy", "long") else "SELL"
        _type_map = {"market": "MARKET", "limit": "LIMIT", "stop": "STOP",
                     "stop_limit": "STOP_LIMIT"}
        schwab_type = _type_map.get(order_type.lower(), order_type.upper())

        body = {
            "orderType":          schwab_type,
            "session":            "NORMAL",
            "duration":           "DAY",
            "orderStrategyType":  "SINGLE",
            "orderLegCollection": [self._futures_leg(symbol, qty, instruction)],
        }
        if schwab_type in ("LIMIT", "STOP_LIMIT") and limit_price is not None:
            body["price"] = round(float(limit_price), 2)
        if schwab_type in ("STOP", "STOP_LIMIT") and stop_price is not None:
            body["stopPrice"] = round(float(stop_price), 2)

        result = self._submit_order(body)
        logger.info(
            f"Schwab futures: {side.upper()} {qty} {symbol} ({order_type}) -> {result['id']}"
        )
        return result

    def place_futures_bracket_order(self, symbol: str, qty: int, side: str,
                                    stop_loss: float,
                                    take_profit: float) -> dict:
        """
        TRIGGER + OCO bracket for a futures position.
        Same structure as the equity bracket but with assetType FUTURE.
        """
        is_long     = side.lower() in ("buy", "long")
        entry_instr = "BUY"  if is_long else "SELL"
        exit_instr  = "SELL" if is_long else "BUY"

        sl_leg = {
            "orderStrategyType":  "SINGLE",
            "orderType":          "STOP",
            "session":            "NORMAL",
            "duration":           "GOOD_TILL_CANCEL",
            "stopPrice":          round(float(stop_loss), 2),
            "orderLegCollection": [self._futures_leg(symbol, qty, exit_instr)],
        }
        tp_leg = {
            "orderStrategyType":  "SINGLE",
            "orderType":          "LIMIT",
            "session":            "NORMAL",
            "duration":           "GOOD_TILL_CANCEL",
            "price":              round(float(take_profit), 2),
            "orderLegCollection": [self._futures_leg(symbol, qty, exit_instr)],
        }
        body = {
            "orderStrategyType":  "TRIGGER",
            "session":            "NORMAL",
            "duration":           "DAY",
            "orderType":          "MARKET",
            "orderLegCollection": [self._futures_leg(symbol, qty, entry_instr)],
            "childOrderStrategies": [{
                "orderStrategyType":    "OCO",
                "childOrderStrategies": [sl_leg, tp_leg],
            }],
        }
        result = self._submit_order(body)
        logger.info(
            f"Schwab futures bracket: {side.upper()} {qty} {symbol} "
            f"stop={stop_loss} tp={take_profit} -> {result['id']}"
        )
        return result

    # ── AlpacaBroker-compatible aliases ───────────────────────────────────────
    # swing_trading_bot_v2.py guards these with hasattr() before calling, so
    # they degrade gracefully when absent -- but providing them enables full
    # stop/trail management on Schwab paper.

    def cancel_order_by_id(self, order_id: str) -> None:
        """Alias for cancel_order -- compatible with AlpacaBroker.cancel_order_by_id."""
        self.cancel_order(order_id)

    def submit_stop_order(self, symbol: str, qty: int, side: str,
                          stop_price: float, time_in_force: str = "gtc") -> dict:
        """Alias for place_stop_order -- compatible with AlpacaBroker.submit_stop_order."""
        return self.place_stop_order(symbol, qty, side, stop_price)

    def get_filled_orders(self) -> list:
        """
        Return recently filled orders (last ~7 days).
        Compatible with AlpacaBroker.get_filled_orders.
        """
        from datetime import timezone, timedelta
        from datetime import datetime as _dt
        try:
            now = _dt.now(timezone.utc)
            # Use real date arithmetic. The old `now.replace(day=max(1, now.day-7))`
            # clamped the start to day 1 of the current month, so during the first
            # 7 days of every month the window collapsed to a few days (or zero on
            # the 1st) — under-reporting recent fills. Schwab accepts cross-month
            # ISO timestamps, so subtracting a timedelta is both correct and safe.
            from_time = (now - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
            to_time   = now.strftime("%Y-%m-%dT%H:%M:%S.000Z")
            resp = self._schwab_get(
                f"{self.TRADER_URL}/accounts/{self._account_hash}/orders",
                action="get_filled_orders",
                params={
                    "status":          "FILLED",
                    "fromEnteredTime": from_time,
                    "toEnteredTime":   to_time,
                },
                timeout=10,
            )
            if resp.ok:
                return resp.json() or []
        except Exception as e:
            logger.warning(f"Schwab get_filled_orders error: {e}")
        return []


# ── Factory ───────────────────────────────────────────────────────────────────
def get_broker(starting_equity: float = 10_000.0):
    """
    Return the broker instance selected by config.BROKER_MODE.

    Modes:
      BACKTEST     -> SimBroker    (in-memory, no network)
      PAPER        -> AlpacaBroker (Alpaca paper endpoint)
      SCHWAB_PAPER -> SchwabBroker (Schwab paperMoney / thinkorswim practice)
      LIVE         -> SchwabBroker (Schwab live account -- REAL MONEY)
    """
    mode = getattr(config, "BROKER_MODE", BrokerMode.PAPER)
    logger.info(f"Broker mode: {mode}")
    if mode == BrokerMode.BACKTEST:
        return SimBroker(starting_equity)
    if mode == BrokerMode.PAPER:
        return AlpacaBroker()
    if mode == BrokerMode.SCHWAB_PAPER:
        return SchwabBroker(practice=True)
    if mode == BrokerMode.LIVE:
        return SchwabBroker(practice=False)
    logger.warning(f"Unknown BROKER_MODE '{mode}' -- defaulting to SimBroker.")
    return SimBroker(starting_equity)
