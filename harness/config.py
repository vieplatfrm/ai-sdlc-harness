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
HUMAN_MERGE_OPTIONS = ("every-step", "no-open-questions", "autopilot")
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
    return resolve(cfg)


PROJECT = "_project"        # the pseudo PBI of the project workflow: its files are in specs/_project/


def resolve(cfg: dict) -> dict:
    """G59: `roles` in the file are agents (label, agent, model). A workflow is a list of steps. After load,
    `cfg["roles"]` holds the steps of the active workflow, keyed by step id, so the rest of the harness reads
    one step the way it read one role. The agent pool stays in `cfg["role_pool"]`."""
    pool = cfg.get("role_pool") or cfg.get("roles") or {}
    cfg["role_pool"] = pool
    wf = (cfg.get("workflows") or {}).get(workflow_name(cfg))
    if isinstance(wf, dict) and wf.get("steps"):
        cfg["roles"] = steps_of(cfg, wf)
    cfg["project_roles"] = {}
    for w in (cfg.get("workflows") or {}).values():
        if isinstance(w, dict) and w.get("scope") == "project":
            cfg["project_roles"].update(steps_of(cfg, w))
    return cfg


def project_workflow_name(cfg: dict) -> str | None:
    return next((n for n, w in (cfg.get("workflows") or {}).items()
                 if isinstance(w, dict) and w.get("scope") == "project"), None)


def workflow_for_labels(cfg: dict, labels) -> str | None:
    """G74: a PBI workflow names the issue label that selects it (`label:`), for example `type:technical`."""
    have = {str(x) for x in labels or []}
    for n, w in (cfg.get("workflows") or {}).items():
        if isinstance(w, dict) and w.get("scope", "pbi") == "pbi" and w.get("label") and str(w["label"]) in have:
            return n
    return None


WORKFLOW_LINE = re.compile(r"^Workflow:\s*([\w-]+)\s*$", re.M)


def workflow_in_progress(repo: str | Path | None, pbi: Any) -> str | None:
    """The workflow that `harness init` wrote into specs/<pbi>/progress.md, read from the working tree."""
    if repo is None:
        return None
    p = Path(repo) / f"specs/{pbi}/progress.md"
    try:
        m = WORKFLOW_LINE.search(p.read_text(encoding="utf-8")) if p.is_file() else None
    except OSError:
        return None
    return m.group(1) if m else None


def pbi_workflow(cfg: dict, pbi: Any, repo: str | Path | None = None, labels=None) -> str:
    """Which workflow a PBI follows. In this order: HARNESS_WORKFLOW (a run sets it for its hooks), the labels of
    the issue, the line `Workflow:` of the progress file, the default `workflow:` of the config."""
    flows = cfg.get("workflows") or {}
    for found in (os.environ.get("HARNESS_WORKFLOW"), workflow_for_labels(cfg, labels),
                  workflow_in_progress(repo, pbi)):
        if found and found in flows and (flows[found] or {}).get("scope", "pbi") == "pbi":
            return found
    return workflow_name(cfg)


def for_pbi(cfg: dict, pbi: Any, repo: str | Path | None = None, labels=None, workflow: str | None = None) -> dict:
    """cfg for the item that a command works on: the project workflow for the pseudo PBI `_project`, else the
    workflow of the PBI (`pbi_workflow`; `workflow` forces it). A command that knows its PBI calls this once
    after it loads the config."""
    name = project_workflow_name(cfg)
    if str(pbi) == PROJECT:
        if not name:
            raise ConfigError("no workflow has `scope: project`")
        return {**cfg, "roles": cfg.get("project_roles") or {}, "workflow": name}
    chosen = workflow or pbi_workflow(cfg, pbi, repo, labels)
    if chosen != workflow_name(cfg):
        return resolve({**cfg, "workflow": chosen})
    return cfg


def steps_of(cfg: dict, wf: dict) -> dict[str, dict]:
    """The steps of one workflow, keyed by id. A step takes label, agent and model from its role."""
    pool = cfg.get("role_pool") or cfg.get("roles") or {}
    out: dict[str, dict] = {}
    for st in wf.get("steps") or []:
        sid = str(st.get("id") or st.get("role"))
        entry = dict(pool.get(st.get("role")) or {})
        entry.update({k: v for k, v in st.items() if k != "id"})
        entry["step"] = sid
        out[sid] = entry
    return out


def view(cfg: dict, name: str) -> dict:
    """cfg as if workflow `name` were the active one."""
    return {**cfg, "roles": steps_of(cfg, (cfg.get("workflows") or {}).get(name) or {})}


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
        if role in (cfg.get("project_roles") or {}):   # a step of the project workflow
            return cfg["project_roles"][role]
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
    """Input file name -> path in the specs repo. `project:<file>` is a file of the project workflow."""
    if name.startswith("project:"):
        return f"specs/{PROJECT}/{name.split(':', 1)[1]}"
    return f"specs/{pbi}/{name}"


def is_code_role(cfg: dict, role: str) -> bool:
    """A role that writes the code repo (it works on a feature branch and opens a code PR)."""
    return any(o.repo == "code" for o in role_outputs(cfg, role))


def needs_code(cfg: dict, role: str) -> bool:
    """A step that writes the code repo, or reads it (`reads_code: true`)."""
    return is_code_role(cfg, role) or bool(role_cfg(cfg, role).get("reads_code"))


def task_step(cfg: dict) -> str | None:
    """The step that runs once for each task (a code step with `per: task`), if the workflow has one."""
    return next((r for r in roles(cfg) if role_cfg(cfg, r).get("per") == "task" and is_code_role(cfg, r)), None)


ORCHESTRATOR_DEFAULTS = {"poll_seconds": 60, "respond_to_comments": True, "unknown_retries": 3}


def orchestrator_cfg(cfg: dict) -> dict:
    """The `orchestrator:` block of harness.yaml over its defaults."""
    return {**ORCHESTRATOR_DEFAULTS, **((cfg.get("orchestrator") or {}))}


def role_title(cfg: dict, step: str) -> str:
    """The full name of the role of a step (Product Owner), or its label."""
    rc = role_cfg(cfg, step)
    return rc.get("title") or rc.get("label") or step


def first_step(cfg: dict) -> str | None:
    return next(iter(roles(cfg)), None)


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


def workflow_name(cfg: dict) -> str:
    return str(cfg.get("workflow") or "sdlc")


def rework_of(wf: dict) -> dict | None:
    """`rework: {step, max_rounds}` of a workflow (G77): when `done_when` fails, `step` runs again in rework mode."""
    rw = wf.get("rework")
    if not isinstance(rw, dict):
        return None
    rounds = int(rw.get("max_rounds", 2))
    allowed = os.environ.get("HARNESS_REWORK_ROUNDS", "")   # G85: --rework-rounds N, a person allows more rounds
    if allowed.isdigit() and int(allowed) > 0:
        rounds = int(allowed)
    return {"step": str(rw.get("step") or ""), "max_rounds": rounds}


def workflow(cfg: dict, name: str | None = None) -> dict:
    """The declared workflow: {name, description, max_parallel, steps: [{id, role, needs}]}."""
    name = name or workflow_name(cfg)
    wf = (cfg.get("workflows") or {}).get(name)
    if not isinstance(wf, dict):
        raise ConfigError(f"workflow '{name}' is not declared under `workflows:`")
    steps = [{"id": str(s.get("id") or s.get("role")), "role": s.get("role"),
              "needs": [str(n) for n in (s.get("needs") or [])]} for s in wf.get("steps") or []]
    return {"name": name, "description": wf.get("description", ""),
            "max_parallel": int(wf.get("max_parallel", 1)), "steps": steps,
            "done_when": [r for r in wf.get("done_when") or [] if isinstance(r, dict)],
            "rework": rework_of(wf)}


def check_workflow(cfg: dict) -> list[str]:
    """Each workflow: steps with unique ids, a known role (agent), `needs` that name earlier steps, and an
    order that keeps every step input after the step that writes it."""
    errors: list[str] = []
    pool = cfg.get("role_pool") or cfg.get("roles") or {}
    flows = cfg.get("workflows") or {}
    if not flows:
        return ["workflows: none declared"]
    if workflow_name(cfg) not in flows:
        errors.append(f"workflow: '{workflow_name(cfg)}' is not declared under `workflows:`")
    elif (flows[workflow_name(cfg)] or {}).get("scope") == "project":
        errors.append(f"workflow: '{workflow_name(cfg)}' has `scope: project`; a PBI follows a PBI workflow")
    scopes = {n: (w or {}).get("scope", "pbi") for n, w in flows.items()}
    for n, sc in scopes.items():
        if sc not in ("pbi", "project"):
            errors.append(f"workflows.{n}.scope: must be pbi or project")
    labels: dict[str, str] = {}
    for n, w in flows.items():
        label = (w or {}).get("label")
        if label is None:
            continue
        if not isinstance(label, str) or not label.strip():
            errors.append(f"workflows.{n}.label: must be a label name")
        elif scopes[n] == "project":
            errors.append(f"workflows.{n}.label: a project workflow is not chosen by a label")
        elif label in labels:
            errors.append(f"workflows.{n}.label: '{label}' also selects workflow '{labels[label]}'")
        else:
            labels[label] = n
    if sum(sc == "project" for sc in scopes.values()) > 1:
        errors.append("workflows: only one workflow may have `scope: project`")
    for rname, rcfg_ in pool.items():
        for key in ("label", "title", "agent"):
            if not str((rcfg_ or {}).get(key) or "").strip():
                errors.append(f"roles.{rname}: needs a `{key}`" + (" (the full name, for example Product Owner)" if key == "title" else ""))
    for name, wf in flows.items():
        wf = wf or {}
        try:
            if int(wf.get("max_parallel", 1)) < 1:
                errors.append(f"workflows.{name}.max_parallel: must be 1 or more")
        except (TypeError, ValueError):
            errors.append(f"workflows.{name}.max_parallel: must be a number")
        written = {Path(o.path).name for sid_ in roles(view(cfg, name)) for o in role_outputs(view(cfg, name), sid_)
                   if o.path}
        for i, rule in enumerate(wf.get("done_when") or []):
            where = f"workflows.{name}.done_when[{i}]"
            if not isinstance(rule, dict) or not {"file", "field", "equals"} <= set(rule):
                errors.append(f"{where}: needs `file`, `field` and `equals`")
            elif rule["file"] not in written:
                errors.append(f"{where}: no step writes '{rule['file']}'")
        rw = wf.get("rework")
        if rw is not None:
            step_ids = [str(st.get("id") or st.get("role")) for st in wf.get("steps") or []]
            if not isinstance(rw, dict) or str(rw.get("step")) not in step_ids:
                errors.append(f"workflows.{name}.rework: `step` must name a step of the workflow ({', '.join(step_ids)})")
            elif not isinstance(rw.get("max_rounds", 2), int) or isinstance(rw.get("max_rounds"), bool) \
                    or rw.get("max_rounds", 2) < 1:
                errors.append(f"workflows.{name}.rework.max_rounds: must be an integer, 1 or more")
            if not (wf.get("done_when") or []):
                errors.append(f"workflows.{name}.rework: needs `done_when`: it is the rule that starts a round")
        ids: list[str] = []
        for st in wf.get("steps") or []:
            sid = str(st.get("id") or "")
            where = f"workflows.{name}.steps.{sid or '?'}"
            if not sid:
                errors.append(f"{where}: a step needs an id")
            elif sid in ids:
                errors.append(f"{where}: the id is used twice")
            if st.get("role") not in pool:
                errors.append(f"{where}: unknown role '{st.get('role')}'. Known: {', '.join(pool)}")
            for n in st.get("needs") or []:
                if str(n) not in ids:
                    errors.append(f"{where}: needs '{n}', which is not an earlier step")
            ids.append(sid)
        v = view(cfg, name)
        reach: dict[str, set[str]] = {}
        for st in wf.get("steps") or []:
            r: set[str] = set()
            for n in st.get("needs") or []:
                r |= {str(n)} | reach.get(str(n), set())
            reach[str(st.get("id"))] = r
        for sid in roles(v):
            for inp in role_inputs(v, sid):
                name_ = join_source(inp) if inp.kind == "join" else inp.name if inp.kind == "file" else None
                if name_ and name_.startswith("project:"):
                    if not producer_of(cfg, name_):
                        errors.append(f"workflows.{name}.steps.{sid}: input '{name_}': no step of a project "
                                      "workflow writes it")
                    continue
                producer = producer_of(v, name_) if name_ else None
                if producer and producer != sid and producer not in reach.get(sid, set()):
                    errors.append(f"workflows.{name}.steps.{sid}: input '{name_}' is written by step "
                                  f"'{producer}', which this step does not need")
    return errors


def producer_of(cfg: dict, name: str) -> str | None:
    """Role whose output file name equals `name` (for example plan.md -> tl)."""
    name = name.split(":", 1)[1] if name.startswith("project:") else name
    for role in roles(cfg) + list(cfg.get("project_roles") or {}):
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

def _check_steps(v: dict, wf: str) -> list[str]:
    """One workflow (v is cfg with that workflow's steps as `roles`): the chain of files, templates, validators."""
    from harness.validators import REGISTRY  # local import: avoids a cycle

    errors: list[str] = []
    produced_before: set[str] = set()
    writers: dict[tuple[str, str], list[str]] = {}
    if not roles(v):
        return [f"workflows.{wf}: no steps"]
    for role in roles(v):
        where = f"workflows.{wf}.steps.{role}"
        try:
            inputs = role_inputs(v, role)
            outputs = role_outputs(v, role)
        except ConfigError as exc:
            errors.append(str(exc))
            continue
        if not outputs:
            errors.append(f"{where}: has no outputs")
        for inp in inputs:
            if inp.kind == "pbi":
                continue
            name = join_source(inp) if inp.kind == "join" else inp.name
            if inp.kind == "join" and name is None:
                errors.append(f"{where}: unknown join '{inp.join}'")
                continue
            if name.startswith("project:"):
                continue   # a file of the project workflow: checked in check_workflow
            if name not in produced_before:
                errors.append(f"{where}: input '{name}' is not an output of an earlier step")
        for out in outputs:
            if not out.patterns():
                errors.append(f"{where}: an output has no path")
            for pat in out.patterns():
                key = (out.repo, pat)
                for other in writers.get(key, []):
                    errors.append(f"{where}: path '{pat}' is also written by step '{other}'")
                writers.setdefault(key, []).append(role)
            if out.template and not (HARNESS_DIR / "templates" / f"{out.template}.md").is_file():
                errors.append(f"{where}: template '{out.template}' not found")
            for val in out.validators:
                if val not in REGISTRY:
                    errors.append(f"{where}: unknown validator '{val}'")
        for out in outputs:
            for pat in out.patterns():
                if pat:
                    produced_before.add(Path(pat).name)
        for rule in role_cfg(v, role).get("entry_trace") or []:
            for key in ("defined_in", "must_appear_in"):
                if rule.get(key) not in produced_before:
                    errors.append(f"{where}.entry_trace: '{rule.get(key)}' is not produced by an earlier step")
    return errors


def check_config(cfg: dict) -> list[str]:
    """Load-time check: finds a broken chain before any run (section 6)."""
    errors: list[str] = []
    if not isinstance(cfg.get("workflows"), dict) or not cfg["workflows"]:
        return ["workflows: none declared"]
    for name in cfg["workflows"]:
        errors += _check_steps(view(cfg, name), name)
    oc = orchestrator_cfg(cfg)
    for key in ("poll_seconds", "unknown_retries"):
        if not isinstance(oc[key], int) or isinstance(oc[key], bool) or oc[key] < (1 if key == "poll_seconds" else 0):
            errors.append(f"orchestrator.{key}: must be a whole number"
                          + (" of at least 1" if key == "poll_seconds" else " of at least 0"))
    if not isinstance(oc["respond_to_comments"], bool):
        errors.append("orchestrator.respond_to_comments: must be true or false")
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
    hold = rv.get("hold", [])
    if not isinstance(hold, list) or not all(isinstance(x, str) and x for x in hold):
        errors.append("review.hold: must be a list of role names that always keep a human merge")
    if rv.get("merge_method", MERGE_METHODS[0]) not in MERGE_METHODS:
        errors.append(f"review.merge_method: '{rv.get('merge_method')}' is not one of: {', '.join(MERGE_METHODS)}")
    agent_runs = (cfg.get("runner") or {}).get("agent_runs", AGENT_RUNS_OPTIONS[0])
    if agent_runs not in AGENT_RUNS_OPTIONS:
        errors.append(f"runner.agent_runs: '{agent_runs}' is not one of: {', '.join(AGENT_RUNS_OPTIONS)}")
    from harness.providers import check_providers
    errors += check_providers(cfg)
    return errors
