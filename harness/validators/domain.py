"""Domain validators: gherkin, iso29148, iso25010, views, asvs, trace, diagrams."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from harness import markdown as md
from harness.validators import WARN, Context, Finding, validator
from harness.validators.text import _norm, data

SCENARIO_RE = re.compile(r"^\s*(Scenario(?: Outline| Template)?|Example):", re.I)
STEP_RE = re.compile(r"^\s*(Given|When|Then|And|But|\*)\s")
REQ_TAG_RE = re.compile(r"@REQ-\d+")


# ---------------------------------------------------------------- gherkin

@validator("gherkin")
def check_gherkin(ctx: Context) -> list[Finding]:
    v = "gherkin"
    out: list[Finding] = []
    blocks = md.code_blocks(ctx.body, "gherkin")
    if not blocks:
        return [Finding(v, "no ```gherkin block found")]
    tagged: set[str] = set()
    for _, content, start in blocks:
        lines = content.splitlines()
        if not any(ln.strip().startswith("Feature:") for ln in lines):
            out.append(Finding(v, "gherkin block has no 'Feature:'", line=start + ctx.body_offset))
        pending_tags: list[str] = []
        scen: dict | None = None
        scenarios: list[dict] = []
        for i, raw in enumerate(lines, start=start + 1):
            t = raw.strip()
            if t.startswith("@"):
                pending_tags.extend(t.split())
                continue
            if SCENARIO_RE.match(t):
                scen = {"line": i, "tags": pending_tags, "steps": set()}
                scenarios.append(scen)
                pending_tags = []
                continue
            if t.startswith(("Feature:", "Rule:", "Background:")):
                pending_tags, scen = [], None
                continue
            sm = STEP_RE.match(raw)
            if sm and scen is not None:
                scen["steps"].add(sm.group(1))
        for s in scenarios:
            line = s["line"] + ctx.body_offset
            reqs = [tg for tg in s["tags"] if REQ_TAG_RE.fullmatch(tg)]
            if not reqs:
                out.append(Finding(v, "scenario has no @REQ-nn tag", line=line))
            tagged.update(md.referenced_ids(" ".join(reqs), "REQ", tagged=True))
            for kw in ("When", "Then"):
                if kw not in s["steps"]:
                    out.append(Finding(v, f"scenario has no '{kw}' step", line=line))
    for rid, line in md.defined_ids(ctx.body, "REQ").items():
        if rid not in tagged:
            out.append(Finding(v, f"{rid} has no scenario with tag @{rid}", line=line + ctx.body_offset))
    return out


# ---------------------------------------------------------------- ISO/IEC/IEEE 29148

def requirement_rows(body: str) -> list[tuple[int, str, str]]:
    """(line, ID, statement) for each REQ defined in a table row or a heading."""
    rows = []
    for ln in md.scan(body):
        if ln.in_code:
            continue
        t = ln.text.strip()
        m = re.match(r"^\|\s*[*_`]*(REQ-\d+)[*_`]*\s*\|", t)
        if m:
            cells = md.split_row(t)
            rows.append((ln.no, m.group(1), cells[1] if len(cells) > 1 else ""))
            continue
        m = re.match(r"^#{2,6}\s+[*_`]*(REQ-\d+)[*_`]*[.:]?\s*(.*)$", t)
        if m:
            rows.append((ln.no, m.group(1), m.group(2)))
    return rows


@validator("iso29148")
def check_iso29148(ctx: Context) -> list[Finding]:
    v = "iso29148"
    d = data()["iso29148"]
    out: list[Finding] = []
    rows = requirement_rows(ctx.body)
    if not rows:
        return [Finding(v, "no requirements found. Define each one as '| REQ-nn | statement |'")]
    for line, rid, text in rows:
        low = f" {text.lower()} "
        for word in d["vague"]:
            if re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", low):
                out.append(Finding(v, f"{rid}: vague word '{word}'. State a measurable value",
                                   line=line + ctx.body_offset))
        modals = sum(len(re.findall(rf"\b{m}\b", low)) for m in d["modal_verbs"])
        if modals == 0:
            out.append(Finding(v, f"{rid}: no 'shall' or 'must'. Write one clear statement",
                               WARN, line=line + ctx.body_offset))
        elif modals > 1:
            out.append(Finding(v, f"{rid}: {modals} statements in one requirement. Split it",
                               line=line + ctx.body_offset))
    return out


@validator("iso25010")
def check_iso25010(ctx: Context) -> list[Finding]:
    """Each quality characteristic has a measurable target or `N/A: <reason>`."""
    v = "iso25010"
    chars = data()["iso25010"]["characteristics"]
    rows: dict[str, tuple[list[str], int]] = {}
    for sec in md.sections(ctx.body, level=2):
        title = _norm(sec.title)
        if any(k in title for k in ("quality", "nfr", "non-functional")):
            for r in md.table_rows([ln.text for ln in sec.lines]):
                if r:
                    rows[_norm(r[0])] = (r, sec.line)
    if not rows:
        return [Finding(v, "no quality (NFR) table found")]
    out = []
    for c in chars:
        hit = rows.get(_norm(c))
        if not hit:
            out.append(Finding(v, f"quality characteristic '{c}' is missing"))
            continue
        row, line = hit
        target = " ".join(row[1:])
        if not (re.search(r"\d", target) or "N/A:" in target):
            out.append(Finding(v, f"'{c}' has no measurable target (a number) or 'N/A: <reason>'",
                               line=line + ctx.body_offset))
    return out


# ---------------------------------------------------------------- 4+1 views

@validator("views")
def check_views(ctx: Context) -> list[Finding]:
    v = "views"
    d = data()["views_4plus1"]
    secs = {_norm(s.title): s for s in md.sections(ctx.body, level=2)}
    out = []
    for name in d["required"] + d["optional"]:
        sec = secs.get(_norm(name))
        if sec is None:
            out.append(Finding(v, f"missing view '## {name}'"))
            continue
        line = sec.line + ctx.body_offset
        if sec.is_na():
            if name in d["required"]:
                out.append(Finding(v, f"'{name}' is required and cannot be N/A", line=line))
            continue
        if not re.search(r"!\[[^\]]*\]\([^)]+\.svg\)", sec.text()):
            out.append(Finding(v, f"'{name}' has no diagram (![..](diagrams/...svg)) and is not N/A",
                               line=line))
        if name in d["required"] and ctx.template != "project-architecture" and not md.referenced_ids(sec.text(), "REQ"):
            out.append(Finding(v, f"'{name}' does not reference any REQ-nn", line=line))
    return out


# ---------------------------------------------------------------- STRIDE + ASVS

@validator("asvs")
def check_asvs(ctx: Context) -> list[Finding]:
    v = "asvs"
    sec_cfg = (ctx.cfg.get("instructions") or {}).get("security") or {}
    version = str(sec_cfg.get("controls", "asvs-5.0.0")).split("-", 1)[-1]
    out = []
    for m in re.finditer(r"\bv(\d+\.\d+\.\d+)-\d+\.\d+\.\d+\b", ctx.body):
        if m.group(1) != version:
            line = ctx.body[:m.start()].count("\n") + 1 + ctx.body_offset
            out.append(Finding(v, f"ASVS ID {m.group(0)} uses version {m.group(1)}, config is {version}",
                               line=line))
    threats = [s for s in md.sections(ctx.body, level=2) if "threat" in _norm(s.title)]
    if not threats:
        return out + [Finding(v, "no '## Threats' section")]
    sec = threats[0]
    if sec.is_na():
        return out
    line = sec.line + ctx.body_offset
    rows = md.table_rows([ln.text for ln in sec.lines])
    if not rows:
        return out + [Finding(v, "threats section has no table", line=line)]
    cats = {_norm(c) for c in data()["stride"]["categories"]}
    letters = {c[0] for c in data()["stride"]["categories"]}
    for r in rows:
        joined = " | ".join(r)
        if not any(_norm(c) in cats or c.strip() in letters for c in r):
            out.append(Finding(v, f"threat row has no STRIDE category: '{joined[:60]}'", line=line))
        if not re.search(rf"\bv{re.escape(version)}-\d+\.\d+\.\d+\b", joined):
            out.append(Finding(v, f"threat row has no ASVS ID (v{version}-x.y.z): '{joined[:60]}'",
                               line=line))
    return out


# ---------------------------------------------------------------- traceability (P13)

def units_for(body: str, prefix: str) -> dict[str, str]:
    """Text that belongs to each defined ID: its table row, or its heading section."""
    units: dict[str, str] = {}
    lines = md.scan(body)
    head = re.compile(rf"^(#{{1,6}})\s+[*_`]*{re.escape(prefix)}-(\d+)\b")
    cell = re.compile(rf"^\|\s*[*_`]*{re.escape(prefix)}-(\d+)\b")
    for i, ln in enumerate(lines):
        if ln.in_code:
            continue
        m = cell.match(ln.text.strip())
        if m:
            units[md.norm_id(prefix, m.group(1))] = ln.text
            continue
        m = head.match(ln.text)
        if m:
            level = len(m.group(1))
            buf = [ln.text]
            for nxt in lines[i + 1:]:
                hm = None if nxt.in_code else md.HEADING_RE.match(nxt.text)
                if hm and len(hm.group(1)) <= level:
                    break
                buf.append(nxt.text)
            units[md.norm_id(prefix, m.group(2))] = "\n".join(buf)
    return units


@validator("trace")
def check_trace(ctx: Context) -> list[Finding]:
    v = "trace"
    rules = ((ctx.cfg.get("trace") or {}).get("rules") or {}).get(ctx.template or "")
    if not rules:
        return []
    out = []
    defines = rules.get("defines")
    refs = rules.get("must_reference") or []
    want = ", ".join(r + "-nn" for r in refs)
    if defines:
        units = units_for(ctx.body, defines)
        if not units:
            out.append(Finding(v, f"no {defines}-nn IDs defined (as a heading or a first table cell)"))
        for uid, text in units.items():
            if refs and not any(md.referenced_ids(text, r) for r in refs):
                out.append(Finding(v, f"{uid} does not reference any of {want}"))
    elif refs and not any(md.referenced_ids(ctx.body, r) for r in refs):
        out.append(Finding(v, f"artifact does not reference any of {want}"))
    cover = rules.get("covers_all_of")
    if cover:
        upstream = ctx.sibling(cover["defined_in"])
        if upstream is None:
            out.append(Finding(v, f"cannot read {cover['defined_in']} to check coverage"))
        else:
            expected = set(md.defined_ids(upstream, cover["id"]))
            missing = sorted(expected - md.referenced_ids(ctx.body, cover["id"]))
            if missing:
                out.append(Finding(v, f"no verdict for {', '.join(missing)}"))
    return out


# ---------------------------------------------------------------- diagrams (section 8)

SVG_HASH_RE = re.compile(r"source-sha256:\s*([0-9a-f]{64})")
DIAGRAM_SOURCES = (".excalidraw", ".html")


def source_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@validator("diagrams")
def check_diagrams(ctx: Context) -> list[Finding]:
    v = "diagrams"
    out = []
    for _, _, start in md.code_blocks(ctx.body, "mermaid"):
        out.append(Finding(v, "Mermaid is not used. Use the configured diagram notation",
                           line=start + ctx.body_offset))
    if ctx.path is None:
        return out
    base = ctx.path.parent
    for m in re.finditer(r"!\[[^\]]*\]\(([^)\s]+)\)", ctx.body):
        target = m.group(1)
        line = ctx.body[:m.start()].count("\n") + 1 + ctx.body_offset
        if re.match(r"^[a-z]+://", target):
            out.append(Finding(v, f"diagram must be a file in the repo, not a URL: {target}", line=line))
        elif not (base / target).is_file():
            out.append(Finding(v, f"linked diagram does not exist: {target}", line=line))
        elif not target.endswith(".svg"):
            out.append(Finding(v, f"link the rendered SVG, not {target}", line=line))
    ddir = base / "diagrams"
    if ddir.is_dir():
        for src in sorted(ddir.iterdir()):
            if src.suffix not in DIAGRAM_SOURCES:
                continue
            svg = src.with_suffix(".svg")
            if not svg.is_file():
                out.append(Finding(v, f"{src.name} has no rendered {svg.name}"))
                continue
            m = SVG_HASH_RE.search(svg.read_text(encoding="utf-8", errors="replace"))
            if not m:
                out.append(Finding(v, f"{svg.name} has no source-sha256 stamp. "
                                      "Run harness/diagrams/stamp_svg.py"))
            elif m.group(1) != source_hash(src):
                out.append(Finding(v, f"{svg.name} is older than {src.name}. Render it again"))
    return out


# ---------------------------------------------------------------- deploy and demo (release 1 of the demo loop)

REQUEST_KINDS = ("config", "secret", "resource", "migration")
REQUEST_STATUS = ("done", "pending-person", "declined")
FINDING_KINDS = ("bug", "requirement")
FINDING_SEVERITY = ("blocker", "major", "minor")
FINDING_STATUS = ("open", "closed")
_ROW = re.compile(r"^\|(.+)\|\s*$")


def table_rows(body: str, id_re: str) -> list[list[str]]:
    """The cells of each table row whose first cell matches id_re (the placeholder row is not matched)."""
    out = []
    for line in body.splitlines():
        m = _ROW.match(line.strip())
        if not m:
            continue
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", m.group(1))]
        if cells and re.fullmatch(id_re, cells[0]):
            out.append(cells)
    return out


def _requests_of_notes(ctx: Context) -> tuple[dict[str, list[str]], list[str]]:
    """{request id: cells} from the dev notes of every task, read in the code repo (merged code)."""
    found: dict[str, list[str]] = {}
    problems: list[str] = []
    repo = ctx.code_repo
    notes = sorted((repo / "docs" / "dev-notes").glob(f"{ctx.pbi}-*.md")) if repo and ctx.pbi else []
    for note in notes:
        for cells in table_rows(note.read_text(encoding="utf-8"), r"T-\d+\.\d+"):
            found[cells[0]] = cells
    return found, problems


@validator("deploy_requests")
def check_deploy_requests(ctx: Context) -> list[Finding]:
    """dev-notes: each deployment request has a task-scoped id and a known kind.
    deployment: every request in the dev notes has a row here with a known status."""
    v = "deploy_requests"
    out: list[Finding] = []
    if ctx.template == "dev-notes":
        for cells in table_rows(ctx.body, r"T-\d+\.\d+"):
            if len(cells) < 5:
                out.append(Finding(v, f"{cells[0]}: the row needs 5 cells (ID, Kind, Name, Environments, Purpose)"))
            elif cells[1] not in REQUEST_KINDS:
                out.append(Finding(v, f"{cells[0]}: kind '{cells[1]}' is not one of {', '.join(REQUEST_KINDS)}"))
            if ctx.task and not cells[0].startswith(f"{ctx.task}."):
                out.append(Finding(v, f"{cells[0]}: the id must start with the task ({ctx.task}.n)"))
        return out
    wanted, _ = _requests_of_notes(ctx)
    have = {c[0]: c for c in table_rows(ctx.body, r"T-\d+\.\d+")}
    for rid in sorted(set(wanted) - set(have)):
        out.append(Finding(v, f"{rid} ({wanted[rid][1] if len(wanted[rid]) > 1 else '?'} "
                              f"{wanted[rid][2] if len(wanted[rid]) > 2 else ''}) is in the dev notes and has no row in Deployment requests"))
    for rid, cells in have.items():
        if len(cells) < 5 or cells[3] not in REQUEST_STATUS:
            out.append(Finding(v, f"{rid}: status must be one of {', '.join(REQUEST_STATUS)}"))
        elif not cells[4]:
            out.append(Finding(v, f"{rid}: evidence is empty"))
    return out


@validator("findings")
def check_findings(ctx: Context) -> list[Finding]:
    """demo-report: findings are typed, tied to a REQ, and `open_findings` and the verdict agree with them."""
    v = "findings"
    out: list[Finding] = []
    rows = table_rows(ctx.body, r"F-\d+")
    front = ctx.front or {}
    reqs = set(md.defined_ids(ctx.sibling("requirements.md") or "", "REQ"))
    open_n = 0
    for cells in rows:
        fid = cells[0]
        if len(cells) < 6:
            out.append(Finding(v, f"{fid}: the row needs 6 cells (ID, Kind, REQ, Severity, Description, Status)"))
            continue
        _, kind, req, sev, desc, status = cells[:6]
        if kind not in FINDING_KINDS:
            out.append(Finding(v, f"{fid}: kind '{kind}' is not one of {', '.join(FINDING_KINDS)}"))
        if sev not in FINDING_SEVERITY:
            out.append(Finding(v, f"{fid}: severity '{sev}' is not one of {', '.join(FINDING_SEVERITY)}"))
        if status not in FINDING_STATUS:
            out.append(Finding(v, f"{fid}: status '{status}' is not one of {', '.join(FINDING_STATUS)}"))
        if not desc:
            out.append(Finding(v, f"{fid}: description is empty"))
        # a bug names the REQ it breaks; a missing requirement may say `new`
        if req.lower() != "new" and reqs and req not in reqs:
            out.append(Finding(v, f"{fid}: {req} is not a REQ of requirements.md (use `new` for a missing requirement)"))
        if req.lower() == "new" and kind == "bug":
            out.append(Finding(v, f"{fid}: a bug names the REQ it breaks"))
        open_n += status == "open"
    declared = front.get("open_findings")
    if not isinstance(declared, int) or isinstance(declared, bool):
        out.append(Finding(v, "front matter needs `open_findings: <number of open findings>`", line=1))
    elif declared != open_n:
        out.append(Finding(v, f"open_findings is {declared}, the Findings table has {open_n} open"))
    verdict = ""
    for sec in md.sections(ctx.body, level=2):
        if _norm(sec.title) == "verdict":
            first = sec.content()[0].text.strip() if sec.content() else ""
            verdict = (first.split() or [""])[0].upper().strip("*`_.")
    if verdict and verdict not in ("ACCEPTED", "REWORK"):
        out.append(Finding(v, "Verdict must be ACCEPTED or REWORK"))
    elif verdict == "ACCEPTED" and open_n:
        out.append(Finding(v, f"Verdict is ACCEPTED but {open_n} finding(s) are open"))
    elif verdict == "REWORK" and not open_n:
        out.append(Finding(v, "Verdict is REWORK but no finding is open"))
    return out


@validator("pbi_table")
def check_pbi_table(ctx: Context) -> list[Finding]:
    """project-brief: the PBIs P-nn that the harness opens as issues. Unique ids, a title, known dependencies."""
    v = "pbi_table"
    rows = table_rows(ctx.body, r"P-\d+")
    if not rows:
        return [Finding(v, "the PBIs table has no row P-nn")]
    out: list[Finding] = []
    ids = [r[0] for r in rows]
    for pid in sorted({i for i in ids if ids.count(i) > 1}):
        out.append(Finding(v, f"{pid}: the id is used twice"))
    for cells in rows:
        pid = cells[0]
        if len(cells) < 5:
            out.append(Finding(v, f"{pid}: the row needs 5 cells (ID, Title, Summary, Priority, Depends on) and an optional Type"))
            continue
        _, title, summary, priority, depends = cells[:5]
        kind = cells[5].strip().lower() if len(cells) > 5 else ""
        known = {n for n, w in (ctx.cfg.get("workflows") or {}).items() if isinstance(w, dict) and w.get("label")}
        if kind not in ("", "-", "business", "n/a") and kind not in known:
            out.append(Finding(v, f"{pid}: type '{kind}' is not one of business, {', '.join(sorted(known))}"))
        if not title or not summary:
            out.append(Finding(v, f"{pid}: title and summary are required"))
        if priority.lower() not in ("high", "medium", "low"):
            out.append(Finding(v, f"{pid}: priority '{priority}' is not one of high, medium, low"))
        if depends.lower() not in ("", "-", "none", "n/a"):
            for dep in re.findall(r"P-\d+", depends):
                if dep not in ids:
                    out.append(Finding(v, f"{pid}: depends on {dep}, which is not in the table"))
                elif dep == pid:
                    out.append(Finding(v, f"{pid}: depends on itself"))
    if (ctx.cfg.get("project") or {}).get("foundation_pbi", True):
        out += _foundation_findings(v, rows)
    return out


def _foundation_findings(v: str, rows: list[list[str]]) -> list[Finding]:
    """The first PBI builds the base that every later PBI needs: the environments, the deploy command and a thin
    end-to-end path. It depends on nothing, and every other PBI depends on it, directly or through another PBI."""
    found = [r for r in rows if len(r) >= 5 and r[1].lower().startswith("foundation")]
    if len(found) != 1:
        return [Finding(v, "the table needs exactly one PBI whose title starts with 'Foundation' (the deployment base "
                           "and a walking skeleton). Every other PBI depends on it")]
    base = found[0][0]
    deps = {r[0]: set(re.findall(r"P-\d+", r[4])) for r in rows if len(r) >= 5}
    out = []
    if deps[base]:
        out.append(Finding(v, f"{base}: the Foundation PBI depends on nothing"))
    for pid in deps:
        seen, todo = set(), [pid]
        while todo:
            cur = todo.pop()
            for d in deps.get(cur, ()):
                if d not in seen:
                    seen.add(d)
                    todo.append(d)
        if pid != base and base not in seen:
            out.append(Finding(v, f"{pid}: must depend on {base} (Foundation), directly or through another PBI"))
    return out


@validator("brief_questions")
def check_brief_questions(ctx: Context) -> list[Finding]:
    """project-brief: the mission is clarified through open questions, and the answers are used. At least
    `project.min_questions` questions; each says why its default is the better choice; each is cited by a
    goal, the scope, a quality target or a PBI (the answer shaped it)."""
    from harness import frontmatter as fm

    v = "brief_questions"
    out: list[Finding] = []
    minimum = int((ctx.cfg.get("project") or {}).get("min_questions", 3))
    body = ctx.body
    qs = md.questions(body)
    if len(qs) < minimum:
        out.append(Finding(v, f"{len(qs)} open question(s). A brief needs {minimum} or more: ask about the goals, "
                              "the scope, the quality targets and what the mission leaves open"))
    cited: set[str] = set()
    for sec in md.sections(body, level=2):
        if _norm(sec.title) in ("goals", "scope", "quality targets", "pbis"):
            text = "\n".join(ln.text for ln in sec.lines)
            cited |= {fm.normalize_qid(m) for m in re.findall(r"\bQ-?\d+\b", text)}
    for q in qs:
        qid = fm.normalize_qid(q.qid)
        if not any(t.strip().lower().startswith("why the default") and t.split(":", 1)[-1].strip() for t in q.lines):
            out.append(Finding(v, f"{q.qid} has no 'Why the default: <reason>' line", line=q.line))
        if qid not in cited:
            out.append(Finding(v, f"{q.qid} is not used: cite it, for example ({qid}), in the goal, scope, quality "
                                  "target or PBI that its answer decides"))
    return out


ADR_ACTIONS = ("created", "updated")


@validator("adr_log")
def check_adr_log(ctx: Context) -> list[Finding]:
    """adr-log: each row names an ADR that this PBI created or updated, and the ADR file is in the one ADR folder
    (`specs/_project/adr/`). Or the section says why no ADR is needed."""
    v = "adr_log"
    out: list[Finding] = []
    secs = [s for s in md.sections(ctx.body, level=2) if _norm(s.title) == "adrs"]
    if not secs:
        return [Finding(v, "no '## ADRs' section")]
    sec = secs[0]
    rows = table_rows(sec.text(), r"[^|]+")
    rows = [r for r in rows if r and re.fullmatch(r"(H-\d+|none|-|n/a)", r[0].strip(), re.I)]
    if sec.is_na():
        return [Finding(v, "N/A needs a reason: 'N/A: no ADR is needed, because ...'")] if len(sec.text().strip()) < 12 else []
    if not rows:
        return [Finding(v, "the ADRs table has no row, and the section is not 'N/A: <reason>'", line=sec.line + ctx.body_offset)]
    folder = ctx.path.parent.parent / "_project" / "adr" if ctx.path else None
    for cells in rows:
        if len(cells) < 4:
            out.append(Finding(v, f"{cells[0]}: the row needs 4 cells (Handoff, ADR, Action, Note)"))
            continue
        _, adr, action, _note = cells[:4]
        if not re.fullmatch(r"ADR-\d+", adr):
            out.append(Finding(v, f"'{adr}' is not an ADR id (ADR-nn)"))
        if action not in ADR_ACTIONS:
            out.append(Finding(v, f"{adr}: action '{action}' is not one of {', '.join(ADR_ACTIONS)}"))
        elif folder is not None and folder.is_dir() and not list(folder.glob(f"{adr}*.md")):
            out.append(Finding(v, f"{adr}: no file {adr}*.md in specs/_project/adr/"))
    return out
