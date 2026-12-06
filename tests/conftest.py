"""Shared fixtures: a temporary specs repo and a helper that 'merges' a role's output."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import config as hc  # noqa: E402
from harness.diagrams.stamp_svg import stamp as stamp_svg  # noqa: E402
from harness.gates import ops  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "specs" / "123"
PBI = "123"
ROLE_FILES = {
    "product": ["product.md"],      # step of the `lite` workflow
    "requirements": ["requirements.md"],
    "plan": ["plan.md"],
    "adr": ["adr-log.md"],
    "test-spec": ["test-spec.md"],
    "quality": ["quality-report.md"],
    "deploy": ["deployment.md"],
    "demo": ["demo.md"],
}
GIT_ENV = {
    "GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
}


def git(repo: Path, *args: str) -> str:
    env = {**os.environ, **GIT_ENV}
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, env=env).stdout


def write_diagrams(spec_dir: Path, names=("tl-components",)) -> None:
    d = spec_dir / "diagrams"
    d.mkdir(parents=True, exist_ok=True)
    for name in names:
        src = d / f"{name}.excalidraw"
        src.write_text('{"type": "excalidraw", "elements": [], "name": "%s"}' % name)
        svg = d / f"{name}.svg"
        svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>\n')
        stamp_svg(src, svg)


CONFIG_VARS = {
    "GITHUB_ORG": "example-org",
    "REPO_PBI": "pbis",
    "REPO_SPEC": "specs",
    "REPO_CODE": "app",
    "REPO_AUDIT": "audit",
}


@pytest.fixture(autouse=True)
def config_vars(monkeypatch):
    """Tests never depend on a developer's harness/.env. The environment wins over .env."""
    for k, v in CONFIG_VARS.items():
        monkeypatch.setenv(k, v)


@pytest.fixture
def cfg():
    return hc.load_config()


@pytest.fixture
def specs_repo(tmp_path) -> Path:
    repo = tmp_path / "specs"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("specs\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "chore: init")
    return repo


def merge_architecture(cfg, repo: Path) -> None:
    """The plan reads project:architecture.md, so a merged one must exist (workflow `project`)."""
    if (repo / "specs" / "_project" / "architecture.md").is_file():
        return
    d = repo / "specs" / "_project"
    d.mkdir(parents=True, exist_ok=True)
    pcfg = hc.for_pbi(cfg, hc.PROJECT)
    for name, role in (("brief.md", "brief"), ("architecture.md", "architecture")):   # in this order: upstream SHAs
        shutil.copyfile(FIXTURES.parent / "_project" / name, d / name)
        if role == "architecture":
            write_diagrams(d, ("sa-scenarios", "sa-logical", "sa-physical"))
        ops.stamp(pcfg, role, hc.PROJECT, repo, repo, "main")
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", f"docs(specs): project {role}")


@pytest.fixture
def merge_role(cfg):
    """Copy a role's fixture output, stamp it as the harness does, commit on main."""
    def _merge(repo: Path, role: str, edit=None) -> None:
        if role == "requirements":   # the plan reads it, and it is merged before the PBI starts
            merge_architecture(cfg, repo)
        spec_dir = repo / "specs" / PBI
        spec_dir.mkdir(parents=True, exist_ok=True)
        for rel in ROLE_FILES[role]:
            dst = spec_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(FIXTURES / rel, dst)
        if role == "plan":
            write_diagrams(spec_dir)
        if role == "adr":   # the only ADR folder is the project one
            adr_dir = repo / "specs" / "_project" / "adr"
            adr_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(FIXTURES / "adr" / "ADR-01.md", adr_dir / "ADR-01.md")
        if edit:
            edit(spec_dir)
        use = cfg if role in hc.roles(cfg) else hc.resolve({**cfg, "workflow": "lite"})
        ops.stamp(use, role, PBI, repo, repo, "main")
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", f"docs(specs): {role} output for {PBI}")
    return _merge
