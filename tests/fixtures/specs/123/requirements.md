# Requirements: Lock an account after failed logins

## Summary
The system shall lock an account after 5 failed logins in a row.
It shall show the unlock time to the user.

## Context
N/A: One actor and one system. A diagram adds no information.

## Requirements
One statement per requirement.

| ID | Requirement | Story |
|---|---|---|
| REQ-01 | The system shall lock an account for 15 minutes after 5 failed logins in a row. | US-01 |
| REQ-02 | The system shall show the unlock time on the login page when an account is locked. | US-02 |
| REQ-03 | The system shall set the failed-login count to 0 after a successful login. | US-01 |

## Scenarios
```gherkin
Feature: Account lock

  @REQ-01
  Scenario: Lock after 5 failed logins
    Given an account with 4 failed logins in a row
    When the user enters a wrong password
    Then the account is locked for 15 minutes

  @REQ-02
  Scenario: Show the unlock time
    Given a locked account
    When the user tries to log in
    Then the login page shows the unlock time

  @REQ-03
  Scenario: Reset the count after a successful login
    Given an account with 3 failed logins in a row
    When the user logs in with the correct password
    Then the failed-login count is 0
```

## Business rules
| ID | Rule |
|---|---|
| BR-01 | Only failed logins in a row count. |

## Quality requirements
| Characteristic | Target |
|---|---|
| Functional suitability | 100% of the scenarios pass |
| Performance efficiency | The lock check adds 20 ms or less at p95 |
| Compatibility | N/A: no new interfaces |
| Interaction capability | The lock message has 25 words or fewer |
| Reliability | The lock state stays after 1 server restart |
| Security | 0 logins accepted while an account is locked |
| Maintainability | The lock rules are in 1 module |
| Flexibility | The lock time is set in config, from 1 to 60 minutes |
| Safety | N/A: no physical harm is possible |

## Open questions
None.
