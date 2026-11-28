---
template: solution-4plus1
section_lines:
  Scenarios view: 20
  Logical view: 15
  Development view: 15
  Process view: 15
  Physical view: 15
  Decisions: 15
  Threats: 25
  Quality answers: 15
  Open questions: 80
no_na:
  - Summary
  - Scenarios view
  - Threats
---
# Solution: {{PBI title}}

## Summary
{{3 lines or fewer. The approach and the main decision.}}

## Scenarios view
{{The key use cases that drive the design. Refer to REQ-nn.}}

![Scenarios view](diagrams/sa-scenarios.svg)

## Logical view
{{Main components and their responsibilities, or N/A: <reason>.}}

## Development view
{{Modules, packages and layers in the codebase, or N/A: <reason>.}}

## Process view
{{Runtime flow, concurrency and integration, or N/A: <reason>.}}

## Physical view
{{Deployment nodes and network, or N/A: <reason>.}}

## Decisions
| ID | Decision | Record |
|---|---|---|
| ADR-01 | {{decision}} | [ADR-01](adr/ADR-01.md) |

## Threats
STRIDE threats. Each one links to an ASVS control.

| ID | Threat | STRIDE | Control | ASVS |
|---|---|---|---|---|
| TH-01 | {{threat}} | {{Spoofing}} | {{control}} | {{v5.0.0-x.y.z}} |

## Quality answers
| Characteristic | Target (from requirements) | How the design meets it |
|---|---|---|
| {{Performance efficiency}} | {{target}} | {{answer}} |

## Open questions
{{Write "None", or questions in the MADR "considered options" format.}}
