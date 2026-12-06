"""E5: inputs agree. Each `upstream` SHA equals the current SHA of that file."""
from __future__ import annotations

from harness import config as hc
from harness import frontmatter as fm
from harness import gitutil
from harness.gates.context import FAIL, PASS, CheckResult, GateContext

ID, NAME = "E5", "upstream not stale"


def sha_matches(recorded: str | None, current: str | None) -> bool:
    if not recorded or not current:
        return False
    recorded = str(recorded).strip()
    return len(recorded) >= 7 and current.startswith(recorded)


def stale_entries(ctx: GateContext, name: str) -> list[str]:
    """Problems with the upstream links of one input artifact."""
    try:
        data = ctx.front(name)
    except fm.FrontMatterError as exc:
        return [f"{name} {exc}"]
    if data is None:
        return []
    upstream = data.get("upstream") or {}
    producer = hc.producer_of(ctx.cfg, name)
    needed = [i.name for i in hc.role_inputs(ctx.cfg, producer)
              if i.kind == "file"] if producer else []
    problems = []
    home = "project:" if name.startswith("project:") else ""   # a project file names its upstream in its own folder
    needed = [n if n.startswith("project:") else home + n for n in needed]
    upstream = {(k if k.startswith("project:") else home + k): v for k, v in upstream.items()}
    for up in sorted(set(needed) | set(upstream)):
        current = gitutil.blob_sha(ctx.repo, ctx.ref, ctx.path(up))
        recorded = upstream.get(up)
        if recorded is None:
            problems.append(f"{name} has no upstream SHA for {up}")
        elif current is None:
            problems.append(f"{name} points to {up}, which does not exist")
        elif not sha_matches(recorded, current):
            problems.append(f"{name} was built from an older {up} ({str(recorded)[:7]} != {current[:7]})")
    return problems


def run(ctx: GateContext) -> CheckResult:
    inputs = ctx.file_inputs()
    if not inputs:
        return CheckResult(ID, NAME, PASS, f"n/a for {ctx.role}", applicable=False)
    problems = [p for inp in inputs for p in stale_entries(ctx, inp.name)]
    if problems:
        stuck = False
        for inp in inputs:
            sha = gitutil.last_commit(ctx.repo, ctx.ref, ctx.path(inp.name))
            ts = gitutil.commit_time(ctx.repo, sha) if sha else None
            if ts and ctx.now.timestamp() - ts > ctx.stuck_seconds():
                stuck = True
        return CheckResult(ID, NAME, FAIL, "; ".join(problems), stuck=stuck)
    return CheckResult(ID, NAME, PASS)
