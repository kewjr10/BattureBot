"""
service_watchdog.py — in-process stall detector + self-restart for BattureBot daemons.

Why this exists
---------------
Per-call socket timeouts (``requests(timeout=...)`` / ``urlopen(timeout=...)``)
are necessary but NOT sufficient. A poll loop can still hang indefinitely on
something the leaf timeout doesn't bound — a slow ``getaddrinfo`` DNS lookup, a
socket that escapes the connect/read clock on Windows, or a retry/backoff storm.
When that happens the loop never returns, never raises, and never reaches its
``time.sleep`` — so the daemon's own per-cycle ``try/except`` can never catch it.
That is exactly how geo_monitor went alive-but-not-cycling for 70+ minutes on
2026-06-15 while a Hormuz story was breaking, with no alert and no restart.

How it works
------------
The daemon calls ``Heartbeat.beat()`` at the END of every poll cycle. A
background watchdog thread checks ``Heartbeat.age()`` every ``check_interval_s``.
Because CPython releases the GIL during blocking I/O, the watchdog thread keeps
ticking even while the main thread is wedged in a no-timeout socket read — so it
can break a hang the main loop cannot. When the age exceeds ``timeout_s``
(default 2x the poll interval = "a whole cycle was skipped"), the watchdog:

  1. writes ``SIGNAL_SOURCE_STALE`` to logs/alerts.log,
  2. registers the stall with signal_health (status="error"),
  3. escalates to logs/coordinator_queue.md (Dispatch sees it even if the
     restart somehow fails),
  4. forces a process restart.

Restart strategy (Windows + NSSM)
---------------------------------
These daemons run as NSSM services with ``AppExit Default Restart``, so the
correct, single-instance restart is to flush logs and ``os._exit(1)`` — NSSM
sees the non-zero exit and brings up a fresh process with all sockets/state
reset. ``os.execv`` is deliberately NOT used: on Windows it spawns a new process
and exits the old one (PID changes), which under NSSM would orphan one instance
AND trigger an NSSM restart → a double instance. The escalation in step 3 is
written BEFORE the exit so Dispatch is notified regardless of whether the
supervisor restarts the service.

Usage
-----
    import service_watchdog as sw
    _HB = sw.Heartbeat()

    def run_cycle():
        try:
            ... do work ...
        finally:
            _HB.beat()          # alive even if the cycle errored

    def main():
        sw.start_watchdog("geo_monitor", _HB, timeout_s=2 * POLL_INTERVAL)
        while True:
            run_cycle()
            time.sleep(POLL_INTERVAL)
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Callable, Optional

logger = logging.getLogger("service_watchdog")

_REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
_DEFAULT_ALERTS_LOG = os.path.join(_REPO_ROOT, "logs", "alerts.log")
_DEFAULT_COORD_QUEUE = os.path.join(_REPO_ROOT, "logs", "coordinator_queue.md")
_RESTART_EXIT_CODE = 1  # non-zero so NSSM AppExit=Restart brings up a fresh process


# ─────────────────────────────────────────────────────────────────────────────
# Pure stall decision
# ─────────────────────────────────────────────────────────────────────────────
def is_stalled(age_s: float, timeout_s: float) -> bool:
    """True when the heartbeat is at least ``timeout_s`` seconds old."""
    return age_s >= timeout_s


# ─────────────────────────────────────────────────────────────────────────────
# Heartbeat — last-cycle-completed timestamp (monotonic, thread-safe)
# ─────────────────────────────────────────────────────────────────────────────
class Heartbeat:
    """A monotonic last-beat timestamp shared between a poll loop and its watchdog.

    ``clock`` is injectable for tests; in production it defaults to
    ``time.monotonic`` (immune to wall-clock/NTP/DST jumps).
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._last = clock()

    def beat(self) -> None:
        with self._lock:
            self._last = self._clock()

    def age(self) -> float:
        with self._lock:
            return self._clock() - self._last


# ─────────────────────────────────────────────────────────────────────────────
# Stall handling — alert, escalate, restart
# ─────────────────────────────────────────────────────────────────────────────
def _force_restart(name: str) -> None:
    """Flush logs and exit non-zero so the NSSM supervisor restarts the service."""
    logger.critical(
        "service_watchdog: %s STALLED — forcing exit(%d) for supervisor restart",
        name, _RESTART_EXIT_CODE,
    )
    logging.shutdown()
    os._exit(_RESTART_EXIT_CODE)


def _default_update_health(name: str, status: str, error: str) -> None:
    """Register the stall with signal_health; degrade silently if unavailable."""
    try:
        import signal_health
        signal_health.update_signal_health(name, status, error)
    except Exception:  # noqa: BLE001 — health registry is best-effort
        pass


def handle_stall(
    name: str,
    age_s: float,
    timeout_s: float,
    *,
    alerts_log: str = _DEFAULT_ALERTS_LOG,
    coord_queue: str = _DEFAULT_COORD_QUEUE,
    restart_fn: Callable[[str], None] = _force_restart,
    update_health: Callable[..., None] = _default_update_health,
) -> None:
    """Default reaction to a detected stall.

    Writes SIGNAL_SOURCE_STALE to alerts.log, registers the stall with
    signal_health, escalates to the coordinator queue, then triggers a restart.
    Every side effect is injectable so tests never touch real logs or kill the
    test process.
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    detail = (
        f"SIGNAL_SOURCE_STALE: {name} watchdog STALLED "
        f"(no completed cycle for {age_s:.0f}s, threshold={timeout_s:.0f}s) "
        f"— forcing restart"
    )

    _safe_append(alerts_log, f"{now_iso} [CRITICAL] {detail}\n")
    logger.critical("service_watchdog: %s", detail)

    update_health(name, "error", f"watchdog stall: age={age_s:.0f}s")

    _escalate_coordinator(coord_queue, name, age_s, timeout_s, now_iso)

    restart_fn(name)


def _safe_append(path: str, text: str) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)
    except OSError as e:
        logger.error("service_watchdog: could not write %s: %s", path, e)


def _escalate_coordinator(
    path: str, name: str, age_s: float, timeout_s: float, now_iso: str
) -> None:
    block = (
        f"\n### DAEMON_STALL — {name} (watchdog forced restart)\n"
        f"- **Status:** OPEN\n"
        f"- **Severity:** HIGH\n"
        f"- **Category:** daemon-health\n"
        f"- **Discovered by:** service_watchdog   "
        f"**First seen:** {now_iso[:19]}\n"
        f"- **Details:** `{name}` completed no poll cycle for {age_s:.0f}s "
        f"(threshold={timeout_s:.0f}s). Hung in a blocking call that escaped the "
        f"per-fetch timeout; watchdog forced a process exit for supervisor restart.\n"
        f"- **Action required (human):** confirm the service came back "
        f"(BotStatus / nssm status); if it is restart-looping, investigate the "
        f"upstream that hangs (DNS path, rate-limit, dead endpoint).\n"
        f"---\n"
    )
    _safe_append(path, block)


# ─────────────────────────────────────────────────────────────────────────────
# Watchdog thread
# ─────────────────────────────────────────────────────────────────────────────
class Watchdog:
    """Handle to a running watchdog thread."""

    def __init__(self, thread: threading.Thread, stop_event: threading.Event):
        self._thread = thread
        self._stop_event = stop_event

    def stop(self, join_timeout: float = 2.0) -> None:
        self._stop_event.set()
        self._thread.join(timeout=join_timeout)

    def is_alive(self) -> bool:
        return self._thread.is_alive()


def start_watchdog(
    name: str,
    heartbeat: Heartbeat,
    timeout_s: float,
    *,
    check_interval_s: Optional[float] = None,
    on_stall: Optional[Callable[[str, float, float], None]] = None,
) -> Watchdog:
    """Start a daemon thread that force-restarts the process if ``heartbeat`` goes
    stale (older than ``timeout_s``).

    ``on_stall(name, age_s, timeout_s)`` defaults to :func:`handle_stall` (alert +
    escalate + restart). The thread fires ``on_stall`` once then exits its loop —
    in production the process is being torn down, so there is nothing more to do.
    """
    if check_interval_s is None:
        check_interval_s = max(1.0, timeout_s / 10.0)
    if on_stall is None:
        on_stall = handle_stall

    stop_event = threading.Event()

    def _loop() -> None:
        logger.info(
            "service_watchdog: monitoring %s (timeout=%.0fs, check=%.2fs)",
            name, timeout_s, check_interval_s,
        )
        while not stop_event.is_set():
            try:
                age = heartbeat.age()
                if is_stalled(age, timeout_s):
                    on_stall(name, age, timeout_s)
                    return
            except Exception:  # noqa: BLE001 — the watchdog must never die quietly
                logger.exception("service_watchdog: check error for %s", name)
            stop_event.wait(check_interval_s)

    thread = threading.Thread(target=_loop, name=f"watchdog-{name}", daemon=True)
    thread.start()
    return Watchdog(thread, stop_event)
