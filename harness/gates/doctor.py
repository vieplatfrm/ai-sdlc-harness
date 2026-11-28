"""`gate.py doctor`: check the GitHub adapter setup (section 5.1 step 6)."""
from __future__ import annotations

from harness.gates.github_client import GitHub, GitHubError

PROJECT_QUERY = """
query($login: String!, $number: Int!) {
  organization(login: $login) {
    projectV2(number: $number) {
      title
      fields(first: 50) {
        nodes {
          ... on ProjectV2FieldCommon { name }
          ... on ProjectV2SingleSelectField { name options { name } }
        }
      }
    }
  }
}
"""


def run(cfg: dict, gh: GitHub | None) -> list[tuple[str, str, str]]:
    """List of (check, PASS|FAIL|WARN, detail)."""
    rows: list[tuple[str, str, str]] = []
    if gh is None:
        return [("token", "FAIL", "no GITHUB_TOKEN, GH_TOKEN or `gh auth token`")]
    pg = (cfg.get("pbi") or {}).get("github") or {}
    repos = cfg.get("repos") or {}
    audit = ((cfg.get("audit") or {}).get("git_repo") or {}).get("repo")

    try:
        scopes = gh.token_scopes()
        if scopes is None:
            rows.append(("token", "PASS", "App or fine-grained token"))
        else:
            missing = {"repo", "project"} - scopes
            rows.append(("token scopes", "FAIL" if missing else "PASS",
                         f"missing {', '.join(sorted(missing))}. Run: gh auth refresh -s project"
                         if missing else ", ".join(sorted(scopes))))
    except GitHubError as exc:
        return [("token", "FAIL", str(exc))]

    targets = [("issue repo", pg.get("issue_repo")), ("specs repo", repos.get("specs")),
               ("code repo", repos.get("code")), ("audit repo", audit)]
    for label, slug in targets:
        if not slug or "<" in str(slug):
            rows.append((label, "FAIL", f"not configured ({slug})"))
            continue
        try:
            info = gh.get(f"/repos/{slug}") or {}
            perms = info.get("permissions") or {}
            write = perms.get("push")
            status = "PASS" if write in (True, None) else "WARN"
            rows.append((label, status, f"{slug}" + ("" if write in (True, None) else " (read only)")))
        except GitHubError as exc:
            rows.append((label, "FAIL", f"{slug}: {exc}"))

    issue_repo = pg.get("issue_repo")
    if issue_repo and "<" not in issue_repo:
        try:
            have = {lb["name"] for lb in gh.get(f"/repos/{issue_repo}/labels", per_page=100) or []}
            want = [pg.get("trigger_label", "ready"), *((pg.get("labels") or {}).values())]
            missing = [w for w in want if w not in have]
            rows.append(("labels", "FAIL" if missing else "PASS",
                         f"missing: {', '.join(missing)}" if missing else ", ".join(want)))
        except GitHubError as exc:
            rows.append(("labels", "FAIL", str(exc)))

    proj = pg.get("project") or {}
    owner = pg.get("owner")
    if proj.get("owner_type", "organization") != "organization":
        rows.append(("project", "FAIL", "GitHub Apps cannot reach user-owned Projects"))
    elif not owner or "<" in str(owner):
        rows.append(("project", "FAIL", "pbi.github.owner is not set"))
    else:
        try:
            data = gh.graphql(PROJECT_QUERY, {"login": owner, "number": int(proj.get("number", 0))})
            p = ((data.get("organization") or {}).get("projectV2"))
            if not p:
                rows.append(("project", "FAIL", f"project #{proj.get('number')} not found in {owner}"))
            else:
                rows.append(("project", "PASS", f"#{proj.get('number')} {p.get('title')}"))
                fields = {f.get("name"): f for f in (p.get("fields") or {}).get("nodes") or [] if f}
                sf = fields.get(proj.get("status_field", "Status"))
                if not sf:
                    rows.append(("status field", "FAIL", f"no field '{proj.get('status_field')}'"))
                else:
                    have = {o["name"] for o in sf.get("options") or []}
                    missing = [s for s in (proj.get("status_map") or {}).values() if s not in have]
                    rows.append(("status names", "FAIL" if missing else "PASS",
                                 f"missing options: {', '.join(missing)}" if missing else "all present"))
                step = proj.get("step_field")
                if step:
                    rows.append(("step field", "PASS" if step in fields else "WARN",
                                 step if step in fields else f"'{step}' not found (optional)"))
        except GitHubError as exc:
            rows.append(("project", "FAIL", str(exc)))
    return rows
