---
name: commit-style
description: Write small Conventional Commits with a Refs footer for the Developer role. Use for every git commit in a harness run.
---
# Commit style

```
feat(auth): lock account after 5 failed logins

Counts failed logins in a row and locks the account for 15 minutes.

Refs: REQ-01, T-02
```

- Subject: `type(scope): description`, 72 characters or fewer. Types: feat, fix, docs, style, refactor, perf, test, build, ci, chore, revert.
- Line 2 is blank. The body says why.
- Footer `Refs:` with the REQ and the task ID. Every commit has it.
- 300 changed lines or fewer and 10 files or fewer per commit. Split bigger changes.
- Use `git commit -m "<subject>" -m "<body>" -m "Refs: ..."`. Never skip the git hooks. Do not push.
- Work only on `feature/<pbi>-<task>`. The commit guard blocks other branches.
