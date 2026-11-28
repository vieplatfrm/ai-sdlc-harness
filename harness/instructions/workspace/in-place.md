# Workspace: the person's clone, switched for the run

## Rule
- You work in the person's clone. The runner switched it to your work branch for this run.
- Do not run `git checkout`, `git switch`, `git stash`, `git worktree` or `git branch`.
- Do not commit spec outputs. The runner commits, pushes and opens the PR.

## Template link
None.

## Hard check
The runner stops if the clone has uncommitted changes. It records the current branch, switches the clone to the
work branch, and switches back after the run (also after a failed run). The PreToolUse path guard blocks writes
outside the role's outputs. In CI, the runner uses the fresh checkout in place.

## Source
Plan section 2.2: CI and humans run the same code.
