"""The watch loop of `harness orchestrate` (G62): runs steps, waits for merges, answers comments."""
from __future__ import annotations

import os

import pytest

from harness import config as hc
from harness import orchestrate as orch


def plan(*, nxt=(), waiting=(), blocked=(), done=False, pbi="2"):
    return {"pbi": pbi, "workflow": "sdlc", "done": done, "progress_file": "present", "drift": [],
            "next": [{"step": s.upper(), "role": s, "task": None, "command": f"harness run --role {s} --pbi {pbi}"}
                     for s in nxt],
            "waiting": [{"step": r.upper(), "pr": pr, "role": r, "task": None, "comments": c, "code": False,
                         "what": "x", "detail": d} for r, pr, c, d in waiting],
            "blocked": [{"step": "BA", "why": w, "unknown": u} for w, u in blocked]}


class Sim:
    """A script of plans, one for each get_plan() call. Records the runs and the sleeps."""

    def __init__(self, plans, exit_codes=None):
        self.plans, self.runs, self.sleeps, self.lines = list(plans), [], [], []
        self.exit_codes = list(exit_codes or [])

    def get_plan(self):
        return self.plans.pop(0) if len(self.plans) > 1 else self.plans[0]

    def run(self, kind, item):
        self.runs.append((kind, item.get("role"), item.get("pr")))
        return self.exit_codes.pop(0) if self.exit_codes else 0

    def go(self, **kw):
        return orch.watch(self.get_plan, self.run, sleep=self.sleeps.append, out=self.lines.append, poll=7, **kw)


def test_it_runs_a_step_waits_for_the_merge_and_runs_the_next():
    sim = Sim([plan(nxt=["product"]),
               plan(waiting=[("product", "#5", False, "")]),
               plan(waiting=[("product", "#5", False, "")]),
               plan(nxt=["requirements"]),
               plan(waiting=[("requirements", "#6", False, "")]),
               plan(done=True)])
    result = sim.go()
    assert result == {"stop": "done", "code": 0}
    assert sim.runs == [("run", "product", None), ("run", "requirements", None)]
    assert sim.sleeps == [7, 7, 7]  # waits only while a PR is in review
    assert sum("waiting:" in ln for ln in sim.lines) == 2  # a line only when the state changes


def test_when_all_steps_are_done_the_issue_is_completed():
    calls = []
    sim = Sim([plan(done=True)])
    assert sim.go(complete=lambda: calls.append(1))["stop"] == "done" and calls == [1]


def test_a_failed_completion_is_a_warning_with_the_command_to_run():
    def bad():
        raise RuntimeError("no token")

    sim = Sim([plan(done=True)])
    assert sim.go(complete=bad) == {"stop": "done", "code": 0}
    assert any("harness complete --pbi 2" in ln for ln in sim.lines)


def test_a_review_comment_starts_a_reply_once():
    waiting = plan(waiting=[("product", "#5", True, "1 to answer")])
    sim = Sim([waiting, waiting, plan(done=True)])
    assert sim.go()["stop"] == "done"
    assert sim.runs == [("respond", "product", "#5")]
    assert sim.sleeps == [7]  # the same open comment is not answered twice: it waits


def test_a_new_comment_starts_another_reply():
    sim = Sim([plan(waiting=[("product", "#5", True, "1 to answer")]),
               plan(waiting=[("product", "#5", True, "2 to answer")]), plan(done=True)])
    sim.go()
    assert [r[0] for r in sim.runs] == ["respond", "respond"]


def test_replies_can_be_switched_off():
    sim = Sim([plan(waiting=[("product", "#5", True, "1 to answer")]), plan(done=True)])
    sim.go(respond=False)
    assert sim.runs == []


def test_a_run_that_needs_a_human_stops_the_loop():
    sim = Sim([plan(nxt=["product"]), plan(done=True)], exit_codes=[1])
    assert sim.go() == {"stop": "needs-human", "code": 1}
    assert len(sim.runs) == 1


def test_a_failed_reply_stops_the_loop():
    sim = Sim([plan(waiting=[("product", "#5", True, "1 to answer")])], exit_codes=[1])
    assert sim.go()["stop"] == "needs-human"


def test_github_not_answering_is_retried_then_stops():
    unknown = plan(blocked=[("GitHub did not answer", True)])
    sim = Sim([unknown])
    assert sim.go(unknown_retries=2) == {"stop": "blocked", "code": 1}
    assert sim.sleeps == [7, 7]


def test_github_recovering_goes_on():
    sim = Sim([plan(blocked=[("GitHub did not answer", True)]), plan(done=True)])
    assert sim.go()["stop"] == "done"


def test_checks_still_running_on_a_merged_file_are_waited_for():
    """G63: BA merged, CI of requirements.md was still pending, SA looked blocked and the loop stopped."""
    pending = plan(blocked=[("E3 requirements.md CI=pending on d3ca279c", False)])
    pending["blocked"][0]["transient"] = True
    sim = Sim([pending, pending, plan(nxt=["solution"]), plan(done=True)])
    assert sim.go()["stop"] == "done"
    assert sim.runs == [("run", "solution", None)]
    assert sim.sleeps == [7, 7] and sum("checks still run" in ln for ln in sim.lines) == 1


def test_plan_marks_a_pending_check_as_transient(cfg):
    rows = [{"role": "requirements", "task": None, "artifact": "x", "status": "-", "pr": "#4 merged", "gate": "done", "code": False},
            {"role": "plan", "task": None, "artifact": "x", "status": "-", "pr": "-",
             "gate": "NOT READY: E3 requirements.md CI=pending on d3ca279c", "code": False}]
    p = orch.plan(cfg, "2", rows, None, lambda *_: "")
    assert p["blocked"][0]["transient"] is True and p["blocked"][0]["unknown"] is False


def test_a_blocked_step_with_nothing_in_review_stops():
    sim = Sim([plan(blocked=[("waits for product.md", False)])])
    assert sim.go() == {"stop": "blocked", "code": 1}
    assert any("waits for product.md" in ln for ln in sim.lines)


def test_a_step_that_stays_ready_after_its_run_is_not_run_a_third_time():
    sim = Sim([plan(nxt=["product"])])
    assert sim.go()["stop"] == "no-progress"
    assert len(sim.runs) == 1 and sim.sleeps == [7]  # one re-read for GitHub lag, then it stops


def test_once_does_one_action():
    sim = Sim([plan(nxt=["product"]), plan(nxt=["requirements"])])
    assert sim.go(once=True)["stop"] == "once"
    assert len(sim.runs) == 1


def test_the_progress_file_is_created_first_and_a_failure_does_not_stop():
    calls = []

    def bad():
        calls.append(1)
        raise RuntimeError("no network")

    sim = Sim([plan(done=True)])
    assert sim.go(init=bad)["stop"] == "done" and calls == [1]
    assert any("progress file not created" in ln for ln in sim.lines)


def test_a_second_watcher_is_refused_and_a_stale_lock_is_taken_over(tmp_path):
    path = tmp_path / "lock.pid"
    with orch.Lock(path):
        assert path.read_text() == str(os.getpid())
        with pytest.raises(orch.Busy):
            with orch.Lock(path):
                pass
    assert not path.exists()
    path.write_text("999999999")  # no such process
    with orch.Lock(path):
        assert path.read_text() == str(os.getpid())


def test_orchestrator_block_is_checked(cfg):
    assert hc.check_config(cfg) == [] and hc.orchestrator_cfg(cfg)["poll_seconds"] == 60
    for bad in ({"poll_seconds": 0}, {"unknown_retries": -1}, {"respond_to_comments": "yes"}):
        broken = {**cfg, "orchestrator": bad}
        assert any(next(iter(bad)) in e for e in hc.check_config(broken)), bad


# ---------------------------------------------------------------- done_when: the demo can send the PBI back

def rows_done(cfg):
    return [{"role": r, "task": None, "artifact": "x", "status": "-", "pr": "#1 merged", "gate": "done", "code": False}
            for r in hc.roles(cfg)]


def demo_text(open_findings):
    return f"---\nartifact: demo\nopen_findings: {open_findings}\n---\n# Demo\n"


def test_a_pbi_with_open_demo_findings_is_not_done(cfg):
    read = lambda name: demo_text(2) if name == "demo.md" else None   # noqa: E731
    p = orch.plan(cfg, "2", rows_done(cfg), "x", lambda *_: "", read_spec=read)
    assert p["done"] is False
    assert p["rework"] == [{"file": "demo.md", "field": "open_findings", "value": 2, "wanted": 0}]
    assert "rework needed: demo.md has open_findings = 2" in orch.render(p)


def test_a_pbi_with_a_clean_demo_is_done(cfg):
    p = orch.plan(cfg, "2", rows_done(cfg), "x", lambda *_: "", read_spec=lambda n: demo_text(0))
    assert p["done"] is True and p["rework"] == []


def test_a_missing_front_matter_field_is_rework(cfg):
    p = orch.plan(cfg, "2", rows_done(cfg), "x", lambda *_: "", read_spec=lambda n: "# no front matter\n")
    assert p["done"] is False and p["rework"][0]["value"] is None


def test_the_loop_stops_on_rework_and_does_not_complete_the_issue():
    calls = []
    rework = plan()
    rework["rework"] = [{"file": "demo.md", "field": "open_findings", "value": 2, "wanted": 0}]
    sim = Sim([rework])
    assert sim.go(complete=lambda: calls.append(1)) == {"stop": "rework", "code": 1}
    assert calls == [] and any("demo.md has open_findings = 2" in ln for ln in sim.lines)


def test_done_when_is_checked_by_config_check(cfg):
    import copy
    bad = copy.deepcopy(cfg)
    bad["workflows"]["sdlc"]["done_when"] = [{"file": "nope.md", "field": "x", "equals": 0}, {"file": "demo.md"}]
    errors = hc.check_config(bad)
    assert any("no step writes 'nope.md'" in e for e in errors) and any("needs `file`, `field` and `equals`" in e for e in errors)


def test_the_devops_agent_gets_the_deploy_commands_in_its_context(cfg):
    import copy
    from harness import instructions_loader as il
    cfg = copy.deepcopy(cfg)
    cfg["commands"]["deploy"] = ["docker compose up -d"]
    text = il.build_context(cfg, "deploy", pbi="2")
    assert "## Commands you run" in text and "deploy: docker compose up -d" in text
    assert "smoke: none configured" in text
    assert "## Commands you run" not in il.build_context(cfg, "plan", pbi="2")


def test_every_role_of_the_default_workflow_has_an_agent_file(cfg):
    from harness import runner
    for sid in hc.roles(cfg):
        name = hc.role_cfg(cfg, sid)["agent"].split(":", 1)[1]
        assert (runner.HARNESS_HOME / "agents" / f"{name}.md").is_file(), sid


# ---------------------------------------------------------------- autopilot (G80)

def test_autopilot_merges_a_waiting_pr_and_goes_on_without_sleeping():
    sim = Sim([plan(nxt=["product"]),
               plan(waiting=[("product", "#5", False, "")]),
               plan(nxt=["requirements"]),
               plan(done=True)])
    assert sim.go(merge=True) == {"stop": "done", "code": 0}
    assert sim.runs == [("run", "product", None), ("merge", "product", "#5"), ("run", "requirements", None)]
    assert sim.sleeps == []


def test_autopilot_waits_while_checks_run_and_a_person_mode_never_merges():
    sim = Sim([plan(waiting=[("product", "#5", False, "")]), plan(done=True)], exit_codes=[1])
    sim.go(merge=True)
    assert sim.runs == [("merge", "product", "#5")] and sim.sleeps == [7]   # not merged yet: poll again
    sim = Sim([plan(waiting=[("product", "#5", False, "")]), plan(done=True)])
    sim.go()
    assert ("merge", "product", "#5") not in sim.runs
