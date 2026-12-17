#!/usr/bin/env python3
"""Workflow steps for run-role.yml. Each subcommand is one step.

    steps.py config   --role sa --repo specs            # key=value lines for $GITHUB_OUTPUT
    steps.py waiting  --gate gate.json                  # entry gate failed: label, comment, status
    steps.py prepare  --role sa --pbi 123 [--task T-01] [--pr-number 45]   # = runner_stages.prepare
    steps.py prompt   --role sa --pbi 123 [--task T-01]                    # = runner_stages.prompt
    steps.py finish   --role sa --pbi 123 [--task T-01] [--pr-number 45]   # = runner_stages.finish

prepare / prompt / finish / waiting are kept for workflows pinned to v1.1.0.
New workflows call harness/runner.py, which runs the same stages.

Tokens: GITHUB_TOKEN (harness App) is given to these steps only, never to the
agent step (P4). The workflow sets HARNESS_SPECS_DIR, HARNESS_CODE_DIR and
HARNESS_AUDIT_DIR.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness import config as hc  # noqa: E402
from harness import gitutil  # noqa: E402
from harness import providers as hp  # noqa: E402
from harness import runner_stages as rs  # noqa: E402
from harness.gates import ops  # noqa: E402
from harness.runner_stages import BOT_EMAIL, BOT_NAME, run_git  # noqa: E402,F401


def env_path(name: str) -> Path | None:
    return Path(os.environ[name]).resolve() if os.environ.get(name) else None


def specs_dir() -> Path:
    return env_path("HARNESS_SPECS_DIR") or Path.cwd()


def load_cfg() -> dict:
    return hc.load_config(specs_dir(), code_dir=env_path("HARNESS_CODE_DIR"))


def step_from_args(args) -> rs.Step:
    return rs.Step(cfg=load_cfg(), role=args.role, pbi=str(args.pbi), task=args.task or None,
                   pr_number=args.pr_number or None, specs_dir=specs_dir(),
                   code_dir=env_path("HARNESS_CODE_DIR") or (Path.cwd() if hc.is_code_role(load_cfg(), args.role) else None),
                   audit_dir=env_path("HARNESS_AUDIT_DIR"))


# ---------------------------------------------------------------- config

def cmd_config(args) -> int:
    cfg = hc.load_config(args.repo)
    audit_repo = ((cfg.get("audit") or {}).get("git_repo") or {}).get("repo", "")
    repos = cfg.get("repos") or {}
    out = {
        "specs_repo": repos.get("specs", ""),
        "code_repo": repos.get("code", ""),
        "code_branch": repos.get("code_default_branch", "develop"),
        "needs_code": str(hc.needs_code(cfg, args.role)).lower(),
        "model": rs.model_for(cfg, args.role),
        "provider": hp.provider_name(cfg),
        "audit_owner": audit_repo.split("/")[0] if "/" in audit_repo else "",
        "audit_name": audit_repo.split("/")[-1] if "/" in audit_repo else "",
        "work": "code" if hc.is_code_role(cfg, args.role) else "specs",
    }
    for k, v in out.items():
        print(f"{k}={v}")
    return 0


# ---------------------------------------------------------------- stages (thin wrappers, see runner_stages)

def cmd_waiting(args) -> int:
    rs.waiting(load_cfg(), json.loads(Path(args.gate).read_text()))
    return 0


def cmd_prepare(args) -> int:
    rs.prepare(step_from_args(args))
    return 0


def cmd_prompt(args) -> int:
    step = step_from_args(args)
    print(rs.prompt(step.role, step.pbi, step.task, step.work_dir))
    return 0


def cmd_finish(args) -> int:
    result = rs.finish(step_from_args(args))
    if result.get("pr_url"):
        print(result["pr_url"])
    return 0


# ---------------------------------------------------------------- route (D2, D11, D25)

STALE_SUBJECT = "chore(specs): mark stale downstream artifacts"


def _job(role: str, pbi, task: str = "", pr_number: str = "") -> dict:
    return {"role": role, "pbi": str(pbi), "task": task or "", "pr_number": str(pr_number or "")}


def lookup_pr(repo_full: str, number) -> dict:
    from harness.gates.github_client import GitHub
    gh = GitHub.from_env()
    return (gh.get(f"/repos/{repo_full}/pulls/{number}") if gh else None) or {}


def route_review(cfg: dict, event_name: str, event: dict, lookup=lookup_pr) -> dict | None:
    """A human review or comment on a harness PR starts its role agent (PR discussion).
    The agent's own replies and bots never do; the run itself skips items it answered."""
    from harness import review as rv

    discussion = rv.settings(cfg)["discussion"]
    if event_name == "repository_dispatch":  # the code repo forwards reviews of feature/* PRs
        p = event.get("client_payload") or {}
        if not discussion and p.get("state") != "changes_requested":
            return None
        return _job(p.get("role") or hc.task_step(cfg) or "", p["pbi"], p.get("task", ""), pr_number=p["pr_number"])
    if (event.get("sender") or {}).get("type") == "Bot":
        return None
    if event_name == "pull_request_review":
        review, pr = event.get("review") or {}, event.get("pull_request") or {}
        if event.get("action", "submitted") != "submitted" or pr.get("state", "open") != "open":
            return None
        wanted = ("commented", "changes_requested") if discussion else ("changes_requested",)
        if (review.get("state") or "").lower() not in wanted or rv.is_harness(review.get("body")):
            return None
        head = (pr.get("head") or {}).get("ref", "")
    else:  # issue_comment on a PR conversation
        issue, comment = event.get("issue") or {}, event.get("comment") or {}
        if (not discussion or event.get("action") != "created" or not issue.get("pull_request")
                or issue.get("state") != "open" or rv.is_harness(comment.get("body"))):
            return None
        pr = lookup((event.get("repository") or {}).get("full_name", ""), issue["number"])
        pr["number"] = issue["number"]
        head = (pr.get("head") or {}).get("ref", "")
    owner = hc.role_for_branch(cfg, head)  # a code PR here is not usual: the code repo dispatches
    if owner:
        return _job(owner["role"], owner["pbi"], owner["task"] or "", pr_number=pr["number"])
    return None


def route_event(cfg: dict, repo: Path, event_name: str, event: dict, push_stale: bool = True,
                lookup_pr=lookup_pr) -> list[dict]:
    """Which roles to run for one GitHub event. The entry gate of each one still decides."""
    gh = (cfg.get("pbi") or {}).get("github") or {}
    jobs: list[dict] = []
    if event_name == "issues":
        if event.get("action") == "labeled" and (event.get("label") or {}).get("name") == gh.get("trigger_label", "ready"):
            issue = event["issue"]
            labels = [(lb or {}).get("name") for lb in issue.get("labels") or []]
            jobs.append(_job(hc.first_step(hc.for_pbi(cfg, issue["number"], repo=repo, labels=labels)), issue["number"]))
    elif event_name == "repository_dispatch" and event.get("action") != "harness-review":
        payload = event.get("client_payload") or {}
        if event.get("action") == "harness-pbi-ready":
            jobs.append(_job(hc.first_step(cfg), payload["pbi"]))
        elif event.get("action") == "harness-code-merged":
            from harness.gates.checks.e7_joins import task_deps
            from harness import frontmatter as fm
            pbi, done = str(payload["pbi"]), payload.get("task")
            plan = gitutil.show(repo, "HEAD", hc.spec_path(pbi, "plan.md")) or ""
            for task, deps in sorted(task_deps(fm.body(plan)).items()):
                if done and done in deps:
                    jobs.append(_job(hc.task_step(cfg), pbi, task))
            for role in hc.roles(cfg):
                if any(i.kind == "join" for i in hc.role_inputs(cfg, role)):
                    jobs.append(_job(role, pbi))
    elif event_name in ("pull_request_review", "issue_comment") or (
            event_name == "repository_dispatch" and event.get("action") == "harness-review"):
        job = route_review(cfg, event_name, event, lookup_pr)
        jobs += [job] if job else []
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
            pcfg = hc.for_pbi(cfg, pbi, repo=repo)   # G74: the workflow of this PBI
            stale = ops.stale(pcfg, repo, pbi, "HEAD", write=True)
            for name in stale:
                marked.append(f"specs/{pbi}/{name}")
                role = hc.producer_of(pcfg, Path(name).name)
                if role and not hc.is_code_role(pcfg, role):
                    jobs.append(_job(role, pbi))   # run the stale role again (D11)
            jobs += [_job(n["role"], n["pbi"], n["task"]) for n in ops.next_roles(pcfg, repo, pbi, "HEAD", changed)]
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


def in_actions() -> bool:
    """The progress file PR is opened from the route job only, never from a person's clone or a test."""
    return bool(os.environ.get("GITHUB_ACTIONS"))


def cmd_route(args) -> int:
    cfg = load_cfg()
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    jobs = route_event(cfg, Path.cwd(), os.environ.get("GITHUB_EVENT_NAME", ""), event,
                       push_stale=not args.no_push)
    if in_actions() and os.environ.get("GITHUB_EVENT_NAME") in ("issues", "repository_dispatch"):
        for pbi in sorted({j["pbi"] for j in jobs if j["role"] == hc.first_step(cfg) and not j.get("pr_number")}):
            try:  # G56: a PBI that became ready gets its progress file
                res = rs.init_pbi(cfg, Path.cwd(), str(pbi))
                print(f"progress file for PBI #{pbi}: {res['outcome']} {res.get('pr_url', '')}", file=sys.stderr)
            except Exception as exc:  # never block the route
                print(f"warning: no progress file for PBI #{pbi}: {exc}", file=sys.stderr)
    if agent_runs(cfg) == "local" and jobs:
        report_local(cfg, jobs)
        jobs = []
    print(f"matrix={json.dumps(jobs)}")
    return 0


def agent_runs(cfg: dict) -> str:
    """runner.agent_runs: ci (CI starts the role agents) or local (people start them)."""
    return str((cfg.get("runner") or {}).get("agent_runs", hc.AGENT_RUNS_OPTIONS[0]))


def local_command(cfg: dict, job: dict) -> str:
    """The command a person runs for a routed job."""
    if job.get("pr_number"):
        return f"harness respond --pr {job['pr_number']}" + (" --code" if job.get("task") else "")
    cmd = f"harness run --role {job['role']} --pbi {job['pbi']}"
    return cmd + (f" --task {job['task']}" if job.get("task") else "")


def report_local(cfg: dict, jobs: list[dict]) -> None:
    """runner.agent_runs: local. No agent runs in CI (no LLM cost); say what to run instead."""
    lines = ["### Agent runs are local (`runner.agent_runs: local`)", "",
             "CI starts no role agent. Run these from your machine:", "", "```"]
    lines += [local_command(cfg, j) for j in jobs] + ["```"]
    text = "\n".join(lines) + "\n"
    print(text, file=sys.stderr)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(text)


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
