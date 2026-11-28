# ShopLite trial: gap log

Severity: **blocker** (the flow stops), **friction** (manual work or confusion), **quality** (the output is weak).
Status: `open`, `confirmed`, `fixed`, `rejected`.

| ID | Phase / role | Symptom | Evidence | Severity | Proposed fix | Harness file | Status |
|---|---|---|---|---|---|---|---|
| G01 | Phase 0 | Harness is not committed or tagged. Workflows use `@v1.1.0`, which does not exist. | `git status`: most folders untracked | blocker | Commit, merge, tag `v1.1.0` | repo | confirmed |
| G02 | Phase 0 / dev | Default `commands` run dotnet and npm. A JS-only repo fails lint and tests. | `harness/harness.yaml` `commands:` | friction | Per-language defaults keyed on `instructions.coding` | `harness/harness.yaml` | confirmed |
| G03 | Phase A | No local equivalent of CI `finish` (stamp, exit, commit, PR, status). | `gate.py` has no `finish`; only `harness/ci/steps.py finish` | friction | `gate.py finish --local` | `harness/gates/gate.py` | confirmed |
| G04 | Phase A | PBI read needs GitHub. No file-based adapter for offline learning. | `harness/adapters/` has only `github` and `NotBuiltYet` | friction | `file` adapter that reads `pbis/<id>.md` | `harness/adapters/` | confirmed |
| G05 | Phase A | Agent front matter says `model: sonnet`. CI passes `--model` from config. Which one wins locally? | `agents/*.md`, `run-role.yml` | quality | Local launcher reads `models.map` | `agents/*.md` | open |
| G06 | Phase B | Unproven: headless plugin load, Excalidraw render in CI, E3/E7/E8 online, audit publish | plan §13 phase 1 | blocker | Prove in Phase B | `.github/workflows/ci.yml` | open |
| G07 | All | Budgets switch to `fail` on 2026-12-12 | `budgets.fail_from` | quality | Tune `budgets.*` from trial data before that date | `harness/harness.yaml` | open |
| G08 | All | No evaluation or replay (phase 5) | plan §13 | quality | Use trial PBIs as the first replay set | n/a | open |
| G09 | Phase 0 | `GITHUB_ORG` resolves to `vieplafrm`, but the org is `vieplatfrm`. `config-check` still passes. | `gh api orgs/vieplafrm` → 404 | blocker | Fix `harness/.env`. Make `config-check --online` (or `doctor`) resolve the org and repos. | `harness/gates/gate.py` | confirmed |
| G10 | Phase 0 | `REPO_CODE` resolves to `ai-sdlc-app1`, which does not exist. The org has `ai-sdlc-code1`. | `gh repo list vieplatfrm` | blocker | Fix `harness/.env` | `harness/.env` | confirmed |
| G11 | Phase 0 | `REPO_PBI` is the harness repo, so PBIs would be filed in the harness repo, and the separate issue repo path needs a `repository_dispatch` relay | resolved `pbi.github.issue_repo` | friction | Use the specs repo as the issue repo | `harness/.env` | open |
