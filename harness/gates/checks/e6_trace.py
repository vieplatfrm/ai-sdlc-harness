"""E6: every upstream ID that this role must cover exists.

Rules come from `roles.<role>.entry_trace` in harness.yaml. Example: before
QE-1 starts, every REQ in requirements.md has an @REQ scenario.
"""
from __future__ import annotations

from harness import config as hc
from harness import frontmatter as fm
from harness import markdown as md
from harness.gates.context import FAIL, PASS, CheckResult, GateContext

ID, NAME = "E6", "trace IDs present"


def run(ctx: GateContext) -> CheckResult:
    rules = hc.role_cfg(ctx.cfg, ctx.role).get("entry_trace") or []
    if not rules:
        return CheckResult(ID, NAME, PASS, f"n/a for {ctx.role}", applicable=False)
    problems = []
    for rule in rules:
        prefix = rule["id"]
        src, dst = rule["defined_in"], rule["must_appear_in"]
        src_text, dst_text = ctx.read(src), ctx.read(dst)
        if src_text is None or dst_text is None:
            continue  # E1 reports missing files
        defined = md.defined_ids(fm.body(src_text), prefix)
        if not defined:
            problems.append(f"{src} defines no {prefix}-nn")
            continue
        found = md.referenced_ids(fm.body(dst_text), prefix, tagged=bool(rule.get("tagged")))
        missing = sorted(set(defined) - found)
        if missing:
            how = "tagged @" if rule.get("tagged") else ""
            problems.append(f"{how}{', '.join(missing)} not in {dst}")
    return CheckResult(ID, NAME, FAIL, "; ".join(problems)) if problems else CheckResult(ID, NAME, PASS)
