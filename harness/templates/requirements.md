---
template: requirements
section_lines:
  Context: 20
  Requirements: 40
  Scenarios: 120
  Business rules: 20
  Quality requirements: 15
  Open questions: 60
no_na:
  - Summary
  - Requirements
  - Scenarios
  - Quality requirements
---
# Requirements: {{PBI title}}

## Summary
{{3 lines or fewer. What the system must do.}}

## Context
{{Diagram of the actors and the system, or N/A: <reason>.}}

![Context](diagrams/ba-context.svg)

## Requirements
One statement per requirement. Use "shall". Use measurable values.

| ID | Requirement | Story |
|---|---|---|
| REQ-01 | {{The system shall ...}} | US-01 |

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

## Business rules
| ID | Rule |
|---|---|
| BR-01 | {{rule}} |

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
