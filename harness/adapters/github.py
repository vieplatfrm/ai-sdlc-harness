"""GitHub Issues + Projects adapter (section 5.1).

The trigger is a label. The harness writes the Project Status field itself;
the board shows the state, it does not control the flow.
"""
from __future__ import annotations

from harness import projectissue
from harness.adapters import PbiAdapter
from harness.gates.github_client import GitHub, GitHubError

PROJECT_FIELDS = """
query($login: String!, $number: Int!) {
  organization(login: $login) {
    projectV2(number: $number) {
      id
      fields(first: 50) {
        nodes {
          ... on ProjectV2SingleSelectField { id name options { id name } }
        }
      }
    }
  }
}
"""

ISSUE_ITEMS = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    issue(number: $number) {
      id
      projectItems(first: 20) { nodes { id project { id } } }
    }
  }
}
"""

ADD_ITEM = """
mutation($project: ID!, $content: ID!) {
  addProjectV2ItemById(input: {projectId: $project, contentId: $content}) { item { id } }
}
"""

SET_FIELD = """
mutation($project: ID!, $item: ID!, $field: ID!, $option: String!) {
  updateProjectV2ItemFieldValue(input: {
    projectId: $project, itemId: $item, fieldId: $field,
    value: {singleSelectOptionId: $option}
  }) { projectV2Item { id } }
}
"""

REVIEW_THREADS = """
query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      reviewThreads(first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes {
          isResolved isOutdated path line
          comments(first: 100) {
            nodes { databaseId body createdAt state author { login __typename } }
          }
        }
      }
    }
  }
}
"""


def _who(node: dict | None) -> tuple[str | None, str | None]:
    node = node or {}
    return node.get("login"), node.get("__typename") or node.get("type")


class GitHubAdapter(PbiAdapter):
    def __init__(self, cfg: dict, github: GitHub | None = None):
        self.cfg = cfg
        self.g = (cfg.get("pbi") or {}).get("github") or {}
        self.gh = github or GitHub.from_env()
        if self.gh is None:
            raise RuntimeError("no GitHub token (GITHUB_TOKEN, GH_TOKEN or `gh auth token`)")
        self._project = None
        self._project_no = None

    @property
    def issue_repo(self) -> str:
        return self.g["issue_repo"]

    def _no(self, item_id):
        """The issue number. The pseudo PBI `_project` is the issue of the project (`project.issue`)."""
        if str(item_id) == "_project":
            if self._project_no is None:
                self._project_no = projectissue.number(self.cfg, self.gh)
            if not self._project_no:
                raise RuntimeError("no project issue. Run `harness project init \"<mission>\"` "
                                   "(or set `project.issue` in harness-overrides.yaml)")
            return self._project_no
        return item_id

    # ------------------------------------------------------------ contract
    def get_item(self, item_id) -> dict:
        item_id = self._no(item_id)
        issue = self.gh.get_issue(self.issue_repo, item_id)
        if issue is None:
            raise KeyError(f"PBI #{item_id} not found in {self.issue_repo}")
        return {
            "id": issue["number"],
            "title": issue.get("title"),
            "body": issue.get("body") or "",
            "state": issue.get("state"),
            "labels": [lb["name"] for lb in issue.get("labels") or []],
            "url": issue.get("html_url"),
        }

    def comment(self, item_id, body: str) -> str:
        item_id = self._no(item_id)
        out = self.gh.request("POST", f"/repos/{self.issue_repo}/issues/{item_id}/comments",
                              {"body": body})
        return (out or {}).get("html_url", "")

    def set_label(self, item_id, label: str, on: bool = True) -> None:
        item_id = self._no(item_id)
        if on:
            self.gh.request("POST", f"/repos/{self.issue_repo}/issues/{item_id}/labels",
                            {"labels": [label]})
            return
        try:
            self.gh.request("DELETE", f"/repos/{self.issue_repo}/issues/{item_id}/labels/{label}")
        except GitHubError as exc:
            if exc.status != 404:
                raise

    def add_to_project(self, item_id, state: str | None = None) -> None:
        """Put the issue on the Project board (once: an issue that is there stays). `state` sets its status."""
        item_id = self._no(item_id)
        project_id, fields = self._load_project()
        item = self._item_for(item_id, project_id)
        proj = self.g.get("project") or {}
        status_map = proj.get("status_map") or {}
        if state and state in status_map:
            self._set_select(project_id, item, fields, proj.get("status_field", "Status"), status_map[state])

    def set_status(self, item_id, state: str, step: str | None = None) -> None:
        item_id = self._no(item_id)
        proj = self.g.get("project") or {}
        status_map = proj.get("status_map") or {}
        if state not in status_map:
            raise KeyError(f"unknown harness state '{state}'. Known: {', '.join(status_map)}")
        project_id, fields = self._load_project()
        item = self._item_for(item_id, project_id)
        self._set_select(project_id, item, fields, proj.get("status_field", "Status"), status_map[state])
        step_field = proj.get("step_field")
        if step and step_field and step_field in fields:
            self._set_select(project_id, item, fields, step_field, step)

    def open_pr(self, repo: str, head: str, base: str, title: str, body: str) -> str:
        owner = repo.split("/")[0]
        existing = self.gh.get(f"/repos/{repo}/pulls", state="open", head=f"{owner}:{head}") or []
        if existing:
            pr = existing[0]
            self.gh.request("PATCH", f"/repos/{repo}/pulls/{pr['number']}", {"title": title, "body": body})
            return pr["html_url"]
        pr = self.gh.request("POST", f"/repos/{repo}/pulls",
                             {"title": title, "head": head, "base": base, "body": body})
        return (pr or {}).get("html_url", "")

    def has_open_pr(self, repo: str, head: str) -> bool:
        owner = repo.split("/")[0]
        return bool(self.gh.get(f"/repos/{repo}/pulls", state="open", head=f"{owner}:{head}") or [])

    def find_by_marker(self, marker: str) -> dict | None:
        """The issue of this repo whose body holds `marker` (an HTML comment), or None."""
        page = 1
        while True:
            issues = self.gh.get(f"/repos/{self.issue_repo}/issues", state="all", per_page=100, page=page) or []
            for it in issues:
                if "pull_request" not in it and marker in (it.get("body") or ""):
                    return {"number": it["number"], "url": it.get("html_url")}
            if len(issues) < 100:
                return None
            page += 1

    def create_item(self, title: str, body: str, labels: list[str] | None = None) -> dict:
        out = self.gh.request("POST", f"/repos/{self.issue_repo}/issues",
                              {"title": title, "body": body, "labels": labels or []}) or {}
        return {"number": out.get("number"), "url": out.get("html_url")}

    def link(self, item_id, url: str, kind: str = "pr") -> None:
        self.comment(item_id, f"Harness {kind}: {url}")

    # ------------------------------------------------------------ PR discussion
    def pr_review_data(self, repo: str, pr) -> dict:
        """{state, head, threads, conversation, reviews} for harness.review.open_items."""
        info = self.gh.get(f"/repos/{repo}/pulls/{pr}") or {}
        owner, name = repo.split("/")
        threads, after = [], None
        while True:
            data = self.gh.graphql(REVIEW_THREADS, {"owner": owner, "name": name,
                                                    "number": int(pr), "after": after})
            page = ((data.get("repository") or {}).get("pullRequest") or {}).get("reviewThreads") or {}
            for t in page.get("nodes") or []:
                comments = []
                for c in (t.get("comments") or {}).get("nodes") or []:
                    if c.get("state") == "PENDING":  # an unsubmitted review: not visible to others yet
                        continue
                    login, kind = _who(c.get("author"))
                    comments.append({"id": c["databaseId"], "body": c.get("body") or "",
                                     "created": c.get("createdAt"), "author": login, "author_type": kind})
                threads.append({"resolved": t.get("isResolved"), "outdated": t.get("isOutdated"),
                                "path": t.get("path"), "line": t.get("line"), "comments": comments})
            info_page = page.get("pageInfo") or {}
            if not info_page.get("hasNextPage"):
                break
            after = info_page.get("endCursor")
        conversation = []
        for c in self.gh.get(f"/repos/{repo}/issues/{pr}/comments", per_page=100) or []:
            login, kind = _who(c.get("user"))
            conversation.append({"id": c["id"], "body": c.get("body") or "",
                                 "created": c.get("created_at"), "author": login, "author_type": kind})
        reviews = []
        for r in self.gh.get(f"/repos/{repo}/pulls/{pr}/reviews", per_page=100) or []:
            login, kind = _who(r.get("user"))
            reviews.append({"id": r["id"], "body": r.get("body") or "", "state": r.get("state"),
                            "created": r.get("submitted_at"), "author": login, "author_type": kind})
        return {"state": info.get("state"), "head": (info.get("head") or {}).get("ref"),
                "base": (info.get("base") or {}).get("ref"), "url": info.get("html_url"),
                "threads": threads, "conversation": conversation, "reviews": reviews}

    def reply_thread(self, repo: str, pr, comment_id, body: str) -> str:
        out = self.gh.request("POST", f"/repos/{repo}/pulls/{pr}/comments/{comment_id}/replies",
                              {"body": body})
        return (out or {}).get("html_url", "")

    def comment_pr(self, repo: str, pr, body: str) -> str:
        out = self.gh.request("POST", f"/repos/{repo}/issues/{pr}/comments", {"body": body})
        return (out or {}).get("html_url", "")

    def set_auto_merge(self, repo: str, pr, on: bool, method: str = "squash") -> str:
        """Turn GitHub auto-merge on or off. GitHub merges when the required checks pass."""
        node = (self.gh.get(f"/repos/{repo}/pulls/{int(pr)}") or {}).get("node_id")
        if not node:
            raise KeyError(f"PR {pr} not found in {repo}")
        if on:
            self.gh.graphql("mutation($id: ID!, $m: PullRequestMergeMethod!) { enablePullRequestAutoMerge("
                            "input: {pullRequestId: $id, mergeMethod: $m}) { clientMutationId } }",
                            {"id": node, "m": method.upper()})
            return "enabled"
        self.gh.graphql("mutation($id: ID!) { disablePullRequestAutoMerge(input: {pullRequestId: $id}) "
                        "{ clientMutationId } }", {"id": node})
        return "disabled"

    def merge_pr(self, repo: str, pr, method: str = "squash", require_green: bool = False) -> str:
        """Merge a PR now (autopilot, G80/G81). A check that is red, pending or cannot run does not stop it,
        unless `require_green`. Returns "merged" or "merged (CI=<state>, forced)"."""
        sha = ((self.gh.get(f"/repos/{repo}/pulls/{int(pr)}") or {}).get("head") or {}).get("sha")
        if not sha:
            raise KeyError(f"PR {pr} not found in {repo}")
        state = self.gh.commit_ci_state(repo, sha)
        green = state in ("success", "none")
        if require_green and not green:
            raise RuntimeError(f"CI={state}")
        self.gh.request("PUT", f"/repos/{repo}/pulls/{int(pr)}/merge", {"merge_method": method, "sha": sha})
        return "merged" if green else f"merged (CI={state}, forced)"

    # ------------------------------------------------------------ project helpers
    def _load_project(self):
        if self._project is None:
            proj = self.g.get("project") or {}
            data = self.gh.graphql(PROJECT_FIELDS, {"login": self.g["owner"], "number": int(proj["number"])})
            p = (data.get("organization") or {}).get("projectV2")
            if not p:
                raise KeyError(f"project #{proj['number']} not found in {self.g['owner']}")
            fields = {f["name"]: f for f in (p.get("fields") or {}).get("nodes") or [] if f and "name" in f}
            self._project = (p["id"], fields)
        return self._project

    def _item_for(self, item_id, project_id: str) -> str:
        owner, name = self.issue_repo.split("/")
        data = self.gh.graphql(ISSUE_ITEMS, {"owner": owner, "name": name, "number": int(item_id)})
        issue = (data.get("repository") or {}).get("issue") or {}
        for node in (issue.get("projectItems") or {}).get("nodes") or []:
            if (node.get("project") or {}).get("id") == project_id:
                return node["id"]
        added = self.gh.graphql(ADD_ITEM, {"project": project_id, "content": issue["id"]})
        return added["addProjectV2ItemById"]["item"]["id"]

    def _set_select(self, project_id, item, fields, field_name, option_name) -> None:
        field = fields.get(field_name)
        if not field:
            raise KeyError(f"project has no field '{field_name}'")
        option = next((o["id"] for o in field.get("options") or [] if o["name"] == option_name), None)
        if not option:
            raise KeyError(f"field '{field_name}' has no option '{option_name}'")
        self.gh.graphql(SET_FIELD, {"project": project_id, "item": item, "field": field["id"],
                                    "option": option})
