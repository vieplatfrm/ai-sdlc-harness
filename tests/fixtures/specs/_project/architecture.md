# Project architecture: ShopLite

## Summary
A web shop with one API and one database, deployed as one container.
ADR-01 records where the account state lives.

## Scenarios view
Customers log in, browse and buy. Every request goes through the API.

![Scenarios view](diagrams/sa-scenarios.svg)

## Logical view
The web client calls the API. The API reads and writes the database.

![Logical view](diagrams/sa-logical.svg)

## Development view
N/A: One repository with one module for each area.

## Process view
N/A: Synchronous requests only.

## Physical view
One container host with a test and a production environment.

- Environments: test and production.
- Hosting: one container host.
- How to deploy: a script in the code repo, set in `commands.deploy`.
- Configuration: environment variables, set by DevOps.
- Secrets: the secret store, never a repo.
- Provisioning: a request in the dev notes, done by DevOps.
- Deployment requests: kind, name and environments.

![Physical view](diagrams/sa-physical.svg)

## Decisions
| ID | Decision | Record |
|---|---|---|
| ADR-01 | Keep the failed-login count in the user table | [ADR-01](adr/ADR-01.md) |

## Threats
| ID | Threat | STRIDE | Control | ASVS |
|---|---|---|---|---|
| TH-01 | An attacker guesses passwords | Spoofing | Lock after 5 tries | v5.0.0-6.3.1 |

## Quality answers
| Quality target (from the brief) | How the architecture meets it |
|---|---|
| Availability 99.5% | One container host with a health check |

## Open questions
None.
