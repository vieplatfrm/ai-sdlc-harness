"""Handoffs: requests that one role passes to a later role (G41)."""
import json
from pathlib import Path

from harness import handoffs, review, runner
from harness.gates import ops
from tests.conftest import PBI, git
from tests.test_review import pr, review_run  # noqa: F401  (pytest fixture)
from tests.test_runner import env, only_run  # noqa: F401  (pytest fixture)


def test_add_read_answer_round_trip(tmp_path):
    h1 = handoffs.add(tmp_path, PBI, "product", "requirements", "Draw a user flow | list to details", "PR #8 r1 (ann)")
    h2 = handoffs.add(tmp_path, PBI, "product", "solution", "Name the cache", "PR #8 t2 (ann)")
    assert (h1, h2) == ("H-01", "H-02")
    rows = handoffs.read(tmp_path, PBI)
    assert rows[0]["request"] == "Draw a user flow | list to details" and rows[0]["status"] == "open"
    assert [r["id"] for r in handoffs.open_for(tmp_path, PBI, "requirements")] == ["H-01"]
    closed = handoffs.apply_answers(tmp_path, PBI, "requirements", [{"id": "H-01", "action": "done", "body": "Drawn."},
                                                           {"id": "H-02", "action": "done", "body": "Not mine."}],
                                    where="BA")
    assert closed == ["H-01"]   # H-02 is for the SA
    rows = {r["id"]: r for r in handoffs.read(tmp_path, PBI)}
    assert rows["H-01"]["status"] == "done" and rows["H-01"]["answer"] == "Drawn. (BA)"
    assert rows["H-02"]["status"] == "open"
    assert handoffs.add(tmp_path, PBI, "requirements", "solution", "x", "y") == "H-03"


def test_later_roles_are_spec_roles_after_the_role(cfg):
    assert handoffs.later_roles(cfg, "product")[0] == "requirements"
    assert "product" not in handoffs.later_roles(cfg, "requirements")
    assert "implement" not in handoffs.later_roles(cfg, "product")   # dev writes the code repo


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
          {"id": "H-02", "action": "declined", "body": "The SA owns this. See solution.md."}]
    assert handoffs.check_answers(cfg, rows, ok) == []


def test_handoff_reply_needs_a_later_role_and_a_request(cfg):
    rv = {"items": [{"id": "r1", "kind": "review", "conversation": [{"author": "ann", "body": "Add a diagram"}]}]}
    base = {"id": "r1", "action": "handoff", "body": "The BA owns the diagram."}
    assert review.check_replies(cfg, rv, [{**base, "to": "requirements", "request": "Draw it."}], False, role="product") == []
    bad_to = review.check_replies(cfg, rv, [{**base, "to": "product", "request": "Draw it."}], False, role="requirements")
    assert bad_to and "later spec roles" in bad_to[0]
    assert review.check_replies(cfg, rv, [{**base, "to": "implement", "request": "Draw it."}], False, role="product")
    no_req = review.check_replies(cfg, rv, [{**base, "to": "requirements"}], False, role="product")
    assert no_req and "'request'" in no_req[0]


def test_review_run_records_a_handoff(pr, monkeypatch):  # noqa: F811
    monkeypatch.setenv("FAKE_ACTION", "handoff")
    pr["adapter"].review["threads"] = []
    assert review_run(pr) == 0
    ctx = only_run(pr["audit"])
    head = git(pr["origin"], "rev-parse", f"spec/{PBI}/product").strip()
    text = git(pr["origin"], "show", f"{head}:{handoffs.path(PBI)}")
    assert "| H-01 | product | requirements | Draw a user-flow diagram. | PR #9 c500 (ann) | open |" in text
    body = next(c for c in pr["adapter"].calls if c[0] == "comment_pr")[1]
    assert f"(handoff to BA, H-01, commit {head[:7]})" in body
    git(pr["repo"], "fetch", "-q", "origin")
    assert ops.scope(ctx.cfg(), "product", PBI, pr["repo"], "origin/main", f"origin/spec/{PBI}/product") == []


def _open_handoff_on_main(env, to="product"):  # noqa: F811
    handoffs.add(env["repo"], PBI, "product", to, "Name the lock time in the summary.", "PR #8 r1 (ann)")
    git(env["repo"], "add", ".")
    git(env["repo"], "commit", "-qm", "docs(specs): handoff")
    git(env["repo"], "push", "-q", "origin", "main")


def test_a_role_must_answer_its_open_handoffs(env):  # noqa: F811
    _open_handoff_on_main(env)
    assert runner.main(["run", "--role", "product", "--pbi", PBI, "--repo", str(env["repo"]), "--offline"]) == 1
    ctx = only_run(env["audit"])
    argv = json.loads((Path(ctx.audit_dir) / "agent-argv.json").read_text())
    assert "H-01" in argv[argv.index("-p") + 1] and "handoff skill" in argv[argv.index("-p") + 1]
    assert ctx.stages["finish"]["outcome"] == "needs_human"
    assert "H-01" in ctx.stages["finish"]["reason"]


def test_answered_handoffs_are_closed_in_the_file(env, monkeypatch):  # noqa: F811
    _open_handoff_on_main(env)
    monkeypatch.setenv("FAKE_ANSWERS", json.dumps([{"id": "H-01", "action": "done",
                                                    "body": "The summary names the lock time now."}]))
    assert runner.main(["run", "--role", "product", "--pbi", PBI, "--repo", str(env["repo"]), "--offline"]) == 0
    text = git(env["origin"], "show", f"spec/{PBI}/product:{handoffs.path(PBI)}")
    assert "| H-01 | product | product | Name the lock time in the summary. | PR #8 r1 (ann) | done | " \
           "The summary names the lock time now. (PO) |" in text
    ctx = only_run(env["audit"])
    events = [json.loads(x) for x in (Path(ctx.audit_dir) / "events.jsonl").read_text().splitlines()]
    assert [e["item"] for e in events if e["event"] == "handoff_answered"] == ["H-01"]


def test_a_reply_that_names_a_later_role_must_hand_off(cfg):
    """G42: the BA replied "The SA chooses it in the architecture spec" with no handoff (ai-sdlc-spec#14)."""
    rv = {"items": [{"id": "c1", "kind": "comment", "conversation": [{"author": "ann", "body": "Which cache?"}]}]}
    words = {"id": "c1", "action": "changed",
             "body": "I added REQ-17. The cache product is a design choice. The SA chooses it in the architecture spec."}
    got = review.check_replies(cfg, rv, [words], True, role="requirements")
    assert got and "the SA chooses or decides" in got[0] and "'to': 'solution'" in got[0]
    passed_on = {**words, "to": "solution", "request": "Choose the cache for the product list and say why."}
    assert review.check_replies(cfg, rv, [passed_on], True, role="requirements") == []
    tested = {**words, "body": "I added REQ-17. QE tests it."}
    assert review.check_replies(cfg, rv, [tested], True, role="requirements") == []
    assert review.defers_to("The SA will decide the index.", ["solution", "test-spec"], cfg) == "solution"
    assert review.defers_to("The PO chose B.", ["solution"], cfg) is None


def test_a_changed_reply_can_also_hand_off(pr, monkeypatch):  # noqa: F811
    """G42: one reply does its own part (changed) and passes the rest on (to/request)."""
    monkeypatch.setenv("FAKE_ACTION", "changed")
    monkeypatch.setenv("FAKE_EDIT", "- Captcha.|- Captcha on the login page.")
    monkeypatch.setenv("FAKE_HANDOFF", "1")
    pr["adapter"].review["threads"] = []
    assert review_run(pr) == 0
    head = git(pr["origin"], "rev-parse", f"spec/{PBI}/product").strip()
    text = git(pr["origin"], "show", f"{head}:{handoffs.path(PBI)}")
    assert "| H-01 | product | requirements | Draw a user-flow diagram. |" in text
    body = next(c for c in pr["adapter"].calls if c[0] == "comment_pr")[1]
    assert f"(changed to BA, H-01, commit {head[:7]})" in body
