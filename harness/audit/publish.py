#!/usr/bin/env python3
"""Send a run folder to the audit sink (section 11.1, stage 2).

    python harness/audit/publish.py <run_id | run folder> [--dry-run] [--out DIR]

CI (`audit-publish` job) runs it after the agent stops, with its own token
(HARNESS_AUDIT_TOKEN) that can write only to the audit repo. Local runs are
not sent unless you run this command.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import gzip
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import yaml  # noqa: E402

from harness import config as hc  # noqa: E402
from harness.audit import log as alog  # noqa: E402


class PublishError(RuntimeError):
    pass


def find_run_dir(run: str, cfg: dict) -> Path:
    p = Path(run).expanduser()
    if p.is_dir():
        return p
    local = Path(((cfg.get("audit") or {}).get("local") or {}).get("path", "~/.harness/audit/")).expanduser()
    for base in (os.environ.get("HARNESS_AUDIT_ROOT"),
                 os.path.join(os.environ.get("RUNNER_TEMP", ""), "audit") if os.environ.get("RUNNER_TEMP") else None,
                 str(local)):
        if base and (Path(base) / run).is_dir():
            return Path(base) / run
    raise PublishError(f"run folder for '{run}' not found")


def run_date(run_dir: Path) -> dt.date:
    events = run_dir / alog.EVENTS
    if events.is_file():
        for line in events.read_text(encoding="utf-8").splitlines():
            try:
                return dt.date.fromisoformat(json.loads(line)["timestamp"][:10])
            except (ValueError, KeyError, TypeError):
                continue
    return dt.datetime.now(dt.timezone.utc).date()


def summarize(run_dir: Path) -> dict:
    tokens = cost = 0.0
    outcome, prs = None, set()
    events = run_dir / alog.EVENTS
    if events.is_file():
        for line in events.read_text(encoding="utf-8").splitlines():
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            tokens += float(rec.get("tokens") or 0)
            cost += float(rec.get("cost") or 0)
            if rec.get("pr_url"):
                prs.add(rec["pr_url"])
            if rec.get("event") in ("run_finished", "needs_human", "entry_blocked"):
                outcome = rec.get("result") or rec.get("event")
    return {"tokens": int(tokens), "cost": round(cost, 4), "outcome": outcome, "pr_urls": sorted(prs)}


def stage(run_dir: Path, cfg: dict, out_dir: Path) -> tuple[Path, dict]:
    """Build the publish folder: events.jsonl, gate.json, transcript.jsonl.gz, meta.yaml."""
    valid, n, msg, final = alog.verify(run_dir)
    meta_in = alog.read_meta(run_dir)
    pbi = meta_in.get("pbi_id") or "unknown"
    run_id = meta_in.get("run_id") or run_dir.name
    d = run_date(run_dir)
    layout = (cfg.get("audit") or {}).get("layout", "runs/{yyyy}/{mm}/{dd}/pbi-{pbi}/{run_id}/")
    rel = layout.format(yyyy=f"{d.year:04d}", mm=f"{d.month:02d}", dd=f"{d.day:02d}", pbi=pbi, run_id=run_id)
    dest = out_dir / rel
    dest.mkdir(parents=True, exist_ok=False)
    for name in (alog.EVENTS, "gate.json"):
        if (run_dir / name).is_file():
            shutil.copy2(run_dir / name, dest / name)
    tr = run_dir / "transcript.jsonl"
    tcfg = (cfg.get("audit") or {}).get("transcript") or {}
    if tr.is_file() and tcfg.get("keep", True):
        with open(tr, "rb") as src, gzip.open(dest / "transcript.jsonl.gz", "wb") as dst:
            shutil.copyfileobj(src, dst)
    meta = {
        "run_id": run_id,
        "pbi_id": pbi,
        "role": meta_in.get("role"),
        "task": meta_in.get("task"),
        "source": meta_in.get("source"),
        "harness_version": meta_in.get("harness_version") or cfg.get("harness_version"),
        "template_version": meta_in.get("template_version") or cfg.get("template_version"),
        "model": meta_in.get("model"),
        "repos": meta_in.get("repos") or cfg.get("repos"),
        "started": meta_in.get("started"),
        "published": alog.now(),
        "events": n,
        "chain_valid": valid,
        "chain_message": msg,
        "final_hash": final,
        **summarize(run_dir),
    }
    (dest / "meta.yaml").write_text(yaml.safe_dump(meta, sort_keys=False, default_flow_style=False),
                                    encoding="utf-8")
    return Path(rel), meta


def _git(cwd: Path, *args: str, header: str | None = None) -> subprocess.CompletedProcess:
    cmd = ["git"]
    if header:
        cmd += ["-c", f"http.extraheader={header}"]
    return subprocess.run(cmd + list(args), cwd=cwd, capture_output=True, text=True)


def push_git_repo(cfg: dict, staged_root: Path, rel: Path, meta: dict) -> str:
    gcfg = (cfg.get("audit") or {}).get("git_repo") or {}
    repo, branch = gcfg.get("repo"), gcfg.get("branch", "main")
    token = os.environ.get("HARNESS_AUDIT_TOKEN")
    if not repo or "<" in repo:
        raise PublishError("audit.git_repo.repo is not set")
    if not token:
        raise PublishError("HARNESS_AUDIT_TOKEN is not set")
    header = "AUTHORIZATION: basic " + base64.b64encode(f"x-access-token:{token}".encode()).decode()
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    with tempfile.TemporaryDirectory() as tmp:
        clone = Path(tmp) / "audit"
        r = _git(Path(tmp), "clone", "--depth", "1", "--branch", branch, f"{server}/{repo}.git",
                 str(clone), header=header)
        if r.returncode != 0:
            raise PublishError(f"clone of {repo} failed: {alog.redact(r.stderr.strip())}")
        if (clone / rel).exists():
            raise PublishError(f"{rel} already exists in {repo}. The audit repo is append-only")
        shutil.copytree(staged_root / rel, clone / rel)
        _git(clone, "config", "user.name", "harness-audit[bot]")
        _git(clone, "config", "user.email", "harness-audit[bot]@users.noreply.github.com")
        _git(clone, "add", str(rel))
        msg = f"audit: pbi-{meta['pbi_id']} {meta.get('role') or ''} {meta['run_id']}".replace("  ", " ")
        _git(clone, "commit", "-q", "-m", msg)
        for _ in range(5):
            r = _git(clone, "push", "origin", f"HEAD:{branch}", header=header)
            if r.returncode == 0:
                return f"{server}/{repo}/tree/{branch}/{rel.as_posix()}"
            _git(clone, "pull", "--rebase", "--depth", "1", "origin", branch, header=header)
        raise PublishError(f"push to {repo} failed: {alog.redact(r.stderr.strip())}")


def write_ci_outputs(meta: dict, url: str | None) -> None:
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write(f"final_hash={meta['final_hash']}\nchain_valid={str(meta['chain_valid']).lower()}\n")
            if url:
                fh.write(f"audit_url={url}\n")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write("### Audit record\n\n")
            fh.write(f"- Run: `{meta['run_id']}` · events: {meta['events']} · "
                     f"chain: {'valid' if meta['chain_valid'] else 'BROKEN'}\n")
            fh.write(f"- Final hash: `{meta['final_hash']}`\n")
            if url:
                fh.write(f"- Run folder: {url}\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("run", help="run ID or run folder")
    ap.add_argument("--repo", default=".", help="repo with harness-overrides.yaml")
    ap.add_argument("--dry-run", action="store_true", help="stage only, do not push")
    ap.add_argument("--out", help="stage into this folder (default: temp)")
    args = ap.parse_args(argv)
    cfg = hc.load_config(args.repo)
    try:
        run_dir = find_run_dir(args.run, cfg)
        out = Path(args.out) if args.out else Path(tempfile.mkdtemp(prefix="audit-"))
        rel, meta = stage(run_dir, cfg, out)
        print(f"staged {out / rel}")
        print(f"chain: {'valid' if meta['chain_valid'] else 'BROKEN: ' + meta['chain_message']}  "
              f"final hash: {meta['final_hash']}")
        url = None
        if not args.dry_run:
            sink = (cfg.get("audit") or {}).get("sink", "git-repo")
            if sink != "git-repo":
                raise PublishError(f"sink '{sink}' is not built yet (D28). Use git-repo")
            url = push_git_repo(cfg, out, rel, meta)
            print(f"published {url}")
        write_ci_outputs(meta, url)
        return 0 if meta["chain_valid"] else 1
    except PublishError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
