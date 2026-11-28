"""Git worktrees for local runs: the runner works next to a person's clone, never in it.

A local run gets ~/.harness/work/<run_id>/specs (and /code). The person's clone keeps
its branch and its uncommitted changes. Branches and objects are shared with the clone,
so the work branch is visible there after the run (`git switch spec/<pbi>/<role>`).
"""
from __future__ import annotations

import shutil
from pathlib import Path

from harness import gitutil


def worktrees(clone: Path) -> list[dict]:
    """[{"path": Path, "branch": "spec/1/po" | None, "head": sha}] from `git worktree list --porcelain`."""
    out, cur = [], {}
    for line in gitutil.git(clone, "worktree", "list", "--porcelain").splitlines() + [""]:
        if not line.strip():
            if cur:
                out.append(cur)
            cur = {}
            continue
        key, _, value = line.partition(" ")
        if key == "worktree":
            cur = {"path": Path(value).resolve(), "branch": None, "head": None}
        elif key == "branch":
            cur["branch"] = value.removeprefix("refs/heads/")
        elif key == "HEAD":
            cur["head"] = value
    return out


def holder(clone: Path, branch: str) -> Path | None:
    """The worktree that has `branch` checked out, or None."""
    return next((w["path"] for w in worktrees(clone) if w["branch"] == branch), None)


def remove(clone: Path, path: Path) -> None:
    """Remove one worktree (also a half-made one) and prune the admin files."""
    path = Path(path)
    gitutil.git(clone, "worktree", "remove", "--force", str(path), check=False)
    if path.exists():  # not registered (a failed add): a plain folder
        shutil.rmtree(path, ignore_errors=True)
    gitutil.git(clone, "worktree", "prune", check=False)


def create(clone: Path, path: Path, ref: str, branch: str | None = None,
           owned_root: Path | None = None) -> tuple[Path, str | None]:
    """Make a worktree of `clone` at `path` from `ref`. With `branch`, check it out
    (created or reset to `ref`). Returns (path, note).

    A branch that another harness worktree under `owned_root` holds: that worktree is
    from an older run of the same step and is removed. A branch that the person's own
    clone (or any other worktree) holds: stay detached and say so; the runner pushes
    HEAD to the branch, so the result is the same.
    """
    path = Path(path)
    if path.exists():
        remove(clone, path)
    path.parent.mkdir(parents=True, exist_ok=True)
    gitutil.git(clone, "worktree", "add", "--quiet", "--detach", str(path), ref)
    if not branch:
        return path, None
    held = holder(clone, branch)
    if held and owned_root and Path(owned_root).resolve() in held.parents:
        remove(clone, held)
        run_dir = held.parent  # ~/.harness/work/<old run_id>: drop it when nothing is left
        if run_dir != Path(owned_root).resolve() and run_dir.is_dir() and not any(run_dir.iterdir()):
            run_dir.rmdir()
        held = None
    if held:
        return path, (f"branch {branch} is checked out in {held}; the run works detached and pushes "
                      f"HEAD to {branch}")
    gitutil.git(path, "checkout", "--quiet", "-B", branch, ref)
    return path, None
