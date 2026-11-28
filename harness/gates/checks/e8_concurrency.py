"""E8: no other run for this PBI and role is active."""
from __future__ import annotations

import os

from harness.gates.context import FAIL, PASS, SKIPPED, CheckResult, GateContext

ID, NAME = "E8", "no active run"


def run_name(ctx: GateContext) -> str:
    tpl = (ctx.cfg.get("runner") or {}).get("run_name", "harness pbi-{pbi}-{role}")
    name = tpl.replace("{pbi}", str(ctx.pbi)).replace("{role}", ctx.role)
    if ctx.task:
        name += f"-{ctx.task}"
    return name


def run(ctx: GateContext) -> CheckResult:
    if ctx.offline or ctx.github is None:
        return CheckResult(ID, NAME, SKIPPED, "needs GitHub (offline)")
    slug = ctx.repo_slug("specs")
    if not slug:
        return CheckResult(ID, NAME, FAIL, "specs repo slug unknown (set repos.specs)")
    me = os.environ.get("GITHUB_RUN_ID")
    want = run_name(ctx)
    active = [r for r in ctx.github.active_runs(slug)
              if r.get("display_title") == want and str(r.get("id")) != str(me)]
    if active:
        return CheckResult(ID, NAME, FAIL, f"run {active[0].get('id')} holds pbi-{ctx.pbi}-{ctx.role}")
    return CheckResult(ID, NAME, PASS)
