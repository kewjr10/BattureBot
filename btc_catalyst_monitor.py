"""
btc_catalyst_monitor.py -- BTC spot spike monitor (MONITOR ONLY, never trades).

Pairs with moonshot_layer.CRYPTO_TRADING_RULE. Purpose: watch BTC/USD spot for a
rapid spike that would coincide with a crypto Hormuz-fee-settlement headline
(Iran / Persian Gulf Strait Authority / Trump / China / Tether), so the desk can
trade the short-hold momentum scalp (enter on the spike, exit to fiat same
session -- BTC is down ~37.5% YTD, so the spike is the trade, NOT a directional
hold). USDT is pegged -> no play; BTC only.

This module DOES NOT place, cancel, or size any order. It only fetches spot and
writes a BTC_SPIKE alert to logs/alerts.log (+ logs/btc_catalyst.log) when a move
crosses the threshold. Wiring any execution off these alerts is a NEW order path
and requires coordinator sign-off (see human_action_required.md / agent_moonshot_queue M-004).

Run:
    python btc_catalyst_monitor.py --once     # single sample + spike check (for schtasks)
    python btc_catalyst_monitor.py            # daemon loop (poll every POLL_SECONDS)
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

_REPO_ROOT = Path(__file__).resolve().parent
_LOGS = _REPO_ROOT / "logs"
_LOGS.mkdir(exist_ok=True)
LOG_FILE = _LOGS / "btc_catalyst.log"
ALERTS_LOG = _LOGS / "alerts.log"
STATE_FILE = _REPO_ROOT / "data" / "btc_monitor_state.json"

# Tunables (env-overridable).
SPIKE_PCT      = float(os.getenv("BTC_SPIKE_PCT", "5.0"))       # |move| vs window baseline
WINDOW_SECONDS = int(os.getenv("BTC_SPIKE_WINDOW", "3600"))     # lookback for the baseline
POLL_SECONDS   = int(os.getenv("BTC_POLL_SECONDS", "300"))
_SAMPLE_CAP    = 500                                            # bound the persisted samples
_HTTP_TIMEOUT  = 10
_USER_AGENT    = "BattureBot/1.0 (+research)"
# Coinbase public spot endpoint (no key, no new deps).
_SPOT_URL      = "https://api.coinbase.com/v2/prices/BTC-USD/spot"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.handlers.RotatingFileHandler(
            LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
        ),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger("btc_catalyst_monitor")


def compute_spike(samples: List[Dict], current_price: float,
                  *, window_seconds: int = WINDOW_SECONDS,
                  threshold_pct: float = SPIKE_PCT,
                  now_ts: Optional[float] = None) -> Dict:
    """Pure spike test (no I/O) so it is unit-testable.

    `samples` is a list of {"ts": epoch, "price": float}. The baseline is the
    oldest sample within `window_seconds` of `now_ts`. Returns:
      {spike: bool, pct: float, direction: 'up'|'down'|None, baseline: float|None}
    A non-positive baseline or no in-window sample yields spike=False.
    """
    if now_ts is None:
        now_ts = (samples[-1]["ts"] if samples else 0.0)
    cutoff = now_ts - window_seconds
    in_window = [s for s in samples
                 if isinstance(s.get("ts"), (int, float)) and s["ts"] >= cutoff
                 and isinstance(s.get("price"), (int, float)) and s["price"] > 0]
    if not in_window or not (current_price and current_price > 0):
        return {"spike": False, "pct": 0.0, "direction": None, "baseline": None}
    baseline = min(in_window, key=lambda s: s["ts"])["price"]
    pct = (current_price / baseline - 1.0) * 100.0
    direction = "up" if pct > 0 else "down"
    return {
        "spike": abs(pct) >= threshold_pct,
        "pct": round(pct, 2),
        "direction": direction,
        "baseline": baseline,
    }


def fetch_btc_spot() -> Optional[float]:
    """Return BTC/USD spot, or None on any failure (fail-safe, no exceptions out)."""
    req = urllib.request.Request(_SPOT_URL, headers={"User-Agent": _USER_AGENT,
                                                     "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        amount = float(((data or {}).get("data") or {}).get("amount"))
        return amount if amount > 0 else None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, TypeError,
            json.JSONDecodeError) as e:
        log.warning("BTC spot fetch failed: %s", e)
        return None


def _load_state() -> Dict:
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("samples"), list):
            return d
    except (OSError, json.JSONDecodeError):
        pass
    return {"samples": [], "last_alert_ts": 0.0}


def _save_state(state: Dict) -> None:
    state["samples"] = state.get("samples", [])[-_SAMPLE_CAP:]
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, STATE_FILE)


def _write_alert(message: str) -> None:
    line = f"{datetime.now(timezone.utc).isoformat()} BTC_SPIKE {message}"
    log.warning("ALERT %s", line)
    try:
        with open(ALERTS_LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError as e:
        log.error("failed to write alerts.log: %s", e)


def run_once(state: Optional[Dict] = None) -> Dict:
    """One sample + spike check. Returns the spike result dict."""
    state = state if state is not None else _load_state()
    price = fetch_btc_spot()
    now = time.time()
    if price is None:
        log.info("cycle: no price (source down)")
        return {"spike": False, "pct": 0.0, "direction": None, "baseline": None}
    result = compute_spike(state.get("samples", []), price, now_ts=now)
    state.setdefault("samples", []).append({"ts": now, "price": price})
    # Fire at most once per window to avoid alert spam on a sustained move.
    if result["spike"] and (now - state.get("last_alert_ts", 0.0)) >= WINDOW_SECONDS:
        _write_alert(
            f"BTC/USD {result['direction']} {result['pct']:+.2f}% to ${price:,.0f} "
            f"(vs ${result['baseline']:,.0f} over <= {WINDOW_SECONDS // 60}m). "
            f"Catalyst-scalp setup IF a crypto Hormuz-settlement headline coincides "
            f"(see CRYPTO_TRADING_RULE) -- MONITOR ONLY, no auto-trade."
        )
        state["last_alert_ts"] = now
    else:
        log.info("cycle: BTC ${:,.0f} ({:+.2f}% / window) spike={}".format(
            price, result["pct"], result["spike"]))
    _save_state(state)
    return result


def main() -> None:
    if "--once" in sys.argv:
        run_once()
        return
    log.info("btc_catalyst_monitor daemon starting | poll=%ds spike=%.1f%% window=%ds",
             POLL_SECONDS, SPIKE_PCT, WINDOW_SECONDS)
    state = _load_state()
    while True:
        try:
            run_once(state)
        except Exception as e:  # noqa: BLE001 -- a cycle must never kill the daemon
            log.exception("cycle error (continuing): %s", e)
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
