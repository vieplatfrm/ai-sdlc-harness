"""Small wrappers around the local git CLI. Git is the source of facts (D26)."""
from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path


class GitError(RuntimeError):
    pass


def git(repo: str | Path, *args: str, check: bool = True) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8",
    )
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {proc.stderr.strip()}")
    return proc.stdout


def default_branch(repo: str | Path, fallback: str = "main") -> str:
    out = git(repo, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD", check=False).strip()
    if out:
        return out.rsplit("/", 1)[-1]
    for name in (fallback, "main", "master"):
        if git(repo, "rev-parse", "--verify", "--quiet", name, check=False).strip():
            return name
    return fallback


def resolve_ref(repo: str | Path, ref: str) -> str:
    """Prefer the local branch. Use origin/<ref> if the local one does not exist."""
    for cand in (ref, f"origin/{ref}"):
        if git(repo, "rev-parse", "--verify", "--quiet", cand, check=False).strip():
            return cand
    raise GitError(f"ref '{ref}' not found")


def merged_ref(repo: str | Path, branch: str) -> str:
    """The merged state of a branch: origin/<branch> if it exists, else the local branch.
    A local clone can be behind GitHub; in CI the two are the same commit."""
    for cand in (f"origin/{branch}", branch):
        if git(repo, "rev-parse", "--verify", "--quiet", cand, check=False).strip():
            return cand
    raise GitError(f"ref '{branch}' not found")


def exists(repo: str | Path, ref: str, path: str) -> bool:
    return blob_sha(repo, ref, path) is not None


def show(repo: str | Path, ref: str, path: str) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(repo), "show", f"{ref}:{path}"],
        capture_output=True, text=True, encoding="utf-8",
    )
    return proc.stdout if proc.returncode == 0 else None


def blob_sha(repo: str | Path, ref: str, path: str) -> str | None:
    out = git(repo, "rev-parse", "--verify", "--quiet", f"{ref}:{path}", check=False).strip()
    return out or None


def last_commit(repo: str | Path, ref: str, path: str) -> str | None:
    out = git(repo, "log", "-1", "--format=%H", ref, "--", path, check=False).strip()
    return out or None


def commit_time(repo: str | Path, sha: str) -> int | None:
    out = git(repo, "show", "-s", "--format=%ct", sha, check=False).strip()
    return int(out) if out.isdigit() else None


def ls_tree(repo: str | Path, ref: str, prefix: str) -> list[str]:
    out = git(repo, "ls-tree", "-r", "--name-only", ref, "--", prefix, check=False)
    return [line for line in out.splitlines() if line]


def current_branch(repo: str | Path) -> str:
    return git(repo, "rev-parse", "--abbrev-ref", "HEAD", check=False).strip()


def remote_slug(repo: str | Path) -> str | None:
    """owner/name from the origin URL, if any."""
    url = git(repo, "remote", "get-url", "origin", check=False).strip()
    if not url:
        return None
    url = url.removesuffix(".git")
    if url.startswith("git@"):
        url = url.split(":", 1)[-1]
    parts = url.rstrip("/").split("/")
    return "/".join(parts[-2:]) if len(parts) >= 2 else None


def file_blob_sha(path: str | Path) -> str:
    """Git blob SHA of a working-tree file (the value `git hash-object` gives)."""
    data = Path(path).read_bytes()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
