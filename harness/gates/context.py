"""Shared state for the entry gate checks."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from harness import config as hc
from harness import frontmatter as fm
from harness import gitutil

PASS, FAIL, SKIPPED = "PASS", "FAIL", "SKIPPED"


@dataclass
class CheckResult:
    id: str
    name: str
    status: str
    detail: str = ""
    applicable: bool = True
    stuck: bool = False          # failure is older than runner.stuck_hours

    def as_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "status": self.status,
                "detail": self.detail, "applicable": self.applicable, "stuck": self.stuck}


@dataclass
class GateContext:
    cfg: dict
    role: str
    pbi: str
    repo: Path                         # specs repo working copy
    ref: str                           # resolved git ref (default branch by default)
    task: str | None = None
    code_repo: Path | None = None
    offline: bool = False
    github: Any = None                 # GitHub client, None when offline
    now: dt.datetime = field(default_factory=lambda: dt.datetime.now(dt.timezone.utc))
    _cache: dict = field(default_factory=dict)

    def path(self, name: str) -> str:
        return hc.spec_path(self.pbi, name)

    def file_inputs(self) -> list[hc.Input]:
        return [i for i in hc.role_inputs(self.cfg, self.role) if i.kind == "file"]

    def read(self, name: str) -> str | None:
        if name not in self._cache:
            self._cache[name] = gitutil.show(self.repo, self.ref, self.path(name))
        return self._cache[name]

    def front(self, name: str) -> dict | None:
        """Front matter of an input, or None if missing. Raises FrontMatterError."""
        text = self.read(name)
        return None if text is None else fm.parse(text)

    def repo_slug(self, which: str = "specs") -> str | None:
        slug = (self.cfg.get("repos") or {}).get(which)
        if slug and "<" not in slug:
            return slug
        local = self.repo if which == "specs" else self.code_repo
        return gitutil.remote_slug(local) if local else None

    def stuck_seconds(self) -> int:
        return int((self.cfg.get("runner") or {}).get("stuck_hours", 24)) * 3600
