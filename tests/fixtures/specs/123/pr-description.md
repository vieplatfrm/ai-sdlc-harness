## Bottom line
Adds the account lock requirements REQ-01..REQ-03 for PBI #123. You must decide 0 questions.

## Decisions for you
None.

## Intent
- Problem: Attackers can guess passwords because the login page has no limit.
- Goal: Testable requirements for the account lock.
- Not in scope: Captcha.

## Approach
- Chosen: Three requirements, each with one Gherkin scenario.
- Rejected: A captcha, because the product scope excludes it.
- Known limits: N/A: none.

## Risk and impact
Low. Specs only. Undo by reverting the PR.

## Review guide
1. Read the Requirements table first. It holds the main decision.
2. Check the Quality requirements targets.
Skip: none.

## Evidence
Validators: pass · Trace: REQ-01..03 → scenarios

## Links
PBI #123
