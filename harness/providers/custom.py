"""A configured provider: any agent CLI described by `providers.<name>.command`.

```yaml
provider: myllm
providers:
  myllm:
    command: ["myllm", "run", "--model", "{model}", "{prompt}"]
    interactive_command: ["myllm", "chat", "--model", "{model}", "{prompt}"]   # optional
    stream: jsonl                # jsonl (default) | text
    output: myllm-output.jsonl
```

Placeholders: `{prompt}`, `{model}`, `{agent}` (the bare role agent name), `{role}` (the step),
`{work_dir}`, `{harness_home}`, `{binary}`. Without `{prompt}` the prompt is the last argument.
"""
from __future__ import annotations

import json
import shlex

from harness import PLUGIN_ROOT
from harness.providers.base import AgentInvocation, AgentProvider, AgentRequest, _short, with_skills

LIMIT_WORDS = ("usage limit", "quota", "rate limit", "insufficient")


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


class CommandProvider(AgentProvider):
    hooks = "none"

    def __init__(self, cfg: dict, name: str, conf: dict):
        super().__init__(cfg, name, conf)
        self.display_name = str(conf.get("display_name") or name)
        self.default_output = f"{name}-output.jsonl"
        if not self.get("binary"):
            raw = self.get("command")
            if isinstance(raw, str):
                raw = shlex.split(raw)
            if isinstance(raw, list) and raw and isinstance(raw[0], str) and not raw[0].startswith("{"):
                self.conf["binary"] = raw[0]   # the executable is the first token of `command`

    def role_prompt(self, req: AgentRequest) -> str:
        return with_skills(req.role_body, req.prompt)

    def output_name(self) -> str:
        return str(self.get("output") or self.default_output)

    def _command(self, key: str, req: AgentRequest, prompt: str) -> list[str]:
        raw = self.get(key) or self.get("command")
        if isinstance(raw, str):
            raw = shlex.split(raw)
        if not isinstance(raw, list) or not raw:
            raise ValueError(f"providers.{self.name}: `{key}` must be a non-empty list of arguments")
        values = {
            "{binary}": self.binary(),
            "{model}": req.model,
            "{agent}": req.short_role,
            "{role}": req.role,
            "{work_dir}": str(req.work_dir),
            "{harness_home}": str(PLUGIN_ROOT),
        }
        out, has_prompt = [], False
        for item in raw:
            item = str(item)
            if "{prompt}" in item:
                has_prompt = True
                item = item.replace("{prompt}", prompt)
            for key_, value in values.items():
                item = item.replace(key_, value)
            out.append(item)
        if not has_prompt:
            out += self.extra_args() + [prompt]
        return out

    def invocation(self, req: AgentRequest) -> AgentInvocation:
        prompt = self.role_prompt(req)
        key = "interactive_command" if req.interactive else "command"
        if req.interactive and not self.get("interactive_command"):
            key = "command"
        return AgentInvocation(self._command(key, req, prompt), {}, self.output_name())

    def live_line(self, rec: dict) -> str | None:
        t = rec.get("type") or rec.get("event")
        if not t:
            return None
        if str(t).lower() in ("result", "done", "completed", "turn.completed", "step_finish"):
            return "  = agent finished"
        if str(t).lower() == "error":
            return f"  · error: {_short(rec.get('message') or rec.get('error') or '', 140)}"
        return None

    def usage_limit(self, rec: dict) -> str | None:
        text = " ".join(s for s in _strings(rec) if s)[:4000]
        low = text.lower()
        if any(w in low for w in LIMIT_WORDS):
            return _short(text, 300)
        return None
