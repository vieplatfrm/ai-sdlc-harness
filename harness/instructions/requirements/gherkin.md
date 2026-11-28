# Gherkin scenarios

## Rule
- Put scenarios in ```gherkin blocks with one `Feature:`.
- Tag every scenario with the requirement it proves: `@REQ-nn`. Every REQ has one or more scenarios.
- Use Given (context), When (one action), Then (observable result). Describe behavior, not UI clicks.
- One behavior per scenario. Use `Scenario Outline` with `Examples` for data variations.

## Template link
`templates/requirements.md`, section "Scenarios".

## Hard check
`gherkin` validator: Feature present, `@REQ-nn` tag on each scenario, When and Then steps, each REQ covered. Entry gate E6 for SA and QE-1.

## Source
Cucumber Gherkin reference and BDD best practices.
