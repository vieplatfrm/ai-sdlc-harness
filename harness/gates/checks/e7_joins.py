"""E7: joins are complete (`per: task`, `all-tasks-of`)."""
from __future__ import annotations

from harness import config as hc
from harness import frontmatter as fm
from harness import markdown as md
from harness.gates.context import FAIL, PASS, SKIPPED, CheckResult, GateContext

ID, NAME = "E7", "joins complete"


def tasks_of(ctx: GateContext, name: str) -> list[str] | None:
    text = ctx.read(name)
    if text is None:
        return None
    return sorted(md.defined_ids(fm.body(text), "T"))


def task_deps(plan_body: str) -> dict[str, list[str]]:
    """{T-02: [T-01]} from the 'Depends on' column of the tasks table."""
    deps: dict[str, list[str]] = {}
    col = None
    for ln in md.scan(plan_body):
        if ln.in_code or not md.is_table_line(ln.text):
            col = None if not md.is_table_line(ln.text) else col
            continue
        cells = md.split_row(ln.text)
        lowered = [c.lower() for c in cells]
        if "depends on" in lowered:
            col = lowered.index("depends on")
            continue
        if col is None or col >= len(cells):
            continue
        ids = md.referenced_ids(cells[0], "T")
        if ids:
            deps[sorted(ids)[0]] = sorted(md.referenced_ids(cells[col], "T"))
    return deps


def branch_for(ctx: GateContext, task: str) -> str:
    tpl = next((o.branch for o in hc.role_outputs(ctx.cfg, "dev") if o.branch), "feature/{pbi}-{task}")
    return hc.expand(tpl, ctx.pbi, task)


def run(ctx: GateContext) -> CheckResult:
    rcfg = hc.role_cfg(ctx.cfg, ctx.role)
    joins = [i for i in hc.role_inputs(ctx.cfg, ctx.role) if i.kind == "join"]
    per_task = rcfg.get("per") == "task"
    if not joins and not per_task:
        return CheckResult(ID, NAME, PASS, f"n/a for {ctx.role}", applicable=False)

    problems = []
    skipped = False
    if per_task:
        plan = next((i.name for i in ctx.file_inputs() if i.name == "plan.md"), "plan.md")
        tasks = tasks_of(ctx, plan)
        if not ctx.task:
            problems.append("role runs per task: give --task T-nn")
        elif tasks is not None:
            want = md.norm_id("T", ctx.task.split("-")[-1]) if any(c.isdigit() for c in ctx.task) else ctx.task
            if want not in tasks:
                problems.append(f"{ctx.task} is not a task in {plan}")
            else:
                deps = task_deps(fm.body(ctx.read(plan) or "")).get(want, [])
                if deps and (ctx.offline or ctx.github is None):
                    skipped = True
                elif deps:
                    code = ctx.repo_slug("code")
                    for dep in deps:
                        prs = ctx.github.prs_for_branch(code, branch_for(ctx, dep)) if code else []
                        if not any(pr.get("merged_at") for pr in prs):
                            problems.append(f"{want} depends on {dep}, which is not merged")

    for join in joins:
        src = hc.join_source(join)
        tasks = tasks_of(ctx, src)
        if tasks is None:
            continue  # E1-style: the source is missing
        if not tasks:
            problems.append(f"{src} defines no tasks")
            continue
        if ctx.offline or ctx.github is None:
            if problems:
                return CheckResult(ID, NAME, FAIL, "; ".join(problems))
            return CheckResult(ID, NAME, SKIPPED, "needs GitHub (offline)")
        code = ctx.repo_slug("code")
        if not code:
            problems.append("code repo slug unknown (set repos.code)")
            continue
        for task in tasks:
            branch = branch_for(ctx, task)
            prs = ctx.github.prs_for_branch(code, branch)
            if any(pr.get("state") == "open" for pr in prs):
                problems.append(f"{task} PR is still open")
            elif not any(pr.get("merged_at") for pr in prs):
                problems.append(f"{task} has no merged PR ({branch})")
    if problems:
        return CheckResult(ID, NAME, FAIL, "; ".join(problems))
    if skipped:
        return CheckResult(ID, NAME, SKIPPED, "task dependencies need GitHub (offline)")
    return CheckResult(ID, NAME, PASS)
