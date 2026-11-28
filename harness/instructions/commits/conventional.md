# Conventional Commits

## Rule
- Subject: `type(scope): description`, 72 characters or fewer. Types: feat, fix, docs, style, refactor, perf, test, build, ci, chore, revert.
- Line 2 is blank. The body explains why.
- Footer: `Refs: REQ-nn, T-nn`. Every commit refers to its task.
- Small commits: 300 changed lines or fewer, 10 files or fewer. Do not use `--no-verify`.

## Template link
None (commit message).

## Hard check
Commit guard (PreToolUse hook) and the `commits` validator in CI.

## Source
Conventional Commits 1.0.0.
