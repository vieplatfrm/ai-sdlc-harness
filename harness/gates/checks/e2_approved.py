"""E2: every input has `status: approved`."""
from __future__ import annotations

from harness import frontmatter as fm
from harness.gates.context import FAIL, PASS, CheckResult, GateContext

ID, NAME = "E2", "inputs approved"


def run(ctx: GateContext) -> CheckResult:
    inputs = ctx.file_inputs()
    if not inputs:
        return CheckResult(ID, NAME, PASS, f"n/a for {ctx.role}", applicable=False)
    bad = []
    for inp in inputs:
        try:
            data = ctx.front(inp.name)
        except fm.FrontMatterError as exc:
            bad.append(f"{inp.name} {exc}")
            continue
        if data is None:
            continue  # E1 reports missing files
        status = data.get("status")
        if status != "approved":
            bad.append(f"{inp.name} status={status}")
    return CheckResult(ID, NAME, FAIL, "; ".join(bad)) if bad else CheckResult(ID, NAME, PASS)
