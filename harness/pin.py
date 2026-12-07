"""`harness pin <version>`: point every harness reference of a consumer repo at one release (G75).

A consumer workflow names the harness three ways: the reusable workflows (`uses: <org>/ai-sdlc-harness/...@vX`),
`harness_ref: vX`, and a `git clone --branch vX` of the harness. Rewriting only one of them leaves CI running other
code than the workflow that calls it. This command rewrites all of them, or only reports (`--check`).
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

WORKFLOW = ".github/workflows/harness.yml"
VERSION = re.compile(r"(?<![\w.])v\d+\.\d+(?:\.\d+)?(?![\w.])")
REPO_RE = re.compile(r"([\w.-]+/ai-sdlc-harness)")


def refs(text: str) -> list[tuple[int, str, str]]:
    """(line number, version, line) of each harness reference: a line that names the harness and has a version."""
    out = []
    for n, line in enumerate(text.splitlines(), start=1):
        if "harness" in line.lower() and not line.lstrip().startswith("#"):
            out += [(n, m.group(0), line) for m in VERSION.finditer(line)]
    return out


def versions(text: str) -> set[str]:
    return {v for _, v, _ in refs(text)}


def rewrite(text: str, version: str) -> str:
    lines = text.splitlines(keepends=True)
    for n, _, _ in refs(text):
        lines[n - 1] = VERSION.sub(version, lines[n - 1])
    return "".join(lines)


def tag_exists(text: str, version: str) -> bool | None:
    """Does the tag exist in the harness repo? None when it cannot be asked (no git access)."""
    m = REPO_RE.search(text)
    if not m:
        return None
    url = f"https://github.com/{m.group(1)}.git"
    try:
        proc = subprocess.run(["git", "ls-remote", "--exit-code", "--tags", url, version],
                              capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.returncode == 0 if proc.returncode in (0, 2) else None


def run(repo: Path, version: str | None, check: bool = False, verify: bool = True) -> tuple[int, list[str]]:
    """Returns (exit code, lines to print). Exit 0: all references are one version (and, when pinning, rewritten)."""
    path = Path(repo) / WORKFLOW
    if not path.is_file():
        return 2, [f"{path} not found. Run it in a consumer repo, or give --repo."]
    text = path.read_text(encoding="utf-8")
    found = refs(text)
    have = sorted(versions(text))
    out = [f"{WORKFLOW}: {len(found)} harness reference(s), version(s): {', '.join(have) or 'none'}"]
    if check or version is None:
        if len(have) > 1:
            out += [f"  line {n}: {v}" for n, v, _ in found]
            out.append("the references disagree: run `harness pin <version>`")
            return 1, out
        return 0, out
    if not re.fullmatch(r"v\d+\.\d+\.\d+", version):
        return 2, out + [f"'{version}' is not a release tag like v1.17.0"]
    if verify and tag_exists(text, version) is False:
        return 1, out + [f"the tag {version} does not exist in the harness repo. Push the tag first (or --no-verify)"]
    new = rewrite(text, version)
    if new == text:
        return 0, out + [f"already pinned to {version}"]
    path.write_text(new, encoding="utf-8")
    out += [f"  line {n}: {v} -> {version}" for n, v, _ in found if v != version]
    out.append(f"pinned {len(found)} reference(s) to {version}. Review `git diff`, commit and open the PR")
    return 0, out
