"""PR discussion: open items, the replies check, routing, and a review run end to end."""
from __future__ import annotations

import json
import shutil
import stat
import sys
from pathlib import Path

import pytest

from harness import config as hc
from harness import frontmatter as fm
from harness import review
from harness.gates import ops
from harness import runner
from harness.ci import steps

from .conftest import FIXTURES, PBI, git
from .test_runner import env, only_run  # noqa: F401  (pytest fixture)

M = review.marker


def thread(cid, *bodies, resolved=False, path="specs/123/requirements.md"):
    comments = [{"id": cid + i, "body": b, "author": "ann", "author_type": "User",
                 "created": f"2026-11-28T10:0{i}:00Z"} for i, b in enumerate(bodies)]
    return {"resolved": resolved, "outdated": False, "path": path, "line": 19, "comments": comments}


def conv(cid, body, author_type="User", created="2026-11-28T11:00:00Z"):
    return {"id": cid, "body": body, "author": "ann", "author_type": author_type, "created": created}


# ---------------------------------------------------------------- open items

def test_open_items_keeps_only_what_waits_for_the_agent():
    data = {
        "threads": [
            thread(100, "Is captcha really out?"),                          # open
            thread(200, "Typo here", resolved=True),                        # resolved
            thread(300, "Why?", "Because X.\n\n" + M("t300", "r1")),        # last word is the harness
            thread(400, "Why?", "Because X.\n\n" + M("t400", "r1"), "Not convinced."),  # human again
        ],
        "conversation": [
            conv(500, "Please add a story for admins."),                    # open
            conv(600, "Done before?"),                                      # answered below
            conv(700, "> ann: Done before?\n\n**BA agent** (answered): Yes.\n\n" + M("c600", "r1")),
            conv(800, "ci bot noise", author_type="Bot"),                   # bot
        ],
        "reviews": [
            {"id": 900, "state": "APPROVED", "body": "LGTM", "author_type": "User"},
            {"id": 901, "state": "CHANGES_REQUESTED", "body": "See comments.", "author_type": "User",
             "created": "2026-11-28T09:00:00Z"},
            {"id": 902, "state": "COMMENTED", "body": "", "author_type": "User"},
        ],
    }
    items = review.open_items(data)
    assert [i["id"] for i in items] == ["r901", "t100", "t400", "c500"]
    t400 = next(i for i in items if i["id"] == "t400")
    assert t400["reply_to"] == 400 and [c.get("harness") for c in t400["conversation"]] == [False, True, False]
    assert "harness:reply-to" not in t400["conversation"][1]["body"]
    assert review.rounds(data) == 1


def test_render_md_shows_ids_and_earlier_replies():
    items = review.open_items({"threads": [thread(400, "Why?", "Because X.\n\n" + M("t400", "r1"), "No.")]})
    text = review.render_md(9, items)
    assert "## t400: thread on `specs/123/requirements.md` line 19" in text
    assert "**you (earlier reply):**" in text and "> No." in text


# ---------------------------------------------------------------- replies check

@pytest.fixture
def cfg(specs_repo):
    return hc.load_config(specs_repo)


RV = {"items": [{"id": "t1", "kind": "thread"}, {"id": "c2", "kind": "conversation"}]}


def test_replies_pass(cfg):
    replies = [{"id": "t1", "action": "answered", "body": "Captcha is out of scope. See item 1."},
               {"id": "c2", "action": "declined", "body": "The PBI names users only. Admins are not in it."}]
    assert review.check_replies(cfg, RV, replies, changed=False) == []


@pytest.mark.parametrize("replies,changed,expect", [
    (None, False, "is missing"),
    ("not valid JSON: x", False, "not valid JSON"),
    ([{"id": "t1", "action": "answered", "body": "Yes."}], False, "item c2: no reply"),
    ([{"id": "t9", "action": "answered", "body": "Yes."}], False, "unknown item id"),
    ([{"id": "t1", "action": "maybe", "body": "Yes."}], False, "action must be one of"),
    ([{"id": "t1", "action": "answered", "body": "\n".join(["Yes."] * 6)}], False, "6 lines, budget 5"),
    ([{"id": "t1", "action": "changed", "body": "I changed it."}], False, "no change"),
    ([{"id": "t1", "action": "answered", "body": " ".join(["word"] * 30) + "."}], False, "words"),
])
def test_replies_fail(cfg, replies, changed, expect):
    problems = review.check_replies(cfg, RV, replies, changed)
    assert any(expect in p for p in problems), problems


# ---------------------------------------------------------------- routing

def review_event(state, ref=f"spec/{PBI}/requirements", body="", sender="User", pr_state="open"):
    return {"action": "submitted", "sender": {"type": sender},
            "review": {"state": state, "body": body},
            "pull_request": {"number": 9, "state": pr_state, "head": {"ref": ref}}}


@pytest.mark.parametrize("event,expected", [
    (review_event("commented"), "requirements"),
    (review_event("changes_requested"), "requirements"),
    (review_event("approved"), None),
    (review_event("commented", sender="Bot"), None),
    (review_event("commented", body="x " + M("t1", "r1")), None),
    (review_event("commented", ref="topic/foo"), None),
    (review_event("commented", pr_state="closed"), None),
    (review_event("commented", ref=f"feature/{PBI}-T-01"), "implement"),
])
def test_route_reviews(cfg, event, expected):
    job = steps.route_review(cfg, "pull_request_review", event)
    assert (job or {}).get("role") == expected
    if job:
        assert job["pr_number"] == "9" and job["pbi"] == PBI


def test_route_pr_comments(cfg):
    def lookup(repo, n):
        return {"head": {"ref": f"spec/{PBI}/requirements"}, "state": "open"}
    ev = {"action": "created", "sender": {"type": "User"}, "repository": {"full_name": "o/specs"},
          "issue": {"number": 9, "state": "open", "pull_request": {"url": "u"}},
          "comment": {"body": "Why two stories?"}}
    assert steps.route_review(cfg, "issue_comment", ev, lookup) == \
        {"role": "requirements", "pbi": PBI, "task": "", "pr_number": "9"}
    plain_issue = {**ev, "issue": {"number": 1, "state": "open"}}                # a PBI comment
    ours = {**ev, "comment": {"body": "ok " + M("c1", "r1")}}
    for e in (plain_issue, ours):
        assert steps.route_review(cfg, "issue_comment", e, lookup) is None


def test_route_code_repo_dispatch_and_switch_off(cfg):
    ev = {"action": "harness-review",
          "client_payload": {"pbi": PBI, "task": "T-01", "pr_number": "4", "state": "commented"}}
    assert steps.route_event(cfg, Path("."), "repository_dispatch", ev) == \
        [{"role": "implement", "pbi": PBI, "task": "T-01", "pr_number": "4"}]
    cfg["review"] = {"discussion": False}
    assert steps.route_event(cfg, Path("."), "repository_dispatch", ev) == []
    assert steps.route_review(cfg, "pull_request_review", review_event("commented")) is None
    assert steps.route_review(cfg, "pull_request_review", review_event("changes_requested"))["role"] == "requirements"


# ---------------------------------------------------------------- a review run, end to end

FAKE_REVIEWER = """#!{python}
import json, os, sys
from pathlib import Path
assert "GITHUB_TOKEN" not in os.environ, "token leaked to the agent"
Path(os.environ["HARNESS_AUDIT_DIR"], "agent-argv.json").write_text(json.dumps(sys.argv[1:]))
rv = json.loads(Path(".harness/review.json").read_text())
edit = os.environ.get("FAKE_EDIT")
if edit:
    old, new = edit.split("|")
    p = Path("specs") / os.environ["HARNESS_PBI"] / "requirements.md"
    p.write_text(p.read_text().replace(old, new, 1))
action = os.environ.get("FAKE_ACTION", "answered")
extra = {{"to": os.environ.get("FAKE_TO", "plan"), "request": "Draw a user-flow diagram."}} if action == "handoff" or os.environ.get("FAKE_HANDOFF") else {{}}
Path(".harness/replies.json").write_text(json.dumps(
    [{{"id": i["id"], "action": action, "body": "The scope section covers this case.", **extra}}
     for i in rv["items"]]))
print(json.dumps({{"type": "result", "subtype": "success", "num_turns": 2, "total_cost_usd": 0.05}}))
"""


@pytest.fixture
def pr(env, tmp_path, monkeypatch):  # noqa: F811
    """A BA PR on origin, a fake reviewer agent, and review data on the fake adapter."""
    assert runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(env["repo"]), "--offline"]) == 0
    for p in env["audit"].glob("*"):  # only_run() then finds the review run
        shutil.rmtree(p)
    fake = tmp_path / "bin" / "claude-reviewer"
    fake.write_text(FAKE_REVIEWER.format(python=sys.executable))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("HARNESS_CLAUDE", str(fake))
    a = env["adapter"]
    a.calls.clear()
    a.review = {"state": "open", "url": "https://github.com/o/specs/pull/9",
                "threads": [thread(100, "Is captcha really out?")],
                "conversation": [conv(500, "Please name the lock time.")], "reviews": []}

    def pr_review_data(repo, n):
        a.calls.append(("pr_review_data", repo, str(n)))
        return a.review

    def reply_thread(repo, n, cid, body):
        a.calls.append(("reply_thread", cid, body))
        return "u"

    def comment_pr(repo, n, body):
        a.calls.append(("comment_pr", body))
        return "u"

    a.pr_review_data, a.reply_thread, a.comment_pr = pr_review_data, reply_thread, comment_pr
    return env


def review_run(env):  # noqa: F811
    return runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(env["repo"]), "--offline",
                        "--pr-number", "9"])


def test_review_run_answers_every_item(pr):
    before = git(pr["origin"], "rev-parse", f"spec/{PBI}/requirements").strip()
    assert review_run(pr) == 0
    ctx = only_run(pr["audit"])
    assert ctx.stages["finish"]["outcome"] == "replied"
    argv = json.loads((Path(ctx.audit_dir) / "agent-argv.json").read_text())
    assert "review-reply skill" in argv[argv.index("-p") + 1]

    calls = pr["adapter"].calls
    thread_reply = next(c for c in calls if c[0] == "reply_thread")
    assert thread_reply[1] == 100 and "**BA agent** (answered): The scope" in thread_reply[2]
    assert M("t100", ctx.run_id) in thread_reply[2]
    pr_comment = next(c for c in calls if c[0] == "comment_pr")
    assert pr_comment[1].startswith("> ann: Please name the lock time.")
    assert M("c500", ctx.run_id) in pr_comment[1]
    names = [c[0] for c in calls]
    assert "open_pr" not in names and "link" not in names          # PR description unchanged
    assert git(pr["origin"], "rev-parse", f"spec/{PBI}/requirements").strip() == before   # nothing to push

    events = [json.loads(x) for x in (Path(ctx.audit_dir) / "events.jsonl").read_text().splitlines()]
    assert [e["item"] for e in events if e["event"] == "review_reply"] == ["t100", "c500"]


def test_review_run_with_a_change_pushes_before_it_replies(pr, monkeypatch):
    monkeypatch.setenv("FAKE_EDIT", "- Captcha.|- Captcha on the login page.")
    monkeypatch.setenv("FAKE_ACTION", "changed")
    assert review_run(pr) == 0
    head = git(pr["origin"], "rev-parse", f"spec/{PBI}/requirements").strip()
    assert "Captcha on the login page" in git(pr["origin"], "show", f"{head}:specs/{PBI}/requirements.md")
    body = next(c for c in pr["adapter"].calls if c[0] == "reply_thread")[2]
    assert f"(changed, commit {head[:7]})" in body


def test_changed_without_a_change_needs_a_human(pr, monkeypatch):
    monkeypatch.setenv("FAKE_ACTION", "changed")
    assert review_run(pr) == 1
    ctx = only_run(pr["audit"])
    assert ctx.stages["finish"]["outcome"] == "needs_human"
    assert "no change" in ctx.stages["finish"]["reason"]
    assert not [c for c in pr["adapter"].calls if c[0] in ("reply_thread", "comment_pr")]


def test_nothing_to_answer_runs_no_agent(pr):
    pr["adapter"].review = {"state": "open", "threads": [thread(100, "Why?", "Because.\n\n" + M("t100", "r1"))],
                            "conversation": [], "reviews": []}
    assert review_run(pr) == 0
    ctx = only_run(pr["audit"])
    assert ctx.stages["agent"]["skipped"] == "nothing to answer"
    assert ctx.stages["finish"]["outcome"] == "nothing_to_answer"
    assert not (Path(ctx.audit_dir) / "agent-argv.json").exists()
    assert "get_item" not in [c[0] for c in pr["adapter"].calls]   # the PBI status is not touched
    assert not pr["work"].exists() or not any(pr["work"].iterdir())


def test_round_limit_needs_a_human(pr):
    pr["adapter"].review["conversation"] += [
        conv(600 + i, f"ok\n\n{M(f'c{590 + i}', f'run{i}')}", created=f"2026-11-28T08:0{i}:00Z")
        for i in range(5)]
    assert review_run(pr) == 1
    ctx = only_run(pr["audit"])
    assert ctx.stages["agent"]["skipped"] == "round limit"
    limit = next(c for c in pr["adapter"].calls if c[0] == "comment_pr")[1]
    assert "answered PR #9 5 times" in limit and "t100" in limit
    assert ("set_label", "needs-human", True) in pr["adapter"].calls


def test_respond_reads_role_and_pbi_from_the_branch(env, monkeypatch):  # noqa: F811
    seen = {}

    def fake_run(args):
        seen.update(vars(args))
        return 0

    monkeypatch.setattr(runner, "cmd_run", fake_run)
    monkeypatch.setattr(steps, "lookup_pr", lambda repo, n: {"head": {"ref": f"spec/{PBI}/adr"}, "state": "open"})
    assert runner.main(["respond", "--pr", "7", "--repo", str(env["repo"])]) == 0
    assert (seen["role"], seen["pbi"], seen["task"], seen["pr_number"]) == ("adr", PBI, None, "7")
    monkeypatch.setattr(steps, "lookup_pr",
                        lambda repo, n: {"head": {"ref": f"feature/{PBI}-T-02"}, "state": "open"})
    assert runner.main(["respond", "--pr", "4", "--code", "--repo", str(env["repo"])]) == 0
    assert (seen["role"], seen["task"]) == ("implement", "T-02")
    monkeypatch.setattr(steps, "lookup_pr", lambda repo, n: {"head": {"ref": "topic/x"}, "state": "open"})
    assert runner.main(["respond", "--pr", "5", "--repo", str(env["repo"])]) == 2


def test_replies_file_is_an_agent_file():
    from harness.gates import ops
    assert review.REPLIES_FILE in ops.AGENT_FILES


# ---------------------------------------------------------------- runner.agent_runs: local

def test_local_command_per_job():
    cfg: dict = {}
    assert steps.local_command(cfg, steps._job("requirements", 1)) == "harness run --role requirements --pbi 1"
    assert steps.local_command(cfg, steps._job("implement", 1, "T-2")) == "harness run --role implement --pbi 1 --task T-2"
    assert steps.local_command(cfg, steps._job("requirements", 1, pr_number=9)) == "harness respond --pr 9"
    assert steps.local_command(cfg, steps._job("implement", 1, "T-2", 9)) == "harness respond --pr 9 --code"


@pytest.mark.parametrize("mode, expect_jobs", [("ci", True), ("local", False)])
def test_route_starts_no_agent_when_runs_are_local(monkeypatch, tmp_path, capsys, mode, expect_jobs):
    event = tmp_path / "event.json"
    event.write_text("{}")
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "issues")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr(steps, "load_cfg", lambda: {"runner": {"agent_runs": mode}, "roles": {"requirements": {}}})
    monkeypatch.setattr(steps, "route_event", lambda *a, **k: [steps._job("requirements", 7)])
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    inits: list = []
    monkeypatch.setattr(steps.rs, "init_pbi", lambda cfg, repo, pbi, a=None: inits.append(pbi) or {"outcome": "exists"})
    assert steps.main(["route"]) == 0
    assert inits == ["7"]      # G56: a ready PBI gets its progress file. Never run init against the real clone here
    out = capsys.readouterr()
    matrix = json.loads(out.out.strip().removeprefix("matrix="))
    assert bool(matrix) is expect_jobs
    if not expect_jobs:
        assert "harness run --role requirements --pbi 7" in summary.read_text()


def test_agent_runs_option_is_checked(env):  # noqa: F811
    cfg = hc.load_config(env["repo"])
    assert steps.agent_runs(cfg) == "ci"
    cfg["runner"]["agent_runs"] = "local"
    assert not any("runner.agent_runs" in e for e in hc.check_config(cfg))
    cfg["runner"]["agent_runs"] = "cloud"
    assert any("runner.agent_runs" in e for e in hc.check_config(cfg))


def test_answered_reply_names_the_commit_of_a_restamp(pr):
    """G37: the reviewer asked for the new harness version. The agent answers (it may not edit
    front matter); the stamp then commits the new version, so the reply names that commit."""
    overrides = pr["repo"] / "harness-overrides.yaml"
    overrides.write_text("harness_version: 9.9.9\n")
    assert review_run(pr) == 0
    head = git(pr["origin"], "rev-parse", f"spec/{PBI}/requirements").strip()
    assert "harness_version: 9.9.9" in git(pr["origin"], "show", f"{head}:specs/{PBI}/requirements.md")
    body = next(c for c in pr["adapter"].calls if c[0] == "reply_thread")[2]
    assert f"(answered, commit {head[:7]})" in body


def test_summary_next_step_follows_agent_runs(pr, capsys):
    """G36: with runner.agent_runs: local, a review comment starts no CI agent."""
    overrides = pr["repo"] / "harness-overrides.yaml"
    overrides.write_text("runner:\n  agent_runs: local\n")
    assert review_run(pr) == 0
    out = capsys.readouterr().out
    assert "after a new review comment, run: harness respond --pr 9" in out
    assert "starts the agent again (CI)" not in out


# ---------------------------------------------------------------- reviewer decisions (G38)

def test_reviewer_decisions_read_only_lines_of_their_own():
    items = review.open_items({"threads": [thread(100, "Q1: A", "q-01 = b")],
                               "conversation": [conv(500, "**Q3: C**\nQ4: because of the cost", created="2026-11-28T12:00:00Z")],
                               "reviews": []})
    got = review.reviewer_decisions(items)
    assert [(d["qid"], d["option"], d["path"]) for d in got] == [   # one per question and file (G39)
        ("Q1", "B", "specs/123/requirements.md"), ("Q3", "C", None)]
    harness_reply = thread(200, "Why?", "Q1: B\n\n" + M("t200", "r1"), "ok")
    assert review.reviewer_decisions(review.open_items({"threads": [harness_reply]})) == []


def test_review_run_records_the_reviewer_choice(pr):
    """G38: a reviewer writes `Q1: B`. The harness writes it into decisions; nobody sets it twice."""
    pr["adapter"].review["threads"] = [thread(100, "Q1: B", "Done?\n\n" + M("t100", "r0"), "Q1: B")]
    assert review_run(pr) == 0
    ctx = only_run(pr["audit"])
    head = git(pr["origin"], "rev-parse", f"spec/{PBI}/requirements").strip()
    front = fm.parse(git(pr["origin"], "show", f"{head}:specs/{PBI}/requirements.md"))
    assert front["decisions"]["Q1"] == "B (reviewer ann, PR #9)"
    body = next(c for c in pr["adapter"].calls if c[0] == "reply_thread")[2]
    assert f"commit {head[:7]}" in body
    events = [json.loads(x) for x in (Path(ctx.audit_dir) / "events.jsonl").read_text().splitlines()]
    assert [(e["item"], e["result"]) for e in events if e["event"] == "reviewer_decision"] == [("Q1", "B")]


def test_reviewer_choice_of_an_unknown_option_is_ignored(pr):
    pr["adapter"].review["threads"] = [thread(100, "Q1: Z"), thread(300, "Q7: A")]
    assert review_run(pr) == 0
    head = git(pr["origin"], "rev-parse", f"spec/{PBI}/requirements").strip()
    front = fm.parse(git(pr["origin"], "show", f"{head}:specs/{PBI}/requirements.md"))
    assert front["decisions"]["Q1"] == "A (default)" and "Q7" not in front["decisions"]


def test_stamp_keeps_the_place_of_a_reviewer_choice(tmp_path, cfg):
    """G39: the reviewer's choice replaces the default where it stands; it does not move to the end."""
    q2 = ("\n### Q2. Who can unlock?\nWhy it matters: support load.\n\n| Option | Result | Cost |\n|---|---|---|\n"
          "| A. Support | Safe | Calls |\n| B. The user by email | Fast | Risk |\n\nDefault used: A\n")
    p = tmp_path / "specs" / PBI / "requirements.md"
    p.parent.mkdir(parents=True)
    body = (FIXTURES / "requirements.md").read_text() + q2
    p.write_text(fm.dump({"decisions": {"Q-01": "A (default)", "Q2": "A (default)"}}, body))
    chosen = [{"qid": "Q1", "option": "B", "author": "ann", "path": f"specs/{PBI}/requirements.md"},
              {"qid": "Q2", "option": "C", "author": "ann", "path": None}]   # C is not an option: ignored
    ops.stamp(cfg, "requirements", PBI, tmp_path, tmp_path, "HEAD", chosen=chosen, pr=9)
    decisions = fm.parse(p.read_text())["decisions"]
    assert list(decisions.items()) == [("Q1", "B (reviewer ann, PR #9)"), ("Q2", "A (default)")]


def test_reply_quotes_the_reviewers_own_words():
    """G43: the reviewer quoted the agent's earlier reply, then asked a new question (ai-sdlc-spec#14)."""
    item = {"id": "c1", "kind": "comment", "conversation": [{"author": "ann", "body":
            "> > ann: Which cache?\n>\n> **BA agent** (changed): The SA chooses it.\n\nWho decides the cache?"}]}
    body = review.reply_body("BA", {"action": "answered", "body": "The SA."}, item, "run1")
    assert body.startswith("> ann: Who decides the cache?\n")
    only_quote = {**item, "conversation": [{"author": "ann", "body": "> earlier text"}]}
    assert review.reply_body("BA", {"action": "answered", "body": "x"}, only_quote, "r").startswith("> ann: > earlier text")


def test_stamp_writes_the_reviewer_choice_into_the_question_text(tmp_path, cfg):
    """G45: decisions said `Q1: B (reviewer …)`, but Q1 in plan.md still said `Default used: A` and
    `Reviewer action: choose A or B` (ai-sdlc-spec#21)."""
    from harness import markdown as md
    q2 = ("\n### Q2. Who can unlock?\nWhy it matters: support load.\n\n| Option | Result | Cost |\n|---|---|---|\n"
          "| A. Support | Safe | Calls |\n| B. The user by email | Fast | Risk |\n\nDefault used: A\n"
          "Reviewer action: choose A or B\n")
    p = tmp_path / "specs" / PBI / "requirements.md"
    p.parent.mkdir(parents=True)
    p.write_text(fm.dump({}, (FIXTURES / "requirements.md").read_text() + q2))
    ops.stamp(cfg, "requirements", PBI, tmp_path, tmp_path, "HEAD", pr=9,
              chosen=[{"qid": "Q2", "option": "B", "author": "ann", "path": None}])
    _, body = fm.split(p.read_text())
    q = {x.qid: x for x in md.questions(body)}
    # The default stays A: B is the reviewer's choice over it, not a new default
    assert q["Q2"].default == "A" and q["Q1"].default == "A"
    assert "Default used: A\nReviewer action: B (reviewer ann, PR #9)\n" in body
    assert fm.parse(p.read_text())["decisions"]["Q2"] == "B (reviewer ann, PR #9)"


def test_stamp_shows_a_choice_of_an_earlier_run(tmp_path, cfg):
    """G46: Q1: B was answered in an earlier run, so a later run had no `chosen` for it, and Q1 kept
    `Reviewer action: choose A or B` (ai-sdlc-spec#21, commit 33cb485)."""
    q2 = ("\n### Q2. Who can unlock?\nWhy it matters: support load.\n\n| Option | Result | Cost |\n|---|---|---|\n"
          "| A. Support | Safe | Calls |\n| B. The user by email | Fast | Risk |\n\nDefault used: A\n"
          "Reviewer action: choose A or B\n")
    p = tmp_path / "specs" / PBI / "requirements.md"
    p.parent.mkdir(parents=True)
    p.write_text(fm.dump({"decisions": {"Q2": "B (reviewer ann, PR #9)"}},
                         (FIXTURES / "requirements.md").read_text() + q2))
    ops.stamp(cfg, "requirements", PBI, tmp_path, tmp_path, "HEAD", pr=9, chosen=[])
    _, body = fm.split(p.read_text())
    assert "Default used: A\nReviewer action: B (reviewer ann, PR #9)\n" in body


def test_route_does_not_open_a_progress_pr_outside_actions(monkeypatch, tmp_path):
    """A person's clone or a test run must never get a branch or a push from `route`."""
    event = tmp_path / "event.json"
    event.write_text("{}")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "issues")
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(steps, "load_cfg", lambda: {"runner": {"agent_runs": "ci"}, "roles": {"requirements": {}}})
    monkeypatch.setattr(steps, "route_event", lambda *a, **k: [steps._job("requirements", 7)])

    def boom(*a, **k):
        raise AssertionError("init_pbi must not run outside GitHub Actions")
    monkeypatch.setattr(steps.rs, "init_pbi", boom)
    assert steps.main(["route"]) == 0
