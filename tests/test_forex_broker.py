"""
tests/test_forex_broker.py -- Unit tests for OANDABroker.

All tests use mock responses; no real network calls are made.

Strategy: oandapyV20 is imported normally (library must be installed).
After import, pytest's monkeypatch patches the six module-level endpoint
references inside forex_broker so every API method hits a MagicMock
instead of the real HTTP layer. Credential tests need no patching at
all since the constructor raises before any API call is attempted.
"""

from __future__ import annotations

import pandas as pd
import pytest
from unittest.mock import MagicMock

from oandapyV20.exceptions import V20Error

import forex_broker
from forex_broker import INSTRUMENT_MAP, OANDABroker, OANDAError


# Default fixture data
_DEFAULT_ACCT_RESPONSE = {
    "account": {
        "NAV":             "100000.50",
        "balance":         "99500.00",
        "marginAvailable": "50000.00",
    }
}


# Core fixture

@pytest.fixture
def fx(monkeypatch):
    """
    Yield a dict with keys: broker, client, ep_accounts, ep_instruments,
    ep_orders, ep_positions, ep_pricing.

    Every oandapyV20 endpoint module inside forex_broker is replaced with a
    fresh MagicMock. The AccountDetails endpoint is pre-seeded so the
    connectivity check in __init__ succeeds.

    monkeypatch restores originals automatically after each test.
    """
    mock_client = MagicMock()

    ep_accounts    = MagicMock(name="ep_accounts")
    ep_instruments = MagicMock(name="ep_instruments")
    ep_orders      = MagicMock(name="ep_orders")
    ep_positions   = MagicMock(name="ep_positions")
    ep_pricing     = MagicMock(name="ep_pricing")

    # Seed account endpoint response for __init__ connectivity check
    acct_ep = MagicMock()
    acct_ep.response = _DEFAULT_ACCT_RESPONSE
    ep_accounts.AccountDetails.return_value = acct_ep

    monkeypatch.setattr(forex_broker, "ep_accounts",    ep_accounts)
    monkeypatch.setattr(forex_broker, "ep_instruments", ep_instruments)
    monkeypatch.setattr(forex_broker, "ep_orders",      ep_orders)
    monkeypatch.setattr(forex_broker, "ep_positions",   ep_positions)
    monkeypatch.setattr(forex_broker, "ep_pricing",     ep_pricing)

    mock_oanda = MagicMock()
    mock_oanda.API.return_value = mock_client
    monkeypatch.setattr(forex_broker, "oandapyV20", mock_oanda)

    broker = OANDABroker(api_key="test_key_abc", account_id="001-001-1234567-001")
    assert broker.connected is True, "fixture sanity: broker should connect"

    yield {
        "broker":          broker,
        "client":          mock_client,
        "ep_accounts":     ep_accounts,
        "ep_instruments":  ep_instruments,
        "ep_orders":       ep_orders,
        "ep_positions":    ep_positions,
        "ep_pricing":      ep_pricing,
    }


# 1. lots_to_units / units_to_lots

@pytest.mark.parametrize("lots,expected_units", [
    (0.03, 3),
    (0.10, 10),
    (0.20, 20),
    (0.30, 30),
    (0.50, 50),
    (1.00, 100),
    (0.01, 1),
])
def test_lots_to_units(fx, lots, expected_units):
    assert fx["broker"].lots_to_units(lots) == expected_units


@pytest.mark.parametrize("units,expected_lots", [
    (3,   0.03),
    (10,  0.10),
    (20,  0.20),
    (50,  0.50),
    (100, 1.00),
])
def test_units_to_lots(fx, units, expected_lots):
    assert fx["broker"].units_to_lots(units) == pytest.approx(expected_lots, abs=1e-9)


def test_lots_to_units_returns_int(fx):
    result = fx["broker"].lots_to_units(0.07)
    assert isinstance(result, int)


def test_lots_to_units_round_trip(fx):
    """lots_to_units and units_to_lots must be inverses for whole-unit values."""
    b = fx["broker"]
    for lots in (0.01, 0.03, 0.10, 0.50, 1.00):
        assert b.units_to_lots(b.lots_to_units(lots)) == pytest.approx(lots, abs=1e-9)


# 2. Instrument mapping

def test_instrument_map_xauusd():
    assert INSTRUMENT_MAP["XAUUSD"] == "XAU_USD"


def test_instrument_map_eurusd():
    assert INSTRUMENT_MAP["EURUSD"] == "EUR_USD"


def test_instrument_map_gbpusd():
    assert INSTRUMENT_MAP["GBPUSD"] == "GBP_USD"


def test_instrument_map_usdjpy():
    assert INSTRUMENT_MAP["USDJPY"] == "USD_JPY"


def test_instrument_map_dxy_is_none():
    """DXY is a filter-only signal -- must map to None, not a tradeable instrument."""
    assert INSTRUMENT_MAP["DXY"] is None


def test_resolve_instrument_known_symbols(fx):
    b = fx["broker"]
    assert b._resolve_instrument("XAUUSD") == "XAU_USD"
    assert b._resolve_instrument("EURUSD") == "EUR_USD"
    assert b._resolve_instrument("GBPUSD") == "GBP_USD"
    assert b._resolve_instrument("USDJPY") == "USD_JPY"


def test_resolve_instrument_dxy_raises_not_tradeable(fx):
    with pytest.raises(OANDAError) as exc_info:
        fx["broker"]._resolve_instrument("DXY")
    assert exc_info.value.code == "NOT_TRADEABLE"
    assert "DXY" in str(exc_info.value)


def test_resolve_instrument_already_oanda_format_passes_through(fx):
    """Symbols already in OANDA notation pass through unchanged."""
    b = fx["broker"]
    assert b._resolve_instrument("XAU_USD") == "XAU_USD"
    assert b._resolve_instrument("EUR_GBP") == "EUR_GBP"


# 3. Error handling -- bad / missing credentials

def test_empty_api_key_raises_runtime_error():
    with pytest.raises(RuntimeError, match="human_action_required.md item 15"):
        OANDABroker(api_key="", account_id="001-001-1234567-001")


def test_empty_account_id_raises_runtime_error():
    with pytest.raises(RuntimeError, match="human_action_required.md item 15"):
        OANDABroker(api_key="valid_key_abc123", account_id="")


def test_both_empty_raises_runtime_error():
    with pytest.raises(RuntimeError, match="human_action_required.md item 15"):
        OANDABroker(api_key="", account_id="")


def test_none_credentials_raises_runtime_error(monkeypatch):
    """None creds with an empty config.py fallback must raise RuntimeError."""
    import types
    stub_cfg = types.SimpleNamespace(OANDA_API_KEY="", OANDA_ACCOUNT_ID="")
    monkeypatch.setitem(__import__("sys").modules, "config", stub_cfg)
    with pytest.raises(RuntimeError, match="human_action_required.md item 15"):
        OANDABroker(api_key=None, account_id=None)


def test_practice_false_is_overridden(fx):
    """practice=False must be silently overridden -- broker stays on practice endpoint."""
    assert fx["broker"]._env == "practice"


# 4. Candles DataFrame -- shape and column names

_SAMPLE_CANDLES = [
    {
        "time":   "2024-01-0{}T00:00:00.000000000Z".format(i + 1),
        "mid":    {
            "o": "{}.0".format(2000 + i),
            "h": "{}.0".format(2010 + i),
            "l": "{}.0".format(1990 + i),
            "c": "{}.0".format(2005 + i),
        },
        "volume": 100 + i * 10,
    }
    for i in range(5)
]


def _seed_candles(fx, candles):
    ep = MagicMock()
    ep.response = {"candles": candles}
    fx["ep_instruments"].InstrumentsCandles.return_value = ep


def test_candles_column_names(fx):
    _seed_candles(fx, _SAMPLE_CANDLES)
    df = fx["broker"].get_candles("XAUUSD", granularity="H1", count=5)
    assert list(df.columns) == ["time", "open", "high", "low", "close", "volume"]


def test_candles_row_count(fx):
    _seed_candles(fx, _SAMPLE_CANDLES)
    df = fx["broker"].get_candles("XAUUSD", granularity="H1", count=5)
    assert len(df) == 5


def test_candles_ohlcv_values(fx):
    _seed_candles(fx, _SAMPLE_CANDLES)
    df = fx["broker"].get_candles("XAUUSD", granularity="H1", count=5)
    assert df["open"].iloc[0]   == pytest.approx(2000.0)
    assert df["high"].iloc[0]   == pytest.approx(2010.0)
    assert df["low"].iloc[0]    == pytest.approx(1990.0)
    assert df["close"].iloc[0]  == pytest.approx(2005.0)
    assert df["volume"].iloc[0] == 100


def test_candles_time_column_is_datetime(fx):
    _seed_candles(fx, _SAMPLE_CANDLES)
    df = fx["broker"].get_candles("XAUUSD", granularity="H1", count=5)
    assert pd.api.types.is_datetime64_any_dtype(df["time"])


def test_candles_empty_response_returns_empty_df_with_correct_columns(fx):
    _seed_candles(fx, [])
    df = fx["broker"].get_candles("EURUSD", granularity="D", count=0)
    assert list(df.columns) == ["time", "open", "high", "low", "close", "volume"]
    assert len(df) == 0


def test_candles_translates_xauusd_to_oanda_notation(fx):
    """XAUUSD must be resolved to XAU_USD before the API call is made."""
    _seed_candles(fx, _SAMPLE_CANDLES[:1])
    fx["broker"].get_candles("XAUUSD", granularity="H1", count=1)
    call_args = fx["ep_instruments"].InstrumentsCandles.call_args
    assert call_args[0][0] == "XAU_USD"


# 5. V20Error -> OANDAError conversion

def test_v20error_is_wrapped_as_oanda_error(fx):
    """V20Error from oandapyV20 must surface as OANDAError with code and message."""
    fx["client"].request.side_effect = V20Error(401, "Unauthorized")
    with pytest.raises(OANDAError) as exc_info:
        fx["broker"].get_candles("XAUUSD")
    assert exc_info.value.code == "401"
    assert "Unauthorized" in exc_info.value.message


def test_oanda_error_str_format():
    err = OANDAError("42003", "Instrument not found", context="get_price(XAU_USD)")
    s   = str(err)
    assert "42003"               in s
    assert "Instrument not found" in s
