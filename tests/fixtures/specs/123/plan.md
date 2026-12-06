# Plan: Lock an account after failed logins

## Summary
3 tasks in a chain: T-01, then T-02, then T-03.

## Design
Add a lock service to the auth module. The project architecture is unchanged.

## Components and interfaces
The auth controller calls the lock service before the password check. The lock service reads and writes the user store.

![Components](diagrams/tl-components.svg)

## Data
Two columns in the user table: the failed-login count and the lock time.

## Behaviour
N/A: One synchronous request. No new concurrency.

## Threats
| ID | Threat | STRIDE | Control | ASVS |
|---|---|---|---|---|
| TH-01 | An attacker guesses passwords | Spoofing | Lock after 5 tries | v5.0.0-6.3.1 |
| TH-02 | An attacker locks many accounts on purpose | Denial of service | Limit the rate for each IP address | v5.0.0-2.4.1 |

## Quality answers
| Characteristic | Target (from requirements) | How the design meets it |
|---|---|---|
| Performance efficiency | 20 ms or less at p95 | One indexed read in the user table |
| Reliability | Lock state stays after a restart | The state is in the database |

## ADR requests
| Handoff | Decision needed | Why an ADR |
|---|---|---|
| H-01 | Keep the failed-login count in the user table | Other PBIs read the user store |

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
