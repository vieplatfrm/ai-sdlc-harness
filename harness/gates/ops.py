"""Gate operations that are not E1–E8: exit gate, stamp, stale, next, scope."""
from __future__ import annotations

import fnmatch
import glob
import re
from dataclasses import dataclass, field
from pathlib import Path

from harness import config as hc
from harness import frontmatter as fm
from harness import gitutil
from harness import markdown as md
from harness import validators as v

PR_DESCRIPTION = ".harness/pr-description.md"   # agent writes it, never committed
SPEC_BRANCH_RE = re.compile(r"spec/(?P<pbi>[\w.-]+)/(?P<role>[\w-]+)")
FEATURE_BRANCH_RE = re.compile(r"feature/(?P<pbi>[\w.]+)-(?P<task>T-?\d+)")


def owners_of_changes(cfg: dict, changed: list[str]) -> set[tuple[str, str]]:
    """(pbi, role) for each changed spec file, from the roles' output patterns."""
    pairs: set[tuple[str, str]] = set()
    for f in changed:
        m = re.match(r"specs/([^/]+)/", f)
        if not m:
            continue
        pbi = m.group(1)
        for role in hc.roles(cfg):
            for out in hc.role_outputs(cfg, role):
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
              base: str | None = None, head: str | None = None, today=None) -> list[OutputReport]:
    """Run exactly the validators listed for each output (section 6). A missing
    output that is not optional fails."""
    reports: list[OutputReport] = []
    for out in hc.role_outputs(cfg, role):
        root = Path(code_repo or repo) if out.repo == "code" else Path(repo)
        if out.paths:  # code output: commits, lint, tests run once for the repo
            if out.validators:
                ctx = v.Context(cfg=cfg, role=role, pbi=str(pbi), task=task, repo_dir=root,
                                code_repo=root, base=base, head=head,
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
                            repo_dir=root, code_repo=code_repo, base=base, head=head,
                            **({"today": today} if today else {}))
            reports.append(OutputReport(str(p.relative_to(root)), v.run(out.validators, ctx)))
    return reports


# ---------------------------------------------------------------- stamp (P13, P14)

def stamp(cfg: dict, role: str, pbi, work_dir: Path, specs_repo: Path, specs_ref: str,
          task=None, status: str = "approved") -> list[str]:
    """Write the harness-owned front matter into each output: artifact, pbi,
    status, harness_version, upstream SHAs of the role's inputs, and default
    decisions for questions that have none. The agent does not write these."""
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
            for q in md.questions(body):
                if fm.decision_value(decisions, q.qid) is None and q.default:
                    decisions[fm.normalize_qid(q.qid)] = f"{q.default} (default)"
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
            current = gitutil.blob_sha(repo, ref, prefix + up)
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
        if not f or fnmatch.fnmatch(f, PR_DESCRIPTION):
            continue
        if not hc.allowed_write(cfg, role, f, pbi, task):
            bad.append(f)
    return bad
