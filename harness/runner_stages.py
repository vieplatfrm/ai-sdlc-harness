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
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from harness import config as hc
from harness import gitutil, handoffs, progress, review
from harness.audit import log as alog
from harness.gates import ops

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
    rework: bool = False      # a rework round (G77)

    @property
    def work_dir(self) -> Path:
        if hc.is_code_role(self.cfg, self.role):
            if not self.code_dir:
                raise StageError(f"the {self.role} role needs the code repo: give --code-dir or set HARNESS_CODE_DIR")
            return self.code_dir
        return self.specs_dir

    def branches(self) -> tuple[str, str]:
        """(work branch, base branch)."""
        repos = self.cfg.get("repos") or {}
        if hc.is_code_role(self.cfg, self.role):
            return (hc.expand(hc.branch_template(self.cfg, self.role), self.pbi, self.task),
                    repos.get("code_default_branch", "develop"))
        return f"spec/{self.pbi}/{self.role}", repos.get("specs_default_branch", "main")

    def label(self) -> str:
        return role_label(self.cfg, self.role)

    @property
    def run_id(self) -> str:
        return self.audit_dir.name if self.audit_dir else os.environ.get("HARNESS_RUN_ID", "local")

    def audit(self, event: str, **fields) -> None:
        if self.audit_dir:
            alog.append(self.audit_dir, {"event": event, "role": self.role, "pbi_id": self.pbi, **fields})


# ---------------------------------------------------------------- helpers

def adapter(cfg: dict):
    """The PBI adapter of this run. An offline run (G95) reads the PBI and writes nothing to GitHub."""
    from harness.adapters import OfflineAdapter, get_adapter
    a = get_adapter(cfg)
    return OfflineAdapter(a) if cfg.get("offline") else a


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


def push_branch(step: Step, a, repo: str, branch: str) -> None:
    """Push the work branch. A fresh run (not a review run) may meet a branch of an earlier cycle: its PR is merged
    or closed, so the push is not a fast-forward (G71, a re-run of `architecture` after its PR #58 merged). Then and only
    then the old branch is replaced, with --force-with-lease on the tip that was seen. An open PR on the branch is
    never touched."""
    wd = step.work_dir
    try:
        run_git(wd, "push", "-q", "origin", f"HEAD:refs/heads/{branch}", auth=True)
        return
    except RuntimeError as exc:
        has_open = getattr(a, "has_open_pr", None)
        rejected = "non-fast-forward" in str(exc) or "fetch first" in str(exc)   # git words it by what it has locally
        if not rejected or step.pr_number or has_open is None or has_open(repo, branch):
            raise
    tip = run_git(wd, "ls-remote", "origin", f"refs/heads/{branch}", auth=True).split()[0]
    run_git(wd, "push", "-q", f"--force-with-lease=refs/heads/{branch}:{tip}", "origin",
            f"HEAD:refs/heads/{branch}", auth=True)
    step.audit("stale_branch_replaced", step="finish", result=branch, item=tip[:7])


def _set_status(cfg: dict, pbi: str, state: str, step: str) -> None:
    try:
        adapter(cfg).set_status(pbi, state, step=step)
    except (KeyError, RuntimeError) as exc:
        print(f"warning: cannot set the Project status: {exc}", file=sys.stderr)


def complete_pbi(cfg: dict, pbi: str, a=None) -> dict:
    """Every step is merged (G64): Project status Done, and the labels of a running PBI off the issue: the
    trigger label, waiting, needs-human, stale. A label that is not on the issue is not an error."""
    a = a or adapter(cfg)
    labels = _labels(cfg)
    gh = (cfg.get("pbi") or {}).get("github") or {}
    names = [gh.get("trigger_label", "ready"), labels.get("waiting", "harness:waiting"),
             labels.get("needs_human", "needs-human"), labels.get("stale", "harness:stale")]
    for name in names:
        a.set_label(pbi, name, on=False)
    _set_status(cfg, pbi, "done", "")
    return {"outcome": "completed", "labels_removed": names}


_ON_BOARD: set[str] = set()   # issues put on the Project board by this process (the loop calls the brief hook each pass)


def put_on_board(cfg: dict, a, number) -> None:
    """G73: an issue made from the brief is on the Project board, so its status can be seen and set. With a `backlog`
    state in `project.status_map`, it also gets that status. Not an error when the adapter has no board."""
    key = str(number)
    add = getattr(a, "add_to_project", None)
    if add is None or key in _ON_BOARD:
        return
    backlog = (((cfg.get("pbi") or {}).get("github") or {}).get("project") or {}).get("status_map", {}).get("backlog")
    try:
        add(number, "backlog" if backlog else None)
        _ON_BOARD.add(key)
    except (KeyError, RuntimeError) as exc:
        print(f"warning: cannot add issue #{number} to the Project board: {exc}", file=sys.stderr)


def pbi_issues_of_brief(cfg: dict, brief_text: str, a=None) -> list[dict]:
    """The merged project brief lists the PBIs of the project (table `P-nn`). Open one issue for each, without
    the trigger label: a person starts a PBI by adding it. A marker in the body makes a rerun safe."""
    from harness import frontmatter as fm
    from harness.validators.domain import table_rows

    a = a or adapter(cfg)
    try:
        body = fm.split(brief_text)[1]
    except fm.FrontMatterError:
        body = brief_text
    out = []
    for cells in table_rows(body, r"P-\d+"):
        pid, title, summary = cells[0], cells[1], cells[2] if len(cells) > 2 else ""
        priority = cells[3] if len(cells) > 3 else ""
        depends = cells[4] if len(cells) > 4 else ""
        kind = cells[5].strip().lower() if len(cells) > 5 else ""
        type_label = ((cfg.get("workflows") or {}).get(kind) or {}).get("label") if kind else None   # G74
        marker = f"<!-- harness:brief-item:{pid} -->"
        found = a.find_by_marker(marker)
        if found:
            put_on_board(cfg, a, found["number"])
            out.append({"id": pid, "outcome": "exists", **found})
            continue
        text = [summary, "", f"Part of the project brief (`specs/{hc.PROJECT}/brief.md`, item {pid})."]
        if priority:
            text.append(f"Priority: {priority}.")
        if depends and depends.lower() not in ("-", "none", "n/a"):
            text.append(f"Depends on: {depends}. Start this PBI after those are done.")
        text += ["", marker]
        made = a.create_item(title, "\n".join(text), [type_label] if type_label else None)
        put_on_board(cfg, a, made["number"])
        out.append({"id": pid, "outcome": "created", **made})
    return out


def _labels(cfg: dict) -> dict:
    return ((cfg.get("pbi") or {}).get("github") or {}).get("labels") or {}


def gh_output(key: str, value: str) -> None:
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
            fh.write(f"{key}={value}\n")


def model_for(cfg: dict, role: str, provider: str | None = None) -> str:
    """Model id for a role with the given provider (default: the configured one)."""
    from harness.providers import model_for as provider_model_for
    return provider_model_for(cfg, role, provider)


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

def exclude_harness_dir(wd: Path) -> None:
    """Keep .harness/ out of git. In a worktree .git is a file, so ask git for the path."""
    rel = run_git(wd, "rev-parse", "--git-path", "info/exclude").strip()
    exclude = Path(rel) if Path(rel).is_absolute() else wd / rel
    exclude.parent.mkdir(parents=True, exist_ok=True)
    if ".harness/" not in (exclude.read_text() if exclude.exists() else ""):
        with open(exclude, "a") as fh:
            fh.write("\n.harness/\n")


def prepare(step: Step, checkout: bool = True) -> str:
    """Check out the work branch, save the PBI and review comments, set the status.
    Returns the work branch. checkout=False: the runner already made a worktree at the
    right commit (local runs)."""
    wd = step.work_dir
    branch, base = step.branches()
    hdir = wd / ".harness"
    hdir.mkdir(exist_ok=True)
    exclude_harness_dir(wd)

    if checkout:
        if step.pr_number:  # rework after "changes requested": continue on the PR branch
            run_git(wd, "fetch", "-q", "origin", branch, auth=True)
            run_git(wd, "checkout", "-q", "-B", branch, f"origin/{branch}")
        else:
            run_git(wd, "checkout", "-q", "-B", branch, f"origin/{base}")
    (hdir / "pr-description.md").unlink(missing_ok=True)
    a = adapter(step.cfg)
    if step.pr_number:
        stop = load_review(step, a)
        if stop:  # no agent run: nothing changes on the PBI
            step.audit("review_skipped", step="prepare", result=stop)
            return branch
    else:
        review.clear_review(wd)

    item = a.get_item(step.pbi)
    (hdir / "pbi.json").write_text(json.dumps(item, indent=2), encoding="utf-8")
    a.set_label(step.pbi, _labels(step.cfg).get("waiting", "harness:waiting"), on=False)
    a.set_label(step.pbi, _labels(step.cfg).get("needs_human", "needs-human"), on=False)  # G64: a run is going on
    _set_status(step.cfg, step.pbi, "in_progress", step.label())
    step.audit("run_started", step="prepare", result=branch)
    return branch


def pr_repo(step: Step) -> str:
    repos = step.cfg.get("repos") or {}
    return repos.get("code") if hc.is_code_role(step.cfg, step.role) else repos.get("specs")


def load_review(step: Step, a=None) -> str | None:
    """Review run: write the open items to .harness/review.json. Returns why the agent
    must not run (None: run it)."""
    a = a or adapter(step.cfg)
    repo, (branch, _) = pr_repo(step), step.branches()
    data = a.pr_review_data(repo, step.pr_number)
    head = run_git(step.work_dir, "rev-parse", "HEAD").strip()
    items, stop = review.open_items(data), None
    if data.get("state") not in (None, "open"):
        items, stop = [], f"PR #{step.pr_number} is {data.get('state')}"
    elif not items:
        stop = "nothing to answer"
    elif review.rounds(data) >= review.settings(step.cfg)["max_agent_rounds"]:
        stop = "round limit"
    review.write_review(step.work_dir, step.pr_number, repo, branch, items, head_sha=head,
                        url=data.get("url") or "", stop=stop)
    return stop


def review_stop(work_dir: Path) -> str | None:
    """Why the agent of this review run must not run, or None."""
    r = review.read_review(work_dir)
    return (r or {}).get("stop")


# ---------------------------------------------------------------- prompt

def rework_prompt(pbi: str, work_dir: Path) -> str:
    """G77: what the TL does in a rework round. The harness gives the round number and the digits of the demo, and
    checks the heading in plan.md at the end (rework_problems)."""
    from harness import orchestrate
    demo = (Path(work_dir) / hc.spec_path(pbi, "demo.md"))
    plan_p = Path(work_dir) / hc.spec_path(pbi, "plan.md")
    if not demo.is_file() or not plan_p.is_file():
        return "This is a rework round, but demo.md or plan.md is missing: write nothing and say so."
    text = demo.read_text(encoding="utf-8")
    n = len(orchestrate.ROUND_RE.findall(plan_p.read_text(encoding="utf-8"))) + 1
    ids = ", ".join(f["id"] for f in orchestrate.open_findings(text)) or "none"
    return (f"This is rework round {n}: the demo of PBI #{pbi} has open findings ({ids}). Read "
            f"{hc.spec_path(pbi, 'demo.md')}, {hc.spec_path(pbi, 'deployment.md')} and "
            f"{hc.spec_path(pbi, 'quality-report.md')}. Change plan.md only: add the section '## Rework' (it may "
            f"exist) with the block '### Round {n} (demo {orchestrate.digest(text)})'. Under it answer each open "
            "finding: the tasks that fix it (new rows T-nn in '## Tasks', numbered after the last task, with the REQ "
            "it breaks, a regression test and the files), or why there is no task (a finding of kind requirement is "
            "not planned here: write 'needs a person'). Update '## Order'. Do not change a task that exists. "
            "Do not touch the other files.")


def prompt(role: str, pbi: str, task: str | None, work_dir: Path, rework: bool = False) -> str:
    t = f" task {task}" if task else ""
    of = "the project (read the project issue with the pbi skill)" if pbi == hc.PROJECT else f"PBI #{pbi}"
    lines = [
        f"Run your harness step for {of}{t}.",
        "Read the PBI with the pbi skill. Read only merged inputs on the default branch.",
        "Write your outputs and .harness/pr-description.md. Run the self-check skill before you finish.",
    ]
    if (Path(work_dir) / review.REVIEW_FILE).is_file():
        lines = [
            f"Answer the reviewers of your PR for {of}{t}. Use the review-reply skill.",
            f"Read {review.REVIEW_MD}. Change your outputs where a reviewer is right.",
            f"Write one reply per item to {review.REPLIES_FILE}. Update .harness/pr-description.md "
            "only if the PR changes. Run the self-check skill before you finish.",
        ]
    if rework:
        lines.append(rework_prompt(pbi, work_dir))
    open_h = handoffs.open_for(Path(work_dir), pbi, role)
    if open_h:  # G41: requests an earlier role passed to this one
        lines.append(f"Earlier roles passed {len(open_h)} request(s) to you in {handoffs.path(pbi)}: "
                     f"{', '.join(h['id'] for h in open_h)}. Do each one or decline it, and answer each in "
                     f"{handoffs.ANSWERS_FILE} (handoff skill).")
    return " ".join(lines)


# ---------------------------------------------------------------- finish

def rework_problems(step: Step, wd: Path) -> list[str]:
    """G77: the rework round is in plan.md under the heading the harness gave, answers each open finding, and
    leaves the tasks that exist as they are."""
    from harness import orchestrate
    demo = wd / hc.spec_path(step.pbi, "demo.md")
    plan_p = wd / hc.spec_path(step.pbi, "plan.md")
    if not demo.is_file() or not plan_p.is_file():
        return ["rework: demo.md or plan.md is missing"]
    text = demo.read_text(encoding="utf-8")
    new = plan_p.read_text(encoding="utf-8")
    token = orchestrate.digest(text)
    m = next((x for x in orchestrate.ROUND_RE.finditer(new) if x.group(2) == token), None)
    if not m:
        return [f"rework: plan.md has no '### Round N (demo {token})' heading under '## Rework'"]
    tail = new[m.end():]
    nxt = re.search(r"^#{2,3} ", tail, re.M)
    block = tail[:nxt.start()] if nxt else tail
    problems = [f"rework: round {m.group(1)} does not answer the open finding {f['id']}"
                for f in orchestrate.open_findings(text) if f["id"] not in block]
    base = f"origin/{step.cfg.get('repos', {}).get('specs_default_branch', 'main')}"
    old = gitutil.show(wd, base, hc.spec_path(step.pbi, "plan.md")) or ""
    row = re.compile(r"^\|\s*(T-\d+)\s*\|(.*)$", re.M)
    kept = {k: v.strip() for k, v in row.findall(new)}
    for k, v in row.findall(old):
        if k not in kept:
            problems.append(f"rework: task {k} was removed. A round only adds tasks")
        elif kept[k] != v.strip():
            problems.append(f"rework: task {k} was changed. A round only adds tasks")
    return problems


def output_name(step: Step) -> str:
    """The agent stream file of this run (runner.json holds the provider; older runs are Claude)."""
    from harness import providers as hp
    provider = hp.DEFAULT_PROVIDER
    if step.audit_dir and (step.audit_dir / "runner.json").is_file():
        try:
            provider = json.loads((step.audit_dir / "runner.json").read_text(encoding="utf-8")).get("provider") or provider
        except (OSError, ValueError):
            pass
    try:
        return hp.get_provider(step.cfg, provider).output_name()
    except hp.ProviderError:
        return "claude-output.jsonl"


def record_cost(step: Step) -> dict | None:
    if not step.audit_dir:
        return None
    out = step.audit_dir / output_name(step)
    if not out.is_file():
        return None
    from harness import providers as hp
    records = []
    for line in out.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            records.append(rec)
    try:
        provider = hp.DEFAULT_PROVIDER
        if (step.audit_dir / "runner.json").is_file():
            provider = json.loads((step.audit_dir / "runner.json").read_text(encoding="utf-8")).get("provider") or provider
        summary = hp.get_provider(step.cfg, provider).cost(records)
    except (hp.ProviderError, ValueError):
        summary = None
    if not summary:
        return None
    step.audit("run_cost", step="finish", tokens=summary["tokens"], cost=summary.get("cost"),
               result=summary.get("result"))
    return {"tokens": summary["tokens"], "cost": summary.get("cost")}


def needs_human(step: Step, reason: str) -> dict:
    a = adapter(step.cfg)
    a.set_label(step.pbi, _labels(step.cfg).get("needs_human", "needs-human"))
    a.comment(step.pbi, f"Harness: **{step.role}** stopped and needs a human.\n\n{reason}")
    _set_status(step.cfg, step.pbi, "needs_human", step.label())
    step.audit("needs_human", step="finish", result="needs_human", detail=reason[:2000])
    gh_output("outcome", "needs_human")
    return {"outcome": "needs_human", "reason": reason}


def review_stopped(step: Step, rv: dict, cost) -> dict:
    """A review run that did not start its agent."""
    if rv["stop"] != "round limit":
        step.audit("review_skipped", step="finish", result=rv["stop"])
        gh_output("outcome", "nothing_to_answer")
        return {"outcome": "nothing_to_answer", "reason": rv["stop"], "cost": cost}
    limit = review.settings(step.cfg)["max_agent_rounds"]
    reason = (f"The {step.role} agent answered PR #{step.pr_number} {limit} times. A human must decide the "
              f"open items: {', '.join(i['id'] for i in rv.get('items') or [])}.")
    a = adapter(step.cfg)
    a.comment_pr(rv["repo"], step.pr_number, f"Harness: {reason}\n\n" + review.marker("limit", step.run_id))
    return needs_human(step, reason)


def record_handoffs(step: Step, rv: dict | None, answers) -> dict[str, str]:
    """G41: add the agent's handoffs (action `handoff`, or `to`/`request` on any reply, G42) to handoffs.md, and write its answers to the open
    handoffs. Returns {review item id: handoff id}."""
    out: dict[str, str] = {}
    if hc.is_code_role(step.cfg, step.role):
        return out
    items = {i["id"]: i for i in (rv or {}).get("items") or []}
    for r in (review.read_replies(step.work_dir) or []) if rv else []:
        if not review.hands_off(r):
            continue
        item = items.get(r["id"]) or {}
        who = ((item.get("conversation") or [{}])[-1]).get("author") or "reviewer"
        source = f"PR #{step.pr_number} {r['id']} ({who})"
        hid = handoffs.add(step.work_dir, step.pbi, step.role, r["to"], " ".join(r["request"].split()), source)
        out[r["id"]] = hid
        step.audit("handoff_added", step="finish", item=hid, result=r["to"])
    new = handoffs.read_new(step.work_dir)
    for item in new if isinstance(new, list) else []:   # G69: requests of a normal run
        hid = handoffs.add(step.work_dir, step.pbi, step.role, item["to"], " ".join(str(item["request"]).split()),
                           f"{step.label()} run")
        step.audit("handoff_added", step="finish", item=hid, result=item["to"])
    for hid in handoffs.apply_answers(step.work_dir, step.pbi, step.role, answers, where=step.label()):
        step.audit("handoff_answered", step="finish", item=hid, result="answered")
    return out


def post_replies(step: Step, a, rv: dict, sha: str, handoff_ids: dict | None = None) -> None:
    """Post the agent's replies (the agent has no token, P4). A thread gets a reply in the
    thread; a PR comment or a review body gets a PR comment that quotes it."""
    items = {i["id"]: i for i in rv.get("items") or []}
    label = step.label()
    changed = sha != rv.get("head_sha")
    for r in review.read_replies(step.work_dir) or []:
        item = items[r["id"]]
        if r["id"] in (handoff_ids or {}):
            r = {**r, "handoff_id": handoff_ids[r["id"]]}
        to_label = ((step.cfg.get("roles") or {}).get(r.get("to")) or {}).get("label")
        body = review.reply_body(label, r, item, step.run_id, sha if changed else None, to_label)
        if item["kind"] == "thread":
            url = a.reply_thread(rv["repo"], step.pr_number, item["reply_to"], body)
        else:
            url = a.comment_pr(rv["repo"], step.pr_number, body)
        step.audit("review_reply", step="finish", result=r["action"], item=r["id"], url=url)


def open_questions(step: Step, wd: Path) -> list[str]:
    """Questions that no reviewer has answered (no decision, or only the agent's default). A PR with one
    of these needs a person to read it and choose. Two places hold questions (G55): the role's output
    files, and the PR description (`## Decisions for you`, written by the agent)."""
    from harness import frontmatter as fm
    from harness import markdown as md
    found: list[str] = []
    chosen: set[str] = set()   # question ids a reviewer answered, in any output file
    asked: list[tuple[str, str]] = []
    for out in hc.role_outputs(step.cfg, step.role):
        for pat in out.patterns():
            for f in sorted(glob.glob(str(wd / hc.expand(pat, step.pbi, step.task)))):
                if not f.endswith(".md") or not os.path.isfile(f):
                    continue
                rel = os.path.relpath(f, wd)
                try:
                    data, body = fm.split(Path(f).read_text(encoding="utf-8"))
                except (fm.FrontMatterError, OSError):
                    found.append(f"{rel}: unreadable")
                    continue
                decisions = (data or {}).get("decisions") or {}
                chosen |= {fm.normalize_qid(str(k)) for k in decisions
                           if not (fm.decision_value(decisions, str(k)) or "(default)").endswith("(default)")}
                for q in md.questions(body):
                    value = fm.decision_value(decisions, q.qid)
                    if value is None or value.endswith("(default)"):
                        asked.append((rel, q.qid))
    desc = wd / ops.PR_DESCRIPTION
    if desc.is_file():
        try:
            asked += [(ops.PR_DESCRIPTION, q.qid) for q in md.questions(fm.split(desc.read_text(encoding="utf-8"))[1])]
        except (fm.FrontMatterError, OSError):
            found.append(f"{ops.PR_DESCRIPTION}: unreadable")
    for rel, qid in asked:
        if rel != ops.PR_DESCRIPTION or fm.normalize_qid(qid) not in chosen:  # the notes may hold the choice
            found.append(f"{rel} {qid}")
    return found


def merge_policy(cfg: dict, role: str) -> str:
    """The HITL merge gate of a role's PR (G79). The flag `--human-merge` (env HARNESS_HUMAN_MERGE) beats
    review.human_merge; a role named in `--hold` (env HARNESS_HOLD) or review.hold always keeps a person."""
    rv = cfg.get("review") or {}
    held = {x.strip() for x in (os.environ.get("HARNESS_HOLD") or "").split(",") if x.strip()}
    held |= set(rv.get("hold") or [])
    if role in held:
        return "every-step"
    return os.environ.get("HARNESS_HUMAN_MERGE") or rv.get("human_merge", "every-step")


def auto_merge(step: Step, a, url: str, wd: Path) -> dict | None:
    """review.human_merge: no-open-questions. Turn GitHub auto-merge on for a PR with no open
    question, and off again when one appears. GitHub merges when the required checks pass.
    A failure here never fails the run: a person can still merge. None: the policy is off."""
    rv = step.cfg.get("review") or {}
    mode = merge_policy(step.cfg, step.role)
    if mode not in ("no-open-questions", "autopilot"):
        return None
    repo = pr_repo(step)
    pr = step.pr_number or (url.rstrip("/").rsplit("/", 1)[-1] if url else "")
    if not str(pr).isdigit():
        return {"state": "failed", "detail": f"no PR number in '{url}'"}
    open_q = open_questions(step, wd)
    if mode == "autopilot":  # G80: the defaults of the agent stand; the PR description still lists them
        if open_q:
            step.audit("auto_merge_defaults", step="finish", pr=pr, questions=open_q[:10])
        open_q = []
    if not open_q and step.pr_number and not (wd / ops.PR_DESCRIPTION).is_file():
        # A review run that kept the PR description: its questions are not re-read here, so do not turn it on.
        result = {"state": "skipped", "detail": "the PR description was not re-read in this review run"}
        step.audit("auto_merge", step="finish", pr=pr, **result)
        return result
    try:
        if open_q:
            if step.pr_number:  # a review run: an earlier run may have turned it on
                a.set_auto_merge(repo, pr, False)
            result = {"state": "skipped", "detail": "open questions: " + ", ".join(open_q[:10])}
        else:
            method = rv.get("merge_method", "squash")
            try:
                a.set_auto_merge(repo, pr, True, method)
                result = {"state": "enabled", "detail": f"auto-merge ({method})"}
            except Exception as exc:
                if "clean status" not in str(exc):
                    raise
                # G83: GitHub refuses auto-merge on a PR that can merge now (nothing left to wait for).
                # The policy says merge when no question is open, so merge it.
                # G97: --require-green holds here too: a merge of a PR whose checks are not green waits.
                result = {"state": "merged", "detail": a.merge_pr(
                    repo, pr, method, require_green=bool(os.environ.get("HARNESS_REQUIRE_GREEN")))}
    except Exception as exc:  # no permission, auto-merge off in the repo, ...
        result = {"state": "failed", "detail": alog.redact(str(exc))[:300]}
    step.audit("auto_merge", step="finish", pr=pr, **result)
    return result


def merge_now(cfg: dict, role: str, a, repo: str, pr) -> tuple[bool, str]:
    """autopilot: merge a PR whose checks are green (G80). Used when GitHub auto-merge is not available
    (no required checks, or the option is off). Returns (merged, why not)."""
    if merge_policy(cfg, role) != "autopilot":
        return False, "not autopilot"
    try:
        return True, a.merge_pr(repo, pr, (cfg.get("review") or {}).get("merge_method", "squash"),
                                require_green=bool(os.environ.get("HARNESS_REQUIRE_GREEN")))
    except Exception as exc:
        return False, alog.redact(str(exc))[:200]


def uncommitted_problems(wd: Path) -> list[str]:
    """G101: a code role's PR is made from its commits, not from the work tree. A file the agent staged or
    edited but did not commit is not in the PR, and CI then fails on it (PBI 56 T-01: docs/dev-notes was
    staged, not committed; the exit gate read the work tree and passed)."""
    lines = run_git(wd, "status", "--porcelain", "--untracked-files=no").splitlines()
    return [f"not committed (the PR would miss it): {line[3:]}" for line in lines if line.strip()]


def finish(step: Step, open_pr: bool = True, progress_rows: list[dict] | None = None) -> dict:
    """Stamp, final exit gate, commit, scope check, then push + PR + status.
    Returns {"outcome": "pr_opened" | "replied" | "nothing_to_answer" | "committed" | "needs_human", ...}.
    A review run (.harness/review.json) checks and posts the agent's replies after the push."""
    cost = record_cost(step)
    state = {}
    if step.audit_dir and (step.audit_dir / "state.json").is_file():
        state = json.loads((step.audit_dir / "state.json").read_text())
    wd, sd = step.work_dir, step.specs_dir
    rv = review.read_review(wd) if step.pr_number else None
    if rv and rv.get("stop"):
        return review_stopped(step, rv, cost)
    if state.get("outcome") == "needs_human":
        return needs_human(step, f"The exit validators failed {state.get('tries')} times. See the run log.")

    branch, base = step.branches()
    specs_ref = gitutil.merged_ref(sd, (step.cfg.get("repos") or {}).get("specs_default_branch", "main"))
    chosen = review.reviewer_decisions(rv.get("items") or []) if rv else []
    ops.stamp(step.cfg, step.role, step.pbi, wd, sd, specs_ref, task=step.task, chosen=chosen,
              pr=step.pr_number)
    for c in chosen:
        step.audit("reviewer_decision", step="finish", item=c["qid"], result=c["option"], author=c["author"])

    # The final exit gate runs here again, outside the agent (P11).
    code_role = hc.is_code_role(step.cfg, step.role)
    reports = ops.exit_gate(step.cfg, step.role, step.pbi, wd if code_role else sd, task=step.task,
                            code_repo=step.code_dir, base=f"origin/{base}" if code_role else None,
                            head="HEAD")
    problems = [f"{r.path}: {f}" for r in reports for f in r.findings if f.severity == "error"]
    if code_role:
        problems += uncommitted_problems(wd)
    pr_desc = wd / ops.PR_DESCRIPTION
    if not pr_desc.is_file() and not rv:  # a review run keeps the PR description unless it changes
        problems.append(f"{ops.PR_DESCRIPTION} is missing")
    if rv:
        problems += review.check_replies(step.cfg, rv, review.read_replies(wd),
                                         review.outputs_changed(wd, rv.get("head_sha", "")), role=step.role)
    if step.rework:
        problems += rework_problems(step, wd)
    open_h = [] if code_role else handoffs.open_for(wd, step.pbi, step.role)
    answers = handoffs.read_answers(wd)
    problems += handoffs.check_answers(step.cfg, open_h, answers)
    if not code_role:
        problems += handoffs.check_new(step.cfg, step.role, handoffs.read_new(wd))
    if problems:
        return needs_human(step, "Exit validators failed:\n- " + "\n- ".join(problems[:30]))
    handoff_ids = record_handoffs(step, rv, answers)

    if not code_role:  # spec roles: the harness commits the outputs, not the agent
        paths = []
        for out in hc.role_outputs(step.cfg, step.role):
            for pat in out.patterns():
                paths += [os.path.relpath(p, wd)
                          for p in glob.glob(str(wd / hc.expand(pat, step.pbi, step.task)))]
        if (wd / handoffs.path(step.pbi)).is_file():
            paths.append(handoffs.path(step.pbi))
        if progress_rows and (wd / progress.path(step.pbi)).is_file():
            # G56: the progress file travels with the role's PR. Only when `harness init` already merged it:
            # a PR that adds it too would conflict with the init PR
            progress.write(wd, step.pbi, progress_rows, hc.workflow_name(step.cfg))
            paths.append(progress.path(step.pbi))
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

    if not open_pr or step.cfg.get("offline"):   # G95: an offline run commits locally: no push, no PR
        step.audit("committed", step="finish", result=branch)
        return {"outcome": "committed", "branch": branch, "cost": cost}

    head = run_git(wd, "rev-parse", "HEAD").strip()
    repo = pr_repo(step)
    a = adapter(step.cfg)
    if not rv or head != rv.get("head_sha"):
        push_branch(step, a, repo, branch)
    pbi_file = wd / ".harness" / "pbi.json"
    title_item = json.loads(pbi_file.read_text()).get("title", "") if pbi_file.is_file() else ""
    t = f" {step.task}" if step.task else ""
    title = f"{step.label()}{t}: {title_item} (#{step.pbi})"[:120]
    if pr_desc.is_file():
        url = a.open_pr(repo, branch, base, title, pr_desc.read_text(encoding="utf-8"))  # updates an open PR
    else:
        url = rv.get("url", "")
    if rv:
        post_replies(step, a, rv, head, handoff_ids)
    if not step.pr_number:
        a.link(step.pbi, url, kind=f"{step.role} PR")
    _set_status(step.cfg, step.pbi, "in_review", step.label())
    merge = auto_merge(step, a, url, wd)
    outcome = "replied" if rv else "pr_opened"
    step.audit(outcome, step="finish", pr_url=url, result="in_review", repo=repo)
    gh_output("outcome", outcome)
    gh_output("pr_url", url)
    return {"outcome": outcome, "branch": branch, "pr_url": url, "cost": cost,
            **({"auto_merge": merge} if merge else {})}


# ---------------------------------------------------------------- progress file (G56)

def init_pbi(cfg: dict, repo: Path, pbi: str, a=None, rows: list[dict] | None = None) -> dict:
    """When a PBI becomes ready: open a small PR that adds specs/<pbi>/progress.md. It does nothing when the
    file is on the default branch or the init branch exists. `repo` is a clone of the specs repo."""
    default = (cfg.get("repos") or {}).get("specs_default_branch", "main")
    branch = f"progress/{pbi}"
    if gitutil.show(repo, f"origin/{default}", progress.path(pbi)) is not None or \
            gitutil.show(repo, "HEAD", progress.path(pbi)) is not None:
        return {"outcome": "exists"}
    if gitutil.git(repo, "branch", "-r", "--list", f"origin/{branch}").strip():
        return {"outcome": "pending", "branch": branch}
    base = f"origin/{default}" if gitutil.git(repo, "rev-parse", "--verify", "-q", f"origin/{default}").strip() else "HEAD"
    run_git(repo, "switch", "-q", "-C", branch, base)
    # rows: the live state, for a PBI that already has work (G60). None: a new PBI, every step waits
    progress.write(repo, pbi, rows or progress.file_rows(cfg, progress.default_rows(cfg, pbi)), hc.workflow_name(cfg))
    run_git(repo, "add", "--", progress.path(pbi))
    run_git(repo, "-c", f"user.name={BOT_NAME}", "-c", f"user.email={BOT_EMAIL}", "commit", "-q",
            "-m", f"docs(specs): add the progress file for PBI #{pbi}", "-m", f"Refs: PBI #{pbi}")
    run_git(repo, "push", "-q", "origin", f"HEAD:refs/heads/{branch}", auth=True)
    a = a or adapter(cfg)
    url = a.open_pr((cfg.get("repos") or {}).get("specs"), branch, default, f"Progress file for PBI #{pbi}",
                    f"Adds `{progress.path(pbi)}`. The harness updates it in each spec PR. It shows where PBI "
                    f"#{pbi} stands in the SDLC workflow. For the live state run `harness status --pbi {pbi}`.")
    return {"outcome": "pr_opened", "branch": branch, "pr_url": url}
