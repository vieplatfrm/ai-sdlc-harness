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

## Check the GitHub setup (`doctor`)
`gate.py doctor` reads the config the way the harness does in that repo: `harness/harness.yaml`, then
`harness-overrides.yaml` in the **current folder**, then `.env`. So run it from inside the specs repo clone.
It uses `GITHUB_TOKEN`, then `GH_TOKEN`, then `gh auth token`.
```bash
gh auth refresh -s project                 # once: Projects (v2) need this scope
cd ~/repos/ai-sdlc-spec && git pull
python ~/repos/ai-sdlc-harness/harness/gates/gate.py doctor
```
Every line must be PASS. Exit code 0 = ready.

## Local loop (one role)
Install once: `pip install -e ~/repos/ai-sdlc-harness` (gives `harness`). Then, from `~/repos/ai-sdlc-spec`:
```bash
harness next --pbi 1                        # which role can run now
harness run  --role <role> --pbi 1          # gate → prepare → agent → finish: one PR
# review the PR on GitHub, answer the Open Questions, merge
harness status --pbi 1                      # check, then the next role
```
- Git is handled for you: any branch, local edits are fine. The run works in `~/.harness/work/<run_id>/`.
- To watch the agent work: add `--interactive`. To keep it local: add `--no-pr` (then `harness clean`).
- Dev runs per task: `harness run --role dev --pbi 1 --task T-01` (the code repo is found at `../ai-sdlc-code1`).
- Changes requested on a PR: `harness run --role <role> --pbi 1 --pr-number <n>`.
- Stage by stage: `harness gate|prepare|agent|finish --role <role> --pbi 1`.
- Every run: `~/.harness/audit/<run_id>/`. The run summary prints the folder and the hash chain result.
Role order: `po → ba → sa → tl → qe1 → dev (per task) → qe2`.

## Per-role notes
Fill in one block per run.

### PBI 1 / PO
- Gate result:
- Hooks seen / blocked:
- Validator findings and retries:
- Manual steps I had to invent (→ gaps.md):
- Artifact quality:

### PBI 57 / BA (offline, local)
- Command: `PYTHONPATH=<harness> python3 -m harness.runner run --role requirements --pbi 57 --offline --no-pr` from the spec clone. Run 20261224T104846Z-requirements-pbi57, committed on `spec/57/requirements` in `~/.harness/work/`, not pushed.
- Gate result: `PASS (partial)`. Before the G96 fix, E1 passed while PBI 57 depends on P-01 (PBI #55), which is open.
- Hooks seen / blocked: none.
- Validator findings and retries: `gherkin: L156 scenario has no 'When' step`. The agent fixed it itself in the same session.
- Manual steps I had to invent (→ gaps.md): an offline run still wrote to GitHub (G95). Fixed: `--offline` makes no GitHub write, so the run commits locally.
- Artifact quality: not reviewed by a person yet.

## CI pass
1. GitHub App + secrets + rulesets (plan §5.1)
2. `ci.yml` `plugin-smoke` is green
3. Add the `ready` label to PBI 3, then review and merge each PR
