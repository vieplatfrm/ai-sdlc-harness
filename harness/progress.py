"""Progress file: `specs/<pbi>/progress.md` shows where one PBI stands in the SDLC workflow (G56).

The harness writes it, never an agent. It is created in a small PR when the PBI becomes ready
(`harness init`, also run by the CI route step). Each spec role then updates it in its own PR, so the file
shows the state when that PR opened: the role's own row says "in review". A PR cannot record its own merge,
and dev PRs live in the code repo, so the live view is still `harness status`. The file has no timestamp,
so it changes only when a state changes.
"""
from __future__ import annotations

from pathlib import Path

from harness import config as hc

FILE = "specs/{pbi}/progress.md"
COLUMNS = ("Step", "State", "PR", "Artifact", "Note")
THIS_PR = "this PR"


def path(pbi) -> str:
    return FILE.format(pbi=pbi)


# G89: a gate check that lost its connection says nothing about the step. The loop asks again.
CONNECTION_ERRORS = ("Remote end closed connection", "Connection reset", "Connection refused", "timed out",
                     "urlopen error", "Temporary failure in name resolution")


def state_of(row: dict) -> tuple[str, str]:
    """(state, note) for one row of `runner.pbi_status`."""
    gate = row.get("gate") or ""
    if gate == "done":
        return "done", ""
    if gate.startswith("in review"):
        return "in review", gate.partition(":")[2].strip()
    if gate in ("READY", "PASS (partial)"):
        return "ready", ""
    if gate.startswith("PR state not read") or \
            ("check crashed:" in gate and any(t in gate for t in CONNECTION_ERRORS)):   # G89
        return "unknown", "GitHub did not answer"
    return "waiting", gate.removeprefix("NOT READY:").strip()[:100]


def default_rows(cfg: dict, pbi) -> list[dict]:
    """The first version of the file: the PO is ready, every later role waits. Per-task roles are one row
    until the plan names the tasks."""
    rows = []
    for i, role in enumerate(hc.roles(cfg)):
        per_task = hc.role_cfg(cfg, role).get("per") == "task"
        rows.append({"role": role, "task": None, "artifact": "-", "status": "-", "pr": "-",
                     "gate": "READY" if i == 0 else ("waits for plan.md" if per_task else "NOT READY: waits for the step before")})
    return rows


def file_rows(cfg: dict, status_rows: list[dict], current: tuple[str, str | None] | None = None) -> list[dict]:
    """File rows from `pbi_status` rows. `current` is the step this PR carries: it is "in review"."""
    out = []
    for r in status_rows:
        state, note = state_of(r)
        pr = r.get("pr") or "-"
        if current and (r["role"], r.get("task")) == current:
            state, note, pr = "in review", "", THIS_PR
        label = hc.role_cfg(cfg, r["role"]).get("label") or r["role"].upper()
        out.append({"step": label + (f" {r['task']}" if r.get("task") else ""), "state": state, "pr": pr,
                    "artifact": r.get("artifact") or "-", "note": note})
    return out


def _cell(text) -> str:
    return " ".join(str(text or "-").split()).replace("|", "\\|")


def render(pbi, rows: list[dict], workflow: str | None = None) -> str:
    nxt = next((r for r in rows if r["state"] != "done"), None)
    head = [f"# Progress: PBI #{pbi}", "",
            "The harness writes this file with each spec PR. It shows the state when that PR opened. "
            "For the live state run `harness status --pbi " + str(pbi) + "`. Do not edit it.", "",
            f"Current step: {nxt['step']} ({nxt['state']})" if nxt else "Current step: none, all steps are done",
            *([f"Workflow: {workflow}"] if workflow else []),
            "", "| " + " | ".join(COLUMNS) + " |", "|" + "---|" * len(COLUMNS)]
    body = ["| " + " | ".join(_cell(r[c.lower()]) for c in COLUMNS) + " |" for r in rows]
    return "\n".join(head + body) + "\n"


def write(work_dir: Path, pbi, rows: list[dict], workflow: str | None = None) -> Path:
    p = Path(work_dir) / path(pbi)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(render(pbi, rows, workflow), encoding="utf-8")
    return p
