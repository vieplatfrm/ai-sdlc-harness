"""E1: every input exists on the default branch."""
from __future__ import annotations

from harness import config as hc
from harness import gitutil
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
            number = (ctx.cfg.get("project") or {}).get("issue")
            if not number:
                return CheckResult(ID, NAME, FAIL, "set `project.issue` (the issue number of the project) "
                                                   "in harness-overrides.yaml")
        issue = ctx.github.get_issue(gh.get("issue_repo"), number)
        if issue is None:
            return CheckResult(ID, NAME, FAIL, f"PBI #{number} not found in {gh.get('issue_repo')}")
        if issue.get("state") != "open":
            return CheckResult(ID, NAME, FAIL, f"PBI #{number} is {issue.get('state')}")
        labels = {lb["name"] for lb in issue.get("labels") or []}
        trigger = gh.get("trigger_label", "ready")
        if trigger not in labels:
            return CheckResult(ID, NAME, FAIL, f"PBI #{number} has no '{trigger}' label")
    return CheckResult(ID, NAME, PASS)
