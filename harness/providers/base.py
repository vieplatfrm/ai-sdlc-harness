"""Provider contract: how one LLM agent CLI is called, read and prepared.

An agent provider is the coding-agent CLI of a model vendor (Claude Code, Codex, OpenCode, or a
custom one configured in `providers:`). The runner keeps everything else provider-neutral: the
entry/exit gates, the audit log, git, PRs, the role prompt and the workflow. A provider builds
the command, supplies the isolation it needs, reads its output stream and reports its cost.

Built-in providers: `claude`, `codex`, `opencode`. A custom provider is a key under `providers:`
with a `command` list (see `custom.py`).
"""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from harness import PLUGIN_ROOT
from harness import frontmatter as fm


class ProviderError(RuntimeError):
    """The provider CLI is missing or its config is broken."""


@dataclass
class AgentRequest:
    """Everything a provider needs to start one role agent."""
    role: str                       # workflow step id (requirements, plan, implement, ...)
    short_role: str                 # agent file name (ba, tl, dev, ...)
    agent: str                      # agent name as configured on the role (sdlc-harness:ba)
    model: str
    prompt: str                     # the run instruction (provider may prepend the role)
    role_body: str                  # the role agent markdown body (no front matter)
    work_dir: Path
    audit_dir: Path
    interactive: bool = False
    network_allow: list[str] = field(default_factory=list)


@dataclass
class AgentInvocation:
    argv: list[str]
    env: dict[str, str] = field(default_factory=dict)   # extra env for the child process only
    output_name: str = "agent-output.jsonl"


def _short(value, n: int = 100) -> str:
    s = " ".join(str(value).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def tool_target(inp: dict) -> str:
    inp = inp or {}
    for key in ("file_path", "filePath", "path", "pattern", "command", "skill", "url", "description"):
        if inp.get(key):
            return _short(inp[key], 90)
    return ""


def markdown_body(text: str) -> str:
    """The body after a `---` front matter block. Agent files are plugin metadata, not artifacts:
    their descriptions contain unquoted colons, so the body is split without parsing YAML."""
    if not text.startswith("---\n") and not text.startswith("---\r\n"):
        return text
    lines = text.splitlines(keepends=True)
    for i in range(1, len(lines)):
        if lines[i].rstrip("\r\n") == "---":
            return "".join(lines[i + 1:])
    return text


def role_body(agent: str) -> str:
    """The markdown body of `agents/<name>.md` (the front matter is the Claude plugin metadata)."""
    name = str(agent or "").split(":")[-1]
    path = PLUGIN_ROOT / "agents" / f"{name}.md"
    try:
        return markdown_body(path.read_text(encoding="utf-8")).strip()
    except OSError:
        return ""


def skills_index() -> str:
    """Markdown list of the harness skills and their files, for a provider without a Skill tool."""
    lines = []
    for path in sorted((PLUGIN_ROOT / "skills").glob("*/SKILL.md")):
        try:
            data = fm.parse(path.read_text(encoding="utf-8"))
        except (OSError, fm.FrontMatterError):
            continue
        name = data.get("name") or path.parent.name
        desc = data.get("description") or ""
        lines.append(f"- `{name}` ({path}): {desc}")
    return "\n".join(lines)


def with_skills(body: str, base_prompt: str) -> str:
    """Role instructions + skill files + the run prompt. Claude loads the role natively; other
    providers get the same text in the prompt, so they know who they are and which skills exist."""
    parts = []
    if body.strip():
        parts.append(body.strip())
    idx = skills_index()
    if idx:
        parts.append("## Harness skills\nRead a skill file before you use it:\n\n" + idx)
    if base_prompt.strip():
        parts.append("## Your run\n" + base_prompt.strip())
    return "\n\n".join(parts)


class AgentProvider:
    """Base class. Built-in providers override the command and stream methods."""
    name = ""
    display_name = ""
    default_binary = ""
    default_output = "agent-output.jsonl"
    binary_env = ""
    hooks = "none"          # native | plugin | sandbox | none: what enforces the guards
    assets_dir: str | None = None

    def __init__(self, cfg: dict, name: str, conf: dict):
        self.cfg = cfg
        self.name = name
        self.conf = conf or {}

    def get(self, key: str, default=None):
        return self.conf.get(key, default)

    def binary(self) -> str:
        """The CLI path. `binary_env` (for example HARNESS_CLAUDE) beats `binary` in the config."""
        env_name = self.get("binary_env") or self.binary_env
        exe = (os.environ.get(env_name) if env_name else None) or self.get("binary") \
            or self.default_binary or self.name
        exe = str(exe)
        if os.path.sep in exe:
            if Path(exe).is_file():
                return exe
        else:
            found = shutil.which(exe)
            if found:
                return found
        hint = f" or set {env_name}" if env_name else ""
        raise ProviderError(f"the `{exe}` CLI ({self.display_name or self.name}) is not on PATH{hint}. "
                            f"Install it first, or set `providers.{self.name}.binary`.")

    def extra_args(self) -> list[str]:
        args = self.get("args") or []
        return [str(a) for a in args] if isinstance(args, list) else []

    def output_name(self) -> str:
        return str(self.get("output") or self.default_output)

    def role_prompt(self, req: AgentRequest) -> str:
        """The prompt to send. Claude finds the role agent through the plugin; others get the text."""
        return req.prompt

    def prepare(self, req: AgentRequest) -> dict[str, str]:
        """Write provider files for this run (OpenCode's agent, plugin and skills). Returns child env."""
        return {}

    def cleanup(self, req: AgentRequest) -> None:
        """Remove files `prepare` wrote outside the run folder (OpenCode's isolated config)."""

    def invocation(self, req: AgentRequest) -> AgentInvocation:
        raise NotImplementedError

    def live_line(self, rec: dict) -> str | None:
        return None

    def usage_limit(self, rec: dict) -> str | None:
        return None

    def cost(self, records: list[dict]) -> dict | None:
        """{"tokens": int, "cost": float | None, "result": str | None} from the output stream."""
        return None
