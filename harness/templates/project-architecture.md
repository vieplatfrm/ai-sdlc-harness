---
template: project-architecture
section_lines:
  Scenarios view: 20
  Logical view: 20
  Development view: 15
  Process view: 20
  Physical view: 60
  Decisions: 20
  Threats: 25
  Quality answers: 15
  Open questions: 60
no_na:
  - Summary
  - Scenarios view
  - Physical view
  - Threats
---
# Project architecture: {{project name}}

The 4+1 views of the whole project. A PBI plan records only what differs. ADRs are in `adr/` (this folder). The SA is the only role that writes them.

## Summary
{{3 lines or fewer. The shape of the system and the main choice.}}

## Scenarios view
{{The key scenarios that drive the architecture, from the goals and the PBIs of the brief.}}

![Scenarios view](diagrams/sa-scenarios.svg)

## Logical view
{{The main components (containers) and their responsibilities, or N/A: <reason>.}}

![Logical view](diagrams/sa-logical.svg)

## Development view
{{Repositories, modules and layers, and the conventions for configuration, or N/A: <reason>.}}

## Process view
{{Runtime flow, concurrency and integration between the components, or N/A: <reason>.}}

## Physical view
The deployment model. Every PBI follows it.

- Environments: {{names, and what each is for}}.
- Hosting: {{where the components run}}.
- How to deploy: {{the command or pipeline. The code repo sets it in `commands.deploy` and `commands.smoke`}}.
- Configuration: {{where a value lives, and how a developer adds one}}.
- Secrets: {{where a secret lives, who sets it, and that no secret is in a repo}}.
- Provisioning: {{how a new resource is requested and created}}.
- Deployment requests: {{what a developer writes in the dev notes: kind, name, environments}}.

![Physical view](diagrams/sa-physical.svg)

## Decisions
| ID | Decision | Record |
|---|---|---|
| ADR-01 | {{decision}} | [ADR-01](adr/ADR-01.md) |

## Threats
STRIDE threats of the whole system. Each one links to an ASVS control.

| ID | Threat | STRIDE | Control | ASVS |
|---|---|---|---|---|
| TH-01 | {{threat}} | {{Spoofing}} | {{control}} | {{v5.0.0-x.y.z}} |

## Quality answers
| Quality target (from the brief) | How the architecture meets it |
|---|---|
| {{Availability 99.5%}} | {{answer}} |

## Open questions
{{Write "None", or questions in the MADR "considered options" format.}}
