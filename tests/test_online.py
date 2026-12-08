"""Online checks (E3, E7, E8) and event routing, with a fake GitHub client."""
from pathlib import Path

from harness.ci import steps
from harness.gates.checks import e3_validators_green, e7_joins, e8_concurrency
from harness.gates.context import GateContext
from tests.conftest import PBI, git

MERGED = {"state": "closed", "merged_at": "2026-11-27T10:00:00Z"}
OPEN = {"state": "open", "merged_at": None}


class FakeGitHub:
    def __init__(self, prs=None, ci="success", runs=None):
        self.prs = prs or {}
        self.ci = ci
        self.runs = runs or []

    def prs_for_branch(self, repo, branch):
        return self.prs.get(branch, [])

    def commit_ci_state(self, repo, sha):
        return self.ci

    def active_runs(self, repo):
        return self.runs

    def get_issue(self, repo, number):
        return {"state": "open", "labels": [{"name": "ready"}]}


def ctx(cfg, repo, role, gh, task=None):
    cfg = {**cfg, "repos": {**cfg["repos"], "specs": "org/specs", "code": "org/code"}}
    return GateContext(cfg=cfg, role=role, pbi=PBI, repo=Path(repo), ref="main", task=task, github=gh)


def all_roles(repo, merge_role):
    for r in ("requirements", "plan", "adr", "test-spec"):
        merge_role(repo, r)


def test_e3_needs_green_ci(specs_repo, merge_role, cfg):
    merge_role(specs_repo, "requirements")
    assert e3_validators_green.run(ctx(cfg, specs_repo, "requirements", FakeGitHub(ci="success"))).status == "PASS"
    res = e3_validators_green.run(ctx(cfg, specs_repo, "requirements", FakeGitHub(ci="failure")))
    assert res.status == "FAIL" and "CI=failure" in res.detail and "harness revalidate" in res.detail


def test_e7_task_dependencies(specs_repo, merge_role, cfg):
    all_roles(specs_repo, merge_role)
    res = e7_joins.run(ctx(cfg, specs_repo, "implement", FakeGitHub(), task="T-02"))
    assert res.status == "FAIL" and "depends on T-01" in res.detail
    gh = FakeGitHub(prs={"feature/123-T-01": [MERGED]})
    assert e7_joins.run(ctx(cfg, specs_repo, "implement", gh, task="T-02")).status == "PASS"


def test_e7_qe2_waits_for_every_task(specs_repo, merge_role, cfg):
    all_roles(specs_repo, merge_role)
    gh = FakeGitHub(prs={"feature/123-T-01": [MERGED], "feature/123-T-02": [OPEN]})
    res = e7_joins.run(ctx(cfg, specs_repo, "quality", gh))
    assert res.status == "FAIL"
    assert "T-02 PR is still open" in res.detail and "T-03 has no merged PR" in res.detail
    gh = FakeGitHub(prs={f"feature/123-T-0{i}": [MERGED] for i in (1, 2, 3)})
    assert e7_joins.run(ctx(cfg, specs_repo, "quality", gh)).status == "PASS"


def test_e8_one_run_per_pbi_and_role(specs_repo, cfg, monkeypatch):
    monkeypatch.setenv("GITHUB_RUN_ID", "1")
    gh = FakeGitHub(runs=[{"id": 9, "display_title": "harness pbi-123-quality"}])
    res = e8_concurrency.run(ctx(cfg, specs_repo, "quality", gh))
    assert res.status == "FAIL" and "run 9" in res.detail
    monkeypatch.setenv("GITHUB_RUN_ID", "9")   # the run itself does not count
    assert e8_concurrency.run(ctx(cfg, specs_repo, "quality", gh)).status == "PASS"


def test_route_label_review_and_dispatch(specs_repo, merge_role, cfg):
    all_roles(specs_repo, merge_role)
    assert steps.route_event(cfg, specs_repo, "issues", {
        "action": "labeled", "label": {"name": "ready"}, "issue": {"number": 123}}) == [
        {"role": "requirements", "pbi": "123", "task": "", "pr_number": ""}]
    assert steps.route_event(cfg, specs_repo, "issues", {
        "action": "labeled", "label": {"name": "bug"}, "issue": {"number": 123}}) == []
    review = {"review": {"state": "changes_requested"},
              "pull_request": {"number": 45, "head": {"ref": "spec/123/adr"}}}
    assert steps.route_event(cfg, specs_repo, "pull_request_review", review) == [
        {"role": "adr", "pbi": "123", "task": "", "pr_number": "45"}]
    jobs = steps.route_event(cfg, specs_repo, "repository_dispatch", {
        "action": "harness-code-merged", "client_payload": {"pbi": "123", "task": "T-01"}})
    assert [(j["role"], j["task"]) for j in jobs] == [("implement", "T-02"), ("quality", "")]


def test_route_push_marks_stale_and_reruns(specs_repo, merge_role, cfg):
    for r in ("requirements", "plan", "adr"):
        merge_role(specs_repo, r)
    before = git(specs_repo, "rev-parse", "HEAD").strip()
    p = specs_repo / "specs" / PBI / "requirements.md"
    p.write_text(p.read_text().replace("Only failed logins in a row count.", "Only failed logins in a row count now."))
    git(specs_repo, "commit", "-qam", "docs(specs): change requirements")
    jobs = steps.route_event(cfg, specs_repo, "push", {
        "before": before, "after": "HEAD", "head_commit": {"message": "docs(specs): change"}},
        push_stale=False)
    assert ("adr", "") in [(j["role"], j["task"]) for j in jobs]
    assert "status: stale" in (specs_repo / "specs" / PBI / "adr-log.md").read_text()
    assert steps.route_event(cfg, specs_repo, "push", {
        "before": before, "after": "HEAD", "head_commit": {"message": steps.STALE_SUBJECT}}) == []
