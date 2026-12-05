---
template: project-architecture
section_lines:
  Deployment model: 60
  Containers: 30
no_na:
  - Summary
  - Context
  - Containers
  - Deployment model
  - Decisions
---
# Project architecture: {{project name}}

## Summary
{{3 lines or fewer. The shape of the system and the main choice.}}

## Context
{{Who uses the system, and what it talks to. Use the quality targets of the brief.}}

## Containers
| Container | Responsibility | Technology |
|---|---|---|
| {{web}} | {{the user interface}} | {{React}} |

## Deployment model
Every PBI follows this. A PBI solution records only what differs.

- Environments: {{names, and what each is for}}.
- Hosting: {{where the containers run}}.
- How to deploy: {{the command or pipeline. The code repo sets it in `commands.deploy` and `commands.smoke`}}.
- Configuration: {{where a value lives, and how a developer adds one}}.
- Secrets: {{where a secret lives, who sets it, and that no secret is in a repo}}.
- Provisioning: {{how a new resource is requested and created}}.
- Deployment requests: {{what a developer writes in the dev notes: kind, name, environments}}.

## Cross-cutting concerns
{{Security, logging, errors, data, or N/A: <reason>.}}

## Decisions
| ID | Decision | Why | Record |
|---|---|---|---|
| {{D-01}} | {{the choice}} | {{the reason in one line}} | {{adr/ADR-01.md}} |

## Risks
{{Risks, or N/A: <reason>.}}
