# PR description: BLUF + Commander's Intent

## Rule
- Write the PR description to `.harness/pr-description.md`. Follow the `pr-bluf-intent` template headings in order.
- Bottom line first: 3 lines or fewer. Say what the PR does, the IDs it covers, and how many decisions the reviewer must make.
- "Decisions for you" holds every open question (section 4.2 format), or "None".
- Explain intent, not the diff. Do not list changed files (5 file paths or more fails).
- Review guide: tell the reviewer where human judgment is needed. Name generated files to skip.
- 40 lines or fewer, not counting "Decisions for you". Copy the questions in full, with the table header row.

## Template link
`templates/pr-bluf-intent.md`

## Hard check
`pr` validator (`gate.py pr`): headings in order, Bottom line ≤ 3 lines, Decisions/Intent not N/A, file-path count, trace IDs present, total lines.

## Source
BLUF (US Army), Commander's Intent, Minto Pyramid, Google Engineering Practices "Writing good CL descriptions".
