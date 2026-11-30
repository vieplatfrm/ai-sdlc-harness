"""Deterministic validators (P6, P11). Each one takes a Context and returns Findings.

Register a validator with @validator("name"). The names are the values in
`roles.*.outputs[*].validators` of harness.yaml.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from harness import HARNESS_DIR
from harness import frontmatter as fm

ERROR = "error"
WARN = "warn"


@dataclass
class Finding:
    validator: str
    message: str
    severity: str = ERROR
    line: int | None = None

    def as_dict(self) -> dict:
        return {"validator": self.validator, "severity": self.severity,
                "line": self.line, "message": self.message}

    def __str__(self) -> str:
        where = f"L{self.line} " if self.line else ""
        return f"[{self.severity}] {self.validator}: {where}{self.message}"


@dataclass
class Context:
    cfg: dict
    path: Path | None = None            # artifact file on disk
    text: str = ""                      # full file text, front matter included
    template: str | None = None         # template name, e.g. "requirements"
    role: str | None = None
    pbi: str | None = None
    task: str | None = None
    repo_dir: Path | None = None        # repo that holds the artifact
    code_repo: Path | None = None
    base: str | None = None             # base ref for commit checks
    head: str | None = None
    branch: str | None = None           # PR head branch, when HEAD is detached (CI, G48)
    today: dt.date = field(default_factory=dt.date.today)
    _fm: dict | None = None
    _body: str | None = None
    fm_error: str | None = None

    def _split(self) -> None:
        if self._body is not None:
            return
        try:
            self._fm, self._body = fm.split(self.text)
        except fm.FrontMatterError as exc:
            self._fm, self._body, self.fm_error = None, self.text, str(exc)

    @property
    def front(self) -> dict | None:
        self._split()
        return self._fm

    @property
    def body(self) -> str:
        self._split()
        return self._body or ""

    @property
    def body_offset(self) -> int:
        """Add this to a body line number to get the file line number."""
        return self.text.count("\n") - self.body.count("\n")

    def sibling(self, name: str) -> str | None:
        """Read another artifact of the same PBI (for cross-file checks)."""
        if self.path is None:
            return None
        p = self.path.parent / name
        return p.read_text(encoding="utf-8") if p.is_file() else None

    def budget_severity(self) -> str:
        """D24: warnings first, failures from `fail_from`."""
        b = self.cfg.get("budgets") or {}
        if b.get("enforcement", "fail") == "fail":
            return ERROR
        fail_from = b.get("fail_from")
        if fail_from:
            if isinstance(fail_from, str):
                fail_from = dt.date.fromisoformat(fail_from)
            if self.today >= fail_from:
                return ERROR
        return WARN


ValidatorFn = Callable[[Context], list[Finding]]
REGISTRY: dict[str, ValidatorFn] = {}


def validator(name: str) -> Callable[[ValidatorFn], ValidatorFn]:
    def deco(fn: ValidatorFn) -> ValidatorFn:
        REGISTRY[name] = fn
        return fn
    return deco


def template_path(name: str) -> Path:
    return HARNESS_DIR / "templates" / f"{name}.md"


def run(names: list[str], ctx: Context) -> list[Finding]:
    findings: list[Finding] = []
    for name in names:
        fn = REGISTRY.get(name)
        if fn is None:
            findings.append(Finding(name, "unknown validator"))
            continue
        try:
            findings.extend(fn(ctx))
        except Exception as exc:  # a validator bug must fail loudly, never pass
            findings.append(Finding(name, f"validator crashed: {exc!r}"))
    return findings


def has_errors(findings: list[Finding]) -> bool:
    return any(f.severity == ERROR for f in findings)


# Register the built-in validators.
from harness.validators import text as _text  # noqa: E402,F401
from harness.validators import domain as _domain  # noqa: E402,F401
from harness.validators import code as _code  # noqa: E402,F401
