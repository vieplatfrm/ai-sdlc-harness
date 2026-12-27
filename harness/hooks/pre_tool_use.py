#!/usr/bin/env python3
"""PreToolUse: the guards that stop an agent early (section 9).

- Path guard: a role writes only to its `roles.*.outputs` paths (P1, P4).
- No merge, no force push, no push at all (the workflow pushes) (P10).
- No secret access and no access to the audit folder (P7).
- Network only to hosts in `network.allow` (P4).
- Branch guard and commit guard (git flow, Conventional Commits, size).
- No direct `gh` / GitHub API: use the pbi.* skills (P9).

A human session (HARNESS_ROLE unset) only gets the merge, force-push,
secret and audit-folder guards.
"""
from __future__ import annotations

import fnmatch
import os
import re
import shlex
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness import config as hc  # noqa: E402
from harness import gitutil  # noqa: E402
from harness.gates.ops import AGENT_FILES  # noqa: E402
from harness.hooks import common  # noqa: E402
from harness.validators.code import check_branch_name, check_commit_message, numstat_size  # noqa: E402

WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
READ_TOOLS = {"Read", "Glob", "Grep", "LS"}
SECRET_FILE_RE = re.compile(r"(^|/)(\.env(\..*)?|\.netrc|\.git-credentials|id_rsa|id_ed25519|.*\.pem|.*\.key)$")
SECRET_CMD_RE = re.compile(
    r"(^|[\s;&|(])(printenv|env|set|export\s+-p|declare\s+-x)(\s*$|\s*[;&|)])"
    r"|\$\{?\w*(TOKEN|SECRET|PASSWORD|PRIVATE_KEY|API_KEY)\w*\}?"
    r"|/proc/[^/\s]+/environ|gh\s+auth\s+token|\.git-credentials|~/\.ssh|\.netrc",
    re.I)
NETWORK_CMDS = {"curl", "wget", "nc", "ncat", "telnet", "ssh", "scp", "sftp", "rsync", "ftp", "http", "https"}
URL_RE = re.compile(r"\b(?:https?|wss?|ftp)://[^\s'\"<>]+")
# A heredoc fed to cat or tee is only text written to a file (a PR description with a link). Its
# body is not scanned for URLs. A heredoc fed to anything else (python3 -, sh) can run code: scanned (G31).
TEXT_HEREDOC_RE = re.compile(
    r"(?P<head>\b(?:cat|tee)\b[^\n]*?<<-?[ \t]*(?P<q>['\"]?)(?P<tag>\w+)(?P=q)[^\n]*\n)"
    r"(?P<body>.*?)^[ \t]*(?P=tag)[ \t]*$", re.M | re.S)


def strip_text_heredocs(cmd: str) -> str:
    return TEXT_HEREDOC_RE.sub(lambda m: m.group("head") + m.group("tag"), cmd)


def strip_quoted_text_heredocs(cmd: str) -> str:
    """G49: the text of `cat <<'EOF'` is not run and not expanded, so "loadConfig(env)" in dev notes
    is not the `env` command. With an unquoted tag the shell expands `$GITHUB_TOKEN`: kept."""
    return TEXT_HEREDOC_RE.sub(lambda m: m.group("head") + m.group("tag") if m.group("q") else m.group(0), cmd)


def deny(reason: str) -> None:
    common.emit({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                        "permissionDecision": "deny",
                                        "permissionDecisionReason": f"[harness] {reason}"}})


def audit_dirs(run: common.Run) -> list[str]:
    dirs = [str(run.audit_dir.resolve())]
    if os.environ.get("RUNNER_TEMP"):
        dirs.append(str(Path(os.environ["RUNNER_TEMP"], "audit").resolve()))
    dirs.append(str(Path("~/.harness/audit").expanduser()))
    return dirs


def touches_audit(text: str, run: common.Run) -> bool:
    return any(d in text for d in audit_dirs(run)) or "RUNNER_TEMP/audit" in text \
        or "$RUNNER_TEMP" in text or ".harness/audit" in text


def resolve(path: str, run: common.Run) -> Path:
    p = Path(path).expanduser()
    return (p if p.is_absolute() else run.cwd / p).resolve()


# ---------------------------------------------------------------- path guard

def check_write(path: str, run: common.Run, cfg: dict) -> str | None:
    target = resolve(path, run)
    if touches_audit(str(target), run):
        return "the audit folder is read-only for agents"
    for repo_name, root in (("specs", run.specs_dir), ("code", run.code_dir)):
        if root is None or (root != target and root not in target.parents):
            continue
        rel = target.relative_to(root).as_posix()
        if rel in AGENT_FILES and root == run.work_root():
            return None
        for out in hc.role_outputs(cfg, run.role):
            if out.repo != repo_name:
                continue
            for pat in out.patterns():
                if fnmatch.fnmatch(rel, hc.expand(pat, run.pbi, run.task if run.task else "*")):
                    return None
        return (f"role '{run.role}' may not write {repo_name}:{rel}. "
                f"Allowed: {', '.join(allowed_list(cfg, run))}")
    if run.specs_dir is None and run.code_dir is None:
        rel = os.path.relpath(target, run.cwd)
        if hc.allowed_write(cfg, run.role, rel, run.pbi, run.task) or rel in AGENT_FILES:
            return None
        return f"role '{run.role}' may not write {rel}. Allowed: {', '.join(allowed_list(cfg, run))}"
    if Path(tempfile.gettempdir()).resolve() in target.parents:
        return None  # scratch files in the system temp folder, outside both repos
    # G87: name the roots. An agent that mixed up two similar paths retried the wrong one until it ran out of tries.
    roots = [f"{name} repo = {root}" for name, root in (("code", run.code_dir), ("specs", run.specs_dir)) if root]
    return (f"{target} is outside the role's repos ({'; '.join(roots)}). Check the path: write below one of these "
            "folders, or use a path relative to your working directory")


def allowed_list(cfg: dict, run: common.Run) -> list[str]:
    pats = [f"{o.repo}:{hc.expand(p, run.pbi, run.task or '*')}"
            for o in hc.role_outputs(cfg, run.role) for p in o.patterns()]
    return pats + list(AGENT_FILES)


# ---------------------------------------------------------------- bash guard

HEREDOC_RE = re.compile(
    r"(?P<head><<-?[ \t]*(?P<q>['\"]?)(?P<tag>\w+)(?P=q)[^\n]*\n)(?P<body>.*?)^[ \t]*(?P=tag)[ \t]*$", re.M | re.S)


def _split_unquoted(cmd: str) -> list[str]:
    """Split a shell line at && || ; | and newlines that are not inside quotes (G52): a commit message
    with several lines or a ';' in `-m "..."` stays in one piece."""
    parts, cur, quote, i = [], [], "", 0
    while i < len(cmd):
        ch = cmd[i]
        if quote:
            cur.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < len(cmd):
                cur.append(cmd[i + 1])
                i += 1
            elif ch == quote:
                quote = ""
        elif ch == "\\" and i + 1 < len(cmd):
            cur += [ch, cmd[i + 1]]
            i += 1
        elif ch in "'\"":
            quote = ch
            cur.append(ch)
        elif cmd.startswith(("&&", "||"), i):
            parts.append("".join(cur))
            cur, i = [], i + 1
        elif ch in ";|\n":
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    parts.append("".join(cur))
    return parts


def _segments(cmd: str) -> list[list[str]]:
    """Split a shell line into simple commands (best effort). A heredoc body is not shell syntax:
    the line is split without it. The body of a heredoc that feeds code (python3 -, sh) is also split
    by lines, as before, so a command inside it is still checked."""
    code_bodies = []
    for m in HEREDOC_RE.finditer(cmd):
        line = cmd[cmd.rfind("\n", 0, m.start()) + 1:m.start()]
        if not re.search(r"\b(cat|tee)\b", line):   # cat and tee only write text; the rest can run it
            code_bodies.append(m.group("body"))
    shell = HEREDOC_RE.sub(lambda m: m.group("head") + m.group("tag"), cmd)
    parts = _split_unquoted(shell) + [ln for body in code_bodies for ln in re.split(r"\|\||&&|;|\||\n", body)]
    out = []
    for part in parts:
        try:
            toks = shlex.split(part, posix=True)
        except ValueError:
            toks = part.split()
        while toks and ("=" in toks[0] and not toks[0].startswith("-") and toks[0].split("=")[0].isidentifier()):
            toks = toks[1:]  # drop VAR=value prefixes
        if toks and toks[0] in ("sudo", "command", "exec", "nohup", "time"):
            toks = toks[1:]
        if toks:
            out.append(toks)
    return out


def commit_message(cmd: str, toks: list[str], cwd: Path) -> str | None:
    # G52: a heredoc is the message only when it sits on the `git commit` line (`-F - <<EOF`,
    # `-m "$(cat <<EOF`). A heredoc of another command in the same line is not the message.
    heredoc = re.search(r"\bgit\b[^\n]*?\bcommit\b[^\n]*?<<-?[ \t]*['\"]?(\w+)['\"]?[^\n]*\n(.*?)\n[ \t]*\1\b", cmd, re.S)
    if heredoc:
        return heredoc.group(2)
    msgs, i = [], 0
    while i < len(toks):
        t = toks[i]
        if t in ("-m", "--message") and i + 1 < len(toks):
            msgs.append(toks[i + 1])
            i += 2
            continue
        if t.startswith("--message="):
            msgs.append(t.split("=", 1)[1])
        elif t.startswith("-m") and len(t) > 2:
            msgs.append(t[2:])
        elif t in ("-F", "--file") and i + 1 < len(toks):
            p = Path(toks[i + 1])
            p = p if p.is_absolute() else cwd / p
            if p.is_file():
                msgs.append(p.read_text(encoding="utf-8"))
            i += 2
            continue
        i += 1
    return "\n\n".join(msgs) if msgs else None


def staged_size(cwd: Path, all_flag: bool, cfg: dict | None = None) -> tuple[int, int]:
    args = ["diff", "--numstat"] + ([] if all_flag else ["--cached"])
    return numstat_size(gitutil.git(cwd, *args, check=False), cfg)   # lock files do not count (G51)


def check_git(toks: list[str], cmd: str, run: common.Run, cfg: dict) -> str | None:
    sub = next((t for t in toks[1:] if not t.startswith("-")), "")
    if sub == "push":
        if any(t in ("-f", "--force", "--force-with-lease", "--mirror", "--delete", "-d") or t.startswith("--force")
               or (t.startswith("+") and len(t) > 1) for t in toks):
            return "force push and branch deletion are blocked"
        if not run.governed:
            prot = [t for t in toks[2:] if re.search(r"(^|:)(main|master|develop|release/.+|hotfix/.+)$", t)]
            return f"push to protected branch {prot[0]} is blocked. Open a PR" if prot else None
        return "agents do not push. The workflow pushes the branch and opens the PR"
    if not run.governed:
        return None
    if sub in ("merge", "rebase") and run.governed:
        return f"'git {sub}' is not allowed for agents. Humans merge at PR gates (P10)"
    if sub in ("reset", "checkout", "switch", "branch") and any(
            re.fullmatch(r"(origin/)?(main|master|develop|release/.+|hotfix/.+)", t) for t in toks[2:]):
        return "agents work only on their own branch"
    if sub == "config" and any(t.startswith(("core.hooksPath", "user.")) for t in toks):
        return "agents may not change git hooks or identity"
    if sub == "commit":
        if any(t in ("--no-verify", "-n") for t in toks):
            return "--no-verify is blocked"
        if not run.is_code_role():
            return "spec roles do not commit. The workflow commits your outputs"
        cwd = run.code_dir or run.cwd
        branch = gitutil.current_branch(cwd)
        problems = check_branch_name(branch, run.role, run.pbi, run.task, cfg)
        msg = commit_message(cmd, toks, cwd)
        if msg is None:
            problems.append("give the message with -m or -F so the commit guard can check it")
        else:
            problems += check_commit_message(msg, cfg)
        c = (cfg.get("instructions") or {}).get("commits") or {}
        lines, files = staged_size(cwd, "-a" in toks or "--all" in toks, cfg)
        if lines > int(c.get("max_lines", 300)):
            problems.append(f"commit has {lines} changed lines, limit {c.get('max_lines', 300)}. Split it")
        if files > int(c.get("max_files", 10)):
            problems.append(f"commit has {files} files, limit {c.get('max_files', 10)}. Split it")
        if problems:
            return "commit guard: " + "; ".join(problems)
    return None


def host_allowed(host: str, allow: list[str]) -> bool:
    host = (host or "").lower()
    return any(host == a or host.endswith("." + a) for a in allow)


def allowed_hosts(run: common.Run, cfg: dict) -> list[str]:
    """`network.allow`, plus `network_allow` of the step that runs (G91: the demo reaches the app on loopback)."""
    allow = list((cfg.get("network") or {}).get("allow") or [])
    step = (cfg.get("roles") or {}).get(run.role) or {}
    return allow + [str(h) for h in step.get("network_allow") or []]


def check_bash(cmd: str, run: common.Run, cfg: dict) -> str | None:
    if touches_audit(cmd, run):
        return "the audit folder is read-only for agents"
    if SECRET_CMD_RE.search(strip_quoted_text_heredocs(cmd)):
        return "reading secrets or the environment is blocked"
    if re.search(r"\bgh\s+pr\s+merge\b|/pulls/\d+/merge\b|\bmergePullRequest\b", cmd):
        return "agents cannot merge. A human merges at the PR gate (P10)"
    allow = allowed_hosts(run, cfg)
    staged = False   # G99: a `git add` earlier on the same line
    for toks in _segments(cmd):
        name = Path(toks[0]).name
        if name == "git":
            sub = next((t for t in toks[1:] if not t.startswith("-")), "")
            if sub == "commit" and staged and run.governed:
                return ("stage and commit in separate commands: the commit guard checks what is staged before the "
                        "command runs, so `git add` and `git commit` on one line skip the size check (G99)")
            staged = staged or sub == "add"
            reason = check_git(toks, cmd, run, cfg)
            if reason:
                return reason
            continue
        if not run.governed:
            continue
        if name == "gh":
            return "use the pbi.* skills, not gh (P9)"
        if name in NETWORK_CMDS:
            urls = URL_RE.findall(" ".join(toks))
            hosts = [urlparse(u).hostname for u in urls] or [t for t in toks[1:] if "." in t and not t.startswith("-")][:1]
            if not hosts or not all(host_allowed(h, allow) for h in hosts):
                return f"network access to {', '.join(map(str, hosts)) or 'unknown host'} is blocked. " \
                       f"Allowed: {', '.join(allow) or 'none'}"
    if run.governed:
        for u in URL_RE.findall(strip_text_heredocs(cmd)):
            h = urlparse(u).hostname
            if h and not host_allowed(h, allow) and h not in ("localhost", "127.0.0.1"):
                return f"network access to {h} is blocked. Allowed: {', '.join(allow) or 'none'}"
    return None


# ---------------------------------------------------------------- main

def decide(data: dict, run: common.Run, cfg: dict) -> str | None:
    tool = data.get("tool_name") or ""
    ti = data.get("tool_input") or {}
    if tool in WRITE_TOOLS:
        path = ti.get("file_path") or ti.get("notebook_path") or ""
        if touches_audit(str(resolve(path, run)), run):
            return "the audit folder is read-only for agents"
        if SECRET_FILE_RE.search(path):
            return "writing secret files is blocked"
        return check_write(path, run, cfg) if run.governed else None
    if tool in READ_TOOLS:
        path = ti.get("file_path") or ti.get("path") or ti.get("pattern") or ""
        if touches_audit(str(resolve(path, run)) if path else "", run):
            return "the audit folder is not readable by agents"
        if SECRET_FILE_RE.search(path):
            return "reading secret files is blocked"
        return None
    if tool == "Bash":
        return check_bash(ti.get("command") or "", run, cfg)
    if run.governed and tool == "WebFetch":
        host = urlparse(ti.get("url") or "").hostname or ""
        allow = allowed_hosts(run, cfg)
        return None if host_allowed(host, allow) else f"network access to {host} is blocked"
    if run.governed and tool == "WebSearch":
        return "web search is not on the network allow-list"
    return None


def main() -> int:
    data = common.read_input()
    run = common.current_run(data)
    cfg = common.load_cfg(run)
    try:
        reason = decide(data, run, cfg)
    except Exception as exc:  # fail closed for agents, open for humans
        reason = f"guard error: {exc}" if run.governed else None
    common.log(run, "tool_blocked" if reason else "tool_call", step="pre_tool_use",
               tool=data.get("tool_name"), input_hash=common.input_hash(data.get("tool_input")),
               result=reason or "allowed",
               artifact_path=(data.get("tool_input") or {}).get("file_path"))
    if reason:
        deny(reason)
    return 0


if __name__ == "__main__":
    sys.exit(main())
