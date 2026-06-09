"""
daily_review.py — Self-improvement loop for the swing trading bot suite.

Reads the structured trade log written by swing_trading_bot_v2.py, analyses
win/loss patterns by signal type and macro state, then sends the summary to
Claude for specific threshold and logic recommendations.  The Claude response
is written to data/daily_review_YYYY-MM-DD.txt.

Trade log format (C:\\Users\\kewjr\\data\\trade_log.jsonl):
  One JSON object per line:
  {
    "date": "YYYY-MM-DD",
    "symbol": str,
    "layer": str,
    "entry_date": str,
    "exit_date": str,
    "entry_price": float,
    "exit_price": float,
    "pnl": float,
    "pnl_pct": float,
    "exit_reason": str,          # "stop_loss" | "partial_tp" | "full_tp" | "time_stop"
    "signals_at_entry": dict,    # {"signals_triggered": [...], "regime": str, "atr": float}
    "macro_state_at_entry": dict,
    "score": float,
    "hold_days": int
  }
"""

import json
import logging
import os
from collections import defaultdict
from datetime import date
from typing import Dict, List, Optional

import anthropic
from config import ANTHROPIC_API_KEY
from performance_tracker import (
    compute_sharpe,
    compute_trade_sharpe,
    format_sharpe_summary,
)

logger = logging.getLogger(__name__)

TRADE_LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "trade_log.jsonl")
REVIEW_DIR     = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")

# Daily review is routine descriptive analysis — Sonnet is adequate and far
# cheaper. Reserve Opus for a materially bad day worth a deeper post-mortem:
# real losses whose aggregate P&L is worse than REVIEW_OPUS_LOSS_PNL. This is
# the historical source of off-hours Opus spend (was hardcoded to Opus for
# every review).
REVIEW_MODEL_ROUTINE = "claude-sonnet-4-6"
REVIEW_MODEL_OPUS    = "claude-opus-4-6"
REVIEW_OPUS_LOSS_PNL = -500.0   # total losing-trade P&L below this escalates


def select_review_model(loss_analysis: dict) -> str:
    """Choose the model for the daily-review commentary.

    Opus only when the day had actual losses AND their aggregate P&L is worse
    than REVIEW_OPUS_LOSS_PNL; otherwise Sonnet. loss_analysis is the dict
    returned by analyze_losses (total_losses, total_loss_pnl, ...).
    """
    costly_day = (
        loss_analysis.get("total_losses", 0) > 0
        and loss_analysis.get("total_loss_pnl", 0.0) < REVIEW_OPUS_LOSS_PNL
    )
    return REVIEW_MODEL_OPUS if costly_day else REVIEW_MODEL_ROUTINE


# ─────────────────────────────────────────────────────────────────────────────
# 1. Load
# ─────────────────────────────────────────────────────────────────────────────

def load_trade_log() -> List[dict]:
    """Read trade_log.jsonl and return a list of trade dicts. Returns [] if file absent."""
    if not os.path.exists(TRADE_LOG_PATH):
        logger.info(f"Trade log not found at {TRADE_LOG_PATH}.")
        return []
    trades = []
    with open(TRADE_LOG_PATH, "r", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                trades.append(json.loads(line))
            except json.JSONDecodeError as e:
                logger.warning(f"Skipping malformed line {lineno}: {e}")
    logger.info(f"Loaded {len(trades)} trade(s) from log.")
    return trades


# ─────────────────────────────────────────────────────────────────────────────
# 2. Loss analysis
# ─────────────────────────────────────────────────────────────────────────────

def analyze_losses(trades: List[dict]) -> dict:
    """
    Group losing trades by exit_reason, signal patterns, and macro_state.

    Returns
    -------
    dict with keys:
      by_exit_reason   : {exit_reason: [trade, ...]}
      by_regime        : {regime: {"count": int, "avg_pnl_pct": float}}
      signal_loss_freq : {signal_name: count_of_appearances_in_losing_trades}
      worst_trades     : top-5 by pnl_pct (most negative)
    """
    losses = [t for t in trades if t.get("pnl", 0) < 0]

    by_exit_reason: dict = defaultdict(list)
    by_regime: dict = defaultdict(lambda: {"count": 0, "total_pnl_pct": 0.0})
    signal_loss_freq: dict = defaultdict(int)

    for t in losses:
        reason = t.get("exit_reason", "unknown")
        by_exit_reason[reason].append(t)

        regime = t.get("signals_at_entry", {}).get("regime", "unknown")
        by_regime[regime]["count"] += 1
        by_regime[regime]["total_pnl_pct"] += t.get("pnl_pct", 0.0)

        for sig in t.get("signals_at_entry", {}).get("signals_triggered", []):
            signal_loss_freq[sig] += 1

    regime_summary = {
        r: {
            "count": v["count"],
            "avg_pnl_pct": v["total_pnl_pct"] / v["count"] if v["count"] else 0.0,
        }
        for r, v in by_regime.items()
    }

    worst = sorted(losses, key=lambda t: t.get("pnl_pct", 0))[:5]

    return {
        "total_losses": len(losses),
        "total_loss_pnl": sum(t.get("pnl", 0.0) for t in losses),
        "by_exit_reason": {k: len(v) for k, v in by_exit_reason.items()},
        "by_regime": regime_summary,
        "signal_loss_freq": dict(sorted(signal_loss_freq.items(), key=lambda x: -x[1])),
        "worst_trades": [
            {k: t[k] for k in ("symbol", "pnl_pct", "exit_reason", "hold_days", "score") if k in t}
            for t in worst
        ],
    }


# ─────────────────────────────────────────────────────────────────────────────
# 3. Win analysis
# ─────────────────────────────────────────────────────────────────────────────

def analyze_wins(trades: List[dict]) -> dict:
    """
    Identify common signal combinations and conditions in profitable trades.

    Returns
    -------
    dict with keys:
      total_wins            : int
      by_regime             : {regime: {"count": int, "avg_pnl_pct": float}}
      signal_win_freq       : {signal_name: count}
      top_signal_combos     : top-5 signal combinations by avg_pnl_pct
      best_trades           : top-5 by pnl_pct
    """
    wins = [t for t in trades if t.get("pnl", 0) >= 0]

    by_regime: dict = defaultdict(lambda: {"count": 0, "total_pnl_pct": 0.0})
    signal_win_freq: dict = defaultdict(int)
    combo_stats: dict = defaultdict(lambda: {"count": 0, "total_pnl_pct": 0.0})

    for t in wins:
        regime = t.get("signals_at_entry", {}).get("regime", "unknown")
        by_regime[regime]["count"] += 1
        by_regime[regime]["total_pnl_pct"] += t.get("pnl_pct", 0.0)

        sigs = sorted(t.get("signals_at_entry", {}).get("signals_triggered", []))
        for s in sigs:
            signal_win_freq[s] += 1

        if sigs:
            combo_key = " + ".join(sigs)
            combo_stats[combo_key]["count"] += 1
            combo_stats[combo_key]["total_pnl_pct"] += t.get("pnl_pct", 0.0)

    regime_summary = {
        r: {
            "count": v["count"],
            "avg_pnl_pct": v["total_pnl_pct"] / v["count"] if v["count"] else 0.0,
        }
        for r, v in by_regime.items()
    }

    top_combos = sorted(
        [
            {
                "combo": k,
                "count": v["count"],
                "avg_pnl_pct": v["total_pnl_pct"] / v["count"] if v["count"] else 0.0,
            }
            for k, v in combo_stats.items()
        ],
        key=lambda x: -x["avg_pnl_pct"],
    )[:5]

    best = sorted(wins, key=lambda t: -t.get("pnl_pct", 0))[:5]

    return {
        "total_wins": len(wins),
        "by_regime": regime_summary,
        "signal_win_freq": dict(sorted(signal_win_freq.items(), key=lambda x: -x[1])),
        "top_signal_combos": top_combos,
        "best_trades": [
            {k: t[k] for k in ("symbol", "pnl_pct", "exit_reason", "hold_days", "score") if k in t}
            for t in best
        ],
    }


# ─────────────────────────────────────────────────────────────────────────────
# 4. Signal accuracy
# ─────────────────────────────────────────────────────────────────────────────

def compute_signal_accuracy(trades: List[dict]) -> Dict[str, dict]:
    """
    For each signal type present in signals_at_entry, compute win rate,
    trade count, and average P&L percentage when that signal was active.

    Returns
    -------
    {
      signal_name: {
        "win_rate":    float,   # 0.0 – 1.0
        "count":       int,
        "avg_pnl_pct": float,
      },
      ...
    }
    """
    stats: dict = defaultdict(lambda: {"wins": 0, "count": 0, "total_pnl_pct": 0.0})

    for t in trades:
        is_win = t.get("pnl", 0) >= 0
        pnl_pct = t.get("pnl_pct", 0.0)
        for sig in t.get("signals_at_entry", {}).get("signals_triggered", []):
            stats[sig]["count"] += 1
            stats[sig]["total_pnl_pct"] += pnl_pct
            if is_win:
                stats[sig]["wins"] += 1

    return {
        sig: {
            "win_rate":    v["wins"] / v["count"] if v["count"] else 0.0,
            "count":       v["count"],
            "avg_pnl_pct": v["total_pnl_pct"] / v["count"] if v["count"] else 0.0,
        }
        for sig, v in sorted(stats.items(), key=lambda x: -x[1]["count"])
    }


# ─────────────────────────────────────────────────────────────────────────────
# 5. Prompt builder
# ─────────────────────────────────────────────────────────────────────────────

def generate_review_prompt(
    win_analysis: dict,
    loss_analysis: dict,
    signal_accuracy: dict,
    equity_sharpe: Optional[dict] = None,
    trade_sharpe:  Optional[dict] = None,
) -> str:
    """Build a structured prompt for Claude summarising trade outcomes and
    requesting specific, actionable threshold/logic recommendations.

    The Sharpe block lets Claude judge whether good P&L came from real
    risk-adjusted edge or just from running hot positions. When either
    Sharpe is ``None`` (insufficient history) the prompt still renders —
    the reviewer is told the sample is too small instead of being shown a
    misleading number.
    """

    win_str  = json.dumps(win_analysis,  indent=2)
    loss_str = json.dumps(loss_analysis, indent=2)
    acc_str  = json.dumps(signal_accuracy, indent=2)

    sharpe_line = format_sharpe_summary(equity_sharpe, trade_sharpe)
    sharpe_detail = json.dumps(
        {"equity_sharpe": equity_sharpe, "trade_sharpe": trade_sharpe},
        indent=2,
        default=str,
    )

    return f"""You are reviewing the recent performance of an automated swing trading bot.
Your job is to identify patterns in the data and provide specific, actionable
recommendations to improve the bot's logic, thresholds, and signal weighting.

═══════════════════════════════════════════
RISK-ADJUSTED PERFORMANCE (Sharpe)
═══════════════════════════════════════════
{sharpe_line}

Detail:
{sharpe_detail}

Interpret these together with the P&L tables below:
 - Equity Sharpe < 0.5 (annualized) → the equity curve is choppy; recent P&L
   may be more luck than edge even if win rate looks good.
 - Trade Sharpe < 0.3 → per-trade outcomes are too variable for the strategy
   to compound reliably — tighten exits or reduce position size.
 - Either metric showing "insufficient data" → don't infer anything from it
   yet; recommend collecting more days/trades before changing parameters.

═══════════════════════════════════════════
WINNING TRADE ANALYSIS
═══════════════════════════════════════════
{win_str}

═══════════════════════════════════════════
LOSING TRADE ANALYSIS
═══════════════════════════════════════════
{loss_str}

═══════════════════════════════════════════
SIGNAL ACCURACY (when signal was active at entry)
═══════════════════════════════════════════
{acc_str}

─────────────────────────────────────────────────────
QUESTIONS FOR YOUR REVIEW — answer each specifically:

1. THRESHOLD ADJUSTMENTS
   Which signals have a win_rate below 0.5 or negative avg_pnl_pct, and
   should their weight in the confluence score be reduced or removed entirely?
   Suggest a specific revised weight (0.0–2.0) for each underperforming signal.

2. REGIME SELECTIVITY
   Do TRENDING vs RANGING results show a strong difference in avg_pnl_pct?
   If yes, should MIN_SCORE_TREND or MIN_SCORE_RANGE be raised, and by how much?

3. EXIT REASON ANALYSIS
   Which exit_reason (stop_loss / partial_tp / full_tp / time_stop) accounts
   for the most loss? Suggest a concrete change to ATR_MULT_STOP, PARTIAL_TARGET,
   FULL_TARGET, or TIME_STOP_DAYS that would have improved the outcome.

4. WINNING SIGNAL COMBINATIONS
   List the top 1-2 signal combinations that should be prioritised (higher
   position sizing or a lower minimum confluence score requirement) based on
   their avg_pnl_pct and count.

5. NEXT STEPS
   One specific parameter change to implement before the next trading session,
   stated as: "Change <PARAMETER_NAME> from <old_value> to <new_value> because <reason>."
─────────────────────────────────────────────────────
"""


# ─────────────────────────────────────────────────────────────────────────────
# 6 & 7. Orchestrator
# ─────────────────────────────────────────────────────────────────────────────

def run_daily_review() -> None:
    """
    Full self-improvement pipeline:
      load → analyse → prompt → Claude → write review file.

    Output: C:\\Users\\kewjr\\data\\daily_review_YYYY-MM-DD.txt
    """
    today_str = date.today().isoformat()
    out_path = os.path.join(REVIEW_DIR, f"daily_review_{today_str}.txt")

    os.makedirs(REVIEW_DIR, exist_ok=True)

    trades = load_trade_log()
    if not trades:
        with open(out_path, "w", encoding="utf-8") as fh:
            fh.write("No trades to review.")
        logger.info(f"No trades — wrote placeholder to {out_path}")
        return

    win_analysis    = analyze_wins(trades)
    loss_analysis   = analyze_losses(trades)
    signal_accuracy = compute_signal_accuracy(trades)
    equity_sharpe   = compute_sharpe()
    trade_sharpe    = compute_trade_sharpe()

    prompt = generate_review_prompt(
        win_analysis,
        loss_analysis,
        signal_accuracy,
        equity_sharpe=equity_sharpe,
        trade_sharpe=trade_sharpe,
    )

    sharpe_summary = format_sharpe_summary(equity_sharpe, trade_sharpe)

    if not ANTHROPIC_API_KEY:
        logger.warning(
            "ANTHROPIC_API_KEY not set — writing analysis data without Claude commentary."
        )
        review_text = (
            f"Daily Review — {today_str}\n"
            "ANTHROPIC_API_KEY not configured. Raw analysis follows.\n\n"
            f"SHARPE:\n{sharpe_summary}\n\n"
            f"WINS:\n{json.dumps(win_analysis, indent=2)}\n\n"
            f"LOSSES:\n{json.dumps(loss_analysis, indent=2)}\n\n"
            f"SIGNAL ACCURACY:\n{json.dumps(signal_accuracy, indent=2)}\n"
        )
    else:
        client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
        review_model = select_review_model(loss_analysis)
        logger.info(
            f"Daily review model: {review_model} "
            f"(losses={loss_analysis.get('total_losses', 0)}, "
            f"loss_pnl={loss_analysis.get('total_loss_pnl', 0.0):.2f})"
        )
        try:
            response = client.messages.create(
                model=review_model,
                max_tokens=2048,
                messages=[{"role": "user", "content": prompt}],
            )
            claude_commentary = response.content[0].text
        except Exception as e:
            logger.error(f"Claude API call failed in daily review: {e}")
            claude_commentary = f"[Claude API error: {e}]"

        review_text = (
            f"Daily Review — {today_str}\n"
            f"Trades analysed: {len(trades)} "
            f"({win_analysis['total_wins']} wins, {loss_analysis['total_losses']} losses)\n"
            f"Sharpe: {sharpe_summary}\n"
            "═" * 60 + "\n"
            f"{claude_commentary}\n"
            "═" * 60 + "\n"
            f"RAW WIN DATA:\n{json.dumps(win_analysis, indent=2)}\n\n"
            f"RAW LOSS DATA:\n{json.dumps(loss_analysis, indent=2)}\n\n"
            f"SIGNAL ACCURACY:\n{json.dumps(signal_accuracy, indent=2)}\n"
        )

    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(review_text)

    logger.info(f"Daily review written to {out_path}")


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )
    run_daily_review()
