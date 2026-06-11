"""
tests/test_git_index_lock_cleanup.py
=====================================
Unit tests for the stale .git/index.lock auto-cleanup added to
tools/git_lock.py.

All tests use tmp_path (Linux /tmp) so os.unlink() succeeds regardless of the
virtiofs EPERM that affects the live .git directory on the Windows mount.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest

# Make sure the repo root is on sys.path so the import resolves.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import tools.git_lock as gl
from tools.git_lock import _clear_stale_index_lock, _is_git_process_running


# ── helpers ────────────────────────────────────────────────────────────────────

def _make_lock(git_dir: Path, age_secs: float = 0.0) -> Path:
    """Create a .git/index.lock file and optionally back-date its mtime."""
    git_dir.mkdir(parents=True, exist_ok=True)
    lock = git_dir / "index.lock"
    lock.write_bytes(b"")
    if age_secs > 0:
        old_time = time.time() - age_secs
        os.utime(lock, (old_time, old_time))
    return lock


# ── _clear_stale_index_lock ────────────────────────────────────────────────────

class TestClearStaleIndexLock:

    def test_no_lock_is_noop(self, tmp_path):
        """When no index.lock exists the function returns silently."""
        git_dir = tmp_path / ".git"
        git_dir.mkdir()
        # No lock file — must not raise.
        _clear_stale_index_lock(tmp_path)

    def test_stale_lock_removed(self, tmp_path):
        """A lock older than STALE_INDEX_LOCK_AGE_SECS with no git process
        is deleted, and the function returns without raising."""
        lock = _make_lock(tmp_path / ".git", age_secs=60.0)

        # Ensure _is_git_process_running returns False so the stale path fires.
        with patch.object(gl, "_is_git_process_running", return_value=False):
            _clear_stale_index_lock(tmp_path)

        assert not lock.exists(), "stale index.lock should have been removed"

    def test_stale_lock_removed_default_git_check(self, tmp_path):
        """End-to-end: stale lock removed even without mocking git-process check,
        as long as no git process is actually running during the test suite."""
        lock = _make_lock(tmp_path / ".git", age_secs=60.0)
        # If a real git process happens to be running this test may not delete
        # the lock — acceptable; the important path is the mocked version above.
        try:
            _clear_stale_index_lock(tmp_path)
        except RuntimeError:
            pytest.skip("git process running during test — stale path skipped")
        # If we got here without raising, the lock must be gone.
        assert not lock.exists()

    def test_fresh_lock_raises_after_timeout(self, tmp_path):
        """A fresh lock (age < STALE_INDEX_LOCK_AGE_SECS) causes the function
        to wait, then raise RuntimeError if it never clears."""
        _make_lock(tmp_path / ".git", age_secs=0.0)  # age ≈ 0 s

        with patch.object(gl, "_is_git_process_running", return_value=True):
            with pytest.raises(RuntimeError, match="index.lock"):
                _clear_stale_index_lock(tmp_path, _wait_timeout=0.5)

    def test_lock_cleared_while_waiting(self, tmp_path):
        """If the lock disappears while we're waiting, the function returns
        without raising."""
        import threading

        lock = _make_lock(tmp_path / ".git", age_secs=0.0)

        def _delete_after(delay: float) -> None:
            time.sleep(delay)
            try:
                lock.unlink()
            except FileNotFoundError:
                pass

        with patch.object(gl, "_is_git_process_running", return_value=True):
            t = threading.Thread(target=_delete_after, args=(0.3,), daemon=True)
            t.start()
            # Should NOT raise — the lock disappears before the 5 s timeout.
            _clear_stale_index_lock(tmp_path, _wait_timeout=5.0)
            t.join(timeout=2.0)

        assert not lock.exists()

    def test_git_running_keeps_fresh_lock_waiting(self, tmp_path):
        """When git is running and the lock is fresh, we wait (not delete)."""
        _make_lock(tmp_path / ".git", age_secs=0.0)

        with patch.object(gl, "_is_git_process_running", return_value=True):
            with pytest.raises(RuntimeError):
                _clear_stale_index_lock(tmp_path, _wait_timeout=0.2)


# ── git_serialize_lock integration ────────────────────────────────────────────

class TestGitSerializeLockClearsIndex:

    def test_stale_lock_cleared_before_yield(self, tmp_path):
        """git_serialize_lock() removes a stale index.lock before the body
        executes (monkeypatching _REPO_ROOT to use tmp_path)."""
        lock = _make_lock(tmp_path / ".git", age_secs=60.0)

        with patch.object(gl, "_REPO_ROOT", tmp_path):
            with patch.object(gl, "_is_git_process_running", return_value=False):
                with gl.git_serialize_lock():
                    assert not lock.exists(), (
                        "stale index.lock must be gone inside git_serialize_lock context"
                    )

    def test_no_lock_context_enters_cleanly(self, tmp_path):
        """When no index.lock exists git_serialize_lock enters without error."""
        (tmp_path / ".git").mkdir()
        # No lock file.

        with patch.object(gl, "_REPO_ROOT", tmp_path):
            with gl.git_serialize_lock():
                pass  # Should not raise.


# ── _is_git_process_running smoke test ────────────────────────────────────────

class TestIsGitProcessRunning:

    def test_returns_bool(self):
        """_is_git_process_running() returns a bool without crashing."""
        result = _is_git_process_running()
        assert isinstance(result, bool)
