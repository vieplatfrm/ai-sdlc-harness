# ADR-01: Keep the failed-login count in the user table

## Context and problem statement
REQ-01 needs a failed-login count for each account. The count must stay after a restart.

## Decision drivers
- The lock state must stay after a restart.
- No new infrastructure.

## Considered options
- A. A column in the user table
- B. A cache service

## Decision outcome
Chosen option: "A", because it needs no new infrastructure.

## Consequences
- Good: One place for the account state.
- Bad: One more write for each failed login.
