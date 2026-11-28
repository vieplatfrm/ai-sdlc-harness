"""Minimal Markdown structure: sections, code blocks, tables, IDs, questions."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
FENCE_RE = re.compile(r"^\s*(```|~~~)\s*([\w+-]*)")
NA_RE = re.compile(r"^\s*N/A:\s*\S")
QUESTION_RE = re.compile(r"^#{2,4}\s+(Q-?\d+)\.?\s+(.*)$")


@dataclass
class Line:
    no: int            # 1-based line number in the text given
    text: str
    in_code: bool = False
    lang: str = ""
    is_fence: bool = False


@dataclass
class Section:
    level: int
    title: str
    line: int
    lines: list[Line] = field(default_factory=list)

    def content(self) -> list[Line]:
        """Non-blank lines."""
        return [ln for ln in self.lines if ln.text.strip()]

    def text(self) -> str:
        return "\n".join(ln.text for ln in self.lines)

    def is_na(self) -> bool:
        body = self.content()
        return bool(body) and NA_RE.match(body[0].text) is not None


def scan(text: str) -> list[Line]:
    """Mark code-block lines so the checks can skip or use them."""
    out: list[Line] = []
    in_code, lang, fence = False, "", ""
    for i, raw in enumerate(text.splitlines(), start=1):
        m = FENCE_RE.match(raw)
        if m and (not in_code or raw.strip().startswith(fence)):
            if not in_code:
                in_code, lang, fence = True, m.group(2).lower(), m.group(1)
                out.append(Line(i, raw, True, lang, True))
            else:
                out.append(Line(i, raw, True, lang, True))
                in_code, lang, fence = False, "", ""
            continue
        out.append(Line(i, raw, in_code, lang))
    return out


def sections(text: str, level: int | None = None) -> list[Section]:
    """Split into sections. With `level`, only headings of that level start a
    section; deeper headings stay inside it; higher headings end it."""
    result: list[Section] = []
    current: Section | None = None
    for ln in scan(text):
        m = None if ln.in_code else HEADING_RE.match(ln.text)
        if m and (level is None or len(m.group(1)) == level):
            current = Section(len(m.group(1)), m.group(2).strip(), ln.no)
            result.append(current)
            continue
        if m and level is not None and len(m.group(1)) < level:
            current = None
            continue
        if current is not None:
            current.lines.append(ln)
    return result


def code_blocks(text: str, lang: str | None = None) -> list[tuple[str, str, int]]:
    """(lang, content, start line) for each fenced block."""
    blocks, buf, start, cur = [], [], 0, None
    for ln in scan(text):
        if ln.is_fence:
            if cur is None:
                cur, buf, start = ln.lang, [], ln.no
            else:
                if lang is None or cur == lang:
                    blocks.append((cur, "\n".join(buf), start))
                cur = None
            continue
        if cur is not None:
            buf.append(ln.text)
    return blocks


def is_table_line(text: str) -> bool:
    return text.lstrip().startswith("|")


def split_row(text: str) -> list[str]:
    return [c.strip() for c in text.strip().strip("|").split("|")]


def table_rows(lines: list[str]) -> list[list[str]]:
    """Data rows of the first table in `lines` (header and separator removed)."""
    rows, seen_sep, in_table = [], False, False
    for text in lines:
        if is_table_line(text):
            in_table = True
            cells = split_row(text)
            if cells and all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                seen_sep = True
                continue
            if seen_sep:
                rows.append(cells)
        elif in_table:
            break
    return rows


def norm_id(prefix: str, number: str | int) -> str:
    return f"{prefix}-{int(number):02d}"


def _id_pattern(prefix: str) -> str:
    # The look-behind stops T matching inside TC-07 or ADR-03.
    return rf"(?<![A-Za-z0-9]){re.escape(prefix)}-(\d+)"


def defined_ids(text: str, prefix: str) -> dict[str, int]:
    """IDs defined in an artifact: a heading or the first cell of a table row.
    Returns {ID: line number}."""
    found: dict[str, int] = {}
    head = re.compile(rf"^#{{1,6}}\s+[*_`]*{re.escape(prefix)}-(\d+)\b")
    cell = re.compile(rf"^\|\s*[*_`]*{re.escape(prefix)}-(\d+)\b")
    for ln in scan(text):
        if ln.in_code:
            continue
        m = head.match(ln.text) or cell.match(ln.text.strip())
        if m:
            found.setdefault(norm_id(prefix, m.group(1)), ln.no)
    return found


def referenced_ids(text: str, prefix: str, tagged: bool = False) -> set[str]:
    """IDs mentioned anywhere (code blocks included). `tagged` = only `@ID`.
    Ranges such as REQ-04..REQ-07 or REQ-04..07 are expanded."""
    out: set[str] = set()
    p = re.escape(prefix)
    rx = re.compile(rf"(@?){_id_pattern(prefix)}(?:\.\.(?:{p}-)?(\d+))?\b")
    for m in rx.finditer(text):
        if tagged and not m.group(1):
            continue
        lo = int(m.group(2))
        hi = int(m.group(3)) if m.group(3) else lo
        for n in range(lo, max(lo, hi) + 1):
            out.add(norm_id(prefix, n))
    return out


@dataclass
class Question:
    qid: str
    title: str
    line: int
    lines: list[str]
    options: list[str]
    default: str | None


def questions(text: str) -> list[Question]:
    """Questions in the section 4.2 format: `### Q3. ...`."""
    result: list[Question] = []
    cur: Question | None = None
    for ln in scan(text):
        if ln.in_code:
            if cur:
                cur.lines.append(ln.text)
            continue
        m = QUESTION_RE.match(ln.text)
        if m:
            cur = Question(m.group(1).replace("-", ""), m.group(2), ln.no, [], [], None)
            result.append(cur)
            continue
        if HEADING_RE.match(ln.text):
            cur = None
            continue
        if cur is not None:
            cur.lines.append(ln.text)
    for q in result:
        # option rows: `| A. ... |` in the question's table, with or without a header row (G27)
        for row in (split_row(x) for x in q.lines if is_table_line(x)):
            m = re.match(r"^[*_]*([A-Z])\.\s", row[0] if row else "")
            if m and m.group(1) not in q.options:
                q.options.append(m.group(1))
        for line in q.lines:
            m = re.match(r"^\s*[*_]*Default used:?[*_]*:?\s*[*_]*([A-Z])\b", line)
            if m:
                q.default = m.group(1)
        while q.lines and not q.lines[-1].strip():
            q.lines.pop()
    return result
