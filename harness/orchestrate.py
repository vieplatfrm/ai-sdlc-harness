"""Orchestration core (G57): what to do next for one PBI, from the declared workflow, the live state and the
progress file. It decides in code. The `orchestrator` agent only runs what this says and reports.

Inputs: the rows of `runner.pbi_status` (live: merged PRs, artifacts, entry gates; the workflow `needs` are
already applied there) and the text of `specs/<pbi>/progress.md` on the default branch (the record).
Output: `next` (steps to run now), `waiting` (steps in review: a person must merge or answer), `drift`
(rows where the record and the live state differ) and `done`.
"""
from __future__ import annotations

import re

from harness import config as hc
from harness import progress

_ROW = re.compile(r"^\|(.+)\|\s*$")


def read_record(text: str | None) -> dict[str, str]:
    """{step: state} from the progress file."""
    out: dict[str, str] = {}
    for line in (text or "").splitlines():
        m = _ROW.match(line)
        if not m:
            continue
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", m.group(1))]
        if len(cells) >= 2 and cells[0] not in ("Step", "---") and not set(cells[0]) <= {"-"}:
            out[cells[0]] = cells[1]
    return out


def step_name(cfg: dict, row: dict) -> str:
    label = hc.role_cfg(cfg, row["role"]).get("label") or row["role"].upper()
    return label + (f" {row['task']}" if row.get("task") else "")


def plan(cfg: dict, pbi, rows: list[dict], record_text: str | None, run_cmd) -> dict:
    wf = hc.workflow(cfg)
    in_review = [r for r in rows if progress.state_of(r)[0] == "in review"]
    ready = [r for r in rows if progress.state_of(r)[0] == "ready"]
    slots = max(0, wf["max_parallel"] - len(in_review))
    nxt = [{"step": step_name(cfg, r), "role": r["role"], "task": r.get("task"), "command": run_cmd(pbi, r)}
           for r in ready[:slots]]
    waiting = []
    for r in in_review:
        n = progress.state_of(r)[1]
        pr = (r.get("pr") or "").split()[0]
        waiting.append({"step": step_name(cfg, r), "pr": pr,
                        "what": ("answer the review comments: " + run_cmd(pbi, r)) if r["gate"].startswith("in review:")
                        else "review and merge the PR", "detail": n})
    record = read_record(record_text)
    drift = []
    for r in rows:
        name, live = step_name(cfg, r), progress.state_of(r)[0]
        if record and name in record and record[name] != live and not (record[name] == "in review" and live == "done"):
            drift.append({"step": name, "recorded": record[name], "live": live})
        elif record and name in record and record[name] == "in review" and live == "done":
            drift.append({"step": name, "recorded": "in review", "live": "done"})
    blocked = [r for r in rows if progress.state_of(r)[0] in ("waiting", "unknown")]
    done = all(progress.state_of(r)[0] == "done" for r in rows)
    return {"pbi": str(pbi), "workflow": wf["name"], "done": done, "next": nxt, "waiting": waiting,
            "blocked": [{"step": step_name(cfg, r), "why": progress.state_of(r)[1]} for r in blocked],
            "drift": drift, "progress_file": "present" if record_text else "missing"}


def render(p: dict) -> str:
    lines = [f"PBI {p['pbi']}, workflow {p['workflow']}"]
    if p["done"]:
        lines.append("All steps are done.")
    if p["progress_file"] == "missing":
        lines.append(f"The progress file is missing. Run: harness init --pbi {p['pbi']}")
    for d in p["drift"]:
        lines.append(f"drift: {d['step']} is '{d['recorded']}' in progress.md, '{d['live']}' now. The next spec PR fixes the file.")
    for w in p["waiting"]:
        lines.append(f"waiting for a person: {w['step']} {w['pr']}: {w['what']}")
    for n in p["next"]:
        lines.append(f"next: {n['command']}")
    if not p["next"] and not p["waiting"] and not p["done"]:
        why = "; ".join(f"{b['step']}: {b['why']}" for b in p["blocked"][:4])
        lines.append("Nothing can run now." + (f" {why}" if why else ""))
    return "\n".join(lines)
