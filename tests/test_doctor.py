"""`gate.py doctor`: can the specs and code repos call the harness workflows (G25)."""
from __future__ import annotations

import base64

from harness.gates import doctor
from harness.gates.github_client import GitHubError

SPECS_WF = """
jobs:
  validate:
    uses: acme/ai-sdlc-harness/.github/workflows/validate.yml@v1.2.0
  run:
    uses: acme/ai-sdlc-harness/.github/workflows/run-role.yml@v1.2.0
  app:
    steps:
      - uses: actions/create-github-app-token@v1
"""
CODE_WF = "jobs:\n  validate:\n    uses: 'acme/ai-sdlc-harness/.github/workflows/validate.yml@v1.2.0'\n"


class FakeGH:
    def __init__(self, routes: dict):
        self.routes = routes

    def get(self, path, **_):
        if path not in self.routes:
            raise GitHubError(404, "Not Found")
        out = self.routes[path]
        if isinstance(out, GitHubError):
            raise out
        return out


def routes(visibility="private", access="organization", tags=("v1.2.0",), owner="acme"):
    r = {
        "/repos/acme/ai-sdlc-harness": {"visibility": visibility, "owner": {"login": owner,
                                                                          "type": "Organization"}},
        "/repos/acme/ai-sdlc-harness/actions/permissions/access": {"access_level": access},
        "/repos/acme/code/contents/.github/workflows": [{"name": "harness.yml",
                                                         "path": ".github/workflows/harness.yml"}],
        "/repos/acme/code/contents/.github/workflows/harness.yml": {
            "content": base64.b64encode(CODE_WF.encode()).decode()},
    }
    for t in tags:
        r[f"/repos/acme/ai-sdlc-harness/commits/{t}"] = {"sha": "abc"}
    return r


def check(gh, tmp_path, specs="acme/specs"):
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "harness.yml").write_text(SPECS_WF)
    callers = {specs: doctor.workflow_refs(doctor._local_workflows(tmp_path)),
               "acme/code": doctor.workflow_refs(doctor._remote_workflows(gh, "acme/code"))}
    return doctor.workflow_access(gh, callers)


def status(rows, name):
    return [(s, d) for n, s, d in rows if n == name]


def test_workflow_refs_only_reusable_harness_calls():
    assert doctor.workflow_refs([SPECS_WF, CODE_WF]) == {("acme/ai-sdlc-harness", "v1.2.0")}


def test_private_shared_with_org_passes(tmp_path):
    rows = check(FakeGH(routes()), tmp_path)
    assert all(s == "PASS" for _, s, _ in rows), rows
    assert status(rows, "workflow access")[0][1].endswith("access: organization")


def test_private_not_shared_fails_with_fix(tmp_path):
    rows = check(FakeGH(routes(access="none")), tmp_path)
    [(s, d)] = status(rows, "workflow access")
    assert s == "FAIL"
    assert "acme/code, acme/specs" in d and "access_level=organization" in d


def test_missing_tag_fails(tmp_path):
    rows = check(FakeGH(routes(tags=())), tmp_path)
    [(s, d)] = status(rows, "workflow ref")
    assert s == "FAIL" and "git push origin v1.2.0" in d


def test_public_repo_needs_no_access_setting(tmp_path):
    r = routes(visibility="public")
    del r["/repos/acme/ai-sdlc-harness/actions/permissions/access"]
    rows = check(FakeGH(r), tmp_path)
    assert status(rows, "workflow access") == [("PASS", "acme/ai-sdlc-harness is public")]


def test_access_unreadable_is_a_warning(tmp_path):
    r = routes()
    r["/repos/acme/ai-sdlc-harness/actions/permissions/access"] = GitHubError(403, "Resource not accessible")
    [(s, d)] = status(check(FakeGH(r), tmp_path), "workflow access")
    assert s == "WARN" and "needs admin" in d


def test_caller_of_another_owner_fails(tmp_path):
    [(s, d)] = status(check(FakeGH(routes()), tmp_path, specs="other/specs"), "workflow access")
    assert s == "FAIL" and "other/specs" in d


def test_repo_without_harness_workflow_warns():
    rows = doctor.workflow_access(FakeGH({}), {"acme/specs": set()})
    assert rows == [("workflows", "WARN", "acme/specs: no call to a harness workflow found")]


class RefGH(FakeGH):
    """Workflow files per branch: develop has harness.yml, the default branch (main) has none."""

    def get(self, path, ref=None, **_):
        if "/contents/" in path and ref == "main":
            raise GitHubError(404, "Not Found")
        return super().get(path)


def test_default_branch_without_workflow_warns():
    r = routes()
    r["/repos/acme/code"] = {"default_branch": "main"}
    [(n, s, d)] = doctor.default_branch_check(RefGH(r), "acme/code", "develop")
    assert (n, s) == ("default branch", "WARN") and "Make develop the default branch" in d


def test_default_branch_same_as_code_branch_is_fine():
    r = routes()
    r["/repos/acme/code"] = {"default_branch": "develop"}
    assert doctor.default_branch_check(RefGH(r), "acme/code", "develop") == []


RUN_ROLE = "steps:\n  - with:\n      key: ${{ secrets.ANTHROPIC_API_KEY }}\n      app: ${{ secrets.HARNESS_APP_ID }}\n"
CALLER = ("jobs:\n  run:\n    uses: acme/ai-sdlc-harness/.github/workflows/run-role.yml@v1.2.0\n"
          "    secrets: inherit\n  app:\n    steps:\n      - with:\n          id: ${{ secrets.HARNESS_APP_ID }}\n"
          "          t: ${{ secrets.GITHUB_TOKEN }}\n")


def secret_routes(repo_secrets=(), org_secrets=()):
    return {
        "/repos/acme/ai-sdlc-harness/contents/.github/workflows/run-role.yml": {
            "content": base64.b64encode(RUN_ROLE.encode()).decode()},
        "/repos/acme/specs/actions/secrets": {"secrets": [{"name": n} for n in repo_secrets]},
        "/repos/acme/specs/actions/organization-secrets": {"secrets": [{"name": n} for n in org_secrets]},
    }


def test_needed_secrets_ignores_optional_provider_keys():
    from pathlib import Path
    body = (Path(__file__).resolve().parents[1] / ".github" / "workflows"
            / "run-role.yml").read_text(encoding="utf-8")
    routes = {
        "/repos/acme/ai-sdlc-harness/contents/.github/workflows/run-role.yml": {
            "content": base64.b64encode(body.encode()).decode()},
    }
    assert doctor.needed_secrets(FakeGH(routes), [CALLER]) == {
        "HARNESS_APP_ID", "HARNESS_APP_PRIVATE_KEY",
        "HARNESS_AUDIT_APP_ID", "HARNESS_AUDIT_APP_PRIVATE_KEY"}   # optional API keys are not required


def test_needed_secrets_follow_the_called_workflow():
    assert doctor.needed_secrets(FakeGH(secret_routes()), [CALLER]) == {"ANTHROPIC_API_KEY", "HARNESS_APP_ID"}


def test_secrets_missing_fail():
    [(n, s, d)] = doctor.secrets_check(FakeGH(secret_routes(org_secrets=["HARNESS_APP_ID"])),
                                       {"acme/specs": [CALLER]})
    assert (n, s) == ("secrets", "FAIL") and "missing ANTHROPIC_API_KEY." in d


def test_secrets_from_repo_and_org_pass():
    gh = FakeGH(secret_routes(repo_secrets=["ANTHROPIC_API_KEY"], org_secrets=["HARNESS_APP_ID"]))
    assert doctor.secrets_check(gh, {"acme/specs": [CALLER]})[0][1] == "PASS"


def test_secrets_unreadable_warn():
    r = secret_routes()
    r["/repos/acme/specs/actions/secrets"] = GitHubError(403, "Must have admin rights")
    [(n, s, d)] = doctor.secrets_check(FakeGH(r), {"acme/specs": [CALLER]})
    assert s == "WARN" and "ANTHROPIC_API_KEY, HARNESS_APP_ID" in d


def test_code_validate_needs_specs_repo():
    without = "jobs:\n  v:\n    uses: acme/h/.github/workflows/validate.yml@v1\n    with:\n      kind: code\n"
    with_it = without + "      specs_repo: acme/specs\n"
    assert doctor.code_validate_check("acme/code", [without])[0][1] == "FAIL"
    assert doctor.code_validate_check("acme/code", [with_it])[0][1] == "PASS"
    assert doctor.code_validate_check("acme/code", ["jobs: {}\n"]) == []
