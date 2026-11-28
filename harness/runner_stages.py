"""The stages of one role step: waiting, prepare, prompt, finish.

The runner (`harness/runner.py`) and the CI wrapper (`harness/ci/steps.py`) both call
these functions. Each one takes explicit folders, so it does not depend on how it was
started (plan section 2.2: CI and humans run the same code).

Tokens: GITHUB_TOKEN (harness App in CI, `gh auth token` locally) is used here only,
never in the agent stage (P4).
"""
from __future__ import annotations

import base64
import glob
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from harness import config as hc
from harness import gitutil
from harness.audit import log as alog
from harness.gates import ops

NEEDS_CODE = {"sa", "dev", "qe2"}
BOT_NAME = "sdlc-harness[bot]"
BOT_EMAIL = "sdlc-harness[bot]@users.noreply.github.com"


class StageError(RuntimeError):
    """A stage cannot continue. The message tells the human what to do."""


@dataclass
class Step:
    """What one stage needs to know about the step."""
    cfg: dict
    role: str
    pbi: str
    task: str | None
    pr_number: str | None
    specs_dir: Path
    code_dir: Path | None
    audit_dir: Path | None

    @property
    def work_dir(self) -> Path:
        if self.role == "dev":
            if not self.code_dir:
                raise StageError("the dev role needs the code repo: give --code-dir or set HARNESS_CODE_DIR")
            return self.code_dir
        return self.specs_dir

    def branches(self) -> tuple[str, str]:
        """(work branch, base branch)."""
        repos = self.cfg.get("repos") or {}
        if self.role == "dev":
            tpl = next((o.branch for o in hc.role_outputs(self.cfg, "dev") if o.branch), "feature/{pbi}-{task}")
            return hc.expand(tpl, self.pbi, self.task), repos.get("code_default_branch", "develop")
        return f"spec/{self.pbi}/{self.role}", repos.get("specs_default_branch", "main")

    def label(self) -> str:
        return role_label(self.cfg, self.role)

    def audit(self, event: str, **fields) -> None:
        if self.audit_dir:
            alog.append(self.audit_dir, {"event": event, "role": self.role, "pbi_id": self.pbi, **fields})


# ---------------------------------------------------------------- helpers

def adapter(cfg: dict):
    from harness.adapters import get_adapter
    return get_adapter(cfg)


def role_label(cfg: dict, role: str) -> str:
    return ((cfg.get("roles") or {}).get(role) or {}).get("label", role.upper())


def _auth_args() -> list[str]:
    """In CI, fetch and push with the App token. Locally (no GITHUB_TOKEN), git uses
    the person's own credentials, for example an SSH remote."""
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        return []
    header = "AUTHORIZATION: basic " + base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return ["-c", f"http.extraheader={header}"]


def run_git(repo: Path, *args: str, auth: bool = False) -> str:
    cmd = ["git", "-C", str(repo)] + (_auth_args() if auth else []) + list(args)
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {alog.redact(proc.stderr.strip())}")
    return proc.stdout


def _set_status(cfg: dict, pbi: str, state: str, step: str) -> None:
    try:
        adapter(cfg).set_status(pbi, state, step=step)
    except (KeyError, RuntimeError) as exc:
        print(f"warning: cannot set the Project status: {exc}", file=sys.stderr)


def _labels(cfg: dict) -> dict:
    return ((cfg.get("pbi") or {}).get("github") or {}).get("labels") or {}


def gh_output(key: str, value: str) -> None:
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
            fh.write(f"{key}={value}\n")


def model_for(cfg: dict, role: str) -> str:
    models = cfg.get("models") or {}
    key = ((cfg.get("roles") or {}).get(role) or {}).get("model") or models.get("default", "standard")
    return (models.get("map") or {}).get(key, key)


# ---------------------------------------------------------------- waiting (entry gate failed)

def waiting(cfg: dict, report: dict) -> str:
    """Label, comment and Project status for a step whose inputs are not ready."""
    pbi = report["pbi"]
    failed = [c for c in report["checks"] if c["status"] == "FAIL"]
    lines = [f"Harness: **{report['role']}** is waiting. The inputs are not ready (no agent run, no cost).", ""]
    lines += [f"- {c['id']} {c['name']}: {c['detail']}" for c in failed]
    lines += ["", "The next merge of any input runs the gate again."]
    labels = _labels(cfg)
    a = adapter(cfg)
    a.set_label(pbi, labels.get("waiting", "harness:waiting"))
    a.comment(pbi, "\n".join(lines))
    state = "waiting"
    if report.get("stuck"):
        a.set_label(pbi, labels.get("needs_human", "needs-human"))
        state = "needs_human"
    _set_status(cfg, pbi, state, role_label(cfg, report["role"]))
    return state


# ---------------------------------------------------------------- prepare

def prepare(step: Step, require_clean: bool = False) -> str:
    """Check out the work branch, save the PBI and review comments, set the status.
    Returns the work branch."""
    wd = step.work_dir
    branch, base = step.branches()
    hdir = wd / ".harness"
    hdir.mkdir(exist_ok=True)
    exclude = wd / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    if ".harness/" not in (exclude.read_text() if exclude.exists() else ""):
        with open(exclude, "a") as fh:
            fh.write("\n.harness/\n")

    if require_clean:  # local: never carry a person's work into the agent's branch
        dirty = [ln for ln in run_git(wd, "status", "--porcelain").splitlines() if ln.strip()]
        if dirty:
            raise StageError(f"{wd} has uncommitted changes. Commit or stash them first:\n  "
                             + "\n  ".join(dirty[:10]))

    if step.pr_number:  # rework after "changes requested": continue on the PR branch
        run_git(wd, "fetch", "-q", "origin", branch, auth=True)
        run_git(wd, "checkout", "-q", "-B", branch, f"origin/{branch}")
        (hdir / "review.md").write_text(review_comments(step), encoding="utf-8")
    else:
        if require_clean:
            run_git(wd, "fetch", "-q", "origin", base, auth=True)
        run_git(wd, "checkout", "-q", "-B", branch, f"origin/{base}")
        (hdir / "review.md").unlink(missing_ok=True)
    (hdir / "pr-description.md").unlink(missing_ok=True)

    a = adapter(step.cfg)
    item = a.get_item(step.pbi)
    (hdir / "pbi.json").write_text(json.dumps(item, indent=2), encoding="utf-8")
    a.set_label(step.pbi, _labels(step.cfg).get("waiting", "harness:waiting"), on=False)
    _set_status(step.cfg, step.pbi, "in_progress", step.label())
    step.audit("run_started", step="prepare", result=branch)
    return branch


def review_comments(step: Step) -> str:
    from harness.gates.github_client import GitHub
    gh = GitHub.from_env()
    repos = step.cfg.get("repos") or {}
    repo = repos.get("code") if step.role == "dev" else repos.get("specs")
    reviews = gh.get(f"/repos/{repo}/pulls/{step.pr_number}/reviews", per_page=100) or []
    comments = gh.get(f"/repos/{repo}/pulls/{step.pr_number}/comments", per_page=100) or []
    out = [f"# Review comments on PR #{step.pr_number}", "",
           "Change your artifact to answer every comment. Keep the reviewer's decisions."]
    for r in reviews:
        if r.get("body"):
            out += ["", f"## Review ({r.get('state')})", r["body"]]
    for c in comments:
        out += ["", f"## On {c.get('path')} line {c.get('line') or c.get('original_line')}", c.get("body", "")]
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- prompt

def prompt(role: str, pbi: str, task: str | None, work_dir: Path) -> str:
    t = f" task {task}" if task else ""
    lines = [
        f"Run your harness step for PBI #{pbi}{t}.",
        "Read the PBI with the pbi skill. Read only merged inputs on the default branch.",
        "Write your outputs and .harness/pr-description.md. Run the self-check skill before you finish.",
    ]
    if (Path(work_dir) / ".harness" / "review.md").is_file():
        lines.append("This is a rework run. Read .harness/review.md first and answer every comment.")
    return " ".join(lines)


# ---------------------------------------------------------------- finish

def record_cost(step: Step) -> dict | None:
    if not step.audit_dir:
        return None
    out = step.audit_dir / "claude-output.jsonl"
    if not out.is_file():
        return None
    result = None
    for line in out.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get("type") == "result":
            result = rec
    if not result:
        return None
    usage = result.get("usage") or {}
    tokens = sum(int(usage.get(k) or 0) for k in ("input_tokens", "output_tokens",
                                                  "cache_creation_input_tokens", "cache_read_input_tokens"))
    step.audit("run_cost", step="finish", tokens=tokens, cost=result.get("total_cost_usd"),
               result=result.get("subtype"))
    return {"tokens": tokens, "cost": result.get("total_cost_usd")}


def needs_human(step: Step, reason: str) -> dict:
    a = adapter(step.cfg)
    a.set_label(step.pbi, _labels(step.cfg).get("needs_human", "needs-human"))
    a.comment(step.pbi, f"Harness: **{step.role}** stopped and needs a human.\n\n{reason}")
    _set_status(step.cfg, step.pbi, "needs_human", step.label())
    step.audit("needs_human", step="finish", result="needs_human", detail=reason[:2000])
    gh_output("outcome", "needs_human")
    return {"outcome": "needs_human", "reason": reason}


def finish(step: Step, open_pr: bool = True) -> dict:
    """Stamp, final exit gate, commit, scope check, then push + PR + status.
    Returns {"outcome": "pr_opened" | "committed" | "needs_human", ...}."""
    cost = record_cost(step)
    state = {}
    if step.audit_dir and (step.audit_dir / "state.json").is_file():
        state = json.loads((step.audit_dir / "state.json").read_text())
    if state.get("outcome") == "needs_human":
        return needs_human(step, f"The exit validators failed {state.get('tries')} times. See the run log.")

    wd, sd = step.work_dir, step.specs_dir
    branch, base = step.branches()
    specs_ref = gitutil.merged_ref(sd, (step.cfg.get("repos") or {}).get("specs_default_branch", "main"))
    ops.stamp(step.cfg, step.role, step.pbi, wd, sd, specs_ref, task=step.task)

    # The final exit gate runs here again, outside the agent (P11).
    reports = ops.exit_gate(step.cfg, step.role, step.pbi, sd if step.role != "dev" else wd, task=step.task,
                            code_repo=step.code_dir, base=f"origin/{base}" if step.role == "dev" else None,
                            head="HEAD")
    problems = [f"{r.path}: {f}" for r in reports for f in r.findings if f.severity == "error"]
    pr_desc = wd / ops.PR_DESCRIPTION
    if not pr_desc.is_file():
        problems.append(f"{ops.PR_DESCRIPTION} is missing")
    if problems:
        return needs_human(step, "Exit validators failed:\n- " + "\n- ".join(problems[:30]))

    if step.role != "dev":  # spec roles: the harness commits the outputs, not the agent
        paths = []
        for out in hc.role_outputs(step.cfg, step.role):
            for pat in out.patterns():
                paths += [os.path.relpath(p, wd)
                          for p in glob.glob(str(wd / hc.expand(pat, step.pbi, step.task)))]
        if paths:
            run_git(wd, "add", "--", *paths)
        staged = run_git(wd, "diff", "--cached", "--name-only").split()
        if not staged and not step.pr_number:
            return needs_human(step, "The run produced no output.")
        if staged:
            run_git(wd, "-c", f"user.name={BOT_NAME}", "-c", f"user.email={BOT_EMAIL}", "commit", "-q",
                    "-m", f"docs(specs): {step.label()} output for PBI #{step.pbi}",
                    "-m", f"Refs: PBI #{step.pbi}")
    bad = ops.scope(step.cfg, step.role, step.pbi, wd, f"origin/{base}", "HEAD", step.task)
    if bad:
        return needs_human(step, "P1: changes outside the role's outputs:\n- " + "\n- ".join(bad))

    if not open_pr:
        step.audit("committed", step="finish", result=branch)
        return {"outcome": "committed", "branch": branch, "cost": cost}

    run_git(wd, "push", "-q", "origin", f"HEAD:refs/heads/{branch}", auth=True)
    repos = step.cfg.get("repos") or {}
    repo = repos.get("code") if step.role == "dev" else repos.get("specs")
    a = adapter(step.cfg)
    pbi_file = wd / ".harness" / "pbi.json"
    title_item = json.loads(pbi_file.read_text()).get("title", "") if pbi_file.is_file() else ""
    t = f" {step.task}" if step.task else ""
    title = f"{step.label()}{t}: {title_item} (#{step.pbi})"[:120]
    url = a.open_pr(repo, branch, base, title, pr_desc.read_text(encoding="utf-8"))  # updates an open PR
    if not step.pr_number:
        a.link(step.pbi, url, kind=f"{step.role} PR")
    _set_status(step.cfg, step.pbi, "in_review", step.label())
    step.audit("pr_opened", step="finish", pr_url=url, result="in_review", repo=repo)
    gh_output("outcome", "pr_opened")
    gh_output("pr_url", url)
    return {"outcome": "pr_opened", "branch": branch, "pr_url": url, "cost": cost}
