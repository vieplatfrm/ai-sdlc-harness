# Plan: Lock an account after failed logins

## Summary
3 tasks in a chain: T-01, then T-02, then T-03.

## Tasks
| ID | Task | REQ | Depends on | Size |
|---|---|---|---|---|
| T-01 | Add the failed-login count and the lock time to the user store | REQ-01, REQ-03 | none | S |
| T-02 | Add the lock check to the login flow | REQ-01, REQ-03 | T-01 | M |
| T-03 | Show the unlock time on the login page | REQ-02 | T-02 | S |

## Order
1. T-01
2. T-02
3. T-03

## Definition of Done
- [ ] Code and tests merged into `develop` through one PR.
- [ ] Every linked scenario passes.
- [ ] Lint and analyzers pass.

## Risks
| Risk | Effect | Mitigation |
|---|---|---|
| Lock by an attacker | Users cannot log in | Rate limit for each IP address |

## Open questions
None.
