#!/usr/bin/env python3
"""Provider-neutral guard for agent CLIs that have a plugin hook (OpenCode).

Reads one JSON object on stdin:

    {"provider": "opencode", "tool": "bash", "tool_input": {"command": "git push"},
     "cwd": "/path/to/worktree"}

and prints `{"decision": "allow"}` or `{"decision": "deny", "reason": "..."}`.
It maps the provider's tool names and arguments to the PreToolUse hook shape and calls
`pre_tool_use.decide`, so there is one copy of the guard rules.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness.hooks import common  # noqa: E402
from harness.hooks import pre_tool_use as pre  # noqa: E402

# OpenCode tool name (lower case) -> Claude tool name. OpenCode 1 calls the shell tool `bash`;
# OpenCode 2 calls it `shell`. The patch tool is `apply_patch` (or `patch` in some builds).
OPENCODE_TOOLS = {
    "bash": "Bash",
    "shell": "Bash",
    "read": "Read",
    "write": "Write",
    "edit": "Edit",
    "multiedit": "MultiEdit",
    "patch": "MultiEdit",
    "apply_patch": "MultiEdit",
    "glob": "Glob",
    "grep": "Grep",
    "list": "Glob",
    "webfetch": "WebFetch",
    "websearch": "WebSearch",
    "skill": "Skill",
    "todoread": "Read",
    "todowrite": "Read",
    "question": "Read",
    "task": "Read",
    "subagent": "Read",
    "lsp": "Read",
}

PATCH_MARKERS = ("*** Add File: ", "*** Update File: ", "*** Delete File: ", "*** Move to: ")


def _path_of(args: dict) -> str:
    for key in ("filePath", "file_path", "path", "filename", "target_file"):
        value = args.get(key)
        if value:
            return str(value)
    return ""


def normalize(data: dict) -> dict:
    """Claude Code hook input from a provider's guard payload (currently OpenCode)."""
    provider = str(data.get("provider") or "").lower()
    tool = str(data.get("tool") or data.get("tool_name") or "")
    args = data.get("tool_input")
    if not isinstance(args, dict):
        args = data.get("args") if isinstance(data.get("args"), dict) else {}
    out = {"tool_name": tool, "tool_input": args}
    if data.get("cwd"):
        out["cwd"] = data["cwd"]
    if provider != "opencode":
        return out
    key = tool.lower()
    name = OPENCODE_TOOLS.get(key)
    if not name:
        # An unknown tool: a governed run fails closed; a human session allows it.
        return {"tool_name": f"Unknown:{tool}", "tool_input": args, **({"cwd": out["cwd"]} if out.get("cwd") else {})}
    inp = dict(args)
    if name in ("Write", "Read", "Edit", "MultiEdit"):
        path = _path_of(args)
        if name == "MultiEdit":
            # OpenCode's patch can touch several files at once: check each path in the patch text.
            patch = str(args.get("patchText") or args.get("patch") or "")
            paths = [ln[len(marker):].strip() for ln in patch.splitlines()
                     for marker in PATCH_MARKERS if ln.startswith(marker)]
            if not paths:
                paths = [path] if path else []
            out["tool_input"] = {**inp, "file_path": paths[0] if paths else path, "paths": paths}
            out["tool_name"] = name
            return out
        inp = {**inp, "file_path": path}
    elif name in ("Glob", "Grep"):
        inp = {**inp, "pattern": inp.get("pattern") or inp.get("query") or "", "path": inp.get("path") or ""}
    elif name == "Bash":
        inp = {**inp, "command": inp.get("command") or ""}
    elif name == "WebFetch":
        inp = {**inp, "url": inp.get("url") or ""}
    out["tool_name"] = name
    out["tool_input"] = inp
    return out


def decide_payload(data: dict) -> dict:
    payload = normalize(data)
    run = common.current_run(payload)
    cfg = common.load_cfg(run)
    tool = payload.get("tool_name") or ""
    if tool.startswith("Unknown:"):
        reason = (f"tool '{tool.split(':', 1)[1]}' is not on the harness allow-list"
                  if run.governed else None)
    elif tool == "MultiEdit" and payload["tool_input"].get("paths"):
        # Check every path of a patch; decide on the first denied one.
        reason = None
        for p in payload["tool_input"]["paths"]:
            reason = pre.decide({"tool_name": "Write", "tool_input": {"file_path": p}}, run, cfg)
            if reason:
                break
    else:
        try:
            reason = pre.decide(payload, run, cfg)
        except Exception as exc:  # fail closed for agents, open for humans
            reason = f"guard error: {exc}" if run.governed else None
    common.log(run, "tool_blocked" if reason else "tool_call", step="provider_guard",
               tool=tool, input_hash=common.input_hash(data.get("tool_input")),
               result=reason or "allowed", artifact_path=_path_of(payload.get("tool_input") or {}))
    return {"decision": "deny", "reason": reason} if reason else {"decision": "allow"}


def main() -> int:
    data = common.read_input()
    try:
        result = decide_payload(data)
    except Exception as exc:  # a guard that crashes must not let a governed agent through
        role = data.get("provider") and os.environ.get("HARNESS_ROLE")
        result = {"decision": "deny", "reason": f"guard error: {exc}"} if role else {"decision": "allow"}
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
