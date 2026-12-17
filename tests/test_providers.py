"""Providers: model maps, command lines, output parsing and the OpenCode guard."""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

from harness import PLUGIN_ROOT
from harness import config as hc
from harness import providers as hp
from harness import runner
from harness import runner_stages as rs
from harness.hooks import guard

from .conftest import PBI


def fake_bin(tmp_path: Path, name: str) -> Path:
    path = tmp_path / name
    path.write_text("#!/bin/sh\nexit 0\n")
    return path


@pytest.fixture
def cfg(tmp_path):
    cfg = hc.load_config()
    cfg["provider"] = "claude"
    for name in ("claude", "codex", "opencode"):
        cfg["providers"][name]["binary"] = str(fake_bin(tmp_path, name))
    return cfg


def req(tmp_path: Path, **kw) -> hp.AgentRequest:
    data = dict(role="requirements", short_role="ba", agent="sdlc-harness:ba", model="model-1",
                prompt="Run your step.", role_body="You are the BA.",
                work_dir=tmp_path / "work", audit_dir=tmp_path / "audit")
    data.update(kw)
    return hp.AgentRequest(**data)


def test_default_provider_is_claude_and_model_maps_are_per_provider(cfg):
    assert hp.provider_name(cfg) == "claude"
    assert hp.known_providers(cfg)[:3] == ["claude", "codex", "opencode"]
    for name in ("claude", "codex", "opencode"):
        table = cfg["models"]["map"][name]
        assert hp.model_for(cfg, "requirements", name) == table["standard"]
        assert hp.model_for(cfg, "adr", name) == table["strong"]
    assert hp.model_for(cfg, "implement", "claude") != hp.model_for(cfg, "implement", "codex")


def test_provider_name_precedence(cfg, monkeypatch):
    monkeypatch.delenv("HARNESS_PROVIDER", raising=False)
    assert hp.provider_name(cfg) == "claude"
    monkeypatch.setenv("HARNESS_PROVIDER", "codex")
    assert hp.provider_name(cfg) == "codex"
    assert hp.provider_name(cfg, "opencode") == "opencode"


def test_flat_model_map_still_works_and_role_model_wins(cfg):
    flat = copy.deepcopy(cfg)
    flat["models"] = {"default": "standard", "map": {"standard": "old-standard", "strong": "old-strong"}}
    assert hp.model_for(flat, "requirements", "codex") == "old-standard"
    assert hp.model_for(flat, "adr", "codex") == "old-strong"
    flat["roles"]["implement"]["model"] = "strong"
    assert hp.model_for(flat, "implement", "opencode") == "old-strong"


def test_unknown_provider_is_a_config_error(cfg):
    bad = copy.deepcopy(cfg)
    bad["provider"] = "nope"
    assert any("provider: 'nope'" in e for e in hc.check_config(bad))
    with pytest.raises(hp.ProviderError, match="unknown provider"):
        hp.get_provider(bad, "nope")


def test_custom_provider_command_placeholders(cfg, tmp_path):
    custom = copy.deepcopy(cfg)
    exe = str(fake_bin(tmp_path, "myllm"))
    custom["provider"] = "myllm"
    custom["providers"]["myllm"] = {
        "command": [exe, "run", "--model", "{model}", "--name", "{agent}", "{prompt}"],
        "interactive_command": [exe, "chat", "--model", "{model}", "{prompt}"],
        "output": "myllm-output.jsonl",
    }
    assert hc.check_config(custom) == []
    prov = hp.get_provider(custom, "myllm")
    r = req(tmp_path, model="m-9")
    inv = prov.invocation(r)
    assert inv.argv[:4] == [exe, "run", "--model", "m-9"]
    assert inv.argv[4:6] == ["--name", "ba"]
    assert inv.argv[6].startswith("You are the BA.") and "Run your step." in inv.argv[6]
    assert inv.output_name == "myllm-output.jsonl"
    assert prov.invocation(req(tmp_path, interactive=True)).argv[:3] == [exe, "chat", "--model"]


def test_custom_provider_validation_errors(cfg):
    bad = copy.deepcopy(cfg)
    bad["providers"]["custom"] = {"output": "x.jsonl"}       # no command
    bad["providers"]["custom2"] = {"command": "not-a-list"}
    errors = hc.check_config(bad)
    assert any("providers.custom: needs `command`" in e for e in errors)
    assert any("providers.custom2.command: must be a non-empty list" in e for e in errors)


def test_claude_invocation_keeps_the_existing_flags(cfg, tmp_path):
    prov = hp.get_provider(cfg, "claude")
    r = req(tmp_path, model="claude-sonnet-5-5", prompt="do it")
    inv = prov.invocation(r)
    exe = cfg["providers"]["claude"]["binary"]
    expected = [exe, "--plugin-dir", str(PLUGIN_ROOT), "--agent", "sdlc-harness:ba",
                "--model", "claude-sonnet-5-5", *runner.ISOLATION_ARGS,
                "-p", "do it", "--permission-mode", "bypassPermissions",
                "--output-format", "stream-json", "--verbose"]
    assert inv.argv == expected
    assert inv.env == {} and inv.output_name == "claude-output.jsonl"
    interactive = prov.invocation(req(tmp_path, prompt="hi", interactive=True)).argv
    assert interactive[-3:] == ["--permission-mode", "acceptEdits", "hi"]


def test_codex_invocation_uses_exec_json_and_sandbox(cfg, tmp_path):
    prov = hp.get_provider(cfg, "codex")
    r = req(tmp_path, model="gpt-5-codex", prompt="do it")
    inv = prov.invocation(r)
    exe = cfg["providers"]["codex"]["binary"]
    assert inv.argv[:9] == [exe, "exec", "--json", "--skip-git-repo-check", "--ignore-user-config",
                            "--sandbox", "workspace-write", "-m", "gpt-5-codex"]
    assert inv.output_name == "codex-output.jsonl"
    prompt = inv.argv[-1]
    assert "You are the BA." in prompt and "## Harness skills" in prompt and "do it" in prompt
    assert "network_access" not in inv.argv
    net = prov.invocation(req(tmp_path, network_allow=["localhost"])).argv
    assert net[-3:-1] == ["-c", "sandbox_workspace_write.network_access=true"]
    interactive = prov.invocation(req(tmp_path, interactive=True)).argv
    assert interactive[:5] == [exe, "--ignore-user-config", "--sandbox", "workspace-write", "-m"]


def test_role_and_skill_prompts_cover_all_agents(cfg):
    for path in sorted((PLUGIN_ROOT / "agents").glob("*.md")):
        assert hp.role_body(f"sdlc-harness:{path.stem}"), path.name
    index = hp.skills_index()
    for path in sorted((PLUGIN_ROOT / "skills").glob("*/SKILL.md")):
        assert path.parent.name in index, path.parent.name


def test_opencode_prepare_and_invocation(cfg, tmp_path, monkeypatch):
    xdg = tmp_path / "xdg"
    source = xdg / "opencode"
    source.mkdir(parents=True)
    (source / "opencode.jsonc").write_text(
        '{\n  // keep the provider settings\n  "model": "anthropic/claude-sonnet-4-5",\n'
        '  "plugins": ["./bad"],\n  "mcp": {"bad": {}},\n}\n')
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    prov = hp.get_provider(cfg, "opencode")
    r = req(tmp_path, model="anthropic/claude-sonnet-4-5")
    inv = prov.invocation(r)
    exe = cfg["providers"]["opencode"]["binary"]
    assert inv.argv == [exe, "run", "--standalone", "--format", "json", "--model",
                        "anthropic/claude-sonnet-4-5", "--agent", "harness-ba",
                        "--auto", "Run your step."]
    assert inv.output_name == "opencode-output.jsonl"
    root = Path(inv.env["XDG_CONFIG_HOME"])
    assert root.is_dir()
    conf = json.loads((root / "opencode" / "opencode.json").read_text())
    assert conf["model"] == "anthropic/claude-sonnet-4-5"
    assert conf["default_agent"] == "harness-ba"
    assert "plugins" not in conf and "mcp" not in conf
    agent_md = (root / "opencode" / "agents" / "harness-ba.md").read_text()
    assert "mode: primary" in agent_md and "You are the BA." in agent_md
    assert (root / "opencode" / "plugins" / "harness-guard.js").is_file()
    assert (root / "opencode" / "skills").is_dir()
    assert inv.env["HOME"] == str(root / "home")
    assert inv.env["XDG_DATA_HOME"] == str(root / "data")
    assert inv.env["HARNESS_HOME"] == str(PLUGIN_ROOT)
    assert inv.env["HARNESS_PYTHON"]
    prov.cleanup(r)
    assert not root.exists()
    interactive = prov.invocation(req(tmp_path, interactive=True))
    assert interactive.argv[:4] == [exe, "--standalone", "--auto", "--prompt"]
    assert "--model" not in interactive.argv and "--agent" not in interactive.argv
    new_root = Path(interactive.env["XDG_CONFIG_HOME"])
    assert new_root.is_dir()
    iconf = json.loads((new_root / "opencode" / "opencode.json").read_text())
    assert iconf["model"] == "model-1" and iconf["default_agent"] == "harness-ba"
    prov.cleanup(r)
    assert not new_root.exists()


def test_opencode_writes_a_default_config_without_user_settings(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "empty"))
    prov = hp.get_provider(cfg, "opencode")
    inv = prov.invocation(req(tmp_path))
    root = Path(inv.env["XDG_CONFIG_HOME"])
    conf = json.loads((root / "opencode" / "opencode.json").read_text())
    assert conf == {"$schema": "https://opencode.ai/config.json",
                    "model": "model-1", "default_agent": "harness-ba"}
    assert not (root / "data" / "opencode" / "auth.json").exists()
    prov.cleanup(req(tmp_path))


def test_opencode_copies_only_auth_into_the_isolated_data_dir(cfg, tmp_path, monkeypatch):
    xdg = tmp_path / "xdg"
    (xdg / "opencode").mkdir(parents=True)
    data = tmp_path / "data"
    (data / "opencode").mkdir(parents=True)
    (data / "opencode" / "auth.json").write_text('{"anthropic":{"type":"api","key":"k"}}')
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    prov = hp.get_provider(cfg, "opencode")
    inv = prov.invocation(req(tmp_path))
    root = Path(inv.env["XDG_CONFIG_HOME"])
    auth = root / "data" / "opencode" / "auth.json"
    assert auth.read_text() == '{"anthropic":{"type":"api","key":"k"}}'
    assert (auth.stat().st_mode & 0o777) == 0o600
    prov.cleanup(req(tmp_path))
    assert not root.exists()


def test_provider_output_lines_and_cost():
    claude = hp.get_provider(hc.load_config(), "claude")
    codex = hp.get_provider(hc.load_config(), "codex")
    opencode = hp.get_provider(hc.load_config(), "opencode")

    assert claude.usage_limit({"api_error": "usage_limit_reached",
                               "api_error_params": {"plan_limit_line": "no quota"}}) == "no quota"
    assert "agent finished" in claude.live_line({"type": "result", "subtype": "success",
                                                 "num_turns": 2, "total_cost_usd": 0.5})
    assert claude.cost([{"type": "result", "subtype": "success", "total_cost_usd": 0.12,
                         "usage": {"input_tokens": 100, "output_tokens": 50}}]) == {
        "tokens": 150, "cost": 0.12, "result": "success"}

    codex_recs = [
        {"type": "item.started", "item": {"type": "command_execution", "command": "pytest -q"}},
        {"type": "item.completed", "item": {"type": "command_execution", "exit_code": 0}},
        {"type": "turn.completed", "usage": {"input_tokens": 10, "cached_input_tokens": 5, "output_tokens": 2}},
    ]
    assert "pytest -q" in codex.live_line(codex_recs[0])
    assert codex.live_line(codex_recs[1]) is None
    assert codex.cost(codex_recs) == {"tokens": 17, "cost": None, "result": "completed"}
    assert codex.usage_limit({"type": "error", "message": "insufficient_quota: no credit"})
    assert codex.usage_limit({"type": "error", "message": "something else"}) is None

    oc_recs = [
        {"type": "message.part.updated", "properties": {"part": {
            "type": "tool", "tool": "shell", "state": {"status": "running", "input": {"command": "ls"}}}}},
        {"type": "message.part.updated", "properties": {"part": {
            "type": "step-finish", "tokens": {"input": 20, "output": 5, "cache": {"read": 3}}, "cost": 0.02}}},
        {"type": "session.error", "error": {"message": "usage limit reached"}},
    ]
    assert "shell" in opencode.live_line(oc_recs[0]) and "ls" in opencode.live_line(oc_recs[0])
    assert "agent finished" in opencode.live_line(oc_recs[1])
    assert opencode.cost(oc_recs) == {"tokens": 28, "cost": 0.02, "result": "completed"}
    assert opencode.usage_limit(oc_recs[2]) == "usage limit reached"


def test_opencode_guard_normalizes_v1_and_v2_tools():
    shell = guard.normalize({"provider": "opencode", "tool": "shell",
                             "tool_input": {"command": "git push"}})
    assert shell["tool_name"] == "Bash" and shell["tool_input"]["command"] == "git push"
    write = guard.normalize({"provider": "opencode", "tool": "write",
                             "tool_input": {"path": "specs/123/requirements.md", "content": "x"}})
    assert write["tool_name"] == "Write"
    assert write["tool_input"]["file_path"] == "specs/123/requirements.md"
    patch = guard.normalize({"provider": "opencode", "tool": "apply_patch", "tool_input": {
        "patchText": "*** Begin Patch\n*** Update File: specs/123/requirements.md\n*** Add File: specs/123/plan.md\n*** End Patch"}})
    assert patch["tool_name"] == "MultiEdit"
    assert patch["tool_input"]["paths"] == ["specs/123/requirements.md", "specs/123/plan.md"]
    fetch = guard.normalize({"provider": "opencode", "tool": "webfetch",
                             "tool_input": {"url": "https://example.com"}})
    assert fetch["tool_name"] == "WebFetch" and fetch["tool_input"]["url"] == "https://example.com"
    unknown = guard.normalize({"provider": "opencode", "tool": "some_new_tool",
                               "tool_input": {}})
    assert unknown["tool_name"] == "Unknown:some_new_tool"


def test_opencode_guard_denies_with_the_same_rules(cfg, tmp_path, monkeypatch):
    from harness.hooks import common

    audit = tmp_path / "audit"
    run = common.Run(role="dev", pbi=PBI, task="T-01", run_id="r1", audit_dir=audit,
                     specs_dir=tmp_path / "specs", code_dir=tmp_path / "code", cwd=tmp_path / "code")
    monkeypatch.setattr(guard.common, "current_run", lambda payload: run)
    monkeypatch.setattr(guard, "common", guard.common)   # same module
    monkeypatch.setattr(guard.common, "load_cfg", lambda r: cfg)
    monkeypatch.setattr(guard.common, "log", lambda *a, **k: None)
    denied = guard.decide_payload({"provider": "opencode", "tool": "shell",
                                   "tool_input": {"command": "git push origin HEAD"}})
    assert denied["decision"] == "deny" and "agents do not push" in denied["reason"]
    allowed = guard.decide_payload({"provider": "opencode", "tool": "shell",
                                    "tool_input": {"command": "git status"}})
    assert allowed == {"decision": "allow"}
    unknown = guard.decide_payload({"provider": "opencode", "tool": "mystery", "tool_input": {}})
    assert unknown["decision"] == "deny"


def test_output_name_and_cost_follow_the_run_provider(cfg, tmp_path):
    audit = tmp_path / "audit"
    audit.mkdir()
    (audit / "runner.json").write_text(json.dumps({"provider": "codex"}))
    (audit / "codex-output.jsonl").write_text(json.dumps(
        {"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 4}}) + "\n")
    step = rs.Step(cfg=cfg, role="requirements", pbi=PBI, task=None, pr_number=None,
                   specs_dir=tmp_path, code_dir=None, audit_dir=audit)
    assert rs.output_name(step) == "codex-output.jsonl"
    assert rs.record_cost(step) == {"tokens": 14, "cost": None}


def test_harness_version_and_plugin_version_match(cfg):
    assert (PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text().count(
        f'"version": "{cfg["harness_version"]}"') == 1


def test_orchestrate_chat_dry_run_uses_the_selected_provider(specs_repo, tmp_path, capsys):
    exe = tmp_path / "codex"
    exe.write_text("#!/bin/sh\nexit 0\n")
    (specs_repo / "harness-overrides.yaml").write_text(
        "providers:\n  codex:\n    binary: " + json.dumps(str(exe)) + "\n")
    cfg = hc.load_config(specs_repo)
    model = hp.model_for(cfg, "orchestrator", "codex")
    assert runner.main(["orchestrate", "--pbi", PBI, "--repo", str(specs_repo),
                        "--chat", "--provider", "codex", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert f"{exe} --ignore-user-config --sandbox workspace-write -m {model}" in out
    assert "Continue PBI 123. Use the orchestrate skill." in out


def test_orchestrate_chat_prepares_opencode_env_and_cleans_up(specs_repo, tmp_path):
    seen = tmp_path / "seen.json"
    fake = tmp_path / "opencode"
    fake.write_text(f"""#!{sys.executable}
import json, os, pathlib, sys
root = pathlib.Path(os.environ["XDG_CONFIG_HOME"])
conf = json.loads((root / "opencode" / "opencode.json").read_text())
data = {{
    "argv": sys.argv[1:],
    "cwd": os.getcwd(),
    "xdg": str(root),
    "model": conf.get("model"),
    "agent": conf.get("default_agent"),
    "agent_file": (root / "opencode" / "agents" / "harness-orchestrator.md").is_file(),
    "plugin": (root / "opencode" / "plugins" / "harness-guard.js").is_file(),
    "home": os.environ.get("HOME"),
    "python": os.environ.get("HARNESS_PYTHON"),
    "harness_home": os.environ.get("HARNESS_HOME"),
    "provider": os.environ.get("HARNESS_PROVIDER"),
}}
pathlib.Path({str(seen)!r}).write_text(json.dumps(data))
sys.exit(7)
""")
    fake.chmod(0o755)
    (specs_repo / "harness-overrides.yaml").write_text(
        "provider: claude\nproviders:\n  opencode:\n    binary: " + json.dumps(str(fake)) + "\n")
    cfg = hc.load_config(specs_repo)
    model = hp.model_for(cfg, "orchestrator", "opencode")
    assert runner.main(["orchestrate", "--pbi", PBI, "--repo", str(specs_repo),
                        "--chat", "--provider", "opencode"]) == 7
    data = json.loads(seen.read_text())
    assert data["argv"] == ["--standalone", "--auto", "--prompt",
                            f"Continue PBI {PBI}. Use the orchestrate skill."]
    assert data["cwd"] == str(specs_repo.resolve())
    assert data["model"] == model and data["agent"] == "harness-orchestrator"
    assert data["agent_file"] and data["plugin"] and data["python"]
    assert data["harness_home"] == str(PLUGIN_ROOT) and data["provider"] == "opencode"
    assert data["home"] == str(Path(data["xdg"]) / "home")
    assert not Path(data["xdg"]).exists()
