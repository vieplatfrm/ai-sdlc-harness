import gzip
import json

import pytest
import yaml

from harness.audit import check_append_only, publish
from harness.audit import log as alog
from tests.conftest import git


def test_hash_chain_valid_and_tamper_detected(tmp_path):
    run = tmp_path / "run1"
    alog.init_run(run, role="solution", pbi_id="123", harness_version="1.1.0")
    for i in range(3):
        alog.append(run, {"event": "tool_call", "tool": f"T{i}"})
    ok, n, msg, final = alog.verify(run)
    assert ok and n == 3 and len(final) == 64
    lines = (run / "events.jsonl").read_text().splitlines()
    first = json.loads(lines[0])
    assert first["prev_hash"] == alog.GENESIS and first["role"] == "solution" and first["pbi_id"] == "123"
    for field in alog.FIELDS:
        assert field in first
    # Remove the middle line: the chain breaks.
    (run / "events.jsonl").write_text("\n".join([lines[0], lines[2]]) + "\n")
    ok, _, msg, _ = alog.verify(run)
    assert not ok and "chain broken" in msg


def test_secrets_are_masked(tmp_path, monkeypatch):
    monkeypatch.setenv("MY_API_TOKEN", "supersecretvalue123")
    run = tmp_path / "run2"
    rec = alog.append(run, {"event": "prompt", "result": "token ghp_" + "a" * 36 +
                            " and supersecretvalue123 and -----BEGIN RSA PRIVATE KEY-----\nabc\n"
                            "-----END RSA PRIVATE KEY-----"})
    text = (run / "events.jsonl").read_text()
    assert "ghp_" not in text and "supersecretvalue123" not in text and "abc" not in rec["result"]
    assert rec["result"].count("***") == 3


def _make_run(root, name, events, gate=None, transcript=True):
    run = root / name
    alog.init_run(run, run_id=name, role="solution", pbi_id="123", harness_version="1.1.0")
    if gate:
        (run / "gate.json").write_text(json.dumps(gate))
    for e in events:
        alog.append(run, e)
    if transcript:
        (run / "transcript.jsonl").write_text('{"type": "user"}\n')
    return run


def test_blocked_and_failed_runs_produce_complete_audit_folders(tmp_path):
    """Phase 1 exit check: a blocked run and a failed run each give a complete folder."""
    blocked = _make_run(tmp_path, "run-blocked",
                        [{"event": "entry_blocked", "result": "NOT READY"}],
                        gate={"result": "NOT READY"}, transcript=False)
    failed = _make_run(tmp_path, "run-failed",
                       [{"event": "session_start"}, {"event": "validator_failed", "tries": 1},
                        {"event": "needs_human", "result": "needs_human", "cost": 0.5}],
                       gate={"result": "READY"})
    out = tmp_path / "staged"
    for run, files in ((blocked, {"events.jsonl", "gate.json", "meta.yaml"}),
                       (failed, {"events.jsonl", "gate.json", "meta.yaml", "transcript.jsonl.gz"})):
        assert publish.main([str(run), "--dry-run", "--out", str(out)]) == 0
        dest = next(out.glob(f"runs/*/*/*/pbi-123/{run.name}"))
        assert {p.name for p in dest.iterdir()} == files
        meta = yaml.safe_load((dest / "meta.yaml").read_text())
        assert meta["chain_valid"] is True and meta["harness_version"] == "1.1.0"
    meta = yaml.safe_load(next(out.glob("runs/*/*/*/pbi-123/run-failed/meta.yaml")).read_text())
    assert meta["outcome"] == "needs_human" and meta["cost"] == 0.5
    with gzip.open(next(out.glob("runs/*/*/*/pbi-123/run-failed/transcript.jsonl.gz"))) as fh:
        assert fh.read() == b'{"type": "user"}\n'


def test_publish_never_overwrites(tmp_path):
    run = _make_run(tmp_path, "run-x", [{"event": "x"}])
    out = tmp_path / "staged"
    publish.stage(run, {}, out)
    with pytest.raises(FileExistsError):
        publish.stage(run, {}, out)


def test_broken_chain_is_published_with_flag(tmp_path):
    run = _make_run(tmp_path, "run-bad", [{"event": "a"}, {"event": "b"}])
    lines = (run / "events.jsonl").read_text().splitlines()
    (run / "events.jsonl").write_text(lines[1] + "\n")
    out = tmp_path / "staged"
    assert publish.main([str(run), "--dry-run", "--out", str(out)]) == 1
    meta = yaml.safe_load(next(out.glob("runs/*/*/*/pbi-123/run-bad/meta.yaml")).read_text())
    assert meta["chain_valid"] is False


def test_append_only_check(tmp_path):
    repo = tmp_path / "audit"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "runs").mkdir()
    (repo / "runs" / "a.json").write_text("1")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "a")
    base = git(repo, "rev-parse", "HEAD").strip()
    (repo / "runs" / "b.json").write_text("2")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "b")
    assert check_append_only.problems(str(repo), base, "HEAD") == []
    (repo / "runs" / "a.json").write_text("changed")
    git(repo, "commit", "-qam", "c")
    assert any(p.startswith("M runs/a.json") for p in check_append_only.problems(str(repo), base, "HEAD"))
