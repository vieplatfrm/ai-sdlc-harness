"""Handoffs: requests that one role passes to a later role (G41).

A reviewer can ask a role for work that a later role owns (for example "add a user-flow diagram"
on the PO PR). The agent replies with the action `handoff` and names the later role. The harness
then adds a row to `specs/<pbi>/handoffs.md` and commits it with the role's PR. The later role
sees its open handoffs in its prompt and must answer each one in `.harness/handoff-answers.json`
(`done` or `declined`). The Stop hook and finish check this. The harness writes the answer into
the file. Only the harness writes handoffs.md; the agents never do.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from harness import config as hc

FILE = "specs/{pbi}/handoffs.md"
ANSWERS_FILE = ".harness/handoff-answers.json"
NEW_FILE = ".harness/handoffs.json"      # requests that this run passes to a later step (G69)
MAX_REQUEST_CHARS = 200
ANSWER_ACTIONS = ("done", "declined")
COLUMNS = ("ID", "From", "To", "Request", "Source", "Status", "Answer")
_ROW_RE = re.compile(r"^\|\s*H-\d+\s*\|")


def path(pbi) -> str:
    return FILE.format(pbi=pbi)


def _cell(text) -> str:
    return " ".join(str(text or "").split()).replace("|", "\\|")


def _split(line: str) -> list[str]:
    cells = re.split(r"(?<!\\)\|", line.strip()[1:-1] if line.strip().endswith("|") else line.strip()[1:])
    return [c.strip().replace("\\|", "|") for c in cells]


def read(work_dir: Path, pbi) -> list[dict]:
    p = Path(work_dir) / path(pbi)
    if not p.is_file():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if _ROW_RE.match(line):
            cells = _split(line)
            if len(cells) >= len(COLUMNS):
                rows.append(dict(zip((c.lower() for c in COLUMNS), cells)))
    return rows


def write(work_dir: Path, pbi, rows: list[dict]) -> Path:
    p = Path(work_dir) / path(pbi)
    p.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"# Handoffs: PBI #{pbi}",
        "",
        "Requests that a role passed to a later role. The harness writes this file. Do not edit it.",
        "",
        "| " + " | ".join(COLUMNS) + " |",
        "|" + "---|" * len(COLUMNS),
    ]
    for r in rows:
        lines.append("| " + " | ".join(_cell(r.get(c.lower())) for c in COLUMNS) + " |")
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def open_for(work_dir: Path, pbi, role: str) -> list[dict]:
    return [r for r in read(work_dir, pbi) if r["to"] == role and r["status"] == "open"]


def later_roles(cfg: dict, role: str) -> list[str]:
    """Roles after `role` whose outputs are all in the specs repo: they can take a handoff."""
    order = hc.roles(cfg)
    after = order[order.index(role) + 1:] if role in order else []
    return [r for r in after if all(o.repo == "specs" for o in hc.role_outputs(cfg, r))]


def add(work_dir: Path, pbi, frm: str, to: str, request: str, source: str) -> str:
    rows = read(work_dir, pbi)
    for r in rows:   # a new run of the same step must not repeat a request that is still open
        if (r["from"], r["to"], r["request"], r["status"]) == (frm, to, _cell(request), "open"):
            return r["id"]
    nums = [int(r["id"][2:]) for r in rows if r["id"][2:].isdigit()]
    hid = f"H-{(max(nums) if nums else 0) + 1:02d}"
    rows.append({"id": hid, "from": frm, "to": to, "request": request, "source": source,
                 "status": "open", "answer": ""})
    write(work_dir, pbi, rows)
    return hid


def apply_answers(work_dir: Path, pbi, role: str, answers, where: str = "") -> list[str]:
    """Write the role's answers into handoffs.md. Returns the ids it closed."""
    if not isinstance(answers, list):
        return []
    rows, done = read(work_dir, pbi), []
    by_id = {a.get("id"): a for a in answers if isinstance(a, dict)}
    for r in rows:
        a = by_id.get(r["id"])
        if a and r["to"] == role and r["status"] == "open" and a.get("action") in ANSWER_ACTIONS:
            r["status"] = a["action"]
            r["answer"] = f"{(a.get('body') or '').strip()}{f' ({where})' if where else ''}"
            done.append(r["id"])
    if done:
        write(work_dir, pbi, rows)
    return done


def read_answers(work_dir: Path):
    p = Path(work_dir) / ANSWERS_FILE
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return f"not valid JSON: {exc}"


def check_answers(cfg: dict, open_rows: list[dict], answers) -> list[str]:
    """Every open handoff to the role has one answer (Stop hook and finish, P11)."""
    from harness import validators as v
    from harness.validators.text import check_ste

    if not open_rows:
        return []
    if answers is None:
        return [f"{ANSWERS_FILE} is missing. Answer each open handoff to you: "
                + ", ".join(r["id"] for r in open_rows) + " (handoff skill)"]
    if isinstance(answers, str):
        return [f"{ANSWERS_FILE}: {answers}"]
    if not isinstance(answers, list):
        return [f"{ANSWERS_FILE} must be a JSON list of {{id, action, body}}"]
    limit = int((cfg.get("budgets") or {}).get("review_reply_lines", 5))
    ids = {r["id"] for r in open_rows}
    out, seen = [], set()
    for i, a in enumerate(answers):
        hid = a.get("id") if isinstance(a, dict) else None
        if hid not in ids:
            out.append(f"answer {i + 1}: unknown handoff id {hid!r}. Open handoffs: {', '.join(sorted(ids))}")
            continue
        if hid in seen:
            out.append(f"answer {hid}: more than one answer")
        seen.add(hid)
        if a.get("action") not in ANSWER_ACTIONS:
            out.append(f"answer {hid}: action must be one of {', '.join(ANSWER_ACTIONS)}")
        body = (a.get("body") or "").strip()
        if not body:
            out.append(f"answer {hid}: body is empty")
            continue
        n = sum(1 for ln in body.splitlines() if ln.strip())
        if n > limit:
            out.append(f"answer {hid}: {n} lines, budget {limit} (budgets.review_reply_lines)")
        out += [f"answer {hid}: {f.message}" for f in check_ste(v.Context(cfg=cfg, text=body))
                if f.severity == v.ERROR]
    out += [f"handoff {hid}: no answer" for hid in sorted(ids - seen)]
    return out


# ---------------------------------------------------------------- new handoffs in a normal run (G69)

def read_new(work_dir: Path):
    p = Path(work_dir) / NEW_FILE
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return f"not valid JSON: {exc}"


def check_new(cfg: dict, role: str, new) -> list[str]:
    """`.harness/handoffs.json` is optional: a list of {to, request}. `to` is a later step of the workflow whose
    outputs are all in the specs repo. The request is one line."""
    if new is None:
        return []
    if isinstance(new, str):
        return [f"{NEW_FILE}: {new}"]
    if not isinstance(new, list):
        return [f"{NEW_FILE} must be a JSON list of {{to, request}}"]
    later = later_roles(cfg, role)
    out = []
    for i, item in enumerate(new, start=1):
        if not isinstance(item, dict):
            out.append(f"handoff {i}: must be an object {{to, request}}")
            continue
        if item.get("to") not in later:
            out.append(f"handoff {i}: 'to' must be a later step with spec outputs: {', '.join(later) or 'none'}")
        request = str(item.get("request") or "").strip()
        if not request or "\n" in request or len(request) > MAX_REQUEST_CHARS:
            out.append(f"handoff {i}: 'request' is one line of {MAX_REQUEST_CHARS} characters or fewer")
    return out
