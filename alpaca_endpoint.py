"""
alpaca_endpoint.py — Safe Alpaca REST base-URL resolver for coordinator scripts.

Single source of truth for choosing the Alpaca paper vs. live endpoint. Mirrors
the SchwabBroker double-guard (broker.py): the LIVE (real-money) endpoint is
selected ONLY when BOTH config.BROKER_MODE == "LIVE" AND config.TRADING_MODE ==
"LIVE". If either is not "LIVE", the paper endpoint is forced and a warning is
logged, so a misconfigured BROKER_MODE can never silently escalate a coordinator
execution script to real-money orders.

Usage in any _ddog_put_*/_exec_*/_close_*/_coordinator_* script:

    from alpaca_endpoint import resolve_alpaca_base, assert_live_order_path
    BASE = resolve_alpaca_base()
    ...
    assert_live_order_path(BASE)   # immediately before placing/cancelling orders
"""

import logging

import config

logger = logging.getLogger(__name__)

PAPER_BASE = "https://paper-api.alpaca.markets"
LIVE_BASE  = "https://api.alpaca.markets"


def is_live() -> bool:
    """True only when BOTH BROKER_MODE and TRADING_MODE are explicitly 'LIVE'."""
    broker_mode  = getattr(config, "BROKER_MODE", "PAPER")
    trading_mode = getattr(config, "TRADING_MODE", "PAPER")
    return broker_mode == "LIVE" and trading_mode == "LIVE"


def resolve_alpaca_base() -> str:
    """
    Return the Alpaca REST base URL.

    Defaults to the paper endpoint unless the full double-guard passes
    (BROKER_MODE == "LIVE" AND TRADING_MODE == "LIVE"). When BROKER_MODE asks
    for LIVE but TRADING_MODE has not also opted in, the paper endpoint is forced
    and a warning is logged — this is the exact misconfiguration the guard exists
    to neutralize.
    """
    broker_mode  = getattr(config, "BROKER_MODE", "PAPER")
    trading_mode = getattr(config, "TRADING_MODE", "PAPER")
    if broker_mode == "LIVE" and trading_mode == "LIVE":
        return LIVE_BASE
    if broker_mode == "LIVE" and trading_mode != "LIVE":
        logger.warning(
            "BROKER_MODE=LIVE but TRADING_MODE=%s -- forcing Alpaca PAPER "
            "endpoint. Real-money routing requires TRADING_MODE == 'LIVE'.",
            trading_mode,
        )
    return PAPER_BASE


def assert_live_order_path(base: str) -> None:
    """
    Pre-flight guard for any code path that will place or cancel orders.

    No-op for the paper endpoint. For the live endpoint it hard-asserts that
    TRADING_MODE is explicitly 'LIVE' — a final belt-and-suspenders check so a
    real-money order can never be sent without an explicit TRADING_MODE opt-in,
    even if the base URL were resolved by some other path.
    """
    if base == LIVE_BASE:
        assert getattr(config, "TRADING_MODE", "") == "LIVE", \
            "TRADING_MODE safety check failed"
