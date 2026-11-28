#!/usr/bin/env python3
"""SessionStart: create the run ID, load principles, selected instructions and template."""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness import gitutil  # noqa: E402
from harness.audit import log as alog  # noqa: E402
from harness.hooks import common  # noqa: E402
from harness.instructions_loader import build_context  # noqa: E402


def main() -> int:
    data = common.read_input()
    run = common.current_run(data, create=True)
    cfg = common.load_cfg(run)
    model_key = ((cfg.get("roles") or {}).get(run.role or "", {}) or {}).get("model", "standard")
    alog.init_run(
        run.audit_dir,
        run_id=run.run_id,
        role=run.role,
        pbi_id=run.pbi,
        task=run.task,
        source="ci" if os.environ.get("GITHUB_ACTIONS") else "local",
        harness_version=cfg.get("harness_version"),
        template_version=cfg.get("template_version"),
        model=((cfg.get("models") or {}).get("map") or {}).get(model_key, model_key),
        repo=gitutil.remote_slug(run.work_root()) if (run.work_root() / ".git").exists() else None,
        repos=cfg.get("repos"),
    )
    common.log(run, "session_start", step="session", result=data.get("source"),
               tool=None, input_hash=common.input_hash(data))
    if not run.governed:
        return 0
    context = build_context(cfg, run.role, run.pbi, run.task)
    common.emit({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": context}})
    return 0


if __name__ == "__main__":
    sys.exit(main())
