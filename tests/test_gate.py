"""Entry gate E1-E8 (offline) and CLI parity: the same code runs locally and in CI."""
import json
import subprocess
import sys

from harness import frontmatter as fm
from harness.gates import ops
from tests.conftest import PBI, ROOT, git

GATE = [sys.executable, str(ROOT / "harness" / "gates" / "gate.py")]


def entry(repo, role, *extra):
    proc = subprocess.run(GATE + ["entry", "--role", role, "--pbi", PBI, "--repo", str(repo),
                                  "--offline", "--json", *extra], capture_output=True, text=True)
    return proc.returncode, (json.loads(proc.stdout) if proc.stdout.strip() else proc.stderr)


def status(report, check_id):
    return next(c for c in report["checks"] if c["id"] == check_id)


def test_ready_offline_is_partial_never_pass(specs_repo, merge_role):
    merge_role(specs_repo, "product")
    code, rep = entry(specs_repo, "requirements")
    assert code == 0
    assert rep["result"] == "PASS (partial)"
    for cid in ("E3", "E8"):
        assert status(rep, cid)["status"] == "SKIPPED"
    for cid in ("E1", "E2", "E4", "E5", "E6", "E7"):
        assert status(rep, cid)["status"] == "PASS"


def test_missing_input_blocks(specs_repo):
    code, rep = entry(specs_repo, "solution")
    assert code == 1
    assert rep["result"] == "NOT READY"
    assert status(rep, "E1")["status"] == "FAIL"
    assert "requirements.md" in status(rep, "E1")["detail"]


def test_stale_input_blocks(specs_repo, merge_role):
    merge_role(specs_repo, "product")
    merge_role(specs_repo, "requirements")
    # product.md changes after requirements.md was built from it.
    p = specs_repo / "specs" / PBI / "product.md"
    p.write_text(p.read_text().replace("Fewer account takeovers.",
                                       "Fewer account takeovers and fewer support calls."))
    git(specs_repo, "commit", "-qam", "docs(specs): change product")
    code, rep = entry(specs_repo, "solution")
    assert code == 1
    e5 = status(rep, "E5")
    assert e5["status"] == "FAIL" and "older product.md" in e5["detail"]


def test_draft_and_undecided_question_block(specs_repo, merge_role):
    merge_role(specs_repo, "product")
    p = specs_repo / "specs" / PBI / "product.md"
    p.write_text(fm.update(p.read_text(), status="draft", decisions={}))
    git(specs_repo, "commit", "-qam", "docs(specs): draft")
    code, rep = entry(specs_repo, "requirements")
    assert code == 1
    assert "status=draft" in status(rep, "E2")["detail"]
    assert "Q1 has no decision" in status(rep, "E4")["detail"]


def test_trace_gate_e6(specs_repo, merge_role):
    for r in ("product", "requirements", "solution"):
        merge_role(specs_repo, r)
    merge_role(specs_repo, "plan", edit=lambda d: (d / "plan.md").write_text(
        (d / "plan.md").read_text().replace("| REQ-02 | T-02 | S |", "| REQ-01 | T-02 | S |")))
    code, rep = entry(specs_repo, "test-spec")
    assert code == 1
    assert "REQ-02 not in plan.md" in status(rep, "E6")["detail"]


def test_dev_needs_task_join(specs_repo, merge_role):
    for r in ("product", "requirements", "solution", "plan", "test-spec"):
        merge_role(specs_repo, r)
    code, rep = entry(specs_repo, "implement")
    assert code == 1 and "--task" in status(rep, "E7")["detail"]
    code, rep = entry(specs_repo, "implement", "--task", "T-01")
    assert code == 0 and status(rep, "E7")["status"] == "PASS"
    code, rep = entry(specs_repo, "implement", "--task", "T-02")   # depends on T-01: needs GitHub
    assert code == 0 and status(rep, "E7")["status"] == "SKIPPED"
    code, rep = entry(specs_repo, "implement", "--task", "T-09")
    assert code == 1 and "T-09 is not a task" in status(rep, "E7")["detail"]


def test_qe2_join_needs_github(specs_repo, merge_role):
    for r in ("product", "requirements", "solution", "plan", "test-spec"):
        merge_role(specs_repo, r)
    code, rep = entry(specs_repo, "quality")
    assert code == 0 and rep["result"] == "PASS (partial)"
    assert status(rep, "E7")["status"] == "SKIPPED"


def test_human_table_output(specs_repo):
    proc = subprocess.run(GATE + ["entry", "--role", "solution", "--pbi", PBI, "--repo", str(specs_repo),
                                  "--offline"], capture_output=True, text=True)
    assert proc.returncode == 1
    assert "result: NOT READY" in proc.stdout
    assert "E1 inputs exist" in proc.stdout


def test_usage_error_exit_2(specs_repo):
    proc = subprocess.run(GATE + ["entry", "--role", "nope", "--pbi", PBI, "--repo", str(specs_repo),
                                  "--offline"], capture_output=True, text=True)
    assert proc.returncode == 2


def test_audit_dir_gets_gate_json_and_event(specs_repo, tmp_path):
    audit = tmp_path / "audit" / "run1"
    code, _ = entry(specs_repo, "solution", "--audit-dir", str(audit))
    assert code == 1
    assert json.loads((audit / "gate.json").read_text())["result"] == "NOT READY"
    ev = json.loads((audit / "events.jsonl").read_text().splitlines()[0])
    assert ev["event"] == "entry_blocked" and ev["failed"] == ["E1"]


def test_stale_propagation_follows_upstream(specs_repo, merge_role, cfg):
    for r in ("product", "requirements", "solution", "plan"):
        merge_role(specs_repo, r)
    p = specs_repo / "specs" / PBI / "requirements.md"
    p.write_text(p.read_text().replace("Only failed logins in a row count.",
                                       "Only failed logins in a row count here."))
    git(specs_repo, "commit", "-qam", "docs(specs): change requirements")
    result = ops.stale(cfg, specs_repo, PBI, "main", write=True)
    assert result == ["adr/ADR-01.md", "plan.md", "solution.md"]
    assert fm.parse((specs_repo / "specs" / PBI / "plan.md").read_text())["status"] == "stale"


def test_next_roles(specs_repo, merge_role, cfg):
    for r in ("product", "requirements", "solution", "plan"):
        merge_role(specs_repo, r)
    nxt = ops.next_roles(cfg, specs_repo, PBI, "main", [f"specs/{PBI}/plan.md"])
    assert [n["role"] for n in nxt] == ["test-spec", "implement", "implement", "implement", "quality"]
    assert [n["task"] for n in nxt if n["role"] == "implement"] == ["T-01", "T-02", "T-03"]


def test_scope_p1(specs_repo, merge_role, cfg):
    merge_role(specs_repo, "product")
    git(specs_repo, "checkout", "-q", "-b", "spec/123/requirements")
    merge_role(specs_repo, "requirements")
    assert ops.scope(cfg, "requirements", PBI, specs_repo, "main") == []
    (specs_repo / "specs" / PBI / "product.md").write_text("changed\n")
    git(specs_repo, "commit", "-qam", "docs: unrelated edit")
    assert ops.scope(cfg, "requirements", PBI, specs_repo, "main") == [f"specs/{PBI}/product.md"]


def test_stamp_writes_upstream_shas(specs_repo, merge_role):
    merge_role(specs_repo, "product")
    merge_role(specs_repo, "requirements")
    front = fm.parse((specs_repo / "specs" / PBI / "requirements.md").read_text())
    want = git(specs_repo, "rev-parse", f"HEAD~1:specs/{PBI}/product.md").strip()
    assert front["upstream"] == {"product.md": want}
    assert front["artifact"] == "requirements" and front["status"] == "approved"
    product = fm.parse((specs_repo / "specs" / PBI / "product.md").read_text())
    assert product["decisions"] == {"Q1": "A (default)"}


def test_ci_specs_pr(specs_repo, merge_role, tmp_path):
    merge_role(specs_repo, "product")
    git(specs_repo, "checkout", "-q", "-b", "spec/123/requirements")
    merge_role(specs_repo, "requirements")
    body = tmp_path / "body.md"
    body.write_text((ROOT / "tests/fixtures/specs/123/pr-description.md").read_text())
    args = ["ci", "--kind", "specs", "--repo", str(specs_repo), "--base", "main",
            "--branch", "spec/123/requirements", "--pr-body-file", str(body)]
    proc = subprocess.run(GATE + args, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # A draft and an out-of-scope change both fail the PR.
    p = specs_repo / "specs" / PBI / "requirements.md"
    p.write_text(fm.update(p.read_text(), status="draft"))
    (specs_repo / "specs" / PBI / "product.md").write_text("changed\n")
    git(specs_repo, "commit", "-qam", "docs: more")
    proc = subprocess.run(GATE + args, capture_output=True, text=True)
    assert proc.returncode == 1
    assert "status is draft" in proc.stdout and "may not change specs/123/product.md" in proc.stdout


def test_ci_code_pr_reads_config_from_the_specs_repo(specs_repo, tmp_path):
    """G33: a code PR runs in the code repo, with the config and specs of the specs repo."""
    code = tmp_path / "code"
    code.mkdir()
    git(code, "init", "-q", "-b", "develop")
    (code / "README.md").write_text("code\n")
    # G34: the code repo owns its commands; `repos` is not a code-owned key and is ignored
    (code / "harness-overrides.yaml").write_text(
        "commands:\n  lint:\n    - 'true'\n  tests:\n    - 'true'\nrepos:\n  specs: evil/specs\n")
    git(code, "add", ".")
    git(code, "commit", "-q", "-m", "chore: init")
    git(code, "checkout", "-q", "-b", "chore/readme")
    (code / "README.md").write_text("code, more\n")
    git(code, "commit", "-qam", "docs: readme")
    args = ["ci", "--kind", "code", "--repo", str(specs_repo), "--code-repo", str(code),
            "--base", "develop", "--branch", "chore/readme", "--event", "pull_request"]
    proc = subprocess.run(GATE + args, capture_output=True, text=True)
    # The config loaded from the specs repo, and lint and tests are the code repo's own commands.
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_exit_stamp_writes_the_harness_front_matter_first(specs_repo, merge_role):
    """G40: an agent's self-check failed on front matter only the harness writes."""
    from tests.conftest import FIXTURES
    merge_role(specs_repo, "product")
    dst = specs_repo / "specs" / PBI / "requirements.md"
    text = (FIXTURES / "requirements.md").read_text()
    dst.write_text(fm.split(text)[1] if text.startswith("---") else text)   # as the agent writes it

    def exit_gate(*extra):
        return subprocess.run(GATE + ["exit", "--role", "requirements", "--pbi", PBI, "--repo", str(specs_repo), *extra],
                              capture_output=True, text=True)
    plain = exit_gate()
    assert plain.returncode != 0 and "[error] frontmatter:" in plain.stdout
    stamped = exit_gate("--stamp")
    assert "frontmatter:" not in stamped.stdout, stamped.stdout
    assert fm.parse(dst.read_text())["artifact"] == "requirements"
