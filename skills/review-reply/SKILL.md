---
name: review-reply
description: Answer the reviewers of your harness PR. Use when .harness/review.json exists (a review run). Change your outputs where a reviewer is right, then write one reply per open item to .harness/replies.json.
---
# Answer your reviewers

A review run starts when a person reviews or comments on your PR. The runner wrote the open items to
`.harness/review.md` (to read) and `.harness/review.json` (the ids). You are on the PR branch. Your
outputs from the earlier run are in place.

## Steps
1. Read `.harness/review.md`. Each item has an id (`t…` line thread, `c…` PR comment, `r…` review).
   Earlier replies of yours are marked "you (earlier reply)".
2. Read the files and lines that each item names. Read the PBI again if the comment is about scope.
3. For each item, choose one action:

| Action | When | What you do |
|---|---|---|
| `changed` | The reviewer is right. | Change your output. Say what changed, in one or two sentences. |
| `answered` | It is a question. | Answer it. Name the section, ID (`US-03`, `@REQ-04`) or PBI fact. |
| `declined` | You do not agree. | Give the reason and one fact. Do not change the output. |
| `question` | The comment is not clear. | Ask one question back. Give options when you can. |
| `handoff` | A later role owns the work (for example, the BA draws the user-flow diagram). | Add `to` (the step id, such as `requirements`) and `request` (one line: what that role must do). Say who will do it. The harness records it in `specs/<pbi>/handoffs.md`, and that role must answer it. |

   An item can have a part for you and a part for a later role (for example, "which cache, and for how
   long?": the BA writes the freshness requirement, the SA chooses the cache). Then do your part with
   `changed` or `answered`, and add `to` and `request` for the rest. Do not write "the SA chooses it"
   without `to`: the later role does not read your PR, so the request is lost. The validator checks this.

4. Write `.harness/replies.json`:

```json
[
  {"id": "t1234", "action": "changed", "body": "I split US-02 into US-02 and US-05. Each story has one goal now."},
  {"id": "c5678", "action": "answered", "body": "Guest checkout is out of scope. See the Out of scope section, item 2."},
  {"id": "r9012", "action": "handoff", "to": "requirements", "request": "Draw a user-flow diagram for US-01 to US-03.",
   "body": "The BA owns the user-flow diagram. I passed this request to the BA."},
  {"id": "t3456", "action": "changed", "to": "solution", "request": "Choose the cache for the product list and say why.",
   "body": "I added REQ-17: changed data shows in 5 minutes or less. The SA chooses the cache. I passed this to the SA."}
]
```

5. If the PR scope changed, write `.harness/pr-description.md` again. If not, do not write it.
6. Check the replies: `python3 "$HARNESS_HOME/harness/gates/gate.py" replies --role "$HARNESS_ROLE"`. Then run the `self-check` skill.

## Rules
- One reply for each item. Use only the ids in `.harness/review.md`.
- A reply has 5 lines or fewer (`budgets.review_reply_lines`). STE sentence rules apply.
- `changed` needs a real change in your outputs. The validator checks this.
- Do not resolve threads, post comments or call `gh`. The runner posts your replies, after the push.
- Do not write front matter facts. A reviewer chooses an Open Question option with a line of its own, such
  as `Q2: B`. The harness writes that choice into `decisions` and into the question's `Reviewer action:`
  line (`Reviewer action: B (reviewer …)`, the same value) when it commits. Do not change `Default used:`: it records your default,
  and the reviewer's choice overrides it. Change the rest of the text (requirements, tasks, scenarios) to
  match the choice. Do not ask the reviewer to set it again. If the choice is not on a line of its own, ask
  the reviewer to write it as `Q2: B`.
- A reviewer's decision wins over your earlier choice. If it breaks a rule of the harness, use `declined` and
  name the rule.
