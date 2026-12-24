"""E1: every input exists on the default branch."""
from __future__ import annotations

import re

from harness import config as hc
from harness import gitutil, projectissue
from harness.gates.context import FAIL, PASS, SKIPPED, CheckResult, GateContext

ID, NAME = "E1", "inputs exist"


def run(ctx: GateContext) -> CheckResult:
    inputs = hc.role_inputs(ctx.cfg, ctx.role)
    missing = [i.name for i in inputs
               if i.kind == "file" and not gitutil.exists(ctx.repo, ctx.ref, ctx.path(i.name))]
    if missing:
        return CheckResult(ID, NAME, FAIL, "missing: " + ", ".join(missing))

    if any(i.kind == "pbi" for i in inputs):
        if ctx.offline or ctx.github is None:
            return CheckResult(ID, NAME, SKIPPED, "PBI not checked (offline)")
        gh = (ctx.cfg.get("pbi") or {}).get("github") or {}
        number = ctx.pbi
        if str(ctx.pbi) == hc.PROJECT:   # the project workflow reads the project issue
            number = projectissue.number(ctx.cfg, ctx.github)
            if not number:
                return CheckResult(ID, NAME, FAIL, "no project issue: run `harness project init \"<mission>\"`")
        issue = ctx.github.get_issue(gh.get("issue_repo"), number)
        if issue is None:
            return CheckResult(ID, NAME, FAIL, f"PBI #{number} not found in {gh.get('issue_repo')}")
        if issue.get("state") != "open":
            return CheckResult(ID, NAME, FAIL, f"PBI #{number} is {issue.get('state')}")
        labels = {lb["name"] for lb in issue.get("labels") or []}
        trigger = gh.get("trigger_label", "ready")
        if trigger not in labels:
            return CheckResult(ID, NAME, FAIL, f"PBI #{number} has no '{trigger}' label")
        blocked = _open_dependency(ctx, issue)
        if blocked:
            return CheckResult(ID, NAME, FAIL, blocked)
    return CheckResult(ID, NAME, PASS)


def _open_dependency(ctx: GateContext, issue: dict) -> str | None:
    """G96: the PBI says `Depends on: P-nn` (a brief item). That item's issue must be closed (done) before this
    PBI starts. Returns the reason to stop, or None. A brief item with no issue is a stop too: the issue is made
    from the brief, so a missing one means the project set-up is not finished."""
    from harness.adapters.github import GitHubAdapter

    match = re.search(r"^Depends on:[ \t]*(.*)$", issue.get("body") or "", re.M)
    if not match:
        return None
    adapter = GitHubAdapter(ctx.cfg, ctx.github)
    for item in dict.fromkeys(re.findall(r"P-\d+", match.group(1))):
        found = adapter.find_by_marker(f"<!-- harness:brief-item:{item} -->")
        if found is None:
            return f"depends on {item}, which has no issue in the specs repo"
        dep = ctx.github.get_issue(ctx.cfg["pbi"]["github"]["issue_repo"], found["number"])
        if dep is None or dep.get("state") != "closed":
            return f"depends on {item} (PBI #{found['number']}), which is not done: start this PBI after it"
    return None
