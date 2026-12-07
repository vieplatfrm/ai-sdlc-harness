"""The project workflow: a brief by the PO that lists the PBIs, then the architecture by the SA (G66)."""
from __future__ import annotations

import argparse
import copy

import pytest

from harness import config as hc
from harness import runner
from harness import runner_stages as rs
from harness import validators as v
from harness.adapters.github import GitHubAdapter
from harness.gates import ops
from tests.conftest import PBI, git
from tests.test_validators import ctx_for, errors

BRIEF = """---
artifact: brief
pbi: _project
status: draft
---
# Project brief: ShopLite

## PBIs
| ID | Title | Summary | Priority | Depends on |
|---|---|---|---|---|
| P-01 | Foundation: deployment and skeleton | The app deploys to test and a page loads. | high | none |
| P-02 | Product catalog | Shoppers browse products. | high | P-01 |
| P-03 | Shopping cart | Shoppers keep products in a cart. | high | P-02 |
"""


def test_project_steps_are_found_but_are_not_steps_of_a_pbi(cfg):
    assert "brief" not in hc.roles(cfg) and "brief" in cfg["project_roles"]
    assert hc.role_cfg(cfg, "brief")["agent"] == "sdlc-harness:po-brief"        # found through the fallback
    project = hc.for_pbi(cfg, hc.PROJECT)
    assert hc.roles(project) == ["brief", "architecture"]
    assert hc.workflow(project)["name"] == "project"
    assert hc.for_pbi(cfg, "123") is cfg


def test_project_files_have_their_own_folder(cfg):
    assert hc.spec_path("123", "project:architecture.md") == "specs/_project/architecture.md"
    assert hc.spec_path("123", "plan.md") == "specs/123/plan.md"
    assert hc.producer_of(cfg, "project:architecture.md") == "architecture"
    assert "plan" in hc.consumers_of(cfg, "project:architecture.md")


def test_config_check_covers_the_project_workflow(cfg):
    assert hc.check_config(cfg) == []
    bad = copy.deepcopy(cfg)
    bad["workflows"]["sdlc"]["steps"][2]["inputs"].append("project:nothing.md")
    assert any("no step of a project workflow writes it" in e for e in hc.check_config(bad))
    twice = copy.deepcopy(cfg)
    twice["workflows"]["lite"]["scope"] = "project"
    assert any("only one workflow may have `scope: project`" in e for e in hc.check_config(twice))
    active = copy.deepcopy(cfg)
    active["workflow"] = "project"
    assert any("has `scope: project`" in e for e in hc.check_config(active))


def test_plan_waits_for_the_project_architecture(specs_repo, merge_role, cfg):
    merge_role(specs_repo, "requirements")
    git(specs_repo, "rm", "-q", "specs/_project/architecture.md")      # not merged yet
    git(specs_repo, "commit", "-q", "-m", "chore: no architecture")
    report = ops.entry_gate(cfg, "plan", PBI, specs_repo, "main", offline=True)
    failed = [c for c in report["checks"] if c["status"] == "FAIL"]
    assert any("project:architecture.md" in c["detail"] for c in failed)


def test_status_of_the_project_lists_its_two_steps(specs_repo, capsys):
    rows = runner.pbi_status(argparse.Namespace(pbi=hc.PROJECT, repo=str(specs_repo), offline=True, code_dir=None))
    assert [r["role"] for r in rows] == ["brief", "architecture"]
    assert rows[0]["gate"] in ("READY", "PASS (partial)") and "brief.md" in rows[1]["gate"]
    runner.cmd_status(argparse.Namespace(pbi=hc.PROJECT, repo=str(specs_repo), offline=True, code_dir=None))
    assert capsys.readouterr().out.startswith("Project\n")


def test_the_prompt_says_project_not_a_pbi_number(tmp_path):
    text = rs.prompt("brief", hc.PROJECT, None, tmp_path)
    assert "the project" in text and "#_project" not in text
    assert "PBI #123" in rs.prompt("product", "123", None, tmp_path)


# ---------------------------------------------------------------- the PBI table

def table(rows: str) -> str:
    return ("## PBIs\n| ID | Title | Summary | Priority | Depends on |\n|---|---|---|---|---|\n" + rows)


def test_pbi_table_accepts_a_good_table(cfg):
    ok = table("| P-01 | Foundation | Deploy. | high | none |\n| P-02 | Catalog | Browse. | high | P-01 |\n"
               "| P-03 | Cart | Keep. | medium | P-02 |\n")
    assert errors(v.run(["pbi_table"], ctx_for(cfg, ok, "project-brief"))) == []


@pytest.mark.parametrize("rows, message", [
    ("| P-01 | Catalog | a | high | none |\n", "exactly one PBI whose title starts with 'Foundation'"),
    ("| P-01 | Foundation | a | high | none |\n| P-02 | Foundation 2 | a | high | P-01 |\n", "exactly one"),
    ("| P-01 | Foundation | a | high | P-02 |\n| P-02 | Catalog | a | high | none |\n", "depends on nothing"),
    ("| P-01 | Foundation | a | high | none |\n| P-02 | Catalog | a | high | none |\n",
     "P-02: must depend on P-01 (Foundation)"),
])
def test_the_foundation_pbi_comes_first_and_all_others_depend_on_it(cfg, rows, message):
    assert any(message in f for f in errors(v.run(["pbi_table"], ctx_for(cfg, table(rows), "project-brief"))))


def test_the_foundation_rule_can_be_turned_off(cfg):
    off = copy.deepcopy(cfg)
    off["project"]["foundation_pbi"] = False
    assert errors(v.run(["pbi_table"], ctx_for(off, table("| P-01 | Catalog | a | high | none |\n"), "project-brief"))) == []


@pytest.mark.parametrize("rows, message", [
    ("", "has no row P-nn"),
    ("| P-01 | A | a | high | none |\n| P-01 | B | b | high | none |\n", "P-01: the id is used twice"),
    ("| P-01 | A | a | urgent | none |\n", "priority 'urgent'"),
    ("| P-01 | A | a | high | P-09 |\n", "depends on P-09, which is not in the table"),
    ("| P-01 | A | a | high | P-01 |\n", "depends on itself"),
    ("| P-01 | | a | high | none |\n", "title and summary are required"),
])
def test_pbi_table_findings(cfg, rows, message):
    assert any(message in f for f in errors(v.run(["pbi_table"], ctx_for(cfg, table(rows), "project-brief"))))


# ---------------------------------------------------------------- issues from the brief

class IssueAdapter:
    def __init__(self):
        self.items = {}

    def find_by_marker(self, marker):
        return self.items.get(marker)

    def create_item(self, title, body, labels=None):
        n = 100 + len(self.items)
        item = {"number": n, "url": f"https://example.invalid/{n}", "title": title, "body": body, "labels": labels or []}
        self.items[next(m for m in body.splitlines() if m.startswith("<!-- harness:brief-item:"))] = item
        return {"number": n, "url": item["url"]}


def test_the_brief_opens_one_issue_for_each_pbi_and_a_rerun_opens_none(cfg):
    a = IssueAdapter()
    first = rs.pbi_issues_of_brief(cfg, BRIEF, a)
    assert [(r["id"], r["outcome"]) for r in first] == [("P-01", "created"), ("P-02", "created"), ("P-03", "created")]
    cart = a.items["<!-- harness:brief-item:P-03 -->"]
    assert cart["title"] == "Shopping cart" and "Depends on: P-02." in cart["body"]
    assert cart["labels"] == [] and "ready" not in cart["body"].lower().split("priority")[0]   # no trigger label
    again = rs.pbi_issues_of_brief(cfg, BRIEF, a)
    assert [r["outcome"] for r in again] == ["exists"] * 3 and len(a.items) == 3


# ---------------------------------------------------------------- GitHub adapter

class FakeGH:
    def __init__(self):
        self.calls = []

    def get_issue(self, repo, number):
        self.calls.append(("get", number))
        return {"number": number, "title": "t", "body": "", "state": "open", "labels": [], "html_url": "u"}

    def request(self, method, path, body=None, params=None):
        self.calls.append((method, path))
        return {"number": 7, "html_url": "u"}

    def get(self, path, **params):
        self.calls.append(("GET", path))
        return [{"number": 5, "body": "x <!-- harness:brief-item:P-01 --> y", "html_url": "u5"}]


def test_the_pseudo_pbi_is_the_project_issue(cfg):
    cfg = {**copy.deepcopy(cfg), "project": {"issue": 3}}
    cfg["pbi"]["github"]["issue_repo"] = "org/repo"
    gh = FakeGH()
    a = GitHubAdapter(cfg, gh)
    a.get_item("_project")
    a.comment("_project", "hi")
    a.set_label("_project", "x")
    assert ("get", 3) in gh.calls and ("POST", "/repos/org/repo/issues/3/comments") in gh.calls
    assert ("POST", "/repos/org/repo/issues/3/labels") in gh.calls
    a.get_item("12")
    assert ("get", "12") in gh.calls


def test_the_project_issue_must_be_configured(cfg):
    cfg = copy.deepcopy(cfg)
    cfg["pbi"]["github"]["issue_repo"] = "org/repo"
    with pytest.raises(RuntimeError, match="harness project init"):
        GitHubAdapter(cfg, FakeGH()).get_item("_project")


def test_find_and_create_use_the_issue_repo(cfg):
    cfg = copy.deepcopy(cfg)
    cfg["pbi"]["github"]["issue_repo"] = "org/repo"
    gh = FakeGH()
    a = GitHubAdapter(cfg, gh)
    assert a.find_by_marker("<!-- harness:brief-item:P-01 -->") == {"number": 5, "url": "u5"}
    assert a.find_by_marker("<!-- harness:brief-item:P-09 -->") is None
    assert a.create_item("T", "B")["number"] == 7 and ("POST", "/repos/org/repo/issues") in gh.calls


def test_the_loop_hook_runs_each_pass_and_a_failure_is_a_warning():
    from harness import orchestrate as orch
    from tests.test_watch import Sim, plan
    seen, sim = [], Sim([plan(done=True)])

    def boom(p):
        seen.append(p["pbi"])
        raise RuntimeError("no network")

    assert sim.go(each=boom)["stop"] == "done" and seen == ["2"]
    assert any("warning: no network" in ln for ln in sim.lines)
    assert orch  # the module under test


def test_the_entry_gate_reads_the_project_issue(cfg):
    from harness.gates.checks import e1_exists
    from harness.gates.context import GateContext

    class GH:
        def __init__(self):
            self.asked = []

        def get_issue(self, repo, number):
            self.asked.append(number)
            return {"state": "open", "labels": [{"name": "ready"}]}

        def get(self, path, **params):
            return []

    cfg = hc.for_pbi(copy.deepcopy(cfg), hc.PROJECT)
    cfg["pbi"]["github"]["issue_repo"] = "org/repo"
    base = dict(cfg=cfg, role="brief", pbi=hc.PROJECT, repo=None, ref="main", offline=False)

    def ctx(project):
        c = copy.deepcopy(cfg)
        c["project"] = project
        return GateContext(**{**base, "cfg": c, "github": GH()})

    missing = e1_exists.run(ctx({"issue": None}))
    assert missing.status == "FAIL" and "harness project init" in missing.detail
    with_issue = ctx({"issue": 3})
    assert e1_exists.run(with_issue).status == "PASS" and with_issue.github.asked == [3]


# ---------------------------------------------------------------- the mission is clarified through questions (G67)

def question(n: int, why: bool = True) -> str:
    return (f"### Q{n}. What counts as success?\nWhy it matters: It sets the goal.\n\n"
            "| Option | Result | Cost |\n|---|---|---|\n| A. 1000 orders | clear | slow |\n| B. 2000 orders | bold | risky |\n\n"
            "Default used: A\n" + ("Why the default: It fits one quarter of work.\n" if why else "") + "Reviewer action: choose A or B\n\n")


def brief(questions: str, goals: str = "G-01: 1000 orders a month (Q1) (Q2) (Q3).") -> str:
    return (f"## Goals\n- {goals}\n\n## Scope\nIn scope: web shop (Q2).\n\n## Quality targets\n| Q | T |\n|---|---|\n| Availability | 99.5% (Q3) |\n\n"
            f"## PBIs\n| ID | Title | Summary | Priority | Depends on |\n|---|---|---|---|---|\n| P-01 | Catalog | Browse. | high | none |\n\n"
            f"## Open questions\n{questions}")


def front(body: str) -> str:
    return "---\ndecisions:\n  Q1: A (default)\n  Q2: A (default)\n  Q3: A (default)\n---\n" + body


def test_a_brief_with_three_explained_questions_that_are_used_passes(cfg):
    text = front(brief(question(1) + question(2) + question(3)))
    assert errors(v.run(["brief_questions"], ctx_for(cfg, text, "project-brief"))) == []


def test_a_brief_needs_at_least_three_questions(cfg):
    text = front(brief(question(1) + question(2), goals="G-01: x (Q1) (Q2)."))
    found = errors(v.run(["brief_questions"], ctx_for(cfg, text, "project-brief")))
    assert any("2 open question(s). A brief needs 3 or more" in f for f in found)
    lenient = {**cfg, "project": {"min_questions": 2}}
    assert errors(v.run(["brief_questions"], ctx_for(lenient, text, "project-brief"))) == []


def test_every_default_needs_a_reason(cfg):
    text = front(brief(question(1) + question(2, why=False) + question(3)))
    found = errors(v.run(["brief_questions"], ctx_for(cfg, text, "project-brief")))
    assert found == ["[error] brief_questions: L" + found[0].split("L", 1)[1]] and "Q2 has no 'Why the default" in found[0]


def test_a_question_that_no_goal_scope_or_target_uses_is_flagged(cfg):
    text = front(brief(question(1) + question(2) + question(3), goals="G-01: 1000 orders a month (Q1)."))
    text = text.replace("In scope: web shop (Q2).", "In scope: web shop.").replace("99.5% (Q3)", "99.5%")
    found = errors(v.run(["brief_questions"], ctx_for(cfg, text, "project-brief")))
    assert any("Q2 is not used" in f for f in found) and any("Q3 is not used" in f for f in found)
    assert not any("Q1 is not used" in f for f in found)


def test_the_template_and_the_agent_ask_for_the_mission_and_the_reasons():
    root = runner.HARNESS_ROOT if hasattr(runner, "HARNESS_ROOT") else runner.HARNESS_HOME
    template = (root / "harness" / "templates" / "project-brief.md").read_text()
    assert "## Mission" in template and "Why the default:" in template and "## Open questions" in template
    agent = (root / "agents" / "po-brief.md").read_text()
    assert "mission" in agent.lower() and "Why the default" in agent and "Cite the question" in agent


# ---------------------------------------------------------------- harness project init (G68)

MISSION = "Build an ecommerce website MVP this quarter to boost up sales traffic."


def test_the_mission_becomes_the_title_and_the_body_of_the_project_issue():
    from harness import projectissue as pi
    assert pi.title_of(MISSION) == "Project: Build an ecommerce website MVP this quarter to boost up sales traffic"
    assert pi.title_of("x" * 200).endswith("…") and len(pi.title_of("x" * 200)) <= len("Project: ") + 80
    body = pi.body_of(MISSION + "\nMore detail.")
    assert body.startswith("## Mission") and "More detail." in body and body.rstrip().endswith(pi.MARKER)


def test_the_project_issue_is_found_by_its_marker_and_the_oldest_wins(cfg):
    from harness import projectissue as pi

    class GH:
        def get(self, path, **params):
            return [{"number": 9, "body": f"b {pi.MARKER}"}, {"number": 4, "body": f"a {pi.MARKER}"},
                    {"number": 6, "body": "other"}, {"number": 3, "body": pi.MARKER, "pull_request": {}}]

    cfg = copy.deepcopy(cfg)
    cfg["pbi"]["github"]["issue_repo"] = "org/never-cached"
    assert pi.number(cfg, GH()) == 4
    cfg["project"] = {"issue": 12}
    assert pi.number(cfg, GH()) == 12            # the configuration wins
    assert pi.number({"pbi": {"github": {"issue_repo": "org/none"}}}, type("E", (), {"get": lambda *a, **k: []})()) is None


class InitAdapter:
    def __init__(self, existing=None):
        self.created, self.gh = [], object()
        self.existing = existing

    def create_item(self, title, body, labels=None):
        self.created.append((title, body, labels))
        return {"number": 21, "url": "https://example.invalid/21"}


def init_args(**kw):
    base = dict(mission=MISSION, file=None, repo=".", no_run=False, poll=0, no_respond=False, dry_run=False)
    return argparse.Namespace(**{**base, **kw})


@pytest.fixture
def init_env(specs_repo, monkeypatch):
    from harness import projectissue as pi
    pi._FOUND.clear()
    adapter = InitAdapter()
    monkeypatch.setattr(rs, "adapter", lambda cfg: adapter)
    started = []
    monkeypatch.setattr(runner, "cmd_orchestrate", lambda a: started.append(a) or 0)
    monkeypatch.setattr(pi, "number", lambda cfg, gh: pi._FOUND.get("existing"))
    return {"repo": specs_repo, "adapter": adapter, "started": started, "pi": pi}


def test_project_init_opens_the_issue_with_the_trigger_label_and_starts_the_workflow(init_env):
    e = init_env
    assert runner.cmd_project_init(init_args(repo=str(e["repo"]))) == 0
    (title, body, labels), = e["adapter"].created
    assert labels == ["ready"] and title.startswith("Project: Build an ecommerce") and e["pi"].MARKER in body
    (started,) = e["started"]
    assert started.project is True and started.pbi is None and started.chat is False and started.dry_run is False


def test_project_init_with_no_run_only_opens_the_issue(init_env, capsys):
    e = init_env
    runner.cmd_project_init(init_args(repo=str(e["repo"]), no_run=True))
    assert len(e["adapter"].created) == 1 and e["started"] == []
    assert "harness orchestrate --project" in capsys.readouterr().out


def test_project_init_on_an_existing_project_continues_it_and_opens_no_second_issue(init_env, capsys):
    e = init_env
    e["pi"]._FOUND["existing"] = 5
    runner.cmd_project_init(init_args(repo=str(e["repo"])))
    assert e["adapter"].created == [] and len(e["started"]) == 1
    assert "The project issue exists: #5" in capsys.readouterr().out


def test_project_init_dry_run_opens_nothing(init_env, capsys):
    e = init_env
    assert runner.cmd_project_init(init_args(repo=str(e["repo"]), dry_run=True)) == 0
    out = capsys.readouterr().out
    assert "would open the project issue" in out and e["adapter"].created == [] and e["started"] == []


def test_project_init_needs_a_mission_and_reads_a_file(init_env, tmp_path):
    e = init_env
    with pytest.raises(runner.UsageError, match="give the mission"):
        runner.cmd_project_init(init_args(repo=str(e["repo"]), mission=None))
    f = tmp_path / "mission.txt"
    f.write_text("Sell books online.\nFor students.\n")
    runner.cmd_project_init(init_args(repo=str(e["repo"]), mission=None, file=str(f), no_run=True))
    assert "For students." in e["adapter"].created[0][1]


def test_the_cli_parses_project_init():
    args = runner.build_parser().parse_args(["project", "init", MISSION, "--no-run"])
    assert args.fn is runner.cmd_project_init and args.mission == MISSION and args.no_run is True


def test_issues_of_the_brief_are_put_on_the_project_board_once(cfg):
    """G73: issues #55 to #57 were in no Project, so their status could not be seen or set."""
    class BoardAdapter(IssueAdapter):
        def __init__(self):
            super().__init__()
            self.board = []

        def add_to_project(self, number, state=None):
            self.board.append((number, state))

    rs._ON_BOARD.clear()
    a = BoardAdapter()
    rs.pbi_issues_of_brief(cfg, BRIEF, a)
    assert [n for n, _ in a.board] == [100, 101, 102] and {s for _, s in a.board} == {None}   # no backlog state
    rs.pbi_issues_of_brief(cfg, BRIEF, a)                                                     # the loop asks again
    assert len(a.board) == 3
    rs._ON_BOARD.clear()
    with_backlog = copy.deepcopy(cfg)
    with_backlog["pbi"]["github"]["project"]["status_map"]["backlog"] = "Backlog"
    b = BoardAdapter()
    rs.pbi_issues_of_brief(with_backlog, BRIEF, b)
    assert {s for _, s in b.board} == {"backlog"}
    rs._ON_BOARD.clear()


# ---------------------------------------------------------------- G74: a technical PBI follows its own workflow

def test_the_type_column_is_optional_and_must_name_a_workflow_with_a_label(cfg):
    rows = ("| P-01 | Foundation | a | high | none | technical |\n| P-02 | Catalog | a | high | P-01 | business |\n"
            "| P-03 | Cart | a | high | P-02 |\n")
    assert errors(v.run(["pbi_table"], ctx_for(cfg, table(rows), "project-brief"))) == []
    bad = "| P-01 | Foundation | a | high | none | infra |\n"
    assert any("type 'infra'" in f for f in errors(v.run(["pbi_table"], ctx_for(cfg, table(bad), "project-brief"))))


def test_a_technical_row_opens_an_issue_with_the_workflow_label(cfg):
    class LabelAdapter(IssueAdapter):
        pass
    a = LabelAdapter()
    brief = BRIEF.replace("| high | none |\n| P-02", "| high | none | technical |\n| P-02", 1)
    rs._ON_BOARD.clear()
    rs.pbi_issues_of_brief(cfg, brief, a)
    assert a.items["<!-- harness:brief-item:P-01 -->"]["labels"] == ["type:technical"]
    assert a.items["<!-- harness:brief-item:P-02 -->"]["labels"] == []
    rs._ON_BOARD.clear()


def test_the_technical_workflow_has_no_ba_and_shares_the_other_steps(cfg):
    tech = hc.resolve({**copy.deepcopy(cfg), "workflow": "technical"})
    assert hc.roles(tech) == hc.roles(cfg)                                    # the same step ids
    assert tech["roles"]["requirements"]["role"] == "tl-requirements" and cfg["roles"]["requirements"]["role"] == "ba"
    assert tech["roles"]["demo"]["role"] == "tl-demo" and cfg["roles"]["demo"]["role"] == "ba-demo"
    assert not {"ba", "ba-demo"} & {r["role"] for r in tech["roles"].values()}
    assert tech["roles"]["plan"]["role"] == "tl" and tech["roles"]["adr"]["role"] == "sa"
    assert hc.check_config(tech) == []


def test_a_pbi_workflow_comes_from_the_env_the_labels_the_progress_file_or_the_default(cfg, tmp_path, monkeypatch):
    monkeypatch.delenv("HARNESS_WORKFLOW", raising=False)
    assert hc.workflow_name(hc.for_pbi(cfg, "9")) == "sdlc"                                  # the default
    assert hc.workflow_name(hc.for_pbi(cfg, "9", labels=["ready", "type:technical"])) == "technical"
    (tmp_path / "specs" / "9").mkdir(parents=True)
    (tmp_path / "specs" / "9" / "progress.md").write_text("# Progress\n\nWorkflow: technical\n\n| Step |\n")
    assert hc.workflow_name(hc.for_pbi(cfg, "9", repo=tmp_path)) == "technical"              # the progress file
    assert hc.workflow_name(hc.for_pbi(cfg, "9", repo=tmp_path, labels=[])) == "technical"
    monkeypatch.setenv("HARNESS_WORKFLOW", "sdlc")                                           # a run's hooks
    assert hc.workflow_name(hc.for_pbi(cfg, "9", repo=tmp_path, labels=["type:technical"])) == "sdlc"
    monkeypatch.setenv("HARNESS_WORKFLOW", "project")                                        # never a project workflow
    assert hc.workflow_name(hc.for_pbi(cfg, "9")) == "sdlc"


def test_two_workflows_may_not_share_a_label(cfg):
    bad = copy.deepcopy(cfg)
    bad["workflows"]["lite"]["label"] = "type:technical"
    assert any("also selects workflow" in e for e in hc.check_config(bad))
    bad["workflows"]["lite"]["label"] = ""
    assert any("must be a label name" in e for e in hc.check_config(bad))
