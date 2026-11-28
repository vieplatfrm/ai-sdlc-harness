---
template: plan
section_lines:
  Tasks: 40
  Order: 15
  Definition of Done: 12
  Risks: 15
  Open questions: 60
no_na:
  - Summary
  - Tasks
  - Definition of Done
---
# Plan: {{PBI title}}

## Summary
{{3 lines or fewer. Number of tasks and the critical path.}}

## Tasks
One task gives one PR. Each task lists the REQ tags it covers.

| ID | Task | REQ | Depends on | Size |
|---|---|---|---|---|
| T-01 | {{task}} | {{REQ-01}} | {{none}} | {{S}} |

## Order
1. {{T-01}}

## Definition of Done
- [ ] Code and tests merged into `develop` through one PR.
- [ ] Every linked scenario passes.
- [ ] Lint and analyzers pass.
- [ ] Commits follow Conventional Commits and have a `Refs:` footer.

## Risks
| Risk | Effect | Mitigation |
|---|---|---|
| {{risk}} | {{effect}} | {{mitigation}} |

## Open questions
{{Write "None", or questions in the section 4.2 format.}}
