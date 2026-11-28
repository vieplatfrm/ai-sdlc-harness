# Solution: Lock an account after failed logins

## Summary
Add a lock service to the auth module. It keeps the failed-login count in the user table.
ADR-01 records the storage decision.

## Scenarios view
REQ-01, REQ-02 and REQ-03 drive the design. The lock service checks the count before the password check.

![Scenarios view](diagrams/sa-scenarios.svg)

## Logical view
The auth controller calls the lock service. The lock service reads and writes the user store.

![Logical view](diagrams/sa-logical.svg)

## Development view
N/A: The change stays in the existing auth module.

## Process view
N/A: One synchronous request. No new concurrency.

## Physical view
N/A: No new deployment nodes.

## Decisions
| ID | Decision | Record |
|---|---|---|
| ADR-01 | Keep the count in the user table | [ADR-01](adr/ADR-01.md) |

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

## Open questions
None.
