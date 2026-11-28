# Product: Lock an account after failed logins

## Summary
Lock a user account after repeated failed logins.
This stops password guessing on the login page.

## Problem
Attackers try many passwords on one account. The login page has no limit. The security team reported 120 attacks in October.

## Value
Fewer account takeovers. The security policy asks for a lock after failed tries.

## Scope
- Count the failed logins for each account.
- Lock the account for a set time after too many failed logins.
- Show a clear message on the login page.

## Out of scope
- Captcha.
- Changes to the password reset flow.

## User stories
| ID | As a | I want | So that |
|---|---|---|---|
| US-01 | account owner | my account to lock after failed logins | an attacker cannot guess my password |
| US-02 | account owner | a clear message when my account is locked | I know when I can try again |

## Definition of Ready
- [x] Each story passes INVEST.
- [x] Scope and out of scope are clear.
- [x] Every open question has a default.

## Open questions

### Q1. How long should the lock last?
Why it matters: A long lock is safer, but it causes more support calls.

| Option | Result | Cost |
|---|---|---|
| A. Lock 15 min after 5 tries | Safe, simple | Some support calls |
| B. Lock until support resets it | Safest | Many support calls |

Default used: A
Reviewer action: choose A or B
