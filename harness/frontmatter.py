"""Artifact front matter: the facts that the gates read (section 2.1)."""
from __future__ import annotations

import yaml

FENCE = "---"
STATUSES = ("draft", "approved", "stale")
REQUIRED_KEYS = ("artifact", "pbi", "status", "harness_version", "upstream", "decisions")


class FrontMatterError(ValueError):
    pass


def split(text: str) -> tuple[dict | None, str]:
    """Return (front matter or None, body)."""
    if not text.startswith(FENCE + "\n") and not text.startswith(FENCE + "\r\n"):
        return None, text
    lines = text.splitlines(keepends=True)
    for i in range(1, len(lines)):
        if lines[i].rstrip("\r\n") == FENCE:
            raw = "".join(lines[1:i])
            try:
                data = yaml.safe_load(raw) or {}
            except yaml.YAMLError as exc:
                raise FrontMatterError(f"invalid YAML in front matter: {exc}") from exc
            if not isinstance(data, dict):
                raise FrontMatterError("front matter must be a map")
            return data, "".join(lines[i + 1:])
    raise FrontMatterError("front matter has no closing '---'")


def parse(text: str) -> dict:
    data, _ = split(text)
    return data or {}


def body(text: str) -> str:
    return split(text)[1]


def dump(data: dict, body_text: str) -> str:
    """Block-style YAML front matter + body."""
    raw = yaml.safe_dump(data, sort_keys=False, default_flow_style=False, allow_unicode=True)
    if not body_text.startswith("\n"):
        body_text = "\n" + body_text
    return f"{FENCE}\n{raw}{FENCE}{body_text}"


def update(text: str, **changes) -> str:
    data, rest = split(text)
    data = dict(data or {})
    data.update(changes)
    return dump(data, rest)


def normalize_qid(qid: str) -> str:
    digits = "".join(ch for ch in qid if ch.isdigit())
    return f"Q{int(digits)}" if digits else qid.upper()


def decision_value(decisions: dict | None, qid: str) -> str | None:
    """Value for Q3 / Q-03 / Q03, or None when it is missing or empty."""
    if not decisions:
        return None
    norm = normalize_qid(qid)
    for key, value in decisions.items():
        if normalize_qid(str(key)) == norm:
            if value is None or str(value).strip() == "":
                return None
            return str(value).strip()
    return None
