import datetime as dt
import shutil

import pytest

from harness import config as hc
from harness import validators as v
from harness.gates import ops
from tests.conftest import FIXTURES, PBI, git, write_diagrams


def errors(findings):
    return [str(f) for f in findings if f.severity == v.ERROR]


@pytest.mark.parametrize("role", ["requirements", "plan", "adr", "test-spec"])
def test_dummy_spec_passes_every_validator(specs_repo, merge_role, cfg, role):
    """Phase 1 exit check: one dummy spec passes every validator."""
    order = ["requirements", "plan", "adr", "test-spec"]
    for r in order[: order.index(role) + 1]:
        merge_role(specs_repo, r)
    reports = ops.exit_gate(cfg, role, PBI, specs_repo, today=dt.date(2030, 1, 1))
    assert reports, "no outputs checked"
    bad = {r.path: errors(r.findings) for r in reports if not r.ok}
    assert bad == {}
    warnings = [str(f) for r in reports for f in r.findings]
    assert warnings == []


def test_quality_report_passes(specs_repo, merge_role, cfg):
    for r in ["requirements", "plan", "adr", "test-spec", "quality"]:
        merge_role(specs_repo, r)
    reports = ops.exit_gate(cfg, "quality", PBI, specs_repo, today=dt.date(2030, 1, 1))
    assert all(r.ok for r in reports), [errors(r.findings) for r in reports]


def ctx_for(cfg, text, template, tmp_path=None, name="artifact.md"):
    path = None
    if tmp_path is not None:
        path = tmp_path / name
        path.write_text(text)
    return v.Context(cfg=cfg, path=path, text=text, template=template, pbi=PBI,
                     today=dt.date(2030, 1, 1))


def test_missing_output_fails(specs_repo, cfg):
    reports = ops.exit_gate(cfg, "requirements", PBI, specs_repo)
    assert reports and not reports[0].ok
    assert "required output is missing" in str(reports[0].findings[0])


def test_question_needs_two_options_and_default(cfg):
    text = (FIXTURES / "requirements.md").read_text()
    text = text.replace("| B. Lock until support resets it | Safest | Many support calls |\n", "")
    text = text.replace("Default used: A\n", "")
    found = errors(v.run(["questions"], ctx_for(cfg, text, "requirements")))
    assert any("1 option(s)" in f for f in found)
    assert any("no 'Default used" in f for f in found)


def test_missing_template_section_and_placeholder(cfg):
    text = (FIXTURES / "requirements.md").read_text().replace("## Value\n", "## Worth\n")
    text = text.replace("Fewer account takeovers.", "{{value}}")
    found = errors(v.run(["template"], ctx_for(cfg, text, "requirements")))
    assert any("missing section '## Value'" in f for f in found)
    assert any("placeholder" in f for f in found)


def test_na_not_allowed_for_required_section(cfg):
    text = (FIXTURES / "requirements.md").read_text()
    start = text.index("## Problem\n") + len("## Problem\n")
    end = text.index("## Value")
    text = text[:start] + "N/A: no problem.\n\n" + text[end:]
    assert any("cannot be N/A" in f for f in errors(v.run(["template"], ctx_for(cfg, text, "requirements"))))


def test_ste_long_sentence_and_banned_word(cfg):
    long = " ".join(["word"] * 30) + "."
    text = f"## Summary\nWe utilize the cache.\n\n## Problem\n{long}\n"
    found = errors(v.run(["ste"], ctx_for(cfg, text, "requirements")))
    assert any("'utilize'" in f for f in found)
    assert any("30 words" in f for f in found)


def test_ste_procedure_limit_is_stricter(cfg):
    item = " ".join(["word"] * 22) + "."
    text = f"## Summary\n1. {item}\n\n- {item}\n"
    found = errors(v.run(["ste"], ctx_for(cfg, text, "requirements")))
    assert len(found) == 1 and "(procedure)" in found[0]


def test_ste_ignores_code_and_tables(cfg):
    text = "## Summary\nShort.\n\n```\n" + " ".join(["x"] * 50) + "\n```\n| " + " ".join(["y"] * 50) + " |\n"
    assert errors(v.run(["ste"], ctx_for(cfg, text, "requirements"))) == []


def test_budget_warns_first_then_fails(cfg):
    text = "## Summary\n1\n2\n3\n4\n"
    early = v.Context(cfg=cfg, text=text, template="requirements", today=dt.date(2026, 12, 1))
    late = v.Context(cfg=cfg, text=text, template="requirements", today=dt.date(2026, 12, 12))
    assert [f.severity for f in v.run(["budget"], early)] == [v.WARN]
    assert [f.severity for f in v.run(["budget"], late)] == [v.ERROR]


def test_budget_summary_first(cfg):
    found = v.run(["budget"], ctx_for(cfg, "## Problem\nx\n## Summary\ny\n", "requirements"))
    assert any("first section must be '## Summary'" in str(f) for f in found)


def test_gherkin_scenario_without_req_tag(cfg):
    text = (FIXTURES / "requirements.md").read_text().replace("  @REQ-02\n", "")
    found = errors(v.run(["gherkin"], ctx_for(cfg, text, "requirements")))
    assert any("no @REQ-nn tag" in f for f in found)
    assert any("REQ-02 has no scenario" in f for f in found)


def test_iso29148_vague_word_and_two_statements(cfg):
    text = (FIXTURES / "requirements.md").read_text().replace(
        "The system shall show the unlock time",
        "The system shall quickly show the unlock time and shall log it")
    found = errors(v.run(["iso29148"], ctx_for(cfg, text, "requirements")))
    assert any("vague word 'quickly'" in f for f in found)
    assert any("2 statements" in f for f in found)


def test_iso25010_needs_measurable_target(cfg):
    text = (FIXTURES / "requirements.md").read_text().replace(
        "| Reliability | The lock state stays after 1 server restart |", "| Reliability | High |")
    found = errors(v.run(["iso25010"], ctx_for(cfg, text, "requirements")))
    assert any("'Reliability' has no measurable target" in f for f in found)


def test_asvs_version_must_match(cfg):
    text = (FIXTURES.parent / "_project" / "architecture.md").read_text().replace("v5.0.0-6.3.1", "v4.0.3-2.2.1")
    found = errors(v.run(["asvs"], ctx_for(cfg, text, "project-architecture")))
    assert any("version 4.0.3" in f for f in found)


def test_views_need_diagram_or_na(cfg):
    text = (FIXTURES.parent / "_project" / "architecture.md").read_text().replace(
        "![Logical view](diagrams/sa-logical.svg)\n", "")
    found = errors(v.run(["views"], ctx_for(cfg, text, "project-architecture")))
    assert any("'Logical view' has no diagram" in f for f in found)


def test_mermaid_fails_and_old_svg_fails(tmp_path, cfg):
    write_diagrams(tmp_path, ("sa-logical",))
    (tmp_path / "diagrams" / "sa-logical.excalidraw").write_text('{"changed": true}')
    text = ("## Summary\nx\n\n```mermaid\ngraph TD\n```\n\n"
            "![L](diagrams/sa-logical.svg)\n![M](diagrams/missing.svg)\n")
    found = errors(v.run(["diagrams"], ctx_for(cfg, text, "project-architecture", tmp_path)))
    assert any("Mermaid" in f for f in found)
    assert any("older than sa-logical.excalidraw" in f for f in found)
    assert any("missing.svg" in f for f in found)


def test_trace_task_without_req(cfg):
    text = (FIXTURES / "plan.md").read_text().replace("| REQ-02 | T-02 | S |", "| none | T-02 | S |")
    found = errors(v.run(["trace"], ctx_for(cfg, text, "plan")))
    assert found == ["[error] trace: T-03 does not reference any of REQ-nn"]


def test_quality_report_must_cover_every_req(tmp_path, cfg):
    shutil.copyfile(FIXTURES / "requirements.md", tmp_path / "requirements.md")
    text = (FIXTURES / "quality-report.md").read_text().replace("| REQ-03 | TC-04 | pass | CI run 1 |\n", "")
    found = errors(v.run(["trace"], ctx_for(cfg, text, "quality-report", tmp_path, "quality-report.md")))
    assert any("no verdict for REQ-03" in f for f in found)


def test_pr_description_valid(cfg):
    text = (FIXTURES / "pr-description.md").read_text()
    assert errors(v.run(["pr"], ctx_for(cfg, text, None))) == []


QUESTIONS = "".join(
    f"### Q{n}. Question {n}?\nWhy it matters: scope.\n\n| Option | Result | Cost |\n|---|---|---|\n"
    f"| A. First | Simple | Low |\n| B. Second | Flexible | More work |\n\nDefault used: A\n"
    f"Reviewer action: choose A or B\n\n" for n in range(1, 7))


def test_pr_budget_does_not_count_the_decisions(cfg):
    """G27: copying the open questions in full must not break the PR line budget."""
    text = (FIXTURES / "pr-description.md").read_text()
    head, _, rest = text.partition("## Decisions for you")
    _, _, after = rest.partition("\n## ")
    text = f"{head}## Decisions for you\n{QUESTIONS}## {after}"
    assert len([ln for ln in text.splitlines() if ln.strip()]) > 40
    assert not [f for f in v.run(["pr"], ctx_for(cfg, text, None)) if "budget" in f.message]
    assert errors(v.run(["pr"], ctx_for(cfg, text, None))) == []


def test_question_options_without_table_header():
    from harness import markdown as md
    text = "### Q1. Which data?\n| A. Full | Rich | Low |\n| B. Short | Small | Less |\nDefault used: A\n"
    [q] = md.questions(text)
    assert q.options == ["A", "B"] and q.default == "A"


def test_pr_description_rejects_file_list_and_missing_intent(cfg):
    text = (FIXTURES / "pr-description.md").read_text()
    text = text.replace("## Intent", "## Purpose")
    text += "\nChanged: src/a.cs src/b.cs src/c.cs src/d.cs src/e.cs src/f.cs\n"
    found = errors(v.run(["pr"], ctx_for(cfg, text, None)))
    assert any("missing heading '## Intent'" in f for f in found)
    assert any("file paths listed" in f for f in found)


def test_commit_message_rules(cfg):
    from harness.validators.code import check_commit_message
    assert check_commit_message("feat(auth): lock account\n\nRefs: REQ-01, T-01\n", cfg) == []
    probs = check_commit_message("Added lock\nmore text", cfg)
    assert any("Conventional Commit" in p for p in probs)
    assert any("line 2 must be blank" in p for p in probs)
    assert any("Refs:" in p for p in probs)


def test_commits_validator_on_repo(tmp_path, cfg):
    repo = tmp_path / "code"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "develop")
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "chore: init")
    git(repo, "checkout", "-q", "-b", "feature/123-T-01")
    (repo / "b.txt").write_text("b\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "feat(auth): add lock\n\nRefs: REQ-01, T-01")
    ctx = v.Context(cfg=cfg, code_repo=repo, base="develop", pbi="123", task="T-01")
    assert errors(v.run(["commits"], ctx)) == []
    # G48: the Stop hook passes head="HEAD"; the branch is the checked-out one, not "HEAD"
    at_head = v.Context(cfg=cfg, code_repo=repo, base="develop", head="HEAD", pbi="123", task="T-01")
    assert errors(v.run(["commits"], at_head)) == []
    # G48 in CI: a detached merge commit; the workflow gives the PR branch (--branch)
    git(repo, "checkout", "-q", "--detach")
    assert any("not 'HEAD'" in f for f in errors(v.run(["commits"], at_head)))
    in_ci = v.Context(cfg=cfg, code_repo=repo, base="develop", head="HEAD", branch="feature/123-T-01",
                      pbi="123", task="T-01")
    assert errors(v.run(["commits"], in_ci)) == []
    git(repo, "checkout", "-q", "feature/123-T-01")
    (repo / "c.txt").write_text("c\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "wip")
    assert any("Conventional Commit" in f for f in errors(v.run(["commits"], ctx)))


def test_front_matter_is_written_in_the_prettier_form():
    """G47: the stamp wrote `- Summary` at column 0, single quotes and no blank line after `---`;
    the code repo's `prettier --check .` then failed on every try (dev run 20261130T180732Z)."""
    from harness import frontmatter as fm
    text = fm.dump({"decisions": {"Q1": "B (reviewer ann, PR #21)"}, "no_na": ["Summary"]}, "# Notes\n")
    assert text == ('---\ndecisions:\n  Q1: "B (reviewer ann, PR #21)"\nno_na:\n  - Summary\n---\n\n'
                    "# Notes\n")
    assert fm.dump(*fm.split(text)) == text   # a restamp does not change it
    assert fm.parse(text)["decisions"]["Q1"] == "B (reviewer ann, PR #21)"


def test_commit_size_does_not_count_lock_files(cfg):
    """G51: adding c8 changed 601 lines, almost all in package-lock.json (ai-sdlc-code1#17)."""
    from harness.validators.code import numstat_size
    numstat = "20\t1\tsrc/a.js\n580\t0\tpackage-lock.json\n1\t0\tpackage.json\n"
    assert numstat_size(numstat, cfg) == (22, 2)
    assert numstat_size(numstat, None) == (602, 3)
    assert numstat_size("3\t0\tvendor/yarn.lock\n", cfg) == (0, 0)


# ---------------------------------------------------------------- deploy and demo steps

def _front(text, **kw):
    """The fixtures have no front matter (the harness stamps it): add the keys that the checks read."""
    body = "\n".join(f"{k}: {v}" for k, v in kw.items())
    return f"---\n{body}\n---\n" + text


def test_demo_report_findings_agree_with_the_front_matter(tmp_path, cfg):
    shutil.copyfile(FIXTURES / "requirements.md", tmp_path / "requirements.md")
    text = (FIXTURES / "demo.md").read_text()
    assert errors(v.run(["findings"], ctx_for(cfg, _front(text, open_findings=2), "demo-report", tmp_path, "demo.md"))) == []
    found = errors(v.run(["findings"], ctx_for(cfg, _front(text, open_findings=1), "demo-report", tmp_path, "demo.md")))
    assert any("open_findings is 1, the Findings table has 2 open" in f for f in found)
    found = errors(v.run(["findings"], ctx_for(cfg, text, "demo-report", tmp_path, "demo.md")))
    assert any("open_findings" in f for f in found)


def test_demo_findings_are_typed_and_tied_to_a_req(tmp_path, cfg):
    shutil.copyfile(FIXTURES / "requirements.md", tmp_path / "requirements.md")
    text = (FIXTURES / "demo.md").read_text()
    bad = text.replace("| bug | REQ-03 |", "| defect | REQ-09 |").replace("| major |", "| huge |")
    found = errors(v.run(["findings"], ctx_for(cfg, _front(bad, open_findings=2), "demo-report", tmp_path, "demo.md")))
    assert any("kind 'defect'" in f for f in found) and any("REQ-09 is not a REQ" in f for f in found)
    assert any("severity 'huge'" in f for f in found)
    bug_new = text.replace("| bug | REQ-03 |", "| bug | new |")
    found = errors(v.run(["findings"], ctx_for(cfg, _front(bug_new, open_findings=2), "demo-report", tmp_path, "demo.md")))
    assert any("a bug names the REQ it breaks" in f for f in found)


def test_demo_verdict_must_match_the_open_findings(tmp_path, cfg):
    shutil.copyfile(FIXTURES / "requirements.md", tmp_path / "requirements.md")
    text = (FIXTURES / "demo.md").read_text().replace("## Verdict\nREWORK", "## Verdict\nACCEPTED")
    found = errors(v.run(["findings"], ctx_for(cfg, _front(text, open_findings=2), "demo-report", tmp_path, "demo.md")))
    assert any("ACCEPTED but 2 finding(s) are open" in f for f in found)
    closed = (FIXTURES / "demo.md").read_text().replace("| open |", "| closed |")
    found = errors(v.run(["findings"], ctx_for(cfg, _front(closed, open_findings=0), "demo-report", tmp_path, "demo.md")))
    assert any("REWORK but no finding is open" in f for f in found)


def test_demo_report_must_cover_every_req(tmp_path, cfg):
    shutil.copyfile(FIXTURES / "requirements.md", tmp_path / "requirements.md")
    text = (FIXTURES / "demo.md").read_text().replace("| REQ-02 | Support resets the lock | pass | The reset button opened the account. |\n", "")
    found = errors(v.run(["trace"], ctx_for(cfg, text, "demo-report", tmp_path, "demo.md")))
    assert any("no verdict for REQ-02" in f for f in found)


def _code_repo_with_notes(tmp_path, rows):
    notes = tmp_path / "code" / "docs" / "dev-notes"
    notes.mkdir(parents=True)
    table = "## Deployment requests\n| ID | Kind | Name | Environments | Purpose |\n|---|---|---|---|---|\n" + rows
    (notes / f"{PBI}-T-01.md").write_text(table + "\n")
    return tmp_path / "code"


def test_every_deployment_request_of_the_dev_notes_needs_a_row_in_deployment(tmp_path, cfg):
    code = _code_repo_with_notes(tmp_path, "| T-01.1 | config | LOCK_THRESHOLD | staging | limit |\n"
                                           "| T-01.2 | secret | SMTP_PASSWORD | staging | mail |\n")
    ctx = ctx_for(cfg, (FIXTURES / "deployment.md").read_text(), "deployment")
    ctx.code_repo = code
    found = errors(v.run(["deploy_requests"], ctx))
    assert found == ["[error] deploy_requests: T-01.2 (secret SMTP_PASSWORD) is in the dev notes and has no row in Deployment requests"]


def test_a_deployment_request_has_a_known_status_and_evidence(tmp_path, cfg):
    code = _code_repo_with_notes(tmp_path, "| T-01.1 | config | LOCK_THRESHOLD | staging | limit |\n")
    text = (FIXTURES / "deployment.md").read_text().replace("| done |", "| maybe |")
    ctx = ctx_for(cfg, text, "deployment")
    ctx.code_repo = code
    assert any("status must be one of done, pending-person, declined" in f
               for f in errors(v.run(["deploy_requests"], ctx)))


def test_dev_notes_requests_have_a_task_id_and_a_kind(cfg):
    notes = ("## Deployment requests\n| ID | Kind | Name | Environments | Purpose |\n|---|---|---|---|---|\n"
             "| T-02.1 | feature | X | staging | y |\n")
    ctx = ctx_for(cfg, notes, "dev-notes")
    ctx.task = "T-01"
    found = errors(v.run(["deploy_requests"], ctx))
    assert any("kind 'feature'" in f for f in found) and any("must start with the task (T-01.n)" in f for f in found)


def test_project_architecture_passes_every_validator(specs_repo, merge_role, cfg):
    """The 4+1 views of the project: the SA writes them (workflow `project`)."""
    merge_role(specs_repo, "requirements")   # merges the project brief and architecture first
    reports = ops.exit_gate(hc.for_pbi(cfg, hc.PROJECT), "architecture", hc.PROJECT, specs_repo,
                            today=dt.date(2030, 1, 1))
    assert reports, "no outputs checked"
    assert {r.path: errors(r.findings) for r in reports if not r.ok} == {}


def test_adr_log_needs_an_adr_file_a_known_action_and_a_reason_for_none(specs_repo, merge_role, cfg, tmp_path):
    for r in ("requirements", "plan", "adr"):
        merge_role(specs_repo, r)
    path = specs_repo / "specs" / PBI / "adr-log.md"
    good = path.read_text()
    run = lambda text: errors(v.run(["adr_log"], v.Context(cfg=cfg, path=path, text=text, template="adr-log",   # noqa: E731
                                                          pbi=PBI, today=dt.date(2030, 1, 1))))
    assert run(good) == []
    assert any("not one of created, updated" in f for f in run(good.replace("| created |", "| made |")))
    assert any("no file ADR-09" in f for f in run(good.replace("ADR-01", "ADR-09")))
    assert any("not an ADR id" in f for f in run(good.replace("| ADR-01 |", "| adr one |")))
    none_needed = good.split("| Handoff |")[0] + "N/A: no ADR is needed, because the PBI follows the architecture.\n"
    assert run(none_needed) == []
    assert any("needs a reason" in f for f in run(good.split("| Handoff |")[0] + "N/A: -\n"))
    assert any("no row" in f for f in run(good.split("| Handoff |")[0] + "Nothing yet.\n"))
