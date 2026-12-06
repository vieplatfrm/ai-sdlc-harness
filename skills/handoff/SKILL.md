---
name: handoff
description: Answer the requests that earlier roles passed to your role. Use when your prompt names open handoffs in specs/<pbi>/handoffs.md. Do each request or decline it, then write one answer per handoff to .harness/handoff-answers.json.
---
# Handoffs: ask a later step, and answer your own

## Ask a later step (a normal run)
You need work from a later step, for example the TL needs an ADR from the SA. Write `.harness/handoffs.json`:

```json
[{"to": "adr", "request": "Choose the cart storage: session, database or cache. Affects PBI 3 and 4."}]
```
`to` is a later step that writes to the specs repo. One line each, 200 characters or fewer. The harness adds each request to `handoffs.md` when it commits (an open request that is already there is not added twice). Write no file if you have nothing to ask. The Stop hook checks the file.

## Answer your handoffs

A reviewer asked an earlier role for work that your role owns. That role passed the request to you.
The harness keeps the requests in `specs/<pbi>/handoffs.md`. Only the harness writes that file.

## Steps
1. Read `specs/<pbi>/handoffs.md`. Your rows have your step id in `To` and `open` in `Status`.
2. For each open row, choose one action:

| Action | When | What you do |
|---|---|---|
| `done` | The request fits your role. | Do it in your outputs. Say where (file, section or ID). |
| `declined` | It does not fit, or it breaks a rule. | Give the reason and one fact. |

3. Write `.harness/handoff-answers.json`:

```json
[
  {"id": "H-01", "action": "done", "body": "I drew the user flow in diagrams/ba-user-flow.excalidraw (US-01 to US-03)."}
]
```

4. Check the answers: `python3 "$HARNESS_HOME/harness/gates/gate.py" handoffs --role "$HARNESS_ROLE" --pbi "$HARNESS_PBI"`.

## Rules
- One answer for each open handoff. An answer has 5 lines or fewer (`budgets.review_reply_lines`). STE rules apply.
- Do not edit `handoffs.md`. The harness writes your answers into it when it commits.
- Name the request in your PR description when you did it.
