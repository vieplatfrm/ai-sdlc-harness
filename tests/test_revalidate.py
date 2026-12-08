"""`harness revalidate` (G76): a CI failure made by an older harness does not block E3 for ever."""
from pathlib import Path

import yaml

from harness import runner
from harness.gates import github_client as ghc

ROOT = Path(__file__).resolve().parents[1]


def client(check_runs, statuses):
    gh = ghc.GitHub("token")
    pages = {"check-runs": {"check_runs": check_runs}, "status": {"statuses": statuses,
                                                                   "state": statuses[0]["state"] if statuses else ""}}
    gh.get = lambda path, **params: pages[path.rsplit("/", 1)[-1]]
    return gh


FAILED = [{"name": "validate / harness validators", "status": "completed", "conclusion": "failure"}]


def test_the_revalidate_status_decides_over_old_check_runs():
    assert client(FAILED, []).commit_ci_state("o/r", "abc") == "failure"
    ok = [{"context": ghc.REVALIDATE_CONTEXT, "state": "success"}]
    assert client(FAILED, ok).commit_ci_state("o/r", "abc") == "success"
    bad = [{"context": ghc.REVALIDATE_CONTEXT, "state": "error"}]
    assert client([], bad).commit_ci_state("o/r", "abc") == "failure"
    assert client([], [{"context": ghc.REVALIDATE_CONTEXT, "state": "pending"}]).commit_ci_state("o/r", "a") == "pending"


def test_revalidate_dispatches_for_the_last_change(specs_repo, merge_role, capsys, monkeypatch):
    merge_role(specs_repo, "requirements")
    monkeypatch.setattr(runner.gitutil, "remote_slug", lambda repo: "acme/specs")
    f = "specs/123/requirements.md"
    sha = runner.gitutil.last_commit(specs_repo, "HEAD", f)
    assert runner.main(["revalidate", "--file", f, "--repo", str(specs_repo), "--ref", "HEAD", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert f"revalidate_sha={sha}" in out and "gh workflow run harness.yml" in out
    assert runner.main(["revalidate", "--file", "specs/none.md", "--repo", str(specs_repo), "--ref", "HEAD"]) == 2


def test_the_workflows_wire_the_dispatch():
    reusable = yaml.safe_load((ROOT / ".github/workflows/validate.yml").read_text())
    assert "revalidate_sha" in reusable[True]["workflow_call"]["inputs"]
    wf = yaml.safe_load((ROOT / "examples/specs-repo/.github/workflows/harness.yml").read_text())
    assert "revalidate_sha" in wf[True]["workflow_dispatch"]["inputs"]
    validate = wf["jobs"]["validate"]
    assert "workflow_dispatch" in validate["if"] and validate["permissions"]["statuses"] == "write"
    assert validate["with"]["revalidate_sha"] == "${{ inputs.revalidate_sha }}"
    assert "workflow_dispatch" in wf["jobs"]["route"]["if"]
