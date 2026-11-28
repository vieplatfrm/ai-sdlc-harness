---
name: pbi
description: Read the PBI (product backlog item) for the current harness run, and the other pbi.* operations. Use this instead of gh or any tracker API (principle P9).
---
# pbi.* operations

Agents never call `gh`, the GitHub API or Jira directly. Use this skill.

## pbi.read
1. In CI, the workflow saved the PBI before your run. Read `.harness/pbi.json`.
   It has `id`, `title`, `body`, `labels` and `url`.
2. On a local machine, if the file is not there, run:
   `python3 "$HARNESS_HOME/harness/adapters/pbi.py" get-item "$HARNESS_PBI"`

## Other operations
`comment`, `set-status`, `open-pr` and `link` belong to the workflow, not to agents.
The workflow calls them with its own token after your run.
