# Git flow boundary

## Rule
- Work only on `feature/<pbi>-<task>`, created from `develop`. One task per branch and PR.
- Never commit on `main`, `develop`, `release/*` or `hotfix/*`. Humans own them.
- Do not push, merge or rebase. The workflow pushes and opens the PR. A human merges.
- Spec PRs use `spec/<pbi>/<role>` from `main` in the specs repo.

## Template link
None.

## Hard check
Branch guard (PreToolUse hook), GitHub rulesets on protected branches, `commits` validator.

## Source
Vincent Driessen, "A successful Git branching model" (git flow).
