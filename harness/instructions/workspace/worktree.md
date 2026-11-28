# Workspace: one git worktree per run

## Rule
- You work in a git worktree that the runner made for this run. It is already on your work branch.
- Do not run `git checkout`, `git switch`, `git stash`, `git worktree` or `git branch`.
- Do not read or write outside your worktree. The person's own clone is not yours.
- Do not commit spec outputs. The runner commits, pushes and opens the PR.

## Template link
None.

## Hard check
The runner makes the worktree under `instructions.workspace_dir` (default `~/.harness/work/<run_id>/`) from
`origin`, and removes it after the PR. The PreToolUse path guard blocks writes outside the role's outputs.
In CI, the runner uses the fresh checkout in place.

## Source
git-worktree(1). Plan section 2.2: CI and humans run the same code.
