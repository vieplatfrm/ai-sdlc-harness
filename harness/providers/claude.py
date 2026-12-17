"""Claude Code provider (the original harness plugin)."""
from __future__ import annotations

import json

from harness import PLUGIN_ROOT
from harness.providers.base import AgentInvocation, AgentProvider, AgentRequest, _short, tool_target

# The agent session sees only the harness: no user settings (personal hooks, plugins, skills), no MCP
# servers or claude.ai connectors, no ~/AGENTS.md. The same flags apply locally and in CI (G29).
ISOLATION_ARGS = ["--setting-sources", "project,local",
                  "--strict-mcp-config", "--mcp-config", json.dumps({"mcpServers": {}}),
                  "--settings", json.dumps({"enabledPlugins": {"cc-plugin-agents-md@builtin": False}})]


def live_line(rec: dict) -> str | None:
    """One short line per interesting stream-json record, or None."""
    kind = rec.get("type")
    message = rec.get("message")   # G88: a `system` record can carry its message as a string
    content = (message.get("content") if isinstance(message, dict) else None) or []
    if kind == "assistant":
        out = [f"  → {c.get('name')} {tool_target(c.get('input') or {})}".rstrip()
               for c in content if isinstance(c, dict) and c.get("type") == "tool_use"]
        return "\n".join(out) or None
    if kind == "user":
        out = []
        for c in content:
            if isinstance(c, dict) and c.get("type") == "tool_result" and c.get("is_error"):
                text = c.get("content")
                if isinstance(text, list):
                    text = " ".join(x.get("text", "") for x in text if isinstance(x, dict))
                out.append(f"  ✗ {_short(text, 160)}")
        return "\n".join(out) or None
    if kind == "system" and rec.get("subtype") not in (None, "init"):
        text = rec.get("message") or rec.get("content") or rec.get("text") or ""
        return f"  · {rec.get('subtype')}: {_short(text, 140)}" if str(text).strip() else None  # G30
    if kind == "result":
        cost = rec.get("total_cost_usd")
        return (f"  = agent finished: {rec.get('subtype')}, {rec.get('num_turns')} turns"
                + (f", ${cost:.2f}" if isinstance(cost, (int, float)) else ""))
    return None


def usage_limit(rec: dict) -> str | None:
    """G92: the message of Claude Code when the account has no usage left, else None."""
    if rec.get("api_error") != "usage_limit_reached":
        return None
    return str((rec.get("api_error_params") or {}).get("plan_limit_line") or "usage limit reached")


class ClaudeProvider(AgentProvider):
    name = "claude"
    display_name = "Claude Code"
    default_binary = "claude"
    default_output = "claude-output.jsonl"
    binary_env = "HARNESS_CLAUDE"
    hooks = "native"

    def invocation(self, req: AgentRequest) -> AgentInvocation:
        base = [self.binary(), "--plugin-dir", str(PLUGIN_ROOT), "--agent", req.agent,
                "--model", req.model, *ISOLATION_ARGS, *self.extra_args()]
        if req.interactive:
            argv = base + ["--permission-mode", "acceptEdits", req.prompt]
        else:
            argv = base + ["-p", req.prompt, "--permission-mode", "bypassPermissions",
                           "--output-format", "stream-json", "--verbose"]
        return AgentInvocation(argv, {}, self.output_name())

    def live_line(self, rec: dict) -> str | None:
        return live_line(rec)

    def usage_limit(self, rec: dict) -> str | None:
        return usage_limit(rec)

    def cost(self, records: list[dict]) -> dict | None:
        result = None
        for rec in records:
            if rec.get("type") == "result":
                result = rec
        if not result:
            return None
        usage = result.get("usage") or {}
        tokens = sum(int(usage.get(k) or 0) for k in ("input_tokens", "output_tokens",
                                                      "cache_creation_input_tokens", "cache_read_input_tokens"))
        return {"tokens": tokens, "cost": result.get("total_cost_usd"), "result": result.get("subtype")}
