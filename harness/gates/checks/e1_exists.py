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
        issue = ctx.github.get_issue(gh.get("issue_repo"), ctx.pbi)
        if issue is None:
            return CheckResult(ID, NAME, FAIL, f"PBI #{ctx.pbi} not found in {gh.get('issue_repo')}")
        if issue.get("state") != "open":
            return CheckResult(ID, NAME, FAIL, f"PBI #{ctx.pbi} is {issue.get('state')}")
        labels = {lb["name"] for lb in issue.get("labels") or []}
        trigger = gh.get("trigger_label", "ready")
        if trigger not in labels:
            return CheckResult(ID, NAME, FAIL, f"PBI #{ctx.pbi} has no '{trigger}' label")
    return CheckResult(ID, NAME, PASS)
