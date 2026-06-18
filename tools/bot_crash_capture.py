"""
bot_crash_capture.py — One-shot crash diagnostic snapshot for BattureBot-Main.

Run this on the trading desktop AFTER the bot crashes / the service drops, to
capture everything needed to diagnose the failure into a single timestamped
report before the evidence rolls over:

    python C:\\Users\\kewjr\\BattureBot\\tools\\bot_crash_capture.py

Or from the repo root on any platform:

    python tools/bot_crash_capture.py

What it collects (each section is best-effort and never aborts the run):
  1. Environment   — UTC/ET timestamp, host, platform, python, repo branch+HEAD.
  2. Services      — NSSM/sc.exe status for BattureBot-Main and BattureBot-Watchdog.
  3. Restart state — content of the .restart_requested poison-pill trigger.
  4. Logs          — tail of the key log files, plus the LAST Python traceback
                     found across them (the usual crash signature).
  5. Event log     — recent Windows Application event-log errors for the
                     service / python process (Windows only, best-effort).
  6. Broker        — READ-ONLY account equity + open positions snapshot
                     (skip with --no-broker). This tool NEVER places, cancels,
                     or modifies orders.

The report is written to  logs/crash_capture/crash_<UTCstamp>.txt  and its path
is printed to stdout. Exit code is always 0 — a diagnostic must not itself fail.

Flags:
  --no-broker   Skip the read-only broker snapshot (no network, no creds needed).
  --tail N      Lines to tail from each log file (default 60).
  --print       Also echo the full report to stdout.
"""

from __future__ import annotations

import argparse
import io
import platform
import socket
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
    _ET = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - zoneinfo always present on 3.9+
    _ET = None

# ── Paths / constants ───────────────────────────────────────────────────────
ROOT = Path(__file__).resolve().parent.parent
LOGS_DIR = ROOT / "logs"
REPORT_DIR = LOGS_DIR / "crash_capture"
RESTART_TRIGGER = ROOT / ".restart_requested"

SERVICES = ["BattureBot-Main", "BattureBot-Watchdog"]

# Mirror bot_watchdog.NSSM_CANDIDATES so status lookup matches the live setup.
NSSM_CANDIDATES = [
    r"C:\nssm\nssm.exe",
    r"C:\Program Files\nssm\nssm.exe",
    r"C:\Windows\nssm.exe",
    str(ROOT / "tools" / "nssm.exe"),
    str(ROOT / "nssm.exe"),
]

# Logs most likely to hold the crash signature, highest-signal first.
LOG_FILES = [
    LOGS_DIR / "service_main.log",
    ROOT / "trading_bot_v2.log",
    LOGS_DIR / "bot_watchdog.log",
    LOGS_DIR / "alerts.log",
]

_TRACEBACK_MARKER = "Traceback (most recent call last):"


# ── Small helpers ─────────────────────────────────────────────────────────────
def _now_strings() -> tuple[str, str, str]:
    """Return (filename-safe UTC stamp, human UTC, human ET)."""
    utc = datetime.now(timezone.utc)
    fname = utc.strftime("%Y%m%d_%H%M%S")
    human_utc = utc.strftime("%Y-%m-%d %H:%M:%S UTC")
    if _ET is not None:
        human_et = utc.astimezone(_ET).strftime("%Y-%m-%d %H:%M:%S %Z")
    else:
        human_et = "(ET unavailable)"
    return fname, human_utc, human_et


def _run(cmd: list[str], timeout: int = 15) -> str:
    """Run a subprocess, returning combined stdout+stderr; never raises."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return (r.stdout + r.stderr).strip()
    except FileNotFoundError:
        return f"(command not found: {cmd[0]})"
    except Exception as e:  # noqa: BLE001 - diagnostic must not abort
        return f"(error running {cmd[0]}: {e})"


def _find_nssm() -> str | None:
    for path in NSSM_CANDIDATES:
        if Path(path).is_file():
            return path
    return None


def _read_tail(path: Path, n: int) -> list[str]:
    """Return the last n lines of a text file; tolerant of encoding errors."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception as e:  # noqa: BLE001
        return [f"(could not read {path}: {e})"]
    lines = text.splitlines()
    return lines[-n:] if len(lines) > n else lines


def _last_traceback(path: Path, max_lines: int = 60) -> list[str] | None:
    """Extract the last Python traceback block from a log file, if any."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:  # noqa: BLE001
        return None
    start = None
    for i in range(len(lines) - 1, -1, -1):
        if _TRACEBACK_MARKER in lines[i]:
            start = i
            break
    if start is None:
        return None
    # Capture from the marker to the end of the traceback (the exception line
    # is the first subsequent line that is not indented and not a "File" line).
    block = [lines[start]]
    for ln in lines[start + 1:]:
        block.append(ln)
        # A non-indented, non-empty line that follows the indented frames is the
        # exception type/message — the end of the block.
        if ln and not ln[0].isspace() and not ln.lstrip().startswith("File "):
            break
        if len(block) >= max_lines:
            break
    return block


# ── Report sections ─────────────────────────────────────────────────────────
def _section_environment(out: io.StringIO, human_utc: str, human_et: str) -> None:
    out.write("=" * 72 + "\n")
    out.write("BATTUREBOT CRASH CAPTURE\n")
    out.write("=" * 72 + "\n")
    out.write(f"Captured (UTC) : {human_utc}\n")
    out.write(f"Captured (ET)  : {human_et}\n")
    out.write(f"Host           : {socket.gethostname()}\n")
    out.write(f"Platform       : {platform.platform()}\n")
    out.write(f"Python         : {sys.version.splitlines()[0]}\n")
    out.write(f"Repo root      : {ROOT}\n")
    branch = _run(["git", "-C", str(ROOT), "rev-parse", "--abbrev-ref", "HEAD"])
    head = _run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"])
    dirty = _run(["git", "-C", str(ROOT), "status", "--porcelain"])
    out.write(f"Git branch     : {branch}\n")
    out.write(f"Git HEAD       : {head}\n")
    out.write(f"Working tree   : {'dirty' if dirty else 'clean'}\n")


def _section_services(out: io.StringIO) -> None:
    out.write("\n" + "-" * 72 + "\n")
    out.write("SERVICE STATUS\n")
    out.write("-" * 72 + "\n")
    nssm = _find_nssm()
    out.write(f"nssm.exe       : {nssm or '(not found — falling back to sc.exe)'}\n")
    for svc in SERVICES:
        if nssm:
            status = _run([nssm, "status", svc])
        else:
            status = _run(["sc.exe", "query", svc])
        # Collapse multi-line sc.exe output onto a compact summary line.
        status_line = " | ".join(s.strip() for s in status.splitlines() if s.strip())
        out.write(f"{svc:<22}: {status_line or '(no output)'}\n")


def _section_restart_trigger(out: io.StringIO) -> None:
    out.write("\n" + "-" * 72 + "\n")
    out.write("POISON-PILL / RESTART TRIGGER\n")
    out.write("-" * 72 + "\n")
    out.write(f"Trigger file   : {RESTART_TRIGGER}\n")
    if not RESTART_TRIGGER.exists():
        out.write("State          : absent (no restart pending)\n")
        return
    try:
        # utf-8-sig so a BOM-prefixed trigger reads cleanly (matches the
        # hardened poison_pill.check_restart_trigger reader).
        content = RESTART_TRIGGER.read_text(encoding="utf-8-sig").strip()
    except Exception as e:  # noqa: BLE001
        out.write(f"State          : present but unreadable ({e})\n")
        return
    meaning = {"1": "RESTART REQUESTED (set)", "0": "cleared"}.get(
        content, f"unexpected content {content!r}"
    )
    out.write(f"State          : present, content={content!r} → {meaning}\n")


def _section_logs(out: io.StringIO, tail: int) -> None:
    out.write("\n" + "-" * 72 + "\n")
    out.write("LAST PYTHON TRACEBACK (across all logs)\n")
    out.write("-" * 72 + "\n")
    found_tb = False
    for path in LOG_FILES:
        if not path.exists():
            continue
        tb = _last_traceback(path)
        if tb:
            found_tb = True
            out.write(f"\n>>> from {path}:\n")
            out.write("\n".join(tb) + "\n")
    if not found_tb:
        out.write("(no Python traceback found in any known log)\n")

    out.write("\n" + "-" * 72 + "\n")
    out.write(f"LOG TAILS (last {tail} lines each)\n")
    out.write("-" * 72 + "\n")
    for path in LOG_FILES:
        out.write(f"\n>>> {path}\n")
        if not path.exists():
            out.write("    (file does not exist)\n")
            continue
        for ln in _read_tail(path, tail):
            out.write(f"    {ln}\n")


def _section_event_log(out: io.StringIO) -> None:
    out.write("\n" + "-" * 72 + "\n")
    out.write("WINDOWS APPLICATION EVENT LOG (recent errors, best-effort)\n")
    out.write("-" * 72 + "\n")
    if platform.system() != "Windows":
        out.write("(not Windows — skipped)\n")
        return
    # PowerShell Get-WinEvent: last 15 Error/Warning entries from the App log.
    ps = (
        "Get-WinEvent -FilterHashtable @{LogName='Application';Level=1,2,3} "
        "-MaxEvents 15 -ErrorAction SilentlyContinue | "
        "Format-Table -AutoSize TimeCreated,Id,ProviderName,LevelDisplayName | "
        "Out-String -Width 200"
    )
    output = _run(["powershell", "-NoProfile", "-Command", ps], timeout=30)
    out.write((output or "(no recent Application errors / Get-WinEvent unavailable)") + "\n")


def _section_broker(out: io.StringIO) -> None:
    out.write("\n" + "-" * 72 + "\n")
    out.write("BROKER SNAPSHOT (READ-ONLY — no orders placed)\n")
    out.write("-" * 72 + "\n")
    try:
        # Imported lazily and guarded: creds/network may be unavailable, and we
        # never want a broker import failure to sink the rest of the report.
        sys.path.insert(0, str(ROOT))
        import config  # noqa: F401
        from broker import get_broker

        out.write(f"Broker mode    : {getattr(__import__('config'), 'BROKER_MODE', '?')}\n")
        bk = get_broker()
        acct = bk.get_account()
        out.write(f"Equity         : ${float(acct.get('equity', 0)):,.2f}\n")
        out.write(f"Buying power   : ${float(acct.get('buying_power', 0)):,.2f}\n")
        positions = bk.get_positions()
        if not positions:
            out.write("Positions      : (none open)\n")
            return
        out.write(f"Positions      : {len(positions)} open\n")
        for p in positions:
            if isinstance(p, dict):
                sym = p.get("symbol", "?")
                qty = p.get("qty", p.get("longQty", "?"))
                upl = p.get("unrealized_pl", p.get("unrealizedPL", ""))
                out.write(f"    {sym:<8} qty={qty} uPnL={upl}\n")
            else:
                out.write(f"    {p}\n")
    except Exception as e:  # noqa: BLE001
        out.write(f"(broker snapshot unavailable: {type(e).__name__}: {e})\n")


# ── Main ──────────────────────────────────────────────────────────────────────
def main() -> int:
    parser = argparse.ArgumentParser(description="BattureBot crash diagnostic capture.")
    parser.add_argument("--no-broker", action="store_true",
                        help="Skip the read-only broker snapshot.")
    parser.add_argument("--tail", type=int, default=60,
                        help="Lines to tail from each log file (default 60).")
    parser.add_argument("--print", dest="echo", action="store_true",
                        help="Also echo the full report to stdout.")
    args = parser.parse_args()

    fname, human_utc, human_et = _now_strings()
    out = io.StringIO()

    _section_environment(out, human_utc, human_et)
    _section_services(out)
    _section_restart_trigger(out)
    _section_logs(out, args.tail)
    _section_event_log(out)
    if args.no_broker:
        out.write("\n" + "-" * 72 + "\n")
        out.write("BROKER SNAPSHOT\n")
        out.write("-" * 72 + "\n")
        out.write("(skipped via --no-broker)\n")
    else:
        _section_broker(out)

    out.write("\n" + "=" * 72 + "\n")
    out.write("END OF CRASH CAPTURE\n")
    out.write("=" * 72 + "\n")

    report = out.getvalue()

    # Write the report. If even this fails, fall back to stdout so nothing is lost.
    report_path = REPORT_DIR / f"crash_{fname}.txt"
    try:
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        report_path.write_text(report, encoding="utf-8")
        print(f"Crash capture written to: {report_path}")
    except Exception as e:  # noqa: BLE001
        print(f"WARNING: could not write report file ({e}); dumping to stdout:\n")
        print(report)
        return 0

    if args.echo:
        print("\n" + report)

    return 0


if __name__ == "__main__":
    # Always exit 0 — a diagnostic tool must never itself look like a crash.
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        print(f"bot_crash_capture encountered an error but is exiting cleanly: {e}")
        sys.exit(0)
