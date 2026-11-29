---
name: self-check
description: Run the harness exit validators on your outputs before you finish, and fix every finding. Use before ending a harness role step.
---
# Self-check before you finish

Run the same validators that the Stop hook and CI run:

```bash
python3 "$HARNESS_HOME/harness/gates/gate.py" exit --stamp --role "$HARNESS_ROLE" --pbi "$HARNESS_PBI"
python3 "$HARNESS_HOME/harness/gates/gate.py" pr --file .harness/pr-description.md
```

In a review run (`.harness/review.json` exists), also run
`python3 "$HARNESS_HOME/harness/gates/gate.py" replies --role "$HARNESS_ROLE"`. The PR description is optional then.

If your prompt names open handoffs, also run
`python3 "$HARNESS_HOME/harness/gates/gate.py" handoffs --role "$HARNESS_ROLE" --pbi "$HARNESS_PBI"`.

For the Developer, add `--task "$HARNESS_TASK" --code-repo . --base origin/develop`.

- Fix every `[error]`. A `[warn]` from the budget check becomes an error after the warning period (D24).
- Do not write front matter facts (`artifact`, `pbi`, `status`, `harness_version`, `upstream`, `decisions`).
  The harness writes them. `--stamp` writes them before the check, as the Stop hook does. Do not look
  for them in the harness code.
- Do not change the validators or the config. You cannot write them.
