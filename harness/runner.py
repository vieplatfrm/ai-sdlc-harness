#!/usr/bin/env python3
"""Harness runner: one role step for one PBI, the same way locally and in CI.

    harness run     --role po --pbi 1                 # gate → prepare → agent → finish
    harness run     --role dev --pbi 1 --task T-01 --code-dir ../app
    harness gate    --role po --pbi 1                 # each stage alone; prints the run id
    harness prepare --run-id <id>
    harness agent   --run-id <id> [--interactive]
    harness finish  --run-id <id> [--no-pr]
    harness respond --pr 7 [--code]                   # the role agent answers the reviewers of its PR
    harness status  --pbi 1                           # where the PBI is, and what can run next
    harness next    --pbi 1
    harness clean   [--run-id <id>] [--all]           # remove kept worktrees

Without --run-id, a stage continues the latest unfinished run of that role and PBI.
Without `pip install -e`, call it as `python <harness>/harness/runner.py ...`.

Git (instructions.workspace in harness.yaml):
  worktree (default)  never switches your clone. The run works in worktrees under
                      ~/.harness/work/<run_id>/ (specs, and code for dev/sa/qe2), made from
                      origin, removed after the PR. The work branch stays in your clone.
  in-place            switches your clone to the work branch (stops on local changes) and
                      switches it back after the run.
  CI always works in its fresh checkout.

PR discussion: every human review or PR comment on a harness PR starts a review run (CI routes
it; locally use `respond`). The agent changes its outputs where a reviewer is right and writes
one reply per open item; the runner posts the replies. With nothing to answer, no agent runs.

One run = one audit folder (local: ~/.harness/audit/<run_id>, CI: $HARNESS_AUDIT_DIR).
The hooks write into the same folder. runner.json in that folder holds the run context.

Exit codes: 0 done / ready, 1 not ready / needs a human, 2 usage or setup error.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shlex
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
from harness import orchestrate  # noqa: E402
from harness import progress  # noqa: E402
from harness import providers as hp  # noqa: E402
from harness.providers.claude import ISOLATION_ARGS  # noqa: E402,F401  (kept for compatibility)
from harness import review  # noqa: E402
from harness import runner_stages as rs  # noqa: E402
from harness import worktree as wt  # noqa: E402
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
    specs_clone: str | None = None     # the person's clones: config, fetch, gate, worktree admin
    code_clone: str | None = None
    work_dir: str | None = None        # worktree: ~/.harness/work/<run_id> (specs_dir, code_dir are in it)
    return_branch: str | None = None   # in-place: the branch to switch the clone back to
    workflow: str | None = None        # the workflow of this PBI, chosen when the run starts (G74)
    rework: bool = False               # the rework round of the workflow's `rework:` step (G77)
    provider: str = hp.DEFAULT_PROVIDER  # the agent CLI of this run: claude | codex | opencode | custom

    def save(self) -> None:
        Path(self.audit_dir).mkdir(parents=True, exist_ok=True)
        (Path(self.audit_dir) / CONTEXT).write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")

    @classmethod
    def load(cls, audit_dir: Path) -> "RunContext":
        return cls(**json.loads((Path(audit_dir) / CONTEXT).read_text(encoding="utf-8")))

    def cfg(self) -> dict:
        # The code repo's own config (G34) comes from the run's code tree: it is on the base branch the run
        # builds on, and the person's clone may be on another branch (G82). Before prepare, the clone.
        code = self.code_dir if self.code_dir and (Path(self.code_dir) / hc.OVERRIDES_FILE).is_file() \
            else self.code_clone or self.code_dir
        cfg = hc.load_config(self.specs_clone or self.specs_dir, code_dir=code)
        cfg = hc.for_pbi(cfg, self.pbi, repo=self.specs_clone or self.specs_dir, workflow=self.workflow)
        cfg["offline"] = bool(self.offline)   # G95: the stages read the flag from the cfg of the run
        return cfg

    def step(self, cfg: dict | None = None) -> rs.Step:
        return rs.Step(cfg=cfg or self.cfg(), role=self.role, pbi=self.pbi, task=self.task,
                       pr_number=self.pr_number, specs_dir=Path(self.specs_dir),
                       code_dir=Path(self.code_dir) if self.code_dir else None,
                       audit_dir=Path(self.audit_dir), rework=self.rework)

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


def work_root(cfg: dict) -> Path:
    path = ((cfg.get("instructions") or {}).get("workspace_dir")) or "~/.harness/work/"
    return Path(path).expanduser()


def workspace(cfg: dict) -> str:
    """instructions.workspace for a local run. CI always works in its fresh checkout."""
    if in_ci():
        return "ci"
    return (cfg.get("instructions") or {}).get("workspace", hc.WORKSPACE_OPTIONS[0])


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


_ISSUE_LABELS: dict[str, list[str] | None] = {}


def pbi_cfg(cfg: dict, pbi, specs_dir, offline: bool = False) -> dict:
    """G74: the cfg of one PBI. Its workflow is picked by a label of its issue (a workflow says `label:`), else by
    the `Workflow:` line of its progress file, else the default. Offline, or when GitHub does not answer, the issue
    is not read."""
    pbi = str(pbi)
    labels = None
    wanted = any((w or {}).get("label") for w in (cfg.get("workflows") or {}).values() if isinstance(w, dict))
    if wanted and not offline and pbi != hc.PROJECT:
        if pbi not in _ISSUE_LABELS:
            try:
                _ISSUE_LABELS[pbi] = list(rs.adapter(cfg).get_item(pbi).get("labels") or [])
            except Exception:  # noqa: BLE001  the labels only choose a workflow: a failure falls back to the default
                _ISSUE_LABELS[pbi] = None
        labels = _ISSUE_LABELS[pbi]
    return hc.for_pbi(cfg, pbi, repo=specs_dir, labels=labels)


def new_context(args) -> RunContext:
    specs_dir = _specs_dir(args)
    if not (specs_dir / ".git").exists():
        raise UsageError(f"{specs_dir} is not a git repo. Run from the specs repo, or give --repo.")
    cfg = hc.load_config(specs_dir)
    errors = hc.check_config(cfg)
    if errors:
        raise UsageError("config check failed:\n  " + "\n  ".join(errors))
    cfg = pbi_cfg(cfg, args.pbi, specs_dir, bool(getattr(args, "offline", False)))
    role = args.role
    rcfg = hc.role_cfg(cfg, role)  # unknown role: ConfigError
    if rcfg.get("per") == "task" and not args.task:
        raise UsageError(f"the {role} role runs per task: give --task (for example --task T-01)")
    provider = hp.provider_name(cfg, getattr(args, "provider", None))
    try:
        hp.get_provider(cfg, provider)
    except hp.ProviderError as exc:
        raise UsageError(str(exc)) from exc
    rework = bool(getattr(args, "rework", False))
    if rework:
        rw = hc.workflow(cfg).get("rework")
        if not rw or rw["step"] != role:
            raise UsageError(f"--rework: the workflow '{hc.workflow_name(cfg)}' runs a rework round in its "
                             f"`rework:` step ({(rw or {}).get('step') or 'none declared'}), not in '{role}'")
    code_dir = find_code_dir(cfg, specs_dir, getattr(args, "code_dir", None))
    if hc.is_code_role(cfg, role) and not code_dir and not in_ci():  # CI checks out the code repo in the run job
        raise UsageError(f"the {role} role needs the code repo: give --code-dir")
    if hc.needs_code(cfg, role) and not code_dir and not in_ci():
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
                     run_id=run_id, audit_dir=str(audit_dir.resolve()),
                     model=rs.model_for(cfg, role, provider),
                     offline=bool(getattr(args, "offline", False)),
                     specs_clone=str(specs_dir), code_clone=str(code_dir) if code_dir else None,
                     workflow=hc.workflow_name(cfg), rework=rework, provider=provider)
    alog.init_run(audit_dir, run_id=run_id, role=role, pbi_id=ctx.pbi, task=ctx.task,
                  source="ci" if in_ci() else "local", harness_version=cfg.get("harness_version"),
                  template_version=cfg.get("template_version"), model=ctx.model, provider=provider,
                  repo=(cfg.get("repos") or {}).get("code" if hc.is_code_role(cfg, role) else "specs"),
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
            ctx.specs_dir = ctx.specs_clone = str(Path(os.environ["HARNESS_SPECS_DIR"]).resolve())
        if os.environ.get("HARNESS_CODE_DIR"):
            ctx.code_dir = ctx.code_clone = str(Path(os.environ["HARNESS_CODE_DIR"]).resolve())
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
    clone = Path(ctx.specs_clone or ctx.specs_dir)
    ref = specs_ref(cfg, clone, ctx.offline)
    report = ops.entry_gate(cfg, ctx.role, ctx.pbi, clone, ref, task=ctx.task,
                            code_repo=ctx.code_clone or ctx.code_dir, offline=ctx.offline,
                            github=_github(ctx.offline))
    ops.audit_gate(Path(ctx.audit_dir), report)
    say(json.dumps(report, indent=2) if as_json else ops.format_gate(report))
    if not report["ready"] and not ctx.offline:
        state = rs.waiting(cfg, report)
        if not as_json:
            say(f"\nThe step is waiting (PBI status: {state}). No agent run, no cost.")
    rs.gh_output("ready", str(report["ready"]).lower())
    ctx.mark("gate", ready=report["ready"], result=report["result"])
    return report["ready"]


def _fetch(clone: Path, ref: str, required: bool = False) -> None:
    try:
        rs.run_git(clone, "fetch", "-q", "origin", ref, auth=True)
    except RuntimeError as exc:
        if required:
            raise rs.StageError(f"cannot fetch origin/{ref} in {clone}: {exc}") from exc
        print(f"warning: cannot fetch origin/{ref} in {clone}: {exc}", file=sys.stderr)


def make_worktrees(ctx: RunContext, cfg: dict) -> list[str]:
    """Local run: worktrees under ~/.harness/work/<run_id>, made from origin. The person's
    clones keep their branch and their uncommitted changes. Returns notes to print."""
    repos = cfg.get("repos") or {}
    specs_default = repos.get("specs_default_branch", "main")
    code_default = repos.get("code_default_branch", "develop")
    branch, _ = ctx.step(cfg).branches()
    owned, root = work_root(cfg), work_root(cfg) / ctx.run_id
    specs_clone = Path(ctx.specs_clone or ctx.specs_dir)
    code_clone = Path(ctx.code_clone) if ctx.code_clone else None
    notes: list[str] = []

    _fetch(specs_clone, specs_default)
    if code_clone:
        _fetch(code_clone, code_default)
    code_role = hc.is_code_role(cfg, ctx.role)
    work_clone = code_clone if code_role else specs_clone
    if ctx.pr_number:  # rework: continue the PR branch
        _fetch(work_clone, branch, required=True)

    if code_role:  # the agent reads merged specs; it writes code
        specs, _ = wt.create(specs_clone, root / "specs", gitutil.merged_ref(specs_clone, specs_default))
    else:
        start = f"origin/{branch}" if ctx.pr_number else gitutil.merged_ref(specs_clone, specs_default)
        specs, note = wt.create(specs_clone, root / "specs", start, branch, owned_root=owned)
        notes += [note] if note else []
    code = None
    if code_clone and hc.needs_code(cfg, ctx.role):
        if code_role:
            start = f"origin/{branch}" if ctx.pr_number else gitutil.merged_ref(code_clone, code_default)
            code, note = wt.create(code_clone, root / "code", start, branch, owned_root=owned)
            notes += [note] if note else []
        else:  # sa, qe2 read the code only
            code, _ = wt.create(code_clone, root / "code", gitutil.merged_ref(code_clone, code_default))
    ctx.work_dir, ctx.specs_dir = str(root), str(specs)
    ctx.code_dir = str(code) if code else None
    ctx.save()
    return notes


def remove_worktrees(ctx: RunContext) -> None:
    if not ctx.work_dir:
        return
    root = Path(ctx.work_dir)
    for clone, name in ((ctx.specs_clone, "specs"), (ctx.code_clone, "code")):
        if clone and (root / name).exists():
            wt.remove(Path(clone), root / name)
    shutil.rmtree(root, ignore_errors=True)


def _work_clone(ctx: RunContext) -> Path:
    return Path(ctx.code_clone or ctx.code_dir) if hc.is_code_role(ctx.cfg(), ctx.role) else Path(ctx.specs_clone or ctx.specs_dir)


def switch_in_place(ctx: RunContext, cfg: dict) -> None:
    """in-place: record the clone's branch, then let prepare switch it. Stops on local changes."""
    clone = _work_clone(ctx)
    dirty = [ln for ln in rs.run_git(clone, "status", "--porcelain").splitlines() if ln.strip()]
    if dirty:
        raise rs.StageError(f"workspace in-place: {clone} has uncommitted changes. Commit or stash them, "
                            "or use `instructions.workspace: worktree`:\n  " + "\n  ".join(dirty[:10]))
    current = rs.run_git(clone, "branch", "--show-current").strip() or \
        rs.run_git(clone, "rev-parse", "HEAD").strip()
    branch, base = ctx.step(cfg).branches()
    _fetch(clone, base)
    if ctx.pr_number:
        _fetch(clone, branch, required=True)
    ctx.return_branch = current
    ctx.save()


def switch_back(ctx: RunContext) -> None:
    """in-place: put the clone back on the branch it was on. Leftover changes of a failed run
    go to a named stash first, so the switch cannot fail on them or carry them over."""
    if not ctx.return_branch:
        return
    clone = _work_clone(ctx)
    try:
        if rs.run_git(clone, "status", "--porcelain").strip():
            rs.run_git(clone, "stash", "push", "-q", "-u", "-m", f"harness {ctx.run_id} leftovers")
            say(f"note: the run's uncommitted files are in `git stash list` as 'harness {ctx.run_id} leftovers'")
        rs.run_git(clone, "checkout", "-q", ctx.return_branch)
        say(f"switched {clone} back to {ctx.return_branch}")
        ctx.return_branch = None
        ctx.save()
    except RuntimeError as exc:
        say(f"warning: cannot switch back: {exc}\n         run: git -C {clone} checkout {ctx.return_branch}")


def stage_prepare(ctx: RunContext) -> str:
    cfg = ctx.cfg()
    mode = workspace(cfg)
    if mode == "worktree":
        for note in make_worktrees(ctx, cfg):
            say(f"note: {note}")
        branch = rs.prepare(ctx.step(cfg), checkout=False)
    else:  # "ci" (fresh checkout) or "in-place" (the person's clone, switched back at the end)
        if mode == "in-place":
            switch_in_place(ctx, cfg)
        branch = rs.prepare(ctx.step(cfg))
    ctx.mark("prepare", branch=branch, workspace=mode, work_dir=ctx.work_dir)
    say(f"prepare: branch {branch} in {ctx.step(cfg).work_dir} (workspace: {mode})")
    if ctx.pr_number:
        rv = review.read_review(ctx.step(cfg).work_dir) or {}
        say(f"         review of PR #{ctx.pr_number}: " + (rv.get("stop") or
            f"{len(rv.get('items') or [])} item(s) to answer: {', '.join(i['id'] for i in rv['items'])}"))
    if mode == "worktree":
        say(f"         your clone {ctx.specs_clone} is not touched")
    elif mode == "in-place":
        say(f"         your clone will switch back to {ctx.return_branch} after the run")
    return branch


def config_env(ctx: RunContext) -> dict:
    """The variables that harness.yaml and harness-overrides.yaml use, with their values.
    A worktree has no copy of the clone's gitignored .env, so the hooks get them from
    the environment. Nothing else from .env reaches the agent."""
    clone = Path(ctx.specs_clone or ctx.specs_dir)
    text = ""
    for f in (HARNESS_HOME / "harness" / "harness.yaml", clone / "harness-overrides.yaml"):
        if f.is_file():
            text += f.read_text(encoding="utf-8")
    names = {m.group(1) or m.group(3) for m in hc._VAR_RE.finditer(text)} - {None}
    values = hc.config_vars(clone)
    return {n: values[n] for n in names if n in values}


def git_identity_env() -> dict:
    """G98: the agent's commits carry the harness identity. The agent may not set one itself (the stop hook
    blocks git config), so a run with no identity could not commit."""
    return {"GIT_AUTHOR_NAME": rs.BOT_NAME, "GIT_AUTHOR_EMAIL": rs.BOT_EMAIL,
            "GIT_COMMITTER_NAME": rs.BOT_NAME, "GIT_COMMITTER_EMAIL": rs.BOT_EMAIL}


def agent_env(ctx: RunContext, cfg: dict) -> dict:
    """The agent's environment: run context in, GitHub tokens out (P4)."""
    drop = ("GITHUB_TOKEN", "GH_TOKEN", "GITHUB_OUTPUT")
    env = {k: v for k, v in os.environ.items() if k not in drop}
    env.update(config_env(ctx))
    env.update(git_identity_env())
    base = (cfg.get("repos") or {}).get("code_default_branch", "develop")
    env.update({
        "HARNESS_HOME": str(HARNESS_HOME), "HARNESS_ROLE": ctx.role, "HARNESS_PBI": ctx.pbi,
        "HARNESS_TASK": ctx.task or "", "HARNESS_RUN_ID": ctx.run_id, "HARNESS_AUDIT_DIR": ctx.audit_dir,
        "HARNESS_SPECS_DIR": ctx.specs_dir, "HARNESS_BASE": f"origin/{base}",
        "HARNESS_PROVIDER": ctx.provider,
    })
    if ctx.workflow:
        env["HARNESS_WORKFLOW"] = ctx.workflow   # the hooks and the gate of this run read the same workflow
    if ctx.code_dir:
        env["HARNESS_CODE_DIR"] = ctx.code_dir
    return env


def claude_bin() -> str:
    """Kept for callers of the Claude-only API. Providers resolve their own binary."""
    exe = os.environ.get("HARNESS_CLAUDE") or shutil.which("claude")
    if not exe:
        raise UsageError("the `claude` CLI is not on PATH. Install Claude Code first.")
    return exe


def _short(value, n: int = 100) -> str:
    s = " ".join(str(value).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _tool_target(inp: dict) -> str:
    return hp.tool_target(inp)


def live_line(rec: dict) -> str | None:
    """Claude stream-json live line (kept for compatibility; providers have their own)."""
    from harness.providers.claude import live_line as claude_line
    return claude_line(rec)


# The Claude Code isolation flags (G29). Kept for compatibility; the provider owns them now.


def usage_limit(rec: dict) -> str | None:
    """G92: Claude Code's usage-limit record (kept for compatibility)."""
    from harness.providers.claude import usage_limit as claude_limit
    return claude_limit(rec)


def _provider(ctx: RunContext, cfg: dict) -> hp.AgentProvider:
    try:
        return hp.get_provider(cfg, ctx.provider)
    except hp.ProviderError as exc:
        raise UsageError(str(exc)) from exc


def stage_agent(ctx: RunContext, interactive: bool = False) -> int:
    cfg = ctx.cfg()
    step = ctx.step(cfg)
    work = step.work_dir
    stop = rs.review_stop(work) if ctx.pr_number else None
    if stop:  # a review run with nothing to answer (or at the round limit): no agent, no cost
        ctx.mark("agent", skipped=stop)
        say(f"agent: skipped ({stop})")
        return 0
    text = rs.prompt(ctx.role, ctx.pbi, ctx.task, work, rework=ctx.rework)
    rcfg = hc.role_cfg(cfg, ctx.role)
    agent = rcfg.get("agent") or f"sdlc-harness:{ctx.role}"
    short = str(agent).split(":")[-1]
    prov = _provider(ctx, cfg)
    req = hp.AgentRequest(
        role=ctx.role, short_role=short, agent=agent, model=ctx.model, prompt=text,
        role_body=hp.role_body(agent), work_dir=work, audit_dir=Path(ctx.audit_dir),
        interactive=interactive,
        network_allow=[str(h) for h in (rcfg.get("network_allow") or [])],
    )
    try:
        inv = prov.invocation(req)
    except hp.ProviderError as exc:
        raise UsageError(str(exc)) from exc
    env = agent_env(ctx, cfg)
    env.update(inv.env)
    limited = None
    alog.append(Path(ctx.audit_dir), {"event": "agent_started", "role": ctx.role, "pbi_id": ctx.pbi,
                                      "step": "agent", "result": "interactive" if interactive else "headless",
                                      "detail": prov.name})
    say(f"agent: {agent} ({ctx.model}) via {prov.display_name} in {work}")
    say(f"prompt: {text}")
    if interactive:
        say(f"Interactive session: the prompt is sent for you. Exit {prov.display_name} when the agent is done.\n")
    else:
        say("Headless run. The hooks guard paths, gh, push and secrets. Live log:\n")
        out_path = Path(ctx.audit_dir) / inv.output_name
    try:
        if interactive:
            code = subprocess.run(inv.argv, cwd=work, env=env).returncode
        else:
            with open(out_path, "w", encoding="utf-8") as out, \
                    subprocess.Popen(inv.argv, cwd=work, env=env, stdout=subprocess.PIPE, text=True) as proc:
                for line in proc.stdout:  # type: ignore[union-attr]
                    out.write(line)
                    out.flush()
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        rec, shown = None, None
                    if isinstance(rec, dict):
                        limited = prov.usage_limit(rec) or limited
                        shown = prov.live_line(rec)
                    if shown:
                        say(shown)
                code = proc.wait()
    finally:
        prov.cleanup(req)
    if limited:
        ctx.mark("agent", exit_code=code, interactive=interactive, outcome="usage_limit",
                 provider=prov.name, output=inv.output_name)
        raise UsageError(f"the agent did not finish: {limited}. Nothing is wrong with the step. "
                         "Run the same command again after the limit resets")
    state_file = Path(ctx.audit_dir) / "state.json"
    state = json.loads(state_file.read_text()) if state_file.is_file() else {}
    ctx.mark("agent", exit_code=code, interactive=interactive, tries=state.get("tries", 0),
             outcome=state.get("outcome"), provider=prov.name, output=inv.output_name)
    say(f"\nagent: exit {code}" + (f", validator tries {state['tries']}" if state.get("tries") else "")
        + (f", outcome {state['outcome']}" if state.get("outcome") else ""))
    return code


def progress_rows(ctx: RunContext) -> list[dict] | None:
    """Rows for specs/<pbi>/progress.md, for a spec role's PR (G56). A failed lookup never fails the run."""
    if hc.is_code_role(ctx.cfg(), ctx.role):
        return None
    try:
        import argparse
        args = argparse.Namespace(pbi=ctx.pbi, repo=ctx.specs_clone or ctx.specs_dir, offline=ctx.offline,
                                  code_dir=ctx.code_clone or ctx.code_dir)
        cfg = ctx.cfg()
        rows = progress.file_rows(cfg, pbi_status(args), (ctx.role, ctx.task))
        if any(r["state"] == "unknown" for r in rows):
            return None  # GitHub failed: keep the file as it is
        return rows
    except Exception as exc:  # status is a view
        say(f"progress: not updated ({exc})")
        return None


def stage_finish(ctx: RunContext, open_pr: bool = True) -> dict:
    result = rs.finish(ctx.step(), open_pr=open_pr, progress_rows=progress_rows(ctx))
    ctx.mark("finish", **{k: v for k, v in result.items() if k != "cost"})
    if result["outcome"] == "needs_human":
        say(f"finish: needs a human.\n{result['reason']}")
    elif result["outcome"] == "committed":
        why = "offline: no push, no PR" if ctx.offline else "no push, no PR: --no-pr"
        say(f"finish: committed on {result['branch']} ({why})")
    elif result["outcome"] == "nothing_to_answer":
        say(f"finish: {result['reason']} on PR #{ctx.pr_number}")
    elif result["outcome"] == "replied":
        say(f"finish: replies posted on {result['pr_url'] or 'PR #' + str(ctx.pr_number)}")
    else:
        say(f"finish: PR {result['pr_url']}")
    if result.get("auto_merge"):
        m = result["auto_merge"]
        say(f"         auto-merge {m['state']}: {m['detail']}")
    if result["outcome"] in ("pr_opened", "replied", "nothing_to_answer") and ctx.work_dir:
        remove_worktrees(ctx)  # the branch is pushed, and stays in the clone
        ctx.mark("finish", **{k: v for k, v in result.items() if k != "cost"}, worktree="removed")
    switch_back(ctx)
    return result


def summary(ctx: RunContext) -> None:
    ok, n, msg, _ = alog.verify(Path(ctx.audit_dir))
    say("\n── summary " + "─" * 40)
    for name in ("gate", "prepare", "agent", "finish"):
        if name in ctx.stages:
            info = {k: v for k, v in ctx.stages[name].items() if k != "at"}
            say(f"{name:<8} {json.dumps(info)}")
    say(f"audit    {ctx.audit_dir} ({n} events, hash chain {'valid' if ok else 'INVALID: ' + msg})")
    branch = (ctx.stages.get("prepare") or {}).get("branch")
    if ctx.work_dir and Path(ctx.work_dir).exists():
        say(f"worktree {ctx.work_dir} (kept; `harness clean --run-id {ctx.run_id}` removes it)")
    elif branch and ctx.specs_clone:
        say(f"branch   {branch} (in your clone: git switch {branch})")
    fin = ctx.stages.get("finish") or {}
    if fin.get("outcome") in ("pr_opened", "replied", "nothing_to_answer"):
        say(f"next     review and merge the PR, then run: harness next --pbi {ctx.pbi}")
        # G44: a first run has no pr_number yet; the PR it just opened has one
        m = re.search(r"/pull/(\d+)", fin.get("pr_url") or "")
        pr = ctx.pr_number or (m.group(1) if m else "<n>")
        respond = f"harness respond --pr {pr}{' --code' if hc.is_code_role(ctx.cfg(), ctx.role) else ''}"
        if (ctx.cfg().get("runner") or {}).get("agent_runs", hc.AGENT_RUNS_OPTIONS[0]) == "local":
            say(f"         after a new review comment, run: {respond}")   # G36: CI starts no agent
        else:
            say(f"         a new review comment starts the agent again (CI), or run: {respond}")
    elif fin.get("outcome") == "committed":
        say(f"next     push and open the PR yourself, or run: harness finish --run-id {ctx.run_id}")


# ---------------------------------------------------------------- status / next

UNKNOWN_PR = "unknown"  # GitHub was asked and did not answer. "?" means it was not asked (offline)


def _pr_state(gh, repo: str | None, branch: str) -> str:
    if gh is None or not repo:
        return "?"
    owner = repo.split("/")[0]
    try:
        prs = gh.get(f"/repos/{repo}/pulls", state="all", head=f"{owner}:{branch}") or []
    except Exception:  # status is a view: never fail on it
        return UNKNOWN_PR
    if not prs:
        return "-"
    pr = prs[0]
    return f"#{pr.get('number')} " + ("merged" if pr.get("merged_at") else pr.get("state", "?"))


def _to_answer(cfg: dict, gh, repo: str, pr: str) -> int | None:
    """Open review items on a PR (None: unknown)."""
    from harness.adapters import get_adapter
    try:
        return len(review.open_items(get_adapter(cfg, gh).pr_review_data(repo, pr)))
    except Exception:  # status is a view: never fail on it
        return None


READY = ("READY", "PASS (partial)")


def pbi_status(args) -> list[dict]:
    specs_dir = _specs_dir(args)
    cfg = pbi_cfg(hc.load_config(specs_dir), args.pbi, specs_dir, args.offline)
    ref = specs_ref(cfg, specs_dir, args.offline)
    gh = _github(args.offline)
    repos = cfg.get("repos") or {}
    code_dir = find_code_dir(cfg, specs_dir, getattr(args, "code_dir", None))
    rows = []
    for role in hc.roles(cfg):
        code = hc.is_code_role(cfg, role)
        tasks: list[str | None] = [None]
        if hc.role_cfg(cfg, role).get("per") == "task":
            plan = gitutil.show(specs_dir, ref, hc.spec_path(args.pbi, "plan.md")) or ""
            tasks = sorted(md.defined_ids(fm.body(plan), "T"))
            if not tasks:
                rows.append({"role": role, "task": None, "artifact": "-", "status": "-", "pr": "-",
                             "gate": "waits for plan.md", "code": code})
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
            pr = _pr_state(gh, repos.get("code") if code else repos.get("specs"), branch)
            if artifact != "-" and status != "stale":
                if pr.endswith("open"):   # G94: a rerun of a done step has a new PR: wait for its merge
                    gate = "in review"
                    n = _to_answer(cfg, gh, repos.get("specs"), pr.split()[0].lstrip("#"))
                    if n:
                        gate = f"in review: {n} to answer"
                else:
                    gate = "done"
            elif pr == UNKNOWN_PR and artifact == "-":  # G53: a merged task must not look ready
                gate = "PR state not read (GitHub error): run again"
            elif pr.endswith("open") and status == "stale":
                # G84: a re-run of a stale step: its new PR is open, the old artifact is still on the default branch
                gate = "in review"
                n = _to_answer(cfg, gh, repos.get("code") if code else repos.get("specs"), pr.split()[0].lstrip("#"))
                if n:
                    gate = f"in review: {n} to answer"
            elif pr.endswith(("open", "merged")) and artifact == "-":
                gate = "in review" if pr.endswith("open") else "done"
                if pr.endswith("open"):
                    n = _to_answer(cfg, gh, repos.get("code") if code else repos.get("specs"),
                                   pr.split()[0].lstrip("#"))
                    if n:
                        gate = f"in review: {n} to answer"
            else:
                report = ops.entry_gate(cfg, role, args.pbi, specs_dir, ref, task=task, code_repo=code_dir,
                                        offline=args.offline, github=gh)
                failed = [c for c in report["checks"] if c["status"] == "FAIL"]
                gate = report["result"] if not failed else \
                    ("NOT READY: " + "; ".join(f"{c['id']} {c['detail']}" for c in failed))[:120]
            rows.append({"role": role, "task": task, "artifact": artifact, "status": status, "pr": pr,
                         "gate": gate, "code": code})
    return apply_workflow(cfg, rows)


def apply_workflow(cfg: dict, rows: list[dict]) -> list[dict]:
    """G57: a step that is ready by its entry gate still waits for the steps it `needs` in the workflow."""
    wf = hc.workflow(cfg)
    needs = {s["id"]: s["needs"] for s in wf["steps"]}
    done = {sid: all(r["gate"] == "done" for r in rows if r["role"] == sid) for sid in needs}
    for r in rows:
        sid = r["role"]   # the row's "role" is the step id
        if sid in needs and r["gate"] in READY:
            unmet = [n for n in needs[sid] if not done.get(n)]
            if unmet:
                r["gate"] = "NOT READY: workflow: waits for " + ", ".join(unmet)
    return rows


def _run_cmd(pbi, row) -> str:
    if row["gate"].startswith("in review:"):
        pr = row["pr"].split()[0].lstrip("#")
        return f"harness respond --pr {pr}" + (" --code" if row.get("code") else "")
    return f"harness run --role {row['role']} --pbi {pbi}" + (f" --task {row['task']}" if row["task"] else "")


def _actionable(row) -> bool:
    return row["gate"] in READY or row["gate"].startswith("in review:")


def cmd_status(args) -> int:
    rows = pbi_status(args)
    say("Project" if str(args.pbi) == hc.PROJECT else f"PBI {args.pbi}")
    names = [r["role"] + (f" {r['task']}" if r["task"] else "") for r in rows]
    w = max([len("step")] + [len(n) for n in names]) + 2
    say(f"{'step':<{w}}{'artifact':<34}{'status':<10}{'PR':<14}gate")
    for name, r in zip(names, rows):
        say(f"{name:<{w}}{r['artifact']:<34}{r['status']:<10}{r['pr']:<14}{r['gate']}")
    ready = [r for r in rows if _actionable(r)]
    if ready:
        say("\nnext: " + "\n      ".join(_run_cmd(args.pbi, r) for r in ready))
    return EXIT_OK


def cmd_next(args) -> int:
    ready = [r for r in pbi_status(args) if _actionable(r)]
    if not ready:
        say(f"Nothing is ready to run. See `harness status --pbi {args.pbi}`.")
        return EXIT_STOP
    for r in ready:
        say(_run_cmd(args.pbi, r))
    return EXIT_OK


# ---------------------------------------------------------------- commands

def cmd_run(args) -> int:
    apply_gate_flags(args)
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
        switch_back(ctx)  # in-place: also after a crash
        summary(ctx)


def cmd_respond(args) -> int:
    """Answer the reviewers of a harness PR: role, PBI and task come from its branch."""
    from harness.ci.steps import lookup_pr
    apply_gate_flags(args)
    specs_dir = _specs_dir(args)
    cfg = hc.load_config(specs_dir)
    repos = cfg.get("repos") or {}
    repo = repos.get("code") if args.code else repos.get("specs")
    pr = lookup_pr(repo, args.pr)
    head = (pr.get("head") or {}).get("ref", "")
    if not head:
        raise UsageError(f"PR #{args.pr} not found in {repo} (or no GitHub token)")
    if pr.get("state") != "open":
        raise UsageError(f"PR #{args.pr} in {repo} is {pr.get('state')}")
    owner = hc.role_for_branch(hc.load_config(_specs_dir(args)), head)
    if not owner:
        raise UsageError(f"PR #{args.pr} is on {head}: not a harness branch (spec/<pbi>/<role> or the "
                         "branch of a code role, for example feature/<pbi>-<task>)")
    args.role, args.pbi, args.task = owner["role"], owner["pbi"], owner["task"]
    args.pr_number, args.offline = str(args.pr), False
    say(f"PR #{args.pr} ({head}): the {args.role} agent answers its reviewers")
    return cmd_run(args)


def cmd_merge(args) -> int:
    """autopilot: merge the PR of a harness role when its checks are green (G80). Exit 0: merged."""
    from harness.ci.steps import lookup_pr
    apply_gate_flags(args)
    specs_dir = _specs_dir(args)
    cfg = hc.load_config(specs_dir)
    repos = cfg.get("repos") or {}
    repo = repos.get("code") if args.code else repos.get("specs")
    pr = lookup_pr(repo, args.pr)
    owner = hc.role_for_branch(cfg, (pr.get("head") or {}).get("ref", ""))
    if not owner or pr.get("state") != "open":
        return EXIT_STOP
    merged, why = rs.merge_now(cfg, owner["role"], rs.adapter(cfg), repo, args.pr)
    say(f"PR #{args.pr} merged (autopilot)" if merged else f"PR #{args.pr} not merged: {why}")
    return EXIT_OK if merged else EXIT_STOP


def _orchestrator_invocation(pbi: str, specs_dir: str | Path | None = None,
                             provider: str | None = None) -> tuple[hp.AgentProvider, hp.AgentRequest, hp.AgentInvocation]:
    cfg = hc.load_config(specs_dir) if specs_dir else hc.load_config(None)
    name = hp.provider_name(cfg, provider)
    try:
        prov = hp.get_provider(cfg, name)
        req = hp.AgentRequest(
            role="orchestrator", short_role="orchestrator", agent="sdlc-harness:orchestrator",
            model=rs.model_for(cfg, "orchestrator", name),
            prompt=f"Continue PBI {pbi}. Use the orchestrate skill.",
            role_body=hp.role_body("orchestrator"),
            work_dir=Path(specs_dir or ".").resolve(),
            audit_dir=Path.home() / ".harness" / "providers" / "orchestrator",
            interactive=True,
        )
        return prov, req, prov.invocation(req)
    except hp.ProviderError as exc:
        raise UsageError(str(exc)) from exc


def orchestrator_argv(pbi: str, specs_dir: str | Path | None = None, provider: str | None = None) -> list[str]:
    """The configured provider CLI with the `orchestrator` agent (G61: no install; the version is this checkout's)."""
    prov, req, inv = _orchestrator_invocation(pbi, specs_dir, provider)
    prov.cleanup(req)
    return inv.argv


def _step_argv(kind: str, item: dict, specs_dir: Path) -> list[str]:
    """The command of one watcher action: a role run or a reply to review comments."""
    base = [sys.executable, "-m", "harness.runner"]
    if kind == "merge":
        return base + ["merge", "--repo", str(specs_dir), "--pr", item["pr"].lstrip("#")] + \
            (["--code"] if item.get("code") else [])
    if kind == "respond":
        return base + ["respond", "--repo", str(specs_dir), "--pr", item["pr"].lstrip("#")] + \
            (["--code"] if item.get("code") else [])
    return base + ["run", "--repo", str(specs_dir), "--role", item["role"], "--pbi", item["pbi"]] + \
        (["--task", item["task"]] if item.get("task") else []) + (["--rework"] if item.get("rework") else [])


def parse_rerun(cfg: dict, values) -> list[str]:
    """G94: step ids named by --rerun (comma separated or repeated), checked against the workflow."""
    names = []
    for value in values or []:
        names += [x.strip() for x in str(value).split(",") if x.strip()]
    steps = [s["id"] for s in hc.workflow(cfg)["steps"]]
    bad = [n for n in names if n not in steps]
    if bad:
        raise UsageError(f"--rerun: {', '.join(bad)} is not a step of workflow '{hc.workflow(cfg)['name']}'. "
                         f"Steps: {', '.join(steps)}")
    return names


def apply_gate_flags(args) -> None:
    """--human-merge / --hold set the HITL gates for this process and the runs it starts (G79)."""
    mode = getattr(args, "human_merge", None)
    if mode:
        os.environ["HARNESS_HUMAN_MERGE"] = mode
    if getattr(args, "require_green", False):
        os.environ["HARNESS_REQUIRE_GREEN"] = "1"
    hold = getattr(args, "hold", None)
    if hold:
        os.environ["HARNESS_HOLD"] = hold
    rounds = getattr(args, "rework_rounds", None)
    if rounds:
        os.environ["HARNESS_REWORK_ROUNDS"] = str(rounds)


def gate_args(sp) -> None:
    sp.add_argument("--human-merge", choices=hc.HUMAN_MERGE_OPTIONS, metavar="MODE",
                    help="HITL merge gate for this run: every-step (a person merges every PR) or "
                         "no-open-questions (GitHub auto-merge when a PR has no open question), or "
                         "autopilot (merge every PR, whatever its checks say; the agent's defaults answer open "
                         "questions, so no person is needed until the workflow is done). "
                         "Beats review.human_merge (G79)")
    sp.add_argument("--require-green", action="store_true",
                    help="autopilot: merge only when every check on the PR is green (default: merge anyway, "
                         "also when a check is red, pending or cannot run)")
    sp.add_argument("--hold", metavar="ROLE,...",
                    help="roles whose PR keeps a human merge even with --human-merge no-open-questions")
    sp.add_argument("--rework-rounds", type=int, metavar="N",
                    help="rework rounds allowed for this run, in place of rework.max_rounds of the workflow (G85)")


def cmd_orchestrate(args) -> int:
    """Run the workflow of a PBI: a loop in code that runs each step, waits while a person reviews and merges,
    and goes on by itself (G62). `--chat` opens the orchestrator agent in Claude instead."""
    apply_gate_flags(args)
    specs_dir = _specs_dir(args)
    cfg = hc.load_config(specs_dir)
    errors = hc.check_config(cfg)
    if errors:
        raise UsageError("config-check failed: " + "; ".join(errors[:3]))
    if args.project:
        args.pbi = hc.PROJECT
    if not args.pbi:
        raise UsageError("give --pbi N, or --project for the project workflow")
    pbi = str(args.pbi)
    cfg = pbi_cfg(cfg, pbi, specs_dir)
    if args.chat:
        prov, req, inv = _orchestrator_invocation(pbi, specs_dir, getattr(args, "provider", None))
        try:
            if args.dry_run:
                say(f"(in {specs_dir}) " + " ".join(shlex.quote(a) for a in inv.argv))
                return EXIT_OK
            env = {**os.environ, **inv.env, "HARNESS_PROVIDER": prov.name}
            return subprocess.run(inv.argv, cwd=specs_dir, env=env).returncode
        finally:
            prov.cleanup(req)
    oc = hc.orchestrator_cfg(cfg)
    poll = args.poll or oc["poll_seconds"]
    respond = oc["respond_to_comments"] and not args.no_respond
    issues_made: list[bool] = []
    pending_rerun = set(parse_rerun(cfg, getattr(args, "rerun", None)))

    def each(p: dict) -> None:
        """Project workflow: when the brief is merged, open the issues of its PBI table (once)."""
        if pbi != hc.PROJECT or issues_made:
            return
        brief = gitutil.show(specs_dir, specs_ref(cfg, specs_dir, False), hc.spec_path(pbi, "brief.md"))
        if brief is None:
            return
        for r in rs.pbi_issues_of_brief(cfg, brief):
            say(f"PBI {r['id']}: issue #{r['number']} ({r['outcome']}) {r.get('url') or ''}")
        issues_made.append(True)

    def get_plan() -> dict:
        status_args = argparse.Namespace(pbi=pbi, repo=str(specs_dir), offline=False, code_dir=None)
        rows = pbi_status(status_args)
        record = gitutil.show(specs_dir, specs_ref(cfg, specs_dir, False), progress.path(pbi))
        ref = specs_ref(cfg, specs_dir, False)
        result = orchestrate.plan(cfg, pbi, rows, record, _run_cmd,
                                  read_spec=lambda n: gitutil.show(specs_dir, ref, hc.spec_path(pbi, n)),
                                  rerun=pending_rerun)
        for name in list(pending_rerun):   # an open rerun PR (or an already ready step) is handled normally
            row = next((r for r in rows if r["role"] == name), None)
            if row is None or progress.state_of(row)[0] != "done":
                pending_rerun.discard(name)
        for entry in result["next"]:
            entry["pbi"] = pbi
        return result

    def run(kind: str, item: dict) -> int:
        item = {**item, "pbi": pbi}
        code = subprocess.run(_step_argv(kind, item, specs_dir), cwd=specs_dir).returncode
        if item.get("rerun"):
            pending_rerun.discard(item["role"])
        return code

    def init() -> None:
        init_args = argparse.Namespace(pbi=pbi, repo=str(specs_dir), offline=False, code_dir=None)
        branch = gitutil.git(specs_dir, "rev-parse", "--abbrev-ref", "HEAD").strip()
        try:
            cmd_init(init_args)
        finally:  # init switches the clone to progress/<pbi>; put it back
            if branch and branch != "HEAD":
                rs.run_git(specs_dir, "switch", "-q", branch)

    if args.dry_run:
        plan_now = get_plan()
        say(orchestrate.render(plan_now))
        for entry in plan_now["next"]:
            say("would run: " + " ".join(shlex.quote(a) for a in _step_argv("run", entry, specs_dir)))
        return EXIT_OK
    lock = orchestrate.Lock(Path.home() / ".harness" / "locks" / f"orchestrate-{specs_dir.name}-{pbi}.pid")
    try:
        with lock:
            say(f"orchestrating PBI {pbi} (workflow {cfg.get('workflow')}). Runs each step, waits for your merge, "
                f"answers review comments: {respond}. Ctrl-C stops.")
            result = orchestrate.watch(get_plan, run, out=say, poll=poll, respond=respond, once=args.once,
                                       merge=rs.merge_policy(cfg, "") == "autopilot",
                                       unknown_retries=oc["unknown_retries"], init=init, each=each,
                                       complete=lambda: rs.complete_pbi(cfg, pbi))
    except orchestrate.Busy as exc:
        raise UsageError(str(exc))
    except KeyboardInterrupt:
        say("\nstopped. Run the same command to continue: the state is read from GitHub.")
        return EXIT_STOP
    return result["code"]


def _mission_of(args) -> str:
    if args.file:
        text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
    else:
        text = args.mission or ""
    text = text.strip()
    if not text:
        raise UsageError('give the mission: harness project init "<what the business wants>" (or --file FILE, or - for stdin)')
    return text


def cmd_project_init(args) -> int:
    """Start a project from a high-level mission (G68): open the project issue, then run the project workflow
    (the PO clarifies the mission through open questions and writes the brief)."""
    from harness import projectissue

    specs_dir = _specs_dir(args)
    cfg = hc.load_config(specs_dir)
    if not hc.project_workflow_name(cfg):
        raise UsageError("no workflow has `scope: project`")
    mission = _mission_of(args)
    labels = [((cfg.get("pbi") or {}).get("github") or {}).get("trigger_label", "ready")]
    title, body = projectissue.title_of(mission), projectissue.body_of(mission)
    if args.dry_run:
        say(f"would open the project issue in {cfg['pbi']['github']['issue_repo']} (labels: {', '.join(labels)})\n"
            f"title: {title}\n\n{body}")
        return EXIT_OK
    a = rs.adapter(cfg)
    existing = projectissue.number(cfg, getattr(a, "gh", None))
    if existing:
        say(f"The project issue exists: #{existing}. The mission you gave is not used; continuing that project.")
    else:
        made = a.create_item(title, body, labels)
        projectissue._FOUND[cfg["pbi"]["github"]["issue_repo"]] = made["number"]
        say(f"project issue #{made['number']}: {made['url']}")
    if args.no_run:
        say("Start the project workflow with: harness orchestrate --project")
        return EXIT_OK
    return cmd_orchestrate(argparse.Namespace(repo=args.repo, pbi=None, project=True, chat=False, poll=args.poll,
                                              once=False, no_respond=args.no_respond, dry_run=False))


def cmd_plan(args) -> int:
    """What to do next for a PBI: the declared workflow, the live state and the progress file (G57)."""
    specs_dir = _specs_dir(args)
    cfg = pbi_cfg(hc.load_config(specs_dir), args.pbi, specs_dir, args.offline)
    rows = pbi_status(args)
    record = gitutil.show(specs_dir, specs_ref(cfg, specs_dir, args.offline), progress.path(args.pbi))
    ref = specs_ref(cfg, specs_dir, args.offline)
    result = orchestrate.plan(cfg, args.pbi, rows, record, _run_cmd,
                              read_spec=lambda n: gitutil.show(specs_dir, ref, hc.spec_path(args.pbi, n)),
                              rerun=parse_rerun(cfg, getattr(args, "rerun", None)))
    say(json.dumps(result, indent=2) if args.json else orchestrate.render(result))
    return EXIT_OK if result["next"] or result["done"] else EXIT_STOP


def cmd_init(args) -> int:
    """Open the PR that adds specs/<pbi>/progress.md (G56). CI does this when a PBI becomes ready."""
    specs_dir = _specs_dir(args)
    cfg = pbi_cfg(hc.load_config(specs_dir), args.pbi, specs_dir, args.offline)
    if not args.offline:
        rs.run_git(specs_dir, "fetch", "-q", "origin", auth=True)
    rows = None
    try:  # G60: a PBI that already has work gets its real state, not "every step waits"
        status_args = argparse.Namespace(pbi=args.pbi, repo=str(specs_dir), offline=args.offline,
                                         code_dir=getattr(args, "code_dir", None))
        live = pbi_status(status_args)
        if not any(progress.state_of(r)[0] == "unknown" for r in live):
            rows = progress.file_rows(cfg, live)
    except Exception as exc:  # status is a view: fall back to the fresh state
        say(f"progress file: live state not read ({exc}); writing the fresh state")
    result = rs.init_pbi(cfg, specs_dir, str(args.pbi), rows=rows)
    say({"exists": "progress file: already on the default branch",
         "pending": f"progress file: the PR branch {result.get('branch')} exists",
         "pr_opened": f"progress file: PR {result.get('pr_url')}"}[result["outcome"]])
    return EXIT_OK


def cmd_revalidate(args) -> int:
    """G76: E3 reads CI on the commit that last changed an input. A failure made by an older harness stays there,
    because a re-run uses that commit's workflow. This dispatches the specs workflow of the default branch with
    `revalidate_sha`; its `revalidate` job (revalidate.yml) checks out that commit, runs its validators with the pinned harness and posts the
    `harness/revalidate` status on it, which E3 reads before the old check runs."""
    repo = Path(args.repo).resolve()
    gitutil.git(repo, "fetch", "--quiet", "origin", check=False)
    sha = gitutil.last_commit(repo, args.ref, args.file)
    if not sha:
        say(f"{args.file}: no commit on {args.ref} changes it")
        return 2
    cfg = hc.load_config(repo)
    slug = (cfg.get("repos") or {}).get("specs")
    if not slug or "<" in slug:
        slug = gitutil.remote_slug(repo)
    if not slug:
        say("the specs repo slug is unknown: set repos.specs in harness-overrides.yaml")
        return 2
    argv = ["gh", "workflow", "run", "harness.yml", "-R", slug, "-f", f"revalidate_sha={sha}"]
    say(f"{args.file}: last changed in {sha[:8]}")
    if args.dry_run:
        say(" ".join(argv))
        return 0
    proc = subprocess.run(argv, capture_output=True, text=True)
    if proc.returncode != 0:
        say((proc.stderr or proc.stdout).strip())
        say("The specs workflow needs the `workflow_dispatch` input `revalidate_sha` and the `revalidate` job (examples/specs-repo, v1.19.1).")
        return 1
    say(f"dispatched. When the run ends, {sha[:8]} has the status harness/revalidate: "
        f"gh run list -R {slug} -w harness.yml -L 1")
    return 0


def cmd_pin(args) -> int:
    """G75: one version for every harness reference in .github/workflows/harness.yml."""
    from harness import pin
    code, lines = pin.run(Path(args.repo).resolve(), args.version, check=args.check, verify=not args.no_verify)
    for ln in lines:
        say(ln)
    return code


def cmd_complete(args) -> int:
    """Mark a finished PBI: Project status Done and no running labels on the issue (G64)."""
    specs_dir = _specs_dir(args)
    cfg = pbi_cfg(hc.load_config(specs_dir), args.pbi, specs_dir)
    rows = pbi_status(argparse.Namespace(pbi=args.pbi, repo=str(specs_dir), offline=False,
                                         code_dir=getattr(args, "code_dir", None)))
    open_rows = [r for r in rows if progress.state_of(r)[0] != "done"]
    if open_rows:
        names = ", ".join(orchestrate.step_name(cfg, r) for r in open_rows[:5])
        raise UsageError(f"PBI {args.pbi} is not done: {names}")
    ref = specs_ref(cfg, specs_dir, False)
    todo = orchestrate.rework(cfg, args.pbi, lambda n: gitutil.show(specs_dir, ref, hc.spec_path(args.pbi, n)))
    if todo:
        raise UsageError(f"PBI {args.pbi} is not done: {todo[0]['file']} has {todo[0]['field']} = {todo[0]['value']}, "
                         f"need {todo[0]['wanted']}")
    result = rs.complete_pbi(cfg, str(args.pbi))
    say(f"PBI {args.pbi}: status Done; labels off the issue: {', '.join(result['labels_removed'])}")
    return EXIT_OK


def cmd_start(args) -> int:
    """Start a PBI: add its trigger label (`ready`) to the issue, so the entry gate passes (G100).
    An open PBI that already has the label is left as it is; a closed one is refused."""
    specs_dir = _specs_dir(args)
    cfg = pbi_cfg(hc.load_config(specs_dir), args.pbi, specs_dir)
    label = ((cfg.get("pbi") or {}).get("github") or {}).get("trigger_label", "ready")
    a = rs.adapter(cfg)
    item = a.get_item(args.pbi)
    if item.get("state") != "open":
        raise UsageError(f"PBI {args.pbi} is {item.get('state')}: only an open PBI can start")
    if label in item.get("labels", []):
        say(f"PBI {args.pbi}: already has the '{label}' label")
        return EXIT_OK
    a.set_label(args.pbi, label, on=True)
    say(f"PBI {args.pbi}: added the '{label}' label; run: harness run --role requirements --pbi {args.pbi}")
    return EXIT_OK


def cmd_clean(args) -> int:
    """Remove the worktrees of local runs: finished runs, one --run-id, or --all."""
    cfg = hc.load_config(_specs_dir(args))
    removed = 0
    for p in sorted(local_root(cfg).glob(f"*/{CONTEXT}")):
        try:
            c = RunContext.load(p.parent)
        except (OSError, ValueError, TypeError):
            continue
        if not c.work_dir or not Path(c.work_dir).exists():
            continue
        if args.run_id and c.run_id != args.run_id:
            continue
        if not (args.all or args.run_id or "finish" in c.stages):
            say(f"keep   {c.work_dir} (run not finished; use --all or --run-id)")
            continue
        remove_worktrees(c)
        removed += 1
        say(f"remove {c.work_dir}")
    root = work_root(cfg)
    for clone in {_specs_dir(args)}:
        gitutil.git(clone, "worktree", "prune", check=False)
    say(f"{removed} worktree folder(s) removed" + (f" under {root}" if removed else ""))
    return EXIT_OK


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
    apply_gate_flags(args)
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
            sp.add_argument("--rework", action="store_true",
                            help="a rework round: the step of the workflow's `rework:` block plans follow-up "
                                 "tasks for the open findings of the demo (G77)")
            sp.add_argument("--pr-number", help="review run: answer the open comments on this PR")
            sp.add_argument("--code-dir", help="code repo folder (default: ../<code repo name>)")
            sp.add_argument("--provider", metavar="NAME",
                            help="agent CLI of this run: claude | codex | opencode | a key of `providers` "
                                 "(default: `provider:` in harness.yaml, then HARNESS_PROVIDER)")
            sp.add_argument("--offline", action="store_true",
                            help="no GitHub writes: the PBI is read, E3/E7/E8 SKIPPED; no label, status, push or PR (G95)")
        return sp

    sp = step_args(sub.add_parser("run", help="gate → prepare → agent → finish"), new=True)
    sp.add_argument("--interactive", action="store_true", help="open an interactive agent session instead of headless")
    sp.add_argument("--no-pr", action="store_true", help="stop after the local commit")
    gate_args(sp)
    sp.set_defaults(fn=cmd_run)

    sp = sub.add_parser("respond", help="the role agent answers the open review comments on its PR")
    sp.add_argument("--pr", required=True, help="PR number")
    sp.add_argument("--code", action="store_true", help="the PR is in the code repo (dev)")
    sp.add_argument("--repo", default=".", help="specs repo folder (default: .)")
    sp.add_argument("--code-dir")
    sp.add_argument("--run-id")
    sp.add_argument("--interactive", action="store_true")
    sp.add_argument("--provider", metavar="NAME", help="agent CLI of this run (default: provider in harness.yaml)")
    sp.add_argument("--no-pr", action="store_true", help="commit only: no push, no replies posted")
    gate_args(sp)
    sp.set_defaults(fn=cmd_respond)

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
    gate_args(sp)
    sp.set_defaults(fn=cmd_finish)

    sp = sub.add_parser("revalidate", help="run the validators of the commit that last changed a spec file again "
                                           "in CI, with the pinned harness (an older harness failed it)")
    sp.add_argument("--file", required=True, help="the spec file, for example specs/_project/architecture.md")
    sp.add_argument("--repo", default=".", help="the specs repo (default: .)")
    sp.add_argument("--ref", default="origin/main", help="where to look for the last change (default: origin/main)")
    sp.add_argument("--dry-run", action="store_true", help="print the gh command, do not run it")
    sp.set_defaults(fn=cmd_revalidate)

    sp = sub.add_parser("pin", help="point every harness reference of this repo's workflow at one release")
    sp.add_argument("version", nargs="?", help="release tag, for example v1.17.0 (omit to only check)")
    sp.add_argument("--repo", default=".", help="the consumer repo (default: .)")
    sp.add_argument("--check", action="store_true", help="only report: exit 1 when the references disagree")
    sp.add_argument("--no-verify", action="store_true", help="do not ask GitHub whether the tag exists")
    sp.set_defaults(fn=cmd_pin)

    sp = sub.add_parser("complete", help="mark a finished PBI: Project status Done, running labels off")
    sp.add_argument("--repo", default=".")
    sp.add_argument("--pbi", required=True)
    sp.add_argument("--code-dir")
    sp.set_defaults(fn=cmd_complete)

    sp = sub.add_parser("start", help="start a PBI: add its trigger label (ready) so the entry gate passes")
    sp.add_argument("--repo", default=".")
    sp.add_argument("--pbi", required=True)
    sp.add_argument("--code-dir")
    sp.set_defaults(fn=cmd_start)

    sp = sub.add_parser("clean", help="remove the worktrees of local runs")
    sp.add_argument("--repo", default=".")
    sp.add_argument("--run-id")
    sp.add_argument("--all", action="store_true", help="also runs that did not finish")
    sp.set_defaults(fn=cmd_clean)

    sp = sub.add_parser("merge", help="autopilot: merge the PR of a harness role when its checks are green")
    sp.add_argument("--pr", required=True)
    sp.add_argument("--code", action="store_true")
    sp.add_argument("--repo", default=".")
    gate_args(sp)
    sp.set_defaults(fn=cmd_merge)

    sp = sub.add_parser("orchestrate", help="run the workflow of a PBI until a person is needed (watch loop)")
    sp.add_argument("--repo", default=".")
    sp.add_argument("--pbi")
    sp.add_argument("--project", action="store_true", help="run the project workflow (brief, architecture)")
    sp.add_argument("--chat", action="store_true", help="open the orchestrator agent in the provider CLI instead of the loop")
    sp.add_argument("--provider", metavar="NAME", help="agent CLI for --chat (default: provider in harness.yaml)")
    sp.add_argument("--poll", type=int, default=0, metavar="SECONDS", help="seconds between checks while a PR waits")
    sp.add_argument("--once", action="store_true", help="do one action, then stop")
    sp.add_argument("--no-respond", action="store_true", help="do not answer review comments")
    sp.add_argument("--dry-run", action="store_true", help="print what would run (or the agent command with --chat)")
    sp.add_argument("--rerun", action="append", metavar="STEP",
                    help="run a done step once more although its output is approved, after a person fixed "
                         "something outside the repo (for example --rerun deploy; G94)")
    gate_args(sp)
    sp.set_defaults(fn=cmd_orchestrate)

    sp = sub.add_parser("project", help="the project workflow: start it from a mission")
    psub = sp.add_subparsers(dest="project_cmd", required=True)
    pi = psub.add_parser("init", help="open the project issue from a high-level mission and run the project workflow")
    pi.add_argument("mission", nargs="?", help="what the business wants, in a sentence or a paragraph")
    pi.add_argument("--file", help="read the mission from a file (- for stdin)")
    pi.add_argument("--repo", default=".")
    pi.add_argument("--no-run", action="store_true", help="only open the issue; run `harness orchestrate --project` later")
    pi.add_argument("--poll", type=int, default=0, metavar="SECONDS")
    pi.add_argument("--no-respond", action="store_true")
    pi.add_argument("--dry-run", action="store_true", help="print the issue that would be opened")
    pi.set_defaults(fn=cmd_project_init)

    sp = sub.add_parser("plan", help="what to do next for a PBI (workflow, live state, progress file)")
    sp.add_argument("--repo", default=".")
    sp.add_argument("--pbi", required=True)
    sp.add_argument("--code-dir")
    sp.add_argument("--offline", action="store_true")
    sp.add_argument("--json", action="store_true")
    sp.add_argument("--rerun", action="append", metavar="STEP",
                    help="run a done step once more although its output is approved, after a person fixed "
                         "something outside the repo (for example --rerun deploy; G94)")
    sp.set_defaults(fn=cmd_plan)

    sp = sub.add_parser("init", help="open the PR that adds the PBI progress file")
    sp.add_argument("--repo", default=".")
    sp.add_argument("--code-dir")
    sp.add_argument("--pbi", required=True)
    sp.add_argument("--offline", action="store_true")
    sp.set_defaults(fn=cmd_init)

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
