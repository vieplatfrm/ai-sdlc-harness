#!/usr/bin/env python3
"""Harness runner: one role step for one PBI, the same way locally and in CI.

    harness run     --role po --pbi 1                 # gate → prepare → agent → finish
    harness run     --role dev --pbi 1 --task T-01 --code-dir ../app
    harness gate    --role po --pbi 1                 # each stage alone; prints the run id
    harness prepare --run-id <id>
    harness agent   --run-id <id> [--interactive]
    harness finish  --run-id <id> [--no-pr]
    harness status  --pbi 1                           # where the PBI is, and what can run next
    harness next    --pbi 1

Without --run-id, a stage continues the latest unfinished run of that role and PBI.
Without `pip install -e`, call it as `python <harness>/harness/runner.py ...`.

One run = one audit folder (local: ~/.harness/audit/<run_id>, CI: $HARNESS_AUDIT_DIR).
The hooks write into the same folder. runner.json in that folder holds the run context.

Exit codes: 0 done / ready, 1 not ready / needs a human, 2 usage or setup error.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness import config as hc  # noqa: E402
from harness import frontmatter as fm  # noqa: E402
from harness import gitutil  # noqa: E402
from harness import markdown as md  # noqa: E402
from harness import runner_stages as rs  # noqa: E402
from harness.audit import log as alog  # noqa: E402
from harness.gates import ops  # noqa: E402

HARNESS_HOME = Path(__file__).resolve().parents[1]
CONTEXT = "runner.json"
EXIT_OK, EXIT_STOP, EXIT_USAGE = 0, 1, 2


def in_ci() -> bool:
    return bool(os.environ.get("GITHUB_ACTIONS"))


@dataclass
class RunContext:
    role: str
    pbi: str
    task: str | None
    pr_number: str | None
    specs_dir: str
    code_dir: str | None
    run_id: str
    audit_dir: str
    model: str
    offline: bool = False
    stages: dict = field(default_factory=dict)

    def save(self) -> None:
        Path(self.audit_dir).mkdir(parents=True, exist_ok=True)
        (Path(self.audit_dir) / CONTEXT).write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")

    @classmethod
    def load(cls, audit_dir: Path) -> "RunContext":
        return cls(**json.loads((Path(audit_dir) / CONTEXT).read_text(encoding="utf-8")))

    def cfg(self) -> dict:
        return hc.load_config(self.specs_dir)

    def step(self, cfg: dict | None = None) -> rs.Step:
        return rs.Step(cfg=cfg or self.cfg(), role=self.role, pbi=self.pbi, task=self.task,
                       pr_number=self.pr_number, specs_dir=Path(self.specs_dir),
                       code_dir=Path(self.code_dir) if self.code_dir else None,
                       audit_dir=Path(self.audit_dir))

    def mark(self, stage: str, **result) -> None:
        self.stages[stage] = {"at": alog.now(), **result}
        self.save()


class UsageError(Exception):
    pass


def say(msg: str = "") -> None:
    print(msg, flush=True)


# ---------------------------------------------------------------- run context

def local_root(cfg: dict) -> Path:
    path = (((cfg.get("audit") or {}).get("local") or {}).get("path")) or "~/.harness/audit/"
    return Path(path).expanduser()


def find_code_dir(cfg: dict, specs_dir: Path, given: str | None) -> Path | None:
    for cand in (given, os.environ.get("HARNESS_CODE_DIR")):
        if cand:
            p = Path(cand).expanduser().resolve()
            if not (p / ".git").exists():
                raise UsageError(f"code repo not found at {p}")
            return p
    name = ((cfg.get("repos") or {}).get("code") or "").split("/")[-1]
    sibling = specs_dir.parent / name if name else None
    return sibling.resolve() if sibling and (sibling / ".git").exists() else None


def _specs_dir(args) -> Path:
    return Path(os.environ.get("HARNESS_SPECS_DIR") or args.repo).resolve()


def new_context(args) -> RunContext:
    specs_dir = _specs_dir(args)
    if not (specs_dir / ".git").exists():
        raise UsageError(f"{specs_dir} is not a git repo. Run from the specs repo, or give --repo.")
    cfg = hc.load_config(specs_dir)
    errors = hc.check_config(cfg)
    if errors:
        raise UsageError("config check failed:\n  " + "\n  ".join(errors))
    role = args.role
    rcfg = hc.role_cfg(cfg, role)  # unknown role: ConfigError
    if rcfg.get("per") == "task" and not args.task:
        raise UsageError(f"the {role} role runs per task: give --task (for example --task T-01)")
    code_dir = find_code_dir(cfg, specs_dir, getattr(args, "code_dir", None))
    if role == "dev" and not code_dir and not in_ci():  # CI checks out the code repo in the run job
        raise UsageError("the dev role needs the code repo: give --code-dir")
    if role in rs.NEEDS_CODE and not code_dir and not in_ci():
        print(f"note: no code repo found for {role}; the agent reads the specs only (use --code-dir)",
              file=sys.stderr)

    run_id = args.run_id or os.environ.get("HARNESS_RUN_ID") or os.environ.get("RUN_ID")
    if not run_id:
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        run_id = f"{stamp}-{role}-pbi{args.pbi}" + (f"-{args.task}" if args.task else "")
    audit_dir = Path(os.environ["HARNESS_AUDIT_DIR"]) if os.environ.get("HARNESS_AUDIT_DIR") \
        else local_root(cfg) / run_id
    ctx = RunContext(role=role, pbi=str(args.pbi), task=args.task or None,
                     pr_number=getattr(args, "pr_number", None) or None,
                     specs_dir=str(specs_dir), code_dir=str(code_dir) if code_dir else None,
                     run_id=run_id, audit_dir=str(audit_dir.resolve()), model=rs.model_for(cfg, role),
                     offline=bool(getattr(args, "offline", False)))
    alog.init_run(audit_dir, run_id=run_id, role=role, pbi_id=ctx.pbi, task=ctx.task,
                  source="ci" if in_ci() else "local", harness_version=cfg.get("harness_version"),
                  template_version=cfg.get("template_version"), model=ctx.model,
                  repo=(cfg.get("repos") or {}).get("code" if role == "dev" else "specs"),
                  repos=cfg.get("repos"))
    ctx.save()
    return ctx


def load_context(args) -> RunContext:
    """$HARNESS_AUDIT_DIR (CI), --run-id, else the latest unfinished run of --role/--pbi."""
    env_dir = os.environ.get("HARNESS_AUDIT_DIR")
    if env_dir and (Path(env_dir) / CONTEXT).is_file():
        # CI: the context was made in the gate job. This job's checkouts win.
        ctx = RunContext.load(Path(env_dir))
        ctx.audit_dir = str(Path(env_dir).resolve())
        if os.environ.get("HARNESS_SPECS_DIR"):
            ctx.specs_dir = str(Path(os.environ["HARNESS_SPECS_DIR"]).resolve())
        if os.environ.get("HARNESS_CODE_DIR"):
            ctx.code_dir = str(Path(os.environ["HARNESS_CODE_DIR"]).resolve())
        ctx.save()
        return ctx
    root = local_root(hc.load_config(_specs_dir(args)))
    if args.run_id:
        d = root / args.run_id
        if not (d / CONTEXT).is_file():
            raise UsageError(f"no run {args.run_id} in {root}")
        return RunContext.load(d)
    if not (args.role and args.pbi):
        raise UsageError("give --run-id, or --role and --pbi")
    found = []
    for p in root.glob(f"*/{CONTEXT}"):
        try:
            c = RunContext.load(p.parent)
        except (OSError, ValueError, TypeError):
            continue
        if c.role == args.role and c.pbi == str(args.pbi) and c.task == (args.task or None) \
                and "finish" not in c.stages:
            found.append(c)
    if not found:
        raise UsageError(f"no unfinished run for {args.role} PBI {args.pbi}. Start one with `harness gate`.")
    return sorted(found, key=lambda c: c.run_id)[-1]


# ---------------------------------------------------------------- stages

def specs_ref(cfg: dict, specs_dir: Path, offline: bool) -> str:
    """The merged state of the specs repo. Locally, fetch first: the clone can be behind."""
    branch = (cfg.get("repos") or {}).get("specs_default_branch", "main")
    if not offline and not in_ci():
        try:
            rs.run_git(specs_dir, "fetch", "-q", "origin", branch, auth=True)
        except RuntimeError as exc:
            print(f"warning: cannot fetch origin/{branch}: {exc}", file=sys.stderr)
    return gitutil.merged_ref(specs_dir, branch)


def _github(offline: bool):
    if offline:
        return None
    from harness.gates.github_client import GitHub
    return GitHub.from_env()


def stage_gate(ctx: RunContext, as_json: bool = False) -> bool:
    cfg = ctx.cfg()
    ref = specs_ref(cfg, Path(ctx.specs_dir), ctx.offline)
    report = ops.entry_gate(cfg, ctx.role, ctx.pbi, Path(ctx.specs_dir), ref, task=ctx.task,
                            code_repo=ctx.code_dir, offline=ctx.offline, github=_github(ctx.offline))
    ops.audit_gate(Path(ctx.audit_dir), report)
    say(json.dumps(report, indent=2) if as_json else ops.format_gate(report))
    if not report["ready"] and not ctx.offline:
        state = rs.waiting(cfg, report)
        if not as_json:
            say(f"\nThe step is waiting (PBI status: {state}). No agent run, no cost.")
    rs.gh_output("ready", str(report["ready"]).lower())
    ctx.mark("gate", ready=report["ready"], result=report["result"])
    return report["ready"]


def stage_prepare(ctx: RunContext) -> str:
    step = ctx.step()
    branch = rs.prepare(step, require_clean=not in_ci())
    ctx.mark("prepare", branch=branch)
    say(f"prepare: on branch {branch} in {step.work_dir}")
    return branch


def agent_env(ctx: RunContext, cfg: dict) -> dict:
    """The agent's environment: run context in, GitHub tokens out (P4)."""
    drop = ("GITHUB_TOKEN", "GH_TOKEN", "GITHUB_OUTPUT")
    env = {k: v for k, v in os.environ.items() if k not in drop}
    base = (cfg.get("repos") or {}).get("code_default_branch", "develop")
    env.update({
        "HARNESS_HOME": str(HARNESS_HOME), "HARNESS_ROLE": ctx.role, "HARNESS_PBI": ctx.pbi,
        "HARNESS_TASK": ctx.task or "", "HARNESS_RUN_ID": ctx.run_id, "HARNESS_AUDIT_DIR": ctx.audit_dir,
        "HARNESS_SPECS_DIR": ctx.specs_dir, "HARNESS_BASE": f"origin/{base}",
    })
    if ctx.code_dir:
        env["HARNESS_CODE_DIR"] = ctx.code_dir
    return env


def claude_bin() -> str:
    exe = os.environ.get("HARNESS_CLAUDE") or shutil.which("claude")
    if not exe:
        raise UsageError("the `claude` CLI is not on PATH. Install Claude Code first.")
    return exe


def _short(value, n: int = 100) -> str:
    s = " ".join(str(value).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _tool_target(inp: dict) -> str:
    for key in ("file_path", "path", "pattern", "command", "skill", "url", "description"):
        if inp.get(key):
            return _short(inp[key], 90)
    return ""


def live_line(rec: dict) -> str | None:
    """One short line per interesting stream-json record, or None."""
    kind = rec.get("type")
    content = (rec.get("message") or {}).get("content") or []
    if kind == "assistant":
        out = [f"  → {c.get('name')} {_tool_target(c.get('input') or {})}".rstrip()
               for c in content if isinstance(c, dict) and c.get("type") == "tool_use"]
        return "\n".join(out) or None
    if kind == "user":
        out = []
        for c in content:
            if isinstance(c, dict) and c.get("type") == "tool_result" and c.get("is_error"):
                text = c.get("content")
                if isinstance(text, list):
                    text = " ".join(x.get("text", "") for x in text if isinstance(x, dict))
                out.append(f"  ✗ {_short(text, 160)}")
        return "\n".join(out) or None
    if kind == "system" and rec.get("subtype") not in (None, "init"):
        return f"  · {rec.get('subtype')}: {_short(rec.get('message') or rec.get('content') or '', 140)}"
    if kind == "result":
        cost = rec.get("total_cost_usd")
        return (f"  = agent finished: {rec.get('subtype')}, {rec.get('num_turns')} turns"
                + (f", ${cost:.2f}" if isinstance(cost, (int, float)) else ""))
    return None


def stage_agent(ctx: RunContext, interactive: bool = False) -> int:
    cfg = ctx.cfg()
    work = ctx.step(cfg).work_dir
    text = rs.prompt(ctx.role, ctx.pbi, ctx.task, work)
    base = [claude_bin(), "--plugin-dir", str(HARNESS_HOME), "--agent", f"sdlc-harness:{ctx.role}",
            "--model", ctx.model]
    env = agent_env(ctx, cfg)
    alog.append(Path(ctx.audit_dir), {"event": "agent_started", "role": ctx.role, "pbi_id": ctx.pbi,
                                      "step": "agent", "result": "interactive" if interactive else "headless"})
    say(f"agent: sdlc-harness:{ctx.role} ({ctx.model}) in {work}")
    say(f"prompt: {text}")
    if interactive:
        say("Interactive session: the prompt is sent for you. Exit Claude (/exit) when the agent is done.\n")
        code = subprocess.run(base + ["--permission-mode", "acceptEdits", text], cwd=work, env=env).returncode
    else:
        say("Headless run. The hooks guard paths, gh, push and secrets. Live log:\n")
        out_path = Path(ctx.audit_dir) / "claude-output.jsonl"
        cmd = base + ["-p", text, "--permission-mode", "bypassPermissions",
                      "--output-format", "stream-json", "--verbose"]
        with open(out_path, "w", encoding="utf-8") as out, \
                subprocess.Popen(cmd, cwd=work, env=env, stdout=subprocess.PIPE, text=True) as proc:
            for line in proc.stdout:  # type: ignore[union-attr]
                out.write(line)
                out.flush()
                try:
                    shown = live_line(json.loads(line))
                except ValueError:
                    shown = None
                if shown:
                    say(shown)
            code = proc.wait()
    state_file = Path(ctx.audit_dir) / "state.json"
    state = json.loads(state_file.read_text()) if state_file.is_file() else {}
    ctx.mark("agent", exit_code=code, interactive=interactive, tries=state.get("tries", 0),
             outcome=state.get("outcome"))
    say(f"\nagent: exit {code}" + (f", validator tries {state['tries']}" if state.get("tries") else "")
        + (f", outcome {state['outcome']}" if state.get("outcome") else ""))
    return code


def stage_finish(ctx: RunContext, open_pr: bool = True) -> dict:
    result = rs.finish(ctx.step(), open_pr=open_pr)
    ctx.mark("finish", **{k: v for k, v in result.items() if k != "cost"})
    if result["outcome"] == "needs_human":
        say(f"finish: needs a human.\n{result['reason']}")
    elif result["outcome"] == "committed":
        say(f"finish: committed on {result['branch']} (no push, no PR: --no-pr)")
    else:
        say(f"finish: PR {result['pr_url']}")
    return result


def summary(ctx: RunContext) -> None:
    ok, n, msg, _ = alog.verify(Path(ctx.audit_dir))
    say("\n── summary " + "─" * 40)
    for name in ("gate", "prepare", "agent", "finish"):
        if name in ctx.stages:
            info = {k: v for k, v in ctx.stages[name].items() if k != "at"}
            say(f"{name:<8} {json.dumps(info)}")
    say(f"audit    {ctx.audit_dir} ({n} events, hash chain {'valid' if ok else 'INVALID: ' + msg})")
    fin = ctx.stages.get("finish") or {}
    if fin.get("outcome") == "pr_opened":
        say(f"next     review and merge the PR, then run: harness next --pbi {ctx.pbi}")
    elif fin.get("outcome") == "committed":
        say(f"next     push and open the PR yourself, or run: harness finish --run-id {ctx.run_id}")


# ---------------------------------------------------------------- status / next

def _pr_state(gh, repo: str | None, branch: str) -> str:
    if gh is None or not repo:
        return "?"
    owner = repo.split("/")[0]
    try:
        prs = gh.get(f"/repos/{repo}/pulls", state="all", head=f"{owner}:{branch}") or []
    except Exception:  # status is a view: never fail on it
        return "?"
    if not prs:
        return "-"
    pr = prs[0]
    return f"#{pr.get('number')} " + ("merged" if pr.get("merged_at") else pr.get("state", "?"))


READY = ("READY", "PASS (partial)")


def pbi_status(args) -> list[dict]:
    specs_dir = _specs_dir(args)
    cfg = hc.load_config(specs_dir)
    ref = specs_ref(cfg, specs_dir, args.offline)
    gh = _github(args.offline)
    repos = cfg.get("repos") or {}
    code_dir = find_code_dir(cfg, specs_dir, getattr(args, "code_dir", None))
    rows = []
    for role in hc.roles(cfg):
        tasks: list[str | None] = [None]
        if hc.role_cfg(cfg, role).get("per") == "task":
            plan = gitutil.show(specs_dir, ref, hc.spec_path(args.pbi, "plan.md")) or ""
            tasks = sorted(md.defined_ids(fm.body(plan), "T"))
            if not tasks:
                rows.append({"role": role, "task": None, "artifact": "-", "status": "-", "pr": "-",
                             "gate": "waits for plan.md"})
                continue
        for task in tasks:
            step = rs.Step(cfg=cfg, role=role, pbi=str(args.pbi), task=task, pr_number=None,
                           specs_dir=specs_dir, code_dir=code_dir, audit_dir=None)
            branch, _ = step.branches()
            artifact, status = "-", "-"
            out = next((o for o in hc.role_outputs(cfg, role) if o.path and o.template and o.repo == "specs"), None)
            if out:
                path = hc.expand(out.path, args.pbi, task)
                text = gitutil.show(specs_dir, ref, path)
                if text is not None:
                    artifact = path
                    try:
                        status = fm.parse(text).get("status") or "?"
                    except Exception:
                        status = "bad front matter"
            pr = _pr_state(gh, repos.get("code") if role == "dev" else repos.get("specs"), branch)
            if artifact != "-" and status != "stale":
                gate = "done"
            elif pr.endswith(("open", "merged")) and artifact == "-":
                gate = "in review" if pr.endswith("open") else "done"
            else:
                report = ops.entry_gate(cfg, role, args.pbi, specs_dir, ref, task=task, code_repo=code_dir,
                                        offline=args.offline, github=gh)
                failed = [c for c in report["checks"] if c["status"] == "FAIL"]
                gate = report["result"] if not failed else \
                    ("NOT READY: " + "; ".join(f"{c['id']} {c['detail']}" for c in failed))[:120]
            rows.append({"role": role, "task": task, "artifact": artifact, "status": status, "pr": pr,
                         "gate": gate})
    return rows


def _run_cmd(pbi, row) -> str:
    return f"harness run --role {row['role']} --pbi {pbi}" + (f" --task {row['task']}" if row["task"] else "")


def cmd_status(args) -> int:
    rows = pbi_status(args)
    say(f"PBI {args.pbi}")
    say(f"{'role':<12}{'artifact':<34}{'status':<10}{'PR':<14}gate")
    for r in rows:
        name = r["role"] + (f" {r['task']}" if r["task"] else "")
        say(f"{name:<12}{r['artifact']:<34}{r['status']:<10}{r['pr']:<14}{r['gate']}")
    ready = [r for r in rows if r["gate"] in READY]
    if ready:
        say("\nnext: " + "\n      ".join(_run_cmd(args.pbi, r) for r in ready))
    return EXIT_OK


def cmd_next(args) -> int:
    ready = [r for r in pbi_status(args) if r["gate"] in READY]
    if not ready:
        say(f"Nothing is ready to run. See `harness status --pbi {args.pbi}`.")
        return EXIT_STOP
    for r in ready:
        say(_run_cmd(args.pbi, r))
    return EXIT_OK


# ---------------------------------------------------------------- commands

def cmd_run(args) -> int:
    ctx = new_context(args)
    say(f"run {ctx.run_id}: role={ctx.role} pbi={ctx.pbi}" + (f" task={ctx.task}" if ctx.task else "") + "\n")
    try:
        if not stage_gate(ctx):
            return EXIT_STOP
        say("")
        stage_prepare(ctx)
        say("")
        stage_agent(ctx, interactive=args.interactive)
        say("")
        result = stage_finish(ctx, open_pr=not args.no_pr)
        return EXIT_STOP if result["outcome"] == "needs_human" else EXIT_OK
    finally:
        summary(ctx)


def cmd_gate(args) -> int:
    ctx = new_context(args)
    if not args.json:
        say(f"run {ctx.run_id}\n")
    ready = stage_gate(ctx, as_json=args.json)
    if ready and not args.json:
        say(f"\nnext: harness prepare --run-id {ctx.run_id}")
    return EXIT_OK if ready else EXIT_STOP


def _require(ctx: RunContext, *stages: str) -> None:
    for s in stages:
        if s not in ctx.stages:
            raise UsageError(f"run {ctx.run_id}: run the '{s}' stage first")
    if not ctx.stages["gate"].get("ready"):
        raise UsageError(f"run {ctx.run_id}: the entry gate is not ready")


def cmd_prepare(args) -> int:
    ctx = load_context(args)
    _require(ctx, "gate")
    stage_prepare(ctx)
    say(f"next: harness agent --run-id {ctx.run_id}")
    return EXIT_OK


def cmd_agent(args) -> int:
    ctx = load_context(args)
    _require(ctx, "gate", "prepare")
    code = stage_agent(ctx, interactive=args.interactive)
    say(f"next: harness finish --run-id {ctx.run_id}")
    return EXIT_OK if code == 0 else EXIT_STOP


def cmd_finish(args) -> int:
    ctx = load_context(args)
    _require(ctx, "gate", "prepare")
    result = stage_finish(ctx, open_pr=not args.no_pr)
    summary(ctx)
    return EXIT_STOP if result["outcome"] == "needs_human" else EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="harness", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    def step_args(sp, new: bool):
        sp.add_argument("--repo", default=".", help="specs repo folder (default: .)")
        sp.add_argument("--role", required=new)
        sp.add_argument("--pbi", required=new)
        sp.add_argument("--task")
        sp.add_argument("--run-id")
        if new:
            sp.add_argument("--pr-number", help="rework run after 'changes requested' on this PR")
            sp.add_argument("--code-dir", help="code repo folder (default: ../<code repo name>)")
            sp.add_argument("--offline", action="store_true",
                            help="no GitHub: E3/E7/E8 SKIPPED, no labels or status")
        return sp

    sp = step_args(sub.add_parser("run", help="gate → prepare → agent → finish"), new=True)
    sp.add_argument("--interactive", action="store_true", help="open a Claude session instead of headless")
    sp.add_argument("--no-pr", action="store_true", help="stop after the local commit")
    sp.set_defaults(fn=cmd_run)

    sp = step_args(sub.add_parser("gate", help="entry gate E1-E8 (starts a run)"), new=True)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_gate)

    sp = step_args(sub.add_parser("prepare", help="branch, PBI, review comments, status"), new=False)
    sp.set_defaults(fn=cmd_prepare)

    sp = step_args(sub.add_parser("agent", help="run the role agent"), new=False)
    sp.add_argument("--interactive", action="store_true")
    sp.set_defaults(fn=cmd_agent)

    sp = step_args(sub.add_parser("finish", help="stamp, exit gate, commit, push, PR, status"), new=False)
    sp.add_argument("--no-pr", action="store_true")
    sp.set_defaults(fn=cmd_finish)

    for name, fn, text in (("status", cmd_status, "where the PBI is"), ("next", cmd_next, "what can run now")):
        sp = sub.add_parser(name, help=text)
        sp.add_argument("--repo", default=".")
        sp.add_argument("--pbi", required=True)
        sp.add_argument("--code-dir")
        sp.add_argument("--offline", action="store_true")
        sp.set_defaults(fn=fn)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except (UsageError, hc.ConfigError, rs.StageError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
