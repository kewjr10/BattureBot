"""
tools/git_lock.py — Serialization lock for git operations.

All git operations (add, commit, push) across the BattureBot task fleet must
acquire this lock before running.  This prevents concurrent index.lock races
that manifest as virtiofs FUSE ghosts on the Linux↔Windows mount boundary.

Usage:
    from tools.git_lock import git_serialize_lock

    with git_serialize_lock():
        subprocess.run(["git", "add", "-A"], check=True)
        subprocess.run(["git", "commit", "-m", "..."], check=True)

The lock file is .git/batture_commit.lock — intentionally distinct from git's
own .git/index.lock so the two never collide.
"""

try:
    import fcntl
except ImportError:  # Windows has no fcntl — lock degrades to a no-op below.
    fcntl = None
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path

# Resolve lock file relative to this file's location so it works regardless
# of cwd.  tools/ is one level below the repo root.
_REPO_ROOT = Path(__file__).resolve().parent.parent
_LOCK_PATH = _REPO_ROOT / ".git" / "batture_commit.lock"

LOCK_TIMEOUT_SECONDS = 30


@contextmanager
def git_serialize_lock(timeout: int = LOCK_TIMEOUT_SECONDS):
    """Context manager that holds an exclusive flock on .git/batture_commit.lock.

    Raises RuntimeError if the lock cannot be acquired within *timeout* seconds.
    Never uses LOCK_NB + spin — the blocking flock call naturally yields to the
    OS scheduler, so CPU is not wasted while waiting.

    On non-Linux platforms (e.g. Windows) fcntl is unavailable; the lock
    degrades gracefully to a no-op so Windows-side tooling is not broken.
    """
    if sys.platform == "win32" or not hasattr(fcntl, "flock"):
        # Windows: no fcntl — yield without locking (git serialization is a
        # Linux-only concern for this repo's FUSE mount).
        yield
        return

    _LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    lock_fd = open(_LOCK_PATH, "w")
    try:
        _acquire_with_timeout(lock_fd, timeout)
        try:
            yield
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
    finally:
        lock_fd.close()


def _acquire_with_timeout(lock_fd, timeout: int) -> None:
    """Attempt a non-blocking flock in a tight loop until *timeout* expires.

    We avoid LOCK_NB with a busy-wait; instead we rely on a short sleep between
    attempts so the scheduler can run other waiters.
    """
    deadline = time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return  # acquired
        except OSError:
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    f"git_serialize_lock: could not acquire {_LOCK_PATH} "
                    f"within {timeout}s — aborting git operation. "
                    "Check for a stuck task holding the lock."
                )
            time.sleep(0.25)
