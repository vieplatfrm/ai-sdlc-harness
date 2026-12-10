---
template: plan
section_lines:
  Design: 40
  Components and interfaces: 30
  Data: 20
  Behaviour: 30
  Threats: 25
  Quality answers: 15
  ADR requests: 15
  Tasks: 40
  Order: 15
  Definition of Done: 12
  Risks: 15
  Open questions: 60
  Rework: 60
optional_sections:
  - Rework
no_na:
  - Summary
  - Design
  - Tasks
  - Definition of Done
---
# Plan: {{PBI title}}

The detailed design of this PBI and its tasks. It follows `project:architecture.md` (environments, hosting, configuration and secrets). Say only what differs from it.

## Summary
{{3 lines or fewer. The approach, the number of tasks and the critical path.}}

## Design
{{The approach in 5 lines or fewer. Refer to REQ-nn. Say which parts of the project architecture this PBI uses.}}

## Components and interfaces
{{The components that this PBI adds or changes, and their interfaces (routes, messages, functions), or N/A: <reason>.}}

![Components](diagrams/tl-components.svg)

## Data
{{Tables, fields and migrations, or N/A: <reason>.}}

## Behaviour
{{The main flows and error cases, step by step, or N/A: <reason>.}}

## Threats
STRIDE threats of this PBI. Each one links to an ASVS control, or write N/A: <reason>.

| ID | Threat | STRIDE | Control | ASVS |
|---|---|---|---|---|
| TH-01 | {{threat}} | {{Spoofing}} | {{control}} | {{v5.0.0-x.y.z}} |

## Quality answers
| Characteristic | Target (from requirements) | How the design meets it |
|---|---|---|
| {{Performance efficiency}} | {{target}} | {{answer}} |

## ADR requests
Each decision that needs an ADR goes to the SA as a handoff to `adr` (`handoff` skill: write `.harness/handoffs.json`). List the request here, or write `None`.

| Handoff | Decision needed | Why an ADR |
|---|---|---|
| {{H-01}} | {{the choice, in one line}} | {{the effect on other PBIs}} |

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

## Rework
{{Only after a demo with open findings. One `### Round N (demo <7 digits>)` block for each round. Under it: each open finding F-nn and the tasks T-nn that fix it, or why there is none. Delete this section if there is no round.}}
