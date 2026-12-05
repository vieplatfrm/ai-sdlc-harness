---
template: demo-report
section_lines:
  Scenarios: 40
  Findings: 30
no_na:
  - Summary
  - Verdict
  - Scenarios
---
# Demo report: {{PBI title}}

## Summary
{{3 lines or fewer. The verdict and the main reason.}}

## Verdict
{{ACCEPTED or REWORK}}

## Scenarios
| REQ | Scenario | Result | Evidence |
|---|---|---|---|
| {{REQ-01}} | {{the Gherkin scenario you showed}} | {{pass}} | {{what you saw on the deployed app}} |

## Findings
| ID | Kind | REQ | Severity | Description | Status |
|---|---|---|---|---|---|
| {{F-01}} | {{bug}} | {{REQ-01}} | {{major}} | {{what is wrong}} | {{open}} |

## Risks
{{Remaining risks, or N/A: <reason>.}}
