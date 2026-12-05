---
template: deployment
section_lines:
  Deployment requests: 40
  Smoke: 20
no_na:
  - Summary
  - Result
  - Environment
---
# Deployment: {{PBI title}}

## Summary
{{3 lines or fewer. What you deployed, where, and the result.}}

## Result
{{DEPLOYED or FAILED}}

## Environment
| Item | Value |
|---|---|
| Name | {{staging}} |
| URL | {{https://...}} |
| Version | {{commit of the code repo default branch}} |
| Deployed at | {{2026-01-01T12:00Z}} |

## Deployment requests
| ID | Kind | Name | Status | Evidence |
|---|---|---|---|---|
| {{T-01.1}} | {{config}} | {{PAYMENT_URL}} | {{done}} | {{what you did, or what a person must do}} |

## Smoke
| Check | Result | Evidence |
|---|---|---|
| {{health}} | {{pass}} | {{command and result}} |

## Risks
{{Remaining risks, or N/A: <reason>.}}
