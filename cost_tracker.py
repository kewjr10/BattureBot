"""
cost_tracker.py - Daily Anthropic API spend estimator for BattureBot agents.

Estimates token consumption per agent per day by counting lines in each
agent's runner log and applying a per-turn token heuristic, then maps token
counts to dollars using each agent's model tier.

Model tiering (kept in sync with agents/agent_night_queue.md):
    overnight research (night, codebase, edgar)  -> claude-haiku-4-5
    intraday agents    (macro, swing, hold,
                        moonshot, wheel)         -> claude-sonnet-4-6
    high-conviction reasoning (composite >= 9.0) -> claude-fable-5

Heuristic (deliberately rough; goal is to flag runaway spend, not invoice):
    Each agent runner log line is treated as roughly one model turn.
    Per turn we assume:
        input_tokens  =  4000   (system prompt + tool results + history)
        output_tokens =  1500   (model response + tool calls)

Pricing per million tokens (USD, public Anthropic API list as of 2026):
    claude-haiku-4-5      input $1.00   / output $5.00
    claude-sonnet-4-6     input $3.00   / output $15.00
    claude-opus-4-7       input $15.00  / output $75.00
    claude-fable-5        input $10.00  / output $50.00

Outputs:
    logs/cost_estimate.log -- one block per run, timestamped
    Returns and prints a dict summary; non-zero exit if daily spend > threshold.

Run:
    python cost_tracker.py             # estimate today, log + print
    python cost_tracker.py --date 2026-05-28
    python cost_tracker.py --threshold 20.0
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import logging
import os
import sys
from typing import Dict, Tuple

LOG_DIR              = "logs"
COST_LOG_PATH        = os.path.join(LOG_DIR, "cost_estimate.log")
DAILY_BUDGET_USD     = 15.0           # flag if estimated daily spend exceeds this
TOKENS_INPUT_PER_TURN  = 4000
TOKENS_OUTPUT_PER_TURN = 1500

# Pricing per million tokens (USD).
MODEL_PRICING: Dict[str, Tuple[float, float]] = {
    "claude-haiku-4-5":  ( 1.00,  5.00),
    "claude-sonnet-4-6": ( 3.00, 15.00),
    "claude-opus-4-7":   (15.00, 75.00),
    "claude-fable-5":    (10.00, 50.00),  # Mythos-class, launched 2026-06-09
}

# Mapping from agent runner log filename to model tier. Add new agents here.
AGENT_MODEL_TIER: Dict[str, str] = {
    "agent_macro_runner.log":        "claude-sonnet-4-6",
    "agent_swing_runner.log":        "claude-sonnet-4-6",
    "agent_hold_runner.log":         "claude-sonnet-4-6",
    "agent_moonshot_runner.log":     "claude-sonnet-4-6",
    "agent_wheel_runner.log":        "claude-sonnet-4-6",
    "agent_coordinator_runner.log":  "claude-sonnet-4-6",
    "agent_codebase_runner.log":     "claude-haiku-4-5",
    "agent_edgar_runner.log":        "claude-haiku-4-5",
    "agent_night_runner.log":        "claude-haiku-4-5",
}

logger = logging.getLogger("cost_tracker")


def _count_lines_for_date(log_path: str, target_date: _dt.date) -> int:
    """
    Count log lines whose leading timestamp matches target_date. If the line
    has no parseable date prefix, it is treated as belonging to the current
    file's mtime date (i.e., "today" for live agents). The aim is a
    spend-tracking heuristic, not strict log parsing.
    """
    if not os.path.exists(log_path):
        return 0

    target_str = target_date.isoformat()  # 'YYYY-MM-DD'
    matched = 0
    fallback_date = _dt.date.fromtimestamp(os.path.getmtime(log_path))
    use_fallback = (fallback_date == target_date)

    try:
        with open(log_path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if not line.strip():
                    continue
                head = line[:10]
                if head == target_str:
                    matched += 1
                elif (len(head) == 10 and head[4] == "-" and head[7] == "-"
                      and head[:4].isdigit()):
                    # Has a date prefix but it's not our target -- skip
                    continue
                elif use_fallback:
                    # No parseable date; charge to fallback date if it matches
                    matched += 1
    except Exception as e:
        logger.warning(f"cost_tracker: read error on {log_path}: {e}")
    return matched


def _turns_to_cost_usd(turns: int, model: str) -> float:
    """Apply per-turn token heuristic and model pricing -> USD spend."""
    in_per_mtok, out_per_mtok = MODEL_PRICING.get(model, (0.0, 0.0))
    input_tokens  = turns * TOKENS_INPUT_PER_TURN
    output_tokens = turns * TOKENS_OUTPUT_PER_TURN
    cost = (
        (input_tokens  / 1_000_000.0) * in_per_mtok
        + (output_tokens / 1_000_000.0) * out_per_mtok
    )
    return round(cost, 4)


def estimate_daily_spend(
    target_date: _dt.date | None = None,
    threshold_usd: float = DAILY_BUDGET_USD,
    log_dir: str = LOG_DIR,
) -> dict:
    """
    Estimate spend per agent for target_date (defaults to today).
    Returns a structured dict; also appends one block to COST_LOG_PATH.
    """
    target_date = target_date or _dt.date.today()
    per_agent: Dict[str, dict] = {}
    total_turns = 0
    total_cost  = 0.0

    for filename, model in AGENT_MODEL_TIER.items():
        path  = os.path.join(log_dir, filename)
        turns = _count_lines_for_date(path, target_date)
        cost  = _turns_to_cost_usd(turns, model)
        per_agent[filename] = {
            "model":           model,
            "estimated_turns": turns,
            "estimated_cost":  cost,
            "log_path":        path,
            "log_exists":      os.path.exists(path),
        }
        total_turns += turns
        total_cost  += cost

    over_budget = total_cost > threshold_usd

    summary = {
        "date":            target_date.isoformat(),
        "threshold_usd":   threshold_usd,
        "total_turns":     total_turns,
        "total_cost_usd":  round(total_cost, 4),
        "over_budget":     over_budget,
        "per_agent":       per_agent,
        "heuristic": {
            "tokens_input_per_turn":  TOKENS_INPUT_PER_TURN,
            "tokens_output_per_turn": TOKENS_OUTPUT_PER_TURN,
            "model_pricing":          MODEL_PRICING,
        },
    }

    _append_cost_log(summary)

    if over_budget:
        logger.warning(
            f"cost_tracker: ESTIMATED DAILY SPEND ${total_cost:.2f} "
            f"EXCEEDS BUDGET ${threshold_usd:.2f} on {target_date.isoformat()}"
        )
    else:
        logger.info(
            f"cost_tracker: estimated spend ${total_cost:.2f} on "
            f"{target_date.isoformat()} (turns={total_turns}, "
            f"budget=${threshold_usd:.2f})"
        )

    return summary


def _append_cost_log(summary: dict) -> None:
    """One JSON line per run -- easy to tail and easy to grep by date."""
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        record = {
            "ts":             _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None).isoformat() + "Z",
            "date":           summary["date"],
            "total_turns":    summary["total_turns"],
            "total_cost_usd": summary["total_cost_usd"],
            "threshold_usd":  summary["threshold_usd"],
            "over_budget":    summary["over_budget"],
            "per_agent":      {
                k: {"model": v["model"],
                    "turns": v["estimated_turns"],
                    "cost":  v["estimated_cost"]}
                for k, v in summary["per_agent"].items()
            },
        }
        with open(COST_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
        if summary["over_budget"]:
            with open(COST_LOG_PATH, "a", encoding="utf-8") as f:
                f.write(
                    f"# ALERT {record['ts']} estimated daily spend "
                    f"${summary['total_cost_usd']:.2f} > budget "
                    f"${summary['threshold_usd']:.2f}\n"
                )
    except Exception as e:
        logger.warning(f"cost_tracker: cost-log write failed: {e}")


# ─────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────
def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Estimate daily Anthropic API spend across BattureBot agents.")
    p.add_argument("--date", default=None,
                   help="ISO date (YYYY-MM-DD). Defaults to today.")
    p.add_argument("--threshold", type=float, default=DAILY_BUDGET_USD,
                   help=f"USD threshold to flag overspend (default {DAILY_BUDGET_USD}).")
    p.add_argument("--log-dir", default=LOG_DIR,
                   help=f"Directory containing agent runner logs (default {LOG_DIR}).")
    p.add_argument("--quiet", action="store_true",
                   help="Suppress stdout JSON dump; still writes to cost_estimate.log.")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    args = _parse_args(argv if argv is not None else sys.argv[1:])

    if args.date:
        try:
            target = _dt.date.fromisoformat(args.date)
        except ValueError:
            logger.error(f"cost_tracker: invalid --date {args.date!r}")
            return 2
    else:
        target = _dt.date.today()

    summary = estimate_daily_spend(
        target_date=target,
        threshold_usd=args.threshold,
        log_dir=args.log_dir,
    )

    if not args.quiet:
        print(json.dumps(summary, indent=2, default=str))

    return 1 if summary["over_budget"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
