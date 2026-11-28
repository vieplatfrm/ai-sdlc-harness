---
name: self-check
description: Run the harness exit validators on your outputs before you finish, and fix every finding. Use before ending a harness role step.
---
# Self-check before you finish

Run the same validators that the Stop hook and CI run:

```bash
python3 "$HARNESS_HOME/harness/gates/gate.py" exit --role "$HARNESS_ROLE" --pbi "$HARNESS_PBI"
python3 "$HARNESS_HOME/harness/gates/gate.py" pr --file .harness/pr-description.md
```

In a review run (`.harness/review.json` exists), also run
`python3 "$HARNESS_HOME/harness/gates/gate.py" replies`. The PR description is optional then.

For the Developer, add `--task "$HARNESS_TASK" --code-repo . --base origin/develop`.

- Fix every `[error]`. A `[warn]` from the budget check becomes an error after the warning period (D24).
- Do not write front matter facts (`upstream`, `status`, `harness_version`). The harness writes them.
- Do not change the validators or the config. You cannot write them.
