"""`gate.py doctor`: check the GitHub adapter setup (section 5.1 step 6)."""
from __future__ import annotations

import base64
import re
from pathlib import Path

import yaml

from harness.gates.github_client import GitHub, GitHubError

# `uses: <owner>/<repo>/.github/workflows/<file>.yml@<ref>`: a call to a reusable harness workflow
USES_RE = re.compile(r"^\s*(?:-\s*)?uses:\s*['\"]?(?P<repo>[\w.-]+/[\w.-]+)/(?P<file>\.github/workflows/"
                     r"[\w.-]+\.ya?ml)@(?P<ref>[\w./-]+)", re.M)
SECRET_RE = re.compile(r"secrets\.(?P<name>[A-Za-z_][A-Za-z0-9_]*)")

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


def run(cfg: dict, gh: GitHub | None, specs_dir: Path | None = None) -> list[tuple[str, str, str]]:
    """List of (check, PASS|FAIL|WARN, detail). specs_dir: the specs repo clone, for its workflows."""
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

    texts: dict[str, list[str]] = {}  # caller repo → its workflow files
    if specs_dir and repos.get("specs"):
        texts[repos["specs"]] = _local_workflows(Path(specs_dir))
    code = repos.get("code")
    if code and "<" not in str(code):
        branch = repos.get("code_default_branch", "develop")
        texts[code] = _remote_workflows(gh, code, branch)
        rows += default_branch_check(gh, code, branch)
        rows += code_validate_check(code, texts[code])
    rows += workflow_access(gh, {repo: workflow_refs(files) for repo, files in texts.items()})
    rows += secrets_check(gh, texts)
    return rows


def _required_secrets(text: str) -> set[str] | None:
    """Required `on.workflow_call.secrets` of a reusable workflow, or None when the text does not
    declare them (then every `secrets.NAME` is treated as needed, as before). Optional provider
    API keys (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, ...) are not missing for the default setup."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        return None
    if not isinstance(data, dict):
        return None
    on = data.get("on", data.get(True))  # YAML 1.1 parses an unquoted `on:` as True
    wc = on.get("workflow_call") if isinstance(on, dict) else None
    if not isinstance(wc, dict):
        return None
    secrets = wc.get("secrets")
    if not isinstance(secrets, dict):
        return set()
    return {str(name) for name, conf in secrets.items()
            if not isinstance(conf, dict) or conf.get("required", True)}


def needed_secrets(gh: GitHub, texts: list[str]) -> set[str]:
    """Secrets these workflow files use, also through the harness workflows they call
    (`secrets: inherit` passes the caller's secrets on)."""
    def names(t: str) -> set[str]:
        declared = _required_secrets(t)
        return declared if declared is not None else {m.group("name") for m in SECRET_RE.finditer(t)}

    out = set()
    for t in texts:
        out |= names(t)
    for t in texts:
        for m in USES_RE.finditer(t):
            try:
                f = gh.get(f"/repos/{m.group('repo')}/contents/{m.group('file')}", ref=m.group("ref")) or {}
            except GitHubError:
                continue  # workflow_access reports a missing ref
            body = base64.b64decode(f.get("content") or "").decode("utf-8", "replace")
            out |= names(body)
    return out - {"GITHUB_TOKEN"}


def _secret_names(gh: GitHub, repo: str, kind: str) -> set[str]:
    return {s["name"] for s in (gh.get(f"/repos/{repo}/actions/{kind}", per_page=100) or {}).get("secrets") or []}


def secrets_check(gh: GitHub, texts: dict[str, list[str]]) -> list[tuple[str, str, str]]:
    """Every secret the harness workflows use is set for the repo (repo or org secret).
    GitHub shows the names only, never the values. Without them every run stops with
    "Secret ... is required, but not provided" (G14)."""
    rows: list[tuple[str, str, str]] = []
    for repo, files in texts.items():
        need = needed_secrets(gh, files)
        if not need:
            continue
        try:
            have = _secret_names(gh, repo, "secrets") | _secret_names(gh, repo, "organization-secrets")
        except GitHubError as exc:
            rows.append(("secrets", "WARN", f"{repo}: cannot list secrets ({exc.status}, needs repo admin). "
                                            f"It needs: {', '.join(sorted(need))}"))
            continue
        missing = sorted(need - have)
        rows.append(("secrets", "FAIL" if missing else "PASS",
                     f"{repo}: missing {', '.join(missing)}. Add them as org secrets for this repo "
                     f"(Settings → Secrets and variables → Actions)" if missing
                     else f"{repo}: {', '.join(sorted(need))}"))
    return rows


def code_validate_check(repo: str, texts: list[str]) -> list[tuple[str, str, str]]:
    """A code repo calls validate.yml with `kind: code` and `specs_repo`: the config and the specs
    live in the specs repo. Without it the validators stop on the config placeholders (G33)."""
    calls = [t for t in texts if "workflows/validate.yml@" in t and re.search(r"^\s*kind:\s*code\b", t, re.M)]
    if not calls:
        return []
    if all(re.search(r"^\s*specs_repo:\s*\S+/\S+", t, re.M) for t in calls):
        return [("code validate", "PASS", f"{repo}: validate.yml gets specs_repo")]
    return [("code validate", "FAIL", f"{repo}: validate.yml (kind: code) needs `specs_repo: <owner>/<specs repo>`. "
                                      "Copy it from examples/code-repo/.github/workflows/harness.yml")]


def default_branch_check(gh: GitHub, repo: str, branch: str) -> list[tuple[str, str, str]]:
    """GitHub runs `issue_comment` and `repository_dispatch` with the workflow file of the
    repo's default branch. When that is not `branch` and has no harness workflow, comments on
    task PRs start nothing (G25)."""
    try:
        default = (gh.get(f"/repos/{repo}") or {}).get("default_branch")
    except GitHubError:
        return []
    if not default or default == branch or workflow_refs(_remote_workflows(gh, repo, default)):
        return []
    return [("default branch", "WARN",
             f"{repo}: the default branch is {default}, which has no harness workflow, so PR comments "
             f"trigger nothing. Make {branch} the default branch (Settings → General), or add "
             f"harness.yml to {default}")]


def workflow_refs(texts: list[str]) -> set[tuple[str, str]]:
    """{(harness repo, ref)} for every reusable workflow call in these workflow files."""
    return {(m.group("repo"), m.group("ref")) for t in texts for m in USES_RE.finditer(t)}


def _local_workflows(repo_dir: Path) -> list[str]:
    wf = repo_dir / ".github" / "workflows"
    return [f.read_text(encoding="utf-8") for f in sorted(wf.glob("*.y*ml"))] if wf.is_dir() else []


def _remote_workflows(gh: GitHub, repo: str, ref: str | None = None) -> list[str]:
    """The workflow files of `repo` at `ref` (default branch when None; empty when unreadable)."""
    params = {"ref": ref} if ref else {}
    out: list[str] = []
    try:
        for e in gh.get(f"/repos/{repo}/contents/.github/workflows", **params) or []:
            if str(e.get("name", "")).endswith((".yml", ".yaml")):
                f = gh.get(f"/repos/{repo}/contents/{e['path']}", **params) or {}
                out.append(base64.b64decode(f.get("content") or "").decode("utf-8", "replace"))
    except GitHubError:
        return []
    return out


def workflow_access(gh: GitHub, callers: dict[str, set[tuple[str, str]]]) -> list[tuple[str, str, str]]:
    """Can the specs and code repos call the harness reusable workflows? (G25)

    GitHub rejects the whole workflow file ("workflow file issue", no job runs) when the
    pinned ref does not exist, or when the harness repo is private and its Actions access
    does not include the caller.
    """
    rows: list[tuple[str, str, str]] = []
    for caller, refs in callers.items():
        if not refs:
            rows.append(("workflows", "WARN", f"{caller}: no call to a harness workflow found"))
    by_repo: dict[str, set[str]] = {}
    for refs in callers.values():
        for repo, ref in refs:
            by_repo.setdefault(repo, set()).add(ref)
    for repo, refs in sorted(by_repo.items()):
        users = sorted(c for c, r in callers.items() if any(x[0] == repo for x in r))
        try:
            info = gh.get(f"/repos/{repo}") or {}
        except GitHubError as exc:
            rows.append(("workflow repo", "FAIL", f"{repo}: {exc}"))
            continue
        for ref in sorted(refs):
            try:
                gh.get(f"/repos/{repo}/commits/{ref}")
                rows.append(("workflow ref", "PASS", f"{repo}@{ref}"))
            except GitHubError:
                rows.append(("workflow ref", "FAIL",
                             f"{repo}@{ref} does not exist. Push it: git push origin {ref}"))
        if info.get("visibility", "private" if info.get("private") else "public") == "public":
            rows.append(("workflow access", "PASS", f"{repo} is public"))
            continue
        owner = (info.get("owner") or {}).get("login") or repo.split("/")[0]
        level_fix = "organization" if (info.get("owner") or {}).get("type") != "User" else "user"
        fix = (f"Settings → Actions → General → Access, or: gh api -X PUT "
               f"repos/{repo}/actions/permissions/access -f access_level={level_fix}")
        try:
            level = (gh.get(f"/repos/{repo}/actions/permissions/access") or {}).get("access_level")
        except GitHubError as exc:
            rows.append(("workflow access", "WARN",
                         f"{repo} is private; cannot read its Actions access ({exc.status}, needs admin). "
                         f"Check it: {fix}"))
            continue
        if level in (None, "none"):
            rows.append(("workflow access", "FAIL",
                         f"{repo} is private and its workflows are not shared, so {', '.join(users)} "
                         f"cannot call them (every run fails as a workflow file issue). {fix}"))
            continue
        other = [u for u in users if u.split("/")[0] != owner]
        if other and level != "enterprise":
            rows.append(("workflow access", "FAIL",
                         f"{repo} (private, access {level}) cannot be called from another owner: "
                         f"{', '.join(other)}"))
            continue
        rows.append(("workflow access", "PASS", f"{repo} is private, access: {level}"))
    return rows
