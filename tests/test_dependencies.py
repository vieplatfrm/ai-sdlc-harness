"""G96: a PBI that says `Depends on: P-nn` starts only when the issue of that brief item is closed (E1)."""
import copy

import pytest

from harness import config as hc
from harness.gates.checks import e1_exists
from harness.gates.context import GateContext

REPO = "org/specs"


@pytest.fixture(autouse=True)
def only_the_pbi_input(monkeypatch):
    """The file inputs of the role need a repo on disk; these tests cover the PBI check only."""
    real = hc.role_inputs
    monkeypatch.setattr(e1_exists.hc, "role_inputs",
                        lambda cfg, role: [i for i in real(cfg, role) if i.kind == "pbi"])


def marker(item: str) -> str:
    return f"Part of the brief.\n\n<!-- harness:brief-item:{item} -->"


class GH:
    """Issues by number. `get` answers the marker search like the GitHub issue list."""

    def __init__(self, issues: dict):
        self.issues = issues

    def get_issue(self, repo, number):
        return self.issues.get(int(number))

    def get(self, path, **params):
        return [{"number": n, "body": i["body"], "html_url": f"u{n}"} for n, i in self.issues.items()]


def issue(body: str, state: str = "open", labels=("ready",)) -> dict:
    return {"number": 57, "body": body, "state": state, "labels": [{"name": n} for n in labels]}


def run_e1(cfg: dict, pbi_issue: dict, others: dict):
    cfg = copy.deepcopy(cfg)
    cfg["pbi"]["github"]["issue_repo"] = REPO
    gh = GH({57: pbi_issue, **others})
    ctx = GateContext(cfg=cfg, role="requirements", pbi="57", repo=None, ref="main", offline=False, github=gh)
    return e1_exists.run(ctx)


def test_a_done_dependency_lets_the_pbi_start(cfg):
    result = run_e1(cfg, issue(f"Depends on: P-01. Start this PBI after those are done.\n{marker('P-03')}"),
                    {55: {"body": marker("P-01"), "state": "closed", "labels": []}})
    assert result.status == "PASS", result.detail


def test_an_open_dependency_stops_the_pbi(cfg):
    result = run_e1(cfg, issue(f"Depends on: P-01. Start this PBI after those are done.\n{marker('P-03')}"),
                    {55: {"body": marker("P-01"), "state": "open", "labels": []}})
    assert result.status == "FAIL"
    assert "depends on P-01" in result.detail and "PBI #55" in result.detail and "not done" in result.detail


def test_every_listed_dependency_must_be_done(cfg):
    result = run_e1(cfg, issue("Depends on: P-01 and P-02. Start after."),
                    {55: {"body": marker("P-01"), "state": "closed", "labels": []},
                     56: {"body": marker("P-02"), "state": "open", "labels": []}})
    assert result.status == "FAIL" and "depends on P-02" in result.detail


def test_a_dependency_with_no_issue_stops_the_pbi(cfg):
    result = run_e1(cfg, issue("Depends on: P-09. Start after."), {})
    assert result.status == "FAIL" and "depends on P-09, which has no issue" in result.detail


def test_no_dependency_line_passes(cfg):
    assert run_e1(cfg, issue("Plain PBI body, no dependency."), {}).status == "PASS"
    assert run_e1(cfg, issue("Depends on: -. Start after."), {}).status == "PASS"


def test_offline_skips_the_pbi_and_so_its_dependencies(cfg):
    ctx = GateContext(cfg=copy.deepcopy(cfg), role="requirements", pbi="57", repo=None, ref="main",
                      offline=True, github=None)
    assert e1_exists.run(ctx).status == "SKIPPED"
