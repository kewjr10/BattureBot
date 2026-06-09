"""
tests/test_schwab_broker.py -- Unit tests for SchwabBroker.

All tests use mocked responses; no real network calls are made.

Isolation strategy
------------------
test_batturebot.py (collected first alphabetically) installs its own config
stub via sys.modules["config"] = ... before broker is imported, so by the time
pytest collects this file the broker module is already live with a config object
that has NO SCHWAB_PAPER_ACCOUNT_HASH attribute.

To be safe across all collection orderings:
  - The sb() fixture monkeypatches broker.config and broker.SchwabTokenManager
    directly on the already-imported module, so every test gets correct values
    regardless of collection order.
  - Construction tests that don't use sb() carry their own monkeypatch calls.
"""

from __future__ import annotations

import sys
import types
from unittest.mock import MagicMock, patch
import pytest
import pandas as pd


# ---------------------------------------------------------------------------
# Pre-import stubs (effective when this file is collected FIRST)
# ---------------------------------------------------------------------------
if "config" not in sys.modules:
    _config_stub = types.SimpleNamespace(
        SCHWAB_CLIENT_ID          = "test-client-id",
        SCHWAB_CLIENT_SECRET      = "test-client-secret",
        SCHWAB_ACCOUNT_ID         = "live-hash-xxxx",
        SCHWAB_PAPER_ACCOUNT_HASH = "paper-hash-yyyy",
        TRADING_MODE              = "PAPER",
        EXPECTED_ACCOUNT_SUFFIX   = "",
        BROKER_MODE               = "SCHWAB_PAPER",
        ALPACA_API_KEY            = "",
        ALPACA_SECRET_KEY         = "",
        ANTHROPIC_API_KEY         = "",
        MACRO_RISK_HALT           = 65,
        MACRO_RISK_CLOSE          = 85,
        DRY_RUN                   = True,
        WATCHLIST                 = None,
    )
    sys.modules["config"] = _config_stub

if "schwab_auth" not in sys.modules:
    _auth_stub = types.ModuleType("schwab_auth")
    class _FakeTokenManagerStub:
        def __init__(self, *a, **kw): pass
        def get_access_token(self): return "fake-bearer-token"
    _auth_stub.SchwabTokenManager = _FakeTokenManagerStub
    sys.modules["schwab_auth"] = _auth_stub

import broker
from broker import SchwabBroker, BrokerMode, get_broker


# ---------------------------------------------------------------------------
# Fake token manager (used for monkeypatching)
# ---------------------------------------------------------------------------

class _FakeTokenManager:
    def __init__(self, *a, **kw):
        pass
    def get_access_token(self):
        return "fake-bearer-token"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _mock_resp(status_code: int = 200, json_data=None, headers=None) -> MagicMock:
    """Build a MagicMock that looks like a requests.Response."""
    resp = MagicMock()
    resp.status_code = status_code
    resp.ok = (200 <= status_code < 300)
    resp.headers = headers or {}
    if json_data is not None:
        resp.json.return_value = json_data
    else:
        resp.json.side_effect = ValueError("no body")
    resp.text = str(json_data)
    return resp


def _order_created(order_id: str = "99887766") -> MagicMock:
    """201 Created with Location header (Schwab order placement)."""
    return _mock_resp(
        status_code=201,
        json_data={},
        headers={"Location": (
            f"https://api.schwabapi.com/trader/v1/accounts/paper-hash-yyyy/orders/{order_id}"
        )},
    )


def _patch_broker_deps(monkeypatch):
    """
    Ensure broker.config has the attributes SchwabBroker.__init__ needs and
    that SchwabTokenManager is replaced with the fake (no file I/O).
    Called from every fixture/test that constructs a SchwabBroker.
    """
    monkeypatch.setattr(broker.config, "SCHWAB_PAPER_ACCOUNT_HASH", "paper-hash-yyyy",
                        raising=False)
    monkeypatch.setattr(broker.config, "SCHWAB_CLIENT_ID",     "test-id",      raising=False)
    monkeypatch.setattr(broker.config, "SCHWAB_CLIENT_SECRET", "test-secret",  raising=False)
    monkeypatch.setattr(broker.config, "SCHWAB_ACCOUNT_ID",    "live-hash-xxxx", raising=False)
    monkeypatch.setattr(broker.config, "TRADING_MODE",         "PAPER",        raising=False)
    monkeypatch.setattr(broker.config, "EXPECTED_ACCOUNT_SUFFIX", "",          raising=False)
    monkeypatch.setattr(broker.config, "BROKER_MODE",          "SCHWAB_PAPER", raising=False)
    monkeypatch.setattr(broker, "SchwabTokenManager", _FakeTokenManager)


# ---------------------------------------------------------------------------
# Core fixture
# ---------------------------------------------------------------------------

@pytest.fixture
def sb(monkeypatch):
    """
    Yield {broker, get, post, delete}.

    broker — SchwabBroker(practice=True), connected=True after __init__
    get    — mock for requests.get
    post   — mock for requests.post
    delete — mock for requests.delete

    The __init__ connectivity check (get_account) is pre-answered with a
    minimal account response so the broker connects cleanly.
    """
    _patch_broker_deps(monkeypatch)

    acct_resp = _mock_resp(200, {
        "securitiesAccount": {
            "currentBalances": {
                "equity":       100_000.0,
                "cashBalance":   25_000.0,
                "buyingPower":   75_000.0,
            }
        }
    })

    mock_get    = MagicMock(return_value=acct_resp)
    mock_post   = MagicMock()
    mock_delete = MagicMock()

    with patch.object(broker.requests, "get",    mock_get), \
         patch.object(broker.requests, "post",   mock_post), \
         patch.object(broker.requests, "delete", mock_delete):

        b = SchwabBroker(practice=True)
        assert b.connected, "fixture sanity: broker should be connected"

        # Reset call history so individual tests start clean
        mock_get.reset_mock()

        yield {"broker": b, "get": mock_get, "post": mock_post, "delete": mock_delete}


# ===========================================================================
# 1. Construction
# ===========================================================================

class TestConstruction:

    def test_practice_true_connects_with_paper_hash(self, sb):
        assert sb["broker"]._account_hash == "paper-hash-yyyy"
        assert sb["broker"]._practice is True

    def test_equity_set_from_init_account_call(self, sb):
        assert sb["broker"].equity == pytest.approx(100_000.0)

    def test_missing_paper_hash_raises(self, monkeypatch):
        _patch_broker_deps(monkeypatch)
        monkeypatch.setattr(broker.config, "SCHWAB_PAPER_ACCOUNT_HASH", "", raising=False)
        with pytest.raises(RuntimeError, match="SCHWAB_PAPER_ACCOUNT_HASH"):
            SchwabBroker(practice=True)

    def test_practice_false_without_live_mode_raises(self, monkeypatch):
        _patch_broker_deps(monkeypatch)
        monkeypatch.setattr(broker.config, "TRADING_MODE", "PAPER", raising=False)
        with pytest.raises(RuntimeError, match="TRADING_MODE"):
            SchwabBroker(practice=False)

    def test_connectivity_failure_does_not_crash_init(self, monkeypatch):
        """If the connectivity check fails, connected=False but no exception."""
        _patch_broker_deps(monkeypatch)
        monkeypatch.setattr(
            broker.requests, "get",
            MagicMock(side_effect=ConnectionError("network down"))
        )
        b = SchwabBroker(practice=True)
        assert b.connected is False
        assert b.equity == 0.0


# ===========================================================================
# 2. Account
# ===========================================================================

class TestGetAccount:

    def test_returns_equity_cash_buying_power(self, sb):
        sb["get"].return_value = _mock_resp(200, {
            "securitiesAccount": {
                "currentBalances": {
                    "equity":       123_456.78,
                    "cashBalance":   30_000.00,
                    "buyingPower":   90_000.00,
                }
            }
        })
        acct = sb["broker"].get_account()
        assert acct["equity"]       == pytest.approx(123_456.78)
        assert acct["cash"]         == pytest.approx(30_000.00)
        assert acct["buying_power"] == pytest.approx(90_000.00)

    def test_http_error_raises(self, sb):
        sb["get"].return_value = _mock_resp(401, {"error": "Unauthorized"})
        with pytest.raises(Exception, match="401"):
            sb["broker"].get_account()


class TestGetPositions:

    _POSITIONS_RESP = {
        "securitiesAccount": {
            "positions": [
                {
                    "instrument":           {"symbol": "AAPL", "assetType": "EQUITY"},
                    "longQuantity":          10,
                    "shortQuantity":          0,
                    "averagePrice":          150.0,
                    "currentDayProfitLoss":  500.0,
                },
                {
                    "instrument":           {"symbol": "MSFT", "assetType": "EQUITY"},
                    "longQuantity":           0,
                    "shortQuantity":          5,
                    "averagePrice":          300.0,
                    "currentDayProfitLoss": -200.0,
                },
            ]
        }
    }

    def test_returns_list_of_dicts(self, sb):
        sb["get"].return_value = _mock_resp(200, self._POSITIONS_RESP)
        assert len(sb["broker"].get_positions()) == 2

    def test_long_position_normalised(self, sb):
        sb["get"].return_value = _mock_resp(200, self._POSITIONS_RESP)
        aapl = next(p for p in sb["broker"].get_positions() if p["symbol"] == "AAPL")
        assert aapl["qty"]             == pytest.approx(10)
        assert aapl["side"]            == "long"
        assert aapl["avg_entry_price"] == pytest.approx(150.0)
        assert aapl["unrealized_pl"]   == pytest.approx(500.0)
        assert aapl["asset_type"]      == "EQUITY"

    def test_short_position_normalised(self, sb):
        sb["get"].return_value = _mock_resp(200, self._POSITIONS_RESP)
        msft = next(p for p in sb["broker"].get_positions() if p["symbol"] == "MSFT")
        assert msft["qty"]  == pytest.approx(-5)
        assert msft["side"] == "short"

    def test_empty_positions_returns_empty_list(self, sb):
        sb["get"].return_value = _mock_resp(200, {"securitiesAccount": {}})
        assert sb["broker"].get_positions() == []

    def test_uses_fields_positions_query_param(self, sb):
        sb["get"].return_value = _mock_resp(200, {"securitiesAccount": {}})
        sb["broker"].get_positions()
        params = sb["get"].call_args[1].get("params", {})
        assert params.get("fields") == "positions"


class TestGetOpenOrders:

    def test_returns_list(self, sb):
        sb["get"].return_value = _mock_resp(200, [{"orderId": "111"}, {"orderId": "222"}])
        assert len(sb["broker"].get_open_orders()) == 2

    def test_empty_response_returns_empty_list(self, sb):
        sb["get"].return_value = _mock_resp(200, [])
        assert sb["broker"].get_open_orders() == []

    def test_passes_working_status_param(self, sb):
        sb["get"].return_value = _mock_resp(200, [])
        sb["broker"].get_open_orders()
        params = sb["get"].call_args[1].get("params", {})
        assert params.get("status") == "WORKING"


# ===========================================================================
# 3. Order placement
# ===========================================================================

class TestPlaceOrder:

    def test_market_order_returns_id(self, sb):
        sb["post"].return_value = _order_created("42001")
        result = sb["broker"].place_order("AAPL", 10, "buy")
        assert result["id"] == "42001"
        assert result["status"] == "pending"

    def test_market_order_body_structure(self, sb):
        sb["post"].return_value = _order_created()
        sb["broker"].place_order("TSLA", 5, "sell")
        body = sb["post"].call_args[1]["json"]
        assert body["orderType"]         == "MARKET"
        assert body["orderStrategyType"] == "SINGLE"
        leg = body["orderLegCollection"][0]
        assert leg["instruction"]             == "SELL"
        assert leg["quantity"]                == 5
        assert leg["instrument"]["symbol"]    == "TSLA"
        assert leg["instrument"]["assetType"] == "EQUITY"

    def test_http_error_raises(self, sb):
        sb["post"].return_value = _mock_resp(400, {"message": "Invalid quantity"})
        with pytest.raises(Exception, match="400"):
            sb["broker"].place_order("AAPL", -1, "buy")


class TestPlaceMarketOrder:

    def test_delegates_to_place_order(self, sb):
        sb["post"].return_value = _order_created("77001")
        result = sb["broker"].place_market_order("NVDA", 3, "buy")
        assert result["id"] == "77001"
        body = sb["post"].call_args[1]["json"]
        assert body["orderType"] == "MARKET"


class TestPlaceLimitOrder:

    def test_limit_price_in_body(self, sb):
        sb["post"].return_value = _order_created("55001")
        sb["broker"].place_limit_order("AAPL", 10, "buy", limit_price=190.50)
        body = sb["post"].call_args[1]["json"]
        assert body["orderType"] == "LIMIT"
        assert body["price"]     == pytest.approx(190.50)

    def test_time_in_force_day(self, sb):
        sb["post"].return_value = _order_created()
        sb["broker"].place_limit_order("AAPL", 10, "buy", limit_price=190.0, time_in_force="day")
        assert sb["post"].call_args[1]["json"]["duration"] == "DAY"

    def test_time_in_force_gtc(self, sb):
        sb["post"].return_value = _order_created()
        sb["broker"].place_limit_order("AAPL", 10, "buy", limit_price=190.0, time_in_force="gtc")
        assert sb["post"].call_args[1]["json"]["duration"] == "GOOD_TILL_CANCEL"

    def test_sell_instruction(self, sb):
        sb["post"].return_value = _order_created()
        sb["broker"].place_limit_order("AAPL", 10, "sell", limit_price=200.0)
        leg = sb["post"].call_args[1]["json"]["orderLegCollection"][0]
        assert leg["instruction"] == "SELL"


class TestPlaceStopOrder:

    def test_stop_price_in_body(self, sb):
        sb["post"].return_value = _order_created("88001")
        sb["broker"].place_stop_order("AAPL", 10, "sell", stop_price=180.0)
        body = sb["post"].call_args[1]["json"]
        assert body["orderType"] == "STOP"
        assert body["stopPrice"] == pytest.approx(180.0)
        assert body["duration"]  == "GOOD_TILL_CANCEL"

    def test_sell_instruction(self, sb):
        sb["post"].return_value = _order_created()
        sb["broker"].place_stop_order("AAPL", 10, "sell", stop_price=180.0)
        leg = sb["post"].call_args[1]["json"]["orderLegCollection"][0]
        assert leg["instruction"] == "SELL"


class TestPlaceBracketOrder:

    def test_returns_order_id(self, sb):
        sb["post"].return_value = _order_created("33001")
        result = sb["broker"].place_bracket_order("AAPL", 10, "buy",
                                                   stop_loss=180.0, take_profit=210.0)
        assert result["id"] == "33001"

    def test_trigger_strategy_type(self, sb):
        sb["post"].return_value = _order_created()
        sb["broker"].place_bracket_order("AAPL", 10, "buy",
                                          stop_loss=180.0, take_profit=210.0)
        body = sb["post"].call_args[1]["json"]
        assert body["orderStrategyType"] == "TRIGGER"
        assert body["orderType"]         == "MARKET"

    def test_entry_leg_buy(self, sb):
        sb["post"].return_value = _order_created()
        sb["broker"].place_bracket_order("AAPL", 10, "buy",
                                          stop_loss=180.0, take_profit=210.0)
        entry = sb["post"].call_args[1]["json"]["orderLegCollection"][0]
        assert entry["instruction"] == "BUY"

    def test_child_oco_has_two_legs(self, sb):
        sb["post"].return_value = _order_created()
        sb["broker"].place_bracket_order("AAPL", 10, "buy",
                                          stop_loss=180.0, take_profit=210.0)
        body = sb["post"].call_args[1]["json"]
        oco  = body["childOrderStrategies"][0]
        assert oco["orderStrategyType"]       == "OCO"
        assert len(oco["childOrderStrategies"]) == 2

    def test_stop_loss_leg_values(self, sb):
        sb["post"].return_value = _order_created()
        sb["broker"].place_bracket_order("AAPL", 10, "buy",
                                          stop_loss=180.0, take_profit=210.0)
        sl = sb["post"].call_args[1]["json"]["childOrderStrategies"][0]["childOrderStrategies"][0]
        assert sl["orderType"] == "STOP"
        assert sl["stopPrice"] == pytest.approx(180.0)
        assert sl["orderLegCollection"][0]["instruction"] == "SELL"

    def test_take_profit_leg_values(self, sb):
        sb["post"].return_value = _order_created()
        sb["broker"].place_bracket_order("AAPL", 10, "buy",
                                          stop_loss=180.0, take_profit=210.0)
        tp = sb["post"].call_args[1]["json"]["childOrderStrategies"][0]["childOrderStrategies"][1]
        assert tp["orderType"] == "LIMIT"
        assert tp["price"]     == pytest.approx(210.0)
        assert tp["orderLegCollection"][0]["instruction"] == "SELL"

    def test_sell_short_entry_uses_correct_instructions(self, sb):
        sb["post"].return_value = _order_created()
        sb["broker"].place_bracket_order("AAPL", 5, "sell",
                                          stop_loss=220.0, take_profit=160.0)
        body = sb["post"].call_args[1]["json"]
        assert body["orderLegCollection"][0]["instruction"] == "SELL_SHORT"
        oco_legs = body["childOrderStrategies"][0]["childOrderStrategies"]
        assert oco_legs[0]["orderLegCollection"][0]["instruction"] == "BUY_TO_COVER"
        assert oco_legs[1]["orderLegCollection"][0]["instruction"] == "BUY_TO_COVER"


# ===========================================================================
# 4. Order management
# ===========================================================================

class TestCancelOrder:

    def test_success_returns_empty_dict(self, sb):
        sb["delete"].return_value = _mock_resp(200, {})
        assert sb["broker"].cancel_order("12345") == {}

    def test_delete_sent_to_correct_url(self, sb):
        sb["delete"].return_value = _mock_resp(200, {})
        sb["broker"].cancel_order("99999")
        url = sb["delete"].call_args[0][0]
        assert "orders/99999" in url

    def test_http_error_raises(self, sb):
        sb["delete"].return_value = _mock_resp(404, {"message": "order not found"})
        with pytest.raises(Exception, match="404"):
            sb["broker"].cancel_order("bad-id")


class TestCancelAll:

    def test_cancels_each_open_order(self, sb):
        sb["get"].return_value    = _mock_resp(200, [{"orderId": "1"}, {"orderId": "2"}, {"orderId": "3"}])
        sb["delete"].return_value = _mock_resp(200, {})
        sb["broker"].cancel_all()
        assert sb["delete"].call_count == 3

    def test_no_open_orders_no_delete_calls(self, sb):
        sb["get"].return_value = _mock_resp(200, [])
        sb["broker"].cancel_all()
        sb["delete"].assert_not_called()

    def test_failed_cancel_does_not_abort_others(self, sb):
        """A single cancel failure must not prevent remaining cancels."""
        sb["get"].return_value = _mock_resp(200, [{"orderId": "aaa"}, {"orderId": "bbb"}])
        # First cancel returns 404 (raises), second returns 200
        sb["delete"].side_effect = [
            _mock_resp(404, {"message": "not found"}),
            _mock_resp(200, {}),
        ]
        sb["broker"].cancel_all()   # must not raise
        assert sb["delete"].call_count == 2


class TestClosePosition:

    _LONG_POS = {
        "securitiesAccount": {
            "positions": [{
                "instrument":           {"symbol": "AAPL", "assetType": "EQUITY"},
                "longQuantity":          20,
                "shortQuantity":           0,
                "averagePrice":          150.0,
                "currentDayProfitLoss":    0.0,
            }]
        }
    }

    def test_close_full_long_position(self, sb):
        sb["get"].return_value  = _mock_resp(200, self._LONG_POS)
        sb["post"].return_value = _order_created("77777")
        result = sb["broker"].close_position("AAPL")
        assert result["id"] == "77777"
        body = sb["post"].call_args[1]["json"]
        assert body["orderLegCollection"][0]["instruction"] == "SELL"
        assert body["orderLegCollection"][0]["quantity"]    == 20

    def test_close_partial_position(self, sb):
        sb["get"].return_value  = _mock_resp(200, self._LONG_POS)
        sb["post"].return_value = _order_created()
        sb["broker"].close_position("AAPL", qty=5)
        body = sb["post"].call_args[1]["json"]
        assert body["orderLegCollection"][0]["quantity"] == 5

    def test_no_position_returns_no_position_status(self, sb):
        sb["get"].return_value = _mock_resp(200, {"securitiesAccount": {"positions": []}})
        result = sb["broker"].close_position("MSFT")
        assert result["status"] == "no_position"
        sb["post"].assert_not_called()


# ===========================================================================
# 5. Market data
# ===========================================================================

_QUOTES_RESP = {
    "AAPL": {
        "quote": {
            "bidPrice":    149.95,
            "askPrice":    150.05,
            "lastPrice":   150.00,
            "totalVolume": 5_000_000,
        }
    },
    "MSFT": {
        "quote": {
            "bidPrice":    299.80,
            "askPrice":    300.20,
            "lastPrice":   300.00,
            "totalVolume": 3_000_000,
        }
    },
}


class TestGetQuotes:

    def test_returns_dict_keyed_by_symbol(self, sb):
        sb["get"].return_value = _mock_resp(200, _QUOTES_RESP)
        result = sb["broker"].get_quotes(["AAPL", "MSFT"])
        assert "AAPL" in result and "MSFT" in result

    def test_quote_fields(self, sb):
        sb["get"].return_value = _mock_resp(200, _QUOTES_RESP)
        q = sb["broker"].get_quotes(["AAPL"])["AAPL"]
        assert q["bid"]    == pytest.approx(149.95)
        assert q["ask"]    == pytest.approx(150.05)
        assert q["last"]   == pytest.approx(150.00)
        assert q["volume"] == 5_000_000

    def test_symbols_joined_in_query_param(self, sb):
        sb["get"].return_value = _mock_resp(200, _QUOTES_RESP)
        sb["broker"].get_quotes(["AAPL", "MSFT"])
        params = sb["get"].call_args[1].get("params", {})
        assert "AAPL" in params["symbols"] and "MSFT" in params["symbols"]

    def test_http_error_raises(self, sb):
        sb["get"].return_value = _mock_resp(400, {"message": "bad symbols"})
        with pytest.raises(Exception, match="400"):
            sb["broker"].get_quotes(["???"])


class TestGetQuote:

    def test_single_symbol(self, sb):
        sb["get"].return_value = _mock_resp(200, {"SPY": _QUOTES_RESP["AAPL"]})
        assert sb["broker"].get_quote("SPY")["bid"] == pytest.approx(149.95)

    def test_missing_symbol_returns_zeros(self, sb):
        sb["get"].return_value = _mock_resp(200, {})
        assert sb["broker"].get_quote("BOGUS") == {"bid": 0.0, "ask": 0.0, "last": 0.0, "volume": 0}


class TestGetCandles:

    _CANDLES = {
        "candles": [
            {"datetime": 1_700_000_000_000, "open": 150.0, "high": 151.0,
             "low": 149.0, "close": 150.5, "volume": 100_000},
            {"datetime": 1_700_000_300_000, "open": 150.5, "high": 152.0,
             "low": 150.0, "close": 151.0, "volume": 120_000},
            {"datetime": 1_700_000_600_000, "open": 151.0, "high": 153.0,
             "low": 150.5, "close": 152.0, "volume":  90_000},
        ]
    }

    def test_returns_dataframe(self, sb):
        sb["get"].return_value = _mock_resp(200, self._CANDLES)
        assert isinstance(sb["broker"].get_candles("AAPL"), pd.DataFrame)

    def test_column_names(self, sb):
        sb["get"].return_value = _mock_resp(200, self._CANDLES)
        assert list(sb["broker"].get_candles("AAPL").columns) == \
               ["time", "open", "high", "low", "close", "volume"]

    def test_row_count(self, sb):
        sb["get"].return_value = _mock_resp(200, self._CANDLES)
        assert len(sb["broker"].get_candles("AAPL")) == 3

    def test_ohlcv_values(self, sb):
        sb["get"].return_value = _mock_resp(200, self._CANDLES)
        df = sb["broker"].get_candles("AAPL")
        assert df["open"].iloc[0]   == pytest.approx(150.0)
        assert df["high"].iloc[0]   == pytest.approx(151.0)
        assert df["low"].iloc[0]    == pytest.approx(149.0)
        assert df["close"].iloc[0]  == pytest.approx(150.5)
        assert df["volume"].iloc[0] == 100_000

    def test_time_column_is_datetime(self, sb):
        sb["get"].return_value = _mock_resp(200, self._CANDLES)
        assert pd.api.types.is_datetime64_any_dtype(sb["broker"].get_candles("AAPL")["time"])

    def test_empty_candles_returns_correct_columns(self, sb):
        sb["get"].return_value = _mock_resp(200, {"candles": []})
        df = sb["broker"].get_candles("AAPL")
        assert list(df.columns) == ["time", "open", "high", "low", "close", "volume"]
        assert len(df) == 0

    def test_query_params_forwarded(self, sb):
        sb["get"].return_value = _mock_resp(200, {"candles": []})
        sb["broker"].get_candles("SPY", period_type="month", period=3,
                                  frequency_type="daily", frequency=1)
        params = sb["get"].call_args[1].get("params", {})
        assert params["symbol"]        == "SPY"
        assert params["periodType"]    == "month"
        assert params["period"]        == 3
        assert params["frequencyType"] == "daily"
        assert params["frequency"]     == 1


class TestGetForexPrice:

    def test_computes_mid_from_bid_ask(self, sb):
        sb["get"].return_value = _mock_resp(200, {
            "EURUSD": {"quote": {
                "bidPrice": 1.0800, "askPrice": 1.0802,
                "lastPrice": 1.0801, "totalVolume": 0,
            }}
        })
        price = sb["broker"].get_forex_price("EURUSD")
        assert price["bid"]        == pytest.approx(1.0800)
        assert price["ask"]        == pytest.approx(1.0802)
        assert price["mid"]        == pytest.approx(1.0801, abs=1e-4)
        assert price["instrument"] == "EURUSD"


# ===========================================================================
# 6. Forex order -> NotImplementedError
# ===========================================================================

class TestPlaceForexOrder:

    def test_raises_not_implemented(self, sb):
        with pytest.raises(NotImplementedError, match="OANDABroker"):
            sb["broker"].place_forex_order("EURUSD", 1000, "buy")


# ===========================================================================
# 7. Factory / BrokerMode
# ===========================================================================

class TestGetBroker:

    def test_schwab_paper_mode_returns_schwab_broker(self, monkeypatch):
        _patch_broker_deps(monkeypatch)
        monkeypatch.setattr(broker.config, "BROKER_MODE", "SCHWAB_PAPER", raising=False)
        with patch.object(broker.requests, "get",
                          return_value=_mock_resp(200, {"securitiesAccount": {
                              "currentBalances": {
                                  "equity": 0.0, "cashBalance": 0.0, "buyingPower": 0.0
                              }
                          }})):
            b = get_broker()
        assert isinstance(b, SchwabBroker)
        assert b._practice is True

    def test_broker_mode_constant_values(self):
        assert BrokerMode.SCHWAB_PAPER == "SCHWAB_PAPER"
        assert BrokerMode.LIVE         == "LIVE"
        assert BrokerMode.PAPER        == "PAPER"
        assert BrokerMode.BACKTEST     == "BACKTEST"


# ===========================================================================
# 8. HTTP error propagation
# ===========================================================================

class TestRaiseSchwab:

    def test_ok_response_does_not_raise(self):
        SchwabBroker._raise_schwab(_mock_resp(200, {}), "test")  # must not raise

    def test_4xx_raises_http_error(self):
        import requests as req_lib
        with pytest.raises(req_lib.HTTPError, match="403"):
            SchwabBroker._raise_schwab(_mock_resp(403, {"message": "Forbidden"}), "test")

    def test_5xx_raises_http_error(self):
        import requests as req_lib
        with pytest.raises(req_lib.HTTPError, match="500"):
            SchwabBroker._raise_schwab(_mock_resp(500, {"message": "ISE"}), "test")

    def test_error_message_includes_action_name(self):
        import requests as req_lib
        with pytest.raises(req_lib.HTTPError, match="cancel_order"):
            SchwabBroker._raise_schwab(_mock_resp(404, {}), "cancel_order")


# ===========================================================================
# 9. _extract_order_id
# ===========================================================================

class TestExtractOrderId:

    def test_extracts_from_location_header(self):
        resp = _mock_resp(201, {}, headers={
            "Location": "https://api.schwabapi.com/trader/v1/accounts/hash/orders/12345"
        })
        assert SchwabBroker._extract_order_id(resp) == "12345"

    def test_falls_back_to_json_body(self):
        resp = _mock_resp(201, {"orderId": "99999"}, headers={})
        assert SchwabBroker._extract_order_id(resp) == "99999"

    def test_returns_empty_string_if_neither_present(self):
        resp = MagicMock()
        resp.headers = {}
        resp.json.side_effect = ValueError("no body")
        assert SchwabBroker._extract_order_id(resp) == ""
