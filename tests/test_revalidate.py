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
    reusable = yaml.safe_load((ROOT / ".github/workflows/revalidate.yml").read_text())
    assert "sha" in reusable[True]["workflow_call"]["inputs"] and reusable["permissions"]["statuses"] == "write"
    shared = yaml.safe_load((ROOT / ".github/workflows/validate.yml").read_text())
    assert "statuses" not in shared["permissions"]   # the code repo grants none: a call would fail to start
    wf = yaml.safe_load((ROOT / "examples/specs-repo/.github/workflows/harness.yml").read_text())
    assert "revalidate_sha" in wf[True]["workflow_dispatch"]["inputs"]
    job = wf["jobs"]["revalidate"]
    assert job["uses"].split("@")[0].endswith("/revalidate.yml") and job["permissions"]["statuses"] == "write"
    assert job["with"]["sha"] == "${{ inputs.revalidate_sha }}" and "workflow_dispatch" in job["if"]
    assert "workflow_dispatch" not in wf["jobs"]["validate"]["if"]
    assert "workflow_dispatch" in wf["jobs"]["route"]["if"]


def test_project_adr_files_belong_to_the_project_workflow(cfg):
    """G76: an ADR change under specs/_project is the architecture step's, not the per-PBI adr step's."""
    from harness.gates import ops
    pairs = ops.owners_of_changes(cfg, ["specs/_project/adr/ADR-01.md", "specs/_project/architecture.md"])
    assert pairs == {("_project", "architecture")}
