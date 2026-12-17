# Agentic SDLC harness

One role, one step, one artifact, one PR. Seven role agents (PO, BA, SA, TL, QE-1, Dev, QE-2) take a PBI from a
GitHub Issue to a feature on `develop`. Humans decide only at PR gates. Hooks and CI enforce the rules. Every action
goes into a hash-chained audit log. The design is in [docs/plan.md](docs/plan.md).

The role agents run on **Claude Code by default**. `provider:` in `harness.yaml` (or `HARNESS_PROVIDER` / `--provider`)
selects **Codex**, **OpenCode**, or any configured agent CLI instead; the gates, workflows, audit log and PR flow stay
the same.

```
PBI (label: ready) ─▶ [BA] requirements.md ─▶ [TL] plan.md (design + tasks) ─▶ [SA] adr-log.md + ADRs
                   ─▶ [QE-1] test-spec.md ─▶ [Dev] feature/<pbi>-<task> ─▶ [QE-2] quality-report.md
each arrow = human merge ─▶ entry gate (E1–E8) ─▶ role agent ─▶ exit validators ─▶ PR
```

## Layout

| Path | What |
|---|---|
| `.claude-plugin/` | Claude Code plugin and marketplace manifests |
| `agents/` | One agent per role (`sdlc-harness:po` ... `sdlc-harness:qe2`) |
| `skills/` | Shared skills: `pbi`, `open-question`, `pr-description`, `self-check`, `diagram`, `commit-style`, `trace-ids` |
| `hooks/hooks.json` | Governance hooks → `harness/hooks/*.py` |
| `harness/harness.yaml` | Defaults. The specs repo overrides them in `harness-overrides.yaml`. The code repo's `harness-overrides.yaml` sets only `commands` and `instructions` (its coding conventions, D13) |
| `harness/gates/gate.py` | Gate CLI: `entry`, `exit`, `pr`, `ci`, `scope`, `stamp`, `stale`, `next`, `config-check`, `doctor` |
| `harness/validators/` | Deterministic validators (template, STE, budgets, questions, Gherkin, ISO 29148/25010, 4+1, ASVS, trace, diagrams, commits, PR) |
| `harness/templates/`, `harness/instructions/` | Artifact templates and the instruction catalog (section 7) |
| `harness/adapters/` | PBI adapter contract + GitHub adapter (`pbi.py` CLI) |
| `harness/audit/` | Audit log with hash chain, `publish.py`, append-only check |
| `harness/runner.py` | Step runner (`harness` CLI): `run`, `gate`, `prepare`, `agent`, `finish`, `status`, `next` |
| `harness/runner_stages.py` | The stages of one step. The runner and CI both call them |
| `harness/providers/` | Agent CLI providers (`claude`, `codex`, `opencode`, custom `command`) and the OpenCode guard plugin |
| `harness/ci/steps.py` | CI only: `config`, `route` (+ v1.1.0 aliases) |
| `.github/workflows/` | Reusable `run-role.yml` and `validate.yml`; `ci.yml` for this repo |
| `examples/` | Files to copy into the specs, code and audit repos |

## Use it locally

Python 3.11+ and PyYAML.

```bash
pip install pyyaml pytest
python harness/gates/gate.py config-check                         # check harness.yaml + overrides
python -m pytest                                                  # the harness test suite

# from a specs repo folder
python /path/to/harness/harness/gates/gate.py entry --role sa --pbi 123            # needs GitHub for E3/E7/E8
python /path/to/harness/harness/gates/gate.py entry --role sa --pbi 123 --offline  # E3/E7/E8 SKIPPED, never PASS
python /path/to/harness/harness/gates/gate.py exit  --role sa --pbi 123            # exit validators on your work tree
python /path/to/harness/harness/gates/gate.py doctor                               # check the GitHub setup
```

Exit codes: `0` ready or pass, `1` not ready or fail, `2` config or usage error.

`harness.yaml` can use variables: `$NAME`, `${NAME}`, `${NAME:-default}` (`$$` is a literal `$`). Values come from,
highest first: the environment, `<repo>/.env`, `harness/.env`. Copy `harness/.env.example` to `harness/.env` for local
runs. In consumer repos, literal values in `harness-overrides.yaml` replace the variables before they are resolved.
An undefined variable stops the load with exit code 2.

### Choose the agent CLI (provider)

`claude` is the default. Select another built-in provider in `harness-overrides.yaml` (or the default in
`harness/harness.yaml`):

```yaml
provider: codex                       # claude | codex | opencode | a key of `providers`
models:
  map:
    codex:
      standard: gpt-5-codex          # model id per provider and role tier
      strong: gpt-5
    opencode:
      standard: anthropic/claude-sonnet-4-5
      strong: anthropic/claude-opus-4-1
```

`HARNESS_PROVIDER=codex` or `harness run --provider codex ...` selects one run. The resolver precedence is
`--provider`, `HARNESS_PROVIDER`, then `provider:` in the config. A flat `models.map` (`standard: model-id`) still
works for any provider. Role `model:` values are tiers (`standard`, `strong`) resolved in that provider's table.

| Provider | CLI to install | Key / login | How it is guarded |
|---|---|---|---|
| `claude` (default) | `npm install -g @anthropic-ai/claude-code` | `ANTHROPIC_API_KEY` or Claude login | Harness plugin hooks (`--plugin-dir`, isolated settings) |
| `codex` | `npm install -g @openai/codex` | `OPENAI_API_KEY` or Codex login | Codex sandbox (`providers.codex.sandbox`, default `workspace-write`) + `--ignore-user-config`; no GitHub token in the agent step |
| `opencode` | `npm install -g @opencode/cli` | provider key (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `OPENROUTER_API_KEY`, ...) or `opencode auth login` | Generated OpenCode plugin calls `harness/hooks/guard.py` (same path, git, secret and network rules); isolated config and `HOME` |

Each CLI can also be pointed at by `providers.<name>.binary` or `HARNESS_CLAUDE`, `HARNESS_CODEX`, `HARNESS_OPENCODE`.
OpenCode runs with `--standalone` so its private config and environment are used. For another CLI, add a key under
`providers:` with a `command` argv template (`{prompt}`, `{model}`, `{agent}`, `{role}`, `{work_dir}`,
`{harness_home}`); see `harness/providers/custom.py`.

### Run a role step: `harness`

One command runs one role step for one PBI, the same stages CI runs (`run-role.yml` calls them too):

```
harness run --role po --pbi 1
  gate ──────▶ prepare ─────────▶ agent ─────────────▶ finish
  E1–E8        spec/<pbi>/<role>   provider CLI, the role   stamp, exit gate, commit,
  waiting if   branch, PBI,        agent, hooks on,      scope check, push, PR,
  not ready    status in progress  live log              status in review
```

```bash
pip install -e /path/to/ai-sdlc-harness          # gives the `harness` command (or: python harness/runner.py)
cd /path/to/specs-repo                            # run from the specs repo
harness next   --pbi 1                            # which roles can run now
harness run    --role po --pbi 1                  # one step, end to end, PR opened
harness run    --role po --pbi 1 --no-pr          # stop after the local commit
harness run    --role po --pbi 1 --interactive    # watch and step in: an interactive provider session (Claude by default)
harness run    --role dev --pbi 1 --task T-01 --code-dir ../code-repo
harness respond --pr 7                            # the role agent answers the open review comments on PR #7
harness respond --pr 4 --code                     # the same for a task PR in the code repo
harness status --pbi 1                            # artifact, status, PR and gate for every role
harness clean                                     # remove kept worktrees of finished runs
```

**Git is the runner's job.** The instruction `instructions.workspace` in `harness.yaml` chooses how:

| `workspace` | What a local run does |
|---|---|
| `worktree` (default) | Never switches your clone or touches your changes. Works in its own worktrees under `instructions.workspace_dir` (`~/.harness/work/<run_id>/`), made from `origin`. |
| `in-place` | Stops if your clone has uncommitted changes. Switches it to the work branch, runs, then switches back (also after a failed run; its leftover files go to a named stash). |

CI always works in its fresh checkout. With `worktree`:

| Role | `specs/` worktree | `code/` worktree |
|---|---|---|
| po, ba, sa, tl, qe1, qe2 | branch `spec/<pbi>/<role>` from `origin/main` | sa, qe2: `origin/develop`, read only |
| dev | `origin/main`, read only | branch `feature/<pbi>-<task>` from `origin/develop` |
| review run (`respond`) | from the PR branch | dev: from the PR branch |

After the PR, the worktrees are removed. The work branch stays in your clone (`git switch spec/1/po` to look).
With `--no-pr` or when a human is needed, the worktree is kept and the summary prints its path. A new run of
the same step replaces it. If you have the work branch checked out yourself, the run works detached and still
pushes the branch. In CI the fresh checkouts are used in place.

**The agent answers its reviewers.** Every human review or comment on a harness PR (`spec/<pbi>/<role>`,
`feature/<pbi>-<task>`) starts a review run of the role that opened it. In CI the specs repo routes
`pull_request_review` and `issue_comment` events; the code repo forwards its reviews with a `harness-review`
dispatch. Locally, run `harness respond --pr <n>`.

```
review / comment ─▶ prepare ──────────────────▶ agent (review-reply skill) ─▶ finish
                    open items → .harness/      change the outputs where the   replies check, commit and
                    review.md + review.json     reviewer is right; one reply   push if changed, post one
                    none: stop, no agent        per item → replies.json        reply per item, in thread
```

- Open items: unresolved threads whose last comment is by a person, and PR comments or review bodies with no
  harness reply yet. Approvals, bots and the harness's own replies (marked `<!-- harness:reply-to:… -->`)
  never count.
- Each reply has an action: `changed` (with the commit), `answered`, `declined` (reason and one fact) or
  `question`. It has 5 lines or fewer and follows STE (`gate.py replies` checks it; so do the Stop hook and finish).
- `handoff` passes a request to a later spec role (`to`, `request`). The harness records it as `H-nn` in
  `specs/<pbi>/handoffs.md`. That role sees it in its prompt and must answer it (`done` or `declined`, in
  `.harness/handoff-answers.json`, `handoff` skill) before its run can pass. A reviewer's `Q2: B` line sets the
  decision in `decisions`.
- The agent never posts, resolves threads or gets a token. The runner posts after the push.
- `review.max_agent_rounds` (default 5) stops a long discussion: `needs-human` and one PR comment.
  `review.discussion: false` starts a run on "changes requested" only.

Run the stages one by one to see each part. Without `--run-id`, a stage continues the latest unfinished run of
that role and PBI:

```bash
harness gate    --role po --pbi 1                 # starts a run, prints its id
harness prepare --role po --pbi 1
harness agent   --role po --pbi 1 [--interactive]
harness finish  --role po --pbi 1 [--no-pr]
```

- One run is one audit folder: `~/.harness/audit/<run_id>/` (`runner.json`, `gate.json`, `events.jsonl`, and the
  provider stream file: `claude-output.jsonl`, `codex-output.jsonl` or `opencode-output.jsonl`). The hooks or guard
  write into the same folder. The summary checks the hash chain.
- GitHub access uses `GITHUB_TOKEN`, `GH_TOKEN` or `gh auth token`. The agent never gets a token (P4).
- The headless agent runs unattended with its provider's own mode (`claude`: `--permission-mode bypassPermissions`;
  `codex`: `--sandbox`; `opencode`: `--auto`). The hooks or guard still block writes outside the role's outputs,
  `gh`, push, merge and secret reads.

Exit codes: `0` done, `1` not ready or needs a human, `2` usage or setup error.

**Choose a workflow.** A workflow is a list of steps, and it is written in full under `workflows.<name>.steps` in
`harness.yaml`. Each step has an `id`, a `role`, its `needs` (steps that must be merged first), and everything it
does: `inputs`, `outputs`, `per`, `entry_trace`, validators. Nothing is shared between workflows. A `role` only picks
the agent: `roles:` holds the agents (`label`, `title`, `agent`, `model`). `workflow:` picks the one that a PBI follows. Two
ship with the harness:

| Workflow | Steps (id: role) | Use |
|---|---|---|
| `sdlc` (default) | requirements: BA, plan: TL, adr: SA, test-spec: QE-1, implement: Dev (one run for each task), quality: QE-2, deploy: DevOps, demo: BA | The full chain: requirements, plan with the detailed design, ADRs, test spec, quality report, deployment and demo |
| `technical` | requirements: TL, plan: TL, adr: SA, test-spec: QE-1, implement: Dev, quality: QE-2, deploy: DevOps, demo: TL | A PBI with no business behaviour (infrastructure, tooling, the Foundation). No BA: the TL writes the technical requirements (`requirements-technical`) and the demo. The other steps are the ones of `sdlc` |
| `lite` | product: PO, build: PE | The PO writes the product file. The Product Engineer designs, builds and tests the whole PBI in one code PR (`feature/<pbi>`, notes in `docs/engineering/<pbi>.md`) |

**A PBI picks its workflow.** A workflow may say `label:`; an issue with that label follows it (`technical` says
`type:technical`). The workflow is read, in this order, from `HARNESS_WORKFLOW` (a run sets it for its hooks), the labels of
the issue, the line `Workflow:` of `specs/<pbi>/progress.md` (written by `harness init`), and the `workflow:` default. The
brief table has an optional **Type** column (`business` or `technical`); the harness puts the label on the issue it
creates, and the PO marks the Foundation PBI `technical`. For an issue that already exists, add the label by hand. The
`technical` workflow has the same step ids as `sdlc`, so status, CI and the orchestrator work the same way.

Set `workflow: lite` in `harness-overrides.yaml` to use the small one. The step id names the branch
(`spec/<pbi>/<step id>`), the run, the progress row and the `--role` of `harness run`. Status, `next`, `plan`, the
progress file and the orchestrator follow the chosen workflow. A step that writes the code repo (a `repo: code`
output) gets a work tree in the code repo, the commit guard and the dev instructions, and its PR goes to the code
repo. A step that reads the code repo says `reads_code: true`. To add a workflow, add it under `workflows:` in
`harness-overrides.yaml`. `config-check` checks every workflow: an unknown role, a `needs` that is not an earlier
step, a step order that breaks an input, and two steps that write one path.

**Project workflow (`workflows.project`, `scope: project`).** The project issue holds a high-level **mission** (for example
"build an ecommerce website MVP this quarter to boost sales traffic"), not a specification. The PO cannot ask the business,
so the brief clarifies the mission through **open questions** (`project.min_questions`, default 3): about the goal, the
users, the scope (the MVP cut), the limits and the quality targets. Each question has 2 to 4 options with result and cost,
a default, and a line `Why the default:` that says why. The brief is written as if the defaults were chosen, and each goal,
scope line, quality target or PBI cites the question that decided it (`(Q2)`); the validator `brief_questions` fails a brief
with too few questions, a default without a reason, or a question that nothing uses. A reviewer answers in a PR comment
(`Q2: B` on its own line) or in the `decisions` of the front matter; the loop starts a review run and the PO revises the
brief. The architecture step waits until the questions are decided. A project runs one extra workflow before its PBIs. It has
two steps on the pseudo PBI `_project` (files in `specs/_project/`): `brief` (PO) writes `brief.md` with the goals, scope,
quality targets and a table of PBIs (`P-nn`, title, summary, priority, depends on); `architecture` (SA) needs the merged
brief and writes `architecture.md` in the **4+1 views** (scenarios, logical, development, process and physical; the
physical view holds the **deployment model**: environments, hosting, how to deploy, configuration, secrets, provisioning,
what a deployment request looks like), the STRIDE threats and the decisions, plus the ADRs. Start it
with **`harness project init "<mission>"`**: it opens the project issue from your mission (labelled `ready`, with a hidden
marker that the harness finds again, so no configuration is needed) and runs the project workflow in the watch loop. Options:
`--file FILE` (or `-` for stdin) for a longer mission, `--no-run` to only open the issue, `--dry-run` to print it. Run it
again to continue the same project (no second issue). `harness orchestrate --project` runs the loop without opening an issue;
`project.issue` in `harness-overrides.yaml` still wins when it is set. When the brief is merged, the loop opens one issue for each
PBI row, without the `ready` label (a hidden marker makes a rerun safe); a person starts each PBI with `ready`. Each issue is also put on the Project board (once; with the status `backlog` when `project.status_map` has that state), so its status shows there. In the
`sdlc` workflow, `plan` and `deploy` list `project:architecture.md` as an input, so no PBI reaches `plan` before the
architecture is merged, and the TL records only what differs from it. A project issue is completed like a PBI.

**The Foundation PBI.** The first PBI of every brief (`P-01`, title starts with `Foundation`) builds the base that the
others need: the environments of the architecture, the deploy command with a smoke test (the code repo then sets
`commands.deploy` and `commands.smoke`), and one thin end-to-end path deployed to the test environment. It depends on
nothing and every other PBI depends on it. The validator `pbi_table` enforces this (`project.foundation_pbi: false` turns it
off). Real cloud resources and secrets stay with a person: they are deployment requests that `deploy` answers `pending-person`.

**Validate an old commit again.** E3 reads CI on the commit that last changed an input. If an older harness failed it,
a re-run fails again, because it uses that commit's workflow. In the specs repo run
`harness revalidate --file specs/_project/architecture.md`: it dispatches the specs workflow, which runs that commit's
validators with the pinned harness and posts the status `harness/revalidate` on it. E3 reads that status first (G76).
The specs workflow needs the `workflow_dispatch` input and the `revalidate` job from `examples/specs-repo` (v1.19.1).

**Pin a release.** A consumer workflow names the harness three ways: the reusable workflows (`@vX`), `harness_ref: vX`
and a `git clone --branch vX`. Change one and CI runs other code than the workflow that calls it (G75). In the consumer
repo run `harness pin v1.17.0`: it rewrites all of them, refuses a tag that does not exist in the harness repo
(`--no-verify` skips that), and `harness pin --check` fails when they disagree. Then commit and open the PR.

**Standard artifacts.** Each kind of document has one owner and one place.
- `requirements.md` (BA) holds the product part (problem, value, scope, user stories, Definition of Ready) and the
  requirements (REQ, Gherkin, quality targets). The PBI issue comes from the project brief, so there is no separate product step.
- `specs/_project/architecture.md` (SA) is the 4+1 architecture of the project. `plan.md` (TL) is the detailed design of
  one PBI (approach, components and interfaces, data, behaviour, threats, quality answers) followed by the tasks `T-nn`.
- **ADRs are only in `specs/_project/adr/`, and only the SA writes them.** The TL does not decide a hard-to-reverse choice
  in the plan: it lists an **ADR request** and writes it to `.harness/handoffs.json` (`[{"to": "adr", "request": "..."}]`).
  The harness records it in `handoffs.md`. The `adr` step (SA) answers each request, creates or updates the ADR, and writes
  `adr-log.md` (one row for each request: handoff, ADR, `created` or `updated`; or `N/A: no ADR is needed, because ...`).
  The validator `adr_log` checks that each ADR file exists. `test-spec` waits for `adr`.

**Deploy and demo (`sdlc`).** After the quality report, the `deploy` step (DevOps Engineer) deploys the merged code with
`commands.deploy` and `commands.smoke` of the code repo (`harness-overrides.yaml`), and writes `specs/<pbi>/deployment.md`.
The `implement` step hands deployment needs to it: each dev note has a **Deployment requests** table (`T-03.1`, kind
`config`, `secret`, `resource` or `migration`, name, environments, purpose). `deploy` must answer every row
(`done`, `pending-person`, `declined`) and never writes a secret value. Then the `demo` step (BA) walks every REQ on the
deployed app and writes `specs/<pbi>/demo.md`: a result for each REQ, and findings `F-nn` typed `bug` (names the REQ it
breaks) or `requirement` (REQ column `new`). Its front matter has `open_findings`. The workflow rule `done_when`
(`file: demo.md`, `field: open_findings`, `equals: 0`) keeps the PBI open while a finding is open: `harness plan` says
"rework needed" and the issue is not completed. **Rework rounds (G77).** A workflow with a `rework:` block
(`step: plan`, `max_rounds: 2`) does not stop there: the watch loop runs `harness run --role plan --pbi N --rework`.
The TL adds a block `### Round N (demo <7 digits>)` under `## Rework` in `plan.md`, answers each open finding `F-nn`
with new tasks `T-nn` in `## Tasks` (bugs) or "needs a person" (a finding of kind `requirement`), and changes no task
that exists. The harness gives the heading, and the exit gate checks it. When that PR merges, CI marks the steps
after `plan.md` stale, and the usual chain runs again: ADRs, test spec, the new tasks, quality, deploy, demo. The demo
report decides again. The digits come from the demo report, so a round is planned once for each demo. After
`max_rounds` rounds, or for a finding of kind `requirement`, the loop stops and a person decides.

**Workflow and orchestrator.** The workflow is declared in `harness.yaml`: `workflow: sdlc` names it and
`workflows.sdlc.steps` lists the steps (`id`, `role`, `needs`). A step starts after the steps it `needs` are merged,
and `max_parallel` limits the steps in review at once (dev tasks run one by one by default). `config-check` rejects
an unknown role, a `needs` that is not an earlier step, and an order that breaks a role input (for example `sa`
without `ba`). `harness plan --pbi N [--json]` joins the workflow, the live state (merged PRs, artifacts, entry
gates) and `specs/N/progress.md`. It prints the steps to run now (`next`), the PRs a person must merge or answer
(`waiting`), the steps that are blocked, and where the file and GitHub differ (`drift`). `harness orchestrate --pbi N` runs the workflow
**continuously**, as a loop in code (no LLM tokens for the loop; only the role runs cost). It asks for the plan, runs
the next step (`harness run`), and while a PR waits it checks GitHub every `orchestrator.poll_seconds`. When you merge,
it starts the next step. When a reviewer comments, it starts `harness respond` for that PR (`respond_to_comments`).
It stops only when every step is done, a run needs a human or fails, a step is blocked with nothing in review, or
GitHub does not answer `unknown_retries` times. It creates the progress file when it is missing and does not wait for
it. Ctrl-C stops it, and the same command continues, because the state is read from GitHub. One watcher runs for each
PBI. Options: `--once` (one action), `--poll S`, `--no-respond`, `--dry-run` (print the plan and the commands). When every step is done it also sets the issue to Done (`harness complete --pbi N` does the same by hand).
`harness orchestrate --pbi N --chat` opens the `orchestrator` agent in the configured provider CLI (Claude by
default; for Claude the plugin comes from your checkout, and plain `claude --agent sdlc-harness:orchestrator` works
only after `claude plugin install sdlc-harness@sdlc-harness --scope project`). The agent runs what `harness plan`
printed, one command at a time, and stops when a person must act. Use the chat for questions and one-off steps. It
never merges. The decision stays in code.

**Progress file (`specs/<pbi>/progress.md`).** When a PBI becomes ready, the CI route step (or `harness init --pbi N`)
opens a small PR that adds this file. It has one row for each role and dev task (state, PR, artifact) and a
"Current step" line. Each spec role's PR updates it; the role's own row says "in review". The file shows the state
when that PR opened. Dev PRs live in the code repo and a PR cannot record its own merge, so the live view is still
`harness status --pbi N`. Only the harness writes the file.

**Auto-merge (`review.human_merge`).** By default a person merges every PR (`every-step`). Set
`review.human_merge: no-open-questions` in `harness-overrides.yaml` and the harness turns on GitHub auto-merge for
a PR whose output has no open question. An open question has no reviewer decision yet (no `Qn: X` choice; the
agent's `(default)` does not count). GitHub merges when the required checks pass, so the repo needs "Allow
auto-merge" and required checks. `review.merge_method` is `squash` (default), `merge` or `rebase`. A review run
turns auto-merge off again if a question is open. If GitHub refuses, the run still passes and says so.

**HITL gates by flag (G79).** The merge gate is also a flag, so a run can change it without a config PR:
`harness orchestrate --pbi N --human-merge no-open-questions --hold plan,adr` turns on auto-merge for every
step except the roles named in `--hold`, which keep a person. `--human-merge every-step` goes back to a person on
every PR. The flags beat `review.human_merge`; `review.hold: [role, ...]` in `harness-overrides.yaml` is the
same hold list as a setting. `run`, `respond` and `finish` take the same flags, and the orchestrator's runs inherit
them. Open questions still stop auto-merge in `no-open-questions`, and deploy requests that need a person stay
`pending-person`.

**Autopilot (`--human-merge autopilot`, G80).** No person merges and no person answers: the agent's default answers
each open question (the PR description still lists them, and the audit log records `auto_merge_defaults`), the
harness turns on GitHub auto-merge, and when GitHub cannot (no required checks, or auto-merge is off in the repo)
the watch loop merges each waiting PR with `harness merge --pr N` on its first poll. A check that is red,
pending or cannot run does not stop it (the audit log and the output say `merged (CI=..., forced)`);
`--require-green` keeps the green-only rule. A later step still reads the CI state of its input files (gate E3),
so a forced merge of a file with a red check can block the step that needs it until `harness revalidate` or a fix. The loop then runs until the workflow is done, a run needs a person, or a
step is blocked. `--hold ROLE,...` keeps a person on the roles you name, for example `--hold plan,adr`.
Every merge is a commit on `main` and the audit log keeps the defaults, so review them after the run.

**Agents only on your machine (`runner.agent_runs: local`).** By default CI starts the role agents
(`ci`) and pays for the LLM API. Set `runner.agent_runs: local` in `harness-overrides.yaml` to stop that. CI
still runs the validators, routes each event and marks stale specs, but it starts no agent. The CI run
summary of the `route` job lists the command to run instead, for example `harness run --role ba --pbi 1` or
`harness respond --pr 9`. `harness next` and `harness status` show the same work from your machine.

### Claude Code without the runner

```bash
claude --plugin-dir "$HARNESS_HOME"               # human session: hooks log and block merges, pushes, secrets
```

Without `HARNESS_ROLE` (a human session), the hooks only log and block merges, force pushes, protected-branch
pushes, secret reads and audit-folder access. Use `harness run` for a role step: a bare
`claude --agent sdlc-harness:<role>` has no prompt and no run context.

The same command works on the other providers: `harness run --role po --pbi 1 --provider codex` or
`--provider opencode` (configure the provider and model table first). Codex uses its sandbox; OpenCode generates an
isolated config folder with the role agent and guard plugin, so personal skills, MCP servers and `~/AGENTS.md` do
not enter the run. `harness respond`, `harness orchestrate --chat` and CI take `--provider` / `provider` too.

## Set up an organization (plan section 5.1)

1. Create the GitHub App with the permissions in section 5.1. Install it on the issue, specs, code **and harness**
   repos (the workflows clone the harness with it).
2. Add org secrets `HARNESS_APP_ID`, `HARNESS_APP_PRIVATE_KEY` and the API key of the configured provider:
   `ANTHROPIC_API_KEY` for Claude (default) or OpenCode on Anthropic, `OPENAI_API_KEY` for Codex or OpenCode on
   OpenAI, `OPENROUTER_API_KEY` for OpenCode through OpenRouter. Set `provider:` in `harness-overrides.yaml`, or
   pass `with: provider: codex` (or `opencode`) to `run-role.yml`. Only the matching provider key is passed to the
   agent step; GitHub tokens never are. Set the private keys from the `.pem` file, not by pasting into the web form.
   A pasted key often loses its
   line breaks, and every run then stops with `Invalid keyData`:
   ```
   gh secret set HARNESS_APP_PRIVATE_KEY --org <org> --visibility selected --repos <specs>,<code> < harness-app.pem
   gh secret set HARNESS_AUDIT_APP_PRIVATE_KEY --org <org> --visibility selected --repos <specs> < audit-app.pem
   ```
   `doctor` sees only the secret names. When a key is wrong, the workflow step after the App token says which
   secret to set again.
3. Rulesets on `main`, `develop`, `release/*`, `hotfix/*`: PR, human approval, green checks. The App is not a bypass actor.
4. Add the Project Status options from `pbi.github.project.status_map`.
5. Create the audit repo and the `harness-audit` App (Contents: write on that repo only). Add
   `HARNESS_AUDIT_APP_ID`, `HARNESS_AUDIT_APP_PRIVATE_KEY`. Copy `examples/audit-repo/`.
6. Copy `examples/specs-repo/` and `examples/code-repo/` into those repos. Replace `<org>` and the repo names.
7. Tag this repo (`v1.1.0`) and pin that tag in every `uses:` and `harness_ref`.
8. Run `python harness/gates/gate.py doctor` from the specs repo.
   It also checks that the specs and code repos can call the harness workflows. If the harness
   repo is private, set Settings → Actions → General → Access to "Accessible from repositories in
   the organization". Otherwise every run fails as a "workflow file issue" and no job starts. In the
   code repo, make `develop` the default branch: GitHub runs PR comment triggers with the default
   branch's workflow.
   It lists the secrets each repo needs and FAILs on a missing one (names only, never values).

If the issue repo is not the specs repo, send `repository_dispatch` type `harness-pbi-ready` with
`client_payload.pbi` from the issue repo when the `ready` label is added.

## What the agent can and cannot do

| Rule | Where it is enforced |
|---|---|
| Write only `roles.<role>.outputs` + `.harness/pr-description.md`. The dev role may also write the files in `instructions.extra_write_paths` (set by the code repo, for example `package.json`; G50) | PreToolUse path guard; `gate.py scope` in CI |
| No merge, no push, no `gh`, no secrets, no audit folder, network allow-list | PreToolUse; no token in the agent step; `persist-credentials: false` |
| Conventional commits ≤ 300 lines / 10 files on `feature/<pbi>-<task>` | PreToolUse commit + branch guard; `commits` validator |
| Artifacts pass their validators, 3 tries, then `needs-human` | Stop hook; `finish` step; `validate.yml` |
| Front matter facts (`upstream`, `status`, `decisions` defaults) | Written by the harness (`gate.py stamp`), not the agent |
| Humans merge | Rulesets; the App is not a bypass actor |
| Sees only the harness: no personal settings, skills, MCP servers or connectors, no `~/AGENTS.md`; uses the harness skills | Claude: `--setting-sources project,local --strict-mcp-config`; Codex: `--ignore-user-config` + sandbox; OpenCode: isolated `HOME`/`XDG_CONFIG_HOME` + generated guard plugin. Prompt embeds role body and skills index for non-Claude providers |

## Status

| Phase | State |
|---|---|
| 1. Foundation | Built. Tested offline (`pytest`). Still to prove on GitHub: plugin loads headless (`ci.yml` → `plugin-smoke`), diagram render step. |
| 2–4. Roles | Agents, templates and validators are in place. Needs real PBIs to tune. |
| 5. Evaluation | Not started. The audit record has the fields it needs. |
| 6. Jira, Azure DevOps | Adapter contract only (`NotBuiltYet`). |
