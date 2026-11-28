"""Generic artifact validators: frontmatter, template, ste, budget, questions."""
from __future__ import annotations

import functools
import re

import yaml

from harness import HARNESS_DIR
from harness import frontmatter as fm
from harness import markdown as md
from harness.validators import WARN, Context, Finding, template_path, validator

PLACEHOLDER_RE = re.compile(r"\{\{[^}]*\}\}")
COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
IMAGE_RE = re.compile(r"^\s*!\[[^\]]*\]\([^)]*\)\s*$")
LIST_RE = re.compile(r"^\s*(?:[-*+]|(\d+)[.)])\s+")


@functools.cache
def data() -> dict:
    return yaml.safe_load((HARNESS_DIR / "validators" / "data.yaml").read_text(encoding="utf-8"))


@functools.cache
def load_template(name: str) -> tuple[dict, list[str]]:
    """(template front matter, required level-2 headings in order)."""
    text = template_path(name).read_text(encoding="utf-8")
    meta, body = fm.split(text)
    heads = [s.title for s in md.sections(body, level=2)]
    return meta or {}, heads


def _norm(title: str) -> str:
    return re.sub(r"\s+", " ", title.strip().strip("*_").lower())


def _strip_comments(text: str) -> str:
    """Remove HTML comments but keep the line count."""
    return COMMENT_RE.sub(lambda m: "\n" * m.group(0).count("\n"), text)


# ---------------------------------------------------------------- frontmatter

@validator("frontmatter")
def check_frontmatter(ctx: Context) -> list[Finding]:
    v = "frontmatter"
    data_ = ctx.front
    if data_ is None:
        return [Finding(v, ctx.fm_error or "front matter is missing", line=1)]
    out = []
    for key in fm.REQUIRED_KEYS:
        if key not in data_:
            out.append(Finding(v, f"missing key '{key}'", line=1))
    status = data_.get("status")
    if status is not None and status not in fm.STATUSES:
        out.append(Finding(v, f"status '{status}' is not one of {', '.join(fm.STATUSES)}", line=1))
    if ctx.pbi is not None and "pbi" in data_ and str(data_["pbi"]) != str(ctx.pbi):
        out.append(Finding(v, f"pbi is {data_['pbi']}, expected {ctx.pbi}", line=1))
    for key in ("upstream", "decisions"):
        if data_.get(key) is not None and not isinstance(data_[key], dict):
            out.append(Finding(v, f"'{key}' must be a map", line=1))
    return out


# ---------------------------------------------------------------- template (P6)

@validator("template")
def check_template(ctx: Context) -> list[Finding]:
    v = "template"
    if not ctx.template:
        return [Finding(v, "no template configured for this output")]
    if not template_path(ctx.template).is_file():
        return [Finding(v, f"template '{ctx.template}' not found")]
    meta, required = load_template(ctx.template)
    no_na = {_norm(t) for t in meta.get("no_na") or []}
    optional = {_norm(t) for t in meta.get("optional_sections") or []}
    body = _strip_comments(ctx.body)
    out: list[Finding] = []
    secs = md.sections(body, level=2)
    titles = [_norm(s.title) for s in secs]

    pos = -1
    for head in required:
        key = _norm(head)
        if key not in titles:
            if key not in optional:
                out.append(Finding(v, f"missing section '## {head}'"))
            continue
        idx = titles.index(key)
        sec = secs[idx]
        line = sec.line + ctx.body_offset
        if idx < pos:
            out.append(Finding(v, f"section '## {head}' is out of order", line=line))
        pos = max(pos, idx)
        if not sec.content():
            out.append(Finding(v, f"section '## {head}' is empty. Write content or 'N/A: <reason>'",
                               line=line))
        elif sec.is_na() and key in no_na:
            out.append(Finding(v, f"section '## {head}' cannot be N/A", line=line))

    for ln in md.scan(body):
        m = None if ln.in_code else PLACEHOLDER_RE.search(ln.text)
        if m:
            out.append(Finding(v, f"template placeholder not filled: {m.group(0)}",
                               line=ln.no + ctx.body_offset))
    return out


# ---------------------------------------------------------------- STE language (P5)

def prose_units(body: str) -> list[tuple[int, str, str]]:
    """Paragraphs and list items as (line, kind, text). kind = procedure | description.
    Code, tables, headings, images, quotes and HTML are not prose."""
    units: list[tuple[int, str, str]] = []
    cur: list[str] = []
    start, kind = 0, "description"

    def flush() -> None:
        nonlocal cur
        if cur:
            units.append((start, kind, " ".join(cur)))
        cur = []

    for ln in md.scan(_strip_comments(body)):
        t = ln.text.strip()
        if (ln.in_code or not t or md.HEADING_RE.match(t) or md.is_table_line(t)
                or IMAGE_RE.match(t) or t.startswith((">", "<"))):
            flush()
            continue
        m = LIST_RE.match(ln.text)
        if m:
            flush()
            start, kind = ln.no, ("procedure" if m.group(1) else "description")
            cur = [ln.text[m.end():].strip()]
            continue
        if not cur:
            start, kind = ln.no, "description"
        cur.append(t)
    flush()
    return units


_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9`*(\"'])")
_INLINE_CODE = re.compile(r"`[^`]*`")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")


def sentences(text: str) -> list[str]:
    text = _LINK.sub(r"\1", _INLINE_CODE.sub("CODE", text))
    return [s for s in _SENT_SPLIT.split(text) if s.strip()]


def word_count(sentence: str) -> int:
    return len(re.findall(r"[A-Za-z0-9][\w'’/-]*", sentence))


@validator("ste")
def check_ste(ctx: Context) -> list[Finding]:
    v = "ste"
    limits = (ctx.cfg.get("budgets") or {}).get("sentence_words") or {}
    banned = data()["ste"]["banned"]
    out: list[Finding] = []
    for line, kind, text in prose_units(ctx.body):
        limit = int(limits.get(kind, 25))
        for s in sentences(text):
            n = word_count(s)
            if n > limit:
                out.append(Finding(v, f"sentence has {n} words, limit {limit} ({kind}): "
                                      f"'{s[:60]}...'", line=line + ctx.body_offset))
        low = " " + _INLINE_CODE.sub(" ", _LINK.sub(r"\1", text)).lower() + " "
        for word, repl in banned.items():
            if re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", low):
                out.append(Finding(v, f"word '{word}' is not approved. Use: {repl}",
                                   line=line + ctx.body_offset))
    return out


# ---------------------------------------------------------------- budgets (P5, D24)

def counted_lines(lines: list[md.Line]) -> int:
    """Non-blank lines. Code, Gherkin and tables count. Diagrams and comments do not."""
    n = 0
    for ln in lines:
        t = ln.text.strip()
        if not t or (not ln.in_code and (IMAGE_RE.match(t) or COMMENT_RE.fullmatch(t))):
            continue
        n += 1
    return n


@validator("budget")
def check_budget(ctx: Context) -> list[Finding]:
    v = "budget"
    b = ctx.cfg.get("budgets") or {}
    sev = ctx.budget_severity()
    out: list[Finding] = []
    has_tpl = bool(ctx.template) and template_path(ctx.template).is_file()
    meta = load_template(ctx.template)[0] if has_tpl else {}
    body = _strip_comments(ctx.body)

    total_limit = (b.get("artifact_lines") or {}).get(ctx.template or "")
    total = counted_lines(md.scan(body))
    if total_limit and total > int(total_limit):
        out.append(Finding(v, f"artifact has {total} lines, budget {total_limit}", sev))

    section_default = int(b.get("section_lines", 15))
    per_section = {_norm(k): int(val) for k, val in (meta.get("section_lines") or {}).items()}
    summary_limit = int(b.get("summary_lines", 3))
    secs = md.sections(body, level=2)
    if secs and _norm(secs[0].title) not in ("summary", "bottom line"):
        out.append(Finding(v, "the first section must be '## Summary' (summary first, P5)", sev,
                           line=secs[0].line + ctx.body_offset))
    for sec in secs:
        key = _norm(sec.title)
        n = counted_lines(sec.lines)
        line = sec.line + ctx.body_offset
        if key in ("summary", "bottom line"):
            if n > summary_limit:
                out.append(Finding(v, f"summary has {n} lines, budget {summary_limit}", sev, line=line))
            continue
        limit = per_section.get(key, section_default)
        if n > limit:
            out.append(Finding(v, f"section '{sec.title}' has {n} lines, budget {limit}", sev, line=line))

    q_limit = int(b.get("question_lines", 12))
    for q in md.questions(body):
        n = 1 + sum(1 for t in q.lines if t.strip())
        if n > q_limit:
            out.append(Finding(v, f"question {q.qid} has {n} lines, budget {q_limit}", sev,
                               line=q.line + ctx.body_offset))
    return out


# ---------------------------------------------------------------- questions (P3)

@validator("questions")
def check_questions(ctx: Context) -> list[Finding]:
    v = "questions"
    out: list[Finding] = []
    decisions = (ctx.front or {}).get("decisions") or {}
    seen: set[str] = set()
    for q in md.questions(_strip_comments(ctx.body)):
        line = q.line + ctx.body_offset
        qid = fm.normalize_qid(q.qid)
        if qid in seen:
            out.append(Finding(v, f"{q.qid} is used twice", line=line))
        seen.add(qid)
        if len(q.options) < 2:
            out.append(Finding(v, f"{q.qid} has {len(q.options)} option(s). It needs 2 or more "
                                  "in a table ('| A. ... |')", line=line))
        if not q.default:
            out.append(Finding(v, f"{q.qid} has no 'Default used: <letter>' line", line=line))
        elif q.options and q.default not in q.options:
            out.append(Finding(v, f"{q.qid} default '{q.default}' is not one of its options", line=line))
        if not any(t.strip().lower().startswith("why it matters") for t in q.lines):
            out.append(Finding(v, f"{q.qid} has no 'Why it matters:' line", line=line))
        value = fm.decision_value(decisions, q.qid)
        if value is None:
            out.append(Finding(v, f"{q.qid} has no value in front matter 'decisions'", line=line))
        else:
            letter = value.split()[0].strip("()")
            if q.options and letter not in q.options:
                out.append(Finding(v, f"decision for {q.qid} is '{value}', not one of its options",
                                   line=line))
    for key in decisions:
        if fm.normalize_qid(str(key)) not in seen:
            out.append(Finding(v, f"decisions has '{key}', but the artifact has no such question",
                               WARN, line=1))
    return out
