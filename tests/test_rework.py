"""Rework rounds (G77): a demo with open findings sends the TL back to plan.md, then the chain runs again."""
from pathlib import Path

import pytest

from harness import config as hc
from harness import orchestrate as orch
from harness import runner
from harness import runner_stages as rs
from tests.test_watch import Sim, plan, rows_done

DEMO = """---
artifact: demo-report
open_findings: 1
---
# Demo

## Findings
| ID | Kind | REQ | Severity | Description | Status |
|---|---|---|---|---|---|
| F-01 | bug | REQ-02 | major | proxy cannot bind port 80 | open |
| F-02 | bug | REQ-03 | minor | old, closed | closed |
"""
TOKEN = orch.digest(DEMO)
PLAN = "---\nartifact: plan\n---\n# Plan\n\n## Tasks\n| ID | Task |\n|---|---|\n| T-01 | one |\n"


def with_round(n=1, token=TOKEN):
    return PLAN + f"\n## Rework\n### Round {n} (demo {token})\nF-01: T-02\n"


def reader(plan_text, demo=DEMO):
    return lambda name: {"plan.md": plan_text, "demo.md": demo}.get(name)


@pytest.fixture
def cfg(cfg):
    return cfg


def test_open_findings_are_read_from_the_table():
    assert [f["id"] for f in orch.open_findings(DEMO)] == ["F-01"]
    assert orch.open_findings(DEMO)[0]["kind"] == "bug"


def test_the_sdlc_and_technical_workflows_declare_a_rework_step(cfg):
    for name in ("sdlc", "technical"):
        assert hc.workflow(cfg, name)["rework"] == {"step": "plan", "max_rounds": 2}


def test_a_demo_with_findings_makes_the_next_step_a_rework_round(cfg):
    p = orch.plan(cfg, "2", rows_done(cfg), "x", lambda pbi, row: f"harness run --role {row['role']} --pbi {pbi}",
                  read_spec=reader(PLAN))
    assert p["done"] is False and p["rework_round"]["state"] == "needed" and p["rework_round"]["round"] == 1
    assert p["next"][0]["rework"] is True and p["next"][0]["command"].endswith("--role plan --pbi 2 --rework")
    assert "The TL plans rework round 1 for F-01" in orch.render(p)


def test_an_open_rework_pr_is_waited_for_not_run_again(cfg):
    rows = rows_done(cfg)
    next(r for r in rows if r["role"] == "plan")["pr"] = "#90 open"
    p = orch.plan(cfg, "2", rows, "x", lambda *_: "", read_spec=reader(PLAN))
    assert p["next"] == [] and p["waiting"][0]["pr"] == "#90" and "rework" in p["waiting"][0]["step"]


def test_a_merged_round_waits_for_the_downstream_to_go_stale(cfg):
    p = orch.plan(cfg, "2", rows_done(cfg), "x", lambda *_: "", read_spec=reader(with_round()))
    assert p["rework_round"]["state"] == "added" and p["next"] == []
    assert any(b["transient"] for b in p["blocked"])
    sim = Sim([p, plan(done=True)])
    assert sim.go() == {"stop": "done", "code": 0} and sim.sleeps == [7]


def test_the_new_demo_gets_a_new_round_until_the_limit(cfg):
    one = with_round(1, "aaaaaaa")                       # a round for an older demo
    p = orch.plan(cfg, "2", rows_done(cfg), "x", lambda *_: "", read_spec=reader(one))
    assert p["rework_round"]["state"] == "needed" and p["rework_round"]["round"] == 2
    two = one + "### Round 2 (demo bbbbbbb)\nF-01: T-03\n"
    p = orch.plan(cfg, "2", rows_done(cfg), "x", lambda *_: "", read_spec=reader(two))
    assert p["rework_round"]["state"] == "exhausted" and p["next"] == []
    sim = Sim([p])
    assert sim.go() == {"stop": "rework", "code": 1} and any("2 rework rounds are used" in ln for ln in sim.lines)


def test_config_check_rejects_a_bad_rework_block(cfg):
    bad = {**cfg, "workflows": {**cfg["workflows"], "sdlc": {**cfg["workflows"]["sdlc"],
                                                              "rework": {"step": "nope", "max_rounds": 0}}}}
    assert any("rework" in e for e in hc.check_config(bad))


def test_the_run_flag_is_only_for_the_rework_step(specs_repo, capsys):
    with pytest.raises(runner.UsageError, match="rework"):
        runner.new_context(type("A", (), {"repo": str(specs_repo), "role": "implement", "pbi": "123", "task": "T-01",
                                           "rework": True, "run_id": "r1", "offline": True})())


def test_the_prompt_names_the_round_and_the_digits(tmp_path):
    (tmp_path / "specs" / "7").mkdir(parents=True)
    (tmp_path / "specs/7/demo.md").write_text(DEMO)
    (tmp_path / "specs/7/plan.md").write_text(PLAN)
    text = rs.prompt("plan", "7", None, tmp_path, rework=True)
    assert "rework round 1" in text and f"### Round 1 (demo {TOKEN})" in text and "F-01" in text
    assert "rework" not in rs.prompt("plan", "7", None, tmp_path)


def step_in(tmp_path, cfg):
    return rs.Step(cfg=cfg, role="plan", pbi="7", task=None, pr_number=None, specs_dir=tmp_path, code_dir=None,
                   audit_dir=None, rework=True)


def repo_with(tmp_path, base_plan, new_plan, monkeypatch):
    (tmp_path / "specs" / "7").mkdir(parents=True, exist_ok=True)
    (tmp_path / "specs/7/demo.md").write_text(DEMO)
    (tmp_path / "specs/7/plan.md").write_text(new_plan)
    monkeypatch.setattr(rs.gitutil, "show", lambda *a, **k: base_plan)


def test_the_check_wants_the_heading_every_finding_and_the_old_tasks(tmp_path, cfg, monkeypatch):
    step = step_in(tmp_path, cfg)
    good = PLAN + f"| T-02 | fix |\n\n## Rework\n### Round 1 (demo {TOKEN})\nF-01: T-02\n"
    repo_with(tmp_path, PLAN, good, monkeypatch)
    assert rs.rework_problems(step, tmp_path) == []
    repo_with(tmp_path, PLAN, PLAN, monkeypatch)
    assert "no '### Round N" in rs.rework_problems(step, tmp_path)[0]
    repo_with(tmp_path, PLAN, PLAN + f"\n## Rework\n### Round 1 (demo {TOKEN})\nnothing\n", monkeypatch)
    assert "does not answer the open finding F-01" in rs.rework_problems(step, tmp_path)[0]
    changed = good.replace("| T-01 | one |", "| T-01 | other |")
    repo_with(tmp_path, PLAN, changed, monkeypatch)
    assert "task T-01 was changed" in rs.rework_problems(step, tmp_path)[0]
    repo_with(tmp_path, PLAN, good.replace("| T-01 | one |\n", ""), monkeypatch)
    assert "task T-01 was removed" in rs.rework_problems(step, tmp_path)[0]


def test_the_argv_of_a_rework_run_has_the_flag():
    argv = runner._step_argv("run", {"role": "plan", "pbi": "2", "task": None, "rework": True}, Path("/x"))
    assert argv[-1] == "--rework" and "--role" in argv


def test_a_person_can_allow_more_rework_rounds_for_one_run(monkeypatch):
    """G85: --rework-rounds N beats rework.max_rounds, without a config change."""
    wf = {"rework": {"step": "plan", "max_rounds": 2}}
    monkeypatch.delenv("HARNESS_REWORK_ROUNDS", raising=False)
    assert hc.rework_of(wf)["max_rounds"] == 2
    monkeypatch.setenv("HARNESS_REWORK_ROUNDS", "3")
    assert hc.rework_of(wf)["max_rounds"] == 3
    assert hc.rework_of({}) is None


def test_a_rework_round_runs_after_the_plan_step_ran_in_the_same_loop():
    """G86: the loop ran `plan` as a stale step, later the demo asked for a rework round (also the `plan` role)."""
    step = {"step": "TL", "role": "plan", "task": None, "command": "plan"}
    rework = {"step": "TL (rework round 4)", "role": "plan", "task": None, "rework": True, "command": "rework"}
    base = {"pbi": "62", "done": False, "waiting": [], "blocked": [], "rework": []}
    plans = iter([{**base, "next": [step]}, {**base, "next": [rework]}, {**base, "next": [], "done": True}])
    ran = []
    result = orch.watch(lambda: next(plans), lambda kind, item: ran.append(item["command"]) or 0,
                        sleep=lambda s: None, out=lambda s: None)
    assert ran == ["plan", "rework"] and result["stop"] == "done"


def test_a_gate_check_that_lost_its_connection_is_unknown_not_blocked():
    """G89: one dropped GitHub connection stopped the loop, though the step was ready."""
    from harness import progress
    assert progress.state_of({"gate": "NOT READY: E7 check crashed: Remote end closed connection without response"}) \
        == ("unknown", "GitHub did not answer")
    assert progress.state_of({"gate": "NOT READY: E7 check crashed: KeyError: 'tasks'"})[0] == "waiting"
    assert progress.state_of({"gate": "NOT READY: E7 T-17 has no merged PR"})[0] == "waiting"


def test_a_step_that_ran_before_a_rework_round_runs_again_after_it():
    """G90: quality ran, the demo asked for a round, and after the round quality is due again in the same loop."""
    qa = {"step": "QE-2", "role": "quality", "task": None, "command": "quality"}
    rework = {"step": "TL (rework round 4)", "role": "plan", "task": None, "rework": True, "command": "rework"}
    base = {"pbi": "62", "done": False, "waiting": [], "blocked": [], "rework": []}
    plans = iter([{**base, "next": [qa]}, {**base, "next": [rework]}, {**base, "next": [qa]},
                  {**base, "next": [], "done": True}])
    ran = []
    result = orch.watch(lambda: next(plans), lambda kind, item: ran.append(item["command"]) or 0,
                        sleep=lambda s: None, out=lambda s: None)
    assert ran == ["quality", "rework", "quality"] and result["stop"] == "done"


def test_a_demo_that_ci_marked_stale_does_not_start_another_round(cfg):
    """G93: the mark changes the text of demo.md, so its digest no longer matched the round that answers it."""
    view = hc.resolve({**cfg, "workflow": "technical"})
    demo = "---\nstatus: stale\nopen_findings: 1\n---\n| F-06 | bug | REQ-02 | major | no proof | open |\n"
    plan_text = "### Round 5 (demo ac53c5f)\n"
    assert orch.rework_state(view, plan_text, demo)["state"] == "stale"
    assert orch.rework_state(view, plan_text, demo.replace("stale", "approved"))["state"] != "stale"


def test_a_done_step_can_run_once_more_with_rerun(cfg):
    """G94: after a person fixes the host, deploy runs again although deployment.md is approved."""
    rows = rows_done(cfg)
    p = orch.plan(cfg, "2", rows, "x", lambda pbi, row: f"harness run --role {row['role']} --pbi {pbi}",
                  read_spec=reader(PLAN), rerun=["deploy"])
    assert p["done"] is False and p["drift"] == []
    assert p["next"][0]["role"] == "deploy" and p["next"][0]["rerun"] is True
    assert p["next"][0]["command"] == "harness run --role deploy --pbi 2"


def test_rerun_does_not_force_a_step_that_is_already_in_review(cfg):
    rows = rows_done(cfg)
    next(r for r in rows if r["role"] == "deploy")["gate"] = "in review"
    p = orch.plan(cfg, "2", rows, "x", lambda *_: "", read_spec=reader(PLAN), rerun=["deploy"])
    assert p["next"] == [] and p["waiting"][0]["role"] == "deploy"


def test_rerun_names_a_step_of_the_workflow(cfg):
    assert runner.parse_rerun(cfg, ["deploy,demo"]) == ["deploy", "demo"]
    with pytest.raises(runner.UsageError, match="not a step of workflow"):
        runner.parse_rerun(cfg, ["nope"])
