"""Load, merge and check harness.yaml (plan section 6)."""
from __future__ import annotations

import copy
import fnmatch
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from harness import HARNESS_DIR

DEFAULTS_FILE = HARNESS_DIR / "harness.yaml"
OVERRIDES_FILE = "harness-overrides.yaml"
EXTERNAL_INPUTS = {"pbi"}


class ConfigError(Exception):
    """Config is missing or broken. The CLI exits with code 2."""


def deep_merge(base: dict, override: dict) -> dict:
    """Maps merge key by key. Lists and scalars from `override` replace `base`."""
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _read_yaml(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: invalid YAML: {exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: top level must be a map")
    return data


DOTENV = ".env"
HUMAN_MERGE_OPTIONS = ("every-step", "no-open-questions")
MERGE_METHODS = ("squash", "merge", "rebase")
WORKSPACE_OPTIONS = ("worktree", "in-place")   # instructions.workspace; the first one is the default
AGENT_RUNS_OPTIONS = ("ci", "local")           # runner.agent_runs; the first one is the default
_DOTENV_LINE = re.compile(r"^\s*(?:export\s+|\$)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")
_VAR_RE = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}|([A-Za-z_][A-Za-z0-9_]*)|(\$))")


def read_dotenv(path: Path) -> dict[str, str]:
    """NAME=value lines. Also accepts `export NAME=value` and `$NAME=value`.
    Blank lines and `#` comments are skipped. Quotes around a value are removed."""
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _DOTENV_LINE.match(line)
        if not m:
            continue
        value = m.group(2)
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[m.group(1)] = value
    return out


def config_vars(repo_dir: str | Path | None = None) -> dict[str, str]:
    """Process environment (CI) > repo .env > harness/.env."""
    merged = read_dotenv(HARNESS_DIR / DOTENV)
    if repo_dir is not None:
        merged.update(read_dotenv(Path(repo_dir) / DOTENV))
    merged.update(os.environ)
    return merged


def interpolate(value, env: dict[str, str], missing: set[str]):
    """Replace $NAME, ${NAME} and ${NAME:-default} in every string value. `$$` is a literal `$`."""
    if isinstance(value, str):
        def sub(m: re.Match) -> str:
            if m.group(4):
                return "$"
            name = m.group(1) or m.group(3)
            if name in env and env[name] != "":
                return env[name]
            if m.group(2) is not None:
                return m.group(2)
            missing.add(name)
            return m.group(0)
        return _VAR_RE.sub(sub, value)
    if isinstance(value, dict):
        return {k: interpolate(v, env, missing) for k, v in value.items()}
    if isinstance(value, list):
        return [interpolate(v, env, missing) for v in value]
    return value


CODE_OWNED_KEYS = ("commands", "instructions")   # D13: the code repo owns its coding conventions


def load_config(repo_dir: str | Path | None = None, defaults: Path | None = None,
                env: dict[str, str] | None = None, code_dir: str | Path | None = None) -> dict:
    """Harness defaults, then harness-overrides.yaml from the specs repo (same as CI), then the
    code repo's harness-overrides.yaml for the keys it owns (CODE_OWNED_KEYS, G34), then variables
    from the environment and .env files."""
    cfg = _read_yaml(defaults or DEFAULTS_FILE)
    if repo_dir is not None:
        override = Path(repo_dir) / OVERRIDES_FILE
        if override.is_file():
            cfg = deep_merge(cfg, _read_yaml(override))
    if code_dir is not None and (repo_dir is None or Path(code_dir).resolve() != Path(repo_dir).resolve()):
        code_override = Path(code_dir) / OVERRIDES_FILE
        if code_override.is_file():
            owned = {k: v for k, v in (_read_yaml(code_override) or {}).items() if k in CODE_OWNED_KEYS}
            cfg = deep_merge(cfg, owned)
    missing: set[str] = set()
    cfg = interpolate(cfg, config_vars(repo_dir) if env is None else env, missing)
    if missing:
        raise ConfigError(
            f"config uses undefined variable(s): {', '.join(sorted(missing))}. "
            f"Set them in the environment (CI) or in {HARNESS_DIR / DOTENV} or <repo>/.env")
    return cfg


# ---------------------------------------------------------------- role helpers

@dataclass
class Output:
    role: str
    path: str | None = None            # pattern with {pbi} / {task}
    paths: list[str] = field(default_factory=list)
    repo: str = "specs"
    template: str | None = None
    validators: list[str] = field(default_factory=list)
    optional: bool = False
    kind: str = "artifact"
    branch: str | None = None

    def patterns(self) -> list[str]:
        return [self.path] if self.path else list(self.paths)


def roles(cfg: dict) -> list[str]:
    return list((cfg.get("roles") or {}).keys())


def role_cfg(cfg: dict, role: str) -> dict:
    try:
        return cfg["roles"][role]
    except KeyError as exc:
        raise ConfigError(f"unknown role '{role}'. Known: {', '.join(roles(cfg))}") from exc


def extra_write_paths(cfg: dict) -> list[str]:
    """`instructions.extra_write_paths` (G50): files outside src/ and tests/ that the code repo lets the
    dev role write, such as package.json. The code repo owns `instructions` (G34), so it decides."""
    return [str(x) for x in ((cfg.get("instructions") or {}).get("extra_write_paths") or [])]


def role_outputs(cfg: dict, role: str) -> list[Output]:
    outs = []
    for item in role_cfg(cfg, role).get("outputs") or []:
        paths = list(item.get("paths") or [])
        if paths and item.get("repo", "specs") == "code":
            paths += [x for x in extra_write_paths(cfg) if x not in paths]
        outs.append(Output(
            role=role,
            path=item.get("path"),
            paths=paths,
            repo=item.get("repo", "specs"),
            template=item.get("template"),
            validators=list(item.get("validators") or []),
            optional=bool(item.get("optional", False)),
            kind=item.get("kind", "artifact"),
            branch=item.get("branch"),
        ))
    return outs


@dataclass
class Input:
    name: str                 # file name such as "requirements.md", or "pbi"
    kind: str = "file"        # file | pbi | join
    join: str | None = None   # for kind=join: "all-tasks-of(plan.md)"


_JOIN_RE = re.compile(r"^all-tasks-of\((?P<file>[^)]+)\)$")


def role_inputs(cfg: dict, role: str) -> list[Input]:
    out = []
    for item in role_cfg(cfg, role).get("inputs") or []:
        if isinstance(item, str):
            out.append(Input(item, "pbi" if item in EXTERNAL_INPUTS else "file"))
        elif isinstance(item, dict) and len(item) == 1:
            key, value = next(iter(item.items()))
            out.append(Input(key, "join", str(value)))
        else:
            raise ConfigError(f"role {role}: bad input entry {item!r}")
    return out


def join_source(inp: Input) -> str | None:
    m = _JOIN_RE.match(inp.join or "")
    return m.group("file") if m else None


def expand(pattern: str, pbi: Any, task: Any = None) -> str:
    out = pattern.replace("{pbi}", str(pbi))
    if task is not None:
        out = out.replace("{task}", str(task))
    return out


def spec_path(pbi: Any, name: str) -> str:
    """Input file name -> path in the specs repo."""
    return f"specs/{pbi}/{name}"


CODE_READERS = ("sa", "qe2")   # roles that read the code repo without writing it


def is_code_role(cfg: dict, role: str) -> bool:
    """A role that writes the code repo (it works on a feature branch and opens a code PR)."""
    return any(o.repo == "code" for o in role_outputs(cfg, role))


def needs_code(cfg: dict, role: str) -> bool:
    return is_code_role(cfg, role) or role in CODE_READERS


def branch_template(cfg: dict, role: str) -> str:
    """The work branch of a code role: the `branch` of its outputs, else feature/{pbi}[-{task}]."""
    tpl = next((o.branch for o in role_outputs(cfg, role) if o.branch), None)
    return tpl or ("feature/{pbi}-{task}" if role_cfg(cfg, role).get("per") == "task" else "feature/{pbi}")


def role_for_branch(cfg: dict, branch: str) -> dict | None:
    """Which harness step owns a PR branch: spec/<pbi>/<role>, or the branch of a code role.
    Returns {role, pbi, task}, or None."""
    import re
    m = re.fullmatch(r"spec/(?P<pbi>[\w.-]+)/(?P<role>[\w-]+)", branch)
    if m:
        return {"role": m.group("role"), "pbi": m.group("pbi"), "task": None}
    for role in roles(cfg):
        if not is_code_role(cfg, role):
            continue
        rx = re.escape(branch_template(cfg, role)).replace(r"\{pbi\}", r"(?P<pbi>[\w.]+)") \
            .replace(r"\{task\}", r"(?P<task>T-?\d+)")
        m = re.fullmatch(rx, branch)
        if m:
            return {"role": role, "pbi": m.group("pbi"), "task": m.groupdict().get("task")}
    return None


def workflow_roles(cfg: dict) -> list[str]:
    """Roles of the active workflow, in step order. Roles outside it are not part of any PBI run."""
    try:
        return [s["role"] for s in workflow(cfg)["steps"] if s["role"] in (cfg.get("roles") or {})]
    except ConfigError:
        return roles(cfg)


def _share_workflow(cfg: dict, a: str, b: str) -> bool:
    """Do two roles meet in one workflow? A role that no workflow names counts as meeting every role."""
    sets = []
    for wf in (cfg.get("workflows") or {}).values():
        sets.append({s.get("role") for s in (wf or {}).get("steps") or []})
    in_any = lambda r: any(r in st for st in sets)   # noqa: E731
    if not in_any(a) or not in_any(b):
        return True
    return any(a in st and b in st for st in sets)


def workflow_name(cfg: dict) -> str:
    return str(cfg.get("workflow") or "sdlc")


def workflow(cfg: dict, name: str | None = None) -> dict:
    """The declared workflow: {name, description, max_parallel, steps: [{id, role, needs}]}."""
    name = name or workflow_name(cfg)
    wf = (cfg.get("workflows") or {}).get(name)
    if not isinstance(wf, dict):
        raise ConfigError(f"workflow '{name}' is not declared under `workflows:`")
    steps = [{"id": str(s.get("id") or s.get("role")), "role": s.get("role"),
              "needs": [str(n) for n in (s.get("needs") or [])]} for s in wf.get("steps") or []]
    return {"name": name, "description": wf.get("description", ""),
            "max_parallel": int(wf.get("max_parallel", 1)), "steps": steps}


def check_workflow(cfg: dict) -> list[str]:
    """The workflow must name real roles, need only earlier steps, and keep the order that the role
    inputs imply (a role cannot start before the role that writes its input)."""
    try:
        wf = workflow(cfg)
    except (ConfigError, ValueError, TypeError) as exc:
        return [f"workflow: {exc}"]
    errors: list[str] = []
    if wf["max_parallel"] < 1:
        errors.append("workflows.max_parallel: must be 1 or more")
    ids: list[str] = []
    by_role: dict[str, str] = {}
    for st in wf["steps"]:
        where = f"workflows.{wf['name']}.steps.{st['id']}"
        if st["id"] in ids:
            errors.append(f"{where}: the id is used twice")
        if st["role"] not in (cfg.get("roles") or {}):
            errors.append(f"{where}: unknown role '{st['role']}'")
        elif st["role"] in by_role:
            errors.append(f"{where}: role '{st['role']}' is also step '{by_role[st['role']]}'")
        else:
            by_role[st["role"]] = st["id"]
        for n in st["needs"]:
            if n not in ids:
                errors.append(f"{where}: needs '{n}', which is not an earlier step")
        ids.append(st["id"])
    reach: dict[str, set[str]] = {}
    for st in wf["steps"]:
        r: set[str] = set()
        for n in st["needs"]:
            r |= {n} | reach.get(n, set())
        reach[st["id"]] = r
    for st in wf["steps"]:
        if st["role"] not in (cfg.get("roles") or {}):
            continue
        for inp in role_inputs(cfg, st["role"]):
            name = join_source(inp) if inp.kind == "join" else inp.name if inp.kind == "file" else None
            producer = producer_of(cfg, name) if name else None
            step_of = by_role.get(producer or "")
            if step_of and step_of != st["id"] and step_of not in reach[st["id"]]:
                errors.append(f"workflows.{wf['name']}.steps.{st['id']}: input '{name}' is written by "
                              f"step '{step_of}', which this step does not need")
    return errors


def producer_of(cfg: dict, name: str) -> str | None:
    """Role whose output file name equals `name` (for example plan.md -> tl)."""
    for role in roles(cfg):
        for out in role_outputs(cfg, role):
            for pat in out.patterns():
                if pat and Path(pat).name == name:
                    return role
    return None


def consumers_of(cfg: dict, name: str) -> list[str]:
    """Roles that read `name` as an input, directly or through a join."""
    result = []
    for role in roles(cfg):
        for inp in role_inputs(cfg, role):
            if inp.name == name or (inp.kind == "join" and join_source(inp) == name):
                result.append(role)
                break
    return result


def allowed_write(cfg: dict, role: str, rel_path: str, pbi: Any, task: Any = None) -> bool:
    """PreToolUse path guard (P1, P4): may `role` write `rel_path`?"""
    while rel_path.startswith("./"):
        rel_path = rel_path[2:]
    for out in role_outputs(cfg, role):
        for pat in out.patterns():
            if fnmatch.fnmatch(rel_path, expand(pat, pbi, task if task is not None else "*")):
                return True
    return False


# ---------------------------------------------------------------- config check

def check_config(cfg: dict) -> list[str]:
    """Load-time check: finds a broken chain before any run (section 6)."""
    from harness.validators import REGISTRY  # local import: avoids a cycle

    errors: list[str] = []
    rs = cfg.get("roles")
    if not isinstance(rs, dict) or not rs:
        return ["roles: no roles defined"]

    produced_before: set[str] = set()
    writers: dict[tuple[str, str], list[str]] = {}
    for role in rs:
        try:
            inputs = role_inputs(cfg, role)
            outputs = role_outputs(cfg, role)
        except ConfigError as exc:
            errors.append(str(exc))
            continue
        if not outputs:
            errors.append(f"roles.{role}: has no outputs")
        for inp in inputs:
            if inp.kind == "pbi":
                continue
            name = join_source(inp) if inp.kind == "join" else inp.name
            if inp.kind == "join" and name is None:
                errors.append(f"roles.{role}: unknown join '{inp.join}'")
                continue
            if name not in produced_before:
                errors.append(
                    f"roles.{role}: input '{name}' is not an output of an earlier role")
        for out in outputs:
            if not out.patterns():
                errors.append(f"roles.{role}: an output has no path")
            for pat in out.patterns():
                key = (out.repo, pat)
                for other in writers.get(key, []):
                    if _share_workflow(cfg, role, other):   # roles of different workflows never run together
                        errors.append(f"roles.{role}: path '{pat}' is also written by role '{other}'")
                writers.setdefault(key, []).append(role)
            if out.template and not (HARNESS_DIR / "templates" / f"{out.template}.md").is_file():
                errors.append(f"roles.{role}: template '{out.template}' not found")
            for v in out.validators:
                if v not in REGISTRY:
                    errors.append(f"roles.{role}: unknown validator '{v}'")
        for out in outputs:
            for pat in out.patterns():
                if pat:
                    produced_before.add(Path(pat).name)
        for rule in role_cfg(cfg, role).get("entry_trace") or []:
            for key in ("defined_in", "must_appear_in"):
                if rule.get(key) not in produced_before:
                    errors.append(f"roles.{role}.entry_trace: '{rule.get(key)}' is not produced "
                                  "by an earlier role")
    workspace = (cfg.get("instructions") or {}).get("workspace", WORKSPACE_OPTIONS[0])
    if workspace not in WORKSPACE_OPTIONS:
        errors.append(f"instructions.workspace: '{workspace}' is not one of: {', '.join(WORKSPACE_OPTIONS)}")
    extra = (cfg.get("instructions") or {}).get("extra_write_paths", [])
    if not isinstance(extra, list) or not all(isinstance(x, str) and x and not x.startswith("/") and ".." not in x
                                              for x in extra):
        errors.append("instructions.extra_write_paths: must be a list of paths inside the code repo "
                      "(no leading '/', no '..')")
    errors += check_workflow(cfg)
    rv = cfg.get("review") or {}
    if rv.get("human_merge", HUMAN_MERGE_OPTIONS[0]) not in HUMAN_MERGE_OPTIONS:
        errors.append(f"review.human_merge: '{rv.get('human_merge')}' is not one of: {', '.join(HUMAN_MERGE_OPTIONS)}")
    if rv.get("merge_method", MERGE_METHODS[0]) not in MERGE_METHODS:
        errors.append(f"review.merge_method: '{rv.get('merge_method')}' is not one of: {', '.join(MERGE_METHODS)}")
    agent_runs = (cfg.get("runner") or {}).get("agent_runs", AGENT_RUNS_OPTIONS[0])
    if agent_runs not in AGENT_RUNS_OPTIONS:
        errors.append(f"runner.agent_runs: '{agent_runs}' is not one of: {', '.join(AGENT_RUNS_OPTIONS)}")
    return errors
