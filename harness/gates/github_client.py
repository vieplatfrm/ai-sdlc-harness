"""Minimal GitHub REST + GraphQL client (standard library only).

Used by E1 (PBI), E3, E7, E8, `gate.py doctor` and the GitHub PBI adapter.
Token: GITHUB_TOKEN, then GH_TOKEN, then `gh auth token`.
"""
from __future__ import annotations

import json
import os
import subprocess
import urllib.error
import urllib.parse
import urllib.request

API = os.environ.get("GITHUB_API_URL", "https://api.github.com")
USER_AGENT = "sdlc-harness"


REVALIDATE_CONTEXT = "harness/revalidate"


class GitHubError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(f"GitHub {status}: {message}")
        self.status = status


def find_token() -> str | None:
    for var in ("GITHUB_TOKEN", "GH_TOKEN"):
        if os.environ.get(var):
            return os.environ[var]
    try:
        out = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=10)
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


class GitHub:
    def __init__(self, token: str, api: str = API):
        self.token = token
        self.api = api.rstrip("/")
        self.last_headers: dict = {}

    @classmethod
    def from_env(cls) -> "GitHub | None":
        token = find_token()
        return cls(token) if token else None

    # ------------------------------------------------------------ transport
    def request(self, method: str, path: str, body: dict | None = None,
                params: dict | None = None) -> dict | list | None:
        url = path if path.startswith("http") else f"{self.api}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": USER_AGENT,
            **({"Content-Type": "application/json"} if data else {}),
        })
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                self.last_headers = dict(resp.headers)
                raw = resp.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            msg = exc.read().decode(errors="replace")[:300]
            raise GitHubError(exc.code, msg) from None

    def get(self, path: str, **params) -> dict | list | None:
        return self.request("GET", path, params=params or None)

    def graphql(self, query: str, variables: dict | None = None) -> dict:
        out = self.request("POST", "/graphql", {"query": query, "variables": variables or {}})
        if out and out.get("errors"):
            raise GitHubError(200, "; ".join(e.get("message", "") for e in out["errors"]))
        return (out or {}).get("data") or {}

    # ------------------------------------------------------------ helpers
    def get_issue(self, repo: str, number) -> dict | None:
        try:
            return self.get(f"/repos/{repo}/issues/{number}")
        except GitHubError as exc:
            if exc.status == 404:
                return None
            raise

    def commit_ci_state(self, repo: str, sha: str) -> str:
        """success | pending | failure | none. All check runs and statuses must be green."""
        runs = self.get(f"/repos/{repo}/commits/{sha}/check-runs", per_page=100) or {}
        status = self.get(f"/repos/{repo}/commits/{sha}/status") or {}
        check_runs = runs.get("check_runs") or []
        statuses = status.get("statuses") or []
        # G76: `harness revalidate` ran the validators of this commit again with the pinned harness.
        # Its status decides over check runs that an older harness version made.
        for st in statuses:
            if st.get("context") == REVALIDATE_CONTEXT:
                return {"success": "success", "pending": "pending"}.get(st.get("state"), "failure")
        if not check_runs and not statuses:
            return "none"
        for cr in check_runs:
            if cr.get("status") != "completed":
                return "pending"
            if cr.get("conclusion") not in ("success", "neutral", "skipped"):
                return "failure"
        if statuses and status.get("state") != "success":
            return status.get("state", "failure")
        return "success"

    def prs_for_branch(self, repo: str, branch: str) -> list[dict]:
        owner = repo.split("/")[0]
        return self.get(f"/repos/{repo}/pulls", state="all", head=f"{owner}:{branch}",
                        per_page=100) or []

    def active_runs(self, repo: str) -> list[dict]:
        runs = []
        for st in ("in_progress", "queued"):
            out = self.get(f"/repos/{repo}/actions/runs", status=st, per_page=100) or {}
            runs.extend(out.get("workflow_runs") or [])
        return runs

    def token_scopes(self) -> set[str] | None:
        """Scopes of a classic or gh CLI token. None for App tokens."""
        self.get("/rate_limit")
        raw = self.last_headers.get("X-OAuth-Scopes")
        return None if raw is None else {s.strip() for s in raw.split(",") if s.strip()}
