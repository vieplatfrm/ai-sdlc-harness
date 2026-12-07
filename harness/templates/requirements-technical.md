---
template: requirements-technical
section_lines:
  Requirements: 40
  Scenarios: 120
  Quality requirements: 15
  Open questions: 60
no_na:
  - Summary
  - Problem
  - Scope
  - Requirements
  - Scenarios
  - Quality requirements
---
# Technical requirements: {{PBI title}}

For a PBI with no business behaviour to specify: infrastructure, tooling, the deployment base. The TL writes it from the PBI, the brief and the project architecture.

## Summary
{{3 lines or fewer. What this PBI builds and why the project needs it.}}

## Problem
{{What is missing or wrong, and which PBIs wait for it.}}

## Scope
- {{item in scope}}

## Out of scope
- {{item not in scope}}

## Requirements
One statement per requirement. Use "shall". Use measurable values. Use the names of the project architecture (environments, files, commands).

| ID | Requirement |
|---|---|
| REQ-01 | {{The deploy command shall stop at the first error.}} |

## Scenarios
Each scenario has the tag of the requirement it proves.

```gherkin
Feature: {{feature name}}

  @REQ-01
  Scenario: {{scenario name}}
    Given {{context}}
    When {{action}}
    Then {{result}}
```

## Quality requirements
ISO/IEC 25010:2023. Give a measurable target or `N/A: <reason>`.

| Characteristic | Target |
|---|---|
| Functional suitability | {{target}} |
| Performance efficiency | {{target}} |
| Compatibility | {{target}} |
| Interaction capability | {{target}} |
| Reliability | {{target}} |
| Security | {{target}} |
| Maintainability | {{target}} |
| Flexibility | {{target}} |
| Safety | {{target}} |

## Open questions
{{Write "None", or questions in the section 4.2 format.}}
