"""PR discussion: the role agent answers its reviewers (plan section 4).

A review run reads the PR, finds the open items, and writes them to
.harness/review.json. The agent changes its artifact where a reviewer is right and
writes one reply per item to .harness/replies.json. The harness (never the agent,
P4) checks the replies and posts them.

Every reply the harness posts carries a marker:

    <!-- harness:reply-to:<item id> run:<run_id> -->

The harness knows its own comments by this marker, not by the author: a local run
posts with the person's own token.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

REVIEW_FILE = ".harness/review.json"
REVIEW_MD = ".harness/review.md"
REPLIES_FILE = ".harness/replies.json"
ACTIONS = ("changed", "answered", "declined", "question", "handoff")   # handoff: to a later role (G41)
MARKER_RE = re.compile(r"<!-- harness:reply-to:(?P<id>[\w:-]+) run:(?P<run>[^ ]+) -->")
SKIP_REVIEW_STATES = ("APPROVED", "DISMISSED", "PENDING")


def marker(item_id: str, run_id: str) -> str:
    return f"<!-- harness:reply-to:{item_id} run:{run_id} -->"


def is_harness(body: str | None) -> bool:
    return bool(MARKER_RE.search(body or ""))


def strip_marker(body: str | None) -> str:
    return MARKER_RE.sub("", body or "").strip()


def _all_bodies(data: dict) -> list[str]:
    out = [c.get("body") for t in data.get("threads") or [] for c in t.get("comments") or []]
    out += [c.get("body") for c in data.get("conversation") or []]
    out += [r.get("body") for r in data.get("reviews") or []]
    return [b or "" for b in out]


def answered_ids(data: dict) -> set[str]:
    return {m.group("id") for b in _all_bodies(data) for m in MARKER_RE.finditer(b)}


def rounds(data: dict) -> int:
    """How many harness runs have replied on this PR."""
    return len({m.group("run") for b in _all_bodies(data) for m in MARKER_RE.finditer(b)})


def _human(c: dict) -> bool:
    return c.get("author_type") != "Bot" and not is_harness(c.get("body"))


# A reviewer chooses an Open Question option with a line of its own: `Q2: B` (G38).
DECISION_RE = re.compile(r"^[ \t]*[*_]*(Q-?\d+)[*_]*[ \t]*[:=][ \t]*[*_]*([A-Za-z])[*_]*[ \t]*\.?[ \t]*$", re.M | re.I)


def reviewer_decisions(items: list[dict]) -> list[dict]:
    """`Q2: B` lines in the human comments of the open items: the latest one per question and
    file (G39: a thread repeats its earlier comments). A thread item carries its file path:
    its choices apply to that file only."""
    out: dict[tuple, dict] = {}
    for it in items:
        for c in it.get("conversation") or []:
            if c.get("harness"):
                continue
            for m in DECISION_RE.finditer(c.get("body") or ""):
                digits = "".join(ch for ch in m.group(1) if ch.isdigit())
                d = {"qid": f"Q{int(digits)}", "option": m.group(2).upper(),
                     "author": c.get("author") or "reviewer", "path": it.get("path")}
                out.pop((d["qid"], d["path"]), None)   # re-insert: the order follows the latest choice
                out[(d["qid"], d["path"])] = d
    return list(out.values())


def open_items(data: dict) -> list[dict]:
    """The comments that wait for the agent, oldest first.

    - thread: unresolved, and its last comment is by a human (not the harness, not a bot)
    - conversation comment or review body: by a human, and no harness reply names its id
    """
    answered = answered_ids(data)
    items: list[dict] = []
    for t in data.get("threads") or []:
        comments = t.get("comments") or []
        if t.get("resolved") or not comments or not _human(comments[-1]):
            continue
        items.append({
            "id": f"t{comments[0]['id']}", "kind": "thread", "reply_to": comments[0]["id"],
            "path": t.get("path"), "line": t.get("line"), "outdated": bool(t.get("outdated")),
            "created": comments[-1].get("created"),
            "conversation": [{"author": c.get("author"), "body": strip_marker(c.get("body")),
                              "harness": is_harness(c.get("body"))} for c in comments],
        })
    for c in data.get("conversation") or []:
        if _human(c) and (c.get("body") or "").strip() and f"c{c['id']}" not in answered:
            items.append({"id": f"c{c['id']}", "kind": "conversation", "created": c.get("created"),
                          "conversation": [{"author": c.get("author"), "body": c["body"].strip()}]})
    for r in data.get("reviews") or []:
        if (r.get("state") in SKIP_REVIEW_STATES or not _human(r) or not (r.get("body") or "").strip()
                or f"r{r['id']}" in answered):
            continue
        items.append({"id": f"r{r['id']}", "kind": "review", "state": r.get("state"),
                      "created": r.get("created"),
                      "conversation": [{"author": r.get("author"), "body": r["body"].strip()}]})
    return sorted(items, key=lambda i: i.get("created") or "")


def render_md(pr, items: list[dict]) -> str:
    """The same items, for the agent to read."""
    out = [f"# Review of PR #{pr}", "",
           f"{len(items)} item(s) wait for your reply. Answer each one in {REPLIES_FILE} "
           "(review-reply skill).", ""]
    for it in items:
        where = f" on `{it['path']}` line {it.get('line') or '?'}" if it["kind"] == "thread" else ""
        old = " (outdated: the line changed since)" if it.get("outdated") else ""
        out.append(f"## {it['id']}: {it['kind']}{where}{old}")
        for c in it["conversation"]:
            who = "you (earlier reply)" if c.get("harness") else (c.get("author") or "?")
            out.append(f"**{who}:**")
            out += [f"> {line}" if line else ">" for line in (c.get("body") or "").splitlines()]
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def settings(cfg: dict) -> dict:
    r = cfg.get("review") or {}
    return {"discussion": r.get("discussion", True) not in (False, "off"),
            "max_agent_rounds": int(r.get("max_agent_rounds", 5))}


def write_review(work_dir: Path, pr, repo: str, branch: str, items: list[dict], head_sha: str = "",
                 url: str = "", stop: str | None = None) -> None:
    """stop: why the agent must not run ("nothing to answer", the round limit)."""
    hdir = Path(work_dir) / ".harness"
    hdir.mkdir(exist_ok=True)
    (Path(work_dir) / REVIEW_FILE).write_text(json.dumps(
        {"pr": int(pr), "repo": repo, "branch": branch, "head_sha": head_sha, "url": url,
         "stop": stop, "items": items}, indent=2), encoding="utf-8")
    (Path(work_dir) / REVIEW_MD).write_text(render_md(pr, items), encoding="utf-8")
    (Path(work_dir) / REPLIES_FILE).unlink(missing_ok=True)


def clear_review(work_dir: Path) -> None:
    for rel in (REVIEW_FILE, REVIEW_MD, REPLIES_FILE):
        (Path(work_dir) / rel).unlink(missing_ok=True)


def outputs_changed(work_dir: Path, head_sha: str) -> bool:
    """The run changed files (uncommitted, or new commits since the PR head)."""
    from harness import gitutil
    wd = Path(work_dir)
    if gitutil.git(wd, "status", "--porcelain").strip():  # .harness/ is in info/exclude
        return True
    return bool(head_sha) and gitutil.git(wd, "rev-parse", "HEAD").strip() != head_sha


def read_review(work_dir: Path) -> dict | None:
    p = Path(work_dir) / REVIEW_FILE
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


def read_replies(work_dir: Path):
    """The agent's replies: a list, or None when the file is missing. A broken file is returned
    as a string, so that check_replies can say what is wrong."""
    p = Path(work_dir) / REPLIES_FILE
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return f"not valid JSON: {exc}"
    return data.get("replies") if isinstance(data, dict) else data


def hands_off(reply: dict) -> bool:
    """G42: a reply hands work to a later role when its action is `handoff` or it has `to`/`request`.
    So a `changed` or `answered` reply can do its own part and pass the rest on."""
    return isinstance(reply, dict) and (reply.get("action") == "handoff"
                                        or bool(reply.get("to") or reply.get("request")))


_DEFERS_RE = r"\b(?:chooses?|decides?|selects?|picks?|will (?:choose|decide|select|pick|design|define))\b"


def defers_to(body: str, later: list[str], cfg: dict | None = None) -> str | None:
    """G42: the later step that a reply says will choose or decide something, if any. People name the role
    ("the SA chooses"), so a step is found by its id, its role and its label."""
    names: dict[str, str] = {}
    for r in later:
        rc = (cfg or {}).get("roles", {}).get(r) or {}
        base = str(rc.get("role") or r)
        for n in (r, base, rc.get("label")):
            if n:
                names.setdefault(str(n).upper(), r)
        if base.startswith("qe"):
            names.setdefault("QE", r)
    if not names:
        return None
    role_re = re.compile(r"\b(" + "|".join(sorted(map(re.escape, names), key=len, reverse=True)) + r")\b")
    for sentence in re.split(r"(?<=[.!?])\s+", body):
        m = role_re.search(sentence)
        if m and re.search(_DEFERS_RE, sentence[m.end():], re.I):
            return names[m.group(1)]
    return None


def reply_body(label: str, reply: dict, item: dict, run_id: str, sha: str | None = None,
               to_label: str | None = None) -> str:
    """The comment the harness posts for one reply."""
    head = f"**{label} agent** ({reply['action']}"
    if reply.get("handoff_id"):   # G42: any reply can hand off
        head += f" to {to_label or str(reply.get('to', '')).upper()}, {reply['handoff_id']}"
    head += f", commit {sha[:7]})" if sha else ")"   # G37: any reply of a run that pushed names the commit
    quote = ""
    if item["kind"] != "thread":  # a PR comment does not sit under the comment it answers
        last = item["conversation"][-1]
        lines = [ln for ln in (last.get("body") or "").splitlines() if ln.strip()]
        # G43: a comment that quotes an earlier reply starts with "> …"; quote the reviewer's own words
        first = next((ln for ln in lines if not ln.lstrip().startswith(">")), lines[0] if lines else "")
        quote = f"> {last.get('author')}: {first[:120]}\n\n"
    return f"{quote}{head}: {reply['body'].strip()}\n\n{marker(item['id'], run_id)}"


def check_replies(cfg: dict, review: dict, replies, changed: bool, role: str | None = None) -> list[str]:
    """Problems with the agent's replies (Stop hook and finish, P11)."""
    from harness import validators as v
    from harness.validators.text import check_ste

    if replies is None:
        return [f"{REPLIES_FILE} is missing. Write one reply per item in {REVIEW_MD}"]
    if isinstance(replies, str):
        return [f"{REPLIES_FILE}: {replies}"]
    if not isinstance(replies, list):
        return [f"{REPLIES_FILE} must be a JSON list of {{id, action, body}}"]
    limit = int((cfg.get("budgets") or {}).get("review_reply_lines", 5))
    items = {it["id"]: it for it in review.get("items") or []}
    out: list[str] = []
    seen: set[str] = set()
    for i, r in enumerate(replies):
        rid = r.get("id") if isinstance(r, dict) else None
        if rid not in items:
            out.append(f"reply {i + 1}: unknown item id {rid!r}. Use the ids in {REVIEW_MD}")
            continue
        if rid in seen:
            out.append(f"reply {rid}: more than one reply for this item")
        seen.add(rid)
        if r.get("action") not in ACTIONS:
            out.append(f"reply {rid}: action must be one of {', '.join(ACTIONS)}")
        body = (r.get("body") or "").strip()
        if not body:
            out.append(f"reply {rid}: body is empty")
            continue
        n = sum(1 for ln in body.splitlines() if ln.strip())
        if n > limit:
            out.append(f"reply {rid}: {n} lines, budget {limit} (budgets.review_reply_lines)")
        out += [f"reply {rid}: {f.message}" for f in check_ste(v.Context(cfg=cfg, text=body))
                if f.severity == v.ERROR]
        if r.get("action") == "changed" and not changed:
            out.append(f"reply {rid}: action 'changed', but your outputs have no change")
        from harness import handoffs
        later = handoffs.later_roles(cfg, role) if role else []
        if not hands_off(r):
            who = defers_to(body, later, cfg)
            if who:
                label = ((cfg.get("roles") or {}).get(who) or {}).get("label") or who.upper()
                out.append(f"reply {rid}: it says that the {label} chooses or decides something. "
                           f"Pass it on: add 'to': '{who}' and 'request' (one line), and the harness records "
                           "it in handoffs.md. Or remove that sentence (review-reply skill)")
        else:
            if r.get("to") not in later:
                out.append(f"reply {rid}: a handoff needs 'to': one of the later spec roles "
                           f"({', '.join(later) or 'none'})")
            req = " ".join(str(r.get("request") or "").split())
            if not req or len(req) > 200:
                out.append(f"reply {rid}: a handoff needs 'request': one line of 200 characters or fewer")
    out += [f"item {iid}: no reply" for iid in items if iid not in seen]
    return out
