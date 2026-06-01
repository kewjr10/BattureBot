"""Short-basket hard-deadline guard for Hormuz-thesis pending shorts.

Read-only. Scans watchlist.json `_additions` for entries with
`hard_deadline` and `status: pending_trigger` (or pending_pullback),
compares to today, and prints/logs warnings for any whose deadline
has passed without entry. Also reports days-until-deadline for any
upcoming ones so the coordinator sees an early-warning window.

Does NOT modify watchlist.json, does NOT touch orders, does NOT
mutate config. Pure observability. Designed to be called once per
day (e.g., via cron or scheduler) until the live bot's _additions
parsing is wired by the coordinator.

Output: stdout summary + append to logs/hormuz_deadline_check.log.
Exit code: 0 always.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).parent
WATCHLIST = ROOT / "watchlist.json"
LOG_PATH = ROOT / "logs" / "hormuz_deadline_check.log"

PENDING_STATUSES = {"pending_trigger", "pending_pullback"}
EARLY_WARN_DAYS = 14  # warn when within 2 weeks of deadline


def _load_additions() -> list[dict]:
    if not WATCHLIST.exists():
        return []
    try:
        with open(WATCHLIST, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception as e:
        print(f"[deadline-check] watchlist.json load failed: {e}", file=sys.stderr)
        return []
    return data.get("_additions", []) or []


def _classify(entry: dict, today: date) -> tuple[str, int | None]:
    """Return (state, days_to_deadline). State in {expired, near, upcoming, none}."""
    deadline_str = entry.get("hard_deadline")
    if not deadline_str:
        return "none", None
    try:
        deadline = date.fromisoformat(deadline_str[:10])
    except ValueError:
        return "none", None
    delta = (deadline - today).days
    if delta < 0:
        return "expired", delta
    if delta <= EARLY_WARN_DAYS:
        return "near", delta
    return "upcoming", delta


def _is_pending(entry: dict) -> bool:
    return (entry.get("status") or "").lower() in PENDING_STATUSES


def _append_log(lines: list[str]) -> None:
    LOG_PATH.parent.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(LOG_PATH, "a", encoding="utf-8") as fh:
        fh.write(f"\n=== {ts} ===\n")
        for ln in lines:
            fh.write(ln + "\n")


def main() -> int:
    today = date.today()
    additions = _load_additions()

    expired: list[dict] = []
    near: list[dict] = []
    upcoming: list[dict] = []
    for entry in additions:
        if not _is_pending(entry):
            continue
        state, days = _classify(entry, today)
        record = {**entry, "_days_to_deadline": days, "_state": state}
        if state == "expired":
            expired.append(record)
        elif state == "near":
            near.append(record)
        elif state == "upcoming":
            upcoming.append(record)

    out: list[str] = []
    out.append(f"Hormuz deadline check - {today.isoformat()}")
    out.append(f"Pending entries: {len(expired) + len(near) + len(upcoming)} "
               f"(expired={len(expired)}, near={len(near)}, upcoming={len(upcoming)})")

    if expired:
        out.append("")
        out.append("EXPIRED — coordinator action required:")
        for r in expired:
            out.append(
                f"  {r.get('symbol','?'):<6} "
                f"thesis={r.get('entry_thesis','?')} "
                f"deadline={r.get('hard_deadline')} "
                f"({-r['_days_to_deadline']}d past) "
                f"action={r.get('deadline_action','?')}"
            )
            out.append(
                f"         status={r.get('status')} "
                f"direction={r.get('direction','?')} "
                f"trigger=\"{(r.get('trigger_conditions') or '')[:80]}\""
            )
    if near:
        out.append("")
        out.append(f"NEAR (within {EARLY_WARN_DAYS} days) — monitor closely:")
        for r in near:
            out.append(
                f"  {r.get('symbol','?'):<6} "
                f"deadline={r.get('hard_deadline')} "
                f"({r['_days_to_deadline']}d left) "
                f"thesis={r.get('entry_thesis','?')}"
            )
    if upcoming:
        out.append("")
        out.append("UPCOMING:")
        for r in upcoming:
            out.append(
                f"  {r.get('symbol','?'):<6} "
                f"deadline={r.get('hard_deadline')} "
                f"({r['_days_to_deadline']}d left)"
            )

    for ln in out:
        print(ln)
    _append_log(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
