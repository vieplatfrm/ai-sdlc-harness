# Agentic SDLC Harness: Plan v1.1

## 0. How to review

1. Read the principles (section 1). All other sections come from them.
2. Check the decision log (section 12). **Decided** rows come from your answers. **Default** rows are not confirmed yet. Change any of them.
3. Everything else describes how the plan will be built. Comment only where you disagree.

---

## 1. Principles

| # | Principle | Hard enforcement |
|---|---|---|
| P1 | One role, one step, one output artifact, one PR. | A hook checks that the PR changes only the files the role is allowed to write. |
| P2 | The spec is the source of truth. The PR is the handover. | The next agent reads only merged specs. |
| P3 | Never stop to ask. Write an Open Question with options and a default, then continue with the default. | The validator fails a question that has fewer than 2 options or no default. |
| P4 | Least privilege. Each role gets only the tools, paths, skills and network it needs. | Per-agent tool allow-list, path guard and network allow-list. |
| P5 | Human-first output. Everything a human reads is short, in simple English (ASD-STE100), puts the summary first, and uses a diagram where a diagram is clearer than text. This covers specs, PR descriptions, questions, review replies, commit messages and notes. PR descriptions explain intent, not the diff. Raw audit logs and code are not included. | STE linter (sentence length, banned words). Configurable length budgets (section 7). Summary of 3 lines or fewer at the top. PR description has the required intent headings. Diagram present where the template asks for one. |
| P6 | Templates are configuration, not prompt text. | The artifact is validated against the headings in its template. |
| P7 | Every action is recorded. | Hooks write to an append-only audit log. The agent cannot turn them off. |
| P8 | Rules live in code. A prompt is a hint. A hook is a rule. | Each principle maps to a hook or a CI check. |
| P9 | The PBI system sits behind an adapter. | Agents call `pbi.*` skills, never `gh` or Jira directly. |
| P10 | Humans decide only at PR gates. | Agents cannot merge. Branch protection requires a human approval. |
| P11 | Check with code first, and with a model second. | Deterministic validators run before any LLM review. |
| P12 | Conventions and standards are configuration. Agents follow them. Tools check them. | Commit hook, linters, analyzers, branch guard, template validators. |
| P13 | Every item has an ID. Each downstream artifact points to its upstream IDs. | A CI check finds orphans: no requirement, scenario, task, test or commit without a link. |
| P14 | A step starts only when its inputs are ready. Code checks "ready", not trust. | Entry gate checks E1–E8 (section 2.1) run before the agent starts. The same script runs in CI and on a local machine. |

---

## 2. Workflow

```
              SPECS REPO                                CODE REPO
PBI (GitHub Issue, label: ready)
   │
[PO]──PR──▶ product.md
[BA]──PR──▶ requirements.md
[SA]──PR──▶ solution.md (+ ADRs)       stronger model
[TL]──PR──▶ plan.md
[QE-1]─PR─▶ test-spec.md               before Dev (test-first)
                │
                │ merge ─▶ entry gate (section 2.1)
                ▼
[Dev] ───────────────────────────────▶ feature/<pbi>-<task> from develop
                                        small conventional commits
                                        PR ──▶ develop (one task per PR)
[QE-2]──PR──▶ quality-report.md ◀────── reads code PRs, runs tests
   │
   ▼
 done
```

Rules:

- Every spec PR needs a human merge.
- Each merge **triggers** the entry gate of the next role. The role runs only if the gate passes.
- If the reviewer rejects a PR, the same role runs again with the review comments as input.
- A failed validator gives the agent **3 tries**. After 3 tries, the run stops and the PR is marked `needs-human`. This is the only case where the flow stops.
- If the reviewer chooses an option that is not the default, downstream specs are marked `stale` and run again.

### 2.1 Entry gate: are the inputs ready?

A merge says only that something changed. The entry gate decides if the next step can start. This is the "Entry" of the ETVX model (Entry, Task, Validation, eXit) and the Scrum Definition of Ready, applied to each step. The exit validators of step N and the entry gate of step N+1 read the same facts.

**The facts: front matter in each artifact.**

```yaml
---
artifact: solution
pbi: 123
status: approved            # draft | approved | stale
harness_version: 1.1.0
upstream:
  requirements.md: 9f2c1ab  # git blob SHA of the input this artifact was built from
decisions:
  Q1: A (default)           # the reviewer edits this to choose another option
---
```

**The checks.** Each role's inputs come from `roles.*.inputs` (section 6).

| # | Check | Fails when |
|---|---|---|
| E1 | Every input exists on the default branch | A file is missing |
| E2 | Every input has `status: approved` | An input is `draft` or `stale` |
| E3 | Every input passed its validators on that commit | CI status is not green |
| E4 | Every question in every input has a recorded choice | A `Q` has no value in `decisions` |
| E5 | Inputs agree: each `upstream` SHA equals the current SHA of that file | An input was built from an older upstream |
| E6 | Every upstream ID that this role must cover exists | Example: a `REQ` has no scenario before QE-1 starts |
| E7 | Joins are complete (`per: task`, `all-tasks-of`) | QE-2 starts while a task PR is still open |
| E8 | No other run for this PBI and role is active | Another run holds `concurrency: pbi-<id>-<role>` |

**When the gate fails, the flow waits. It does not ask (P3).**

```
merge ─▶ entry gate ─┬─ pass ─▶ run role ─▶ exit validators ─▶ PR
                     └─ fail ─▶ label PBI "harness:waiting", comment the failed checks,
                                log event "entry_blocked". No agent run, no cost.
                                The next merge of any input runs the gate again.
```

- Waiting is normal (for example, QE-2 waits for the last task). It does not count toward the 3 tries.
- If an E3 or E5 failure does not clear in 24 hours, the PBI gets the label `needs-human`.
- **Stale propagation (D11, D25).** When a spec merges with a new SHA, a job follows the `upstream` links and sets `status: stale` on every downstream artifact. E2 then blocks those roles until they run again.

### 2.2 Run the gate locally

The gate is a Python CLI in the harness repo. CI and humans run **the same code**, so a local result matches CI.

```bash
# from the specs repo folder
python harness/gates/gate.py entry --role sa --pbi 123

# with the code repo, machine-readable result
python harness/gates/gate.py entry --role qe2 --pbi 123 --code-repo ../app --json

# no network
python harness/gates/gate.py entry --role sa --pbi 123 --offline
```

| Item | Rule |
|---|---|
| Dependencies | Python ≥ 3.11 standard library + PyYAML only. Runs with `python`, `uv run` or `pipx run`. |
| Config | Reads `harness.yaml`, then merges `harness-overrides.yaml` from the repo, the same as CI |
| Source of facts | Local git, the default branch by default. `--ref <branch>` checks a work branch before you open a PR. |
| Network checks | E3, E7 and E8 call GitHub with `gh auth token` or `GITHUB_TOKEN` |
| `--offline` | E3, E7 and E8 report `SKIPPED`, never `PASS`. The result is `PASS (partial)`. |
| Output | A short table for humans. `--json` for tools and CI. |
| Exit codes | `0` ready · `1` not ready (waiting) · `2` config or usage error |
| CI use | The first job of `run-role.yml` runs `gate.py entry ... --json` and stores the JSON in the audit log |

Example output:

```
Entry gate: role=sa pbi=123                       result: NOT READY
E1 inputs exist            PASS
E2 inputs approved         FAIL  requirements.md status=draft
E3 validators green        PASS
E4 questions decided       FAIL  requirements.md Q2 has no decision
E5 upstream not stale      PASS
E6 trace IDs present       PASS
E7 joins complete          PASS  (n/a for sa)
E8 no active run           PASS
```

Later, the same CLI gets `gate.py exit ...` for the exit validators (phase 2). One tool then covers both gates.

---

## 3. Roles

| Role | Model | Reads | Writes | Core skills |
|---|---|---|---|---|
| Product Owner | standard | PBI | `product.md`: problem, value, scope, out of scope, user stories | `pbi.read`, `write-spec`, `invest-check` |
| Business Analyst | standard | `product.md` | `requirements.md`: Gherkin scenarios, rules, NFR targets | `elicit-gaps`, `write-spec`, `gherkin`, `diagram` |
| Solution Architect | **stronger** | `requirements.md`, codebase | `solution.md`: views, decisions, threats, NFR answers. ADRs. | `adr`, `diagram`, `codebase-survey`, `threat-model` |
| Technical Lead | standard | `solution.md` | `plan.md`: tasks, order, Definition of Done | `task-split`, `risk-check` |
| Quality Engineer, step 1 | standard | all specs | `test-spec.md`: cases from scenarios, test data, how to run | `test-design`, `trace-criteria` |
| Developer | standard | `plan.md`, `test-spec.md` | Code, tests, `dev-notes.md` | `implement`, `test-first`, `commit-style` |
| Quality Engineer, step 2 | standard | all specs, code PRs | `quality-report.md`: criteria traced to tests, defects, verdict | `run-tests`, `review-diff`, `trace-criteria` |

The exact input and output paths are in `roles.*.inputs` and `roles.*.outputs` (section 6). If this table and the config are different, the config is correct.

The Technical Lead and the Developer are separate agents.

Each role writes questions only inside its own artifact.

---

## 4. PR description and question format

### 4.1 PR description (default style: `bluf-intent`)

The diff shows **what** changed. The description explains **why**, and **what the reviewer must decide**. It does not list the changed files.

```markdown
## Bottom line                    ≤ 3 lines
Adds login lock rules for REQ-04..REQ-07. You must decide 2 questions.

## Decisions for you              questions in the section 4.2 format, or "None"
### Q1. ...
### Q2. ...

## Intent                         Commander's Intent
- Problem: <what is wrong or missing, and who it affects>
- Goal: <the end state when this is merged>
- Not in scope: <what this PR does not try to do>

## Approach                       Google CL description
- Chosen: <the approach, in 1–3 lines>
- Rejected: <option> because <reason>
- Known limits: <shortcomings>

## Risk and impact
<what can break, who is affected, how to undo it>

## Review guide
1. Read <file / section> first. It holds the main decision.
2. Check <file / section>.
Skip: <generated files, e.g. diagrams/*.svg>

## Evidence
Validators: pass · Tests: 42 pass · Trace: REQ-04..07 → TC-11..18

## Links
PBI #123 · Upstream spec PR #45 · Run log <url>
```

- The order follows BLUF and the Minto Pyramid: the answer first, then the reasons.
- **Review guide** tells the reviewer where human judgment is needed. Generated files (rendered SVGs, lock files) are marked `linguist-generated` in `.gitattributes`, so GitHub collapses them in the diff.
- Each section has an optional `N/A: <reason>`, except Bottom line, Decisions and Intent.
- Other styles: `google-cl` (summary line + what/why body) and `sbar` (Situation, Background, Assessment, Recommendation).

### 4.2 Question format

This is the main mechanism of the workflow. Every gap becomes a choice for the reviewer.

```markdown
### Q3. Should login lock after failed attempts?
Why it matters: Affects security and support load.

| Option | Result | Cost |
|---|---|---|
| A. Lock 15 min after 5 tries | Safe, simple | Some support calls |
| B. Add captcha after 3 tries | Fewer locks | New component |
| C. No lock | Fastest | Does not meet policy |

Default used: A
Reviewer action: choose A, B or C
```

- All questions go in the "Decisions for you" section of the PR description, and in the artifact.
- The reviewer replies on the PR and merges.
- A review or comment on the PR starts the role agent again (section 4.3). It answers in the thread.
- Every question gets a value in the artifact's `decisions` front matter (section 2.1). The default is pre-filled. The reviewer edits it to choose another option. CI blocks the merge if a value is missing.
- The Solution Architect's questions use the MADR "considered options" format, so each one can become an ADR.

### 4.3 PR discussion

The role agent that opened a PR answers its reviewers. The agent never posts: it writes the replies to a file,
and the runner posts them after the push (P4).

| Item | Rule |
|---|---|
| Trigger | Every human review (commented or changes requested) or PR comment on a harness branch. Not approvals, bots or the harness's own replies. |
| Open items | Unresolved threads whose last comment is by a person. PR comments and review bodies that no harness reply names. |
| Reply actions | `changed`, `answered`, `declined` (reason and one fact), `question` |
| Reply budget | ≤ 5 lines (`budgets.review_reply_lines`), STE rules. One reply per open item. `changed` needs a change. |
| Commit | Every reply of a run that pushed names the commit: `(answered, commit aa6586c)`. |
| Marker | `<!-- harness:reply-to:<item id> run:<run_id> -->` on every reply. The harness finds its own replies by it. |
| Decisions | A reviewer chooses an option with a line of its own: `Q2: B`. The harness writes it into `decisions` (`B (reviewer <login>, PR #<n>)`) when it commits; a thread choice applies to that thread's file. An unknown question or option is ignored. The agent changes the text to match. |
| Handoff | A later role owns the request (for example, the BA draws the user-flow diagram). The reply has action `handoff`, `to` (a later spec role) and `request` (one line). The harness adds a row `H-nn` to `specs/<pbi>/handoffs.md` and commits it with the PR; the reply names the id. Only the harness writes that file. Any reply can also hand off: `changed` or `answered` with `to` and `request` does its own part and passes the rest on. A reply that says a later role chooses or decides something, with no `to`, fails the `replies` check (G42). |
| Handoff answer | The role named in `to` sees its open handoffs in its prompt and answers each one in `.harness/handoff-answers.json` (`done` or `declined`, ≤ 5 lines). The Stop hook and finish do not pass without an answer. The harness writes the answer into the file. |
| Loop guard | `review.max_agent_rounds` (default 5) agent rounds per PR, then `needs-human`. |
| Nothing to answer | The run stops before the agent. No cost. |

---

## 5. Repositories and distribution

The harness is **not copied** into other repos. It is a Claude Code plugin plus a reusable GitHub Actions workflow. Each consumer repo pins one version tag.

```
harness repo (this repo, tagged vX.Y.Z)
  .claude-plugin/
    plugin.json            plugin name and version
    marketplace.json       lets local Claude Code install it
  agents/                  one file per role
  skills/                  shared and role skills
  hooks/hooks.json         governance hooks (section 9)
  harness/
    harness.yaml           defaults
    principles.md
    templates/
    instructions/
    adapters/
    validators/
    gates/
      gate.py              entry gate CLI (section 2.2)
      checks/              one module per check (e1_exists.py ... e8_concurrency.py)
      github_client.py     used by E3, E7, E8 only
    audit/
      publish.py           sends a run folder to the audit sink (section 11.1)
  .github/workflows/
    run-role.yml           reusable: runs one role for one PBI
    validate.yml           reusable: CI checks for any spec or code PR

specs repo                                code repo
  .github/workflows/harness.yml  ─┐        .github/workflows/harness.yml  ─┐
  harness-overrides.yaml          │        harness-overrides.yaml          │
  .claude/settings.json (opt.)    │        .editorconfig, eslint, prettier │
  specs/<pbi-id>/...              │        src/, tests/                    │
                                  └── uses: org/harness/...@vX.Y.Z ◀──────┘

audit repo (<org>/<audit_repo>, append-only)
  runs/YYYY/MM/DD/pbi-<id>/<run_id>/     events.jsonl, gate.json, transcript.jsonl.gz, meta.yaml
```

**How one step runs in CI:**

```
merge in specs repo
   │
   ▼
harness.yml ──calls──▶ run-role.yml@vX.Y.Z
                          │ 1. check out the harness at vX.Y.Z into $RUNNER_TEMP (outside the workspace)
                          │ 2. check out the specs repo (and the code repo for Dev / QE-2)
                          │ 3. merge harness.yaml + harness-overrides.yaml
                          │ 4. claude -p --plugin-dir $RUNNER_TEMP/harness ...
                          ▼
                       PR opened by the role
```

- The agent cannot edit the agents, hooks or validators. They are outside its writable paths (P4, P7).
- The version tag is logged as `harness_version` in every audit record.
- Humans who use Claude Code locally can turn on the same plugin through `.claude/settings.json` in the repo. The repo's own `.claude/` content stays separate from the harness.
- The Developer and QE-2 steps get a token for the code repo only. A token cannot be limited to `feature/*`. Rulesets on all other branches (section 5.1) and the branch guard hook (section 9) give that limit.
- Every audit record contains both repo names and both PR links.
- **Phase 1 must prove** that plugin hooks and agents load in headless CI with the `--plugin-dir` flag. If they do not, the fallback is to pass the harness settings file with `--settings`.

**PBI adapter contract.** It is the same for every system: `get_item`, `comment`, `set_status`, `open_pr`, `link`. GitHub comes first. Jira and Azure DevOps come later.

### 5.1 GitHub adapter setup

```
GitHub Project (<org>, project #N)  ◀── status sync ──┐
   │ items = Issues (PBIs)                                   │
   ▼                                                         │
issue repo ── label "ready" ──▶ Actions ──▶ harness ─────────┤
specs repo  ◀── spec PRs ────────────────────────────────────┤
code repo   ◀── feature PRs ─────────────────────────────────┘
                all calls use one GitHub App token
```

**Steps (once per organization):**

1. **Create a GitHub App** in the `<org>` organization. Install it only on the issue, specs and code repos.

   | Permission | Level | Used for |
   |---|---|---|
   | Repository: Contents | Read & write | Push branches |
   | Repository: Pull requests | Read & write | Open PRs, comment |
   | Repository: Issues | Read & write | Read PBIs, set labels, comment |
   | Repository: Checks, Actions, Commit statuses | Read | Gate checks E3, E8 |
   | Repository: Metadata | Read | Required by GitHub |
   | Organization: Projects | Read & write | Update the Status field |

2. **Store secrets.** Add `HARNESS_APP_ID` and `HARNESS_APP_PRIVATE_KEY` as organization secrets for those repos. Each workflow creates a short-lived token with `actions/create-github-app-token`, limited to the repos that the step needs.
3. **Add rulesets.** `main`, `develop`, `release/*` and `hotfix/*` require a PR, a human approval and green checks. The App is **not** on the bypass list. This is how agents cannot merge (P10).
4. **Prepare the Project.** Add the Status options from `status_map` (section 6). The "Harness step" field is optional.
5. **Create the audit repo and its App.** Create `<org>/<audit_repo>`. Create a second App, `harness-audit`, with Contents: Read & write on that repo only. Store `HARNESS_AUDIT_APP_ID` and `HARNESS_AUDIT_APP_PRIVATE_KEY`. Add a ruleset on `main`: no force push, no deletion, only this App can push (section 11.1).
6. **Check the setup** from your machine: `python harness/gates/gate.py doctor`. It checks the token, permissions, repo access, the project number, the fields and the status names. It also checks that the specs and code repos can call the harness reusable workflows: the pinned ref exists, a private harness repo shares its workflows with the organization, and the code repo's default branch has the harness workflow (PR comment triggers run from it). Locally it uses `gh auth token`.

**Rules:**

- **Do not use the built-in `GITHUB_TOKEN`.** A PR that it opens does not start other workflows, so CI and the next step do not run. It also cannot reach Projects or other repos.
- **The trigger is a label, not a Project field change.** GitHub Actions cannot start a workflow from a Project field change. The harness reads the `ready` label, then writes the Status field itself. The Project board shows the state. It does not control the flow.
- **The Project is owned by the organization.** GitHub Apps cannot reach user-owned Projects.
- **For one human on a local machine**, `gate.py` and the adapter use `gh auth token`. That token must have the `project` and `repo` scopes (`gh auth refresh -s project`).

---

## 6. Configuration: `harness.yaml`

```yaml
harness_version: 1.0.0

pbi:
  adapter: github                    # github | jira | azuredevops
  github:
    owner: <org>
    issue_repo: <org>/<repo-with-pbis>
    trigger_label: ready             # adding this label starts the PO step
    labels:
      waiting: harness:waiting
      needs_human: needs-human
      stale: harness:stale
    project:
      owner_type: organization       # GitHub Apps cannot reach user-owned Projects
      number: 7                      # from the URL: /orgs/<org>/projects/7
      status_field: Status
      status_map:                    # harness state: your Status option name
        ready: Ready
        in_progress: In progress
        waiting: Waiting
        needs_human: Needs human
        in_review: In review
        done: Done
      step_field: Harness step       # optional single-select field: PO, BA, SA, ...

repos:
  specs: <org>/<specs-repo>
  code: <org>/<code-repo>

auth:
  github:
    type: app                        # app | pat (D27)
    app_id_secret: HARNESS_APP_ID
    private_key_secret: HARNESS_APP_PRIVATE_KEY

runner:
  type: github-actions               # Claude Code headless mode
  trigger: on-merge
  retry_limit: 3

models:
  default: standard
  solution_architect: strong

review:
  human_merge: every-step

roles:
  po:
    inputs:
      - pbi
    outputs:
      - path: specs/{pbi}/product.md
        template: product
        validators:
          - template
          - ste
          - budget
          - questions

  ba:
    inputs:
      - product.md
    outputs:
      - path: specs/{pbi}/requirements.md
        template: requirements
        validators:
          - template
          - ste
          - budget
          - questions
          - gherkin
          - iso29148
      - path: specs/{pbi}/diagrams/ba-*
        kind: diagram

  sa:
    inputs:
      - requirements.md
    outputs:
      - path: specs/{pbi}/solution.md
        template: solution-4plus1
        validators:
          - template
          - ste
          - budget
          - questions
          - views
          - asvs
      - path: specs/{pbi}/adr/*.md
        template: adr-madr
        optional: true
      - path: specs/{pbi}/diagrams/sa-*
        kind: diagram

  tl:
    inputs:
      - solution.md
    outputs:
      - path: specs/{pbi}/plan.md
        template: plan
        validators:
          - template
          - ste
          - budget
          - questions
          - trace

  qe1:
    inputs:
      - requirements.md
      - solution.md
      - plan.md
    outputs:
      - path: specs/{pbi}/test-spec.md
        template: test-spec
        validators:
          - template
          - ste
          - budget
          - trace

  dev:
    per: task
    inputs:
      - plan.md
      - test-spec.md
    outputs:
      - repo: code
        branch: feature/{pbi}-{task}
        paths:
          - src/**
          - tests/**
        validators:
          - commits
          - lint
          - tests
          - trace
      - repo: code
        path: docs/dev-notes/{pbi}-{task}.md
        template: dev-notes

  qe2:
    inputs:
      - test-spec.md
      - code_prs: all-tasks-of(plan.md)
    outputs:
      - path: specs/{pbi}/quality-report.md
        template: quality-report
        validators:
          - template
          - ste
          - budget
          - trace

budgets:                             # P5. Over budget: see D24
  sentence_words:
    procedure: 20
    description: 25
  summary_lines: 3
  section_lines: 15                  # a template can set its own per section
  question_lines: 12
  review_reply_lines: 5
  commit_subject_chars: 72
  pr_description:
    lines: 40
    bottom_line_lines: 3
  artifact_lines:
    product: 80
    requirements: 200
    solution: 250
    plan: 120
    test-spec: 200
    quality-report: 120

instructions:
  language: ste100
  pr_description: bluf-intent        # bluf-intent | google-cl | sbar
  product:
    stories: user-story
    ready: dor
    check: invest
  requirements:
    format: gherkin
    quality: iso29148
    nfr_model: iso25010
  solution_design:
    views: 4plus1
    decisions: madr
  security:
    threat_model: stride
    controls: asvs-5.0.0
    level: L1
  diagrams:
    notation: excalidraw             # excalidraw | diagram-design
    per_view:                        # empty = notation for every view
      # process: diagram-design
    render:
      - svg
    fonts: system
  planning:
    dod: true
    one_task_per_pr: true
  testing:
    model: pyramid
    bdd:
      csharp: reqnroll
      javascript: cucumber-js
  commits:
    style: conventional
    max_lines: 300
    max_files: 10
  coding:
    - csharp
    - javascript
  branching: gitflow

templates:
  source: harness                    # the code repo can override

audit:                               # section 11.1
  sink: git-repo                     # git-repo | s3 | azure-blob (D28)
  git_repo:
    repo: <org>/<audit-repo>
    branch: main
    app_id_secret: HARNESS_AUDIT_APP_ID
    private_key_secret: HARNESS_AUDIT_APP_PRIVATE_KEY
  layout: runs/{yyyy}/{mm}/{dd}/pbi-{pbi}/{run_id}/
  hash_chain: true
  redact:
    - github_token
    - private_key
    - env_values
  transcript:
    keep: true
    compress: gzip
  local:
    path: ~/.harness/audit/
    upload: false
  retention_days: 0                  # 0 = keep forever (D29)
```

**What `roles.*.outputs` drives.** One config gives four rules:

| Use | Principle |
|---|---|
| PreToolUse path guard: a role can write only to its `outputs` paths | P1, P4 |
| Exit gate: run exactly the listed `validators` on each output. A missing output that is not `optional` fails. | P6, P11 |
| Front matter: the harness writes the `upstream` SHAs of the role's `inputs` into each output | P13, P14 |
| Config check at load time: every `inputs` item is an `outputs` item of an earlier role (or `pbi`), and no two roles write the same path | Finds a broken chain before any run |

**Override order:** the harness default, then the code repo (`harness-overrides.yaml`), then the role. The code repo owns its coding conventions.

---

## 7. Instruction catalog

Each instruction file has four parts: **Rule** (short, for the agent), **Template link**, **Hard check** and **Source**. The harness loads only the files that the configuration selects.

| Slot | Options | Default | Role | Hard check |
|---|---|---|---|---|
| Doc language | `ste100` | on | All | Sentence length, banned-word list |
| Length budgets | numbers in `budgets:` | see below | All | Line and word counts for each artifact, section, PR and reply |
| PR description | `bluf-intent`, `google-cl`, `sbar` | `bluf-intent` | All | Required headings in order. Bottom line ≤ 3 lines. No file-by-file list (more than 5 file paths fails). Trace IDs present. |
| Product | user story, DoR, INVEST | on | PO | Template headings, DoR checklist |
| Requirement format | `gherkin` | on | BA | Gherkin linter. Each scenario has an `@REQ-nn` tag. |
| Requirement quality | `iso29148` | on | BA | Banned vague words ("fast", "easy", "etc.", "as appropriate"), one-statement check, then an LLM review |
| Non-functional model | `iso25010` | on | BA, SA, QE | Each characteristic has a measurable target or `N/A: <reason>` |
| Solution views | `4plus1`, `c4`, `arc42` | `4plus1` | SA | Scenarios view is required. Other views are present or `N/A: <reason>`. |
| Decision records | `madr`, `nygard`, `y-statement` | `madr` | SA | ADR template headings |
| Security | `stride` + `asvs` | `asvs-5.0.0`, L1 | SA, QE | Each threat links to an ASVS ID (`v5.0.0-x.y.z`). The version matches the config. |
| Diagrams | `excalidraw`, `diagram-design` | `excalidraw` | All | Section 8 |
| Planning | DoD, one task per PR | on | TL | Each task lists its `@REQ` tags |
| Testing | `pyramid`, `iso29119` | `pyramid` | QE, Dev | Scenarios become executable tests (Reqnroll, Cucumber.js) |
| Commits | `conventional` | on | Dev | `commit-msg` hook, size guard, CI |
| Coding | `csharp`, `javascript` | both | Dev | `dotnet format --verify-no-changes` + Roslyn analyzers. `eslint` + `prettier --check`. |
| Branching | `gitflow` | on | Dev | Branch guard (section 9) |
| Workspace | `worktree`, `in-place` | `worktree` | All | The runner makes the worktree or switches the clone and back. CI uses its checkout in place. |

**Length budgets.** Defaults are below. Every value can be changed in `harness.yaml`, in `harness-overrides.yaml`, or for one section in a template's front matter.

| Item | Default budget |
|---|---|
| Sentence | ≤ 20 words (procedure), ≤ 25 words (description), as in STE |
| Summary at the top of an artifact | ≤ 3 lines |
| Template section | ≤ 15 lines, or `N/A: <reason>` |
| One question | ≤ 12 lines, with the options table |
| PR description | ≤ 40 lines. Bottom line ≤ 3 lines. |
| Review reply by an agent | ≤ 5 lines |
| Commit subject | ≤ 72 characters |
| Whole artifact | product 80, requirements 200, solution 250, plan 120, test-spec 200, quality-report 120 lines |

Code blocks, Gherkin scenarios and tables count as lines, but not as sentences. Diagrams do not count.

**Git flow boundary.** Agents do feature work only. Humans own `release/*`, `hotfix/*` and `main`. Spec PRs use `spec/<pbi>/<role>` branches from `main` in the specs repo, because specs have no release cycle.

```
harness/instructions/
  language/      ste100.md
  pr/            bluf-intent.md  google-cl.md  sbar.md
  product/       user-story.md  dor.md  invest.md
  requirements/  gherkin.md  iso29148.md  iso25010.md
  solution/      4plus1.md  c4.md  arc42.md  adr-madr.md  adr-nygard.md  adr-y.md
  security/      stride.md  asvs.md
  diagrams/      excalidraw.md  diagram-design.md
  planning/      dod.md
  testing/       pyramid.md  iso29119.md
  commits/       conventional.md
  coding/        csharp.md  javascript.md
  branching/     gitflow.md
  workspace/     worktree.md  in-place.md
```

---

## 8. Diagrams

| Option | Skill | Source file | Notes |
|---|---|---|---|
| `excalidraw` **(default)** | [coleam00/excalidraw-diagram-skill](https://github.com/coleam00/excalidraw-diagram-skill) | `.excalidraw` (JSON) | Freeform. The agent must render, look and fix in a loop. Needs `uv`, Playwright and Chromium. |
| `diagram-design` | [cathrynlavery/diagram-design](https://github.com/cathrynlavery/diagram-design) | `.html` (with SVG) | MIT license. 52 fixed types (sequence, state, UML class, deployment, traceability and others). |

Mermaid is **not** used.

**How a diagram reaches the reviewer.** GitHub cannot show `.excalidraw` or `.html` inside a PR, so every diagram is rendered to SVG and linked from the spec.

```
agent ──▶ view-logical.excalidraw ──render──▶ view-logical.svg
                                                  │
spec.md ── ![Logical view](diagrams/view-logical.svg) ◀┘
```

**Hard checks:**

- Every diagram source has an SVG next to it. The SVG stores the hash of its source, so an old SVG fails.
- Every diagram that a spec links to exists.
- A spec that contains a ` ```mermaid ` block fails.
- Each required 4+1 view has a diagram or `N/A: <reason>`.
- The render loop has a limit of 3 tries. After that, the PR is marked `needs-human`.

**Supply-chain controls:**

- **Excalidraw skill has no license.** Do not copy it into the harness repo. Install it from upstream at a pinned commit SHA.
- **The renderer loads `@excalidraw/excalidraw` from esm.sh at an unpinned version.** Override the render template with a pinned version or a local bundle. Allow `esm.sh` on the network only during the render step.
- **diagram-design loads Google Fonts by default.** Set `fonts: system` so it makes no network calls.

**Risk.** There is no text fallback. A broken render setup stops every spec PR that has a diagram. So phase 1 proves the render step in CI first.

---

## 9. Governance as code

```
agent action ──▶ Hook (stops early) ──▶ PR ──▶ CI check (final guard) ──▶ human merge
```

| Hook | Used for |
|---|---|
| Entry gate job (before Claude runs) | Run `gate.py entry` (E1–E8). If it fails, the agent does not start (section 2.1). |
| SessionStart | Create the run ID. Load the principles, the selected instructions and the template. |
| UserPromptSubmit | Log the prompt. |
| PreToolUse | Block writes outside the role's `roles.*.outputs` paths. Block `merge`, force push, secret access, access to `$RUNNER_TEMP/audit`, and network outside the allow-list. **Branch guard:** block commits on `main`, `develop`, `release/*`, `hotfix/*` and wrong branch names. **Commit guard:** format, ≤ 300 lines, ≤ 10 files. Check the token scope for each repo. |
| PostToolUse | Log the result. Run the formatter, analyzer and linter on changed files. |
| SubagentStop / Stop | Run the validators listed in `roles.*.outputs`. Refuse to finish if the artifact fails (3 tries). Check that every commit is conventional, the code PR targets `develop`, and the code PR links to its spec. |
| CI on every PR | Run all validators again, plus the traceability check. This stops anything that got past the hooks. |
| `audit-publish` job (after the run, `if: always()`) | Check the hash chain and push the run folder to the audit repo with the audit App token (section 11.1). |
| GitHub rulesets (not a hook) | Protected branches need a PR, a human approval and green checks. The harness App cannot bypass them (section 5.1). |

---

## 10. Traceability

```
REQ-12 ──▶ @REQ-12 scenario ──▶ ADR-03 / view ──▶ T-04 task ──▶ TC-07 test ──▶ commit "Refs: REQ-12, T-04"
                                                                    │
                                              quality-report.md ◀───┘ (verdict per REQ)
```

- IDs: `REQ-nn`, `ADR-nn`, `T-nn`, `TC-nn`, `Q-nn`.
- Commit footer: `Refs: REQ-12, T-04`.
- CI fails if a requirement, scenario, task, test or commit is not linked.

---

## 11. Audit and evaluation

**Log record** (one JSON line per event):

`run_id, harness_version, template_version, source, pbi_id, role, step, repo, pr_url, timestamp, event, tool, input_hash, result, tokens, cost, artifact_path, prev_hash`

- `source` is `ci` or `local`. `prev_hash` is the SHA-256 of the previous line (hash chain).
- Keep the full transcript for each run. Link it from the PR.
- Tag every run with `harness_version` and `template_version`, so harness versions can be compared later.

### 11.1 Where the audit log lives

Two stages. One sink. The default sink is the repo `<org>/<audit_repo>`.

```
           DURING THE RUN (runner)                      AFTER THE RUN (separate job)
agent ─▶ hooks ─▶ $RUNNER_TEMP/audit/<run_id>/     ─▶  audit-publish job ─▶ <org>/<audit_repo>
                    events.jsonl  (hash chain)          (agent not running,     runs/2026/11/28/pbi-123/<run_id>/
                    gate.json                            own App token)            events.jsonl
                    transcript.jsonl                                               gate.json
                                                                                   transcript.jsonl.gz
                                                                                   meta.yaml
                                     └─ final hash ─▶ PR check summary + PR link to the run folder
```

**Stage 1: during the run**

- Hooks add one JSON line per event to `$RUNNER_TEMP/audit/<run_id>/events.jsonl`. This folder is outside the workspace. The path guard blocks the agent from it.
- **Hash chain.** Each line has `prev_hash`. If a line is removed or changed, the chain breaks. This covers the case where an agent reaches the file with a shell tool.
- The hook masks secrets before the write (tokens, keys, `.env` values). Prompts and tool results stay. Only secret patterns are masked.
- At Stop, the Claude Code session transcript is copied into the run folder.

**Stage 2: after the run**

- The job `audit-publish` in `run-role.yml` runs with `if: always()`. Failed and blocked runs are also logged.
- It uses a second GitHub App token that can write **only** to the audit repo. The role's token cannot write there.
- It checks the hash chain, compresses the transcript, writes `meta.yaml` (`harness_version`, `template_version`, model, repos, PR links, total cost), and pushes one commit.
- It writes the final hash and the link to the run folder in the PR check summary. The PR points to its audit record, and the record can be checked against the PR.

**The audit repo**

- Layout: `runs/YYYY/MM/DD/pbi-<id>/<run_id>/`. The date folders keep each folder small.
- Ruleset on `main`: no force push, no deletion, only the audit App can push. A CI check in the audit repo rejects a commit that changes or deletes an existing file. So the repo is append-only.
- Why a git repo first: no new infrastructure, no extra cost, versioned, readable with normal tools, and the same access model as the other repos.
- The sink can change later: `s3` or `azure-blob` with object lock (write once, read many). The folder layout stays the same, so evaluation tools do not change (D28).

**Local runs**

- `gate.py` and local Claude Code runs write to `~/.harness/audit/<run_id>/` with `source: local`.
- `python harness/audit/publish.py <run_id>` sends a local run to the same sink, if you want it in the evaluation set. By default, local runs are not sent.

**Second stream (phase 5).** Claude Code can export telemetry with OpenTelemetry. Phase 5 can send it to a metrics backend for dashboards. The JSONL in the audit repo stays the source of truth.

**First metrics:**

| Metric | Why |
|---|---|
| Rate of "reviewer chose the default" | Best early signal of agent quality |
| Review time per PR (from open to approval) | The most direct measure of P5 |
| Rate of budget failures | Shows whether the budgets are too tight or too loose |
| Validator pass rate on the first try | Template and instruction quality |
| Questions per PBI | Spec gaps |
| Rework loops per step | Where the flow is weak |
| Cost and time per step | Budget |
| Time waiting at the entry gate | Where the flow waits for humans or for other steps |
| Entry gate failures by check (E1–E8) | Which readiness rule fails most |

**Later:** replay a PBI, score each artifact on a rubric, and compare harness versions.

---

## 12. Decision log

| # | Decision | Choice | Status |
|---|---|---|---|
| D1 | Runner | GitHub Actions + agent CLI headless (Claude Code by default, D30) | **Decided** |
| D2 | Trigger | Merge triggers the next role, through the entry gate | **Decided** |
| D3 | Where specs live | Separate specs repo | **Decided** |
| D4 | QE timing | QE also writes the test spec before Dev | **Decided** |
| D5 | Developer scale | One task per PR | **Decided** |
| D6 | Retry limit | 3 | **Decided** |
| D7 | Review gates | Human merge on every step | **Decided** |
| D8 | Model per role | Stronger model for SA only | **Decided** |
| D9 | Commit size limit | ≤ 300 lines and ≤ 10 files | Default |
| D10 | Spec branches | `spec/<pbi>/<role>` from `main` | Default |
| D11 | Spec changed after Dev started | Run the downstream roles again | Default |
| D12 | Merge into `develop` | Keep commits (no squash) | Default |
| D13 | Conventions owner | Code repo overrides, harness is the fallback | Default |
| D14 | ASVS level | L1. L2 for regulated systems (set per repo). | Default |
| D15 | LLM review of requirement quality | Only after deterministic checks pass | Default |
| D16 | Test binding libraries | Reqnroll (C#), Cucumber.js (JS), set in config | Default |
| D17 | Standard templates location | Harness repo, code repo can override | Default |
| D18 | Keep Mermaid | No, removed | **Decided** |
| D19 | Excalidraw install | Upstream at a pinned SHA | Default |
| D20 | Per-view diagram override | Off: Excalidraw for every view | Default |
| D21 | Rendered images in git | SVG only | Default |
| D22 | Harness distribution | Plugin + reusable workflow, pinned by tag. Not copied into `.claude/`. | Default |
| D23 | PR description style | `bluf-intent` | Default |
| D24 | Over budget | A. Validator fails (counts toward the 3 tries). B. Warning only for the first 2 weeks, then fail. | B. This lets us tune the budgets on real runs first. |
| D25 | How downstream artifacts are marked stale | A. Bot commit on `main` of the specs repo. B. One PR for each stale artifact. | A. Fewer PRs, and the commit is still in the audit log. |
| D26 | Where readiness state lives | A. Artifact front matter, so git is the only source of truth. B. A separate state store. | A |
| D27 | GitHub auth in CI | A. GitHub App, short-lived tokens. B. Personal access token. | A. The Project is owned by `<org>`, so an App can reach it. |
| D28 | Audit sink | A. Git repo `<org>/<audit_repo>`. B. Object storage with object lock. | A. Move to B when size or volume needs it. |
| D29 | Audit retention | A. Keep forever. B. Delete after N days. | A. Evaluation needs the history. |
| D30 | Agent CLI | Provider interface in `harness/providers`: Claude Code (default), Codex, OpenCode, or a configured `command`. `provider:` in config, `HARNESS_PROVIDER` or `--provider`; per-provider `models.map`. OpenCode gets the generated guard plugin, Codex uses its sandbox. | **Decided** |

---

## 13. Delivery phases

| Phase | Scope | Exit check |
|---|---|---|
| 1. Foundation | Harness plugin, reusable workflows, `principles.md`, `harness.yaml`, instruction loader, templates, GitHub adapter, audit hooks, entry gate CLI (`gate.py`), GitHub App + rulesets + `gate.py doctor`, audit repo + audit App + `audit-publish` job, **plugin loads in headless CI**, **diagram render step in CI** | One dummy spec PR passes every validator in CI. A blocked run and a failed run each produce a complete audit folder with a valid hash chain. The entry gate blocks a run with a missing input and a run with a stale input, with the same result locally and in CI. The config check rejects an input that no role outputs. |
| 2. PO and BA | Agents, question format, Gherkin and STE validators | 3 real issues reach a merged `requirements.md` |
| 3. SA, TL, QE-1 | 4+1, MADR, STRIDE/ASVS, task split, test spec | The same 3 issues reach a merged `test-spec.md` |
| 4. Dev and QE-2 | Two-repo tokens, branch and commit guards, linters, traceability CI | One feature reaches `develop` with a QE verdict |
| 5. Evaluation | Replay, rubric scoring, metrics dashboard | Two harness versions compared on the same PBIs |
| 6. More adapters | Jira, then Azure DevOps | One PBI runs end to end on each system |

---

## 14. Sources

| Standard or tool | Used for |
|---|---|
| ASD-STE100 Simplified Technical English | Doc language |
| ETVX (Entry, Task, Validation, eXit; Radice et al., IBM), Scrum Definition of Ready | Entry gate |
| BLUF, Commander's Intent, Minto Pyramid (SCQA), SBAR | PR description structure |
| Google Engineering Practices ("Writing good CL descriptions"), Linux kernel ("Describe your changes") | PR description content |
| 4+1 View Model (Kruchten), C4 model, arc42 v9.0 | Solution views |
| MADR, Nygard ADR, Y-statements | Decision records |
| OWASP ASVS 5.0.0, STRIDE | Security |
| Gherkin / Cucumber best practices | Requirements |
| ISO/IEC/IEEE 29148, ISO/IEC 25010:2023, ISO/IEC/IEEE 29119 | Requirement quality, NFRs, testing |
| Conventional Commits 1.0, Semantic Versioning, git flow | Commits, branches |
| `.editorconfig` + Roslyn analyzers, ESLint + Prettier | Coding |
| coleam00/excalidraw-diagram-skill, cathrynlavery/diagram-design | Diagrams |
