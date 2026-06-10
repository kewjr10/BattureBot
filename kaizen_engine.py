"""
kaizen_engine.py — Autonomous self-improvement engine for BattureBot.

This module runs every overnight cycle (off-peak window 22:00-06:00 ET) and
closes the loop on the bot's own performance with no human in the loop:

    live data  ->  PerformanceDigest  ->  HypothesisGenerator  ->  KaizenState
                                                                       |
                       QueueWriter  <----- (queue new BUILD tasks) ----+
                       AutoImplementer <-- (apply backtest-passed changes)

Five components
---------------
1. PerformanceDigest  — reads data/trade_log.jsonl, data/equity_log.csv,
   data/stop_autopsy_log.csv and computes a KaizenDigest of live metrics
   (rolling win rate, expectancy, profit factor, hold days, per-layer and
   per-score-bucket stats, churn rate, macro-veto rate, rolling Sharpe).

2. HypothesisGenerator — rule-based and deterministic. Given a KaizenDigest
   it yields KaizenHypothesis objects (entry filters, sizing, exits, layer
   pauses, signal research). Each carries a stable id, a full backtest spec in
   the existing N-NNN queue markdown format, a priority, an auto_implement
   flag, and a grep tag.

3. KaizenState — durable JSON ledger (data/kaizen_state.json) tracking which
   hypotheses have been queued / tested / implemented, so the same idea is not
   re-queued every night (with a 14-day staleness re-queue for ideas that were
   queued but never resolved).

4. QueueWriter — appends new hypotheses to agents/agent_night_queue.md in the
   existing N-NNN BUILD format, de-duplicating by tag against the live queue.

5. AutoImplementer — scans agents/agent_quant_log.md for `IMPLEMENT_NOW:`
   directives written by the quant-analyst after a backtest passes the gate.
   For auto-implementable hypotheses it writes the parameter override to
   kaizen_patches.py (NEVER config.py) and marks the hypothesis implemented;
   for review-required hypotheses it logs that coordinator sign-off is needed.

Entry point: run_hypothesis_cycle(force=False) — called from overnight_agent.py
in the off_peak block. Only runs inside the off-peak window unless force=True.

Hard rules honoured (see CLAUDE.md): never touches config.py, never touches
live order paths, all auto-applied parameter changes land in kaizen_patches.py
where the coordinator can revert any line by hand.
"""

from __future__ import annotations

import csv
import json
import logging
import math
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime, date, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Iterable

logger = logging.getLogger("kaizen_engine")

# ---------------------------------------------------------------------------
# Paths (resolved relative to this file so the engine is cwd-independent).
# ---------------------------------------------------------------------------
_REPO_ROOT = Path(__file__).resolve().parent
DATA_DIR = _REPO_ROOT / "data"
AGENTS_DIR = _REPO_ROOT / "agents"

TRADE_LOG_PATH = DATA_DIR / "trade_log.jsonl"
EQUITY_LOG_PATH = DATA_DIR / "equity_log.csv"
STOP_AUTOPSY_PATH = DATA_DIR / "stop_autopsy_log.csv"
STATE_PATH = DATA_DIR / "kaizen_state.json"
NIGHT_QUEUE_PATH = AGENTS_DIR / "agent_night_queue.md"
QUANT_LOG_PATH = AGENTS_DIR / "agent_quant_log.md"
PATCHES_PATH = _REPO_ROOT / "kaizen_patches.py"

# Score buckets used by score_bucket_stats — half-open [lo, hi).
SCORE_BUCKETS = [
    ("7.8-8.2", 7.8, 8.2),
    ("8.2-8.6", 8.2, 8.6),
    ("8.6-9.0", 8.6, 9.0),
    ("9.0+", 9.0, float("inf")),
]

# Prefixes of hypothesis ids that may be applied programmatically once a
# backtest passes.  Everything else is review-only (logged, never auto-patched).
AUTO_IMPLEMENTABLE_PREFIXES = (
    "K_FUTURES_PAUSE",
    "K_MACRO_ENTRY_GATE",
    "K_ENTRY_THRESHOLD_UP",
    "K_SCORE_BUCKET_FILTER",
)

# Re-queue an un-implemented hypothesis only after this many days.
REQUEUE_STALE_DAYS = 14
# Standing research cadence — regenerate the new-signal task this often.
NEW_SIGNAL_CADENCE_DAYS = 14


# ===========================================================================
# Data model
# ===========================================================================
@dataclass
class LayerStat:
    layer: str
    n_trades: int
    win_rate: float
    expectancy: float


@dataclass
class ScoreBucketStat:
    bucket: str
    n_trades: int
    win_rate: float


@dataclass
class KaizenDigest:
    """Snapshot of live performance the hypothesis rules reason over."""
    as_of: str
    n_closed_trades: int
    rolling_win_rate: float
    expectancy: float
    profit_factor: float
    avg_hold_days: float
    layer_stats: Dict[str, LayerStat]
    score_bucket_stats: Dict[str, ScoreBucketStat]
    churn_rate: float
    macro_veto_rate: float
    rolling_sharpe: float

    def to_log_dict(self) -> dict:
        d = asdict(self)
        # Flatten the nested dataclasses for compact logging.
        d["layer_stats"] = {
            k: {"n": v.n_trades, "win_rate": round(v.win_rate, 3),
                "expectancy": round(v.expectancy, 2)}
            for k, v in self.layer_stats.items()
        }
        d["score_bucket_stats"] = {
            k: {"n": v.n_trades, "win_rate": round(v.win_rate, 3)}
            for k, v in self.score_bucket_stats.items()
        }
        return d


@dataclass
class KaizenHypothesis:
    id: str
    category: str
    title: str
    spec: str
    priority: int
    auto_implement: bool
    tag: str


# ===========================================================================
# 1. PerformanceDigest
# ===========================================================================
class PerformanceDigest:
    """Reads the live trade/equity logs and computes a KaizenDigest.

    Definitions used throughout (documented for auditability):

    * **closed trade** — a trade-log record with both ``exit_price`` and
      ``pnl`` present (the round-trip realised P&L is known). Open/cancelled/
      rejected order records are ignored.
    * **churn round-trip** — a closed trade whose ``entry_date == exit_date``
      (same calendar day). The live trade log only carries date granularity,
      so the "<4h" half of the churn definition is approximated by same-day.
    * **genuine trade** — a closed trade that is NOT a churn round-trip.
      Expectancy, profit factor and average hold are computed over genuine
      trades so the churn noise does not swamp the real edge; win rate is
      computed over *all* closed trades (per spec).
    """

    def __init__(
        self,
        trade_log_path: Path = TRADE_LOG_PATH,
        equity_log_path: Path = EQUITY_LOG_PATH,
        stop_autopsy_path: Path = STOP_AUTOPSY_PATH,
        as_of: Optional[datetime] = None,
    ):
        self.trade_log_path = Path(trade_log_path)
        self.equity_log_path = Path(equity_log_path)
        self.stop_autopsy_path = Path(stop_autopsy_path)
        self.as_of = as_of or datetime.now()
        self._records: List[dict] = self._load_trade_log()
        self._closed: List[dict] = [r for r in self._records if self._is_closed(r)]

    # -- loading -----------------------------------------------------------
    def _load_trade_log(self) -> List[dict]:
        rows: List[dict] = []
        if not self.trade_log_path.exists():
            logger.warning("trade_log not found at %s", self.trade_log_path)
            return rows
        with self.trade_log_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    logger.debug("skipping malformed trade_log line")
        return rows

    @staticmethod
    def _is_closed(r: dict) -> bool:
        return r.get("exit_price") is not None and r.get("pnl") is not None

    @staticmethod
    def _is_churn(r: dict) -> bool:
        ed, xd = r.get("entry_date"), r.get("exit_date")
        return bool(ed) and bool(xd) and ed == xd

    def _genuine(self) -> List[dict]:
        return [r for r in self._closed if not self._is_churn(r)]

    @staticmethod
    def _parse_date(s) -> Optional[date]:
        if not s:
            return None
        try:
            return datetime.fromisoformat(str(s)[:10]).date()
        except ValueError:
            return None

    def _closed_within(self, days: int) -> List[dict]:
        cutoff = (self.as_of - timedelta(days=days)).date()
        out = []
        for r in self._closed:
            d = self._parse_date(r.get("exit_date")) or self._parse_date(r.get("date"))
            if d is None or d >= cutoff:
                out.append(r)  # keep undated records rather than silently drop
        return out

    # -- metrics -----------------------------------------------------------
    def rolling_win_rate(self, days: int = 60) -> float:
        trades = self._closed_within(days)
        if not trades:
            return 0.0
        wins = sum(1 for r in trades if (r.get("pnl") or 0.0) > 0)
        return wins / len(trades)

    def expectancy(self) -> float:
        genuine = self._genuine()
        if not genuine:
            return 0.0
        return sum(float(r.get("pnl") or 0.0) for r in genuine) / len(genuine)

    def profit_factor(self) -> float:
        genuine = self._genuine()
        gross_win = sum(float(r["pnl"]) for r in genuine if float(r.get("pnl") or 0.0) > 0)
        gross_loss = -sum(float(r["pnl"]) for r in genuine if float(r.get("pnl") or 0.0) < 0)
        if gross_loss <= 0:
            return float("inf") if gross_win > 0 else 0.0
        return gross_win / gross_loss

    def avg_hold_days(self) -> float:
        holds: List[float] = []
        for r in self._genuine():
            h = r.get("days_held")
            if h is None:
                h = r.get("hold_days")
            if h is None:
                ed = self._parse_date(r.get("entry_date"))
                xd = self._parse_date(r.get("exit_date"))
                if ed and xd:
                    h = (xd - ed).days
            if h is not None:
                try:
                    holds.append(float(h))
                except (TypeError, ValueError):
                    pass
        if not holds:
            return 0.0
        return sum(holds) / len(holds)

    def layer_stats(self) -> Dict[str, LayerStat]:
        by_layer: Dict[str, List[dict]] = {}
        for r in self._closed:
            by_layer.setdefault(r.get("layer") or "UNKNOWN", []).append(r)
        out: Dict[str, LayerStat] = {}
        for layer, trades in by_layer.items():
            n = len(trades)
            wins = sum(1 for r in trades if (r.get("pnl") or 0.0) > 0)
            exp = sum(float(r.get("pnl") or 0.0) for r in trades) / n if n else 0.0
            out[layer] = LayerStat(layer, n, wins / n if n else 0.0, exp)
        return out

    def score_bucket_stats(self) -> Dict[str, ScoreBucketStat]:
        out: Dict[str, ScoreBucketStat] = {}
        for name, lo, hi in SCORE_BUCKETS:
            trades = [
                r for r in self._closed
                if isinstance(r.get("score"), (int, float))
                and lo <= float(r["score"]) < hi
            ]
            n = len(trades)
            wins = sum(1 for r in trades if (r.get("pnl") or 0.0) > 0)
            out[name] = ScoreBucketStat(name, n, wins / n if n else 0.0)
        return out

    def churn_rate(self) -> float:
        if not self._closed:
            return 0.0
        churned = sum(1 for r in self._closed if self._is_churn(r))
        return churned / len(self._closed)

    def macro_veto_rate(self) -> float:
        if not self._closed:
            return 0.0
        def _is_veto(r: dict) -> bool:
            reason = str(r.get("exit_reason") or r.get("reason") or "")
            return "macro_veto" in reason.lower() or "MACRO" in reason
        vetoed = sum(1 for r in self._closed if _is_veto(r))
        return vetoed / len(self._closed)

    def rolling_sharpe(self, days: int = 90) -> float:
        """Annualised Sharpe over the last *days* of the equity curve.

        Returns 0.0 if the equity log is empty/absent or has < 2 usable points.
        """
        points = self._load_equity_curve()
        if len(points) < 2:
            return 0.0
        cutoff = (self.as_of - timedelta(days=days)).date()
        recent = [(d, v) for d, v in points if d >= cutoff]
        if len(recent) < 2:
            recent = points[-min(len(points), 2):]
        rets: List[float] = []
        for (d0, v0), (d1, v1) in zip(recent, recent[1:]):
            if v0 and v0 > 0:
                rets.append(v1 / v0 - 1.0)
        if len(rets) < 2:
            return 0.0
        mean = sum(rets) / len(rets)
        var = sum((x - mean) ** 2 for x in rets) / (len(rets) - 1)
        std = math.sqrt(var)
        if std == 0:
            return 0.0
        return (mean / std) * math.sqrt(252)

    def _load_equity_curve(self) -> List[tuple]:
        if not self.equity_log_path.exists():
            return []
        try:
            text = self.equity_log_path.read_text(encoding="utf-8").strip()
        except OSError:
            return []
        if not text:
            return []
        rows = list(csv.reader(text.splitlines()))
        if not rows:
            return []
        # Detect header.
        header = rows[0]
        has_header = any(not _is_floaty(c) for c in header)
        date_idx, val_idx = 0, 1
        if has_header:
            lower = [c.strip().lower() for c in header]
            for i, c in enumerate(lower):
                if c in ("date", "timestamp", "ts", "time"):
                    date_idx = i
                if c in ("equity", "value", "balance", "portfolio_value", "nav"):
                    val_idx = i
            rows = rows[1:]
        out: List[tuple] = []
        for row in rows:
            if len(row) <= max(date_idx, val_idx):
                continue
            d = self._parse_date(row[date_idx])
            try:
                v = float(row[val_idx])
            except (TypeError, ValueError):
                continue
            if d is not None:
                out.append((d, v))
        out.sort(key=lambda t: t[0])
        return out

    # -- assembly ----------------------------------------------------------
    def build(self) -> KaizenDigest:
        return KaizenDigest(
            as_of=self.as_of.isoformat(timespec="seconds"),
            n_closed_trades=len(self._closed),
            rolling_win_rate=self.rolling_win_rate(60),
            expectancy=self.expectancy(),
            profit_factor=self.profit_factor(),
            avg_hold_days=self.avg_hold_days(),
            layer_stats=self.layer_stats(),
            score_bucket_stats=self.score_bucket_stats(),
            churn_rate=self.churn_rate(),
            macro_veto_rate=self.macro_veto_rate(),
            rolling_sharpe=self.rolling_sharpe(90),
        )


def _is_floaty(s) -> bool:
    try:
        float(str(s).strip())
        return True
    except (TypeError, ValueError):
        return False


# ===========================================================================
# 2. HypothesisGenerator
# ===========================================================================
class HypothesisGenerator:
    """Deterministic, rule-based hypothesis generation from a KaizenDigest.

    Generation is *pure*: it evaluates the rules and returns candidate
    hypotheses. State-aware filtering (skip-if-tested, 14-day re-queue, the
    new-signal cadence) is handled by ``run_hypothesis_cycle`` so this class
    has no side effects and is trivially testable.
    """

    # Minimum closed-trade count below which win-rate-dependent rules are
    # suppressed (sample too small to be meaningful).
    MIN_CLOSED_FOR_STATS = 10

    def generate(self, digest: KaizenDigest) -> List[KaizenHypothesis]:
        out: List[KaizenHypothesis] = []
        have_stats = digest.n_closed_trades >= self.MIN_CLOSED_FOR_STATS

        # --- Priority 1 ---------------------------------------------------
        if have_stats and digest.churn_rate > 0.05:
            out.append(self._churn_guard(digest))

        fut = digest.layer_stats.get("FUTURES")
        if fut and fut.n_trades >= 3 and fut.win_rate == 0.0:
            out.append(self._futures_pause(digest, fut))

        if have_stats and digest.macro_veto_rate > 0.15:
            out.append(self._macro_entry_gate(digest))

        # --- Priority 2 ---------------------------------------------------
        if have_stats and digest.rolling_win_rate < 0.38 and digest.expectancy < -50:
            out.extend(self._entry_threshold_up(digest))

        bucket = digest.score_bucket_stats.get("7.8-8.2")
        if have_stats and bucket and bucket.n_trades >= 5 and bucket.win_rate < 0.30:
            out.append(self._score_bucket_filter(digest, bucket))

        if have_stats and digest.avg_hold_days < 1.5:
            out.append(self._hold_period(digest))

        if have_stats and digest.profit_factor < 0.8:
            out.append(self._sizing_reduction(digest))

        # --- Priority 3 (always; cadence-gated by the cycle) --------------
        out.append(self._new_signal_research(digest))
        return out

    # -- individual rule builders -----------------------------------------
    def _churn_guard(self, d: KaizenDigest) -> KaizenHypothesis:
        spec = _fmt_spec(
            status="BUILD",
            priority="P1 — CRITICAL",
            body=f"""**Trigger:** churn_rate = {d.churn_rate:.1%} (> 5% — same-day / <4h round-trips).
After the dedup fix this should be 0%. A non-zero churn rate means the duplicate-entry
guard is either missing or not loaded in the running bot.

**Spec:**
1. Verify `_duplicate_entry_blocked` is present in `swing_trading_bot_v2.py` (grep for the
   dedup guard). If MISSING — file a bug to `agents/human_action_required.md` and the
   coordinator queue; do not self-patch order paths.
2. If PRESENT — confirm the running instance was restarted AFTER the dedup-guard commit
   (source mtime vs bot process start). If stale, restart via poison pill and re-verify.
3. Log "dedup active, investigating churn source" with the offending symbols/dates pulled
   from `data/trade_log.jsonl` (records where entry_date == exit_date).

**Output:** root cause + either a filed bug or a stale-instance restart confirmation.""",
            tag="NIGHT_REVIEW_CHURN_GUARD",
        )
        return KaizenHypothesis(
            id="K_CHURN_GUARD",
            category="monitoring",
            title="Churn guard — same-day round-trips above threshold",
            spec=spec,
            priority=1,
            auto_implement=False,
            tag="NIGHT_REVIEW_CHURN_GUARD",
        )

    def _futures_pause(self, d: KaizenDigest, fut: LayerStat) -> KaizenHypothesis:
        spec = _fmt_spec(
            status="BUILD",
            priority="P1 — CRITICAL",
            body=f"""**Trigger:** FUTURES layer win_rate = 0% over {fut.n_trades} closed trades
(expectancy {fut.expectancy:+.2f}/trade).

**Spec:** Run the backtester / live-replay with the FUTURES layer disabled and compare total
OOS Sharpe vs the live baseline. If OOS Sharpe >= baseline (i.e. the layer adds no edge),
implement the pause:
- Add `FUTURES_LAYER_ENABLED = False` as a logic flag (NOT in config.py) and gate the FUTURES
  *entry* call; leave the *exit* path ungated so open risk winds down cleanly.
- Add/extend a test asserting no FUTURES entry fires when disabled and exits still run.

When the backtest passes, the quant-analyst writes:
`IMPLEMENT_NOW: K_FUTURES_PAUSE OOS_SHARPE_DELTA=+0.XX CONFIG_KEY=FUTURES_LAYER_ENABLED NEW_VALUE=False`
and the AutoImplementer records the override in `kaizen_patches.py`.""",
            tag="NIGHT_KAIZEN_K3_FUTURES_PAUSE",
        )
        return KaizenHypothesis(
            id="K_FUTURES_PAUSE",
            category="layer_pause",
            title="Pause FUTURES layer (zero win rate)",
            spec=spec,
            priority=1,
            auto_implement=True,
            tag="NIGHT_KAIZEN_K3_FUTURES_PAUSE",
        )

    def _macro_entry_gate(self, d: KaizenDigest) -> KaizenHypothesis:
        spec = _fmt_spec(
            status="BUILD",
            priority="P1 — CRITICAL",
            body=f"""**Trigger:** macro_veto_rate = {d.macro_veto_rate:.1%} of exits carry a macro veto
(> 15%). Entries are being taken into a macro bias that later forces a veto-close.

**Spec:** Backtest an entry gate that blocks entries whose direction contradicts the
point-in-time macro bias (block longs under a bearish bias, shorts under a bullish bias —
no look-ahead). Compare OOS Sharpe with/without the gate. Implement if OOS Sharpe improves
by >= 0.10.

When the backtest passes, the quant-analyst writes:
`IMPLEMENT_NOW: K_MACRO_ENTRY_GATE OOS_SHARPE_DELTA=+0.XX CONFIG_KEY=MACRO_GATE_ENTRIES NEW_VALUE=True`""",
            tag="NIGHT_KAIZEN_K5_MACRO_ENTRY",
        )
        return KaizenHypothesis(
            id="K_MACRO_ENTRY_GATE",
            category="entry_filter",
            title="Gate entries on contradictory macro bias",
            spec=spec,
            priority=1,
            auto_implement=True,
            tag="NIGHT_KAIZEN_K5_MACRO_ENTRY",
        )

    def _entry_threshold_up(self, d: KaizenDigest) -> List[KaizenHypothesis]:
        hyps: List[KaizenHypothesis] = []
        for value in ("8.05", "8.30"):
            tag = f"NIGHT_KAIZEN_K2_THRESHOLD_SWEEP_{value}"
            spec = _fmt_spec(
                status="BUILD",
                priority="P2 — HIGH",
                body=f"""**Trigger:** rolling win rate {d.rolling_win_rate:.1%} (< 38%) AND
expectancy {d.expectancy:+.2f}/trade (< -50). The entry gate is admitting too many losers.

**Spec:** Walk-forward sweep of `SWING_MIN_SCORE` over 7.80 (baseline) / 8.05 / 8.30. Report
OOS Sharpe, win rate, trade count and max drawdown per value (keep `WF_SPLIT_DATE` stable).
Implement the value with the highest OOS Sharpe (provided n stays adequate).

This hypothesis is the **{value}** arm of the sweep. When the winning value is {value}, the
quant-analyst writes:
`IMPLEMENT_NOW: K_ENTRY_THRESHOLD_UP_{value} OOS_SHARPE_DELTA=+0.XX CONFIG_KEY=SWING_MIN_SCORE NEW_VALUE={value}`""",
                tag=tag,
            )
            hyps.append(KaizenHypothesis(
                id=f"K_ENTRY_THRESHOLD_UP_{value}",
                category="entry_filter",
                title=f"Raise SWING_MIN_SCORE to {value}",
                spec=spec,
                priority=2,
                auto_implement=True,
                tag=tag,
            ))
        return hyps

    def _score_bucket_filter(self, d: KaizenDigest, b: ScoreBucketStat) -> KaizenHypothesis:
        spec = _fmt_spec(
            status="BUILD",
            priority="P2 — HIGH",
            body=f"""**Trigger:** the 7.8-8.2 score bucket wins only {b.win_rate:.1%} over
{b.n_trades} trades (< 30%). The lowest-conviction admitted band is a net drag.

**Spec:** Remove the 7.80-8.19 bucket by raising `SWING_MIN_SCORE` to 8.20. Backtest
(walk-forward, stable split). Implement if OOS Sharpe improves.

When the backtest passes, the quant-analyst writes:
`IMPLEMENT_NOW: K_SCORE_BUCKET_FILTER OOS_SHARPE_DELTA=+0.XX CONFIG_KEY=SWING_MIN_SCORE NEW_VALUE=8.20`""",
            tag="NIGHT_KAIZEN_K2_SCORE_BUCKET",
        )
        return KaizenHypothesis(
            id="K_SCORE_BUCKET_FILTER",
            category="entry_filter",
            title="Drop the 7.8-8.2 score bucket (raise floor to 8.20)",
            spec=spec,
            priority=2,
            auto_implement=True,
            tag="NIGHT_KAIZEN_K2_SCORE_BUCKET",
        )

    def _hold_period(self, d: KaizenDigest) -> KaizenHypothesis:
        spec = _fmt_spec(
            status="BUILD",
            priority="P2 — HIGH",
            body=f"""**Trigger:** avg hold = {d.avg_hold_days:.2f} days (< 1.5). Genuine trades are
exiting too fast — the trailing stop may be too tight.

**Spec:** Backtest a trailing-stop multiplier sweep (1.0x / 1.5x / 2.0x ATR). Report OOS
Sharpe per value; implement the highest. **Needs quant-analyst review before any live change**
(this is not auto-applied).""",
            tag="NIGHT_KAIZEN_EXIT_MULTIPLIER",
        )
        return KaizenHypothesis(
            id="K_HOLD_PERIOD",
            category="exit",
            title="Trailing-stop multiplier sweep (hold period too short)",
            spec=spec,
            priority=2,
            auto_implement=False,
            tag="NIGHT_KAIZEN_EXIT_MULTIPLIER",
        )

    def _sizing_reduction(self, d: KaizenDigest) -> KaizenHypothesis:
        spec = _fmt_spec(
            status="BUILD",
            priority="P2 — HIGH",
            body=f"""**Trigger:** profit factor = {d.profit_factor:.2f} (< 0.8). Gross losses
exceed gross wins — losers are too large relative to winners.

**Spec:** Backtest position size at 75% and 50% of current; implement the highest OOS Sharpe.
**Touches sizing in config.py — coordinator sign-off REQUIRED; this item only queues the
research, it is never auto-applied.**""",
            tag="NIGHT_KAIZEN_SIZING",
        )
        return KaizenHypothesis(
            id="K_SIZING_REDUCTION",
            category="sizing",
            title="Reduce position size (profit factor < 0.8)",
            spec=spec,
            priority=2,
            auto_implement=False,
            tag="NIGHT_KAIZEN_SIZING",
        )

    def _new_signal_research(self, d: KaizenDigest) -> KaizenHypothesis:
        spec = _fmt_spec(
            status="BUILD",
            priority="P3 — MEDIUM (standing research)",
            body="""**Standing task:** research one new signal candidate from the academic
literature (SSRN / CFA Research Foundation). Rotate focus across: overnight gap-fill rate,
earnings-revision momentum, institutional-accumulation proxy.

**Spec:** propose the candidate signal, its data source, the backtest design to validate it,
and the expected OOS effect on Sharpe. **Research only — needs quant-analyst review; never
auto-applied.** Regenerated on a 14-day cadence.""",
            tag="NIGHT_KAIZEN_SIGNAL_RESEARCH",
        )
        return KaizenHypothesis(
            id="K_NEW_SIGNAL_RESEARCH",
            category="research",
            title="Research one new signal candidate (standing)",
            spec=spec,
            priority=3,
            auto_implement=False,
            tag="NIGHT_KAIZEN_SIGNAL_RESEARCH",
        )


def _fmt_spec(status: str, priority: str, body: str, tag: str) -> str:
    """Render a hypothesis spec in the existing N-NNN queue markdown style."""
    return (
        f"**Status:** {status} — autonomous Kaizen hypothesis. NO `config.py`, NO orders.\n"
        f"**Owner:** `quant-analyst`\n"
        f"**Priority:** {priority}\n\n"
        f"{body}\n\n"
        f"**Tag:** {tag}"
    )


# ===========================================================================
# 3. KaizenState
# ===========================================================================
class KaizenState:
    """Durable ledger of which hypotheses have been queued / implemented."""

    def __init__(self, path: Path = STATE_PATH, today: Optional[date] = None):
        self.path = Path(path)
        self.today = today or date.today()
        self._data = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                logger.warning("kaizen_state corrupt; starting fresh")
                data = {}
        else:
            data = {}
        data.setdefault("tested", {})
        data.setdefault("implemented", [])
        data.setdefault("last_digest", None)
        data.setdefault("cycle_count", 0)
        return data

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self._data, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    # -- queries -----------------------------------------------------------
    def is_tested(self, hypothesis_id: str) -> bool:
        return hypothesis_id in self._data["tested"]

    def is_implemented(self, hypothesis_id: str) -> bool:
        if hypothesis_id in self._data["implemented"]:
            return True
        entry = self._data["tested"].get(hypothesis_id)
        return bool(entry and entry.get("implemented"))

    def get_days_since_queued(self, hypothesis_id: str) -> int:
        entry = self._data["tested"].get(hypothesis_id)
        if not entry or not entry.get("last_queued"):
            return 10 ** 6  # effectively "never queued"
        try:
            last = datetime.fromisoformat(entry["last_queued"]).date()
        except ValueError:
            return 10 ** 6
        return (self.today - last).days

    # -- mutations ---------------------------------------------------------
    def mark_queued(self, hypothesis_id: str) -> None:
        today_s = self.today.isoformat()
        entry = self._data["tested"].get(hypothesis_id)
        if entry is None:
            self._data["tested"][hypothesis_id] = {
                "first_seen": today_s,
                "last_queued": today_s,
                "result": None,
                "implemented": False,
            }
        else:
            entry["last_queued"] = today_s

    def mark_implemented(self, hypothesis_id: str, result: Optional[str] = None) -> None:
        today_s = self.today.isoformat()
        entry = self._data["tested"].setdefault(hypothesis_id, {
            "first_seen": today_s,
            "last_queued": today_s,
            "result": None,
            "implemented": False,
        })
        entry["implemented"] = True
        if result is not None:
            entry["result"] = result
        if hypothesis_id not in self._data["implemented"]:
            self._data["implemented"].append(hypothesis_id)

    def record_digest(self, digest: KaizenDigest) -> None:
        self._data["last_digest"] = digest.as_of
        self._data["cycle_count"] = int(self._data.get("cycle_count", 0)) + 1

    @property
    def cycle_count(self) -> int:
        return int(self._data.get("cycle_count", 0))


# ===========================================================================
# 4. QueueWriter
# ===========================================================================
class QueueWriter:
    """Appends hypotheses to agents/agent_night_queue.md, de-duped by tag."""

    _N_RE = re.compile(r"^##\s+N-(\d+):", re.MULTILINE)

    def __init__(self, path: Path = NIGHT_QUEUE_PATH, today: Optional[date] = None):
        self.path = Path(path)
        self.today = today or date.today()

    def _read(self) -> str:
        if self.path.exists():
            return self.path.read_text(encoding="utf-8")
        return ""

    def _max_n(self, text: str) -> int:
        nums = [int(m) for m in self._N_RE.findall(text)]
        return max(nums) if nums else 0

    def tag_present(self, text: str, tag: str) -> bool:
        return tag in text

    def append_hypotheses(self, hyps: Iterable[KaizenHypothesis]) -> List[str]:
        """Append each hypothesis as a new N-NNN BUILD item.

        Returns the list of hypothesis ids actually written (tag-deduped).
        """
        text = self._read()
        next_n = self._max_n(text) + 1
        written: List[str] = []
        new_blocks: List[str] = []
        # Track tags both already-in-file and queued this call so we never
        # write the same tag twice.
        seen_tags = set()
        for h in hyps:
            if self.tag_present(text, h.tag) or h.tag in seen_tags:
                logger.info("queue: tag %s already present — skipping %s", h.tag, h.id)
                continue
            seen_tags.add(h.tag)
            block = self._render_block(next_n, h)
            new_blocks.append(block)
            written.append(h.id)
            next_n += 1
        if new_blocks:
            payload = "\n".join(new_blocks)
            with self.path.open("a", encoding="utf-8") as fh:
                if text and not text.endswith("\n"):
                    fh.write("\n")
                fh.write("\n" + payload)
        return written

    def _render_block(self, n: int, h: KaizenHypothesis) -> str:
        stamp = self.today.isoformat()
        return (
            f"<!-- BUILD | Kaizen {h.id} {stamp} -->\n"
            f"## N-{n:03d}: {h.title} — BUILD\n\n"
            f"**Kaizen-ID:** `{h.id}`  **Category:** {h.category}  "
            f"**Auto-implement:** {h.auto_implement}\n\n"
            f"{h.spec}\n\n"
            f"---\n"
        )


# ===========================================================================
# 5. AutoImplementer
# ===========================================================================
# IMPLEMENT_NOW: <id> OOS_SHARPE_DELTA=+0.XX CONFIG_KEY=<key> NEW_VALUE=<value>
_IMPLEMENT_RE = re.compile(
    r"IMPLEMENT_NOW:\s*(?P<id>\S+)\s+"
    r"OOS_SHARPE_DELTA=(?P<delta>\S+)\s+"
    r"CONFIG_KEY=(?P<key>\S+)\s+"
    r"NEW_VALUE=(?P<value>\S+)"
)

_PATCH_MARKER = "# === AUTO-GENERATED PATCHES (managed by kaizen_engine.AutoImplementer) ==="


def _is_auto_implementable(hypothesis_id: str) -> bool:
    return hypothesis_id.startswith(AUTO_IMPLEMENTABLE_PREFIXES)


def _coerce_value(raw: str):
    """Parse a NEW_VALUE token into a Python literal (bool/int/float/str)."""
    low = raw.lower()
    if low in ("true", "false"):
        return low == "true"
    if low in ("none", "null"):
        return None
    try:
        if "." in raw or "e" in low:
            return float(raw)
        return int(raw)
    except ValueError:
        return raw.strip("\"'")


@dataclass
class ImplementDirective:
    hypothesis_id: str
    delta: str
    config_key: str
    value: object


class AutoImplementer:
    """Applies backtest-passed parameter changes recorded by the quant agent."""

    def __init__(
        self,
        quant_log_path: Path = QUANT_LOG_PATH,
        patches_path: Path = PATCHES_PATH,
        state: Optional[KaizenState] = None,
        today: Optional[date] = None,
    ):
        self.quant_log_path = Path(quant_log_path)
        self.patches_path = Path(patches_path)
        self.state = state
        self.today = today or date.today()

    def parse_directives(self) -> List[ImplementDirective]:
        if not self.quant_log_path.exists():
            return []
        text = self.quant_log_path.read_text(encoding="utf-8")
        out: List[ImplementDirective] = []
        for m in _IMPLEMENT_RE.finditer(text):
            out.append(ImplementDirective(
                hypothesis_id=m.group("id"),
                delta=m.group("delta"),
                config_key=m.group("key"),
                value=_coerce_value(m.group("value")),
            ))
        return out

    def run(self) -> List[dict]:
        """Process all IMPLEMENT_NOW directives. Returns a list of action dicts."""
        actions: List[dict] = []
        for d in self.parse_directives():
            if self.state and self.state.is_implemented(d.hypothesis_id):
                continue  # already applied (or reverted — do not re-add)
            if not _is_auto_implementable(d.hypothesis_id):
                msg = (f"{d.hypothesis_id} backtest passed (Δ{d.delta}) — "
                       f"review-only, needs coordinator sign-off for {d.config_key}")
                logger.info("auto-implement: %s", msg)
                _append_quant_log_line(self.quant_log_path,
                                       f"KAIZEN_REVIEW_READY: {msg}", self.today)
                actions.append({"id": d.hypothesis_id, "action": "review_required",
                                "config_key": d.config_key})
                continue
            self._apply_patch(d)
            if self.state:
                self.state.mark_implemented(d.hypothesis_id, result=f"OOS_SHARPE_DELTA={d.delta}")
            line = (f"KAIZEN_IMPLEMENTED: {d.hypothesis_id} -> "
                    f"{d.config_key}={d.value!r} (OOS_SHARPE_DELTA={d.delta}) "
                    f"written to kaizen_patches.py")
            logger.info("auto-implement: %s", line)
            _append_quant_log_line(self.quant_log_path, line, self.today)
            actions.append({"id": d.hypothesis_id, "action": "patched",
                            "config_key": d.config_key, "value": d.value})
        return actions

    def _apply_patch(self, d: ImplementDirective) -> None:
        """Append/replace a patch line in kaizen_patches.py managed section.

        Each patch is recorded as a self-documenting assignment into
        KAIZEN_PATCHES so the coordinator can revert by deleting the line.
        """
        if not self.patches_path.exists():
            self.patches_path.write_text(_DEFAULT_PATCHES_FILE, encoding="utf-8")
        text = self.patches_path.read_text(encoding="utf-8")
        if _PATCH_MARKER not in text:
            text = text.rstrip() + "\n\n" + _PATCH_MARKER + "\n"
        line = (f'KAIZEN_PATCHES[{d.config_key!r}] = {d.value!r}  '
                f'# kaizen:{d.hypothesis_id} applied:{self.today.isoformat()} '
                f'delta:{d.delta}')
        # Replace any prior assignment for the same key, else append.
        key_re = re.compile(
            r"^KAIZEN_PATCHES\[" + re.escape(repr(d.config_key)) + r"\].*$",
            re.MULTILINE,
        )
        if key_re.search(text):
            text = key_re.sub(line, text)
        else:
            text = text.rstrip() + "\n" + line + "\n"
        self.patches_path.write_text(text, encoding="utf-8")


_DEFAULT_PATCHES_FILE = '''"""
kaizen_patches.py — autonomous parameter patches applied by kaizen_engine.

Each patch records: hypothesis_id, applied_at, and new value (as an inline
comment on the assignment line). The live bot imports this at startup:

    from kaizen_patches import *

Coordinator can revert any patch by deleting the relevant line below.
Patches are written by kaizen_engine.AutoImplementer; do not hand-edit the
managed section other than to delete a line to revert.
"""

KAIZEN_PATCHES: dict = {}  # populated by AutoImplementer

''' + _PATCH_MARKER + "\n"


def _append_quant_log_line(path: Path, line: str, today: date) -> None:
    """Append a single tagged line to agents/agent_quant_log.md."""
    stamp = today.isoformat()
    block = f"\n<!-- KAIZEN_CYCLE {stamp} -->\n_{stamp}_ — {line}\n"
    try:
        with Path(path).open("a", encoding="utf-8") as fh:
            fh.write(block)
    except OSError as exc:
        logger.error("could not append to quant log: %s", exc)


# ===========================================================================
# Main entry point
# ===========================================================================
def _in_off_peak() -> bool:
    try:
        import batture_time
        return batture_time.current_mode() == "off_peak"
    except Exception as exc:  # noqa: BLE001 — never let a clock import crash the cycle
        logger.warning("batture_time unavailable (%s); treating as off_peak", exc)
        return True


def run_hypothesis_cycle(force: bool = False) -> dict:
    """Run one Kaizen cycle.

    Reads live performance, generates hypotheses, queues the new/stale ones to
    the night queue, applies any backtest-passed auto-implementable changes,
    and records a KAIZEN_CYCLE entry to the quant log.

    Only runs inside the off-peak window unless ``force=True``.

    Returns a summary dict:
        {hypotheses_generated, hypotheses_queued, hypotheses_skipped,
         implementations_applied}
    """
    if not force and not _in_off_peak():
        logger.info("kaizen: not off_peak and force=False — skipping cycle")
        return {
            "skipped": "not_off_peak",
            "hypotheses_generated": 0,
            "hypotheses_queued": 0,
            "hypotheses_skipped": 0,
            "implementations_applied": 0,
        }

    today = date.today()
    # Read path globals at call time (not via constructor default args, which
    # bind at def-time) so the cycle honours any runtime/test path overrides.
    state = KaizenState(path=STATE_PATH, today=today)

    # 1. Digest live performance.
    digest = PerformanceDigest(
        trade_log_path=TRADE_LOG_PATH,
        equity_log_path=EQUITY_LOG_PATH,
        stop_autopsy_path=STOP_AUTOPSY_PATH,
    ).build()

    # 2. Generate candidate hypotheses (pure).
    candidates = HypothesisGenerator().generate(digest)

    # 3. State-aware filtering -> the ones to queue this cycle.
    to_queue: List[KaizenHypothesis] = []
    skipped = 0
    for h in candidates:
        if h.id == "K_NEW_SIGNAL_RESEARCH":
            # Standing research: only re-queue on the cadence.
            if state.is_tested(h.id) and state.get_days_since_queued(h.id) < NEW_SIGNAL_CADENCE_DAYS:
                skipped += 1
                continue
            to_queue.append(h)
            continue
        if state.is_implemented(h.id):
            skipped += 1
            continue
        if state.is_tested(h.id):
            # Re-queue only if it has gone stale without resolution.
            if state.get_days_since_queued(h.id) < REQUEUE_STALE_DAYS:
                skipped += 1
                continue
        to_queue.append(h)

    # 4. Write to the night queue (tag-deduped against the live file).
    queued_ids = QueueWriter(path=NIGHT_QUEUE_PATH, today=today).append_hypotheses(to_queue)
    for hid in queued_ids:
        state.mark_queued(hid)

    # 5. Apply any backtest-passed auto-implementable changes.
    implementer = AutoImplementer(
        quant_log_path=QUANT_LOG_PATH,
        patches_path=PATCHES_PATH,
        state=state,
        today=today,
    )
    applied = implementer.run()

    # 6. Persist state + log the cycle.
    state.record_digest(digest)
    state.save()

    summary = {
        "hypotheses_generated": len(candidates),
        "hypotheses_queued": len(queued_ids),
        "hypotheses_skipped": skipped + (len(to_queue) - len(queued_ids)),
        "implementations_applied": len(applied),
        "queued_ids": queued_ids,
        "cycle_count": state.cycle_count,
    }
    _log_cycle(digest, summary, today)
    return summary


def _log_cycle(digest: KaizenDigest, summary: dict, today: date) -> None:
    """Write the KAIZEN_CYCLE block to agents/agent_quant_log.md."""
    stamp = today.isoformat()
    lines = [
        f"\n<!-- KAIZEN_CYCLE {stamp} -->",
        f"## {stamp} — Kaizen cycle #{summary.get('cycle_count')} [KAIZEN_CYCLE]",
        "",
        f"_Autonomous self-improvement cycle. Digest as-of {digest.as_of}._",
        "",
        f"- closed trades: {digest.n_closed_trades} | "
        f"win rate (60d): {digest.rolling_win_rate:.1%} | "
        f"expectancy: {digest.expectancy:+.2f} | "
        f"profit factor: {digest.profit_factor:.2f}",
        f"- avg hold: {digest.avg_hold_days:.2f}d | churn: {digest.churn_rate:.1%} | "
        f"macro-veto: {digest.macro_veto_rate:.1%} | Sharpe (90d): {digest.rolling_sharpe:.2f}",
        f"- hypotheses generated={summary['hypotheses_generated']} "
        f"queued={summary['hypotheses_queued']} skipped={summary['hypotheses_skipped']} "
        f"implemented={summary['implementations_applied']}",
    ]
    if summary.get("queued_ids"):
        lines.append(f"- queued: {', '.join(summary['queued_ids'])}")
    lines.append("")
    try:
        with QUANT_LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    except OSError as exc:
        logger.error("could not write KAIZEN_CYCLE log: %s", exc)


if __name__ == "__main__":
    import argparse

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="BattureBot autonomous Kaizen engine")
    parser.add_argument("--force", action="store_true",
                        help="Run even outside the off-peak window.")
    args = parser.parse_args()
    print(json.dumps(run_hypothesis_cycle(force=args.force), indent=2))
