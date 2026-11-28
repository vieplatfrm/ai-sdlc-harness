# ShopLite trial: operator runbook

Plan: local pass first (you are CI and the merger), then the CI pass. Update this file with the commands you
actually used.

## Repos
| Repo | Purpose |
|---|---|
| `<org>/shoplite-specs` | Issues (PBIs) and `specs/<pbi>/` artifacts |
| `<org>/shoplite-code` | Node/Express API, branches `main` and `develop` |
| `<org>/shoplite-audit` | Append-only audit runs |

## PBIs
| # | Title | Tests |
|---|---|---|
| 1 | Product catalog | Happy path, one Dev task |
| 2 | Shopping cart | Several tasks, E7 joins, stale propagation |
| 3 | Checkout (mock payment) | STRIDE/ASVS, ADRs, open questions, CI rework |

## Local loop (one role)
```bash
export HARNESS_HOME=~/repos/ai-sdlc-harness
cd shoplite-specs && git switch -c spec/<pbi>/<role> main
python $HARNESS_HOME/harness/gates/gate.py entry --role <role> --pbi <pbi>
HARNESS_ROLE=<role> HARNESS_PBI=<pbi> HARNESS_SPECS_DIR=$PWD \
  claude --plugin-dir $HARNESS_HOME --agent sdlc-harness:<role>
# dev / qe2 also: HARNESS_CODE_DIR=../shoplite-code HARNESS_TASK=T01
python $HARNESS_HOME/harness/gates/gate.py exit --role <role> --pbi <pbi>
python $HARNESS_HOME/harness/gates/gate.py stamp --help    # then stamp the outputs
python $HARNESS_HOME/harness/gates/gate.py pr --help       # check .harness/pr-description.md
# push, open the PR, review, answer Open Questions, merge
python $HARNESS_HOME/harness/gates/gate.py next --help
```
Role order: `po → ba → sa → tl → qe1 → dev (per task) → qe2`.

## Per-role notes
Fill in one block per run.

### PBI 1 / PO
- Gate result:
- Hooks seen / blocked:
- Validator findings and retries:
- Manual steps I had to invent (→ gaps.md):
- Artifact quality:

## CI pass
1. GitHub App + secrets + rulesets (plan §5.1)
2. `ci.yml` `plugin-smoke` is green
3. Add the `ready` label to PBI 3, then review and merge each PR
