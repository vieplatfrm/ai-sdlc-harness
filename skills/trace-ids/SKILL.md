---
name: trace-ids
description: ID and traceability rules (REQ, ADR, T, TC, Q) for harness artifacts. Use when you define or reference requirements, decisions, tasks or tests.
---
# IDs and traceability (P13)

```
REQ-12 ─▶ @REQ-12 scenario ─▶ ADR-03 / view ─▶ T-04 task ─▶ TC-07 test ─▶ commit "Refs: REQ-12, T-04"
```

- Define an ID in the first cell of a table row (`| REQ-01 | ... |`) or in a heading (`### T-01 ...`).
- Use two digits: REQ-01, T-04, TC-07, ADR-03, Q2.
- Each item points to its upstream IDs in the same row or section:
  - a Gherkin scenario has the tag `@REQ-nn`;
  - a task row lists its REQ-nn;
  - a test case row lists its REQ-nn;
  - a commit footer has `Refs: REQ-nn, T-nn`;
  - the quality report gives a result for every REQ-nn.
- Ranges are allowed in prose: `REQ-04..REQ-07`.
- CI fails an orphan: an item without a link to its upstream ID.
