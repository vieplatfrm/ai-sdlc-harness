"""E3: every input passed its validators on the commit that last changed it."""
from __future__ import annotations

import time

from harness import gitutil
from harness.gates.context import FAIL, PASS, SKIPPED, CheckResult, GateContext

ID, NAME = "E3", "validators green"


def run(ctx: GateContext) -> CheckResult:
    inputs = ctx.file_inputs()
    if not inputs:
        return CheckResult(ID, NAME, PASS, f"n/a for {ctx.role}", applicable=False)
    if ctx.offline or ctx.github is None:
        return CheckResult(ID, NAME, SKIPPED, "needs GitHub (offline)")
    slug = ctx.repo_slug("specs")
    if not slug:
        return CheckResult(ID, NAME, FAIL, "specs repo slug unknown (set repos.specs)")
    bad, stuck = [], False
    for inp in inputs:
        sha = gitutil.last_commit(ctx.repo, ctx.ref, ctx.path(inp.name))
        if sha is None:
            continue  # E1 reports missing files
        state = ctx.github.commit_ci_state(slug, sha)
        if state != "success":
            bad.append(f"{inp.name} CI={state} on {sha[:8]}")
            ts = gitutil.commit_time(ctx.repo, sha)
            if ts and time.time() - ts > ctx.stuck_seconds():
                stuck = True
    if bad:
        hint = (". If an older harness version made that failure, run `harness revalidate --file <input>` "
                "(G76) to run the validators of that commit again")
        return CheckResult(ID, NAME, FAIL, "; ".join(bad) + hint, stuck=stuck)
    return CheckResult(ID, NAME, PASS)
