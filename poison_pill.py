"""
poison_pill.py — Trigger-file-based graceful restart mechanism.

The running bot checks for RESTART_TRIGGER on every scan cycle.
When found with content "1", it clears the file (writes "0") and calls
sys.exit(1).  NSSM restarts the service (AppExit Default Restart policy
covers all non-zero exit codes; AppExit 0 is "Exit" — no restart).

Using content "1"/"0" instead of create/delete makes this robust on
filesystems where unlink may fail (mounted shares, sandboxes, etc.).

Usage
-----
Request a restart from any agent or script (no GUI, no UAC):

    python -c "from poison_pill import request_restart; request_restart()"

Wire-in (already applied to swing_trading_bot_v2.py main loop):

    from poison_pill import check_restart_trigger
    ...
    while True:
        schedule.run_pending()
        if check_restart_trigger():
            logger.info("Restart requested via poison pill — exiting for NSSM reload.")
            sys.exit(1)   # non-zero → NSSM restarts; exit(0) → NSSM exits cleanly
        time.sleep(30)
"""
from pathlib import Path

RESTART_TRIGGER = Path(__file__).parent / ".restart_requested"

_FLAG_SET   = "1"
_FLAG_CLEAR = "0"


def check_restart_trigger() -> bool:
    """Return True if a restart was requested, and clear the trigger.

    Reads the trigger file; returns True only if content is "1".
    On True, immediately writes "0" to clear (avoids repeated restarts).
    Safe on filesystems where unlink is unavailable.
    """
    if not RESTART_TRIGGER.exists():
        return False
    try:
        # utf-8-sig strips a leading BOM if a non-Python writer (PowerShell
        # Set-Content, an editor) created the file; otherwise behaves as utf-8.
        # Without this a BOM-prefixed "1" reads as "﻿1" and never matches.
        content = RESTART_TRIGGER.read_text(encoding="utf-8-sig").strip()
    except OSError:
        return False
    if content == _FLAG_SET:
        try:
            RESTART_TRIGGER.write_text(_FLAG_CLEAR, encoding="utf-8")
        except OSError:
            pass  # best-effort clear; proceed with restart anyway
        return True
    return False


def request_restart() -> None:
    """Write the trigger file.

    The bot will detect it on its next scan cycle (~30 s) and call
    sys.exit(1), prompting NSSM to restart the service with fresh code.
    """
    RESTART_TRIGGER.write_text(_FLAG_SET, encoding="utf-8")
    print(f"Restart trigger written: {RESTART_TRIGGER}")
    print("Bot will detect it within 30 s and exit for NSSM to reload.")
