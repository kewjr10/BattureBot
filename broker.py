"""
broker.py — Broker abstraction layer for the Batture Trading Bot.

BrokerMode selects which backend is used (config.BROKER_MODE):
  BACKTEST → SimBroker    (pure in-memory, no network I/O)
  PAPER    → AlpacaBroker (Alpaca paper-trading endpoint)
  LIVE     → SchwabBroker (Schwab live account — REAL MONEY)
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


# ── Mode constants ────────────────────────────────────────────────────────────
class BrokerMode:
    BACKTEST = "BACKTEST"
    PAPER    = "PAPER"
    LIVE     = "LIVE"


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
        self._headers = {
            "APCA-API-KEY-ID":     getattr(config, "ALPACA_API_KEY",    ""),
            "APCA-API-SECRET-KEY": getattr(config, "ALPACA_SECRET_KEY", ""),
            "Content-Type":        "application/json",
        }
        self.connected = False
        self.equity = 0.0          # Set on successful connect; 0 means not yet synced
        try:
            acct = self.get_account()
            self.connected = True
            self.equity = float(acct.get('equity', 0.0))
            logger.info(f"Alpaca connected — equity: {self.equity}")
        except Exception as e:
            logger.warning(f"Alpaca connectivity check failed (check credentials): {e}")

    def place_order(self, symbol: str, qty: int, side: str, order_type: str = "market") -> dict:
        payload = {
            "symbol":        symbol,
            "qty":           str(qty),
            "side":          side.lower(),
            "type":          order_type.lower(),
            "time_in_force": "gtc",
        }
        resp = requests.post(
            f"{self.BASE_URL}/v2/orders",
            headers=self._headers,
            json=payload,
            timeout=10,
        )
        _raise_alpaca(resp, f"submit order {payload.get('symbol')} {payload.get('type')}")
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
        resp = requests.post(
            f"{self.BASE_URL}/v2/orders",
            headers=self._headers,
            json=payload,
            timeout=10,
        )
        _raise_alpaca(resp, f"place_bracket_order {symbol}")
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
            resp = requests.get(
                f"{self.BASE_URL}/v2/orders",
                headers=self._headers,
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
        resp = requests.get(
            f"{self.BASE_URL}/v2/orders",
            headers=self._headers,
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
        resp = requests.post(
            f"{self.BASE_URL}/v2/orders",
            headers=self._headers,
            json=payload,
            timeout=10,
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
        resp = requests.get(
            f"{self.BASE_URL}/v2/positions",
            headers=self._headers,
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json()

    def get_account(self) -> dict:
        resp = requests.get(
            f"{self.BASE_URL}/v2/account",
            headers=self._headers,
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()
        return {
            "equity":       float(data.get("equity", 0.0)),
            "buying_power": float(data.get("buying_power", 0.0)),
        }

    def cancel_all(self):
        resp = requests.delete(
            f"{self.BASE_URL}/v2/orders",
            headers=self._headers,
            timeout=10,
        )
        if resp.status_code not in (200, 207):
            logger.warning(f"Alpaca cancel_all returned {resp.status_code}")
        else:
            logger.info("Alpaca: all open orders cancelled.")

    def cancel_order_by_id(self, order_id: str) -> None:
        resp = requests.delete(
            f"{self.BASE_URL}/v2/orders/{order_id}",
            headers=self._headers,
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
        resp = requests.post(
            f"{self.BASE_URL}/v2/orders",
            headers=self._headers,
            json=payload,
            timeout=10,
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
        that share the position's qty reservation. This is the correct way
        to add both protection and a profit target to an existing position —
        standalone stop + standalone limit on the same qty conflicts on the
        Alpaca paper "insufficient qty available" check (held_for_orders).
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
        resp = requests.post(
            f"{self.BASE_URL}/v2/orders",
            headers=self._headers,
            json=payload,
            timeout=10,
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
        Alpaca order cancels are ASYNC — a 204 from DELETE only means accepted.
        Returns True if the reservation cleared in time, False on timeout.
        """
        deadline = time.monotonic() + max_wait
        while time.monotonic() < deadline:
            try:
                resp = requests.get(
                    f"{self.BASE_URL}/v2/positions/{symbol}",
                    headers=self._headers,
                    timeout=10,
                )
                if resp.status_code == 404:
                    return True  # no position, nothing to reserve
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
        """
        Look up real, tradable option contracts in a strike/expiry window.
        Returns the raw contract dicts (symbol, strike_price, expiration_date, ...).
        Generated OCC-style symbols based on a target strike will be rejected as
        "asset not found" (422 / code 42210000) when the strike isn't a real
        contract — always resolve through this endpoint first.
        """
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
        resp = requests.get(
            f"{self.BASE_URL}/v2/options/contracts",
            headers=self._headers,
            params=params,
            timeout=10,
        )
        _raise_alpaca(resp, f"get_option_contracts {underlying}")
        return resp.json().get("option_contracts", []) or []

    def submit_options_order(self, occ_symbol: str, qty: int, side: str,
                             order_type: str = "market",
                             time_in_force: str = "day",
                             limit_price: Optional[float] = None) -> dict:
        """Submit an options order. ``limit_price`` is required when
        ``order_type='limit'`` and ignored otherwise. Added to support the
        $0.01 GTC worthless-option sweep (Fix A) from the 2026-05-29 DDOG
        stranded-put postmortem.
        """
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
        resp = requests.post(
            f"{self.BASE_URL}/v2/orders",
            headers=self._headers,
            json=payload,
            timeout=10,
        )
        _raise_alpaca(resp, f"submit_options_order {occ_symbol}")
        data = resp.json()
        return {
            "id":               data.get("id", ""),
            "status":           data.get("status", ""),
            "filled_qty":       int(data.get("filled_qty") or 0),
            "filled_avg_price": float(data.get("filled_avg_price") or 0.0),
        }


# ── SchwabBroker — Schwab live trading ───────────────────────────────────────
class SchwabBroker:
    """
    Schwab live-trading broker. Raises RuntimeError if:
      - config.TRADING_MODE != 'LIVE'
      - config.EXPECTED_ACCOUNT_SUFFIX is set and does not match the account
    """

    TRADER_URL = "https://api.schwabapi.com/trader/v1"

    def __init__(self):
        if getattr(config, "TRADING_MODE", "") != "LIVE":
            raise RuntimeError(
                "SchwabBroker requires config.TRADING_MODE = 'LIVE'. "
                "Set BROKER_MODE='PAPER' or 'BACKTEST' for non-live operation."
            )

        self._token_manager = SchwabTokenManager(
            config.SCHWAB_CLIENT_ID, config.SCHWAB_CLIENT_SECRET
        )
        self._account_id = config.SCHWAB_ACCOUNT_ID

        expected_suffix = getattr(config, "EXPECTED_ACCOUNT_SUFFIX", "")
        if expected_suffix:
            acct_number = self._fetch_account_number()
            tail = acct_number[-4:] if len(acct_number) >= 4 else acct_number
            if not acct_number.endswith(expected_suffix):
                raise RuntimeError(
                    f"Account suffix mismatch: expected …{expected_suffix}, "
                    f"got …{tail}. Aborting for safety."
                )

        logger.warning("*" * 60)
        logger.warning("*** LIVE TRADING ACTIVE — REAL MONEY AT RISK ***")
        logger.warning("*" * 60)

    def _get_headers(self) -> dict:
        token = self._token_manager.get_access_token()
        if not token:
            raise RuntimeError("No valid Schwab access token. Run: python schwab_auth.py")
        return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    def _fetch_account_number(self) -> str:
        try:
            resp = requests.get(
                f"{self.TRADER_URL}/accounts",
                headers=self._get_headers(),
                timeout=10,
            )
            resp.raise_for_status()
            accounts = resp.json()
            if accounts:
                return str(accounts[0].get("accountNumber", ""))
        except Exception as e:
            logger.error(f"SchwabBroker: could not fetch account number: {e}")
        return ""

    def place_order(self, symbol: str, qty: int, side: str, order_type: str = "market") -> dict:
        order = {
            "orderType":          order_type.upper(),
            "session":            "NORMAL",
            "duration":           "DAY",
            "orderStrategyType":  "SINGLE",
            "orderLegCollection": [
                {
                    "instruction": side.upper(),
                    "quantity":    qty,
                    "instrument":  {"symbol": symbol, "assetType": "EQUITY"},
                }
            ],
        }
        try:
            resp = requests.post(
                f"{self.TRADER_URL}/accounts/{self._account_id}/orders",
                headers=self._get_headers(),
                json=order,
                timeout=10,
            )
            if resp.status_code in (200, 201):
                data = resp.json() if resp.content else {}
                logger.info(f"Schwab order placed: {side} {qty} {symbol}")
                return {
                    "id":               str(data.get("orderId", uuid4())),
                    "status":           "filled",
                    "filled_qty":       qty,
                    "filled_avg_price": 0.0,
                }
            logger.error(f"Schwab order failed: {resp.status_code} {resp.text}")
        except Exception as e:
            logger.error(f"Schwab place_order exception: {e}")
        return {"id": "", "status": "rejected", "filled_qty": 0, "filled_avg_price": 0.0}

    def get_positions(self) -> list:
        try:
            resp = requests.get(
                f"{self.TRADER_URL}/accounts/{self._account_id}/positions",
                headers=self._get_headers(),
                timeout=10,
            )
            if resp.status_code == 200:
                return resp.json().get("positions", [])
        except Exception as e:
            logger.error(f"Schwab get_positions error: {e}")
        return []

    def get_account(self) -> dict:
        try:
            resp = requests.get(
                f"{self.TRADER_URL}/accounts/{self._account_id}",
                headers=self._get_headers(),
                timeout=10,
            )
            if resp.status_code == 200:
                balances = (resp.json()
                            .get("securitiesAccount", {})
                            .get("currentBalances", {}))
                return {
                    "equity":       float(balances.get("equity", 0.0)),
                    "buying_power": float(balances.get("buyingPower", 0.0)),
                }
        except Exception as e:
            logger.error(f"Schwab get_account error: {e}")
        return {"equity": 0.0, "buying_power": 0.0}

    def cancel_all(self):
        try:
            resp = requests.delete(
                f"{self.TRADER_URL}/accounts/{self._account_id}/orders",
                headers=self._get_headers(),
                timeout=10,
            )
            if resp.status_code == 200:
                logger.info("Schwab: all open orders cancelled.")
            else:
                logger.warning(f"Schwab cancel_all returned {resp.status_code}")
        except Exception as e:
            logger.error(f"Schwab cancel_all error: {e}")


# ── Factory ───────────────────────────────────────────────────────────────────
def get_broker(starting_equity: float = 10_000.0):
    """Return the broker instance selected by config.BROKER_MODE."""
    mode = getattr(config, "BROKER_MODE", BrokerMode.PAPER)
    logger.info(f"Broker mode: {mode}")
    if mode == BrokerMode.BACKTEST:
        return SimBroker(starting_equity)
    if mode == BrokerMode.PAPER:
        return AlpacaBroker()
    if mode == BrokerMode.LIVE:
        return SchwabBroker()
    logger.warning(f"Unknown BROKER_MODE '{mode}' — defaulting to SimBroker.")
    return SimBroker(starting_equity)
