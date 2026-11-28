---
name: pr-description
description: Write the PR description for the harness step to .harness/pr-description.md in the configured style (default BLUF + intent). Use at the end of every role step.
---
# PR description

Write it to `.harness/pr-description.md`. The workflow uses it as the PR body. Use the template in your session context
(`pr-bluf-intent` by default).

1. **Bottom line** (3 lines or fewer): what the PR does, the IDs it covers, and how many decisions the reviewer must make.
2. **Decisions for you**: copy every open question from your artifact as it is, with the table header row
   (`| Option | Result | Cost |` and `|---|---|---|`), or write "None". Do not shorten the questions.
3. **Intent**: problem, goal, not in scope.
4. **Approach**: chosen, rejected (with the reason), known limits.
5. **Risk and impact**, **Review guide** (where human judgment is needed), **Evidence**, **Links** (PBI #id).

Explain intent, not the diff. Do not list changed files. 40 lines or fewer, not counting "Decisions for you".
Simple English (STE).
Check it: `python3 "$HARNESS_HOME/harness/gates/gate.py" pr --file .harness/pr-description.md`
