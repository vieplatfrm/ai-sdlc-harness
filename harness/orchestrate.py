"""Orchestration core (G57): what to do next for one PBI, from the declared workflow, the live state and the
progress file. It decides in code. The `orchestrator` agent only runs what this says and reports.

Inputs: the rows of `runner.pbi_status` (live: merged PRs, artifacts, entry gates; the workflow `needs` are
already applied there) and the text of `specs/<pbi>/progress.md` on the default branch (the record).
Output: `next` (steps to run now), `waiting` (steps in review: a person must merge or answer), `drift`
(rows where the record and the live state differ) and `done`.
"""
from __future__ import annotations

import hashlib
import os
import re
import time
from pathlib import Path

from harness import config as hc
from harness import progress

# A step that is blocked only for a moment: the checks of its merged input still run (G63)
TRANSIENT = ("CI=pending",)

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


def rework(cfg: dict, pbi, read_spec) -> list[dict]:
    """The `done_when` rules of the workflow that do not hold: {file, field, value, wanted}.
    read_spec(name) gives the text of a merged spec file of the PBI, or None."""
    from harness import frontmatter as fm
    out = []
    for rule in hc.workflow(cfg)["done_when"]:
        text = read_spec(rule["file"])
        if text is None:
            continue  # the step that writes it is not merged: the plan says so
        try:
            front, _ = fm.split(text)
        except fm.FrontMatterError:
            front = None
        value = (front or {}).get(rule["field"])
        if value != rule["equals"]:
            out.append({"file": rule["file"], "field": rule["field"], "value": value, "wanted": rule["equals"]})
    return out


ROUND_RE = re.compile(r"^###\s+Round\s+(\d+)\s+\(demo\s+([0-9a-f]{7})\)\s*$", re.M)
FINDING_RE = re.compile(r"^\|\s*(F-\d+)\s*\|(.*)\|\s*$", re.M)


def digest(text: str) -> str:
    """Seven hex digits that name one version of the demo report. The round heading in plan.md carries them."""
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:7]


def open_findings(demo_text: str) -> list[dict]:
    """Findings of demo.md whose Status is open: {id, kind, row}."""
    out = []
    for m in FINDING_RE.finditer(demo_text):
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", m.group(0).strip().strip("|"))]
        if len(cells) >= 6 and cells[-1].lower() == "open":
            out.append({"id": cells[0], "kind": cells[1].lower(), "row": " | ".join(cells)})
    return out


def rework_state(cfg: dict, plan_text: str | None, demo_text: str | None) -> dict | None:
    """G77: where the rework of this PBI stands. None when the workflow has no `rework:` block or the demo is missing.
    state: needed (a round is to be planned), added (plan.md has the round for this demo: wait for CI to mark the
    downstream stale), exhausted (`max_rounds` rounds are used)."""
    wf = hc.workflow(cfg)
    rw = wf.get("rework")
    if not rw or demo_text is None:
        return None
    from harness import frontmatter as fm
    try:
        stale = fm.parse(demo_text).get("status") == "stale"
    except fm.FrontMatterError:
        stale = False
    if stale:   # G93: CI marked the report stale. Its text changed, but no new demo ran: it asks for nothing yet
        return {"step": rw["step"], "state": "stale"}
    token = digest(demo_text)
    rounds = [(int(n), d) for n, d in ROUND_RE.findall(plan_text or "")]
    state = "added" if any(d == token for _, d in rounds) else \
        ("exhausted" if len(rounds) >= rw["max_rounds"] else "needed")
    return {"step": rw["step"], "round": len(rounds) + 1, "token": token, "state": state,
            "max_rounds": rw["max_rounds"], "findings": [f["id"] for f in open_findings(demo_text)]}


def plan(cfg: dict, pbi, rows: list[dict], record_text: str | None, run_cmd, read_spec=None,
         rerun=()) -> dict:
    wf = hc.workflow(cfg)
    live_rows = rows
    forced: set[tuple[str, str | None]] = set()
    if rerun:   # G94: a person fixed something outside the repo: run that done step again once
        wanted = {str(x) for x in rerun}
        rows = [dict(r) for r in rows]
        for r in rows:
            if r["role"] in wanted and progress.state_of(r)[0] == "done":
                r["gate"] = "READY"
                forced.add((r["role"], r.get("task")))
    in_review = [r for r in rows if progress.state_of(r)[0] == "in review"]
    ready = [r for r in rows if progress.state_of(r)[0] == "ready"]
    slots = max(0, wf["max_parallel"] - len(in_review))
    nxt = []
    for r in ready[:slots]:
        item = {"step": step_name(cfg, r), "role": r["role"], "task": r.get("task"), "command": run_cmd(pbi, r)}
        if (r["role"], r.get("task")) in forced:
            item["rerun"] = True
        nxt.append(item)
    waiting = []
    for r in in_review:
        n = progress.state_of(r)[1]
        pr = (r.get("pr") or "").split()[0]
        comments = r["gate"].startswith("in review:")
        waiting.append({"step": step_name(cfg, r), "pr": pr, "role": r["role"], "task": r.get("task"),
                        "comments": comments, "code": bool(r.get("code")),
                        "what": ("answer the review comments: " + run_cmd(pbi, r)) if comments
                        else "review and merge the PR", "detail": n})
    record = read_record(record_text)
    drift = []
    for r in live_rows:
        name, live = step_name(cfg, r), progress.state_of(r)[0]
        if record and name in record and record[name] != live and not (record[name] == "in review" and live == "done"):
            drift.append({"step": name, "recorded": record[name], "live": live})
        elif record and name in record and record[name] == "in review" and live == "done":
            drift.append({"step": name, "recorded": "in review", "live": "done"})
    blocked = [r for r in rows if progress.state_of(r)[0] in ("waiting", "unknown")]
    steps_done = all(progress.state_of(r)[0] == "done" for r in rows)
    todo = rework(cfg, pbi, read_spec) if (steps_done and read_spec) else []
    done = steps_done and not todo
    blocked_out = [{"step": step_name(cfg, r), "why": progress.state_of(r)[1],
                    "unknown": progress.state_of(r)[0] == "unknown",
                    "transient": any(t in progress.state_of(r)[1] for t in TRANSIENT)} for r in blocked]
    rw = None
    if todo and read_spec and not nxt and not waiting:   # G77: the demo has open findings: plan a rework round
        rw = rework_state(cfg, read_spec("plan.md"), read_spec(todo[0]["file"]))
        if rw and rw["state"] == "needed":
            row = next((r for r in rows if r["role"] == rw["step"]), None)
            pr = ((row or {}).get("pr") or "").split()
            if pr and pr[-1] == "open":   # the rework PR of the TL waits for a person
                waiting.append({"step": step_name(cfg, row) + " (rework)", "pr": pr[0], "role": rw["step"],
                                "task": None, "comments": False, "code": False,
                                "what": "review and merge the PR", "detail": ""})
            else:
                nxt.append({"step": step_name(cfg, row or {"role": rw["step"]}) + " (rework round "
                            f"{rw['round']})", "role": rw["step"], "task": None, "rework": True,
                            "command": run_cmd(pbi, {"role": rw["step"], "task": None, "gate": "READY"})
                            + " --rework"})
        elif rw and rw["state"] == "stale":
            blocked_out.append({"step": "rework", "unknown": False, "transient": True,
                                "why": f"{todo[0]['file']} is stale; waiting for the steps before it to run again"})
        elif rw and rw["state"] == "added":   # merged: CI marks the steps downstream of plan.md stale
            blocked_out.append({"step": "rework", "unknown": False, "transient": True,
                                "why": f"round {rw['round'] - 1} is in plan.md; waiting for the downstream steps "
                                       "to be marked stale"})
    return {"pbi": str(pbi), "workflow": wf["name"], "done": done, "rework": todo, "next": nxt, "waiting": waiting,
            "blocked": blocked_out, "rework_round": rw,
            "drift": drift, "progress_file": "present" if record_text else "missing"}


def render(p: dict) -> str:
    lines = [f"PBI {p['pbi']}, workflow {p['workflow']}"]
    if p["done"]:
        lines.append("All steps are done.")
    for r in p.get("rework", []):
        rw = p.get("rework_round") or {}
        tail = {"needed": f"The TL plans rework round {rw.get('round')} for {', '.join(rw.get('findings') or [])}.",
                "added": "The round is in plan.md. The steps after plan.md are marked stale, then they run again.",
                "exhausted": f"{rw.get('max_rounds')} rework rounds are used. A person decides (after a fix "
                             f"outside the repo: harness plan --pbi {p['pbi']} --rerun STEP)."}.get(
            rw.get("state"), "Log the follow-up tasks (bugs and new requirements) in the specs, then run the steps again.")
        lines.append(f"rework needed: {r['file']} has {r['field']} = {r['value']}, the PBI needs {r['wanted']}. {tail}")
    if p["progress_file"] == "missing":
        lines.append(f"The progress file is missing. Run: harness init --pbi {p['pbi']}")
    for d in p["drift"]:
        lines.append(f"drift: {d['step']} is '{d['recorded']}' in progress.md, '{d['live']}' now. The next spec PR fixes the file.")
    for w in p["waiting"]:
        lines.append(f"waiting for a person: {w['step']} {w['pr']}: {w['what']}")
    for n in p["next"]:
        lines.append(f"next: {n['command']}")
    if not p["next"] and not p["waiting"] and not p["done"] and not p.get("rework"):
        why = "; ".join(f"{b['step']}: {b['why']}" for b in p["blocked"][:4])
        lines.append("Nothing can run now." + (f" {why}" if why else ""))
    return "\n".join(lines)



# ---------------------------------------------------------------- watch loop (G62)

class Busy(RuntimeError):
    """Another watcher runs for this PBI."""


class Lock:
    """One watcher per PBI: a pid file. A pid that no longer runs is taken over."""

    def __init__(self, path: Path):
        self.path = path

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                pid = int(self.path.read_text().strip())
                os.kill(pid, 0)
            except (ValueError, ProcessLookupError):
                pass  # empty file or a dead pid: stale
            else:
                raise Busy(f"another watcher runs for this PBI (pid {pid}); stop it, or remove {self.path}")
        self.path.write_text(str(os.getpid()))
        return self

    def __exit__(self, *exc):
        try:
            if self.path.read_text().strip() == str(os.getpid()):
                self.path.unlink()
        except OSError:
            pass


def _line(p: dict) -> str:
    """One line that says where the PBI waits. The watcher prints it only when it changes."""
    if p["waiting"]:
        return "waiting: " + "; ".join(f"{w['step']} {w['pr']} ({'comments to answer' if w['comments'] else 'merge'})"
                                       for w in p["waiting"])
    why = "; ".join(f"{b['step']}: {b['why']}" for b in p["blocked"][:3])
    return "waiting: " + (why or "nothing to run")


def watch(get_plan, run, *, sleep=time.sleep, out=print, poll: int = 60, respond: bool = True,
          unknown_retries: int = 3, once: bool = False, init=None, complete=None, each=None,
          merge: bool = False) -> dict:
    """Run the workflow of one PBI until a person is needed. Returns {"stop": reason, "code": exit code}.

    get_plan() -> the dict of `plan`; run(kind, item) -> exit code, kind is "run" or "respond"; both are
    injected, so the loop runs in tests without GitHub or an agent. It stops only when: every step is done,
    a run needs a human or fails, a step is blocked with nothing in review, or GitHub does not answer
    `unknown_retries` times in a row. A merge by a person is seen on the next poll."""
    last_line, unknown, tried, ran = None, 0, set(), {}
    if init:
        try:
            init()
        except Exception as exc:  # the progress file never blocks the work
            out(f"warning: progress file not created: {exc}")
    while True:
        p = get_plan()
        if each:
            try:
                each(p)
            except Exception as exc:  # a side task never stops the work
                out(f"warning: {exc}")
        if p.get("rework") and not p["next"] and not p["waiting"] and \
                not any(b.get("transient") for b in p["blocked"]):
            r = p["rework"][0]
            rw = p.get("rework_round") or {}
            why = (f"{rw['max_rounds']} rework rounds are used (G77). A person decides: add tasks or requirements "
                   "by hand, accept the findings, or rerun a step after a fix outside the repo "
                   f"(--rerun STEP)" if rw.get("state") == "exhausted" else
                   "The demo found bugs or missing requirements, and this workflow has no `rework:` step. "
                   "Add the follow-up tasks")
            out(f"stop: every step is merged, but {r['file']} has {r['field']} = {r['value']} (need {r['wanted']}). "
                f"{why}, then run this command again.")
            return {"stop": "rework", "code": 1}
        if p["done"]:
            out(f"PBI {p['pbi']}: all steps are done.")
            if complete:
                try:
                    complete()
                    out("the issue: Project status Done, running labels off.")
                except Exception as exc:  # the work is done; the issue is only a view
                    out(f"warning: the issue was not updated: {exc}. Run: harness complete --pbi {p['pbi']}")
            return {"stop": "done", "code": 0}
        item = p["next"][0] if p["next"] else None
        if item:
            # G86: a rework round runs the plan step again; it is not a repeat of the plan run before it
            key = (item["role"], item.get("task"), item["step"] if item.get("rework") else None)
            if key in ran:  # it ran, and the step is ready again: GitHub may lag, or the run opened no PR
                if ran[key] == 1:
                    ran[key] = 2
                    out(f"{item['step']} ran and is ready again; GitHub may lag. Checking again in {poll}s")
                    sleep(poll)
                    continue
                out(f"stop: {item['step']} ran and is still ready. Check its PR and the run log.")
                return {"stop": "no-progress", "code": 1}
            if item.get("rework"):   # G90: after a new round, every later step is due again
                ran = {}
            ran[key] = 1
            out(f"\n▶ {item['step']}: {item['command']}")
            code = run("run", item)
            if code != 0:
                out(f"stop: {item['step']} needs a person (exit {code}). See the output above.")
                return {"stop": "needs-human", "code": 1}
            last_line, unknown = None, 0
            if once:
                return {"stop": "once", "code": 0}
            continue
        todo = [w for w in p["waiting"] if respond and w["comments"] and (w["pr"], w["detail"]) not in tried]
        if todo:
            w = todo[0]
            tried.add((w["pr"], w["detail"]))
            out(f"\n▶ {w['step']} {w['pr']}: reviewers wrote ({w['detail']}). The agent answers.")
            code = run("respond", w)
            if code != 0:
                out(f"stop: the reply to {w['pr']} needs a person (exit {code}). See the output above.")
                return {"stop": "needs-human", "code": 1}
            last_line = None
            if once:
                return {"stop": "once", "code": 0}
            continue
        if merge and p["waiting"]:  # autopilot (G80): merge the PRs whose checks are green
            merged = [w for w in p["waiting"] if run("merge", w) == 0]
            if merged:
                out("autopilot merged: " + ", ".join(w["pr"] for w in merged))
                last_line, unknown = None, 0
                if once:
                    return {"stop": "once", "code": 0}
                continue
        if not p["waiting"]:
            if any(b.get("unknown") for b in p["blocked"]) and unknown < unknown_retries:
                unknown += 1
                out(f"GitHub did not answer ({unknown}/{unknown_retries}); asking again in {poll}s")
            elif any(b.get("transient") for b in p["blocked"]):
                unknown = 0
                line = "checks still run on a merged file: " + "; ".join(
                    b["why"] for b in p["blocked"] if b.get("transient"))
                if line != last_line:
                    out(line + f" (checking every {poll}s, Ctrl-C stops)")
                    last_line = line
            else:
                out("stop: " + _line(p).removeprefix("waiting: "))
                return {"stop": "blocked", "code": 1}
        else:
            unknown = 0
            line = _line(p)
            if line != last_line:
                out(line + f" (checking every {poll}s, Ctrl-C stops)")
                last_line = line
        if once:
            return {"stop": "once", "code": 0}
        sleep(poll)
