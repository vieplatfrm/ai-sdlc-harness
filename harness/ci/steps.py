#!/usr/bin/env python3
"""Workflow steps for run-role.yml. Each subcommand is one step.

    steps.py config   --role sa --repo specs            # key=value lines for $GITHUB_OUTPUT
    steps.py waiting  --gate gate.json                  # entry gate failed: label, comment, status
    steps.py prepare  --role sa --pbi 123 [--task T-01] [--pr-number 45]
    steps.py prompt   --role sa --pbi 123 [--task T-01]
    steps.py finish   --role sa --pbi 123 [--task T-01] [--pr-number 45]

Tokens: GITHUB_TOKEN (harness App) is given to these steps only, never to the
agent step (P4). The workflow sets HARNESS_SPECS_DIR, HARNESS_CODE_DIR and
HARNESS_AUDIT_DIR.
"""
from __future__ import annotations

import argparse
import base64
import glob
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness import config as hc  # noqa: E402
from harness import gitutil  # noqa: E402
from harness.audit import log as alog  # noqa: E402
from harness.gates import ops  # noqa: E402

NEEDS_CODE = {"sa", "dev", "qe2"}
BOT_NAME = "sdlc-harness[bot]"
BOT_EMAIL = "sdlc-harness[bot]@users.noreply.github.com"


def env_path(name: str) -> Path | None:
    return Path(os.environ[name]).resolve() if os.environ.get(name) else None


def specs_dir() -> Path:
    return env_path("HARNESS_SPECS_DIR") or Path.cwd()


def load_cfg() -> dict:
    return hc.load_config(specs_dir())


def work_dir(role: str) -> Path:
    return (env_path("HARNESS_CODE_DIR") or Path.cwd()) if role == "dev" else specs_dir()


def branch_for(cfg: dict, role: str, pbi: str, task: str | None) -> tuple[str, str]:
    """(work branch, base branch)."""
    repos = cfg.get("repos") or {}
    if role == "dev":
        tpl = next((o.branch for o in hc.role_outputs(cfg, "dev") if o.branch), "feature/{pbi}-{task}")
        return hc.expand(tpl, pbi, task), repos.get("code_default_branch", "develop")
    return f"spec/{pbi}/{role}", repos.get("specs_default_branch", "main")


def adapter(cfg: dict):
    from harness.adapters import get_adapter
    return get_adapter(cfg)


def audit(event: str, **fields) -> None:
    d = env_path("HARNESS_AUDIT_DIR")
    if d:
        alog.append(d, {"event": event, **fields})


def auth_header() -> str:
    token = os.environ.get("GITHUB_TOKEN", "")
    return "AUTHORIZATION: basic " + base64.b64encode(f"x-access-token:{token}".encode()).decode()


def run_git(repo: Path, *args: str, auth: bool = False) -> str:
    cmd = ["git", "-C", str(repo)]
    if auth:
        cmd += ["-c", f"http.extraheader={auth_header()}"]
    proc = subprocess.run(cmd + list(args), capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {alog.redact(proc.stderr.strip())}")
    return proc.stdout


# ---------------------------------------------------------------- config

def cmd_config(args) -> int:
    cfg = hc.load_config(args.repo)
    roles = cfg.get("roles") or {}
    rc = roles.get(args.role) or {}
    models = cfg.get("models") or {}
    model_key = rc.get("model") or models.get("default", "standard")
    audit_repo = ((cfg.get("audit") or {}).get("git_repo") or {}).get("repo", "")
    repos = cfg.get("repos") or {}
    out = {
        "specs_repo": repos.get("specs", ""),
        "code_repo": repos.get("code", ""),
        "code_branch": repos.get("code_default_branch", "develop"),
        "needs_code": str(args.role in NEEDS_CODE).lower(),
        "model": (models.get("map") or {}).get(model_key, model_key),
        "audit_owner": audit_repo.split("/")[0] if "/" in audit_repo else "",
        "audit_name": audit_repo.split("/")[-1] if "/" in audit_repo else "",
        "work": "code" if args.role == "dev" else "specs",
    }
    for k, v in out.items():
        print(f"{k}={v}")
    return 0


# ---------------------------------------------------------------- waiting (entry gate failed)

def cmd_waiting(args) -> int:
    cfg = load_cfg()
    report = json.loads(Path(args.gate).read_text())
    labels = ((cfg.get("pbi") or {}).get("github") or {}).get("labels") or {}
    pbi = report["pbi"]
    failed = [c for c in report["checks"] if c["status"] == "FAIL"]
    lines = [f"Harness: **{report['role']}** is waiting. The inputs are not ready (no agent run, no cost).", ""]
    lines += [f"- {c['id']} {c['name']}: {c['detail']}" for c in failed]
    lines += ["", "The next merge of any input runs the gate again."]
    a = adapter(cfg)
    a.set_label(pbi, labels.get("waiting", "harness:waiting"))
    a.comment(pbi, "\n".join(lines))
    state = "waiting"
    if report.get("stuck"):
        a.set_label(pbi, labels.get("needs_human", "needs-human"))
        state = "needs_human"
    try:
        a.set_status(pbi, state, step=_step_label(cfg, report["role"]))
    except (KeyError, RuntimeError) as exc:
        print(f"warning: cannot set the Project status: {exc}", file=sys.stderr)
    return 0


def _step_label(cfg: dict, role: str) -> str:
    return ((cfg.get("roles") or {}).get(role) or {}).get("label", role.upper())


# ---------------------------------------------------------------- prepare

def cmd_prepare(args) -> int:
    cfg = load_cfg()
    wd = work_dir(args.role)
    branch, base = branch_for(cfg, args.role, args.pbi, args.task)
    hdir = wd / ".harness"
    hdir.mkdir(exist_ok=True)
    exclude = wd / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    if ".harness/" not in (exclude.read_text() if exclude.exists() else ""):
        with open(exclude, "a") as fh:
            fh.write("\n.harness/\n")

    if args.pr_number:  # rework after "changes requested": continue on the PR branch
        run_git(wd, "fetch", "origin", branch, auth=True)
        run_git(wd, "checkout", "-B", branch, f"origin/{branch}")
        (hdir / "review.md").write_text(review_comments(cfg, args.role, args.pr_number), encoding="utf-8")
    else:
        run_git(wd, "checkout", "-B", branch, f"origin/{base}")

    a = adapter(cfg)
    item = a.get_item(args.pbi)
    (hdir / "pbi.json").write_text(json.dumps(item, indent=2), encoding="utf-8")
    labels = ((cfg.get("pbi") or {}).get("github") or {}).get("labels") or {}
    a.set_label(args.pbi, labels.get("waiting", "harness:waiting"), on=False)
    try:
        a.set_status(args.pbi, "in_progress", step=_step_label(cfg, args.role))
    except (KeyError, RuntimeError) as exc:
        print(f"warning: cannot set the Project status: {exc}", file=sys.stderr)
    audit("run_started", step="prepare", result=branch)
    return 0


def review_comments(cfg: dict, role: str, pr_number: str) -> str:
    from harness.gates.github_client import GitHub
    gh = GitHub.from_env()
    repos = cfg.get("repos") or {}
    repo = repos.get("code") if role == "dev" else repos.get("specs")
    reviews = gh.get(f"/repos/{repo}/pulls/{pr_number}/reviews", per_page=100) or []
    comments = gh.get(f"/repos/{repo}/pulls/{pr_number}/comments", per_page=100) or []
    out = [f"# Review comments on PR #{pr_number}", "",
           "Change your artifact to answer every comment. Keep the reviewer's decisions."]
    for r in reviews:
        if r.get("body"):
            out += ["", f"## Review ({r.get('state')})", r["body"]]
    for c in comments:
        out += ["", f"## On {c.get('path')} line {c.get('line') or c.get('original_line')}", c.get("body", "")]
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- prompt

def cmd_prompt(args) -> int:
    task = f" task {args.task}" if args.task else ""
    rework = (Path(work_dir(args.role)) / ".harness" / "review.md").is_file()
    lines = [
        f"Run your harness step for PBI #{args.pbi}{task}.",
        "Read the PBI with the pbi skill. Read only merged inputs on the default branch.",
        "Write your outputs and .harness/pr-description.md. Run the self-check skill before you finish.",
    ]
    if rework:
        lines.append("This is a rework run. Read .harness/review.md first and answer every comment.")
    print(" ".join(lines))
    return 0


# ---------------------------------------------------------------- finish

def record_cost(audit_dir: Path | None) -> None:
    if not audit_dir:
        return
    out = audit_dir / "claude-output.jsonl"
    if not out.is_file():
        return
    result = None
    for line in out.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get("type") == "result":
            result = rec
    if result:
        usage = result.get("usage") or {}
        tokens = sum(int(usage.get(k) or 0) for k in ("input_tokens", "output_tokens",
                                                      "cache_creation_input_tokens", "cache_read_input_tokens"))
        audit("run_cost", step="finish", tokens=tokens, cost=result.get("total_cost_usd"),
              result=result.get("subtype"))


def needs_human(cfg: dict, pbi: str, role: str, reason: str) -> int:
    labels = ((cfg.get("pbi") or {}).get("github") or {}).get("labels") or {}
    a = adapter(cfg)
    a.set_label(pbi, labels.get("needs_human", "needs-human"))
    a.comment(pbi, f"Harness: **{role}** stopped and needs a human.\n\n{reason}")
    try:
        a.set_status(pbi, "needs_human", step=_step_label(cfg, role))
    except (KeyError, RuntimeError) as exc:
        print(f"warning: cannot set the Project status: {exc}", file=sys.stderr)
    audit("needs_human", step="finish", result="needs_human", detail=reason[:2000])
    _gh_output("outcome", "needs_human")
    return 0


def _gh_output(key: str, value: str) -> None:
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
            fh.write(f"{key}={value}\n")


def cmd_finish(args) -> int:
    cfg = load_cfg()
    audit_dir = env_path("HARNESS_AUDIT_DIR")
    record_cost(audit_dir)
    state = {}
    if audit_dir and (audit_dir / "state.json").is_file():
        state = json.loads((audit_dir / "state.json").read_text())
    if state.get("outcome") == "needs_human":
        return needs_human(cfg, args.pbi, args.role,
                           f"The exit validators failed {state.get('tries')} times. See the run log.")

    wd = work_dir(args.role)
    sd = specs_dir()
    branch, base = branch_for(cfg, args.role, args.pbi, args.task)
    specs_ref = gitutil.resolve_ref(sd, (cfg.get("repos") or {}).get("specs_default_branch", "main"))
    ops.stamp(cfg, args.role, args.pbi, wd, sd, specs_ref, task=args.task)

    # The final exit gate runs here again, outside the agent (P11).
    code = env_path("HARNESS_CODE_DIR")
    reports = ops.exit_gate(cfg, args.role, args.pbi, sd if args.role != "dev" else wd, task=args.task,
                            code_repo=code, base=f"origin/{base}" if args.role == "dev" else None, head="HEAD")
    problems = [f"{r.path}: {f}" for r in reports for f in r.findings if f.severity == "error"]
    pr_desc = wd / ops.PR_DESCRIPTION
    if not pr_desc.is_file():
        problems.append(f"{ops.PR_DESCRIPTION} is missing")
    if problems:
        return needs_human(cfg, args.pbi, args.role, "Exit validators failed:\n- " + "\n- ".join(problems[:30]))

    if args.role != "dev":  # spec roles: the workflow commits the outputs
        paths = []
        for out in hc.role_outputs(cfg, args.role):
            for pat in out.patterns():
                paths += [os.path.relpath(p, wd) for p in glob.glob(str(wd / hc.expand(pat, args.pbi, args.task)))]
        if paths:
            run_git(wd, "add", "--", *paths)
        staged = run_git(wd, "diff", "--cached", "--name-only").split()
        if not staged and not args.pr_number:
            return needs_human(cfg, args.pbi, args.role, "The run produced no output.")
        if staged:
            label = _step_label(cfg, args.role)
            run_git(wd, "-c", f"user.name={BOT_NAME}", "-c", f"user.email={BOT_EMAIL}", "commit", "-q",
                    "-m", f"docs(specs): {label} output for PBI #{args.pbi}",
                    "-m", f"Refs: PBI #{args.pbi}")
    bad = ops.scope(cfg, args.role, args.pbi, wd, f"origin/{base}", "HEAD", args.task)
    if bad:
        return needs_human(cfg, args.pbi, args.role, "P1: changes outside the role's outputs:\n- " + "\n- ".join(bad))

    run_git(wd, "push", "origin", f"HEAD:refs/heads/{branch}", auth=True)
    repos = cfg.get("repos") or {}
    repo = repos.get("code") if args.role == "dev" else repos.get("specs")
    a = adapter(cfg)
    title_item = json.loads((wd / ".harness" / "pbi.json").read_text()).get("title", "") \
        if (wd / ".harness" / "pbi.json").is_file() else ""
    task = f" {args.task}" if args.task else ""
    title = f"{_step_label(cfg, args.role)}{task}: {title_item} (#{args.pbi})"[:120]
    url = a.open_pr(repo, branch, base, title, pr_desc.read_text(encoding="utf-8"))
    a.link(args.pbi, url, kind=f"{args.role} PR")
    try:
        a.set_status(args.pbi, "in_review", step=_step_label(cfg, args.role))
    except (KeyError, RuntimeError) as exc:
        print(f"warning: cannot set the Project status: {exc}", file=sys.stderr)
    audit("pr_opened", step="finish", pr_url=url, result="in_review", repo=repo)
    _gh_output("outcome", "pr_opened")
    _gh_output("pr_url", url)
    print(url)
    return 0


# ---------------------------------------------------------------- route (D2, D11, D25)

STALE_SUBJECT = "chore(specs): mark stale downstream artifacts"


def _job(role: str, pbi, task: str = "", pr_number: str = "") -> dict:
    return {"role": role, "pbi": str(pbi), "task": task or "", "pr_number": str(pr_number or "")}


def route_event(cfg: dict, repo: Path, event_name: str, event: dict, push_stale: bool = True) -> list[dict]:
    """Which roles to run for one GitHub event. The entry gate of each one still decides."""
    gh = (cfg.get("pbi") or {}).get("github") or {}
    jobs: list[dict] = []
    if event_name == "issues":
        if event.get("action") == "labeled" and (event.get("label") or {}).get("name") == gh.get("trigger_label", "ready"):
            jobs.append(_job("po", event["issue"]["number"]))
    elif event_name == "repository_dispatch":
        payload = event.get("client_payload") or {}
        if event.get("action") == "harness-pbi-ready":
            jobs.append(_job("po", payload["pbi"]))
        elif event.get("action") == "harness-code-merged":
            from harness.gates.checks.e7_joins import task_deps
            from harness import frontmatter as fm
            pbi, done = str(payload["pbi"]), payload.get("task")
            plan = gitutil.show(repo, "HEAD", hc.spec_path(pbi, "plan.md")) or ""
            for task, deps in sorted(task_deps(fm.body(plan)).items()):
                if done and done in deps:
                    jobs.append(_job("dev", pbi, task))
            for role in hc.roles(cfg):
                if any(i.kind == "join" for i in hc.role_inputs(cfg, role)):
                    jobs.append(_job(role, pbi))
    elif event_name == "pull_request_review":
        review, pr = event.get("review") or {}, event.get("pull_request") or {}
        m = ops.SPEC_BRANCH_RE.fullmatch((pr.get("head") or {}).get("ref", ""))
        if review.get("state") == "changes_requested" and m:
            jobs.append(_job(m.group("role"), m.group("pbi"), pr_number=pr["number"]))
    elif event_name == "push":
        if (event.get("head_commit") or {}).get("message", "").startswith(STALE_SUBJECT):
            return []  # our own stale commit: the roles were routed with it
        before, after = event.get("before"), event.get("after") or "HEAD"
        if not before or set(before) == {"0"}:
            before = f"{after}~1"
        changed = gitutil.git(repo, "diff", "--name-only", before, after).split()
        pbis = sorted({f.split("/")[1] for f in changed if f.startswith("specs/") and f.count("/") >= 2})
        marked: list[str] = []
        for pbi in pbis:
            stale = ops.stale(cfg, repo, pbi, "HEAD", write=True)
            for name in stale:
                marked.append(f"specs/{pbi}/{name}")
                role = hc.producer_of(cfg, Path(name).name)
                if role and role != "dev":
                    jobs.append(_job(role, pbi))   # run the stale role again (D11)
            jobs += [_job(n["role"], n["pbi"], n["task"]) for n in ops.next_roles(cfg, repo, pbi, "HEAD", changed)]
        if marked and push_stale:
            run_git(repo, "add", "--", *marked)
            run_git(repo, "-c", f"user.name={BOT_NAME}", "-c", f"user.email={BOT_EMAIL}", "commit", "-q",
                    "-m", STALE_SUBJECT, "-m", "Stale: " + ", ".join(marked))
            branch = (cfg.get("repos") or {}).get("specs_default_branch", "main")
            try:
                run_git(repo, "push", "origin", f"HEAD:refs/heads/{branch}", auth=True)
            except RuntimeError as exc:
                # A ruleset without a bypass for the harness App rejects this push (D25 A).
                # E5 still blocks direct downstream roles, so the flow stays safe.
                print(f"warning: cannot push the stale marks: {exc}", file=sys.stderr)
    seen, out = set(), []
    for j in jobs:
        key = (j["role"], j["pbi"], j["task"])
        if key not in seen:
            seen.add(key)
            out.append(j)
    return out


def cmd_route(args) -> int:
    cfg = load_cfg()
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    jobs = route_event(cfg, Path.cwd(), os.environ.get("GITHUB_EVENT_NAME", ""), event,
                       push_stale=not args.no_push)
    print(f"matrix={json.dumps(jobs)}")
    return 0


# ---------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("config")
    sp.add_argument("--role", required=True)
    sp.add_argument("--repo", default=".")
    sp.set_defaults(fn=cmd_config)

    sp = sub.add_parser("waiting")
    sp.add_argument("--gate", required=True)
    sp.set_defaults(fn=cmd_waiting)

    sp = sub.add_parser("route")
    sp.add_argument("--no-push", action="store_true", help="do not push stale marks")
    sp.set_defaults(fn=cmd_route)

    for name, fn in (("prepare", cmd_prepare), ("prompt", cmd_prompt), ("finish", cmd_finish)):
        sp = sub.add_parser(name)
        sp.add_argument("--role", required=True)
        sp.add_argument("--pbi", required=True)
        sp.add_argument("--task", default=None)
        sp.add_argument("--pr-number", default=None)
        sp.set_defaults(fn=fn)

    args = ap.parse_args(argv)
    if getattr(args, "task", None) == "":
        args.task = None
    if getattr(args, "pr_number", None) == "":
        args.pr_number = None
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
