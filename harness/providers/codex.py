"""OpenAI Codex CLI provider (`codex exec`, JSONL events).

Codex has no hook system, so the guard is its sandbox: `workspace-write` by default (edits inside
the work tree, no network unless the step allows it), no user config, and the runner still keeps
the GitHub token out of the agent step. The exit gate and audit log work the same as Claude.
"""
from __future__ import annotations

from harness.providers.base import (AgentInvocation, AgentProvider, AgentRequest, _short, tool_target,
                                    with_skills)

LIMIT_WORDS = ("usage limit", "quota", "insufficient_quota", "rate limit", "credit balance")


def _error_message(rec: dict) -> str:
    if rec.get("type") == "turn.failed":
        err = rec.get("error") or {}
        return str(err.get("message") if isinstance(err, dict) else err or "")
    if rec.get("type") == "error":
        err = rec.get("message") or rec.get("error") or ""
        if isinstance(err, dict):
            err = err.get("message") or err.get("type") or ""
        return str(err)
    return ""


def live_line(rec: dict) -> str | None:
    t = rec.get("type")
    if t in ("item.started", "item.completed"):
        item = rec.get("item") or {}
        kind = item.get("type")
        if kind == "command_execution":
            if t == "item.started":
                return f"  → Bash {_short(item.get('command'), 90)}".rstrip()
            code = item.get("exit_code")
            return f"  ✗ exit {code}" if code not in (0, None) else None
        if kind == "file_change":
            paths = ", ".join(str(c.get("path") or "") for c in item.get("changes") or [] if isinstance(c, dict))
            return f"  → Write {_short(paths, 90)}".rstrip() if paths else None
        if kind == "agent_message" and t == "item.completed":
            text = str(item.get("text") or "")
            return f"  · {_short(text, 140)}" if text.strip() else None
        if kind == "mcp_tool_call" and t == "item.started":
            return f"  → {item.get('server') or 'mcp'}.{item.get('tool') or ''} {tool_target(item.get('arguments') or {})}".rstrip()
        return None
    if t == "turn.completed":
        u = rec.get("usage") or {}
        tokens = sum(int(u.get(k) or 0) for k in ("input_tokens", "cached_input_tokens", "output_tokens"))
        return f"  = agent finished: completed, {tokens} tokens"
    if t == "turn.failed":
        return f"  · failed: {_short(_error_message(rec), 140)}"
    if t == "error":
        return f"  · error: {_short(_error_message(rec), 140)}"
    return None


def usage_limit(rec: dict) -> str | None:
    msg = _error_message(rec)
    low = msg.lower()
    return msg if msg and any(w in low for w in LIMIT_WORDS) else None


class CodexProvider(AgentProvider):
    name = "codex"
    display_name = "Codex"
    default_binary = "codex"
    default_output = "codex-output.jsonl"
    binary_env = "HARNESS_CODEX"
    hooks = "sandbox"

    def sandbox(self) -> str:
        return str(self.get("sandbox") or "workspace-write")

    def role_prompt(self, req: AgentRequest) -> str:
        return with_skills(req.role_body, req.prompt)

    def invocation(self, req: AgentRequest) -> AgentInvocation:
        exe, sandbox = self.binary(), self.sandbox()
        ignore_user = bool(self.get("ignore_user_config", True))
        if req.interactive:
            argv = [exe]
            if ignore_user:
                argv.append("--ignore-user-config")
            argv += ["--sandbox", sandbox, "-m", req.model]
        else:
            argv = [exe, "exec", "--json", "--skip-git-repo-check"]
            if ignore_user:
                argv.append("--ignore-user-config")
            argv += ["--sandbox", sandbox, "-m", req.model]
        if req.network_allow and sandbox == "workspace-write":
            # the step allowed hosts (for example the demo calling localhost): Codex network on
            argv += ["-c", "sandbox_workspace_write.network_access=true"]
        argv += self.extra_args() + [self.role_prompt(req)]
        return AgentInvocation(argv, {}, self.output_name())

    def live_line(self, rec: dict) -> str | None:
        return live_line(rec)

    def usage_limit(self, rec: dict) -> str | None:
        return usage_limit(rec)

    def cost(self, records: list[dict]) -> dict | None:
        tokens, done = 0, False
        for rec in records:
            if rec.get("type") == "turn.completed":
                done = True
                u = rec.get("usage") or {}
                tokens += sum(int(u.get(k) or 0) for k in ("input_tokens", "cached_input_tokens", "output_tokens"))
        if not done:
            return None
        return {"tokens": tokens, "cost": None, "result": "completed"}
