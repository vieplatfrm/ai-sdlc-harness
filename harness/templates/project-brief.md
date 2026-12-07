---
template: project-brief
section_lines:
  PBIs: 40
  Quality targets: 15
no_na:
  - Summary
  - Mission
  - Goals
  - Scope
  - Quality targets
  - PBIs
---
# Project brief: {{project name}}

## Summary
{{3 lines or fewer. What the project is and who it is for.}}

## Mission
> {{The mission from the project issue, word for word.}}

## Goals
Each goal names the question that decided it, for example (Q1).
- {{G-01: a result that the business wants, and how you will know (Q1)}}

## Scope
In scope: {{what the project delivers (Q2)}}.
Out of scope: {{what it does not deliver (Q2)}}.

## Quality targets
| Quality | Target |
|---|---|
| {{Availability}} | {{99.5% in business hours (Q4)}} |
| {{Performance}} | {{pages open in 2 seconds at 200 users}} |
| {{Security}} | {{ASVS level 1}} |

## PBIs
The harness opens one issue for each row after this brief is merged. A person starts a PBI with the `ready` label.

| ID | Title | Summary | Priority | Depends on | Type |
|---|---|---|---|---|---|
| {{P-01}} | {{Foundation: deployment base}} | {{one sentence: what it builds}} | {{high}} | {{none}} | {{technical}} |
| {{P-02}} | {{Product catalog}} | {{one sentence: what the user can do}} | {{high}} | {{P-01}} | {{business}} |

Type: `business` (default) or `technical`. A technical PBI has no business behaviour to specify (infrastructure, tooling, the deployment base): the TL writes its requirements and no BA is involved.

## Risks
{{Risks to the project, or N/A: <reason>.}}

## Open questions
{{Questions in the format below. At least 3: goals, scope, quality targets, and what the mission leaves open.}}

<!--
### Q1. <question about the mission>
Why it matters: <one line: what the answer changes in the goals, scope or targets>

| Option | Result | Cost |
|---|---|---|
| A. <option> | <what the project gets> | <what it costs> |
| B. <option> | <what the project gets> | <what it costs> |

Default used: A
Why the default: <one line: why A is the better choice for this mission>
Reviewer action: choose A or B
-->
