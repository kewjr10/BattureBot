"""
tools/git_lock.py — Serialization lock for git operations.

All git operations (add, commit, push) across the BattureBot task fleet must
acquire this lock before running.  This prevents concurrent index.lock races
that manifest as virtiofs FUSE ghosts on the Linux<->Windows mount boundary.

Usage:
    from tools.git_lock import git_serialize_lock

    with git_serialize_lock():
        subprocess.run(["git", "add", "-A"], check=True)
        subprocess.run(["git", "commit", "-m", "..."], check=True)

The lock file is .git/batture_commit.lock -- intentionally distinct from git's
own .git/index.lock so the two never collide.

Stale index.lock cleanup
------------------------
git porcelain commands (add, commit) create .git/index.lock while they run.
If a git process is killed mid-operation the lock file is never removed.
On the Linux<->Windows virtiofs FUSE mount boundary Linux cannot unlink the file
(EPERM from the host OS), so the lock persists until manually removed on
Windows.

git_serialize_lock() now calls _clear_stale_index_lock() before acquiring its
own flock, on both platforms:

  - Windows (sys.platform == 'win32'): os.unlink() works normally; the stale
    lock is removed transparently before any git subprocess runs.
  - Linux / virtiofs: os.unlink() raises PermissionError; the function logs an
    actionable Remove-Item command and continues.  Plumbing-only paths
    (tools/git_plumbing_commit.py) are unaffected by index.lock; porcelain
    paths will still fail but now emit a clear diagnostic instead of a cryptic
    "File exists" error.

A lock is considered stale when:
  - .git/index.lock is older than STALE_INDEX_LOCK_AGE_SECS (30 s), AND
  - No git.exe / git process is currently running

If the lock is fresh or a git process is alive, the function waits up to
INDEX_LOCK_WAIT_SECS (10 s) for it to clear before raising RuntimeError.
"""

from __future__ import annotations

try:
    import fcntl
except ImportError:  # Windows has no fcntl -- lock degrades to a no-op below.
    fcntl = None

import logging
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

# Resolve lock file relative to this file's location so it works regardless
# of cwd.  tools/ is one level below the repo root.
_REPO_ROOT = Path(__file__).resolve().parent.parent
_LOCK_PATH = _REPO_ROOT / ".git" / "batture_commit.lock"

LOCK_TIMEOUT_SECONDS = 30

# index.lock tuning -- exposed as module-level names so tests can patch them.
STALE_INDEX_LOCK_AGE_SECS: float = 30.0   # older than this -> stale
INDEX_LOCK_WAIT_SECS: float = 10.0         # wait this long for an active lock

log = logging.getLogger(__name__)


# -- index.lock helpers -------------------------------------------------------

def _log(msg: str) -> None:
    """Write to stderr and the module logger simultaneously."""
    print(msg, file=sys.stderr, flush=True)
    log.info(msg)


def _is_git_process_running() -> bool:
    """Return True if any git.exe / git process appears to be running.

    Uses psutil when available (accurate); falls back to tasklist (Windows) or
    pgrep (Linux).  Returns False on any error so callers fail safe.
    """
    try:
        import psutil  # type: ignore
        for proc in psutil.process_iter(["name"]):
            name = (proc.info.get("name") or "").lower()
            if "git" in name:
                return True
        return False
    except Exception:
        pass

    try:
        if sys.platform == "win32":
            result = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq git.exe", "/NH"],
                capture_output=True, text=True, timeout=5,
            )
            return "git.exe" in result.stdout
        else:
            result = subprocess.run(
                ["pgrep", "-c", "git"],
                capture_output=True, timeout=5,
            )
            return result.returncode == 0
    except Exception:
        return False  # Cannot determine -- assume not running


def _clear_stale_index_lock(
    repo_path: Path,
    *,
    _wait_timeout: float = INDEX_LOCK_WAIT_SECS,
) -> None:
    """Detect and remove a stale .git/index.lock.

    Called by git_serialize_lock() before acquiring its own flock so that a
    crashed prior git process does not permanently block the fleet.

    Parameters
    ----------
    repo_path:
        Root of the git repository (parent of the .git directory).
    _wait_timeout:
        Seconds to wait for an apparently-active lock to clear before raising.
        Exposed for unit testing (pass a small value to avoid slow tests).

    Behaviour
    ---------
    * No lock present -> returns immediately (no-op).
    * Lock present, age > STALE_INDEX_LOCK_AGE_SECS, no git process running
      -> tries os.unlink().
        - Success (Windows / normal Linux): logs "removed stale index.lock".
        - PermissionError (Linux virtiofs EPERM): logs an actionable
          Remove-Item command and returns without raising -- plumbing-only
          callers (git_plumbing_commit) are unaffected; porcelain callers will
          fail on the subsequent git command with the standard git error.
    * Lock present and appears active -> waits up to _wait_timeout seconds for
      it to disappear, then raises RuntimeError if still present.
    """
    lock_path = repo_path / ".git" / "index.lock"

    # stat() is reliable on virtiofs even when open()/unlink() return ENOENT.
    try:
        st = lock_path.stat()
    except (OSError, FileNotFoundError):
        return  # No lock -- nothing to do.

    age = time.time() - st.st_mtime
    git_alive = _is_git_process_running()

    if age > STALE_INDEX_LOCK_AGE_SECS and not git_alive:
        # Lock is stale -- attempt removal.
        try:
            lock_path.unlink()
            _log(f"git_lock: removed stale .git/index.lock (age {age:.0f}s)")
        except PermissionError:
            # Linux<->Windows virtiofs: cannot unlink from the Linux side.
            # Log an actionable message; callers that only use plumbing commands
            # (git_plumbing_commit) will proceed fine regardless.
            _log(
                f"git_lock: WARNING stale .git/index.lock (age {age:.0f}s) "
                "cannot be removed from Linux (virtiofs EPERM). "
                f"Run on Windows to clear it: "
                f"Remove-Item '{repo_path}\\.git\\index.lock'"
            )
        except OSError as exc:
            _log(f"git_lock: WARNING cannot remove .git/index.lock: {exc}")
        return

    # Lock may be actively held -- wait for it to clear.
    deadline = time.monotonic() + _wait_timeout
    while True:
        try:
            lock_path.stat()
        except (OSError, FileNotFoundError):
            return  # Cleared.
        if time.monotonic() >= deadline:
            raise RuntimeError(
                f"git_lock: .git/index.lock still present after "
                f"{_wait_timeout:.0f}s wait "
                f"(age={age:.0f}s, git_running={git_alive}). "
                f"Manual fix on Windows: "
                f"Remove-Item '{repo_path}\\.git\\index.lock'"
            )
        time.sleep(0.25)


# -- serialization lock -------------------------------------------------------

@contextmanager
def git_serialize_lock(timeout: int = LOCK_TIMEOUT_SECONDS):
    """Context manager that serializes git operations.

    On Linux: holds an exclusive flock on .git/batture_commit.lock.
    On Windows: flock unavailable; yields after cleanup only.

    In both cases, _clear_stale_index_lock() runs BEFORE the flock is acquired
    so that a crashed prior git process does not block the fleet.

    If a git subprocess inside the context raises, a second cleanup pass runs
    on the exception path (in case that subprocess left a new index.lock).

    Raises RuntimeError if:
      - The serialization lock cannot be acquired within *timeout* seconds.
      - .git/index.lock is actively held and does not clear within
        INDEX_LOCK_WAIT_SECS.
    """
    # Always attempt stale index.lock cleanup before any git work, regardless
    # of platform.  On Windows this deletes the file; on Linux it logs.
    _clear_stale_index_lock(_REPO_ROOT)

    if sys.platform == "win32" or not hasattr(fcntl, "flock"):
        # Windows: no fcntl -- yield without flock.
        yield
        return

    _LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    lock_fd = open(_LOCK_PATH, "w")
    try:
        _acquire_with_timeout(lock_fd, timeout)
        try:
            yield
        except Exception:
            # Exception path: a git subprocess may have left a new index.lock.
            _clear_stale_index_lock(_REPO_ROOT)
            raise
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
                    f"within {timeout}s -- aborting git operation. "
                    "Check for a stuck task holding the lock."
                )
            time.sleep(0.25)
