"""Shared helpers for the hook scripts.

The run is described by environment variables that run-role.yml sets:

    HARNESS_ROLE        po | ba | sa | tl | qe1 | dev | qe2   (unset = human session)
    HARNESS_PBI         PBI ID
    HARNESS_TASK        task ID for per-task roles (dev)
    HARNESS_RUN_ID      run ID (created at SessionStart if unset)
    HARNESS_AUDIT_DIR   run folder, outside the workspace ($RUNNER_TEMP/audit/<run_id>)
    HARNESS_SPECS_DIR   specs repo working copy
    HARNESS_CODE_DIR    code repo working copy (dev, qe2)
    HARNESS_BASE        base ref for commit checks (dev)
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness import config as hc  # noqa: E402
from harness.audit import log as alog  # noqa: E402

STATE_FILE = "state.json"


@dataclass
class Run:
    role: str | None
    pbi: str | None
    task: str | None
    run_id: str
    audit_dir: Path
    specs_dir: Path | None
    code_dir: Path | None
    cwd: Path

    @property
    def governed(self) -> bool:
        """True for an agent run of a role. False for a human session."""
        return bool(self.role)

    def is_code_role(self) -> bool:
        """True for a role that writes the code repo (dev, or any role with a `repo: code` output)."""
        if not self.role:
            return False
        try:
            return hc.is_code_role(load_cfg(self), self.role)
        except Exception:  # a broken config must not hide the guard: keep the original rule
            return self.role == "dev"

    def work_root(self) -> Path:
        return self.code_dir if self.is_code_role() and self.code_dir else (self.specs_dir or self.cwd)


def read_input() -> dict:
    try:
        return json.load(sys.stdin)
    except ValueError:
        return {}


def _local_root(cfg: dict | None = None) -> Path:
    path = (((cfg or {}).get("audit") or {}).get("local") or {}).get("path", "~/.harness/audit/")
    return Path(path).expanduser()


def current_run(data: dict | None = None, create: bool = False) -> Run:
    data = data or {}
    env = os.environ
    cwd = Path(data.get("cwd") or env.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    run_id = env.get("HARNESS_RUN_ID")
    audit_dir = Path(env["HARNESS_AUDIT_DIR"]) if env.get("HARNESS_AUDIT_DIR") else None
    if audit_dir is None:
        # Local session: one run folder per Claude Code session.
        sid = data.get("session_id") or "nosession"
        pointer = _local_root() / "sessions" / f"{sid}.json"
        if pointer.is_file():
            run_id = run_id or json.loads(pointer.read_text())["run_id"]
        elif create:
            run_id = run_id or alog.new_run_id()
            pointer.parent.mkdir(parents=True, exist_ok=True)
            pointer.write_text(json.dumps({"run_id": run_id}))
        run_id = run_id or alog.new_run_id()
        audit_dir = _local_root() / run_id
    run_id = run_id or audit_dir.name
    return Run(
        role=env.get("HARNESS_ROLE") or None,
        pbi=env.get("HARNESS_PBI") or None,
        task=env.get("HARNESS_TASK") or None,
        run_id=run_id,
        audit_dir=audit_dir,
        specs_dir=Path(env["HARNESS_SPECS_DIR"]).resolve() if env.get("HARNESS_SPECS_DIR") else None,
        code_dir=Path(env["HARNESS_CODE_DIR"]).resolve() if env.get("HARNESS_CODE_DIR") else None,
        cwd=cwd.resolve(),
    )


def load_cfg(run: Run) -> dict:
    cfg = hc.load_config(run.specs_dir or run.cwd, code_dir=run.code_dir)
    return hc.for_pbi(cfg, run.pbi, repo=run.specs_dir or run.cwd) if run.pbi else cfg   # HARNESS_WORKFLOW names it


def input_hash(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def log(run: Run, event: str, **fields) -> None:
    """Never let audit logging crash a hook silently: report on stderr."""
    try:
        alog.append(run.audit_dir, {"event": event, "role": run.role, "pbi_id": run.pbi, **fields})
    except OSError as exc:
        print(f"harness audit: cannot write log: {exc}", file=sys.stderr)


def read_state(run: Run) -> dict:
    p = run.audit_dir / STATE_FILE
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {}


def write_state(run: Run, state: dict) -> None:
    run.audit_dir.mkdir(parents=True, exist_ok=True)
    (run.audit_dir / STATE_FILE).write_text(json.dumps(state))


def emit(obj: dict) -> None:
    print(json.dumps(obj))


def truncate(text, limit: int = 4000) -> str:
    s = text if isinstance(text, str) else json.dumps(text, default=str)
    return s if len(s) <= limit else s[:limit] + f"... [{len(s) - limit} more chars]"
