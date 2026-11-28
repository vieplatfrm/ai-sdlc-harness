"""E4: every question in every input has a recorded choice."""
from __future__ import annotations

from harness import frontmatter as fm
from harness import markdown as md
from harness.gates.context import FAIL, PASS, CheckResult, GateContext

ID, NAME = "E4", "questions decided"


def run(ctx: GateContext) -> CheckResult:
    inputs = ctx.file_inputs()
    if not inputs:
        return CheckResult(ID, NAME, PASS, f"n/a for {ctx.role}", applicable=False)
    bad = []
    for inp in inputs:
        text = ctx.read(inp.name)
        if text is None:
            continue
        try:
            data, body = fm.split(text)
        except fm.FrontMatterError as exc:
            bad.append(f"{inp.name} {exc}")
            continue
        decisions = (data or {}).get("decisions") or {}
        for q in md.questions(body):
            if fm.decision_value(decisions, q.qid) is None:
                bad.append(f"{inp.name} {q.qid} has no decision")
    return CheckResult(ID, NAME, FAIL, "; ".join(bad)) if bad else CheckResult(ID, NAME, PASS)
