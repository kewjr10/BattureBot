"""
tools/git_plumbing_commit.py — Virtiofs-safe git commits via plumbing commands.
================================================================================

On the Linux↔Windows virtiofs FUSE mount boundary, git porcelain commands
(git add, git commit, git update-ref) create index.lock / HEAD.lock files that
produce permanent ghost inodes the guest OS cannot clean up.  Every subsequent
git invocation sees the ghost and refuses to run.

This module bypasses the entire index and ref-update path by using only git
PLUMBING commands that never create lock files:

  1. git hash-object -w --stdin   — write blob content to the object store
  2. git mktree                   — assemble a tree from blob/subtree entries
  3. git commit-tree              — create a commit object from a tree SHA
  4. Direct write to .git/refs/heads/<branch> — advance the branch pointer
                                   without git update-ref (which creates a lock)

Usage
-----
    from tools.git_plumbing_commit import plumbing_commit

    sha = plumbing_commit(
        files=[
            ("tests/conftest.py", new_conftest_bytes),
            ("tools/git_plumbing_commit.py", self_bytes),
        ],
        message="fix: prevent test log contamination of logs/forex_bot.log",
    )
    print("committed:", sha)

The function serialises through git_serialize_lock (tools/git_lock.py) so it
plays nicely with the rest of the BattureBot task fleet.

Hard constraints (per CLAUDE.md)
---------------------------------
- NEVER uses git add, git commit, or git update-ref.
- NEVER modifies config.py or live order paths.
- Uses git_serialize_lock for all git object/ref writes.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Tuple

# Repo root: one level above this file's directory (tools/).
_DEFAULT_REPO_ROOT: Path = Path(__file__).resolve().parent.parent

# Commit author identity.  GitHub noreply address so commits are attributed
# to kewjr10 on GitHub without exposing a real email address.
_AUTHOR_NAME  = "kewjr10"
_AUTHOR_EMAIL = "68343217+kewjr10@users.noreply.github.com"

# Import the serialisation lock (no-op on Windows; exclusive flock on Linux).
sys.path.insert(0, str(_DEFAULT_REPO_ROOT))
from tools.git_lock import git_serialize_lock  # noqa: E402


# ── Internal helpers ──────────────────────────────────────────────────────────

def _git(cmd: List[str], stdin: Optional[bytes] = None,
         cwd: Optional[Path] = None) -> str:
    """Run a git plumbing command and return stdout stripped.

    Raises RuntimeError on non-zero exit.  Never uses git add / commit /
    update-ref — those create lock files that ghost on virtiofs.
    """
    result = subprocess.run(
        cmd,
        input=stdin,
        capture_output=True,
        cwd=str(cwd or _DEFAULT_REPO_ROOT),
    )
    if result.returncode != 0:
        raise RuntimeError(
            "git plumbing command failed: {}\n"
            "stderr: {}\nstdout: {}".format(
                " ".join(cmd),
                result.stderr.decode(errors="replace"),
                result.stdout.decode(errors="replace"),
            )
        )
    return result.stdout.decode(errors="replace").strip()


def _write_blob(content: bytes, repo_root: Path) -> str:
    """Hash and store *content* as a git blob object.  Returns the SHA-1."""
    return _git(["git", "hash-object", "-w", "--stdin"],
                stdin=content, cwd=repo_root)


def _read_tree_entries(tree_sha: str, repo_root: Path) -> dict:
    """Return {name: (mode, obj_type, sha)} for every entry in *tree_sha*.

    Returns an empty dict for an empty or non-existent tree.
    """
    if not tree_sha:
        return {}
    try:
        raw = _git(["git", "cat-file", "-p", tree_sha], cwd=repo_root)
    except RuntimeError:
        return {}
    entries: dict = {}
    for line in raw.splitlines():
        if "\t" not in line:
            continue
        meta, name = line.split("\t", 1)
        parts = meta.split()
        if len(parts) != 3:
            continue
        mode, obj_type, sha = parts
        entries[name] = (mode, obj_type, sha)
    return entries


def _write_tree(entries: dict, repo_root: Path) -> str:
    """Create a git tree object from *entries* and return its SHA-1.

    *entries*: {name: (mode, obj_type, sha)}
    """
    lines = []
    for name, (mode, obj_type, sha) in sorted(entries.items()):
        lines.append("{} {} {}\t{}".format(mode, obj_type, sha, name))
    stdin = "\n".join(lines).encode("utf-8")
    return _git(["git", "mktree"], stdin=stdin, cwd=repo_root)


def _head_tree_sha(repo_root: Path) -> Optional[str]:
    """Return the tree SHA for HEAD, or None if the repo has no commits yet."""
    try:
        return _git(["git", "rev-parse", "HEAD^{tree}"], cwd=repo_root)
    except RuntimeError:
        return None


def _head_commit_sha(repo_root: Path) -> Optional[str]:
    """Return the HEAD commit SHA, or None for an empty repo."""
    try:
        return _git(["git", "rev-parse", "HEAD"], cwd=repo_root)
    except RuntimeError:
        return None


def _insert_blob_into_tree(
    tree_sha: Optional[str],
    path_parts: List[str],
    blob_sha: str,
    repo_root: Path,
) -> str:
    """Recursively insert a blob into a tree at *path_parts* and return the
    new tree SHA.

    If *tree_sha* is None the subtree is built from scratch (empty).
    """
    entries = _read_tree_entries(tree_sha, repo_root) if tree_sha else {}

    name = path_parts[0]
    if len(path_parts) == 1:
        # Leaf: place the blob here, replacing any existing entry.
        entries[name] = ("100644", "blob", blob_sha)
    else:
        # Intermediate directory: recurse into the existing subtree (if any).
        existing_subtree_sha = entries.get(name, (None, None, None))[2] \
            if name in entries else None
        new_subtree_sha = _insert_blob_into_tree(
            existing_subtree_sha, path_parts[1:], blob_sha, repo_root
        )
        entries[name] = ("040000", "tree", new_subtree_sha)

    return _write_tree(entries, repo_root)


# ── Public API ────────────────────────────────────────────────────────────────

def plumbing_commit(
    files: List[Tuple[str, bytes]],
    message: str,
    repo_root: Optional[Path] = None,
    author_name:  str = _AUTHOR_NAME,
    author_email: str = _AUTHOR_EMAIL,
    branch: str = "master",
) -> str:
    """Create a git commit without touching the git index or any lock files.

    Parameters
    ----------
    files:
        List of ``(repo-relative-path, content-bytes)`` pairs.  Use forward
        slashes as path separators (e.g. ``"tests/conftest.py"``).
    message:
        Commit message string.
    repo_root:
        Absolute path to the repo root.  Defaults to the parent of
        ``tools/`` (i.e. the BattureBot repo root).
    author_name / author_email:
        Git author identity.  Defaults to the project's GitHub identity.
    branch:
        Branch to advance by writing ``.git/refs/heads/<branch>``.
        Default ``"master"``.

    Returns
    -------
    str
        The new commit SHA-1 (40 hex characters).

    Notes
    -----
    Does NOT use:
      - ``git add``         (creates .git/index.lock → FUSE ghost)
      - ``git commit``      (same)
      - ``git update-ref``  (creates HEAD.lock / ref.lock → FUSE ghost)

    Uses instead: ``hash-object``, ``mktree``, ``commit-tree``, and direct
    Python ``Path.write_text()`` to advance the branch ref.

    All git object/ref writes are serialised through ``git_serialize_lock``
    (tools/git_lock.py) to prevent concurrent index-lock races.
    """
    if repo_root is None:
        repo_root = _DEFAULT_REPO_ROOT
    repo_root = Path(repo_root).resolve()

    with git_serialize_lock():
        # ── Step 1: write blobs for all new/changed files ─────────────────────
        blob_map: dict[str, str] = {}
        for relpath, content in files:
            blob_sha = _write_blob(content, repo_root)
            blob_map[relpath] = blob_sha
            print("  blob  {}: {}".format(relpath, blob_sha), file=sys.stderr)

        # ── Step 2: build new root tree by grafting blobs onto HEAD tree ──────
        root_tree_sha: Optional[str] = _head_tree_sha(repo_root)
        for relpath, blob_sha in blob_map.items():
            parts = relpath.replace("\\", "/").split("/")
            root_tree_sha = _insert_blob_into_tree(
                root_tree_sha, parts, blob_sha, repo_root
            )
            print("  tree  updated for {}".format(relpath), file=sys.stderr)

        # ── Step 3: create the commit object ──────────────────────────────────
        parent_sha = _head_commit_sha(repo_root)
        env = os.environ.copy()
        env["GIT_AUTHOR_NAME"]     = author_name
        env["GIT_AUTHOR_EMAIL"]    = author_email
        env["GIT_COMMITTER_NAME"]  = author_name
        env["GIT_COMMITTER_EMAIL"] = author_email

        commit_cmd = ["git", "commit-tree", root_tree_sha, "-m", message]
        if parent_sha:
            commit_cmd += ["-p", parent_sha]

        result = subprocess.run(
            commit_cmd,
            capture_output=True,
            env=env,
            cwd=str(repo_root),
        )
        if result.returncode != 0:
            raise RuntimeError(
                "git commit-tree failed:\n{}".format(
                    result.stderr.decode(errors="replace")
                )
            )
        commit_sha = result.stdout.decode(errors="replace").strip()
        print("  commit {}".format(commit_sha), file=sys.stderr)

        # ── Step 4: advance branch ref via direct file write ──────────────────
        # git update-ref creates HEAD.lock / ref.lock files that FUSE-ghost.
        # Writing the file directly is equivalent and lock-free.
        refs_dir = repo_root / ".git" / "refs" / "heads"
        refs_dir.mkdir(parents=True, exist_ok=True)
        ref_path = refs_dir / branch
        ref_path.write_text(commit_sha + "\n", encoding="utf-8")
        print("  ref   refs/heads/{} → {}".format(branch, commit_sha),
              file=sys.stderr)

    return commit_sha


# ── CLI entry point ───────────────────────────────────────────────────────────

def main() -> int:
    """CLI: python tools/git_plumbing_commit.py <message> <file1> [<file2> …]

    Reads each file from disk and commits it.  Paths are resolved relative to
    the repo root.  Intended for quick manual use; for programmatic use import
    and call :func:`plumbing_commit` directly.
    """
    if len(sys.argv) < 3:
        print(
            "usage: python tools/git_plumbing_commit.py <message> <file1> [<file2> …]",
            file=sys.stderr,
        )
        return 1

    message = sys.argv[1]
    repo_root = _DEFAULT_REPO_ROOT
    files: List[Tuple[str, bytes]] = []

    for arg in sys.argv[2:]:
        p = Path(arg)
        if not p.is_absolute():
            p = Path.cwd() / p
        p = p.resolve()
        relpath = str(p.relative_to(repo_root)).replace("\\", "/")
        content = p.read_bytes()
        files.append((relpath, content))
        print("  queued {}".format(relpath), file=sys.stderr)

    sha = plumbing_commit(files, message, repo_root=repo_root)
    print(sha)
    return 0


if __name__ == "__main__":
    sys.exit(main())
