"""Gate operations that are not E1–E8: exit gate, stamp, stale, next, scope."""
from __future__ import annotations

import fnmatch
import glob
import re
from dataclasses import dataclass, field
from pathlib import Path

from harness import config as hc
from harness.handoffs import ANSWERS_FILE as HANDOFF_ANSWERS
from harness.handoffs import NEW_FILE as HANDOFF_NEW
from harness.handoffs import FILE as HANDOFFS_FILE
from harness.progress import FILE as PROGRESS_FILE
from harness.review import REPLIES_FILE
from harness import frontmatter as fm
from harness import gitutil
from harness import markdown as md
from harness import validators as v

PR_DESCRIPTION = ".harness/pr-description.md"   # agent writes it, never committed
AGENT_FILES = (PR_DESCRIPTION, REPLIES_FILE, HANDOFF_ANSWERS, HANDOFF_NEW)   # harness files the agent writes (never committed)
SPEC_BRANCH_RE = re.compile(r"spec/(?P<pbi>[\w.-]+)/(?P<role>[\w-]+)")
FEATURE_BRANCH_RE = re.compile(r"feature/(?P<pbi>[\w.]+)-(?P<task>T-?\d+)")


def owners_of_changes(cfg: dict, changed: list[str], repo: Path | None = None) -> set[tuple[str, str]]:
    """(pbi, role) for each changed spec file, from the output patterns of the roles of that PBI's workflow.
    G76: `specs/_project/adr/*.md` is also an output of the per-PBI `adr` step; under `_project` it belongs to the
    project workflow (architecture), not to a role the project workflow does not have."""
    pairs: set[tuple[str, str]] = set()
    per_pbi: dict[str, dict | None] = {}
    for f in changed:
        m = re.match(r"specs/([^/]+)/", f)
        if not m:
            continue
        pbi = m.group(1)
        if pbi not in per_pbi:
            try:
                per_pbi[pbi] = hc.for_pbi(cfg, pbi, repo=repo)
            except hc.ConfigError:
                per_pbi[pbi] = None
        pcfg = per_pbi[pbi]
        if pcfg is None:
            continue
        for role in hc.roles(pcfg):
            for out in hc.role_outputs(pcfg, role):
                if out.repo == "specs" and any(
                        fnmatch.fnmatch(f, hc.expand(p, pbi, "*")) for p in out.patterns()):
                    pairs.add((pbi, role))
    return pairs


# ---------------------------------------------------------------- exit gate

@dataclass
class OutputReport:
    path: str
    findings: list[v.Finding] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not v.has_errors(self.findings)


def exit_gate(cfg: dict, role: str, pbi, repo: Path, task=None, code_repo: Path | None = None,
              base: str | None = None, head: str | None = None, today=None,
              branch: str | None = None) -> list[OutputReport]:
    """Run exactly the validators listed for each output (section 6). A missing
    output that is not optional fails."""
    reports: list[OutputReport] = []
    for out in hc.role_outputs(cfg, role):
        root = Path(code_repo or repo) if out.repo == "code" else Path(repo)
        if out.paths:  # code output: commits, lint, tests run once for the repo
            if out.validators:
                ctx = v.Context(cfg=cfg, role=role, pbi=str(pbi), task=task, repo_dir=root,
                                code_repo=root, base=base, head=head, branch=branch,
                                **({"today": today} if today else {}))
                reports.append(OutputReport(f"{out.repo}:{','.join(out.paths)}",
                                            v.run(out.validators, ctx)))
            continue
        pattern = hc.expand(out.path, pbi, task)
        matches = sorted(glob.glob(str(root / pattern)))
        if not matches:
            if not out.optional:
                reports.append(OutputReport(pattern, [v.Finding("exit", "required output is missing")]))
            continue
        if out.kind == "diagram" or not out.validators:
            continue
        for path in matches:
            p = Path(path)
            ctx = v.Context(cfg=cfg, path=p, text=p.read_text(encoding="utf-8"),
                            template=out.template, role=role, pbi=str(pbi), task=task,
                            repo_dir=root, code_repo=code_repo, base=base, head=head, branch=branch,
                            **({"today": today} if today else {}))
            reports.append(OutputReport(str(p.relative_to(root)), v.run(out.validators, ctx)))
    return reports


# ---------------------------------------------------------------- stamp (P13, P14)

_ACTION_LINE = re.compile(r"^\s*[*_]*Reviewer action:?[*_]*:?")


def mark_choice(body: str, qid: str, value: str) -> str:
    """G45: the question's `Reviewer action:` line gets the same value as `decisions`, so the text
    and `decisions` say the same. `Default used:` stays: it records the agent's default, which the
    reviewer's choice overrides but does not change."""
    lines, inside = body.split("\n"), False
    for i, line in enumerate(lines):
        m = md.QUESTION_RE.match(line)
        if m:
            inside = fm.normalize_qid(m.group(1).replace("-", "")) == qid
            continue
        if md.HEADING_RE.match(line):
            inside = False
        elif inside and _ACTION_LINE.match(line):
            lines[i] = f"Reviewer action: {value}"   # the same value as in decisions
    return "\n".join(lines)


def stamp(cfg: dict, role: str, pbi, work_dir: Path, specs_repo: Path, specs_ref: str,
          task=None, status: str = "approved", chosen: list[dict] | None = None,
          pr=None) -> list[str]:
    """Write the harness-owned front matter into each output: artifact, pbi,
    status, harness_version, upstream SHAs of the role's inputs, the reviewers' choices
    (`chosen`, from review.reviewer_decisions, G38) and default decisions for questions
    that have none. The agent does not write these."""
    upstream = {}
    for inp in hc.role_inputs(cfg, role):
        if inp.kind != "file":
            continue
        sha = gitutil.blob_sha(specs_repo, specs_ref, hc.spec_path(pbi, inp.name))
        if sha:
            upstream[inp.name] = sha
    changed = []
    for out in hc.role_outputs(cfg, role):
        if not out.path or not out.template or out.kind == "diagram":
            continue
        for path in sorted(glob.glob(str(work_dir / hc.expand(out.path, pbi, task)))):
            p = Path(path)
            text = p.read_text(encoding="utf-8")
            try:
                data, body = fm.split(text)
            except fm.FrontMatterError:
                data, body = None, text
            data = dict(data or {})
            decisions = dict(data.get("decisions") or {})
            rel = p.relative_to(work_dir).as_posix()
            options = {fm.normalize_qid(q.qid): q.options for q in md.questions(body)}
            for c in chosen or []:
                if c.get("path") not in (None, rel) or c["option"] not in options.get(c["qid"], []):
                    continue
                where = f", PR #{pr}" if pr else ""
                value = f"{c['option']} (reviewer {c['author']}{where})"
                if any(fm.normalize_qid(str(k)) == c["qid"] for k in decisions):  # keep its place (G39)
                    decisions = {(c["qid"] if fm.normalize_qid(str(k)) == c["qid"] else k):
                                 (value if fm.normalize_qid(str(k)) == c["qid"] else v)
                                 for k, v in decisions.items()}
                else:
                    decisions[c["qid"]] = value
            for q in md.questions(body):
                if fm.decision_value(decisions, q.qid) is None and q.default:
                    decisions[fm.normalize_qid(q.qid)] = f"{q.default} (default)"
            for q in md.questions(body):   # G45, G46: every stamp, also for choices of earlier runs
                value = fm.decision_value(decisions, q.qid)
                if value and not value.endswith("(default)"):
                    body = mark_choice(body, fm.normalize_qid(q.qid), value)
            new = {
                "artifact": out.template,
                "pbi": int(pbi) if str(pbi).isdigit() else pbi,
                "status": status,
                "harness_version": cfg.get("harness_version"),
                "template_version": cfg.get("template_version"),
                "upstream": upstream,
                "decisions": decisions,
            }
            if task:
                new["task"] = task
            for key, value in data.items():
                if key not in new:
                    new[key] = value
            result = fm.dump(new, body)
            if result != text:
                p.write_text(result, encoding="utf-8")
                changed.append(str(p))
    return changed


# ---------------------------------------------------------------- stale propagation (D11, D25)

def stale(cfg: dict, repo: Path, pbi, ref: str, write: bool = False) -> list[str]:
    """Artifacts of a PBI whose upstream SHA no longer matches, and everything
    downstream of them. With write=True, set `status: stale` in the working tree."""
    prefix = f"specs/{pbi}/"
    files = [f for f in gitutil.ls_tree(repo, ref, prefix) if f.endswith(".md")]
    fronts: dict[str, dict] = {}
    for f in files:
        try:
            fronts[f[len(prefix):]] = fm.parse(gitutil.show(repo, ref, f) or "")
        except fm.FrontMatterError:
            continue
    stale_set: set[str] = set()
    for name, data in fronts.items():
        for up, sha in (data.get("upstream") or {}).items():
            current = gitutil.blob_sha(repo, ref, hc.spec_path(pbi, up))   # `project:<file>` is in specs/_project/
            if current is None or not current.startswith(str(sha)):
                stale_set.add(name)
    changed = True
    while changed:  # follow the upstream links downstream
        changed = False
        for name, data in fronts.items():
            if name not in stale_set and any(up in stale_set for up in (data.get("upstream") or {})):
                stale_set.add(name)
                changed = True
    result = sorted(n for n in stale_set if fronts[n].get("status") != "stale")
    if write:
        for name in result:
            p = repo / prefix / name
            p.write_text(fm.update(p.read_text(encoding="utf-8"), status="stale"), encoding="utf-8")
    return result


# ---------------------------------------------------------------- next roles (D2)

def next_roles(cfg: dict, repo: Path, pbi, ref: str, changed: list[str]) -> list[dict]:
    """Roles whose inputs include a changed file. Per-task roles get one entry per task."""
    names = {Path(c).name for c in changed if c.startswith(f"specs/{pbi}/")}
    out: list[dict] = []
    for role in hc.roles(cfg):
        inputs = hc.role_inputs(cfg, role)
        hit = any((i.kind == "file" and i.name in names)
                  or (i.kind == "join" and hc.join_source(i) in names) for i in inputs)
        if not hit:
            continue
        if hc.role_cfg(cfg, role).get("per") == "task":
            plan = gitutil.show(repo, ref, hc.spec_path(pbi, "plan.md")) or ""
            for task in sorted(md.defined_ids(fm.body(plan), "T")):
                out.append({"role": role, "pbi": str(pbi), "task": task})
        else:
            out.append({"role": role, "pbi": str(pbi), "task": ""})
    return out


# ---------------------------------------------------------------- scope (P1)

def scope(cfg: dict, role: str, pbi, repo: Path, base: str, head: str = "HEAD",
          task=None) -> list[str]:
    """Files changed in base...head that the role may not write."""
    out = gitutil.git(repo, "diff", "--name-only", f"{base}...{head}")
    bad = []
    for f in out.splitlines():
        if not f or f in AGENT_FILES or f in (HANDOFFS_FILE.format(pbi=pbi), PROGRESS_FILE.format(pbi=pbi)):
            # the harness writes handoffs.md and progress.md
            continue
        if not hc.allowed_write(cfg, role, f, pbi, task):
            bad.append(f)
    return bad


# ---------------------------------------------------------------- entry gate (E1–E8)

def entry_gate(cfg: dict, role: str, pbi, repo: Path, ref: str, task=None,
               code_repo: Path | None = None, offline: bool = False, github=None) -> dict:
    """Run E1–E8 and return the report. `gate.py entry` and the runner both call this."""
    import datetime as dt
    import os

    from harness.gates.checks import ALL
    from harness.gates.context import FAIL, PASS, SKIPPED, CheckResult, GateContext

    offline = offline or github is None
    ctx = GateContext(cfg=cfg, role=role, pbi=str(pbi), repo=Path(repo).resolve(), ref=ref, task=task,
                      code_repo=Path(code_repo).resolve() if code_repo else None,
                      offline=offline, github=github)
    results = []
    for check in ALL:
        try:
            results.append(check.run(ctx))
        except Exception as exc:  # a crashed check is a failed check, never a pass
            results.append(CheckResult(check.ID, check.NAME, FAIL, f"check crashed: {exc}"))

    if results[0].status == FAIL:  # E1: the file checks had nothing to read
        for r in results[1:]:
            if r.id in ("E2", "E4", "E5", "E6") and r.status == PASS and r.applicable:
                r.status, r.detail = SKIPPED, "not checked: inputs missing (E1)"

    failed = [r for r in results if r.status == FAIL]
    skipped = [r for r in results if r.status == SKIPPED]
    return {
        "role": role, "pbi": str(pbi), "task": task, "ref": ctx.ref,
        "result": "NOT READY" if failed else ("PASS (partial)" if skipped else "READY"),
        "ready": not failed, "partial": bool(skipped) and not failed,
        "offline": offline, "stuck": any(r.stuck for r in failed),
        "harness_version": cfg.get("harness_version"),
        "timestamp": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": "ci" if os.environ.get("GITHUB_ACTIONS") else "local",
        "checks": [r.as_dict() for r in results],
    }


def audit_gate(audit_dir: Path, report: dict) -> None:
    """Write gate.json and one audit event into the run folder."""
    import json

    from harness.audit import log as alog
    audit_dir = Path(audit_dir)
    audit_dir.mkdir(parents=True, exist_ok=True)
    (audit_dir / "gate.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    alog.append(audit_dir, {
        "event": "entry_passed" if report["ready"] else "entry_blocked",
        "role": report["role"], "pbi_id": report["pbi"], "step": "entry_gate",
        "result": report["result"],
        "failed": [c["id"] for c in report["checks"] if c["status"] == "FAIL"],
    })


def format_gate(report: dict) -> str:
    title = f"Entry gate: role={report['role']} pbi={report['pbi']}" + \
        (f" task={report['task']}" if report.get("task") else "")
    lines = [f"{title:<50}result: {report['result']}"]
    for c in report["checks"]:
        d = c["detail"]
        detail = f"  {d}" if d and c["applicable"] else (f"  ({d})" if d else "")
        lines.append(f"{c['id']} {c['name']:<22} {c['status']:<7}{detail}")
    return "\n".join(lines)
