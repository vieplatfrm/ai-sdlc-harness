#!/usr/bin/env python3
"""Stop / SubagentStop: run the exit validators. Refuse to finish while the
artifact fails, up to `runner.retry_limit` tries. After that, mark the run
`needs_human` and let it stop (section 2: the only case where the flow stops).
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness import gitutil  # noqa: E402
from harness import handoffs  # noqa: E402
from harness import review  # noqa: E402
from harness import validators as v  # noqa: E402
from harness.gates import ops  # noqa: E402
from harness.hooks import common  # noqa: E402

MAX_REASON_LINES = 25


def copy_transcript(data: dict, run: common.Run) -> None:
    src = data.get("transcript_path")
    if src and Path(src).is_file():
        try:
            shutil.copyfile(src, run.audit_dir / "transcript.jsonl")
        except OSError as exc:
            print(f"harness audit: cannot copy transcript: {exc}", file=sys.stderr)


def stamp_outputs(run: common.Run, cfg: dict) -> None:
    """The harness, not the agent, writes the front matter facts (P13, P14)."""
    specs = run.specs_dir or run.work_root()
    branch = gitutil.default_branch(specs, (cfg.get("repos") or {}).get("specs_default_branch", "main"))
    ref = gitutil.resolve_ref(specs, branch)
    ops.stamp(cfg, run.role, run.pbi, run.work_root(), specs, ref, task=run.task, status="approved")


def check(run: common.Run, cfg: dict) -> list[str]:
    stamp_outputs(run, cfg)
    root = run.work_root()
    reports = ops.exit_gate(cfg, run.role, run.pbi, run.specs_dir or root, task=run.task,
                            code_repo=run.code_dir, base=os.environ.get("HARNESS_BASE"), head="HEAD")
    lines = []
    for r in reports:
        for f in r.findings:
            if f.severity == v.ERROR:
                lines.append(f"{r.path}: {f}")
    pr = root / ops.PR_DESCRIPTION
    rv = review.read_review(root)
    if rv:  # a review run: one reply per open item; the PR description is optional
        lines += review.check_replies(cfg, rv, review.read_replies(root),
                                      review.outputs_changed(root, rv.get("head_sha", "")), role=run.role)
    if not run.is_code_role():  # G41: answer every open handoff to this role
        lines += handoffs.check_answers(cfg, handoffs.open_for(root, run.pbi, run.role), handoffs.read_answers(root))
        lines += handoffs.check_new(cfg, run.role, handoffs.read_new(root))
    if not pr.is_file():
        if not rv:
            lines.append(f"{ops.PR_DESCRIPTION}: missing. Write the PR description (section 4.1 format)")
    else:
        ctx = v.Context(cfg=cfg, path=pr, text=pr.read_text(encoding="utf-8"))
        lines += [f"{ops.PR_DESCRIPTION}: {f}" for f in v.run(["pr"], ctx) if f.severity == v.ERROR]
    return lines


def main() -> int:
    data = common.read_input()
    run = common.current_run(data)
    copy_transcript(data, run)
    if not run.governed:
        common.log(run, "session_stop", step="stop")
        return 0
    cfg = common.load_cfg(run)
    limit = int((cfg.get("runner") or {}).get("retry_limit", 3))
    state = common.read_state(run)
    try:
        problems = check(run, cfg)
    except Exception as exc:
        problems = [f"exit gate crashed: {exc}"]

    if not problems:
        state["outcome"] = "passed"
        common.write_state(run, state)
        common.log(run, "run_finished", step="exit_gate", result="passed", tries=state.get("tries", 0) + 1)
        return 0

    tries = int(state.get("tries", 0)) + 1
    state["tries"] = tries
    if tries >= limit:
        state["outcome"] = "needs_human"
        common.write_state(run, state)
        common.log(run, "needs_human", step="exit_gate", result="needs_human", tries=tries,
                   detail=problems[:50])
        return 0
    common.write_state(run, state)
    common.log(run, "validator_failed", step="exit_gate", result="retry", tries=tries, detail=problems[:50])
    shown = problems[:MAX_REASON_LINES]
    more = len(problems) - len(shown)
    reason = (f"Exit validators failed (try {tries} of {limit}). Fix these, then finish:\n- "
              + "\n- ".join(shown) + (f"\n- ... and {more} more" if more else ""))
    common.emit({"decision": "block", "reason": reason})
    return 0


if __name__ == "__main__":
    sys.exit(main())
