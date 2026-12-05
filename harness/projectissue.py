"""The issue that describes a project (G68). One project for each specs repo.

`harness project init "<mission>"` opens it with a hidden marker. The harness finds it by that marker, so no
configuration is needed. `project.issue` in the overrides still wins when it is set.
"""
from __future__ import annotations

MARKER = "<!-- harness:project -->"
TITLE_CHARS = 80


def title_of(mission: str) -> str:
    first = " ".join((mission.strip().splitlines() or [""])[0].split())
    first = first.rstrip(".")
    if len(first) > TITLE_CHARS:
        first = first[:TITLE_CHARS - 1].rstrip() + "…"
    return f"Project: {first}"


def body_of(mission: str) -> str:
    return (f"## Mission\n\n{mission.strip()}\n\n"
            "The harness reads this mission, asks the questions that it leaves open, and writes the project brief. "
            f"Do not remove the marker below.\n\n{MARKER}")


def find(gh, repo: str) -> int | None:
    """The oldest issue of `repo` whose body holds the marker."""
    page, found = 1, []
    while True:
        issues = gh.get(f"/repos/{repo}/issues", state="all", per_page=100, page=page) or []
        found += [it["number"] for it in issues if "pull_request" not in it and MARKER in (it.get("body") or "")]
        if len(issues) < 100:
            return min(found) if found else None
        page += 1


_FOUND: dict[str, int] = {}   # repo -> issue number, kept for the process: the loop asks at each poll


def number(cfg: dict, gh) -> int | None:
    """The project issue: `project.issue` of the configuration, else the issue with the marker."""
    configured = (cfg.get("project") or {}).get("issue")
    if configured:
        return int(configured)
    repo = ((cfg.get("pbi") or {}).get("github") or {}).get("issue_repo")
    if gh is None or not repo:
        return None
    if repo not in _FOUND:
        n = find(gh, repo)
        if n is None:
            return None
        _FOUND[repo] = n
    return _FOUND[repo]
