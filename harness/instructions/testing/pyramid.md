# Test pyramid

## Rule
- Most tests are unit tests. Fewer integration tests. Few end-to-end tests.
- Each Gherkin scenario becomes an executable test (Reqnroll for C#, Cucumber.js for JavaScript).
- Each test case TC-nn refers to one REQ-nn. Write tests before code (test-first).

## Template link
`templates/test-spec.md`, `templates/quality-report.md`

## Hard check
`trace` validator: every TC-nn refers to a REQ-nn; the quality report gives a verdict for every REQ. `tests` validator runs `commands.tests`.

## Source
Mike Cohn, test automation pyramid. Martin Fowler, "The Practical Test Pyramid".
