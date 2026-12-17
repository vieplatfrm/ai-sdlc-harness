"""OpenCode CLI provider (`opencode run --format json`).

OpenCode reads agents, skills and plugins from its config folder. For each run the provider writes
an isolated config folder (`XDG_CONFIG_HOME` in the run's audit folder): the role agent markdown,
the harness skills, and a small plugin that sends every tool call to `harness/hooks/guard.py`
before OpenCode runs it. So the same PreToolUse path, git, secret and network guards apply.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

from harness import PLUGIN_ROOT
from harness.providers.base import (AgentInvocation, AgentProvider, AgentRequest, _short, tool_target,
                                    with_skills)

LIMIT_WORDS = ("usage limit", "quota", "rate limit", "credit", "billing", "insufficient")
PLUGIN_FILE = PLUGIN_ROOT / "harness" / "providers" / "opencode_plugin" / "harness-guard.js"
CONFIG_FILES = ("opencode.json", "opencode.jsonc")
# Personal settings that must not reach a governed run (Claude Code disables MCP and plugins too).
PRIVATE_KEYS = ("plugin", "plugins", "mcp", "agent", "agents", "instructions", "default_agent")


def _strip_jsonc(text: str) -> str:
    """JSON with // and /* */ comments and trailing commas (OpenCode reads .jsonc)."""
    out, i, quoted, escaped = [], 0, False, False
    while i < len(text):
        ch = text[i]
        if quoted:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                quoted = False
            i += 1
            continue
        if ch == '"':
            quoted = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < len(text) and text[i + 1] == "/":
            i += 2
            while i < len(text) and text[i] not in "\r\n":
                i += 1
            continue
        if ch == "/" and i + 1 < len(text) and text[i + 1] == "*":
            i += 2
            while i + 1 < len(text) and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def _text_of(value) -> str:
    if isinstance(value, dict):
        parts = []
        for key in ("message", "name", "type", "error"):
            if value.get(key):
                parts.append(_text_of(value[key]))
        if not parts:
            parts.append(json.dumps(value)[:300])
        return " ".join(p for p in parts if p)
    if isinstance(value, list):
        return " ".join(_text_of(v) for v in value)
    return str(value or "")


def _error_text(rec: dict) -> str:
    part = rec.get("part") if isinstance(rec.get("part"), dict) else {}
    props = rec.get("properties") if isinstance(rec.get("properties"), dict) else {}
    candidates = (rec.get("error"), part.get("error"), part.get("state", {}).get("error")
                  if isinstance(part.get("state"), dict) else None, props.get("error"), rec.get("message"))
    for c in candidates:
        if c:
            text = _text_of(c)
            if text.strip():
                return text
    return ""


def usage_limit(rec: dict) -> str | None:
    t = str(rec.get("type") or "")
    part = rec.get("part") if isinstance(rec.get("part"), dict) else {}
    is_error = t in ("error", "session.error") or part.get("type") == "error" or rec.get("error")
    if not is_error:
        return None
    msg = _error_text(rec)
    low = msg.lower()
    if msg and any(w in low for w in LIMIT_WORDS):
        return msg
    return None


def _part_line(part: dict) -> str | None:
    kind = part.get("type")
    if kind == "tool" or part.get("tool"):
        state = part.get("state") if isinstance(part.get("state"), dict) else {}
        tool = part.get("tool") or part.get("name") or "tool"
        inp = state.get("input") or part.get("input") or {}
        status = state.get("status")
        if status == "error":
            return f"  ✗ {tool} {_short(state.get('error') or '', 160)}".rstrip()
        return f"  → {tool} {tool_target(inp)}".rstrip()
    if kind == "text":
        text = str(part.get("text") or "")
        return f"  · {_short(text, 140)}" if text.strip() else None
    if kind == "reasoning":
        return None
    if kind in ("step-finish", "step_finish"):
        tokens = part.get("tokens") or {}
        if isinstance(tokens, dict) and tokens:
            total = sum(int(v) for k, v in tokens.items() if isinstance(v, (int, float))
                        and not isinstance(v, bool) and k != "cache")
        else:
            total = 0
        cost = part.get("cost")
        return "  = agent finished: completed" + (f", {total} tokens" if total else "") \
            + (f", ${cost:.2f}" if isinstance(cost, (int, float)) else "")
    if kind == "error":
        err = _error_text({"part": part})
        return f"  · error: {_short(err, 140)}"
    return None


def live_line(rec: dict) -> str | None:
    t = rec.get("type")
    part = rec.get("part") if isinstance(rec.get("part"), dict) else None
    props = rec.get("properties") if isinstance(rec.get("properties"), dict) else {}
    if t == "message.part.updated":
        part = props.get("part") if isinstance(props.get("part"), dict) else part
        return _part_line(part) if part else None
    if t in ("error", "session.error"):
        return f"  · error: {_short(_error_text(rec), 160)}"
    if part:
        return _part_line(part)
    if t in ("step_start", "step_started", "session.idle"):
        return None
    return _part_line(rec) if rec.get("type") in ("tool_use", "tool", "text", "step_finish", "step-finish") else None


class OpenCodeProvider(AgentProvider):
    name = "opencode"
    display_name = "OpenCode"
    default_binary = "opencode"
    default_output = "opencode-output.jsonl"
    binary_env = "HARNESS_OPENCODE"
    hooks = "plugin"

    def agent_name(self, req: AgentRequest) -> str:
        template = str(self.get("agent") or "harness-{role}")
        return template.replace("{role}", req.short_role).replace("{agent}", req.short_role)

    def role_prompt(self, req: AgentRequest) -> str:
        return req.prompt   # the role body lives in the generated agent markdown

    def _source_config_dir(self) -> Path:
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        return Path(base) / "opencode"

    def prepare(self, req: AgentRequest) -> dict[str, str]:
        if not self.get("isolated_config", True):
            return {}
        old = getattr(self, "_runtime_dir", None)
        if old:
            shutil.rmtree(old, ignore_errors=True)
        root = Path(tempfile.mkdtemp(prefix=f"harness-opencode-{req.short_role}-"))
        self._runtime_dir = root
        cfg_dir = root / "opencode"
        for name in ("agents", "plugins", "skills"):
            (cfg_dir / name).mkdir(parents=True, exist_ok=True)
        # Keep the person's provider/model settings, not their personal plugins, agents, MCP servers
        # or instruction files: a governed run must not inherit another session's tools.
        cfg = self._source_config()
        # run/headless take these as flags; the interactive CLI takes them from the config only.
        cfg["model"] = req.model
        cfg["default_agent"] = self.agent_name(req)
        (cfg_dir / "opencode.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        # OpenCode also reads ~/AGENTS.md and ~/.claude/skills, so point HOME at the private folder too.
        # Copy only the saved login into it (XDG_DATA_HOME/opencode/auth.json) so env API keys and
        # `opencode auth login` still work without exposing the person's files to the agent.
        home = root / "home"
        data = root / "data"
        cache = root / "cache"
        state = root / "state"
        for d in (home, data / "opencode", cache, state, root / "tmp"):
            d.mkdir(parents=True, exist_ok=True)
        src_data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "opencode"
        auth = src_data / "auth.json"
        if auth.is_file():
            dst = data / "opencode" / "auth.json"
            shutil.copyfile(auth, dst)
            try:
                dst.chmod(0o600)
            except OSError:
                pass
        shutil.copyfile(PLUGIN_FILE, cfg_dir / "plugins" / "harness-guard.js")
        desc = f"{req.short_role} role of the SDLC harness ({req.role})"
        agent_md = ("---\n"
                    f"description: {json.dumps(desc)}\n"
                    "mode: primary\n"
                    "---\n\n"
                    + with_skills(req.role_body, "").strip() + "\n")
        (cfg_dir / "agents" / f"{self.agent_name(req)}.md").write_text(agent_md, encoding="utf-8")
        for skill in sorted((PLUGIN_ROOT / "skills").iterdir()):
            if not (skill / "SKILL.md").is_file():
                continue
            link = cfg_dir / "skills" / skill.name
            if link.is_symlink() or link.exists():
                if link.is_symlink() or link.is_file():
                    link.unlink()
                else:
                    shutil.rmtree(link, ignore_errors=True)
            try:
                os.symlink(skill, link)
            except OSError:
                shutil.copytree(skill, link)
        return {
            "XDG_CONFIG_HOME": str(root),
            "HOME": str(home),
            "XDG_DATA_HOME": str(data),
            "XDG_CACHE_HOME": str(cache),
            "XDG_STATE_HOME": str(state),
            "TMPDIR": str(root / "tmp"),
            "HARNESS_HOME": str(PLUGIN_ROOT),
            "HARNESS_PYTHON": sys.executable or "python3",
        }

    def _source_config(self) -> dict:
        for name in CONFIG_FILES:
            src = self._source_config_dir() / name
            if not src.is_file():
                continue
            try:
                data = json.loads(_strip_jsonc(src.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict):
                for key in PRIVATE_KEYS:
                    data.pop(key, None)
                return data
        return {"$schema": "https://opencode.ai/config.json"}

    def cleanup(self, req: AgentRequest) -> None:
        root = getattr(self, "_runtime_dir", None)
        if root:
            shutil.rmtree(root, ignore_errors=True)
            self._runtime_dir = None

    def invocation(self, req: AgentRequest) -> AgentInvocation:
        exe = self.binary()
        agent = self.agent_name(req)
        if req.interactive:
            # The interactive CLI has no --model/--agent flags; the generated config sets both.
            argv = [exe, "--standalone", "--auto", *self.extra_args(), "--prompt", req.prompt]
        else:
            argv = [exe, "run", "--standalone", "--format", "json", "--model", req.model,
                    "--agent", agent, "--auto", *self.extra_args(), req.prompt]
        return AgentInvocation(argv, self.prepare(req), self.output_name())

    def live_line(self, rec: dict) -> str | None:
        return live_line(rec)

    def usage_limit(self, rec: dict) -> str | None:
        return usage_limit(rec)

    def cost(self, records: list[dict]) -> dict | None:
        tokens, cost, done = 0, 0.0, False
        for rec in records:
            part = rec.get("part") if isinstance(rec.get("part"), dict) else None
            props = rec.get("properties") if isinstance(rec.get("properties"), dict) else {}
            if rec.get("type") == "message.part.updated" and isinstance(props.get("part"), dict):
                part = props["part"]
            if not part or part.get("type") not in ("step-finish", "step_finish"):
                continue
            done = True
            tk = part.get("tokens") or {}
            if isinstance(tk, dict):
                for key, value in tk.items():
                    if key == "cache" and isinstance(value, dict):
                        tokens += sum(int(x or 0) for x in value.values() if isinstance(x, (int, float)))
                    elif isinstance(value, (int, float)) and not isinstance(value, bool):
                        tokens += int(value)
            if isinstance(part.get("cost"), (int, float)):
                cost += float(part["cost"])
        if not done:
            return None
        return {"tokens": tokens, "cost": cost or None, "result": "completed"}
