"""
social_tracker.py — Per-sector credibility ledger for social media accounts.

The reputation ledger feeds Tier 3 of the ceasefire-confirmation algorithm
(see macro_scorer.check_ceasefire_score) and is intended to feed other macro
theses that consume social signals. The principle: weights are not static.
They are earned over time, sector-by-sector, by being right (and lost faster
than they are earned, by being wrong).

Hard rule: this module is the LEDGER, not the data fetcher. It contains zero
credentials, makes zero OAuth flows, and makes zero outbound API calls to
social platforms. Real-time post fetching happens elsewhere (social MCP
connectors when available); this module only records claims and outcomes
after the fact and reports current per-sector credibility.

Platform policy: Bluesky and Reddit only. Twitter/X is excluded by design
due to misinformation risk — no credential slot, no placeholder, no TODO.

Storage: data/social_accounts.json (a JSON array of account records).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
ACCOUNTS_PATH = os.path.join(_REPO_ROOT, "data", "social_accounts.json")

STARTING_CREDIBILITY = 0.25
DELTA_VERIFIED = 0.05
DELTA_REFUTED = -0.10
CREDIBILITY_FLOOR = 0.0
CREDIBILITY_CEILING = 1.0
ACTIVE_THRESHOLD = 0.1

VALID_OUTCOMES = frozenset({"verified", "refuted", "unresolved", "expired"})


# ─────────────────────────────────────────────────────────────────────────────
# Storage
# ─────────────────────────────────────────────────────────────────────────────
def _load_accounts() -> List[Dict[str, Any]]:
    if not os.path.exists(ACCOUNTS_PATH):
        return []
    try:
        with open(ACCOUNTS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            logger.warning(f"{ACCOUNTS_PATH} is not a JSON array; treating as empty")
            return []
        return data
    except json.JSONDecodeError as e:
        logger.error(f"{ACCOUNTS_PATH} is malformed: {e}; treating as empty")
        return []


def _save_accounts(accounts: List[Dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(ACCOUNTS_PATH), exist_ok=True)
    with open(ACCOUNTS_PATH, "w", encoding="utf-8") as f:
        json.dump(accounts, f, indent=2)


def _find(accounts: List[Dict[str, Any]], handle: str) -> Optional[Dict[str, Any]]:
    for acct in accounts:
        if acct.get("handle") == handle:
            return acct
    return None


def _clamp(value: float) -> float:
    return max(CREDIBILITY_FLOOR, min(CREDIBILITY_CEILING, float(value)))


def _today_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────
def add_account(
    handle: str,
    platform: str,
    sectors: List[str],
    notes: str = "",
    added_by: str = "coordinator",
) -> Dict[str, Any]:
    """
    Register a new account with starting credibility 0.25 in each listed sector.
    Returns the new (or existing) account record. Idempotent: re-adding an
    existing handle merges new sectors at the starting credibility but leaves
    existing sector scores untouched.
    """
    accounts = _load_accounts()
    existing = _find(accounts, handle)
    if existing:
        scores = existing.setdefault("credibility_scores", {})
        for sector in sectors:
            scores.setdefault(sector, STARTING_CREDIBILITY)
        existing_sectors = set(existing.get("sectors", []))
        existing["sectors"] = sorted(existing_sectors.union(sectors))
        _save_accounts(accounts)
        return existing

    record: Dict[str, Any] = {
        "handle": handle,
        "platform": platform,
        "sectors": list(sectors),
        "credibility_scores": {s: STARTING_CREDIBILITY for s in sectors},
        "signal_history": [],
        "added": _today_iso(),
        "added_by": added_by,
        "notes": notes,
    }
    accounts.append(record)
    _save_accounts(accounts)
    return record


def get_account_weight(handle: str, sector: str) -> float:
    """
    Return the current credibility score (0.0-1.0) for `handle` in `sector`.
    Returns 0.0 if the account is unknown or has no score in that sector --
    callers (e.g. check_ceasefire_score) read this as "zero confidence".
    """
    accounts = _load_accounts()
    acct = _find(accounts, handle)
    if acct is None:
        return 0.0
    return float(acct.get("credibility_scores", {}).get(sector, 0.0))


def record_signal(
    handle: str,
    claim: str,
    thesis_key: str,
    sector: str,
    outcome: str,
    outcome_date: Optional[str] = None,
    claim_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Append a signal-and-outcome record to an account's history and update
    its per-sector credibility score.

      outcome="verified" -> +DELTA_VERIFIED   (+0.05)
      outcome="refuted"  -> +DELTA_REFUTED    (-0.10)
      outcome="unresolved" or "expired" -> no credibility change

    Returns the updated account record. Raises ValueError on unknown outcome
    or unknown handle.
    """
    if outcome not in VALID_OUTCOMES:
        raise ValueError(f"unknown outcome '{outcome}'; expected one of {sorted(VALID_OUTCOMES)}")

    accounts = _load_accounts()
    acct = _find(accounts, handle)
    if acct is None:
        raise ValueError(f"unknown handle '{handle}' -- add the account first via add_account()")

    scores = acct.setdefault("credibility_scores", {})
    current = float(scores.get(sector, STARTING_CREDIBILITY))
    if outcome == "verified":
        delta = DELTA_VERIFIED
    elif outcome == "refuted":
        delta = DELTA_REFUTED
    else:
        delta = 0.0
    new_score = _clamp(current + delta)
    scores[sector] = new_score

    history = acct.setdefault("signal_history", [])
    history.append({
        "date": claim_date or _today_iso(),
        "claim": claim,
        "thesis_key": thesis_key,
        "sector": sector,
        "outcome": outcome,
        "outcome_date": outcome_date or _today_iso(),
        "credibility_delta": round(delta, 4),
    })
    _save_accounts(accounts)
    return acct


def get_active_accounts(sector: str) -> List[Dict[str, Any]]:
    """Accounts with credibility_score > ACTIVE_THRESHOLD (0.1) in `sector`."""
    out: List[Dict[str, Any]] = []
    for acct in _load_accounts():
        score = float(acct.get("credibility_scores", {}).get(sector, 0.0))
        if score > ACTIVE_THRESHOLD:
            out.append({
                "handle": acct.get("handle"),
                "platform": acct.get("platform"),
                "sector": sector,
                "credibility": score,
                "added": acct.get("added"),
                "notes": acct.get("notes"),
            })
    # Most credible first.
    out.sort(key=lambda r: r["credibility"], reverse=True)
    return out


def decay_unresolved(days: int = 90) -> int:
    """
    Mark unresolved signal-history entries older than `days` as 'expired'.
    No credibility change -- this is purely housekeeping so unresolved noise
    does not linger. Returns the count of entries flipped.
    """
    accounts = _load_accounts()
    cutoff = datetime.now(timezone.utc).timestamp() - days * 86400
    expired = 0
    for acct in accounts:
        for entry in acct.get("signal_history", []):
            if entry.get("outcome") != "unresolved":
                continue
            try:
                ts = datetime.fromisoformat(entry.get("date", "")).timestamp()
            except ValueError:
                continue
            if ts < cutoff:
                entry["outcome"] = "expired"
                expired += 1
    if expired:
        _save_accounts(accounts)
    return expired


# ─────────────────────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────────────────────
def _cmd_add(args: argparse.Namespace) -> int:
    sectors = [s.strip() for s in args.sectors.split(",") if s.strip()]
    if not sectors:
        print("ERROR: at least one sector required (comma-separated)", file=sys.stderr)
        return 2
    rec = add_account(args.handle, args.platform, sectors, notes=args.notes or "")
    print(json.dumps(rec, indent=2))
    return 0


def _cmd_outcome(args: argparse.Namespace) -> int:
    try:
        rec = record_signal(
            handle=args.handle,
            claim=args.claim or f"signal from {args.handle}",
            thesis_key=args.thesis,
            sector=args.sector,
            outcome=args.outcome,
            outcome_date=args.outcome_date,
            claim_date=args.date,
        )
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    print(json.dumps(rec.get("credibility_scores", {}), indent=2))
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    rows = get_active_accounts(args.sector)
    print(f"Active accounts for sector '{args.sector}' (n={len(rows)}):")
    for r in rows:
        print(f"  {r['handle']:30s} {r['platform']:10s} {r['credibility']:.2f}  {r.get('notes','')}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="social_tracker")
    subs = parser.add_subparsers(dest="cmd", required=True)

    p_add = subs.add_parser("add", help="register a new social account")
    p_add.add_argument("--handle", required=True)
    p_add.add_argument("--platform", required=True, choices=["bluesky", "reddit"])
    p_add.add_argument("--sectors", required=True, help="comma-separated, e.g. oil,geopolitics")
    p_add.add_argument("--notes", default="")
    p_add.set_defaults(func=_cmd_add)

    p_out = subs.add_parser("outcome", help="record verified/refuted outcome for a signal")
    p_out.add_argument("--handle", required=True)
    p_out.add_argument("--date", required=True, help="claim date YYYY-MM-DD")
    p_out.add_argument("--thesis", default="hormuz_structural")
    p_out.add_argument("--sector", default="geopolitics")
    p_out.add_argument("--claim", default="")
    p_out.add_argument("--outcome", required=True, choices=sorted(VALID_OUTCOMES))
    p_out.add_argument("--outcome-date", dest="outcome_date", default=None)
    p_out.set_defaults(func=_cmd_outcome)

    p_rep = subs.add_parser("report", help="leaderboard for a sector")
    p_rep.add_argument("--sector", required=True)
    p_rep.set_defaults(func=_cmd_report)

    args = parser.parse_args(argv)
    return args.func(args)


__all__ = [
    "add_account",
    "get_account_weight",
    "record_signal",
    "get_active_accounts",
    "decay_unresolved",
    "main",
    "STARTING_CREDIBILITY",
    "DELTA_VERIFIED",
    "DELTA_REFUTED",
    "CREDIBILITY_FLOOR",
    "CREDIBILITY_CEILING",
    "ACTIVE_THRESHOLD",
]


if __name__ == "__main__":
    import sys
    sys.exit(main())
