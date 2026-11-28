"""The runner: gate → prepare → agent → finish, with a fake `claude` and a fake PBI adapter."""
from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from harness import runner
from harness import runner_stages as rs
from harness.audit import log as alog

from .conftest import FIXTURES, PBI, git

FAKE_CLAUDE = """#!{python}
import json, os, shutil, sys
from pathlib import Path
fixtures = Path(os.environ["FAKE_FIXTURES"])
assert "GITHUB_TOKEN" not in os.environ and "GH_TOKEN" not in os.environ, "token leaked to the agent"
assert os.environ["HARNESS_ROLE"] == "po" and os.environ["HARNESS_HOME"]
Path(os.environ["HARNESS_AUDIT_DIR"], "agent-argv.json").write_text(json.dumps(sys.argv[1:]))
if os.environ.get("FAKE_WRITE", "1") == "1":
    out = Path("specs") / os.environ["HARNESS_PBI"]
    out.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(fixtures / "product.md", out / "product.md")
    Path(".harness").mkdir(exist_ok=True)
    shutil.copyfile(fixtures / "pr-description.md", ".harness/pr-description.md")
print(json.dumps({{"type": "assistant", "message": {{"content": [
    {{"type": "tool_use", "name": "Write", "input": {{"file_path": "specs/123/product.md"}}}}]}}}}))
print(json.dumps({{"type": "result", "subtype": "success", "num_turns": 3, "total_cost_usd": 0.12,
                  "usage": {{"input_tokens": 100, "output_tokens": 50}}}}))
"""


class FakeAdapter:
    def __init__(self):
        self.calls: list[tuple] = []

    def get_item(self, item_id):
        self.calls.append(("get_item", str(item_id)))
        return {"id": str(item_id), "title": "Lock an account", "body": "...", "labels": ["ready"], "url": "u"}

    def set_label(self, item_id, label, on=True):
        self.calls.append(("set_label", label, on))

    def comment(self, item_id, body):
        self.calls.append(("comment", body))

    def set_status(self, item_id, state, step=None):
        self.calls.append(("set_status", state, step))

    def open_pr(self, repo, head, base, title, body):
        self.calls.append(("open_pr", repo, head, base, title))
        return f"https://github.com/{repo}/pull/9"

    def link(self, item_id, url, kind="pr"):
        self.calls.append(("link", url))

    def names(self) -> list[str]:
        return [c[0] for c in self.calls]


@pytest.fixture
def env(specs_repo, tmp_path, monkeypatch):
    """Specs repo with a bare origin, fake claude, fake adapter, audit folder in tmp."""
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    git(specs_repo, "remote", "add", "origin", str(origin))
    git(specs_repo, "push", "-q", "origin", "main")
    git(specs_repo, "fetch", "-q", "origin")

    fake = tmp_path / "bin" / "claude"
    fake.parent.mkdir()
    fake.write_text(FAKE_CLAUDE.format(python=sys.executable))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)

    adapter = FakeAdapter()
    monkeypatch.setattr(rs, "adapter", lambda cfg: adapter)
    monkeypatch.setenv("HARNESS_CLAUDE", str(fake))
    monkeypatch.setenv("FAKE_FIXTURES", str(FIXTURES))
    monkeypatch.setenv("GITHUB_TOKEN", "ghs_should_not_reach_the_agent")
    for name in ("GITHUB_ACTIONS", "HARNESS_AUDIT_DIR", "HARNESS_RUN_ID", "RUN_ID", "HARNESS_CODE_DIR",
                 "HARNESS_SPECS_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(runner, "local_root", lambda cfg: tmp_path / "audit")
    monkeypatch.setattr(rs, "_auth_args", lambda: [])  # file remote: no token header
    return {"repo": specs_repo, "origin": origin, "adapter": adapter, "audit": tmp_path / "audit"}


def only_run(audit: Path) -> runner.RunContext:
    dirs = [p.parent for p in audit.glob(f"*/{runner.CONTEXT}")]
    assert len(dirs) == 1, dirs
    return runner.RunContext.load(dirs[0])


def test_run_po_end_to_end(env):
    code = runner.main(["run", "--role", "po", "--pbi", PBI, "--repo", str(env["repo"]), "--offline"])
    assert code == 0
    ctx = only_run(env["audit"])
    assert ctx.stages["gate"]["ready"] is True
    assert ctx.stages["prepare"]["branch"] == f"spec/{PBI}/po"
    assert ctx.stages["agent"]["exit_code"] == 0
    assert ctx.stages["finish"]["outcome"] == "pr_opened"

    # The harness committed and pushed the output, and opened the PR.
    assert git(env["origin"], "ls-tree", "--name-only", "-r", f"spec/{PBI}/po").split() == \
        ["README.md", f"specs/{PBI}/product.md"]
    names = env["adapter"].names()
    assert names.index("get_item") < names.index("open_pr")
    assert ("set_status", "in_review", "PO") in env["adapter"].calls

    # Headless agent call, same flags as CI, prompt from the stage.
    argv = json.loads((Path(ctx.audit_dir) / "agent-argv.json").read_text())
    assert argv[argv.index("--agent") + 1] == "sdlc-harness:po"
    assert "-p" in argv and "bypassPermissions" in argv and "stream-json" in argv
    assert argv[argv.index("-p") + 1].startswith(f"Run your harness step for PBI #{PBI}.")

    # One audit folder, valid chain, cost recorded.
    ok, n, msg, _ = alog.verify(Path(ctx.audit_dir))
    assert ok, msg
    events = [json.loads(x)["event"] for x in (Path(ctx.audit_dir) / alog.EVENTS).read_text().splitlines()]
    assert events[0] == "entry_passed" and "run_cost" in events and events[-1] == "pr_opened"


def test_gate_not_ready_waits_and_stops(env, monkeypatch):
    from harness.gates import github_client
    monkeypatch.setattr(github_client.GitHub, "from_env", classmethod(lambda cls: None))
    code = runner.main(["run", "--role", "ba", "--pbi", PBI, "--repo", str(env["repo"])])
    assert code == 1
    ctx = only_run(env["audit"])
    assert ctx.stages["gate"]["ready"] is False and "prepare" not in ctx.stages
    assert ("set_label", "harness:waiting", True) in env["adapter"].calls
    assert ("set_status", "waiting", "BA") in env["adapter"].calls


def test_stages_one_by_one_without_run_id(env):
    repo = ["--repo", str(env["repo"])]
    who = ["--role", "po", "--pbi", PBI]
    assert runner.main(["gate", *who, *repo, "--offline"]) == 0
    assert runner.main(["prepare", *who, *repo]) == 0
    assert runner.main(["agent", *who, *repo]) == 0
    assert runner.main(["finish", *who, *repo, "--no-pr"]) == 0
    ctx = only_run(env["audit"])
    assert ctx.stages["finish"]["outcome"] == "committed"
    assert "open_pr" not in env["adapter"].names()
    assert git(env["repo"], "log", "-1", "--format=%s", f"spec/{PBI}/po").strip() == \
        f"docs(specs): PO output for PBI #{PBI}"
    # A finished run is not picked up again.
    assert runner.main(["agent", *who, *repo]) == 2


def test_stage_order_is_enforced(env):
    who = ["--role", "po", "--pbi", PBI, "--repo", str(env["repo"])]
    assert runner.main(["gate", *who, "--offline"]) == 0
    assert runner.main(["finish", *who]) == 2   # prepare has not run


def test_needs_human_from_stop_hook_opens_no_pr(env, monkeypatch):
    real = runner.stage_agent

    def agent_then_fail(ctx, interactive=False):
        code = real(ctx, interactive)
        (Path(ctx.audit_dir) / "state.json").write_text(json.dumps({"tries": 3, "outcome": "needs_human"}))
        return code

    monkeypatch.setattr(runner, "stage_agent", agent_then_fail)
    code = runner.main(["run", "--role", "po", "--pbi", PBI, "--repo", str(env["repo"]), "--offline"])
    assert code == 1
    assert "open_pr" not in env["adapter"].names()
    assert ("set_label", "needs-human", True) in env["adapter"].calls
    assert only_run(env["audit"]).stages["finish"]["outcome"] == "needs_human"


def test_no_output_needs_human(env, monkeypatch):
    monkeypatch.setenv("FAKE_WRITE", "0")
    code = runner.main(["run", "--role", "po", "--pbi", PBI, "--repo", str(env["repo"]), "--offline"])
    assert code == 1
    assert only_run(env["audit"]).stages["finish"]["outcome"] == "needs_human"


def test_prepare_refuses_a_dirty_work_tree(env):
    (env["repo"] / "README.md").write_text("local edit\n")
    code = runner.main(["run", "--role", "po", "--pbi", PBI, "--repo", str(env["repo"]), "--offline"])
    assert code == 2
    assert "prepare" not in only_run(env["audit"]).stages


def test_per_task_role_needs_task(env):
    assert runner.main(["gate", "--role", "dev", "--pbi", PBI, "--repo", str(env["repo"])]) == 2


def test_agent_env_drops_tokens(env, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "gho_x")
    ctx = runner.RunContext(role="po", pbi=PBI, task=None, pr_number=None, specs_dir=str(env["repo"]),
                            code_dir=None, run_id="r1", audit_dir="/tmp/a", model="m")
    e = runner.agent_env(ctx, ctx.cfg())
    assert "GITHUB_TOKEN" not in e and "GH_TOKEN" not in e
    assert e["HARNESS_ROLE"] == "po" and e["HARNESS_AUDIT_DIR"] == "/tmp/a" and e["HARNESS_HOME"]
    assert os.environ["GITHUB_TOKEN"]  # the runner's own env keeps it for prepare/finish


def test_live_line():
    assert runner.live_line({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Write", "input": {"file_path": "specs/1/product.md"}}]}}) == \
        "  → Write specs/1/product.md"
    blocked = runner.live_line({"type": "user", "message": {"content": [
        {"type": "tool_result", "is_error": True, "content": "harness: write outside outputs"}]}})
    assert blocked == "  ✗ harness: write outside outputs"
    assert "agent finished: success, 3 turns, $0.12" in runner.live_line(
        {"type": "result", "subtype": "success", "num_turns": 3, "total_cost_usd": 0.12})
    assert runner.live_line({"type": "system", "subtype": "init"}) is None


def test_status_and_next(env, merge_role, capsys):
    args = ["--pbi", PBI, "--repo", str(env["repo"]), "--offline"]
    assert runner.main(["next", *args]) == 0
    assert capsys.readouterr().out.strip() == f"harness run --role po --pbi {PBI}"

    merge_role(env["repo"], "po")
    git(env["repo"], "push", "-q", "origin", "main")
    git(env["repo"], "fetch", "-q", "origin")
    assert runner.main(["status", *args]) == 0
    out = capsys.readouterr().out
    assert f"specs/{PBI}/product.md" in out and "done" in out
    assert f"harness run --role ba --pbi {PBI}" in out


def test_ci_jobs_share_the_context(env, tmp_path, monkeypatch, capsys):
    """CI: the gate job and the run job are separate machines that share the audit folder."""
    audit = tmp_path / "runner-temp" / "audit" / "123-1-po"
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("RUN_ID", "123-1-po")
    monkeypatch.setenv("HARNESS_AUDIT_DIR", str(audit))
    monkeypatch.setenv("HARNESS_SPECS_DIR", str(env["repo"]))
    out_file = tmp_path / "gh-output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out_file))

    assert runner.main(["gate", "--role", "po", "--pbi", PBI, "--pr-number", "", "--offline", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)          # stdout is only the JSON report
    assert report["ready"] is True
    assert "ready=true" in out_file.read_text()

    # The run job: same audit folder, its own checkout paths win.
    assert runner.main(["prepare", "--role", "po", "--pbi", PBI]) == 0
    assert runner.main(["agent", "--role", "po", "--pbi", PBI]) == 0
    assert runner.main(["finish", "--role", "po", "--pbi", PBI]) == 0
    ctx = runner.RunContext.load(audit)
    assert ctx.run_id == "123-1-po" and ctx.pr_number is None
    assert ctx.stages["finish"]["outcome"] == "pr_opened"
    assert "outcome=pr_opened" in out_file.read_text()
