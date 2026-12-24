"""PBI adapter contract (P9). Agents call `pbi.*` skills, never `gh` or Jira directly.

Contract: get_item, comment, set_status, open_pr, link. GitHub is first;
Jira and Azure DevOps come in phase 6.
"""
from __future__ import annotations

from abc import ABC, abstractmethod


class PbiAdapter(ABC):
    @abstractmethod
    def get_item(self, item_id) -> dict:
        """{id, title, body, state, labels, url}"""

    @abstractmethod
    def comment(self, item_id, body: str) -> str:
        """Add a comment. Return its URL."""

    @abstractmethod
    def set_status(self, item_id, state: str, step: str | None = None) -> None:
        """state is a harness state (a key of status_map)."""

    @abstractmethod
    def open_pr(self, repo: str, head: str, base: str, title: str, body: str) -> str:
        """Open a PR. Return its URL. If one is open for `head`, update and return it."""

    @abstractmethod
    def link(self, item_id, url: str, kind: str = "pr") -> None:
        """Link an artifact (PR, audit record) to the PBI."""

    def set_label(self, item_id, label: str, on: bool = True) -> None:  # optional
        raise NotImplementedError

    def find_by_marker(self, marker: str) -> dict | None:  # optional: the item whose body holds the marker
        raise NotImplementedError

    def create_item(self, title: str, body: str, labels: list[str] | None = None) -> dict:  # optional
        raise NotImplementedError

    # PR discussion (harness.review): read the review, reply in a thread, comment on the PR.
    def pr_review_data(self, repo: str, pr) -> dict:  # optional
        raise NotImplementedError

    def reply_thread(self, repo: str, pr, comment_id, body: str) -> str:  # optional
        raise NotImplementedError

    def comment_pr(self, repo: str, pr, body: str) -> str:  # optional
        raise NotImplementedError

    def set_auto_merge(self, repo: str, pr, on: bool, method: str = "squash") -> str:  # optional
        raise NotImplementedError

    def merge_pr(self, repo: str, pr, method: str = "squash", require_green: bool = False) -> str:  # optional
        raise NotImplementedError


class NotBuiltYet(PbiAdapter):
    """Placeholder for adapters planned in phase 6."""

    def __init__(self, name: str):
        self.name = name

    def _no(self, *_a, **_k):
        raise NotImplementedError(f"the '{self.name}' adapter is planned for phase 6")

    get_item = comment = set_status = open_pr = link = _no
    pr_review_data = reply_thread = comment_pr = set_auto_merge = merge_pr = _no  # type: ignore[assignment]


# G95: a run with --offline reads the PBI and writes nothing to GitHub. Any call that would change the issue, a
# PR or the Project is skipped and answers with an empty value, so the stages run the same way with no side effect.
WRITE_CALLS = {
    "comment": "", "comment_pr": "", "reply_thread": "", "set_auto_merge": "", "merge_pr": "", "open_pr": "",
    "set_status": None, "set_label": None, "link": None, "create_item": {}, "add_to_project": None,
}


class OfflineAdapter:
    """Reads go to the inner adapter. A write is skipped and answers the empty value in WRITE_CALLS."""

    def __init__(self, inner):
        self.inner = inner

    def __getattr__(self, name):
        attr = getattr(self.inner, name)
        if name not in WRITE_CALLS:
            return attr
        return lambda *args, **kwargs: WRITE_CALLS[name]


def get_adapter(cfg: dict, github=None) -> PbiAdapter:
    kind = (cfg.get("pbi") or {}).get("adapter", "github")
    if kind == "github":
        from harness.adapters.github import GitHubAdapter
        return GitHubAdapter(cfg, github)
    if kind in ("jira", "azuredevops"):
        return NotBuiltYet(kind)
    raise ValueError(f"unknown PBI adapter '{kind}'")
