# Agentic SDLC harness

One role, one step, one artifact, one PR. Seven role agents (PO, BA, SA, TL, QE-1, Dev, QE-2) take a PBI from a
GitHub Issue to a feature on `develop`. Humans decide only at PR gates. Hooks and CI enforce the rules. Every action
goes into a hash-chained audit log. The design is in [docs/plan.md](docs/plan.md).

```
PBI (label: ready) ─▶ [PO] product.md ─▶ [BA] requirements.md ─▶ [SA] solution.md ─▶ [TL] plan.md
                   ─▶ [QE-1] test-spec.md ─▶ [Dev] feature/<pbi>-<task> ─▶ [QE-2] quality-report.md
each arrow = human merge ─▶ entry gate (E1–E8) ─▶ role agent ─▶ exit validators ─▶ PR
```

## Layout

| Path | What |
|---|---|
| `.claude-plugin/` | Claude Code plugin and marketplace manifests |
| `agents/` | One agent per role (`sdlc-harness:po` ... `sdlc-harness:qe2`) |
| `skills/` | Shared skills: `pbi`, `open-question`, `pr-description`, `self-check`, `diagram`, `commit-style`, `trace-ids` |
| `hooks/hooks.json` | Governance hooks → `harness/hooks/*.py` |
| `harness/harness.yaml` | Defaults. A repo overrides them in `harness-overrides.yaml` |
| `harness/gates/gate.py` | Gate CLI: `entry`, `exit`, `pr`, `ci`, `scope`, `stamp`, `stale`, `next`, `config-check`, `doctor` |
| `harness/validators/` | Deterministic validators (template, STE, budgets, questions, Gherkin, ISO 29148/25010, 4+1, ASVS, trace, diagrams, commits, PR) |
| `harness/templates/`, `harness/instructions/` | Artifact templates and the instruction catalog (section 7) |
| `harness/adapters/` | PBI adapter contract + GitHub adapter (`pbi.py` CLI) |
| `harness/audit/` | Audit log with hash chain, `publish.py`, append-only check |
| `harness/ci/steps.py` | Workflow steps: `config`, `route`, `waiting`, `prepare`, `prompt`, `finish` |
| `.github/workflows/` | Reusable `run-role.yml` and `validate.yml`; `ci.yml` for this repo |
| `examples/` | Files to copy into the specs, code and audit repos |

## Use it locally

Python 3.11+ and PyYAML.

```bash
pip install pyyaml pytest
python harness/gates/gate.py config-check                         # check harness.yaml + overrides
python -m pytest                                                  # the harness test suite

# from a specs repo folder
python /path/to/harness/harness/gates/gate.py entry --role sa --pbi 123            # needs GitHub for E3/E7/E8
python /path/to/harness/harness/gates/gate.py entry --role sa --pbi 123 --offline  # E3/E7/E8 SKIPPED, never PASS
python /path/to/harness/harness/gates/gate.py exit  --role sa --pbi 123            # exit validators on your work tree
python /path/to/harness/harness/gates/gate.py doctor                               # check the GitHub setup
```

Exit codes: `0` ready or pass, `1` not ready or fail, `2` config or usage error.

`harness.yaml` can use variables: `$NAME`, `${NAME}`, `${NAME:-default}` (`$$` is a literal `$`). Values come from,
highest first: the environment, `<repo>/.env`, `harness/.env`. Copy `harness/.env.example` to `harness/.env` for local
runs. In consumer repos, literal values in `harness-overrides.yaml` replace the variables before they are resolved.
An undefined variable stops the load with exit code 2.

To use the agents and hooks in Claude Code on your machine:

```bash
export HARNESS_HOME=/path/to/ai-sdlc-harness
claude --plugin-dir "$HARNESS_HOME"                       # hooks log to ~/.harness/audit/<run_id>/
HARNESS_ROLE=ba HARNESS_PBI=123 HARNESS_SPECS_DIR=$PWD \
  claude --plugin-dir "$HARNESS_HOME" --agent sdlc-harness:ba   # governed run: path guard, Stop validators
```

Without `HARNESS_ROLE` (a human session), the hooks only log and block merges, force pushes, protected-branch
pushes, secret reads and audit-folder access.

## Set up an organization (plan section 5.1)

1. Create the GitHub App with the permissions in section 5.1. Install it on the issue, specs, code **and harness**
   repos (the workflows clone the harness with it).
2. Add org secrets `HARNESS_APP_ID`, `HARNESS_APP_PRIVATE_KEY`, `ANTHROPIC_API_KEY`.
3. Rulesets on `main`, `develop`, `release/*`, `hotfix/*`: PR, human approval, green checks. The App is not a bypass actor.
4. Add the Project Status options from `pbi.github.project.status_map`.
5. Create the audit repo and the `harness-audit` App (Contents: write on that repo only). Add
   `HARNESS_AUDIT_APP_ID`, `HARNESS_AUDIT_APP_PRIVATE_KEY`. Copy `examples/audit-repo/`.
6. Copy `examples/specs-repo/` and `examples/code-repo/` into those repos. Replace `<org>` and the repo names.
7. Tag this repo (`v1.1.0`) and pin that tag in every `uses:` and `harness_ref`.
8. Run `python harness/gates/gate.py doctor` from the specs repo.

If the issue repo is not the specs repo, send `repository_dispatch` type `harness-pbi-ready` with
`client_payload.pbi` from the issue repo when the `ready` label is added.

## What the agent can and cannot do

| Rule | Where it is enforced |
|---|---|
| Write only `roles.<role>.outputs` + `.harness/pr-description.md` | PreToolUse path guard; `gate.py scope` in CI |
| No merge, no push, no `gh`, no secrets, no audit folder, network allow-list | PreToolUse; no token in the agent step; `persist-credentials: false` |
| Conventional commits ≤ 300 lines / 10 files on `feature/<pbi>-<task>` | PreToolUse commit + branch guard; `commits` validator |
| Artifacts pass their validators, 3 tries, then `needs-human` | Stop hook; `finish` step; `validate.yml` |
| Front matter facts (`upstream`, `status`, `decisions` defaults) | Written by the harness (`gate.py stamp`), not the agent |
| Humans merge | Rulesets; the App is not a bypass actor |

## Status

| Phase | State |
|---|---|
| 1. Foundation | Built. Tested offline (`pytest`). Still to prove on GitHub: plugin loads headless (`ci.yml` → `plugin-smoke`), diagram render step. |
| 2–4. Roles | Agents, templates and validators are in place. Needs real PBIs to tune. |
| 5. Evaluation | Not started. The audit record has the fields it needs. |
| 6. Jira, Azure DevOps | Adapter contract only (`NotBuiltYet`). |
