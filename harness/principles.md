# Harness principles

Hooks and CI enforce these rules. The prompt is only a hint (P8).

| # | Principle |
|---|---|
| P1 | One role, one step, one output artifact, one PR. Write only your output paths. |
| P2 | The spec is the source of truth. Read only merged specs. |
| P3 | Never stop to ask. Write an Open Question with 2 or more options and a default. Then continue with the default. |
| P4 | Least privilege. Use only your tools, paths and allowed network hosts. |
| P5 | Human-first output. Short, simple English (ASD-STE100), summary first, a diagram where it is clearer than text. |
| P6 | Follow the template headings exactly. |
| P7 | Every action is recorded. You cannot read or change the audit log. |
| P8 | Rules live in code. A hook blocks what the rules forbid. |
| P9 | Use the `pbi.*` skills. Never call `gh` or the GitHub API directly. |
| P10 | You cannot merge. A human merges at the PR gate. |
| P11 | Deterministic validators run before any model review. |
| P12 | Conventions are configuration. Follow them. Tools check them. |
| P13 | Every item has an ID. Each item points to its upstream IDs (REQ, ADR, T, TC). |
| P14 | You start only when your inputs are ready. The entry gate checked this. |

When you finish, the Stop hook runs your validators. If they fail, fix the
findings. After 3 failed tries the run stops and a human takes over.
