"""The runner: gate → prepare → agent → finish, with a fake `claude` and a fake PBI adapter."""
from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from pathlib import Path

import pytest

import harness.adapters

from harness import config as hc
from harness import runner
from harness import runner_stages as rs
from harness.audit import log as alog

from .conftest import FIXTURES, PBI, git, merge_architecture

FAKE_CLAUDE = """#!{python}
import json, os, shutil, sys
from pathlib import Path
fixtures = Path(os.environ["FAKE_FIXTURES"])
assert "GITHUB_TOKEN" not in os.environ and "GH_TOKEN" not in os.environ, "token leaked to the agent"
assert os.environ["HARNESS_ROLE"] == "requirements" and os.environ["HARNESS_HOME"]
Path(os.environ["HARNESS_AUDIT_DIR"], "agent-argv.json").write_text(json.dumps(sys.argv[1:]))
if os.environ.get("FAKE_WRITE", "1") == "1":
    out = Path("specs") / os.environ["HARNESS_PBI"]
    out.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(fixtures / "requirements.md", out / "requirements.md")
    Path(".harness").mkdir(exist_ok=True)
    if os.environ.get("FAKE_PRDESC", "1") == "1":
        shutil.copyfile(fixtures / "pr-description.md", ".harness/pr-description.md")
    if os.environ.get("FAKE_NEW_HANDOFFS"):
        Path(".harness/handoffs.json").write_text(os.environ["FAKE_NEW_HANDOFFS"])
    if os.environ.get("FAKE_ANSWERS"):
        Path(".harness/handoff-answers.json").write_text(os.environ["FAKE_ANSWERS"])
print(json.dumps({{"type": "assistant", "message": {{"content": [
    {{"type": "tool_use", "name": "Write", "input": {{"file_path": "specs/123/requirements.md"}}}}]}}}}))
print(json.dumps({{"type": "result", "subtype": "success", "num_turns": 3, "total_cost_usd": 0.12,
                  "usage": {{"input_tokens": 100, "output_tokens": 50}}}}))
"""


FAKE_CODEX = """#!{python}
import json, os, shutil, sys
from pathlib import Path
fixtures = Path(os.environ["FAKE_FIXTURES"])
assert "GITHUB_TOKEN" not in os.environ and "GH_TOKEN" not in os.environ, "token leaked to the agent"
assert os.environ["HARNESS_ROLE"] == "requirements" and os.environ["HARNESS_PROVIDER"] == "codex"
Path(os.environ["HARNESS_AUDIT_DIR"], "agent-argv.json").write_text(json.dumps(sys.argv[1:]))
out = Path("specs") / os.environ["HARNESS_PBI"]
out.mkdir(parents=True, exist_ok=True)
shutil.copyfile(fixtures / "requirements.md", out / "requirements.md")
Path(".harness").mkdir(exist_ok=True)
shutil.copyfile(fixtures / "pr-description.md", ".harness/pr-description.md")
print(json.dumps({{"type": "item.started", "item": {{"type": "command_execution", "command": "pytest -q"}}}}))
print(json.dumps({{"type": "item.completed", "item": {{"type": "command_execution", "exit_code": 0}}}}))
print(json.dumps({{"type": "turn.completed", "usage": {{"input_tokens": 10, "output_tokens": 5}}}}))
"""


class FakeGitHub:
    """What the online checks read: CI green, the PBI issue open and ready, and a PR on each branch the fake
    adapter opened one for (the status reads it with `get`)."""

    def __init__(self, adapter):
        self.adapter = adapter

    def opened(self, branch):
        return any(c[0] == "open_pr" and c[2] == branch for c in self.adapter.calls)

    def get(self, path, **params):
        if not path.endswith("/pulls") or not self.opened(params.get("head", "").split(":", 1)[-1]):
            return []
        return [{"number": 7, "state": "open", "merged_at": None, "html_url": "u"}]

    def prs_for_branch(self, repo, branch):
        return [{"number": 7, "state": "open"}] if self.opened(branch) else []

    def commit_ci_state(self, repo, sha):
        return "success"

    def active_runs(self, repo):
        return []

    def get_issue(self, repo, number):
        return {"state": "open", "body": "", "labels": [{"name": "ready"}]}


class FakeAdapter:
    def __init__(self):
        self.calls: list[tuple] = []

    def get_item(self, item_id):
        self.calls.append(("get_item", str(item_id)))
        return {"id": str(item_id), "title": "Lock an account", "body": "...", "labels": ["ready"], "url": "u", "state": "open"}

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

    def set_auto_merge(self, repo, pr, on, method="squash"):
        self.calls.append(("set_auto_merge", repo, str(pr), on, method))
        return "enabled" if on else "disabled"

    def names(self) -> list[str]:
        return [c[0] for c in self.calls]


@pytest.fixture
def env(specs_repo, tmp_path, monkeypatch, cfg):
    """Specs repo with a bare origin, fake claude, fake adapter, audit folder in tmp.
    The project brief and architecture are merged: the PBI steps read them."""
    merge_architecture(cfg, specs_repo)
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
    # The stages reach the fake through the real `adapter()`, so an offline run gets the OfflineAdapter (G95).
    monkeypatch.setattr(harness.adapters, "get_adapter", lambda cfg, github=None: adapter)
    # Runs are online with a fake GitHub: the offline flag is what turns the writes off (G95).
    monkeypatch.setattr(runner, "_github", lambda offline: None if offline else FakeGitHub(adapter))
    monkeypatch.setenv("HARNESS_CLAUDE", str(fake))
    monkeypatch.setenv("FAKE_FIXTURES", str(FIXTURES))
    monkeypatch.setenv("GITHUB_TOKEN", "ghs_should_not_reach_the_agent")
    for name in ("GITHUB_ACTIONS", "HARNESS_AUDIT_DIR", "HARNESS_RUN_ID", "RUN_ID", "HARNESS_CODE_DIR",
                 "HARNESS_SPECS_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(runner, "local_root", lambda cfg: tmp_path / "audit")
    monkeypatch.setattr(runner, "work_root", lambda cfg: tmp_path / "work")
    monkeypatch.setattr(rs, "_auth_args", lambda: [])  # file remote: no token header
    return {"repo": specs_repo, "origin": origin, "adapter": adapter, "audit": tmp_path / "audit",
            "work": tmp_path / "work"}


def test_offline_run_reads_the_pbi_and_writes_nothing_to_github(env):
    """G95: `run --offline` reads the PBI, commits the output on its branch, and makes no GitHub write."""
    code = runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(env["repo"]), "--offline"])
    assert code == 0
    ctx = only_run(env["audit"])
    assert ctx.stages["finish"]["outcome"] == "committed"
    names = set(env["adapter"].names())
    assert "get_item" in names
    writes = {"open_pr", "set_status", "set_label", "comment", "link", "comment_pr", "reply_thread",
              "set_auto_merge", "merge_pr", "create_item", "add_to_project"}
    assert not writes & names, writes & names
    # the work is committed on the branch in the work folder, and nothing is pushed
    assert f"refs/heads/spec/{PBI}/requirements" not in git(env["origin"], "for-each-ref",
                                                             "--format=%(refname)", "refs/heads").split()


def test_agent_commits_carry_the_harness_identity():
    """G98: the agent cannot set a git identity itself, so its environment carries the harness one."""
    env = runner.git_identity_env()
    assert env == {"GIT_AUTHOR_NAME": "sdlc-harness[bot]", "GIT_AUTHOR_EMAIL": rs.BOT_EMAIL,
                   "GIT_COMMITTER_NAME": "sdlc-harness[bot]", "GIT_COMMITTER_EMAIL": rs.BOT_EMAIL}


def test_offline_adapter_passes_reads_and_skips_writes():
    from harness.adapters import OfflineAdapter

    class Inner:
        def __init__(self):
            self.calls = []

        def get_item(self, item_id):
            self.calls.append("get_item")
            return {"id": item_id}

        def set_status(self, item_id, state, step=None):
            self.calls.append("set_status")

        def open_pr(self, repo, head, base, title, body):
            self.calls.append("open_pr")
            return "url"

    inner = Inner()
    offline = OfflineAdapter(inner)
    assert offline.get_item(5) == {"id": 5}
    assert offline.set_status(5, "done") is None
    assert offline.open_pr("r", "h", "b", "t", "body") == ""
    assert inner.calls == ["get_item"]


def only_run(audit: Path) -> runner.RunContext:
    dirs = [p.parent for p in audit.glob(f"*/{runner.CONTEXT}")]
    assert len(dirs) == 1, dirs
    return runner.RunContext.load(dirs[0])


def test_run_po_end_to_end(env):
    code = runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(env["repo"])])
    assert code == 0
    ctx = only_run(env["audit"])
    assert ctx.stages["gate"]["ready"] is True
    assert ctx.stages["prepare"]["branch"] == f"spec/{PBI}/requirements"
    assert ctx.stages["agent"]["exit_code"] == 0
    assert ctx.stages["finish"]["outcome"] == "pr_opened"

    # The harness committed and pushed the output, and opened the PR.
    tree = git(env["origin"], "ls-tree", "--name-only", "-r", f"spec/{PBI}/requirements").split()
    assert [f for f in tree if f.startswith(f"specs/{PBI}/")] == [f"specs/{PBI}/requirements.md"]   # + the project files
    names = env["adapter"].names()
    assert names.index("get_item") < names.index("open_pr")
    assert ("set_status", "in_review", "BA") in env["adapter"].calls

    # Headless agent call, same flags as CI, prompt from the stage.
    argv = json.loads((Path(ctx.audit_dir) / "agent-argv.json").read_text())
    assert argv[argv.index("--agent") + 1] == "sdlc-harness:ba"
    assert "-p" in argv and "bypassPermissions" in argv and "stream-json" in argv
    assert argv[argv.index("-p") + 1].startswith(f"Run your harness step for PBI #{PBI}.")
    # Isolated session: no user settings, no MCP servers or connectors (G29).
    assert argv[argv.index("--setting-sources") + 1] == "project,local"
    assert "--strict-mcp-config" in argv and json.loads(argv[argv.index("--mcp-config") + 1]) == {"mcpServers": {}}

    # One audit folder, valid chain, cost recorded.
    ok, n, msg, _ = alog.verify(Path(ctx.audit_dir))
    assert ok, msg
    events = [json.loads(x)["event"] for x in (Path(ctx.audit_dir) / alog.EVENTS).read_text().splitlines()]
    assert events[0] == "entry_passed" and "run_cost" in events and events[-1] == "pr_opened"


def test_run_with_codex_provider(env, tmp_path, monkeypatch):
    fake = tmp_path / "codex"
    fake.write_text(FAKE_CODEX.format(python=sys.executable))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("HARNESS_CODEX", str(fake))
    code = runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(env["repo"]),
                        "--provider", "codex"])
    assert code == 0
    ctx = only_run(env["audit"])
    assert ctx.provider == "codex"
    assert ctx.model == hc.load_config(env["repo"])["models"]["map"]["codex"]["standard"]
    assert ctx.stages["agent"]["provider"] == "codex" and ctx.stages["agent"]["output"] == "codex-output.jsonl"
    assert ctx.stages["finish"]["outcome"] == "pr_opened"
    argv = json.loads((Path(ctx.audit_dir) / "agent-argv.json").read_text())
    assert argv[:4] == ["exec", "--json", "--skip-git-repo-check", "--ignore-user-config"]
    assert argv[argv.index("--sandbox") + 1] == "workspace-write"
    assert argv[argv.index("-m") + 1] == ctx.model
    assert "You are the Business Analyst" in argv[-1] and "## Harness skills" in argv[-1]
    out = Path(ctx.audit_dir) / "codex-output.jsonl"
    assert out.is_file() and "turn.completed" in out.read_text()
    events = [json.loads(x)["event"] for x in (Path(ctx.audit_dir) / alog.EVENTS).read_text().splitlines()]
    assert "run_cost" in events and events[-1] == "pr_opened"


def test_gate_not_ready_waits_and_stops(env, monkeypatch):
    from harness.gates import github_client
    monkeypatch.setattr(github_client.GitHub, "from_env", classmethod(lambda cls: None))
    code = runner.main(["run", "--role", "plan", "--pbi", PBI, "--repo", str(env["repo"])])
    assert code == 1
    ctx = only_run(env["audit"])
    assert ctx.stages["gate"]["ready"] is False and "prepare" not in ctx.stages
    assert ("set_label", "harness:waiting", True) in env["adapter"].calls
    assert ("set_status", "waiting", "TL") in env["adapter"].calls


def test_stages_one_by_one_without_run_id(env):
    repo = ["--repo", str(env["repo"])]
    who = ["--role", "requirements", "--pbi", PBI]
    assert runner.main(["gate", *who, *repo, "--offline"]) == 0
    assert runner.main(["prepare", *who, *repo]) == 0
    assert runner.main(["agent", *who, *repo]) == 0
    assert runner.main(["finish", *who, *repo, "--no-pr"]) == 0
    ctx = only_run(env["audit"])
    assert ctx.stages["finish"]["outcome"] == "committed"
    assert "open_pr" not in env["adapter"].names()
    assert git(env["repo"], "log", "-1", "--format=%s", f"spec/{PBI}/requirements").strip() == \
        f"docs(specs): BA output for PBI #{PBI}"
    # A finished run is not picked up again.
    assert runner.main(["agent", *who, *repo]) == 2


def test_stage_order_is_enforced(env):
    who = ["--role", "requirements", "--pbi", PBI, "--repo", str(env["repo"])]
    assert runner.main(["gate", *who, "--offline"]) == 0
    assert runner.main(["finish", *who]) == 2   # prepare has not run


def test_needs_human_from_stop_hook_opens_no_pr(env, monkeypatch):
    real = runner.stage_agent

    def agent_then_fail(ctx, interactive=False):
        code = real(ctx, interactive)
        (Path(ctx.audit_dir) / "state.json").write_text(json.dumps({"tries": 3, "outcome": "needs_human"}))
        return code

    monkeypatch.setattr(runner, "stage_agent", agent_then_fail)
    code = runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(env["repo"])])
    assert code == 1
    assert "open_pr" not in env["adapter"].names()
    assert ("set_label", "needs-human", True) in env["adapter"].calls
    assert only_run(env["audit"]).stages["finish"]["outcome"] == "needs_human"


def test_no_output_needs_human(env, monkeypatch):
    monkeypatch.setenv("FAKE_WRITE", "0")
    code = runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(env["repo"])])
    assert code == 1
    assert only_run(env["audit"]).stages["finish"]["outcome"] == "needs_human"


def worktree_paths(repo: Path) -> list[Path]:
    out = git(repo, "worktree", "list", "--porcelain")
    return [Path(line.split(" ", 1)[1]) for line in out.splitlines() if line.startswith("worktree ")]


def test_your_clone_is_not_touched(env):
    """The person's clone stays on its own branch with its own uncommitted change."""
    repo = env["repo"]
    git(repo, "switch", "-q", "-c", "my-work")
    (repo / "README.md").write_text("local edit\n")
    (repo / "notes.txt").write_text("untracked\n")
    before = git(repo, "status", "--porcelain")

    code = runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(repo)])
    assert code == 0
    assert git(repo, "branch", "--show-current").strip() == "my-work"
    assert git(repo, "status", "--porcelain") == before
    assert (repo / "README.md").read_text() == "local edit\n"
    assert not (repo / "specs" / PBI).exists()

    # After the PR the worktree is gone; the work branch stays in the clone.
    ctx = only_run(env["audit"])
    assert ctx.stages["finish"]["worktree"] == "removed"
    assert not Path(ctx.work_dir).exists()
    assert worktree_paths(repo) == [repo.resolve()]
    assert f"specs/{PBI}/requirements.md" in git(repo, "ls-tree", "-r", "--name-only", f"spec/{PBI}/requirements")


def test_agent_runs_in_the_worktree(env):
    assert runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(env["repo"]),
                        "--no-pr"]) == 0
    ctx = only_run(env["audit"])
    work = Path(ctx.work_dir)
    assert work.parent == env["work"] and Path(ctx.specs_dir) == work / "specs"
    assert ctx.specs_clone == str(env["repo"].resolve())
    assert (work / "specs" / "specs" / PBI / "requirements.md").is_file()      # written by the agent there
    assert git(work / "specs", "branch", "--show-current").strip() == f"spec/{PBI}/requirements"
    assert (work / "specs" / ".harness" / "pbi.json").is_file()
    assert git(work / "specs", "status", "--porcelain").strip() == ""     # output committed, .harness/ ignored


def test_no_pr_keeps_the_worktree_and_clean_removes_it(env, capsys):
    repo = ["--repo", str(env["repo"])]
    assert runner.main(["run", "--role", "requirements", "--pbi", PBI, *repo, "--no-pr"]) == 0
    ctx = only_run(env["audit"])
    assert Path(ctx.work_dir).is_dir()
    assert "kept" in capsys.readouterr().out
    assert runner.main(["clean", *repo]) == 0
    assert not Path(ctx.work_dir).exists()
    assert worktree_paths(env["repo"]) == [env["repo"].resolve()]


def test_clean_keeps_unfinished_runs_unless_all(env):
    repo = ["--repo", str(env["repo"])]
    who = ["--role", "requirements", "--pbi", PBI, *repo]
    assert runner.main(["gate", *who, "--offline"]) == 0
    assert runner.main(["prepare", *who]) == 0
    ctx = only_run(env["audit"])
    assert runner.main(["clean", *repo]) == 0
    assert Path(ctx.work_dir).is_dir()
    assert runner.main(["clean", *repo, "--all"]) == 0
    assert not Path(ctx.work_dir).exists()


def test_a_new_run_replaces_a_kept_worktree(env, monkeypatch):
    monkeypatch.setenv("FAKE_WRITE", "0")      # first run: no output → needs_human, worktree kept
    repo = ["--repo", str(env["repo"])]
    assert runner.main(["run", "--role", "requirements", "--pbi", PBI, *repo, "--run-id", "first"]) == 1
    first = runner.RunContext.load(env["audit"] / "first")
    assert Path(first.work_dir).is_dir()
    assert git(Path(first.specs_dir), "branch", "--show-current").strip() == f"spec/{PBI}/requirements"

    monkeypatch.setenv("FAKE_WRITE", "1")      # second run of the same step takes the branch over
    assert runner.main(["run", "--role", "requirements", "--pbi", PBI, *repo, "--run-id", "second"]) == 0
    assert not Path(first.work_dir).exists()
    assert runner.RunContext.load(env["audit"] / "second").stages["finish"]["outcome"] == "pr_opened"


def test_branch_checked_out_in_your_clone(env, capsys):
    """You have the work branch checked out: the run works detached and still pushes it."""
    repo = env["repo"]
    git(repo, "switch", "-q", "-c", f"spec/{PBI}/requirements")
    assert runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(repo)]) == 0
    out = capsys.readouterr().out
    assert f"branch spec/{PBI}/requirements is checked out in {repo.resolve()}" in out
    assert git(repo, "branch", "--show-current").strip() == f"spec/{PBI}/requirements"
    assert f"specs/{PBI}/requirements.md" in git(env["origin"], "ls-tree", "-r", "--name-only", f"spec/{PBI}/requirements")


def test_config_vars_reach_the_hooks_not_the_rest_of_env_file(env, monkeypatch):
    (env["repo"] / ".env").write_text("SECRET_THING=abc12345\nREPO_SPEC=specs\n")
    monkeypatch.delenv("REPO_SPEC")
    ctx = runner.RunContext(role="requirements", pbi=PBI, task=None, pr_number=None, specs_dir=str(env["repo"]),
                            code_dir=None, run_id="r1", audit_dir="/tmp/a", model="m",
                            specs_clone=str(env["repo"]))
    e = runner.agent_env(ctx, ctx.cfg())
    assert e["REPO_SPEC"] == "specs" and e["GITHUB_ORG"] == "example-org"
    assert "SECRET_THING" not in e


def test_code_config_comes_from_the_run_code_tree_not_the_clone(env, tmp_path):
    # G82: the person's code clone is on main (no overrides); the run's code tree is on develop.
    clone, tree = tmp_path / "clone", tmp_path / "tree"
    clone.mkdir(), tree.mkdir()
    (tree / hc.OVERRIDES_FILE).write_text("commands:\n  tests:\n    - npm test\n")
    ctx = runner.RunContext(role="implement", pbi=PBI, task="T-01", pr_number=None, specs_dir=str(env["repo"]),
                            code_dir=str(tree), run_id="r1", audit_dir="/tmp/a", model="m",
                            specs_clone=str(env["repo"]), code_clone=str(clone))
    assert ctx.cfg()["commands"]["tests"] == ["npm test"]
    (clone / hc.OVERRIDES_FILE).write_text("commands:\n  tests:\n    - make test\n")
    ctx.code_dir = str(tmp_path / "not-made-yet")  # before prepare: the clone
    assert ctx.cfg()["commands"]["tests"] == ["make test"]


def test_per_task_role_needs_task(env):
    assert runner.main(["gate", "--role", "implement", "--pbi", PBI, "--repo", str(env["repo"])]) == 2


def test_agent_env_drops_tokens(env, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "gho_x")
    ctx = runner.RunContext(role="requirements", pbi=PBI, task=None, pr_number=None, specs_dir=str(env["repo"]),
                            code_dir=None, run_id="r1", audit_dir="/tmp/a", model="m")
    e = runner.agent_env(ctx, ctx.cfg())
    assert "GITHUB_TOKEN" not in e and "GH_TOKEN" not in e
    assert e["HARNESS_ROLE"] == "requirements" and e["HARNESS_AUDIT_DIR"] == "/tmp/a" and e["HARNESS_HOME"]
    assert os.environ["GITHUB_TOKEN"]  # the runner's own env keeps it for prepare/finish


def test_live_line():
    assert runner.live_line({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Write", "input": {"file_path": "specs/1/requirements.md"}}]}}) == \
        "  → Write specs/1/requirements.md"
    blocked = runner.live_line({"type": "user", "message": {"content": [
        {"type": "tool_result", "is_error": True, "content": "harness: write outside outputs"}]}})
    assert blocked == "  ✗ harness: write outside outputs"
    assert "agent finished: success, 3 turns, $0.12" in runner.live_line(
        {"type": "result", "subtype": "success", "num_turns": 3, "total_cost_usd": 0.12})
    assert runner.live_line({"type": "system", "subtype": "init"}) is None
    assert runner.live_line({"type": "system", "subtype": "thinking_tokens", "estimated_tokens": 50}) is None
    assert runner.live_line({"type": "system", "subtype": "notification", "text": "stop hook problem"}) == \
        "  · notification: stop hook problem"


def test_every_agent_can_use_its_skills():
    """G28: without the Skill tool an agent cannot load the harness skills."""
    from tests.conftest import ROOT
    for f in sorted((ROOT / "agents").glob("*.md")):
        tools = next(ln for ln in f.read_text().splitlines() if ln.startswith("tools:"))
        assert "Skill" in [t.strip() for t in tools.removeprefix("tools:").split(",")], f.name


def test_status_and_next(env, merge_role, capsys):
    args = ["--pbi", PBI, "--repo", str(env["repo"]), "--offline"]
    assert runner.main(["next", *args]) == 0
    assert capsys.readouterr().out.strip() == f"harness run --role requirements --pbi {PBI}"

    merge_role(env["repo"], "requirements")
    git(env["repo"], "push", "-q", "origin", "main")
    git(env["repo"], "fetch", "-q", "origin")
    assert runner.main(["status", *args]) == 0
    out = capsys.readouterr().out
    assert f"specs/{PBI}/requirements.md" in out and "done" in out
    assert f"harness run --role plan --pbi {PBI}" in out


def test_status_does_not_offer_a_task_when_github_fails(env, monkeypatch, capsys):
    """G53: if the PR lookup fails, a merged task must not show as READY (it was run twice)."""
    class Down:
        def get(self, *a, **k):
            raise RuntimeError("502")
    monkeypatch.setattr(runner, "_github", lambda offline: Down())
    args = argparse.Namespace(pbi=PBI, repo=str(env["repo"]), offline=False, code_dir=None)
    monkeypatch.setattr(runner, "_pr_state", lambda gh, repo, branch: runner.UNKNOWN_PR)
    rows = runner.pbi_status(args)
    po = next(r for r in rows if r["role"] == "requirements")
    assert po["gate"].startswith("PR state not read") and not runner._actionable(po)
    assert runner._pr_state(Down(), "o/r", "b") == runner.UNKNOWN_PR


def test_a_rerun_of_a_stale_step_with_an_open_pr_is_in_review(env, merge_role, monkeypatch):
    """G84: the artifact on the default branch is stale and the re-run's PR is open: the step waits for a merge."""
    merge_role(env["repo"], "requirements")
    path = env["repo"] / "specs" / PBI / "requirements.md"
    path.write_text(path.read_text().replace("status: approved", "status: stale", 1))
    git(env["repo"], "commit", "-qam", "stale")
    git(env["repo"], "push", "-q", "origin", "main")
    git(env["repo"], "fetch", "-q", "origin")
    monkeypatch.setattr(runner, "_pr_state", lambda gh, repo, branch: "#9 open")
    monkeypatch.setattr(runner, "_to_answer", lambda *a, **k: 0)
    rows = runner.pbi_status(argparse.Namespace(pbi=PBI, repo=str(env["repo"]), offline=True, code_dir=None))
    po = next(r for r in rows if r["role"] == "requirements")
    assert po["status"] == "stale" and po["gate"] == "in review"


def test_an_open_pr_on_an_approved_artifact_is_in_review(env, merge_role, monkeypatch):
    """G94: a rerun of a done step updates an approved artifact; wait for its PR instead of calling it done."""
    merge_role(env["repo"], "requirements")
    git(env["repo"], "push", "-q", "origin", "main")
    git(env["repo"], "fetch", "-q", "origin")
    monkeypatch.setattr(runner, "_pr_state", lambda gh, repo, branch: "#9 open")
    monkeypatch.setattr(runner, "_to_answer", lambda *a, **k: 0)
    rows = runner.pbi_status(argparse.Namespace(pbi=PBI, repo=str(env["repo"]), offline=True, code_dir=None))
    po = next(r for r in rows if r["role"] == "requirements")
    assert po["status"] == "approved" and po["gate"] == "in review"


# ---------------------------------------------------------------- progress file (G56)

def test_init_opens_a_pr_with_the_progress_file(env):
    assert runner.main(["init", "--pbi", PBI, "--repo", str(env["repo"]), "--offline"]) == 0
    tree = git(env["origin"], "ls-tree", "--name-only", "-r", f"progress/{PBI}").split()
    assert [f for f in tree if f.startswith(f"specs/{PBI}/")] == [f"specs/{PBI}/progress.md"]
    assert any(c[0] == "open_pr" and c[2] == f"progress/{PBI}" for c in env["adapter"].calls)
    text = git(env["origin"], "show", f"progress/{PBI}:specs/{PBI}/progress.md")
    assert "Current step: BA (ready)" in text and "| TL | waiting |" in text
    git(env["repo"], "switch", "-q", "main")
    assert runner.main(["init", "--pbi", PBI, "--repo", str(env["repo"]), "--offline"]) == 0
    assert [c for c in env["adapter"].calls if c[0] == "open_pr"].__len__() == 1   # the branch exists: no second PR


def test_init_for_a_pbi_with_work_writes_the_live_state(env, merge_role):
    """G60: `harness init` on PBI 1 (all steps done) wrote 'BA ready, the rest waiting'."""
    merge_role(env["repo"], "requirements")
    git(env["repo"], "push", "-q", "origin", "main")
    git(env["repo"], "fetch", "-q", "origin")
    assert runner.main(["init", "--pbi", PBI, "--repo", str(env["repo"]), "--offline"]) == 0
    text = git(env["origin"], "show", f"progress/{PBI}:specs/{PBI}/progress.md")
    assert "| BA | done |" in text and "Current step: TL (ready)" in text


def test_role_pr_updates_the_progress_file(env):
    runner.main(["init", "--pbi", PBI, "--repo", str(env["repo"]), "--offline"])
    git(env["repo"], "switch", "-q", "main")
    git(env["repo"], "merge", "-q", f"progress/{PBI}")          # the init PR is merged
    git(env["repo"], "push", "-q", "origin", "main")
    git(env["repo"], "fetch", "-q", "origin")
    run_po(env)
    text = git(env["origin"], "show", f"spec/{PBI}/requirements:specs/{PBI}/progress.md")
    assert "| BA | in review | this PR |" in text and "Current step: BA (in review)" in text


def test_role_pr_does_not_add_the_progress_file(env):
    run_po(env)    # no init PR merged: a second PR that adds the file would conflict
    assert f"specs/{PBI}/progress.md" not in git(env["origin"], "ls-tree", "--name-only", "-r", f"spec/{PBI}/requirements")


def test_progress_state_mapping():
    from harness import progress
    assert progress.state_of({"gate": "done"})[0] == "done"
    assert progress.state_of({"gate": "in review: 2 to answer"}) == ("in review", "2 to answer")
    assert progress.state_of({"gate": "READY"})[0] == "ready"
    assert progress.state_of({"gate": "NOT READY: E7 T-07 depends on T-06"})[0] == "waiting"
    assert progress.state_of({"gate": "PR state not read (GitHub error): run again"})[0] == "unknown"


# ---------------------------------------------------------------- orchestration (G57)

def rows_of(*gates):
    roles = ["requirements", "plan", "adr"]
    return [{"role": r, "task": None, "artifact": "-", "status": "-", "pr": "#1 open" if g.startswith("in review") else "-",
             "gate": g} for r, g in zip(roles, gates)]


def test_workflow_needs_hold_a_ready_step_back(env):
    cfg = hc.load_config(env["repo"])
    rows = runner.apply_workflow(cfg, rows_of("in review", "READY", "READY"))   # requirements not merged yet
    assert rows[1]["gate"] == "NOT READY: workflow: waits for requirements"
    rows = runner.apply_workflow(cfg, rows_of("done", "READY", "READY"))
    assert rows[1]["gate"] == "READY" and rows[2]["gate"].startswith("NOT READY: workflow: waits for plan")


def test_plan_names_next_waiting_and_drift(env):
    from harness import orchestrate, progress
    cfg = hc.load_config(env["repo"])
    cmd = lambda pbi, r: f"harness run --role {r['role']} --pbi {pbi}"   # noqa: E731
    rows = rows_of("done", "in review: 1 to answer", "NOT READY: x")
    record = progress.render("1", [{"step": "BA", "state": "in review", "pr": "#1", "artifact": "-", "note": ""},
                                   {"step": "TL", "state": "ready", "pr": "-", "artifact": "-", "note": ""}])
    p = orchestrate.plan(cfg, "1", rows, record, cmd)
    assert p["next"] == [] and p["waiting"][0]["step"] == "TL" and "answer" in p["waiting"][0]["what"]
    assert {"step": "BA", "recorded": "in review", "live": "done"} in p["drift"]
    ready = orchestrate.plan(cfg, "1", rows_of("done", "READY", "NOT READY: x"), record, cmd)
    assert ready["next"][0]["command"] == "harness run --role plan --pbi 1"
    assert orchestrate.plan(cfg, "1", rows_of("done", "done", "done"), None, cmd)["done"] is True
    assert orchestrate.plan(cfg, "1", rows_of("done", "READY", "READY"), None, cmd)["progress_file"] == "missing"


def test_plan_holds_steps_back_while_max_parallel_is_used(env):
    from harness import orchestrate
    cfg = hc.load_config(env["repo"])
    cfg["workflows"]["sdlc"]["max_parallel"] = 1
    rows = rows_of("in review", "READY", "READY")        # one step in review: no slot
    assert orchestrate.plan(cfg, "1", rows, None, lambda p, r: "x")["next"] == []
    cfg["workflows"]["sdlc"]["max_parallel"] = 2
    assert len(orchestrate.plan(cfg, "1", rows, None, lambda p, r: "x")["next"]) == 1


def test_plan_command_runs(env, capsys):
    assert runner.main(["plan", "--pbi", PBI, "--repo", str(env["repo"]), "--offline", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["workflow"] == "sdlc" and out["next"][0]["command"] == f"harness run --role requirements --pbi {PBI}"


def test_lite_workflow_lists_two_steps_and_runs_pe_after_po(env, merge_role, capsys):
    (env["repo"] / "harness-overrides.yaml").write_text("workflow: lite\n")
    git(env["repo"], "add", "harness-overrides.yaml")
    git(env["repo"], "commit", "-q", "-m", "chore: lite workflow")
    git(env["repo"], "push", "-q", "origin", "main")
    args = ["--pbi", PBI, "--repo", str(env["repo"]), "--offline"]
    assert runner.main(["status", *args]) == 0
    out = capsys.readouterr().out
    roles = [ln.split()[0] for ln in out.splitlines()[2:] if ln.strip() and not ln.startswith("next")]
    assert roles == ["product", "build"]
    merge_role(env["repo"], "product")
    git(env["repo"], "push", "-q", "origin", "main")
    git(env["repo"], "fetch", "-q", "origin")
    assert runner.main(["next", *args]) == 0
    assert capsys.readouterr().out.strip() == f"harness run --role build --pbi {PBI}"      # no --task: build runs per PBI


# ---------------------------------------------------------------- review.human_merge

def set_human_merge(repo: Path, mode: str, extra: str = "") -> None:
    (repo / "harness-overrides.yaml").write_text(f"review:\n  human_merge: {mode}\n{extra}")
    git(repo, "add", "harness-overrides.yaml")
    git(repo, "commit", "-q", "-m", "chore: human_merge")
    git(repo, "push", "-q", "origin", "main")
    git(repo, "fetch", "-q", "origin")


def run_po(env) -> runner.RunContext:
    assert runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(env["repo"])]) == 0
    return only_run(env["audit"])


def test_auto_merge_is_off_by_default(env):
    run_po(env)
    assert "set_auto_merge" not in env["adapter"].names()


def test_open_questions_reads_the_pr_description(env, tmp_path):
    """G55: the dev agent asks in `## Decisions for you` of the PR description, not in its notes."""
    cfg = hc.load_config(env["repo"])
    step = rs.Step(cfg=cfg, role="requirements", pbi=PBI, task=None, pr_number=None, specs_dir=env["repo"],
                   code_dir=None, audit_dir=None)
    wd = tmp_path / "wd"
    out = wd / "specs" / PBI
    out.mkdir(parents=True)
    notes = (FIXTURES / "requirements.md").read_text().split("### Q1.")[0]   # a requirements file with no question
    (out / "requirements.md").write_text(notes)
    (wd / ".harness").mkdir()
    (wd / ".harness" / "pr-description.md").write_text(
        "---\ntemplate: pr-bluf-intent\n---\n## Decisions for you\n### Q2. Which limit?\n\nDefault used: A\n")
    assert rs.open_questions(step, wd) == [".harness/pr-description.md Q2"]
    (out / "requirements.md").write_text(f'---\ndecisions:\n  Q2: "B (reviewer ann, PR #4)"\n---\n{notes}')
    assert rs.open_questions(step, wd) == []     # a reviewer chose it in the output file


def test_auto_merge_waits_for_a_person_when_a_question_is_open(env):
    set_human_merge(env["repo"], "no-open-questions")
    ctx = run_po(env)
    assert "set_auto_merge" not in env["adapter"].names()      # the BA fixture has Q1 with a default
    merge = ctx.stages["finish"]["auto_merge"]
    assert merge["state"] == "skipped" and "Q1" in merge["detail"]


def test_auto_merge_turns_on_without_open_questions(env, monkeypatch):
    set_human_merge(env["repo"], "no-open-questions", "  merge_method: rebase\n")
    monkeypatch.setattr(rs, "open_questions", lambda step, wd: [])
    ctx = run_po(env)
    assert any(c[0] == "set_auto_merge" and c[2:] == ("9", True, "rebase") for c in env["adapter"].calls)
    assert ctx.stages["finish"]["auto_merge"]["state"] == "enabled"


def test_auto_merge_on_a_clean_pr_merges_it_now(env, monkeypatch):
    # G83: GitHub answers "Pull request is in clean status" when there is nothing to wait for.
    set_human_merge(env["repo"], "no-open-questions")
    monkeypatch.setattr(rs, "open_questions", lambda step, wd: [])

    def refuse(repo, pr, on, method="squash"):
        raise RuntimeError("GitHub 200: Pull request Pull request is in clean status")

    monkeypatch.setattr(env["adapter"], "set_auto_merge", refuse, raising=False)
    monkeypatch.setattr(env["adapter"], "merge_pr", lambda repo, pr, method="squash", require_green=False:
                        env["adapter"].calls.append(("merge_pr", str(pr), method)) or "merged", raising=False)
    ctx = run_po(env)
    assert ("merge_pr", "9", "squash") in env["adapter"].calls
    assert ctx.stages["finish"]["auto_merge"] == {"state": "merged", "detail": "merged"}


def test_require_green_reaches_the_clean_status_merge(env, monkeypatch):
    """G97: `--require-green` (HARNESS_REQUIRE_GREEN) must hold on the merge that GitHub's clean status leads to."""
    set_human_merge(env["repo"], "no-open-questions")
    monkeypatch.setattr(rs, "open_questions", lambda step, wd: [])
    monkeypatch.setenv("HARNESS_REQUIRE_GREEN", "1")

    def refuse(repo, pr, on, method="squash"):
        raise RuntimeError("GitHub 200: Pull request Pull request is in clean status")

    seen = []
    monkeypatch.setattr(env["adapter"], "set_auto_merge", refuse, raising=False)
    monkeypatch.setattr(env["adapter"], "merge_pr", lambda repo, pr, method="squash", require_green=False:
                        seen.append(require_green) or "merged", raising=False)
    ctx = run_po(env)
    assert seen == [True]
    assert ctx.stages["finish"]["auto_merge"] == {"state": "merged", "detail": "merged"}


def test_auto_merge_failure_does_not_fail_the_run(env, monkeypatch):
    set_human_merge(env["repo"], "no-open-questions")
    monkeypatch.setattr(rs, "open_questions", lambda step, wd: [])

    def boom(*a, **k):
        raise RuntimeError("auto-merge is not allowed for this repository")
    env["adapter"].set_auto_merge = boom
    ctx = run_po(env)
    assert ctx.stages["finish"]["outcome"] == "pr_opened"
    assert ctx.stages["finish"]["auto_merge"]["state"] == "failed"


def test_open_questions_counts_only_unanswered_ones(env, tmp_path):
    cfg = hc.load_config(env["repo"])
    step = rs.Step(cfg=cfg, role="requirements", pbi=PBI, task=None, pr_number=None, specs_dir=env["repo"],
                   code_dir=None, audit_dir=None)
    src = (FIXTURES / "requirements.md").read_text()
    out = tmp_path / "wd" / "specs" / PBI
    out.mkdir(parents=True)
    target = f"specs/{PBI}/requirements.md"
    for decisions in ("", 'decisions:\n  Q1: "A (default)"\n'):      # none, or only the agent's default
        (out / "requirements.md").write_text(f"---\n{decisions}---\n{src}" if decisions else src)
        assert rs.open_questions(step, tmp_path / "wd") == [f"{target} Q1"]
    (out / "requirements.md").write_text(f'---\ndecisions:\n  Q1: "B (reviewer ann, PR #4)"\n---\n{src}')
    assert rs.open_questions(step, tmp_path / "wd") == []


def test_ci_jobs_share_the_context(env, tmp_path, monkeypatch, capsys):
    """CI: the gate job and the run job are separate machines that share the audit folder."""
    audit = tmp_path / "runner-temp" / "audit" / "123-1-po"
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("RUN_ID", "123-1-po")
    monkeypatch.setenv("HARNESS_AUDIT_DIR", str(audit))
    monkeypatch.setenv("HARNESS_SPECS_DIR", str(env["repo"]))
    out_file = tmp_path / "gh-output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out_file))

    assert runner.main(["gate", "--role", "requirements", "--pbi", PBI, "--pr-number", "", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)          # stdout is only the JSON report
    assert report["ready"] is True
    assert "ready=true" in out_file.read_text()

    # The run job: same audit folder, its own checkout paths win.
    assert runner.main(["prepare", "--role", "requirements", "--pbi", PBI]) == 0
    assert runner.main(["agent", "--role", "requirements", "--pbi", PBI]) == 0
    assert runner.main(["finish", "--role", "requirements", "--pbi", PBI]) == 0
    ctx = runner.RunContext.load(audit)
    assert ctx.run_id == "123-1-po" and ctx.pr_number is None
    assert ctx.work_dir is None and ctx.specs_dir == str(env["repo"].resolve())   # in place, no worktree
    assert not env["work"].exists()
    assert ctx.stages["finish"]["outcome"] == "pr_opened"
    assert "outcome=pr_opened" in out_file.read_text()


# ---------------------------------------------------------------- instructions.workspace

def use_in_place(repo: Path) -> None:
    (repo / "harness-overrides.yaml").write_text("instructions:\n  workspace: in-place\n")
    git(repo, "add", "harness-overrides.yaml")
    git(repo, "commit", "-q", "-m", "chore: in-place workspace")
    git(repo, "push", "-q", "origin", "main")


def test_in_place_switches_and_switches_back(env):
    repo = env["repo"]
    use_in_place(repo)
    git(repo, "switch", "-q", "-c", "my-work")
    assert runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(repo)]) == 0
    ctx = only_run(env["audit"])
    assert ctx.stages["prepare"]["workspace"] == "in-place" and ctx.work_dir is None
    assert ctx.stages["finish"]["outcome"] == "pr_opened"
    assert git(repo, "branch", "--show-current").strip() == "my-work"
    assert ctx.return_branch is None
    assert not env["work"].exists()
    assert f"specs/{PBI}/requirements.md" in git(env["origin"], "ls-tree", "-r", "--name-only", f"spec/{PBI}/requirements")


def test_in_place_switches_back_after_needs_human(env, monkeypatch):
    repo = env["repo"]
    use_in_place(repo)
    monkeypatch.setenv("FAKE_PRDESC", "0")          # output written, no PR description: needs a human
    assert runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(repo)]) == 1
    assert git(repo, "branch", "--show-current").strip() == "main"
    assert git(repo, "status", "--porcelain").strip() == ""
    assert "leftovers" in git(repo, "stash", "list")


def test_in_place_stops_on_local_changes(env):
    repo = env["repo"]
    use_in_place(repo)
    (repo / "README.md").write_text("local edit\n")
    assert runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(repo)]) == 2
    assert git(repo, "branch", "--show-current").strip() == "main"
    assert "prepare" not in only_run(env["audit"]).stages


def test_workspace_instruction_is_loaded_and_checked(env):
    from harness import config as hc
    from harness.instructions_loader import select
    cfg = hc.load_config(env["repo"])
    assert any(p.as_posix().endswith("workspace/worktree.md") for p in select(cfg, "requirements"))
    use_in_place(env["repo"])
    cfg = hc.load_config(env["repo"])
    assert any(p.as_posix().endswith("workspace/in-place.md") for p in select(cfg, "implement"))
    cfg["instructions"]["workspace"] = "somewhere"
    assert any("instructions.workspace" in e for e in hc.check_config(cfg))


def test_summary_names_the_pr_a_first_run_opened(env, capsys):
    """G44: after `harness run` opened PR #9, the next step said `harness respond --pr <n>`."""
    assert runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(env["repo"])]) == 0
    out = capsys.readouterr().out
    assert "harness respond --pr 9" in out and "--pr <n>" not in out


# ---------------------------------------------------------------- orchestrator launcher (G61)

def test_orchestrate_starts_claude_with_the_plugin_from_this_checkout(env, monkeypatch, capsys):
    # The env fixture's fake `claude`: CI runners have no Claude Code on PATH (G61 test, red on main).
    assert runner.main(["orchestrate", "--pbi", PBI, "--repo", str(env["repo"]), "--chat", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "--plugin-dir" in out and str(runner.HARNESS_HOME) in out
    assert "--agent sdlc-harness:orchestrator" in out and f"Continue PBI {PBI}" in out


def test_plugin_version_follows_the_harness_version():
    """G61: plugin.json said 1.2.0 for every release, so an install or update kept the old cached copy."""
    import json
    root = runner.HARNESS_HOME
    version = hc.load_config(None)["harness_version"]
    assert json.loads((root / ".claude-plugin" / "plugin.json").read_text())["version"] == str(version)
    market = json.loads((root / ".claude-plugin" / "marketplace.json").read_text())
    assert all(p["version"] == str(version) for p in market["plugins"])


def test_every_agent_of_the_workflows_exists(cfg):
    """The agent of each role is a file of the plugin, so `--agent` finds it."""
    for role, rc in cfg["role_pool"].items():
        name = rc["agent"].split(":", 1)[1]
        assert (runner.HARNESS_HOME / "agents" / f"{name}.md").is_file(), role
    assert (runner.HARNESS_HOME / "agents" / "orchestrator.md").is_file()


# ---------------------------------------------------------------- a finished PBI (G64)

def test_complete_sets_done_and_takes_the_running_labels_off(env):
    result = rs.complete_pbi(hc.load_config(env["repo"]), PBI)
    calls = env["adapter"].calls
    assert ("set_status", "done", "") in calls
    off = {c[1] for c in calls if c[0] == "set_label" and c[2] is False}
    assert off == {"ready", "harness:waiting", "needs-human", "harness:stale"} == set(result["labels_removed"])


def test_complete_refuses_a_pbi_that_is_not_done(env, capsys):
    with pytest.raises(runner.UsageError, match="is not done"):
        runner.cmd_complete(argparse.Namespace(pbi=PBI, repo=str(env["repo"]), code_dir=None))
    assert "set_status" not in env["adapter"].names()


# ---------------------------------------------------------------- start a PBI (G100)

def test_start_adds_the_trigger_label_to_an_open_pbi(env, capsys):
    env["adapter"].get_item = lambda item_id: {"id": item_id, "state": "open", "labels": []}
    assert runner.main(["start", "--pbi", PBI, "--repo", str(env["repo"])]) == 0
    assert ("set_label", "ready", True) in env["adapter"].calls
    assert "added the 'ready' label" in capsys.readouterr().out


def test_start_leaves_a_pbi_that_already_has_the_label(env, capsys):
    assert runner.main(["start", "--pbi", PBI, "--repo", str(env["repo"])]) == 0  # fake item has `ready`
    assert "set_label" not in env["adapter"].names()
    assert "already has" in capsys.readouterr().out


def test_start_refuses_a_closed_pbi(env):
    env["adapter"].get_item = lambda item_id: {"id": item_id, "state": "closed", "labels": []}
    with pytest.raises(runner.UsageError, match="only an open PBI"):
        runner.cmd_start(argparse.Namespace(pbi=PBI, repo=str(env["repo"]), code_dir=None))
    assert "set_label" not in env["adapter"].names()


def test_a_new_run_takes_a_stale_needs_human_label_off(env):
    """G64: PBI 1 kept `needs-human` from a failed run, after its later runs passed."""
    assert runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(env["repo"])]) == 0
    assert ("set_label", "needs-human", False) in env["adapter"].calls


def test_a_normal_run_passes_a_request_to_a_later_step(env, monkeypatch):
    """G69: the agent writes .harness/handoffs.json; the harness records it in handoffs.md, and not in the PR files twice."""
    from harness import handoffs
    monkeypatch.setenv("FAKE_NEW_HANDOFFS", '[{"to": "plan", "request": "Design the lock service."}]')
    assert runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(env["repo"])]) == 0
    text = git(env["origin"], "show", f"spec/{PBI}/requirements:{handoffs.path(PBI)}")
    assert "| H-01 | requirements | plan | Design the lock service. |" in text and "| open |" in text
    assert ".harness/handoffs.json" not in git(env["origin"], "ls-tree", "--name-only", "-r", f"spec/{PBI}/requirements")


def test_a_bad_handoff_file_needs_a_human(env, monkeypatch):
    monkeypatch.setenv("FAKE_NEW_HANDOFFS", '[{"to": "nobody", "request": "x"}]')
    assert runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(env["repo"])]) == 1


# ---------------------------------------------------------------- G71: a branch left by an earlier cycle

def _old_branch_on_origin(env, tmp_path):
    """A merged PR left spec/<pbi>/requirements on origin, with a commit that main does not have."""
    old = tmp_path / "old"
    git(tmp_path, "clone", "-q", str(env["origin"]), str(old))
    git(old, "switch", "-q", "-c", f"spec/{PBI}/requirements")
    (old / "old.txt").write_text("an earlier cycle\n")
    git(old, "add", ".")
    git(old, "commit", "-q", "-m", "docs: old cycle")
    git(old, "push", "-q", "origin", f"spec/{PBI}/requirements")
    return git(old, "rev-parse", "HEAD").strip()


def test_a_rerun_replaces_the_branch_of_a_closed_pr(env, tmp_path, monkeypatch):
    old = _old_branch_on_origin(env, tmp_path)
    monkeypatch.setattr(FakeAdapter, "has_open_pr", lambda self, repo, head: False, raising=False)
    assert runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(env["repo"])]) == 0
    new = git(env["origin"], "rev-parse", f"spec/{PBI}/requirements").strip()
    assert new != old and "old.txt" not in git(env["origin"], "ls-tree", "--name-only", "-r", new)


def test_a_rerun_never_replaces_a_branch_with_an_open_pr(env, tmp_path, monkeypatch):
    old = _old_branch_on_origin(env, tmp_path)
    monkeypatch.setattr(FakeAdapter, "has_open_pr", lambda self, repo, head: True, raising=False)
    with pytest.raises(RuntimeError, match="rejected"):
        runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(env["repo"])])
    assert git(env["origin"], "rev-parse", f"spec/{PBI}/requirements").strip() == old


# ---------------------------------------------------------------- G74: the labels of the issue choose the workflow

def _technical_issue(env, monkeypatch):
    monkeypatch.setattr(runner, "_ISSUE_LABELS", {})
    env["adapter"].get_item = lambda item_id: {"id": str(item_id), "title": "Foundation", "body": "...",
                                               "labels": ["ready", "type:technical"], "url": "u"}


def test_the_labels_of_the_issue_choose_the_workflow(env, monkeypatch):
    cfg = hc.load_config(env["repo"])
    monkeypatch.setattr(runner, "_ISSUE_LABELS", {})
    assert hc.workflow_name(runner.pbi_cfg(cfg, PBI, env["repo"])) == "sdlc"                  # label `ready` only
    _technical_issue(env, monkeypatch)
    assert hc.workflow_name(runner.pbi_cfg(cfg, PBI, env["repo"])) == "technical"
    monkeypatch.setattr(runner, "_ISSUE_LABELS", {})
    assert hc.workflow_name(runner.pbi_cfg(cfg, PBI, env["repo"], offline=True)) == "sdlc"       # offline: no issue read
    monkeypatch.setattr(runner, "_ISSUE_LABELS", {})
    env["adapter"].get_item = lambda item_id: (_ for _ in ()).throw(RuntimeError("no network"))
    assert hc.workflow_name(runner.pbi_cfg(cfg, PBI, env["repo"])) == "sdlc"                  # GitHub down: the default


def test_a_technical_pbi_runs_the_technical_first_step(env, monkeypatch, capsys):
    """The progress file of the PBI says `Workflow: technical`, so even an offline command follows it."""
    monkeypatch.setattr(runner, "_ISSUE_LABELS", {})
    spec = env["repo"] / "specs" / PBI
    spec.mkdir(parents=True)
    (spec / "progress.md").write_text("# Progress: PBI #123\n\nWorkflow: technical\n\n| Step |\n")
    git(env["repo"], "add", ".")
    git(env["repo"], "commit", "-q", "-m", "docs(specs): progress")
    git(env["repo"], "push", "-q", "origin", "main")
    git(env["repo"], "fetch", "-q", "origin")
    assert runner.main(["plan", "--pbi", PBI, "--repo", str(env["repo"]), "--offline", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["workflow"] == "technical" and out["next"][0]["command"] == f"harness run --role requirements --pbi {PBI}"
    assert runner.main(["run", "--role", "requirements", "--pbi", PBI, "--repo", str(env["repo"])]) == 0
    ctx = only_run(env["audit"])
    argv = json.loads((Path(ctx.audit_dir) / "agent-argv.json").read_text())
    assert argv[argv.index("--agent") + 1] == "sdlc-harness:tl-requirements" and ctx.workflow == "technical"
    assert ("set_status", "in_review", "TL requirements") in env["adapter"].calls


def test_init_records_the_workflow_in_the_progress_file(env):
    assert runner.main(["init", "--pbi", PBI, "--repo", str(env["repo"]), "--offline"]) == 0
    assert "Workflow: sdlc" in git(env["origin"], "show", f"progress/{PBI}:specs/{PBI}/progress.md")


# ---------------------------------------------------------------- HITL gate flags (G79)

def test_merge_policy_flag_beats_config_and_hold_keeps_a_person(monkeypatch):
    cfg = {"review": {"human_merge": "every-step", "hold": ["adr"]}}
    assert rs.merge_policy(cfg, "plan") == "every-step"
    monkeypatch.setenv("HARNESS_HUMAN_MERGE", "no-open-questions")
    assert rs.merge_policy(cfg, "plan") == "no-open-questions"
    assert rs.merge_policy(cfg, "adr") == "every-step"            # review.hold
    monkeypatch.setenv("HARNESS_HOLD", "plan")
    assert rs.merge_policy(cfg, "plan") == "every-step"           # --hold


def test_flag_turns_auto_merge_on_without_a_config_change(env, monkeypatch):
    monkeypatch.setenv("HARNESS_HUMAN_MERGE", "no-open-questions")
    monkeypatch.setattr(rs, "open_questions", lambda step, wd: [])
    ctx = run_po(env)
    assert ctx.stages["finish"]["auto_merge"]["state"] == "enabled"


def test_gate_flags_reach_the_environment(monkeypatch):
    monkeypatch.setenv("HARNESS_HUMAN_MERGE", "")     # registers both names: monkeypatch restores them at the end
    monkeypatch.setenv("HARNESS_HOLD", "")
    monkeypatch.delenv("HARNESS_HUMAN_MERGE")
    monkeypatch.delenv("HARNESS_HOLD")
    args = runner.build_parser().parse_args(
        ["orchestrate", "--pbi", "1", "--human-merge", "no-open-questions", "--hold", "plan,adr"])
    runner.apply_gate_flags(args)
    assert os.environ["HARNESS_HUMAN_MERGE"] == "no-open-questions" and os.environ["HARNESS_HOLD"] == "plan,adr"


def test_config_rejects_a_bad_hold(cfg):
    import copy
    bad = copy.deepcopy(cfg)
    bad["review"] = {"hold": "plan"}
    assert any("review.hold" in e for e in hc.check_config(bad))


def test_autopilot_ignores_open_questions_and_merges_with_the_default(env, monkeypatch):
    monkeypatch.setenv("HARNESS_HUMAN_MERGE", "autopilot")
    ctx = run_po(env)                      # the BA fixture has Q1 with a default: no-open-questions waits, autopilot not
    assert ctx.stages["finish"]["auto_merge"]["state"] == "enabled"


def test_merge_now_needs_autopilot_and_reports_a_failure(monkeypatch):
    class A:
        def merge_pr(self, repo, pr, method, require_green=False):
            raise RuntimeError("CI=pending")
    assert rs.merge_now({}, "plan", A(), "o/r", "5") == (False, "not autopilot")
    monkeypatch.setenv("HARNESS_HUMAN_MERGE", "autopilot")
    assert rs.merge_now({}, "plan", A(), "o/r", "5") == (False, "CI=pending")
    monkeypatch.setenv("HARNESS_HOLD", "plan")
    assert rs.merge_now({}, "plan", A(), "o/r", "5") == (False, "not autopilot")


def test_autopilot_merges_a_red_pr_and_require_green_does_not(monkeypatch):
    seen = []

    class A:
        def merge_pr(self, repo, pr, method, require_green=False):
            seen.append(require_green)
            if require_green:
                raise RuntimeError("CI=failure")
            return "merged (CI=failure, forced)"
    monkeypatch.setenv("HARNESS_HUMAN_MERGE", "autopilot")
    monkeypatch.delenv("HARNESS_REQUIRE_GREEN", raising=False)
    assert rs.merge_now({}, "adr", A(), "o/r", "5") == (True, "merged (CI=failure, forced)")
    monkeypatch.setenv("HARNESS_REQUIRE_GREEN", "1")
    assert rs.merge_now({}, "adr", A(), "o/r", "5") == (False, "CI=failure")
    assert seen == [False, True]


def test_live_line_shows_a_record_whose_message_is_a_string():
    """G88: the permission_denied event of Claude Code crashed the runner, and with it the step."""
    line = runner.live_line({"type": "system", "subtype": "permission_denied", "tool_name": "Bash",
                             "message": "This command passes a shell -c script that runs rm"})
    assert line == "  · permission_denied: This command passes a shell -c script that runs rm"


def test_usage_limit_is_read_from_the_stream():
    """G92: a run that hit the usage limit was reported as `.harness/pr-description.md is missing`."""
    line = "You've hit your 5-hour limit · resets 9:40pm (Asia/Ho_Chi_Minh)"
    assert runner.usage_limit({"type": "assistant", "api_error": "usage_limit_reached",
                               "api_error_params": {"plan_limit_line": line}}) == line
    assert runner.usage_limit({"type": "assistant", "message": {"content": []}}) is None
