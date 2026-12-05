"""Code and PR validators: commits, lint, tests, pr (PR description)."""
from __future__ import annotations

import fnmatch
import re
import shlex
import subprocess

from harness import config as hc
from harness import gitutil
from harness import markdown as md
from harness.validators import WARN, Context, Finding, validator
from harness.validators.text import COMMENT_RE, _norm, load_template

CONVENTIONAL_RE = re.compile(
    r"^(?P<type>feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)"
    r"(?:\((?P<scope>[\w.\-/]+)\))?(?P<bang>!)?: (?P<desc>\S.*)$")
REFS_RE = re.compile(r"^Refs:\s*(.+)$", re.M)
PROTECTED_BRANCHES = ("main", "master", "develop")
PROTECTED_PREFIXES = ("release/", "hotfix/")


# ---------------------------------------------------------------- commit rules

def check_commit_message(msg: str, cfg: dict, need_refs: bool = True) -> list[str]:
    """Problems with one commit message. Used by the commit guard hook and CI."""
    problems = []
    lines = msg.strip("\n").splitlines()
    if not lines:
        return ["commit message is empty"]
    subject = lines[0]
    limit = int((cfg.get("budgets") or {}).get("commit_subject_chars", 72))
    if not CONVENTIONAL_RE.match(subject):
        problems.append(f"subject is not a Conventional Commit ('type(scope): text'): '{subject}'")
    if len(subject) > limit:
        problems.append(f"subject has {len(subject)} characters, limit {limit}")
    if len(lines) > 1 and lines[1].strip():
        problems.append("line 2 must be blank")
    if need_refs:
        m = REFS_RE.search(msg)
        if not m:
            problems.append("no 'Refs: REQ-nn, T-nn' footer (P13)")
        elif not md.referenced_ids(m.group(1), "T"):
            problems.append("'Refs:' footer has no T-nn task ID")
    return problems


def check_branch_name(branch: str, role: str | None = None, pbi=None, task=None, cfg: dict | None = None) -> list[str]:
    """Branch guard (git flow boundary, section 7)."""
    if branch in PROTECTED_BRANCHES or branch.startswith(PROTECTED_PREFIXES):
        return [f"commits on '{branch}' are not allowed. Humans own it"]
    code = (role == "dev") if cfg is None or not role else hc.is_code_role(cfg, role)
    if code:
        if cfg is not None and role and pbi:
            want = hc.expand(hc.branch_template(cfg, role), pbi, task)
            return [] if branch == want else [f"branch must be '{want}', not '{branch}'"]
        if pbi and task:
            want = f"feature/{pbi}-{task}"
            return [] if branch == want else [f"branch must be '{want}', not '{branch}'"]
        if not re.fullmatch(r"feature/[\w.-]+-T-?\d+", branch):
            return [f"branch '{branch}' does not match feature/<pbi>-<task>"]
    elif role and pbi:
        want = f"spec/{pbi}/{role}"
        if branch != want:
            return [f"branch must be '{want}', not '{branch}'"]
    return []


def ignored_in_size(path: str, cfg: dict | None) -> bool:
    """G51: a generated file (a lock file) does not count in the commit size limit."""
    ignore = ((cfg or {}).get("instructions", {}).get("commits") or {}).get("ignore") or []
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(path, pat) for pat in ignore)


def numstat_size(numstat: str, cfg: dict | None = None) -> tuple[int, int]:
    """(changed lines, changed files) from `git ... --numstat` output, without the ignored files."""
    lines = files = 0
    for row in numstat.splitlines():
        parts = row.split("\t")
        if len(parts) == 3 and not ignored_in_size(parts[2], cfg):
            files += 1
            lines += sum(int(x) for x in parts[:2] if x.isdigit())
    return lines, files


def commit_size(repo, sha: str, cfg: dict | None = None) -> tuple[int, int]:
    """(changed lines, changed files) of one commit."""
    return numstat_size(gitutil.git(repo, "show", "--numstat", "--format=", sha), cfg)


@validator("commits")
def check_commits(ctx: Context) -> list[Finding]:
    v = "commits"
    repo = ctx.code_repo or ctx.repo_dir
    if repo is None or not ctx.base:
        return [Finding(v, "no code repo or base ref given (--code-repo, --base)")]
    head = ctx.head or "HEAD"
    shas = gitutil.git(repo, "rev-list", "--no-merges", f"{ctx.base}..{head}").split()
    if not shas:
        return [Finding(v, f"no commits between {ctx.base} and {head}")]
    c = (ctx.cfg.get("instructions") or {}).get("commits") or {}
    max_lines, max_files = int(c.get("max_lines", 300)), int(c.get("max_files", 10))
    out = []
    for sha in shas:
        msg = gitutil.git(repo, "show", "-s", "--format=%B", sha)
        for p in check_commit_message(msg, ctx.cfg):
            out.append(Finding(v, f"{sha[:8]}: {p}"))
        n_lines, n_files = commit_size(repo, sha, ctx.cfg)
        if n_lines > max_lines:
            out.append(Finding(v, f"{sha[:8]}: {n_lines} lines changed, limit {max_lines}"))
        if n_files > max_files:
            out.append(Finding(v, f"{sha[:8]}: {n_files} files changed, limit {max_files}"))
    # G48: "HEAD" and a SHA are not branch names. CI checks out a detached merge commit and gives
    # the PR branch (--branch); else ask git for the checked-out branch
    if ctx.branch:
        branch = ctx.branch
    elif ctx.head and ctx.head != "HEAD" and not re.fullmatch(r"[0-9a-f]{7,40}", ctx.head):
        branch = ctx.head
    else:
        branch = gitutil.current_branch(repo)
    for p in check_branch_name(branch, ctx.role, ctx.pbi, ctx.task, ctx.cfg) if ctx.role else check_branch_name(branch, "dev", ctx.pbi, ctx.task):
        out.append(Finding(v, p))
    return out


# ---------------------------------------------------------------- lint / tests

def _run_commands(name: str, ctx: Context) -> list[Finding]:
    cmds = (ctx.cfg.get("commands") or {}).get(name) or []
    repo = ctx.code_repo or ctx.repo_dir
    if not cmds:
        return [Finding(name, f"no commands.{name} configured", WARN)]
    out = []
    for cmd in cmds:
        try:
            proc = subprocess.run(shlex.split(cmd), cwd=repo, capture_output=True, text=True)
        except FileNotFoundError:
            out.append(Finding(name, f"'{cmd}': command not found"))
            continue
        if proc.returncode != 0:
            tail = (proc.stdout + proc.stderr).strip().splitlines()[-5:]
            out.append(Finding(name, f"'{cmd}' failed (exit {proc.returncode}): " + " / ".join(tail)))
    return out


@validator("lint")
def check_lint(ctx: Context) -> list[Finding]:
    return _run_commands("lint", ctx)


@validator("tests")
def check_tests(ctx: Context) -> list[Finding]:
    return _run_commands("tests", ctx)


# ---------------------------------------------------------------- PR description (section 4.1)

FILE_PATH_RE = re.compile(
    r"(?<![\w/:.])(?:[\w.-]+/)+[\w.-]+\.\w{1,6}\b"
    r"|\b[\w-]+\.(?:cs|js|ts|tsx|py|md|ya?ml|json|feature|svg)\b")
NO_NA = {"bottom line", "decisions for you", "intent"}


DECISIONS_RE = re.compile(r"^##[ \t]+Decisions for you[ \t]*\n.*?(?=^##[ \t]|\Z)", re.M | re.S | re.I)


@validator("pr")
def check_pr_description(ctx: Context) -> list[Finding]:
    v = "pr"
    style = (ctx.cfg.get("instructions") or {}).get("pr_description", "bluf-intent")
    b = (ctx.cfg.get("budgets") or {}).get("pr_description") or {}
    sev = ctx.budget_severity()
    text = COMMENT_RE.sub("", ctx.text)
    out: list[Finding] = []
    lines = [ln for ln in text.splitlines() if ln.strip()]
    # The open questions have their own budget (question_lines); copying them must not push the
    # agent to cut them short (G27). The PR budget counts the other sections.
    counted = [ln for ln in DECISIONS_RE.sub("", text).splitlines() if ln.strip()]
    limit = int(b.get("lines", 40))
    if len(counted) > limit:
        out.append(Finding(v, f"PR description has {len(counted)} lines without 'Decisions for you', "
                              f"budget {limit}", sev))

    if style == "google-cl":
        first = lines[0] if lines else ""
        if not first or len(first) > 72:
            out.append(Finding(v, "first line must be a summary of 72 characters or fewer"))
    else:
        _, required = load_template(f"pr-{style}")
        secs = md.sections(text, level=2)
        titles = [_norm(s.title) for s in secs]
        pos = -1
        for head in required:
            key = _norm(head)
            if key not in titles:
                out.append(Finding(v, f"missing heading '## {head}'"))
                continue
            idx = titles.index(key)
            if idx < pos:
                out.append(Finding(v, f"heading '## {head}' is out of order"))
            pos = max(pos, idx)
            sec = secs[idx]
            if not sec.content():
                out.append(Finding(v, f"'## {head}' is empty"))
            elif sec.is_na() and key in NO_NA:
                out.append(Finding(v, f"'## {head}' cannot be N/A"))
        if "bottom line" in titles:
            n = len(secs[titles.index("bottom line")].content())
            bl_limit = int(b.get("bottom_line_lines", 3))
            if n > bl_limit:
                out.append(Finding(v, f"bottom line has {n} lines, budget {bl_limit}", sev))
        if "decisions for you" in titles:
            dsec = secs[titles.index("decisions for you")]
            qs = md.questions(text)
            if not qs and not re.match(r"^None\b", dsec.text().strip()):
                out.append(Finding(v, "'Decisions for you' must hold questions or 'None'"))
            for q in qs:
                if len(q.options) < 2 or not q.default:
                    out.append(Finding(v, f"{q.qid} needs 2+ options and a 'Default used:' line"))

    no_links = re.sub(r"\[[^\]]*\]\([^)]*\)|https?://\S+", "", text)
    paths = set(FILE_PATH_RE.findall(no_links))
    max_paths = int(b.get("max_file_paths", 5))
    if len(paths) > max_paths:
        out.append(Finding(v, f"{len(paths)} file paths listed (limit {max_paths}). "
                              "Explain the intent, not the diff"))
    has_ids = any(md.referenced_ids(text, p) for p in ("REQ", "T", "TC", "ADR"))
    if not has_ids and not re.search(r"#\d+", text):
        out.append(Finding(v, "no trace IDs (REQ-nn, T-nn) or PBI link"))
    return out
