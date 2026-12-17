"""Provider registry and model aliases.

`provider:` in harness.yaml (or HARNESS_PROVIDER, or `--provider`) picks the agent CLI.
Built-in providers: claude, codex, opencode. A key of `providers:` with `command` is a custom one.

`models.map` holds one table per provider:

```yaml
models:
  default: standard
  map:
    claude: {standard: claude-sonnet-5-5, strong: claude-opus-5-5}
    codex: {standard: gpt-5-codex, strong: gpt-5}
    opencode: {standard: anthropic/claude-sonnet-4-5, strong: anthropic/claude-opus-4-1}
```

A flat `map` (the old form: `standard: claude-sonnet-5-5`) still works for any provider.
"""
from __future__ import annotations

import os

from harness.providers.base import (AgentInvocation, AgentProvider, AgentRequest, ProviderError,
                                    role_body, skills_index, tool_target, with_skills)
from harness.providers.claude import ClaudeProvider
from harness.providers.codex import CodexProvider
from harness.providers.custom import CommandProvider
from harness.providers.opencode import OpenCodeProvider

BUILTIN = {"claude": ClaudeProvider, "codex": CodexProvider, "opencode": OpenCodeProvider}
DEFAULT_PROVIDER = "claude"


class ConfigError(ValueError):
    """Provider config is broken (turned into harness.config.ConfigError by the caller)."""


def provider_name(cfg: dict, override: str | None = None) -> str:
    """--provider beats HARNESS_PROVIDER, which beats `provider:` in harness.yaml (default claude)."""
    return str(override or os.environ.get("HARNESS_PROVIDER") or (cfg or {}).get("provider") or DEFAULT_PROVIDER)


def known_providers(cfg: dict | None = None) -> list[str]:
    names = list(BUILTIN)
    for n in ((cfg or {}).get("providers") or {}):
        if n not in names:
            names.append(n)
    return names


def get_provider(cfg: dict, name: str | None = None) -> AgentProvider:
    name = provider_name(cfg, name)
    confs = (cfg or {}).get("providers") or {}
    conf = confs.get(name)
    if conf is not None and not isinstance(conf, dict):
        raise ProviderError(f"providers.{name}: must be a map")
    conf = dict(conf or {})
    cls = BUILTIN.get(name)
    if cls:
        return cls(cfg, name, conf)
    if not conf.get("command"):
        raise ProviderError(f"unknown provider '{name}'. Known: {', '.join(known_providers(cfg))}. "
                            f"Add `providers.{name}.command` to configure another CLI.")
    return CommandProvider(cfg, name, conf)


def model_for(cfg: dict, role: str, provider: str | None = None) -> str:
    """The model id for a role with the active (or given) provider."""
    models = cfg.get("models") or {}
    key = ((cfg.get("roles") or {}).get(role) or {}).get("model") or models.get("default", "standard")
    table = models.get("map") or {}
    if not isinstance(table, dict):
        return str(key)
    provider = provider_name(cfg, provider)
    per_provider = table.get(provider)
    if isinstance(per_provider, dict):
        value = per_provider.get(key)
        if value:
            return str(value)
        # tier absent for this provider: fall through to a flat table or the tier name itself
    elif isinstance(per_provider, str):
        return per_provider
    flat = table.get(key)
    return str(flat) if isinstance(flat, str) else str(key)


def check_providers(cfg: dict) -> list[str]:
    """Config check for `provider:`, `providers:` and `models.map` (a list of errors)."""
    errors: list[str] = []
    confs = cfg.get("providers")
    if confs is None:
        confs = {}
    if not isinstance(confs, dict):
        return ["providers: must be a map of provider name to settings"]
    name = cfg.get("provider")
    if name is not None and (not isinstance(name, str) or not name.strip()):
        errors.append("provider: must be a provider name")
    active = provider_name(cfg)
    for pname, pconf in confs.items():
        where = f"providers.{pname}"
        if not isinstance(pconf, dict):
            errors.append(f"{where}: must be a map")
            continue
        if pname not in BUILTIN and not pconf.get("command"):
            errors.append(f"{where}: needs `command` (the argv template of a provider that is not built in)")
        if "command" in pconf and not (isinstance(pconf["command"], list)
                                       and pconf["command"] and all(isinstance(x, str) for x in pconf["command"])):
            errors.append(f"{where}.command: must be a non-empty list of strings")
        if "interactive_command" in pconf and not (isinstance(pconf["interactive_command"], list)
                                                   and all(isinstance(x, str) for x in pconf["interactive_command"])):
            errors.append(f"{where}.interactive_command: must be a list of strings")
        for key in ("binary", "binary_env", "output", "sandbox", "stream", "agent", "display_name"):
            if key in pconf and (not isinstance(pconf[key], str) or not pconf[key].strip()):
                errors.append(f"{where}.{key}: must be a non-empty string")
        if "args" in pconf and not (isinstance(pconf["args"], list) and all(isinstance(x, str) for x in pconf["args"])):
            errors.append(f"{where}.args: must be a list of strings")
        if "stream" in pconf and pconf["stream"] not in ("jsonl", "text"):
            errors.append(f"{where}.stream: must be jsonl or text")
        for flag in ("ignore_user_config", "isolated_config"):
            if flag in pconf and not isinstance(pconf[flag], bool):
                errors.append(f"{where}.{flag}: must be true or false")
        if "sandbox" in pconf and pconf["sandbox"] not in ("read-only", "workspace-write", "danger-full-access"):
            errors.append(f"{where}.sandbox: must be read-only, workspace-write or danger-full-access")
    if active not in BUILTIN and active not in confs:
        errors.append(f"provider: '{active}' is not one of: {', '.join(known_providers(cfg))}")
    elif active not in BUILTIN and isinstance(confs.get(active), dict) and not confs[active].get("command"):
        errors.append(f"providers.{active}: needs `command` (active provider)")
    models = cfg.get("models")
    if models is not None and not isinstance(models, dict):
        errors.append("models: must be a map")
    elif isinstance(models, dict):
        table = models.get("map")
        if table is not None and not isinstance(table, dict):
            errors.append("models.map: must be a map of provider to model tiers, or tier to model id")
        elif isinstance(table, dict):
            for n, rows in table.items():
                if not isinstance(rows, (str, dict)):
                    errors.append(f"models.map.{n}: must be a model id or a map of tier to model id")
                elif isinstance(rows, dict) and not all(isinstance(k, str) and isinstance(v, str)
                                                       for k, v in rows.items()):
                    errors.append(f"models.map.{n}: tiers and model ids must be strings")
    return errors


__all__ = [
    "BUILTIN", "DEFAULT_PROVIDER", "AgentProvider", "AgentInvocation", "AgentRequest", "ProviderError",
    "check_providers", "get_provider", "known_providers", "model_for", "provider_name", "role_body",
    "skills_index", "tool_target", "with_skills",
]
