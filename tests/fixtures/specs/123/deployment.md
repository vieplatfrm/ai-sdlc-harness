# Deployment: Lock an account after failed logins

## Summary
Deployed to staging. The smoke checks pass.

## Result
DEPLOYED

## Environment
| Item | Value |
|---|---|
| Name | staging |
| URL | https://staging.example.invalid |
| Version | 0a1b2c3 |
| Deployed at | 2030-01-01T12:00Z |

## Deployment requests
| ID | Kind | Name | Status | Evidence |
|---|---|---|---|---|
| T-01.1 | config | LOCK_THRESHOLD | done | Set to 5 in the staging settings. |

## Smoke
| Check | Result | Evidence |
|---|---|---|
| health | pass | GET /health returned 200. |

## Risks
N/A: No open risks.
