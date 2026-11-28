#!/usr/bin/env python3
"""PostToolUse: log the result, run the formatter on changed files."""
from __future__ import annotations

import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness.hooks import common  # noqa: E402

WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}


def format_file(cfg: dict, path: Path, cwd: Path) -> str | None:
    cmds = (cfg.get("commands") or {}).get("format_on_edit") or {}
    cmd = cmds.get(path.suffix)
    if not cmd or not path.is_file():
        return None
    try:
        proc = subprocess.run(shlex.split(cmd.replace("{file}", shlex.quote(str(path)))), cwd=cwd,
                              capture_output=True, text=True, timeout=120)
        return f"format exit {proc.returncode}"
    except (OSError, subprocess.SubprocessError) as exc:
        return f"format skipped: {exc}"


def main() -> int:
    data = common.read_input()
    run = common.current_run(data)
    tool = data.get("tool_name")
    ti = data.get("tool_input") or {}
    note = None
    if run.governed and tool in WRITE_TOOLS and ti.get("file_path"):
        cfg = common.load_cfg(run)
        p = Path(ti["file_path"])
        note = format_file(cfg, p if p.is_absolute() else run.cwd / p, run.work_root())
    usage = (data.get("tool_response") or {}).get("usage") if isinstance(data.get("tool_response"), dict) else None
    common.log(run, "tool_result", step="post_tool_use", tool=tool,
               input_hash=common.input_hash(ti),
               result=common.truncate(data.get("tool_response"), 8000),
               artifact_path=ti.get("file_path"),
               tokens=(usage or {}).get("output_tokens"),
               detail=note)
    return 0


if __name__ == "__main__":
    sys.exit(main())
