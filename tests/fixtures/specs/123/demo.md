# Demo report: Lock an account after failed logins

## Summary
Verdict: REWORK. Two requirements pass. One bug and one missing requirement.

## Verdict
REWORK

## Scenarios
| REQ | Scenario | Result | Evidence |
|---|---|---|---|
| REQ-01 | Lock after 5 failed logins | pass | The 5th wrong password locked the account. |
| REQ-02 | Support resets the lock | pass | The reset button opened the account. |
| REQ-03 | The user sees why | fail | The page said "Error" with no reason. |

## Findings
| ID | Kind | REQ | Severity | Description | Status |
|---|---|---|---|---|---|
| F-01 | bug | REQ-03 | major | The locked page shows no reason. | open |
| F-02 | requirement | new | minor | Users want an email when the account locks. | open |

## Risks
N/A: No open risks.
