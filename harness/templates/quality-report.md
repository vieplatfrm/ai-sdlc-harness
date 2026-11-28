---
template: quality-report
section_lines:
  Criteria trace: 40
  Defects: 20
no_na:
  - Summary
  - Verdict
  - Criteria trace
---
# Quality report: {{PBI title}}

## Summary
{{3 lines or fewer. The verdict and the main reason.}}

## Verdict
{{PASS or FAIL}}

## Criteria trace
| REQ | Test cases | Result | Evidence |
|---|---|---|---|
| {{REQ-01}} | {{TC-01}} | {{pass}} | {{link to the CI run}} |

## Defects
| ID | Severity | REQ | Description |
|---|---|---|---|
| {{D-01}} | {{major}} | {{REQ-01}} | {{description}} |

## Risks
{{Remaining risks, or N/A: <reason>.}}
