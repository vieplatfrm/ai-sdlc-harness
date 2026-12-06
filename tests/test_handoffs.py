"""Handoffs: requests that one role passes to a later role (G41)."""
import json
from pathlib import Path

from harness import handoffs, review, runner
from harness.gates import ops
from tests.conftest import PBI, git
from tests.test_review import pr, review_run  # noqa: F401  (pytest fixture)
from tests.test_runner import env, only_run  # noqa: F401  (pytest fixture)


def test_add_read_answer_round_trip(tmp_path):
    h1 = handoffs.add(tmp_path, PBI, "requirements", "plan", "Draw a user flow | list to details", "PR #8 r1 (ann)")
    h2 = handoffs.add(tmp_path, PBI, "requirements", "adr", "Name the cache", "PR #8 t2 (ann)")
    assert (h1, h2) == ("H-01", "H-02")
    rows = handoffs.read(tmp_path, PBI)
    assert rows[0]["request"] == "Draw a user flow | list to details" and rows[0]["status"] == "open"
    assert [r["id"] for r in handoffs.open_for(tmp_path, PBI, "plan")] == ["H-01"]
    closed = handoffs.apply_answers(tmp_path, PBI, "plan", [{"id": "H-01", "action": "done", "body": "Drawn."},
                                                           {"id": "H-02", "action": "done", "body": "Not mine."}],
                                    where="BA")
    assert closed == ["H-01"]   # H-02 is for the SA
    rows = {r["id"]: r for r in handoffs.read(tmp_path, PBI)}
    assert rows["H-01"]["status"] == "done" and rows["H-01"]["answer"] == "Drawn. (BA)"
    assert rows["H-02"]["status"] == "open"
    assert handoffs.add(tmp_path, PBI, "plan", "adr", "x", "y") == "H-03"


def test_later_roles_are_spec_roles_after_the_role(cfg):
    assert handoffs.later_roles(cfg, "requirements")[0] == "plan"
    assert "requirements" not in handoffs.later_roles(cfg, "plan")
    assert "implement" not in handoffs.later_roles(cfg, "requirements")   # dev writes the code repo


def test_check_answers(cfg):
    rows = [{"id": "H-01"}, {"id": "H-02"}]
    assert "is missing" in handoffs.check_answers(cfg, rows, None)[0]
    assert handoffs.check_answers(cfg, [], None) == []
    got = handoffs.check_answers(cfg, rows, [{"id": "H-01", "action": "maybe", "body": "I drew it."},
                                             {"id": "H-09", "action": "done", "body": "x"}])
    assert any("action must be one of" in g for g in got)
    assert any("unknown handoff id 'H-09'" in g for g in got)
    assert "handoff H-02: no answer" in got
    ok = [{"id": "H-01", "action": "done", "body": "I drew it."},
          {"id": "H-02", "action": "declined", "body": "The SA owns this. See adr.md."}]
    assert handoffs.check_answers(cfg, rows, ok) == []


def test_handoff_reply_needs_a_later_role_and_a_request(cfg):
    rv = {"items": [{"id": "r1", "kind": "review", "conversation": [{"author": "ann", "body": "Add a diagram"}]}]}
    base = {"id": "r1", "action": "handoff", "body": "The BA owns the diagram."}
    assert review.check_replies(cfg, rv, [{**base, "to": "plan", "request": "Draw it."}], False, role="requirements") == []
    bad_to = review.check_replies(cfg, rv, [{**base, "to": "requirements", "request": "Draw it."}], False, role="plan")
    assert bad_to and "later spec roles" in bad_to[0]
    assert review.check_replies(cfg, rv, [{**base, "to": "implement", "request": "Draw it."}], False, role="requirements")
    no_req = review.check_replies(cfg, rv, [{**base, "to": "plan"}], False, role="requirements")
    assert no_req and "'request'" in no_req[0]


def test_review_run_records_a_handoff(pr, monkeypatch):  # noqa: F811
    monkeypatch.setenv("FAKE_ACTION", "handoff")
    pr["adapter"].review["threads"] = []
    assert review_run(pr) == 0
    ctx = only_run(pr["audit"])
    head = git(pr["origin"], "rev-parse", f"spec/{PBI}/requirements").strip()
    text = git(pr["origin"], "show", f"{head}:{handoffs.path(PBI)}")
    assert "| H-01 | requirements | plan | Draw a user-flow diagram. | PR #9 c500 (ann) | open |" in text
    body = next(c for c in pr["adapter"].calls if c[0] == "comment_pr")[1]
    assert f"(handoff to TL, H-01, commit {head[:7]})" in body
    git(pr["repo"], "fetch", "-q", "origin")
    assert ops.scope(ctx.cfg(), "requirements", PBI, pr["repo"], "origin/main", f"origin/spec/{PBI}/requirements") == []


def _open_handoff_on_main(env, to="requirements"):  # noqa: F811
    handoffs.add(env["repo"], PBI, "requirements", to, "Name the lock time in the summary.", "PR #8 r1 (ann)")
    git(env["repo"], "add", ".")
    git(env["repo"], "commit", "-qm", "docs(specs): handoff")
    git(env["repo"], "push", "-q", "origin", "main")


def test_a_role_must_answer_its_open_handoffs(env):  # noqa: F811
    _open_handoff_on_main(env)
    assert runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(env["repo"]), "--offline"]) == 1
    ctx = only_run(env["audit"])
    argv = json.loads((Path(ctx.audit_dir) / "agent-argv.json").read_text())
    assert "H-01" in argv[argv.index("-p") + 1] and "handoff skill" in argv[argv.index("-p") + 1]
    assert ctx.stages["finish"]["outcome"] == "needs_human"
    assert "H-01" in ctx.stages["finish"]["reason"]


def test_answered_handoffs_are_closed_in_the_file(env, monkeypatch):  # noqa: F811
    _open_handoff_on_main(env)
    monkeypatch.setenv("FAKE_ANSWERS", json.dumps([{"id": "H-01", "action": "done",
                                                    "body": "The summary names the lock time now."}]))
    assert runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(env["repo"]), "--offline"]) == 0
    text = git(env["origin"], "show", f"spec/{PBI}/requirements:{handoffs.path(PBI)}")
    assert "| H-01 | requirements | requirements | Name the lock time in the summary. | PR #8 r1 (ann) | done | " \
           "The summary names the lock time now. (BA) |" in text
    ctx = only_run(env["audit"])
    events = [json.loads(x) for x in (Path(ctx.audit_dir) / "events.jsonl").read_text().splitlines()]
    assert [e["item"] for e in events if e["event"] == "handoff_answered"] == ["H-01"]


def test_a_reply_that_names_a_later_role_must_hand_off(cfg):
    """G42: the BA replied "The SA chooses it in the architecture spec" with no handoff (ai-sdlc-spec#14)."""
    rv = {"items": [{"id": "c1", "kind": "comment", "conversation": [{"author": "ann", "body": "Which cache?"}]}]}
    words = {"id": "c1", "action": "changed",
             "body": "I added REQ-17. The cache choice is a design choice. The SA chooses it in the architecture spec."}
    got = review.check_replies(cfg, rv, [words], True, role="plan")
    assert got and "the SA chooses or decides" in got[0] and "'to': 'adr'" in got[0]
    passed_on = {**words, "to": "adr", "request": "Choose the cache for the item list and say why."}
    assert review.check_replies(cfg, rv, [passed_on], True, role="plan") == []
    tested = {**words, "body": "I added REQ-17. QE tests it."}
    assert review.check_replies(cfg, rv, [tested], True, role="plan") == []
    assert review.defers_to("The SA will decide the index.", ["adr", "test-spec"], cfg) == "adr"
    assert review.defers_to("The PO chose B.", ["adr"], cfg) is None


def test_a_changed_reply_can_also_hand_off(pr, monkeypatch):  # noqa: F811
    """G42: one reply does its own part (changed) and passes the rest on (to/request)."""
    monkeypatch.setenv("FAKE_ACTION", "changed")
    monkeypatch.setenv("FAKE_EDIT", "- Captcha.|- Captcha on the login page.")
    monkeypatch.setenv("FAKE_HANDOFF", "1")
    pr["adapter"].review["threads"] = []
    assert review_run(pr) == 0
    head = git(pr["origin"], "rev-parse", f"spec/{PBI}/requirements").strip()
    text = git(pr["origin"], "show", f"{head}:{handoffs.path(PBI)}")
    assert "| H-01 | requirements | plan | Draw a user-flow diagram. |" in text
    body = next(c for c in pr["adapter"].calls if c[0] == "comment_pr")[1]
    assert f"(changed to TL, H-01, commit {head[:7]})" in body


# ---------------------------------------------------------------- G69: a normal run asks a later step

def test_new_handoffs_are_checked(cfg):
    assert handoffs.check_new(cfg, "plan", None) == []                                   # the file is optional
    assert handoffs.check_new(cfg, "plan", [{"to": "adr", "request": "Choose the cart storage."}]) == []
    assert any("later step" in p for p in handoffs.check_new(cfg, "plan", [{"to": "requirements", "request": "x"}]))
    assert any("later step" in p for p in handoffs.check_new(cfg, "plan", [{"to": "implement", "request": "x"}]))
    assert any("one line" in p for p in handoffs.check_new(cfg, "plan", [{"to": "adr", "request": "a\nb"}]))
    assert any("one line" in p for p in handoffs.check_new(cfg, "plan", [{"to": "adr", "request": "x" * 201}]))
    assert any("JSON list" in p for p in handoffs.check_new(cfg, "plan", {"to": "adr"}))


def test_read_new_tells_bad_json_from_no_file(tmp_path):
    assert handoffs.read_new(tmp_path) is None
    (tmp_path / ".harness").mkdir()
    (tmp_path / handoffs.NEW_FILE).write_text("[{")
    assert "not valid JSON" in handoffs.read_new(tmp_path)


def test_an_open_request_is_not_added_twice(tmp_path):
    first = handoffs.add(tmp_path, PBI, "plan", "adr", "Choose the cart storage.", "plan run")
    again = handoffs.add(tmp_path, PBI, "plan", "adr", "Choose the cart storage.", "plan run")
    other = handoffs.add(tmp_path, PBI, "plan", "adr", "Choose the queue.", "plan run")
    assert first == again == "H-01" and other == "H-02"
