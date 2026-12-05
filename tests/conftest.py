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
    "product": ["product.md"],
    "requirements": ["requirements.md"],
    "solution": ["solution.md", "adr/ADR-01.md"],
    "plan": ["plan.md"],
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


def write_diagrams(spec_dir: Path) -> None:
    d = spec_dir / "diagrams"
    d.mkdir(parents=True, exist_ok=True)
    for name in ("sa-scenarios", "sa-logical"):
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


@pytest.fixture
def merge_role(cfg):
    """Copy a role's fixture output, stamp it as the harness does, commit on main."""
    def _merge(repo: Path, role: str, edit=None) -> None:
        spec_dir = repo / "specs" / PBI
        spec_dir.mkdir(parents=True, exist_ok=True)
        for rel in ROLE_FILES[role]:
            dst = spec_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(FIXTURES / rel, dst)
        if role == "solution":
            write_diagrams(spec_dir)
        if edit:
            edit(spec_dir)
        ops.stamp(cfg, role, PBI, repo, repo, "main")
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", f"docs(specs): {role} output for {PBI}")
    return _merge
