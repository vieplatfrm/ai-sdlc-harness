---
name: orchestrate
description: Run the next steps of a PBI workflow. Use when a person asks you to start or continue a PBI. Reads the state with `harness plan`, runs only what it prints, and stops when a person must act.
---
# Orchestrate a PBI

The workflow is declared in `harness.yaml` (`workflow:` and `workflows:`). The state is `specs/<pbi>/progress.md`,
checked against GitHub. `harness plan` joins them and decides. You do not decide.

## Steps
1. Run `harness plan --pbi <pbi> --json`.
2. Read the answer:

| Key | Meaning | What you do |
|---|---|---|
| `progress_file: missing` | The PBI has no progress file. | Run `harness init --pbi <pbi>`, tell the person its PR is open, and go on with `next`. The file does not gate any step. |
| `done: true` | Every step is merged. | Say so. Stop. |
| `next` | Steps that can run now. | Run each `command` as printed, one at a time. |
| `waiting` | A PR is in review. | Tell the person: merge it, or answer its comments with the printed command. Stop. |
| `blocked` | A step waits for another. | Say which step and why. Stop. |
| `drift` | The progress file and GitHub differ. | Say it. Do not fix it: the next spec PR rewrites the file. |

3. After a command ends, run the plan again. Stop when `next` is empty.
4. If the person wants the PBI to run on its own, tell them: `harness orchestrate --pbi <pbi>` loops in code, waits for merges and starts the next step. You stop when a person must act.

## Rules
- The plan is the only source of the next step. Do not read specs to pick one.
- One command at a time. A role run takes minutes. Do not start another until it ends.
- A run that ends `needs_human` stops you. Show the reason from its output.
- Never merge, push or edit. Do not call `gh`.
