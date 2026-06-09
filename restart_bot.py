"""
restart_bot.py — Coordinator-directed bot restart.

Run via:  python restart_bot.py

Primary path: uses schtasks to trigger the batture-service-start scheduled
task, which calls `nssm.exe start BattureBot-Main`.  No GUI, no UAC dialog
required.  Safe to call from any agent via subprocess.

Fallback path: if schtasks is unavailable (e.g. Linux sandbox, CI), writes
the poison-pill trigger file directly.  The running bot detects it within
~30 s and calls sys.exit(1); NSSM's AppExit Default Restart policy then
relaunches the service.

Agents should NEVER use computer-use GUI tools or shell.exe to restart —
those trigger UAC dialogs.  Always use this script or call request_restart()
from poison_pill directly:

    python -c "from poison_pill import request_restart; request_restart()"
"""
import subprocess
import time
import sys
from pathlib import Path

# Primary log written by the NSSM service wrapper
_SERVICE_LOG = Path(__file__).parent / "logs" / "service_main.log"
# Legacy path used before service migration (kept as fallback)
_LEGACY_LOG = Path(__file__).parent / "trading_bot_v2.log"
# Poison-pill trigger file (mirrors RESTART_TRIGGER in poison_pill.py)
TRIGGER = Path(__file__).parent / ".restart_requested"


def _tail_log(n: int = 10) -> None:
    target = _SERVICE_LOG if _SERVICE_LOG.exists() else _LEGACY_LOG
    if not target.exists():
        print("WARNING: Log file not found — cannot confirm startup.")
        return
    lines = target.read_text(encoding="utf-8", errors="ignore").splitlines()
    print(f"Last {n} lines of {target.name}:")
    for ln in lines[-n:]:
        print(f"  {ln}")


def restart() -> None:
    # --- Primary path: schtasks (Windows native, no UAC) ---
    schtasks_ok = False
    try:
        result = subprocess.run(
            ["schtasks", "/run", "/tn", "batture-service-start"],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            print(f"schtasks triggered: {result.stdout.strip()}")
            schtasks_ok = True
        else:
            print(
                f"schtasks failed ({result.stderr.strip()}), "
                "using poison pill fallback ..."
            )
    except (FileNotFoundError, OSError) as exc:
        # schtasks binary absent (Linux sandbox / CI) — exactly the documented
        # fallback case. Must NOT crash before the poison pill is written.
        print(f"schtasks unavailable ({exc}), using poison pill fallback ...")

    if not schtasks_ok:
        # --- Fallback path: poison pill (works from Linux sandbox too) ---
        TRIGGER.write_text("1", encoding="utf-8")
        print(f"Poison pill written to {TRIGGER}")
        print("Bot will detect it within 30 s and exit for NSSM to reload.")

    print("Waiting 60 s for bot to restart ...")
    time.sleep(60)

    _tail_log(10)


if __name__ == "__main__":
    restart()
