---
template: requirements
section_lines:
  User stories: 30
  Definition of Ready: 12
  Context: 20
  Requirements: 40
  Scenarios: 120
  Business rules: 20
  Quality requirements: 15
  Open questions: 60
no_na:
  - Summary
  - Problem
  - Scope
  - User stories
  - Requirements
  - Scenarios
  - Quality requirements
---
# Requirements: {{PBI title}}

## Summary
{{3 lines or fewer. What we build, for whom, and why. What the system must do.}}

## Problem
{{What is wrong or missing. Who it affects. Use facts from the PBI.}}

## Value
{{The result for the user and the business. Use a number if you can.}}

## Scope
- {{item in scope}}

## Out of scope
- {{item not in scope}}

## User stories
| ID | As a | I want | So that |
|---|---|---|---|
| US-01 | {{role}} | {{capability}} | {{benefit}} |

## Definition of Ready
- [ ] Each story passes INVEST.
- [ ] Scope and out of scope are clear.
- [ ] Every open question has a default.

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
