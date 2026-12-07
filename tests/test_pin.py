"""`harness pin`: every harness reference of a consumer workflow names one release (G75)."""
from pathlib import Path

import pytest

from harness import pin, runner

SAMPLE = """name: harness
on: [push]
jobs:
  validate:
    uses: acme/ai-sdlc-harness/.github/workflows/validate.yml@v1.16.3
    with:
      harness_ref: v1.11.0
  route:
    steps:
      - run: |
          git clone --quiet --depth 1 --branch v1.11.0 "https://github.com/acme/ai-sdlc-harness.git" "$RUNNER_TEMP/harness"
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4.1
  run:
    uses: acme/ai-sdlc-harness/.github/workflows/run-role.yml@v1.16.3
    # harness v1.0.0 is only a comment
"""


@pytest.fixture
def repo(tmp_path):
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / pin.WORKFLOW).write_text(SAMPLE)
    return tmp_path


def test_every_harness_reference_is_found_and_other_actions_are_not():
    found = pin.refs(SAMPLE)
    assert [v for _, v, _ in found] == ["v1.16.3", "v1.11.0", "v1.11.0", "v1.16.3"]


def test_check_fails_when_the_references_disagree(repo):
    code, lines = pin.run(repo, None)
    assert code == 1 and any("v1.11.0" in ln for ln in lines) and "disagree" in lines[-1]


def test_pin_rewrites_all_references_and_nothing_else(repo):
    code, _ = pin.run(repo, "v1.17.0", verify=False)
    text = (repo / pin.WORKFLOW).read_text()
    assert code == 0 and pin.versions(text) == {"v1.17.0"}
    assert "actions/checkout@v4" in text and "setup-node@v4.1" in text and "harness v1.0.0 is only a comment" in text
    assert pin.run(repo, None)[0] == 0
    assert "already pinned" in pin.run(repo, "v1.17.0", verify=False)[1][-1]


def test_pin_refuses_a_tag_that_does_not_exist(repo, monkeypatch):
    monkeypatch.setattr(pin, "tag_exists", lambda text, version: False)
    code, lines = pin.run(repo, "v9.9.9")
    assert code == 1 and "does not exist" in lines[-1] and "v1.11.0" in (repo / pin.WORKFLOW).read_text()


def test_pin_needs_a_release_tag_and_a_workflow(repo, tmp_path_factory):
    assert pin.run(repo, "1.17.0", verify=False)[0] == 2
    assert pin.run(tmp_path_factory.mktemp("empty"), "v1.17.0")[0] == 2


def test_the_command_is_wired(repo, capsys):
    assert runner.main(["pin", "--repo", str(repo), "--check"]) == 1
    assert runner.main(["pin", "v1.17.0", "--repo", str(repo), "--no-verify"]) == 0
    assert "pinned 4 reference(s)" in capsys.readouterr().out


def test_the_example_workflows_of_this_repo_agree():
    root = Path(__file__).resolve().parents[1] / "examples"
    for wf in root.glob("*/.github/workflows/harness.yml"):
        assert len(pin.versions(wf.read_text())) == 1, wf
