"""
position_monitor.py — Automated 4x/day position monitoring + action layer.

Re-scores every open Alpaca paper position on a fixed schedule and acts
without human intervention.  Replaces the prior policy of holding degrading
positions while awaiting human review.

Sessions (US Eastern, weekdays only — Task Scheduler triggers):

    08:30  pre_open   re-score; flag SIGNAL_EXIT positions for 09:30 execution
    09:30  at_open    execute exits flagged at 08:30 via limit orders
    12:30  midday     re-score and act
    15:00  pre_close  re-score and act

The existing overnight_agent.py owns the off-peak window and is unchanged.

Action classes per position:

    SIGNAL_EXIT     score <= EXIT_SCORE
                 OR direction has flipped vs entry side
                 OR EMA stack has reversed AND ADX > ADX_FLIP_FLOOR
                    -> limit-order close, retry-once on no-fill, escalate.

    SCORE_DEGRADING current score has dropped >= DEGRADE_DELTA from entry score
                    AND position is calendar-aware-concentrated per
                    concentration_guard
                    -> options_broker.place_protective_put (longs);
                       SHORT positions escalate (no place_protective_call
                       path exists in this codebase).

    NOMINAL         no action; logged only.

Limit pricing uses the latest Alpaca quote:
    long close (SELL):  bid * (1 - LIMIT_OFFSET_PCT)
    short cover (BUY):  ask * (1 + LIMIT_OFFSET_PCT)
On no-fill within FILL_WAIT_SECONDS the limit is cancelled, widened to
WIDEN_OFFSET_PCT and retried once.  Still-unfilled orders escalate to
agents/agent_night_queue.md as PENDING_REVIEW.

Race-condition guard: before submitting any order this monitor checks for
existing open orders on the same symbol via Alpaca; if the live bot has an
open order on the symbol (i.e. any client_order_id NOT prefixed "MON-") the
monitor defers and logs SKIPPED_BOT_ACTIVE.  All monitor orders are tagged
client_order_id = "MON-<action>-<symbol>-<unix>".

Hard rules (from CLAUDE.md):
  - Does not modify config.py.
  - Does not modify the live bot's order paths; runs as its own process.
  - All thresholds tunable as module constants below.
  - Every check writes a row to agents/agent_position_monitor_log.md.

CLI:
    python position_monitor.py --session pre_open
    python position_monitor.py --session at_open
    python position_monitor.py --session midday
    python position_monitor.py --session pre_close
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

# ── repo on sys.path so direct invocation works from any cwd ─────────────────
_REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

# ── third-party broker SDK ────────────────────────────────────────────────────
try:
    from alpaca.trading.client import TradingClient
    from alpaca.trading.requests import LimitOrderRequest, GetOrdersRequest
    from alpaca.trading.enums import OrderSide, TimeInForce, QueryOrderStatus
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.requests import StockLatestQuoteRequest
except ImportError as exc:
    print(f"alpaca-py is required: {exc}\n  pip install alpaca-py", file=sys.stderr)
    raise

# ── project modules ──────────────────────────────────────────────────────────
import config
import concentration_guard
import options_broker
from swing_trading_bot_v2 import (
    MIN_HISTORY_FOR_EMA200,
    SignalScorer,
    load_daily_bars,
    TechnicalAnalysis,
    RegimeDetector,
)

# ═════════════════════════════════════════════════════════════════════════════
# Tunable constants — all action thresholds live here, no magic numbers below.
# ═════════════════════════════════════════════════════════════════════════════

EXIT_SCORE          = 4.0     # SIGNAL_EXIT when current score <= this
DEGRADE_DELTA       = 2.0     # SCORE_DEGRADING when entry - current >= this
ADX_FLIP_FLOOR      = 18.0    # gate EMA-stack reversal exits on ADX strength

LIMIT_OFFSET_PCT    = 0.0010  # 10 bps — initial limit offset from quote
WIDEN_OFFSET_PCT    = 0.0015  # 15 bps — widened limit on retry
FILL_WAIT_SECONDS   = 300     # 5 minutes — wait per attempt before retry
RETRIES             = 1       # one widen-and-retry attempt before escalation

# ── paths ────────────────────────────────────────────────────────────────────
_AGENTS_DIR    = os.path.join(_REPO_ROOT, "agents")
_DATA_DIR      = os.path.join(_REPO_ROOT, "data")
_LOGS_DIR      = os.path.join(_REPO_ROOT, "logs")
_LOG_PATH      = os.path.join(_AGENTS_DIR, "agent_position_monitor_log.md")
_NIGHT_QUEUE   = os.path.join(_AGENTS_DIR, "agent_night_queue.md")
_TRADE_LOG     = os.path.join(_DATA_DIR, "trade_log.jsonl")
_STATE_PATH    = os.path.join(_DATA_DIR, "position_monitor_state.json")

# ── module logger ────────────────────────────────────────────────────────────
os.makedirs(_LOGS_DIR, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler(
            os.path.join(_LOGS_DIR, "position_monitor.log"), encoding="utf-8"
        ),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("position_monitor")


# ═════════════════════════════════════════════════════════════════════════════
# Helpers
# ═════════════════════════════════════════════════════════════════════════════

def _now_et() -> datetime:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/New_York"))
    except Exception:
        return datetime.now()


def _now_et_str() -> str:
    return _now_et().strftime("%Y-%m-%d %H:%M:%S ET")


@dataclass
class CheckResult:
    symbol: str
    side: str
    qty: int
    entry_score: Optional[float]
    current_score: float
    entry_direction: str         # 'BUY' / 'SELL' / 'UNKNOWN'
    current_direction: str       # 'BUY' / 'SELL' / 'NONE'
    adx: float
    ema_stack_reversed: bool
    score_delta: float           # entry - current (positive means decay)
    action: str                  # SIGNAL_EXIT / SCORE_DEGRADING / NOMINAL
    reason: str
    order_id: Optional[str] = None
    fill_status: Optional[str] = None
    extra: dict = field(default_factory=dict)


# ═════════════════════════════════════════════════════════════════════════════
# PositionMonitor
# ═════════════════════════════════════════════════════════════════════════════

class PositionMonitor:
    """Re-scores positions and acts (limit close, hedge, or log) per session."""

    def __init__(self) -> None:
        self.tc = TradingClient(
            api_key=config.ALPACA_API_KEY,
            secret_key=config.ALPACA_SECRET_KEY,
            paper=True,
        )
        self.dc = StockHistoricalDataClient(
            api_key=config.ALPACA_API_KEY,
            secret_key=config.ALPACA_SECRET_KEY,
        )

    # ── public API ───────────────────────────────────────────────────────────

    def run_check(self, session: str) -> list[CheckResult]:
        assert session in {"pre_open", "at_open", "midday", "pre_close"}, (
            f"unknown session: {session}"
        )
        logger.info(f"=== position_monitor session={session} {_now_et_str()} ===")

        positions = self._get_positions()
        if not positions:
            logger.info("no open positions; nothing to do")
            self.log_check(session, [])
            return []

        results: list[CheckResult] = []

        if session == "at_open":
            flagged = self._read_state_flags()
            for p in positions:
                cr = self.score_position(p)
                if p["symbol"] in flagged:
                    cr.action = "SIGNAL_EXIT"
                    cr.reason = (
                        f"OVERNIGHT_FLAG ({flagged[p['symbol']].get('reason','?')})"
                    )
                    self.execute_exit(p, cr)
                results.append(cr)
            self._clear_state()

        else:
            for p in positions:
                cr = self.score_position(p)

                if cr.action == "SIGNAL_EXIT":
                    if session == "pre_open":
                        # Market is closed; defer order placement to 09:30.
                        self._flag_for_open(p, cr)
                        cr.fill_status = "DEFERRED_TO_AT_OPEN"
                    else:
                        self.execute_exit(p, cr)

                elif cr.action == "SCORE_DEGRADING":
                    if session == "pre_open":
                        # Options market also closed; defer hedge to midday.
                        cr.fill_status = "DEFERRED_TO_MIDDAY"
                    else:
                        self.execute_hedge(p, cr)

                results.append(cr)

        self.log_check(session, results)
        return results

    # ── scoring ──────────────────────────────────────────────────────────────

    def score_position(self, position: dict) -> CheckResult:
        symbol = position["symbol"]
        side   = position["side"]    # 'long' or 'short'
        qty    = position["qty"]

        df = load_daily_bars(symbol)
        if df is None or df.empty:
            logger.warning(f"{symbol}: load_daily_bars returned empty; NOMINAL")
            return self._nominal(position, reason="load_daily_bars empty")

        # Mirror the live bot's EMA200 warm-up guard — without it, score and
        # direction are warm-up-anchored garbage and would falsely trigger exits.
        if len(df) < MIN_HISTORY_FOR_EMA200:
            return self._nominal(
                position,
                reason=f"insufficient history ({len(df)} < {MIN_HISTORY_FOR_EMA200})",
            )

        try:
            regime = RegimeDetector.detect(df)
        except Exception:
            regime = "UNKNOWN"

        try:
            score, direction, _signals = SignalScorer.score_trending(df)
        except Exception as exc:
            logger.warning(f"{symbol}: score_trending raised {exc!r}; NOMINAL")
            return self._nominal(position, reason=f"scorer error: {exc}")

        try:
            adx = float(TechnicalAnalysis.adx(df).iloc[-1] or 0.0)
        except Exception:
            adx = 0.0

        # EMA stack — bull = 20>50>200, bear = 20<50<200
        try:
            e20  = float(TechnicalAnalysis.ema(df["close"], 20).iloc[-1])
            e50  = float(TechnicalAnalysis.ema(df["close"], 50).iloc[-1])
            e200 = float(TechnicalAnalysis.ema(df["close"], 200).iloc[-1])
        except Exception:
            e20 = e50 = e200 = 0.0
        bull_stack = e20 > e50 > e200 > 0
        bear_stack = 0 < e20 < e50 < e200

        entry_direction = "BUY" if side == "long" else "SELL"
        stack_reversed = (
            (side == "long"  and bear_stack) or
            (side == "short" and bull_stack)
        )

        entry_score = self._lookup_entry_score(symbol)
        score_delta = (entry_score - score) if entry_score is not None else 0.0

        action, reason = self._classify(
            score=score,
            direction=direction,
            entry_direction=entry_direction,
            score_delta=score_delta,
            stack_reversed=stack_reversed,
            adx=adx,
        )

        # Observability for a known gap: a restored/externally-opened position has
        # no entry row in trade_log, so entry_score is None and score_delta is
        # forced to 0 — the gradual SCORE_DEGRADING -> hedge path can never fire
        # for it (hard SIGNAL_EXIT protections still apply). Surface this instead
        # of letting the decay check silently no-op.
        if entry_score is None and action == "NOMINAL":
            reason = f"{reason} (entry score unknown — decay-hedge check inactive)"
            logger.debug(
                "%s: no entry score in trade_log — SCORE_DEGRADING check inactive",
                symbol,
            )

        return CheckResult(
            symbol=symbol, side=side, qty=qty,
            entry_score=entry_score, current_score=float(score),
            entry_direction=entry_direction, current_direction=direction,
            adx=adx, ema_stack_reversed=stack_reversed,
            score_delta=float(score_delta), action=action, reason=reason,
            extra={"regime": regime},
        )

    @staticmethod
    def _classify(
        *,
        score: float,
        direction: str,
        entry_direction: str,
        score_delta: float,
        stack_reversed: bool,
        adx: float,
    ) -> tuple[str, str]:
        # SignalScorer returns (0.0, "NONE", []) on insufficient EMA200 history —
        # the caller already guards on bar count, but defend belt-and-suspenders.
        if score == 0.0 and direction == "NONE":
            return "NOMINAL", "scorer returned no signal"

        if score <= EXIT_SCORE:
            return "SIGNAL_EXIT", f"score {score:.2f} <= {EXIT_SCORE}"

        direction_flipped = (
            (entry_direction == "BUY"  and direction == "SELL") or
            (entry_direction == "SELL" and direction == "BUY")
        )
        if direction_flipped:
            return "SIGNAL_EXIT", f"direction flipped to {direction}"

        if stack_reversed and adx > ADX_FLIP_FLOOR:
            return "SIGNAL_EXIT", f"EMA stack reversed (ADX={adx:.1f} > {ADX_FLIP_FLOOR})"

        if score_delta >= DEGRADE_DELTA:
            return (
                "SCORE_DEGRADING",
                f"score dropped {score_delta:.2f} from entry (>= {DEGRADE_DELTA})",
            )

        return "NOMINAL", f"score {score:.2f} within band"

    # ── order placement ──────────────────────────────────────────────────────

    def execute_exit(self, position: dict, cr: CheckResult) -> None:
        """Limit-order close with one widen-and-retry, then escalate."""
        symbol = position["symbol"]
        side   = position["side"]
        qty    = abs(int(position["qty"]))

        if qty <= 0:
            cr.fill_status = "NO_QTY"
            return

        if self._bot_has_open_orders(symbol):
            logger.warning(
                f"{symbol}: bot has open orders on this symbol; "
                f"deferring (race-guard)"
            )
            cr.fill_status = "SKIPPED_BOT_ACTIVE"
            return

        offset = LIMIT_OFFSET_PCT
        for attempt in range(RETRIES + 1):
            quote = self._latest_quote(symbol)
            if quote is None:
                cr.fill_status = "QUOTE_FAIL"
                self._escalate_unfilled(symbol, position, cr, "could not fetch quote")
                return
            ask, bid = quote

            if side == "short":
                # cover the short -> BUY at ask + offset
                limit_px  = round(ask * (1 + offset), 2)
                order_side = OrderSide.BUY
            else:
                # close long -> SELL at bid - offset
                limit_px  = round(bid * (1 - offset), 2)
                order_side = OrderSide.SELL

            cid = f"MON-{cr.action}-{symbol}-{int(time.time())}"
            req = LimitOrderRequest(
                symbol=symbol,
                qty=qty,
                side=order_side,
                time_in_force=TimeInForce.DAY,
                limit_price=limit_px,
                client_order_id=cid,
            )
            try:
                order = self.tc.submit_order(order_data=req)
            except Exception as exc:
                logger.error(f"{symbol}: submit_order failed: {exc}")
                cr.fill_status = "SUBMIT_FAIL"
                self._escalate_unfilled(
                    symbol, position, cr, f"submit error: {exc}"
                )
                return

            cr.order_id = str(getattr(order, "id", "") or "")
            logger.info(
                f"{symbol}: {cr.action} limit submitted "
                f"side={order_side.value} qty={qty} px={limit_px} "
                f"id={cr.order_id} offset={offset*100:.2f}%"
            )

            # Wait for fill — Task Scheduler timeout is 20 minutes; two
            # FILL_WAIT_SECONDS=300s attempts (10 min total) fit comfortably.
            time.sleep(FILL_WAIT_SECONDS)
            status = self._order_status(cr.order_id)
            if status == "filled":
                cr.fill_status = f"FILLED @ {limit_px}"
                logger.info(f"{symbol}: filled at {limit_px}")
                return

            # not filled — cancel before widening
            try:
                self.tc.cancel_order_by_id(cr.order_id)
                logger.info(f"{symbol}: cancelled unfilled order {cr.order_id}")
            except Exception as exc:
                logger.warning(
                    f"{symbol}: cancel failed (may already be terminal): {exc}"
                )

            if attempt < RETRIES:
                offset = WIDEN_OFFSET_PCT
                logger.info(
                    f"{symbol}: widening to {offset*100:.2f}% for retry "
                    f"(attempt {attempt+2}/{RETRIES+1})"
                )
            else:
                cr.fill_status = "UNFILLED"
                self._escalate_unfilled(
                    symbol, position, cr,
                    f"unfilled after {RETRIES+1} attempt(s); last px={limit_px}",
                )

    def execute_hedge(self, position: dict, cr: CheckResult) -> None:
        """Place a protective hedge for a degrading concentrated position."""
        symbol   = position["symbol"]
        side     = position["side"]
        qty      = abs(int(position["qty"]))
        notional = float(position.get("market_value") or 0.0)
        equity   = self._equity()

        check = concentration_guard.check_concentration(symbol, notional, equity)
        cr.extra["concentration"] = {
            "pct_of_account": check["pct_of_account"],
            "threshold_used": check["threshold_used"],
            "catalyst":       check["catalyst_detail"],
            "hedge_required": check["hedge_required"],
        }

        if not check["hedge_required"]:
            cr.fill_status = "HEDGE_NOT_REQUIRED"
            cr.reason += (
                f" | concentration {check['pct_of_account']:.1%} "
                f"< {check['threshold_used']:.0%} threshold — no hedge needed"
            )
            logger.info(f"{symbol}: {cr.fill_status}")
            return

        if self._has_options_hedge(symbol):
            cr.fill_status = "HEDGE_ALREADY_PRESENT"
            logger.info(f"{symbol}: {cr.fill_status}")
            return

        if side != "long":
            # No place_protective_call path exists in options_broker; escalate.
            cr.fill_status = "HEDGE_ESCALATED_SHORT"
            self._escalate_hedge_short(symbol, position, cr, check)
            logger.warning(
                f"{symbol}: SHORT concentrated & degrading — escalated "
                f"(no protective_call path)"
            )
            return

        try:
            res = options_broker.place_protective_put(
                symbol=symbol,
                equity_shares=qty,
                equity_price=float(position.get("current_price") or 0.0),
            )
        except Exception as exc:
            logger.error(f"{symbol}: place_protective_put raised: {exc}")
            res = {"hedge_placed": False, "status": f"exception: {exc}"}

        if res.get("hedge_placed"):
            cr.order_id = str(res.get("order_id") or "")
            cr.fill_status = (
                f"HEDGE_PLACED contract={res.get('symbol','?')} "
                f"strike={res.get('strike','?')} expiry={res.get('expiry','?')}"
            )
            logger.info(f"{symbol}: {cr.fill_status} id={cr.order_id}")
        else:
            _status = res.get("status", "unknown")
            if _status == "sub_contract":
                # Position too small for a standard option contract — not a failure,
                # just not hedgeable at this size. Log and continue without escalating.
                # (C-P-052 / C-025)
                cr.fill_status = "HEDGE_NOT_APPLICABLE (sub-contract position)"
                logger.info(f"{symbol}: {cr.fill_status} — {res.get('error', '')}")
            else:
                cr.fill_status = f"HEDGE_FAILED ({_status})"
                self._escalate_hedge_failed(symbol, position, cr, res)
                logger.warning(f"{symbol}: {cr.fill_status}")

    # ── Alpaca helpers ───────────────────────────────────────────────────────

    def _get_positions(self) -> list[dict]:
        try:
            raw = self.tc.get_all_positions()
        except Exception as exc:
            logger.error(f"get_all_positions failed: {exc}")
            return []
        out: list[dict] = []
        for p in raw:
            # Skip options legs — they show up in the same list with
            # asset_class = us_option; we only score underlying equity.
            asset_class = str(getattr(p, "asset_class", "")).lower()
            if "option" in asset_class:
                continue
            try:
                qty_signed = int(float(p.qty))
            except Exception:
                continue
            if qty_signed == 0:
                continue
            side = "long" if qty_signed > 0 else "short"
            try:
                avg = float(p.avg_entry_price)
            except Exception:
                avg = 0.0
            try:
                curr = float(p.current_price) if p.current_price else avg
            except Exception:
                curr = avg
            try:
                mv = abs(float(p.market_value or 0.0))
            except Exception:
                mv = abs(qty_signed) * curr
            out.append({
                "symbol":          p.symbol,
                "qty":             abs(qty_signed),
                "side":            side,
                "avg_entry_price": avg,
                "current_price":   curr,
                "market_value":    mv,
            })
        return out

    def _equity(self) -> float:
        try:
            return float(self.tc.get_account().equity)
        except Exception as exc:
            logger.warning(f"get_account.equity failed: {exc}")
            return 0.0

    def _latest_quote(self, symbol: str) -> Optional[tuple[float, float]]:
        try:
            req = StockLatestQuoteRequest(symbol_or_symbols=[symbol])
            quotes = self.dc.get_stock_latest_quote(req)
            q = quotes[symbol]
            ask = float(q.ask_price or 0.0)
            bid = float(q.bid_price or 0.0)
            if ask <= 0 or bid <= 0:
                return None
            return ask, bid
        except Exception as exc:
            logger.warning(f"{symbol}: quote fetch failed: {exc}")
            return None

    def _bot_has_open_orders(self, symbol: str) -> bool:
        """True if the live bot has an open order on this symbol."""
        try:
            req = GetOrdersRequest(status=QueryOrderStatus.OPEN, symbols=[symbol])
            orders = self.tc.get_orders(filter=req)
        except Exception as exc:
            logger.warning(f"{symbol}: open-orders check failed: {exc}")
            return False
        for o in orders or []:
            cid = str(getattr(o, "client_order_id", "") or "")
            if not cid.startswith("MON-"):
                return True
        return False

    def _order_status(self, order_id: str) -> str:
        try:
            o = self.tc.get_order_by_id(order_id)
            return str(o.status).lower().rsplit(".", 1)[-1]
        except Exception as exc:
            logger.warning(f"order status {order_id}: {exc}")
            return "unknown"

    def _has_options_hedge(self, underlying: str) -> bool:
        """Best-effort: does the account already hold an option on *underlying*?

        OCC option symbols start with the underlying ticker (root) followed by
        the expiry/strike encoding. If any open option position's symbol's
        leading alpha run matches the underlying ticker, we treat the position
        as already hedged.
        """
        try:
            for p in self.tc.get_all_positions():
                if "option" not in str(getattr(p, "asset_class", "")).lower():
                    continue
                sym = str(getattr(p, "symbol", "")).upper()
                root = "".join(ch for ch in sym if ch.isalpha())[: len(underlying)]
                if root == underlying.upper():
                    return True
        except Exception as exc:
            logger.warning(f"options-hedge probe failed for {underlying}: {exc}")
        return False

    # ── trade log lookup ─────────────────────────────────────────────────────

    @staticmethod
    def _lookup_entry_score(symbol: str) -> Optional[float]:
        """Most recent entry-row `score` for *symbol* in trade_log.jsonl."""
        if not os.path.exists(_TRADE_LOG):
            return None
        entry_score: Optional[float] = None
        try:
            with open(_TRADE_LOG, encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if (
                        rec.get("symbol") == symbol
                        and rec.get("action") == "entry"
                        and "score" in rec
                    ):
                        try:
                            entry_score = float(rec["score"])
                        except (TypeError, ValueError):
                            pass
        except Exception as exc:
            logger.warning(f"{symbol}: entry-score lookup failed: {exc}")
        return entry_score

    # ── pre_open -> at_open state file ───────────────────────────────────────

    @staticmethod
    def _flag_for_open(position: dict, cr: CheckResult) -> None:
        state: dict = {}
        if os.path.exists(_STATE_PATH):
            try:
                with open(_STATE_PATH, encoding="utf-8") as fh:
                    state = json.load(fh) or {}
            except Exception:
                state = {}
        flagged = state.get("flagged_exits", {}) or {}
        flagged[position["symbol"]] = {
            "side":         position["side"],
            "qty":          position["qty"],
            "reason":       cr.reason,
            "score":        cr.current_score,
            "entry_score":  cr.entry_score,
            "flagged_at":   _now_et_str(),
        }
        state["flagged_exits"] = flagged
        state["last_session"]  = "pre_open"
        os.makedirs(_DATA_DIR, exist_ok=True)
        with open(_STATE_PATH, "w", encoding="utf-8") as fh:
            json.dump(state, fh, indent=2)
        logger.info(
            f"{position['symbol']}: flagged for at_open execution ({cr.reason})"
        )

    @staticmethod
    def _read_state_flags() -> dict:
        if not os.path.exists(_STATE_PATH):
            return {}
        try:
            with open(_STATE_PATH, encoding="utf-8") as fh:
                return (json.load(fh) or {}).get("flagged_exits", {})
        except Exception as exc:
            logger.warning(f"state read failed: {exc}")
            return {}

    @staticmethod
    def _clear_state() -> None:
        try:
            if os.path.exists(_STATE_PATH):
                os.remove(_STATE_PATH)
        except Exception:
            pass

    # ── escalation to night queue ────────────────────────────────────────────

    @staticmethod
    def _escalate_unfilled(
        symbol: str, position: dict, cr: CheckResult, detail: str,
    ) -> None:
        os.makedirs(_AGENTS_DIR, exist_ok=True)
        block = (
            f"\n\n---\n\n"
            f"## POSITION_MONITOR_UNFILLED [{_now_et_str()}] — {symbol}\n"
            f"PENDING_REVIEW. Auto-generated by position_monitor.\n\n"
            f"- symbol: {symbol}\n"
            f"- side: {position['side']}\n"
            f"- qty: {position['qty']}\n"
            f"- intended action: {cr.action}\n"
            f"- reason: {cr.reason}\n"
            f"- detail: {detail}\n"
            f"- last_order_id: {cr.order_id or '-'}\n"
            f"- entry_score: {cr.entry_score}  current_score: {cr.current_score:.2f}\n"
            f"- action options: "
            f"(a) coordinator re-attempts close manually, "
            f"(b) widen limit further, "
            f"(c) accept overnight risk.\n"
        )
        _safe_append(_NIGHT_QUEUE, block)

    @staticmethod
    def _escalate_hedge_failed(
        symbol: str, position: dict, cr: CheckResult, res: dict,
    ) -> None:
        os.makedirs(_AGENTS_DIR, exist_ok=True)
        block = (
            f"\n\n---\n\n"
            f"## POSITION_MONITOR_HEDGE_FAILED [{_now_et_str()}] — {symbol}\n"
            f"PENDING_REVIEW. Auto-generated by position_monitor.\n\n"
            f"- symbol: {symbol}\n"
            f"- side: {position['side']}\n"
            f"- qty: {position['qty']}\n"
            f"- current_price: {position.get('current_price')}\n"
            f"- entry_score: {cr.entry_score}  current_score: {cr.current_score:.2f}\n"
            f"- options_broker result: {res}\n"
            f"- action options: "
            f"(a) coordinator places hedge, "
            f"(b) reduce position below threshold, or "
            f"(c) close the position.\n"
        )
        _safe_append(_NIGHT_QUEUE, block)

    @staticmethod
    def _escalate_hedge_short(
        symbol: str, position: dict, cr: CheckResult, check: dict,
    ) -> None:
        os.makedirs(_AGENTS_DIR, exist_ok=True)
        block = (
            f"\n\n---\n\n"
            f"## POSITION_MONITOR_SHORT_HEDGE_NEEDED [{_now_et_str()}] — {symbol}\n"
            f"PENDING_REVIEW. Auto-generated by position_monitor. "
            f"No protective-call path available; coordinator action required.\n\n"
            f"- symbol: {symbol}\n"
            f"- side: SHORT\n"
            f"- qty: {position['qty']}\n"
            f"- pct_of_equity: {check.get('pct_of_account', 0):.2%}\n"
            f"- threshold: {check.get('threshold_used', 0):.0%}\n"
            f"- catalyst: {check.get('catalyst_detail') or 'none'}\n"
            f"- entry_score: {cr.entry_score}  current_score: {cr.current_score:.2f}\n"
            f"- action options: "
            f"(a) buy protective calls manually, "
            f"(b) reduce short below threshold, or "
            f"(c) cover the short.\n"
        )
        _safe_append(_NIGHT_QUEUE, block)

    # ── log writer ───────────────────────────────────────────────────────────

    def log_check(self, session: str, results: list[CheckResult]) -> None:
        os.makedirs(_AGENTS_DIR, exist_ok=True)
        header = f"\n\n## {_now_et_str()} | session={session}\n"
        if not results:
            block = header + "_no open positions_\n"
        else:
            lines = [header]
            lines.append(
                "| symbol | side | qty | entry_score | curr_score | dir | "
                "ADX | EMA_rev | action | fill_status | reason |"
            )
            lines.append(
                "|---|---|---:|---:|---:|---|---:|:---:|---|---|---|"
            )
            for r in results:
                es = f"{r.entry_score:.2f}" if r.entry_score is not None else "—"
                lines.append(
                    f"| {r.symbol} | {r.side} | {r.qty} | {es} | "
                    f"{r.current_score:.2f} | {r.current_direction} | "
                    f"{r.adx:.1f} | "
                    f"{'Y' if r.ema_stack_reversed else 'N'} | "
                    f"{r.action} | {r.fill_status or '-'} | {r.reason} |"
                )
            block = "\n".join(lines) + "\n"
        _safe_append(_LOG_PATH, block)

    # ── nominal helper ───────────────────────────────────────────────────────

    @staticmethod
    def _nominal(position: dict, reason: str) -> CheckResult:
        return CheckResult(
            symbol=position["symbol"],
            side=position["side"],
            qty=position["qty"],
            entry_score=None,
            current_score=0.0,
            entry_direction="UNKNOWN",
            current_direction="NONE",
            adx=0.0,
            ema_stack_reversed=False,
            score_delta=0.0,
            action="NOMINAL",
            reason=reason,
        )


# ─────────────────────────────────────────────────────────────────────────────

def _safe_append(path: str, block: str) -> None:
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(block)
    except Exception as exc:
        logger.error(f"append failed for {path}: {exc}")


# ─────────────────────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────────────────────

def _cli() -> int:
    ap = argparse.ArgumentParser(
        description="BattureBot automated position monitor — 4x/day Alpaca paper checks",
    )
    ap.add_argument(
        "--session",
        required=True,
        choices=("pre_open", "at_open", "midday", "pre_close"),
        help="Which scheduled check to run",
    )
    args = ap.parse_args()

    try:
        PositionMonitor().run_check(args.session)
        return 0
    except Exception as exc:
        logger.exception(f"unhandled error: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(_cli())
