"""Load only the instruction files that the configuration selects (section 7)."""
from __future__ import annotations

from pathlib import Path

from harness import HARNESS_DIR
from harness import config as hc

INSTR = HARNESS_DIR / "instructions"

# Which roles use which catalog slot (section 7, "Role" column).


def select(cfg: dict, role: str) -> list[Path]:
    i = cfg.get("instructions") or {}
    files: list[str] = []

    base = hc.role_cfg(cfg, role).get("role", role)   # the agent role: a step id is not a role

    def add(rel: str, *roles: str) -> None:
        if not roles or base in roles or ("dev" in roles and hc.is_code_role(cfg, role)):
            files.append(rel)

    add(f"language/{i.get('language', 'ste100')}.md")
    add(f"pr/{i.get('pr_description', 'bluf-intent')}.md")
    prod = i.get("product") or {}
    for key, default in (("stories", "user-story"), ("ready", "dor"), ("check", "invest")):
        if prod.get(key, default):
            add(f"product/{prod.get(key, default)}.md", "po", "po-brief", "ba")
    req = i.get("requirements") or {}
    add(f"requirements/{req.get('format', 'gherkin')}.md", "ba", "qe1", "dev")
    add(f"requirements/{req.get('quality', 'iso29148')}.md", "ba")
    add(f"requirements/{req.get('nfr_model', 'iso25010')}.md", "ba", "tl", "sa-architecture", "qe1", "qe2")
    sol = i.get("solution_design") or {}
    add(f"solution/{sol.get('views', '4plus1')}.md", "sa-architecture", "tl")
    add(f"solution/adr-{sol.get('decisions', 'madr')}.md", "sa", "sa-architecture", "tl")
    sec = i.get("security") or {}
    add(f"security/{sec.get('threat_model', 'stride')}.md", "tl", "sa-architecture", "qe1", "qe2")
    add("security/asvs.md", "tl", "sa-architecture", "qe1", "qe2")
    dia = i.get("diagrams") or {}
    add(f"diagrams/{dia.get('notation', 'excalidraw')}.md", "ba", "sa-architecture", "tl")
    for notation in set((dia.get("per_view") or {}).values()):
        add(f"diagrams/{notation}.md", "sa-architecture", "tl")
    if (i.get("planning") or {}).get("dod", True):
        add("planning/dod.md", "tl", "dev")
    add(f"testing/{(i.get('testing') or {}).get('model', 'pyramid')}.md", "qe1", "dev", "qe2")
    add(f"commits/{(i.get('commits') or {}).get('style', 'conventional')}.md", "dev")
    for lang in i.get("coding") or []:
        add(f"coding/{lang}.md", "dev")
    add(f"branching/{i.get('branching', 'gitflow')}.md", "dev")
    add(f"workspace/{i.get('workspace', hc.WORKSPACE_OPTIONS[0])}.md")

    out = []
    for rel in dict.fromkeys(files):
        p = INSTR / rel
        if p.is_file():
            out.append(p)
    return out


def rule_part(text: str) -> str:
    """The agent gets only the '## Rule' part of an instruction file (short)."""
    lines, keep = [], False
    for line in text.splitlines():
        if line.startswith("## "):
            keep = line.strip().lower() == "## rule"
            continue
        if keep:
            lines.append(line)
    return "\n".join(lines).strip() or text.strip()


def build_context(cfg: dict, role: str, pbi=None, task=None) -> str:
    """Principles + selected instructions + the role's templates, for SessionStart."""
    parts = [f"# Harness run: role={role} pbi={pbi}" + (f" task={task}" if task else "")]
    principles = HARNESS_DIR / "principles.md"
    if principles.is_file():
        parts.append(principles.read_text(encoding="utf-8").strip())
    outs = hc.role_outputs(cfg, role)
    allowed = [f"{o.repo}:{hc.expand(p, pbi, task or '*')}" for o in outs for p in o.patterns()]
    ins = [i.name if i.kind != "join" else f"{i.name}: {i.join}" for i in hc.role_inputs(cfg, role)]
    parts.append("## Your inputs and outputs\n"
                 f"- Read: {', '.join(ins)} (merged versions on the default branch only)\n"
                 f"- Write only: {', '.join(allowed)}\n"
                 "- Also write the PR description to `.harness/pr-description.md`\n"
                 "- In a review run (`.harness/review.json` exists), write your replies to "
                 "`.harness/replies.json` (`review-reply` skill)\n"
                 "- If your prompt names open handoffs, answer each in `.harness/handoff-answers.json` "
                 "(`handoff` skill). Never write `handoffs.md`: the harness writes it\n"
                 "- Never stop to ask. Write an Open Question with options and a default, then continue (P3).")
    named = hc.role_cfg(cfg, role).get("commands") or []
    if named:
        cmds = cfg.get("commands") or {}
        lines = [f"- {n}: " + (" ; ".join(cmds.get(n) or []) or "none configured (say so in your report; do not invent one)")
                 for n in named]
        parts.append("## Commands you run\nRun these as given, in the code repo. They come from the code repo configuration.\n"
                     + "\n".join(lines))
    for p in select(cfg, role):
        parts.append(f"## Instruction: {p.relative_to(INSTR).with_suffix('')}\n"
                     + rule_part(p.read_text(encoding="utf-8")))
    for o in outs:
        if o.template:
            t = HARNESS_DIR / "templates" / f"{o.template}.md"
            if t.is_file():
                parts.append(f"## Template for {hc.expand(o.path or '', pbi, task)}\n```markdown\n"
                             + t.read_text(encoding="utf-8").strip() + "\n```")
    pr_tpl = HARNESS_DIR / "templates" / f"pr-{(cfg.get('instructions') or {}).get('pr_description', 'bluf-intent')}.md"
    if pr_tpl.is_file():
        parts.append("## Template for .harness/pr-description.md\n```markdown\n"
                     + pr_tpl.read_text(encoding="utf-8").strip() + "\n```")
    return "\n\n".join(parts)
