# Test specification: Lock an account after failed logins

## Summary
4 test cases: 2 unit and 2 integration.

## Test cases
| ID | REQ | Scenario | Level | Expected result |
|---|---|---|---|---|
| TC-01 | REQ-01 | Lock after 5 failed logins | integration | The account is locked for 15 minutes |
| TC-02 | REQ-01 | 4 failed logins do not lock | unit | The account is not locked |
| TC-03 | REQ-02 | Show the unlock time | integration | The page shows the unlock time |
| TC-04 | REQ-03 | Reset the count after a successful login | unit | The count is 0 |

## Test data
One test account for each case. The test setup creates it.

## How to run
1. Run `dotnet test`.

## Coverage
| REQ | Test cases |
|---|---|
| REQ-01 | TC-01, TC-02 |
| REQ-02 | TC-03 |
| REQ-03 | TC-04 |
