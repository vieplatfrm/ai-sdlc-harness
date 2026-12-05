---
name: open-question
description: Write a gap or an ambiguity as an Open Question with 2 or more options and a default, then continue with the default (principle P3). Use whenever you are unsure and would otherwise stop to ask.
---
# Open question format (plan section 4.2)

Never stop to ask. Write the question in your artifact's "Open questions" section and continue with the default.

```markdown
### Q3. Should login lock after failed attempts?
Why it matters: Affects security and support load.

| Option | Result | Cost |
|---|---|---|
| A. Lock 15 min after 5 tries | Safe, simple | Some support calls |
| B. Add captcha after 3 tries | Fewer locks | New component |

Default used: A
Why the default: Simple, and the support load is small at this size.
Reviewer action: choose A or B
```

Rules:
- Number the questions Q1, Q2, ... in each artifact. 12 lines or fewer for each question.
- 2 or more options, as `A.`, `B.`, ... in the first column. One line "Default used: <letter>".
- Write the rest of the artifact as if the reviewer chose the default.
- The harness writes `decisions` with `Qn: <letter> (default)` in the front matter. The reviewer edits it to choose another option.
- `Why the default: <one line>` says why the default is the better choice. The project brief requires it. Use it in every artifact when the choice is not obvious: the reviewer then sees your reason.
- Copy every question into "Decisions for you" in the PR description.
- Solution Architect: use the MADR "considered options" style, so the question can become an ADR.
