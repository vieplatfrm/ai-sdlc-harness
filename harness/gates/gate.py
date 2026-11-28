#!/usr/bin/env python3
"""Harness gate CLI. CI and humans run the same code (section 2.2).

    python harness/gates/gate.py entry  --role sa --pbi 123 [--offline] [--json]
    python harness/gates/gate.py exit   --role sa --pbi 123 [--json]
    python harness/gates/gate.py pr     --file .harness/pr-description.md
    python harness/gates/gate.py scope  --role sa --pbi 123 --base origin/main
    python harness/gates/gate.py stamp  --role sa --pbi 123
    python harness/gates/gate.py stale  --pbi 123 [--write]
    python harness/gates/gate.py next   --pbi 123 --changed specs/123/plan.md
    python harness/gates/gate.py config-check
    python harness/gates/gate.py doctor

Exit codes: 0 ready / pass, 1 not ready / fail, 2 config or usage error.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness import config as hc  # noqa: E402
from harness import gitutil  # noqa: E402
from harness import validators as v  # noqa: E402
from harness.gates import ops  # noqa: E402
from harness.gates.context import FAIL, PASS, SKIPPED, GateContext  # noqa: E402

EXIT_OK, EXIT_NOT_READY, EXIT_USAGE = 0, 1, 2


class UsageError(Exception):
    pass


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load(args) -> dict:
    cfg = hc.load_config(args.repo)
    errors = hc.check_config(cfg)
    if errors:
        raise hc.ConfigError("config check failed:\n  " + "\n  ".join(errors))
    if getattr(args, "role", None):
        hc.role_cfg(cfg, args.role)
    return cfg


def _ref(args, cfg) -> str:
    repo = Path(args.repo)
    ref = args.ref or gitutil.default_branch(repo, (cfg.get("repos") or {}).get("specs_default_branch", "main"))
    return gitutil.resolve_ref(repo, ref)


def _github(args):
    if getattr(args, "offline", False):
        return None
    from harness.gates.github_client import GitHub
    return GitHub.from_env()


# ---------------------------------------------------------------- entry

def cmd_entry(args) -> int:
    from harness.gates.checks import ALL

    cfg = _load(args)
    gh = _github(args)
    offline = args.offline or gh is None
    ctx = GateContext(cfg=cfg, role=args.role, pbi=str(args.pbi), repo=Path(args.repo).resolve(),
                      ref=_ref(args, cfg), task=args.task,
                      code_repo=Path(args.code_repo).resolve() if args.code_repo else None,
                      offline=offline, github=gh)
    results = []
    for check in ALL:
        try:
            results.append(check.run(ctx))
        except Exception as exc:  # a crashed check is a failed check, never a pass
            from harness.gates.context import CheckResult
            results.append(CheckResult(check.ID, check.NAME, FAIL, f"check crashed: {exc}"))

    if results[0].status == FAIL:  # E1: the file checks had nothing to read
        for r in results[1:]:
            if r.id in ("E2", "E4", "E5", "E6") and r.status == PASS and r.applicable:
                r.status, r.detail = SKIPPED, "not checked: inputs missing (E1)"

    failed = [r for r in results if r.status == FAIL]
    skipped = [r for r in results if r.status == SKIPPED]
    result = "NOT READY" if failed else ("PASS (partial)" if skipped else "READY")
    report = {
        "role": args.role, "pbi": str(args.pbi), "task": args.task, "ref": ctx.ref,
        "result": result, "ready": not failed, "partial": bool(skipped) and not failed,
        "offline": offline, "stuck": any(r.stuck for r in failed),
        "harness_version": cfg.get("harness_version"), "timestamp": _now(),
        "source": "ci" if os.environ.get("GITHUB_ACTIONS") else "local",
        "checks": [r.as_dict() for r in results],
    }
    if args.audit_dir:
        _audit_gate(Path(args.audit_dir), report)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        title = f"Entry gate: role={args.role} pbi={args.pbi}" + (f" task={args.task}" if args.task else "")
        print(f"{title:<50}result: {result}")
        for r in results:
            detail = f"  {r.detail}" if r.detail and r.applicable else (f"  ({r.detail})" if r.detail else "")
            print(f"{r.id} {r.name:<22} {r.status:<7}{detail}")
    return EXIT_NOT_READY if failed else EXIT_OK


def _audit_gate(audit_dir: Path, report: dict) -> None:
    from harness.audit import log as alog
    audit_dir.mkdir(parents=True, exist_ok=True)
    (audit_dir / "gate.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    alog.append(audit_dir, {
        "event": "entry_passed" if report["ready"] else "entry_blocked",
        "role": report["role"], "pbi_id": report["pbi"], "step": "entry_gate",
        "result": report["result"],
        "failed": [c["id"] for c in report["checks"] if c["status"] == FAIL],
    })


# ---------------------------------------------------------------- exit

def _print_findings(reports, as_json: bool) -> int:
    failed = any(not r.ok for r in reports)
    if as_json:
        print(json.dumps({
            "result": "FAIL" if failed else "PASS",
            "outputs": [{"path": r.path, "ok": r.ok, "findings": [f.as_dict() for f in r.findings]}
                        for r in reports],
        }, indent=2))
    else:
        for r in reports:
            print(f"{'PASS' if r.ok else 'FAIL'}  {r.path}")
            for f in r.findings:
                print(f"      {f}")
        print("result:", "FAIL" if failed else "PASS")
    return EXIT_NOT_READY if failed else EXIT_OK


def cmd_exit(args) -> int:
    cfg = _load(args)
    today = dt.date.fromisoformat(args.today) if args.today else None
    reports = ops.exit_gate(cfg, args.role, args.pbi, Path(args.repo).resolve(), task=args.task,
                            code_repo=Path(args.code_repo).resolve() if args.code_repo else None,
                            base=args.base, head=args.head, today=today)
    return _print_findings(reports, args.json)


def cmd_pr(args) -> int:
    cfg = _load(args)
    p = Path(args.file)
    if not p.is_file():
        raise UsageError(f"{p} not found")
    ctx = v.Context(cfg=cfg, path=p, text=p.read_text(encoding="utf-8"))
    return _print_findings([ops.OutputReport(str(p), v.run(["pr"], ctx))], args.json)


def cmd_validate(args) -> int:
    """Run named validators on one file (for ad-hoc and CI use)."""
    cfg = _load(args)
    p = Path(args.file)
    ctx = v.Context(cfg=cfg, path=p, text=p.read_text(encoding="utf-8"), template=args.template,
                    pbi=args.pbi)
    return _print_findings([ops.OutputReport(str(p), v.run(args.validators.split(","), ctx))], args.json)


# ---------------------------------------------------------------- helpers

def cmd_scope(args) -> int:
    cfg = _load(args)
    bad = ops.scope(cfg, args.role, args.pbi, Path(args.repo), args.base, args.head, args.task)
    if bad:
        print(f"FAIL  role {args.role} may not change:")
        for f in bad:
            print(f"      {f}")
        return EXIT_NOT_READY
    print(f"PASS  all changed files are outputs of role {args.role}")
    return EXIT_OK


def cmd_stamp(args) -> int:
    cfg = _load(args)
    specs = Path(args.specs_repo or args.repo).resolve()
    ref = args.ref or gitutil.default_branch(specs, (cfg.get("repos") or {}).get("specs_default_branch", "main"))
    changed = ops.stamp(cfg, args.role, args.pbi, Path(args.dir or args.repo).resolve(), specs,
                        gitutil.resolve_ref(specs, ref), task=args.task, status=args.status)
    for c in changed:
        print(f"stamped {c}")
    return EXIT_OK


def cmd_stale(args) -> int:
    cfg = _load(args)
    result = ops.stale(cfg, Path(args.repo).resolve(), args.pbi, _ref(args, cfg), write=args.write)
    if args.json:
        print(json.dumps({"stale": result}))
    else:
        print("\n".join(f"stale: specs/{args.pbi}/{n}" for n in result) or "nothing is stale")
    return EXIT_OK


def cmd_next(args) -> int:
    cfg = _load(args)
    result = ops.next_roles(cfg, Path(args.repo).resolve(), args.pbi, _ref(args, cfg), args.changed)
    print(json.dumps(result))
    return EXIT_OK


def cmd_ci(args) -> int:
    """CI on every PR (section 9): run all validators again. Stops what got past the hooks."""
    cfg = _load(args)
    repo = Path(args.repo).resolve()
    changed = [f for f in gitutil.git(repo, "diff", "--name-only", f"{args.base}...{args.head}").splitlines() if f]
    branch = args.branch or ""
    reports: list[ops.OutputReport] = []
    failed = False

    def fail(msg: str) -> None:
        nonlocal failed
        failed = True
        print(f"FAIL  {msg}")

    if args.kind == "specs":
        pairs = ops.owners_of_changes(cfg, changed)
        m = ops.SPEC_BRANCH_RE.fullmatch(branch)
        if m:
            pbi, role = m.group("pbi"), m.group("role")
            for f in ops.scope(cfg, role, pbi, repo, args.base, args.head):
                fail(f"P1: role {role} may not change {f}")
            pairs.add((pbi, role))
        for pbi, role in sorted(pairs):
            print(f"--- exit validators: role={role} pbi={pbi}")
            reports += ops.exit_gate(cfg, role, pbi, repo)
        if args.event == "pull_request":
            for f in changed:
                if f.startswith("specs/") and f.endswith(".md") and (repo / f).is_file():
                    from harness import frontmatter as fm
                    try:
                        status = (fm.parse((repo / f).read_text(encoding="utf-8")) or {}).get("status")
                    except fm.FrontMatterError as exc:
                        fail(f"{f}: {exc}")
                        continue
                    if status == "draft":
                        fail(f"{f}: status is draft. A draft cannot merge")
    else:
        m = ops.FEATURE_BRANCH_RE.fullmatch(branch)
        if m:
            reports += ops.exit_gate(cfg, "dev", m.group("pbi"), repo, task=m.group("task"),
                                     code_repo=repo, base=args.base, head=args.head)
        else:
            ctx = v.Context(cfg=cfg, repo_dir=repo, code_repo=repo)
            reports.append(ops.OutputReport("code:lint+tests", v.run(["lint", "tests"], ctx)))

    harness_branch = ops.SPEC_BRANCH_RE.fullmatch(branch) or ops.FEATURE_BRANCH_RE.fullmatch(branch)
    if args.pr_body_file and harness_branch:
        p = Path(args.pr_body_file)
        ctx = v.Context(cfg=cfg, path=p, text=p.read_text(encoding="utf-8"))
        reports.append(ops.OutputReport("PR description", v.run(["pr"], ctx)))
    code = _print_findings(reports, args.json)
    return EXIT_NOT_READY if failed or code else EXIT_OK


def cmd_config_check(args) -> int:
    cfg = hc.load_config(args.repo)
    errors = hc.check_config(cfg)
    for e in errors:
        print(f"FAIL  {e}")
    if not errors:
        print(f"PASS  config is valid ({len(hc.roles(cfg))} roles)")
    return EXIT_USAGE if errors else EXIT_OK


def cmd_doctor(args) -> int:
    from harness.gates import doctor
    cfg = hc.load_config(args.repo)
    rows = doctor.run(cfg, _github(args))
    for name, status, detail in rows:
        print(f"{status:<5} {name:<14} {detail}")
    return EXIT_NOT_READY if any(s == "FAIL" for _, s, _ in rows) else EXIT_OK


# ---------------------------------------------------------------- argparse

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gate.py", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, role=True, pbi=True):
        sp.add_argument("--repo", default=".", help="specs repo folder (default: .)")
        sp.add_argument("--json", action="store_true")
        if role:
            sp.add_argument("--role", required=True)
        if pbi:
            sp.add_argument("--pbi", required=True)
        return sp

    sp = common(sub.add_parser("entry", help="entry gate E1-E8"))
    sp.add_argument("--task")
    sp.add_argument("--ref", help="branch to check (default: the default branch)")
    sp.add_argument("--code-repo")
    sp.add_argument("--offline", action="store_true")
    sp.add_argument("--audit-dir", help="write gate.json and an audit event here")
    sp.set_defaults(fn=cmd_entry)

    sp = common(sub.add_parser("exit", help="exit validators for the role outputs"))
    sp.add_argument("--task")
    sp.add_argument("--code-repo")
    sp.add_argument("--base")
    sp.add_argument("--head")
    sp.add_argument("--today", help="YYYY-MM-DD, for budget enforcement tests")
    sp.set_defaults(fn=cmd_exit)

    sp = common(sub.add_parser("pr", help="validate a PR description"), role=False, pbi=False)
    sp.add_argument("--file", required=True)
    sp.set_defaults(fn=cmd_pr)

    sp = common(sub.add_parser("validate", help="run named validators on one file"), role=False, pbi=False)
    sp.add_argument("--file", required=True)
    sp.add_argument("--validators", required=True)
    sp.add_argument("--template")
    sp.add_argument("--pbi")
    sp.set_defaults(fn=cmd_validate)

    sp = common(sub.add_parser("scope", help="P1: PR changes only the role's files"))
    sp.add_argument("--base", required=True)
    sp.add_argument("--head", default="HEAD")
    sp.add_argument("--task")
    sp.set_defaults(fn=cmd_scope)

    sp = common(sub.add_parser("stamp", help="write harness front matter into outputs"))
    sp.add_argument("--task")
    sp.add_argument("--dir", help="folder that holds the outputs (default: --repo)")
    sp.add_argument("--specs-repo", help="specs repo to read upstream SHAs from")
    sp.add_argument("--ref")
    sp.add_argument("--status", default="approved", choices=["draft", "approved"])
    sp.set_defaults(fn=cmd_stamp)

    sp = common(sub.add_parser("stale", help="find (and mark) stale downstream artifacts"), role=False)
    sp.add_argument("--ref")
    sp.add_argument("--write", action="store_true")
    sp.set_defaults(fn=cmd_stale)

    sp = common(sub.add_parser("next", help="roles to run after a merge"), role=False)
    sp.add_argument("--ref")
    sp.add_argument("--changed", nargs="+", required=True)
    sp.set_defaults(fn=cmd_next)

    sp = common(sub.add_parser("ci", help="all validators for a PR or push (validate.yml)"),
                role=False, pbi=False)
    sp.add_argument("--kind", required=True, choices=["specs", "code"])
    sp.add_argument("--base", required=True)
    sp.add_argument("--head", default="HEAD")
    sp.add_argument("--branch", help="PR head branch (spec/<pbi>/<role> or feature/<pbi>-<task>)")
    sp.add_argument("--event", default="pull_request", choices=["pull_request", "push"])
    sp.add_argument("--pr-body-file")
    sp.set_defaults(fn=cmd_ci)

    sp = common(sub.add_parser("config-check", help="check harness.yaml + overrides"), role=False, pbi=False)
    sp.set_defaults(fn=cmd_config_check)

    sp = common(sub.add_parser("doctor", help="check the GitHub setup"), role=False, pbi=False)
    sp.add_argument("--offline", action="store_true", help=argparse.SUPPRESS)
    sp.set_defaults(fn=cmd_doctor)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except (hc.ConfigError, UsageError, gitutil.GitError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
