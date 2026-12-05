---
title: "Work Runs on the Cheapest Model That Fits"
type: plan
status: approved
confidence: medium
area: methodology
tags: [model-policy, cost, routing, deepseek, kimi, chatgpt, claude, dispatch, gates]
created: 2026-12-04
updated: 2026-12-05
approved: 2026-12-04
spec: "[[SPEC-036-work-runs-on-the-cheapest-model-that-fits]]"
depends_on: ["[[specs/distribution/SPEC-036-work-runs-on-the-cheapest-model-that-fits]]", "[[specs/distribution/SPEC-008-central-model-resolution-table]]", "[[specs/distribution/SPEC-006-multi-host-agent-cli-support]]", "[[research/distribution/RESEARCH-cheapest-model-routing]]"]
summary: "Compass gains a dispatch that runs one agent task on the cheapest model family that fits, hands the task up the cost order on a missing, exhausted or failing child, records the model and the cost per task, and ships Kimi and ChatGPT switched off because those CLIs have no Compass guard (approved 2026-12-04)"
---

# Work Runs on the Cheapest Model That Fits

> [!NOTE]
> **Since your last review:** Wave 1 is built and merged. TASK-457..461 are checked off, the full suite passes, and one live dispatch ran a locator on DeepSeek with its route row recorded. Wave 2 is now detailed: TASK-462..468, plus TASK-469, a free-form dispatch surface the research skill needs because a researcher brief has no plan task to declare files against. The live run, the guard and the calibration sit late in the wave because their inputs land earlier in it. Two facts from the build shape this wave. A dsh session log is zstd and no route row names one, so DeepSeek tokens are `unknown` today. The installed copy under `.claude/cli` lags `plugin/cli` until `/compass:update` runs, so every entry point below names the plugin source. The new Later line TASK-470 proposes the DeepSeek cost fix; the "You decide" callout asks whether to pull it into this wave.

```mermaid
flowchart TB
  subgraph W1["Stage 1: the dispatch, proven on DeepSeek"]
    T1["TASK-457 Policy: order, family, ceiling"] --> T2["TASK-458 Headless launcher, four CLIs"]
    T2 --> T3["TASK-459 Own worktree, own keys"]
    T3 --> T4["TASK-460 The run stays inside its files"]
    T2 --> T5["TASK-461 What ran, and what it cost"]
  end
  subgraph W2["Stage 2: the pipeline uses it and proves it"]
    T6["TASK-462 Decision record: which families are cleared"]
    T7["TASK-469 Free-form dispatch for work with no task line"]
    T8["TASK-463 Build and research skills dispatch"]
    T9["TASK-464 doctor names each family"]
    T10["TASK-465 The station row carries the route"]
    T11["TASK-466 Live acceptance on a real stage"]
    T12["TASK-467 A guard on Kimi and ChatGPT"]
    T13["TASK-468 Calibrate the ceilings"]
  end
  subgraph W3["Stage 3: the next measurement"]
    T14["TASK-470 DeepSeek tokens from the session log"]
  end
  T4 --> T6
  T5 --> T6
  T6 --> T7 --> T8
  T6 --> T9
  T8 --> T10
  T7 --> T14
  T8 --> T11
  T9 --> T12
  T11 --> T13
```

> [!IMPORTANT]
> **You decide:** whether Wave 2 runs as written. Approving binds the build to eight tasks: the clearance record (TASK-462), a free-form dispatch surface for work with no plan task (TASK-469), the skills that send builders and researchers through it (TASK-463), doctor and the install skills naming each family (TASK-464), the station row carrying the route (TASK-465), the live acceptance (TASK-466), the guard that clears Kimi and ChatGPT (TASK-467), and the ceiling calibration (TASK-468). The last three run on the results of the first five, so they sit late in the wave.
>
> Two calls shape the record:
>
> 1. **DeepSeek cost.** Every DeepSeek row is `tokens: unknown` today because the route row names no session log, though `pricelib` can read one. Approve Wave 2 with TASK-470 held for Stage 3 (recommended), or add TASK-470 to this wave before the live acceptance so the record is priced from its first run.
> 2. **Kimi and ChatGPT.** Keep them off until TASK-467 proves their guard denies (recommended), or clear them for dispatched work now on the strength of the scope check. The first keeps an unverified launcher from spending a run. The second tests that launcher sooner.

> [!NOTE]
> Shipped policy: DeepSeek and Claude switched on; Kimi and ChatGPT named in the order but switched off until a guard exists on their CLIs (TASK-467), reachable by one line in the project's model policy that prints what is missing.

## Goal

This plan implements [[SPEC-036-work-runs-on-the-cheapest-model-that-fits]] from [[RESEARCH-cheapest-model-routing]]. Today the orchestrating Claude session spawns every agent, so all pipeline work is paid from the Claude quota; on a machine with the DeepSeek harness the same agents already route to DeepSeek, but only when the human happens to start dsh. The missing piece is a dispatcher: one command that runs a single agent task on the cheapest model family that fits, walks the task up the cost order when a child is absent, out of quota or failing, records which model ran it and what it cost, and leaves the approvals with the Claude session. The shipped order is DeepSeek, then Kimi, then ChatGPT, then Claude, cheapest first and Claude last.

## The stages

Stage 1 (the first wave below) builds the dispatcher and proves it against DeepSeek. A policy module says what the order is and how far a task may climb; a launcher runs one headless child on the chosen family and reads its failure as a coded hand-off; each run gets its own git worktree and only the environment variables its own CLI needs; a check after the run proves the work stayed inside the task's declared files; and a report says which family ran each task and what it cost. The stage ends when `compass dispatch` has run a real agent task on DeepSeek in this repository and the record names the model and the dollars.

Stage 2 makes the pipeline use it and proves it. The decision record states which families are cleared and why; the dispatcher gains the free-form run the research skill needs; the build and research skills spawn through it and keep every checker on Claude; the doctor and the install skills name each family and whether it is cleared; and the station log carries the route beside the task. One real stage then runs through that pipeline, its verdict and cost are compared with the same kind of work on Claude, the guard that clears Kimi and ChatGPT is installed and shown to deny, and the ceilings are recalibrated from the rows. Stage 3 is the DeepSeek cost fix: naming the session log on the row so the cheapest family's dollars stop reading unknown.

## Prerequisites

- `dsh` on `PATH` with `DEEPSEEK_API_KEY` exported, so the DeepSeek path can be exercised live. The research found the harness home present on the development machine but no `dsh` binary on `PATH`.
- [[specs/distribution/SPEC-036-work-runs-on-the-cheapest-model-that-fits]], [[specs/distribution/SPEC-008-central-model-resolution-table]] and [[specs/distribution/SPEC-006-multi-host-agent-cli-support]] approved, and [[research/distribution/RESEARCH-cheapest-model-routing]] complete.
- Git worktrees usable under `.claude/worktrees/`, and `python` on `PATH` as the CLI already requires.
- `node` on `PATH` where DeepSeek cost is to be read from a dsh session log. Without it the cost is recorded as unknown.
- The installed copy under `.claude/cli` gains Wave 1 and Wave 2 only when `/compass:update` runs. Until then the CLI entry points below name `plugin/cli/compass`, the source this repository builds from; the build entry point takes effect after the update refreshes the installed skill.

## Desired End State

- `compass dispatch <agent> --task TASK-NNN --plan <plan file>` runs that task on the cheapest enabled family, prints the model and the reason, and writes the child's report where the orchestrator reads it.
- A family that is out of quota, missing, refusing its key or timing out hands the task to the next enabled family within the task's ceiling, with no question to the human and one record row per attempt. A small task has no next family, so it stops at DeepSeek.
- A run that writes outside the task's `files:` or deletes a vault file fails loudly, and its work is not merged.
- `compass routing` prints, per family and model, the tasks run, the tokens and the dollars, and names a model it cannot price instead of charging it zero.
- On a machine with only Claude, every step behaves exactly as it does today.
- The installed build and research skills send work agents through the dispatcher and checkers through Claude.

## What We're NOT Doing

- Choosing which Claude model an agent uses. That stays with [[specs/distribution/SPEC-008-central-model-resolution-table]].
- A learned router trained on labelled data. The research found every published method pays an upfront calibration cost and degrades on an out-of-domain task mix; this plan judges with the plan's own difficulty letter and the tester's or validator's verdict, both already recorded.
- A full Compass install for Kimi or Codex: skills, agents and rules. TASK-467 installs only the automatic-step file the guard needs.
- Running a checker agent on a non-Claude family. The tester and validator are the check, and this plan keeps them on the model family that leads on agentic work today, so a cheap builder is still checked by the strongest checker available.
- Reading a model's cost where its own output carries no tokens and the route row names no log. A DeepSeek row says `tokens: unknown` today; the Later line TASK-470 is where the session log gets named.
- Changing the vault format, the pipeline stages or the artifact schema.
- Adding a family beyond the four named.

## Phases

### Wave 1 (detailed): dispatch one task to the cheapest family that fits

- [x] TASK-457: The routing policy and the read-only dispatch surface: `routinglib` holds the cost order as data, the family-to-CLI map, the per-task ceiling and the reason a family was chosen; `compass dispatch --explain` prints the choice for one task without running anything - complexity: M, depends_on: none, files: [plugin/cli/routinglib.py, plugin/cli/commands/dispatch.py, plugin/cli/maincli.py, plugin/cli/tests/test_routinglib.py, plugin/cli/tests/test_dispatch_explain.py], decisions: [SPEC-006-multi-host-agent-cli-support/D-05], lessons: [LESSON-threshold-in-prose-becomes-the-criterion]
  - The shipped order is `[deepseek, kimi, chatgpt, claude]`; the shipped enabled set is `[deepseek, claude]`. A project names its own order and enabled set in a `routing:` block in `.compass/meta/models.yaml`, so the shipped default is data one line can change.
  - Difficulty sets a ceiling, never a start. Every enabled task starts at the cheapest enabled family, and the task's size, read from its `complexity:` field, says how far up the order it may climb: a small task may not leave DeepSeek, a medium task may climb one family, a large task may climb two. Guess: the size letter is a usable difficulty signal for agentic pipeline tasks. No published router was measured on tasks like these (the research's own gap), and the letter is the planner's own estimate, so the plan judges after the cheap attempt, where test verdicts are the measured signal in code work, and treats difficulty only as a ceiling.
  - Guess: a small task whose retries are spent is handed to the human rather than to a dearer family. The spec says an easy task never goes further up the order; the human is the reader who decides whether the letter was wrong.
  - `compass dispatch --explain <agent> --task TASK-NNN --plan <plan file>` prints one line naming the agent, the task, its size letter, the enabled families on this machine, the starting family, its resolved model from the model policy's resolve step (the same table that names each agent's model today), and the reason. `--complexity <letter>` overrides the plan read for ad-hoc work; a task id found in no plan and no `--complexity` prints a warning and treats the task as medium.
  - A malformed `routing:` block falls back to the shipped order with a warning and never raises; an unknown family name in the order is skipped with a warning; an empty enabled set resolves to Claude alone, so a broken policy degrades to today rather than to nothing.
  - Family detection is the machine's truth, never a question: a family is available when its CLI is on `PATH`, and an enabled family that is unavailable is absent from the printed choice.
  - Automated verification: pytest `plugin/cli/tests/test_routinglib.py` and `test_dispatch_explain.py`, with cases that a small task never chooses above DeepSeek once its retries are spent, a medium task climbs one family, a large task climbs two but never past the last, a malformed `routing:` block yields the shipped policy plus one warning and exit 0, an unknown family in the order is named in a warning, an empty enabled set yields Claude, an absent `dsh` removes DeepSeek from the printed choice, and `--explain` writes nothing to the vault or the logs; `python -m pytest plugin/cli/tests -q` passes.
  - Manual verification: the human reads `--explain` output for one small, one medium and one large task and agrees the printed reason says what actually decided it.
  - Entry point: `python .claude/cli/compass dispatch --explain builder --task TASK-457 --plan .compass/plans/distribution/PLAN-038-cheapest-model-routing.md`

- [x] TASK-458: The headless launcher: `dispatchlib` starts one child on the chosen family, reads its failure as a coded hand-off, walks the order and records every attempt; `compass dispatch <agent> --task ...` is the run path - complexity: L, depends_on: TASK-457, files: [plugin/cli/dispatchlib.py, plugin/cli/commands/dispatch.py, plugin/cli/tests/test_dispatchlib.py, plugin/cli/tests/test_dispatch_run.py], decisions: [SPEC-006-multi-host-agent-cli-support/D-01, SPEC-006-multi-host-agent-cli-support/D-02], lessons: [LESSON-codex-exec-background-needs-closed-stdin]
  - One argv builder per family: DeepSeek is `dsh --profile headless <prompt>`; Claude is `claude -p <prompt> --model <model> --output-format json --strict-mcp-config` with the agent's own `tools:` as `--allowedTools`; Kimi is `kimi -p <prompt> --output-format stream-json --model <model>`; ChatGPT is `codex exec --json -s workspace-write -m <model> <prompt>`. Every child gets `stdin=DEVNULL`, a timeout from the config, a hidden console on Windows, and the whole prompt as one argument.
  - Guess: the Kimi and ChatGPT argv shapes work as published. Neither was run headless end to end in the research, and their launchers are exercised only by fixture CLIs until you enable them.
  - Guess: `dsh --profile headless` can carry a builder's file writes, tool list and worktree at all. No live dsh dispatch was observed in the research, so this is the premise TASK-458 tests first.
  - Failure is a code, not a message. An absent binary skips its family. A nonzero exit whose stderr carries `dsh: <CODE>:` with a terminal code (`QUOTA`, `AUTH`, `MISSING_CREDENTIAL`, `INVALID_CREDENTIAL`, `NO_ADAPTER`, `CONTEXT_WINDOW_EXCEEDED`), or a codex quota failure (read from the run's session record field `codex_error_info: "usage_limit_exceeded"`, or from the printed `ERROR: You've hit your usage limit` line, since the child's output carries no code token; whether `codex exec --json` emits the code is unverified), or a Kimi error title (`Login required`, `No model configured`, `Provider rate limit`, `Provider authentication error`), or a run past its timeout, hands the task to the next enabled family. Exit code 2, a malformed argv, stops the walk and is reported as a dispatcher bug, because handing our own argument error to another model hides it.
  - Guess: the DeepSeek route can be chosen per run. `dsh --profile headless` has no model flag and reads its profile, so this plan chooses the family and accepts the profile's DeepSeek model; choosing between DeepSeek's cheap and strong model per task needs a second profile and waits. A run that needs it prints which model the profile used.
  - The last attempt's final message is written to `.compass/tmp/dispatch/<dispatch id>/report.md`; the command prints one header line naming the family, model, attempt count and reason, then the report. Every attempt appends one row to `.compass/meta/route-log.jsonl` with the dispatch id, time, agent, task, family, model, attempt, outcome, failure code and report path.
  - `compass dispatch --probe` prints each family, its CLI path or absent, and its version line when the CLI answers one cheaply. It asks nothing.
  - Automated verification: pytest over fixture CLIs on `PATH`: a success stops the walk; a `dsh: QUOTA:` failure walks to the next enabled family; a codex fixture that prints the usage-limit line and exits 1 walks to the next enabled family; a missing binary is skipped with no question; an exit 2 fails loudly with no walk; a child that sleeps past the timeout walks and records `timeout`; the fixture asserts its stdin is at EOF; every attempt leaves exactly one route-log row and the report holds the last child's message; `--probe` names an absent family as absent; `python -m pytest plugin/cli/tests -q` passes.
  - Manual verification: on a machine with `dsh` and a key, `compass dispatch vault-locator --task TASK-458 --plan <plan file>` prints a report and `compass routing` later shows its row.
  - Entry point: `python .claude/cli/compass dispatch vault-locator --task TASK-458 --plan .compass/plans/distribution/PLAN-038-cheapest-model-routing.md`

- [x] TASK-459: Each run gets its own worktree and only the keys its CLI needs: the launcher creates `.claude/worktrees/dispatch-<id>` at the current HEAD, runs the child there, and hands the child an allowlisted environment instead of the whole process environment - complexity: M, depends_on: TASK-458, files: [plugin/cli/dispatchlib.py, plugin/cli/tests/test_dispatch_isolation.py]
  - The orchestrator's own checkout is never the child's working directory, so a dispatched run cannot half-apply work the human has not seen, and the existing merge step keeps its meaning.
  - A machine with no git repository, or a worktree creation that fails, refuses the run and says so. Writing into the checkout instead is the failure this avoids.
  - The environment is built from a small allowlist (`PATH`, `PATHEXT`, `SystemRoot`, `HOME`, `USERPROFILE`, `TEMP`, `TMP`, the interpreter variables the CLI needs) plus that family's own credential variable and the `COMPASS_*` values the child needs. A variable whose name matches `KEY`, `TOKEN`, `SECRET` or `PASSWORD` and that the chosen family does not need is dropped.
  - Guess: the family-to-credential map is complete. It is built from each CLI's own documentation and the research's observed stores (`DEEPSEEK_API_KEY` for dsh, the `claude` login for Claude, the Kimi config file for Kimi, the Codex auth file for ChatGPT); a missing credential shows up as a coded failure and a hand-off, not as a hang.
  - Automated verification: a fixture CLI dumps its environment: with all four families' keys plus an unrelated `SOMETHING_SECRET` set, a DeepSeek run sees `DEEPSEEK_API_KEY` and none of the others, a Claude run sees no DeepSeek key, and the unrelated secret is absent from every run; a run creates a worktree at the recorded HEAD and the orchestrator's checkout gains no file; two runs of one task get two worktrees; a run in a directory that is not a git repository exits 1 and names why; `python -m pytest plugin/cli/tests -q` passes.
  - Manual verification: the human reads one printed header and finds the worktree path, and confirms the checkout was untouched after the run.
  - Entry point: `python .claude/cli/compass dispatch vault-locator --task TASK-459 --plan .compass/plans/distribution/PLAN-038-cheapest-model-routing.md` (the printed header names the worktree)

- [x] TASK-460: The run stays inside its task's files: after a child exits 0, the dispatcher compares the worktree's changed and deleted paths with the task's `files:` list, fails the run on any path outside it, fails it on any `.compass/` deletion, and records the result on the row - complexity: M, depends_on: TASK-459, files: [plugin/cli/dispatchlib.py, plugin/cli/tests/test_dispatch_scope.py], decisions: [SPEC-006-multi-host-agent-cli-support/D-03]
  - This check is the Data rule's stand-in for a dispatched child. The Data rule's automatic step is installed for Claude Code and dsh, but the research could not establish that dsh supplies the agent identity it needs, so a dispatched dsh child may be judged by nobody, and the step's own code allows a call that names no agent. On Kimi and ChatGPT there is no Compass install at all. The check replaces a promise with a measurement.
  - The rule is the task's own declaration: a task that says it touches two files may write those two and nothing else. A task whose `files:` is empty may write nothing, and its run fails on any change.
  - A `.compass/` file deletion fails the run whatever the task declared, because no builder task needs one and the Data rule forbids it outright.
  - A non-git directory, or a git failure, reports `scope: unknown` and the run fails. Passing a run nobody measured is the defect this check exists to catch.
  - Automated verification: pytest with a fixture repository and a fixture child: permitted paths only yields exit 0 and `scope: ok`; one extra path yields exit 1, the path named, `scope: failed`; a deleted `.compass` file fails even when the task declared it; paths with spaces and a rename compare correctly; an empty `files:` fails on any change; a non-git run reports `scope: unknown` and fails; `python -m pytest plugin/cli/tests -q` passes.
  - Manual verification: the human reads one real failed run's message and agrees it names the path and the task well enough to act on.
  - Entry point: `python .claude/cli/compass dispatch vault-locator --task TASK-460 --plan .compass/plans/distribution/PLAN-038-cheapest-model-routing.md`

- [x] TASK-461: What ran, and what it cost: `pricelib` prices a route-log row from tokens and a vendor rate table, and `compass routing` prints the record per family, model and task - complexity: M, depends_on: TASK-458, files: [plugin/cli/pricelib.py, plugin/cli/commands/routing.py, plugin/cli/maincli.py, plugin/cli/tests/test_pricelib.py, plugin/cli/tests/test_routing_command.py], lessons: [LESSON-subscription-cost-is-an-estimate-not-a-budget]
  - Tokens come from the child's own output where it prints them: the Claude result envelope's `total_cost_usd` and `modelUsage` through the parser the CLI already has for that envelope, the codex `--json` `token_count` events, the Kimi `stream-json` usage. Guess: the codex and Kimi JSON events carry per-turn usage in the shipped versions; the research read their on-disk logs, not their headless output, and both readers are fixture-tested and marked when the event is absent.
  - DeepSeek's child prints no usage, so its tokens are read from the dsh session log through a small `node` helper, because the log is a multi-frame zstd file and this Python has no zstd module. Guess: `node` is present wherever dsh is. Where it is absent, or the log cannot be read, the row records `tokens: unknown` and the report says so rather than showing zero.
  - The rate table is code data with each vendor page and the date it was read in a comment: DeepSeek flash and pro at peak and off-peak, OpenAI's `gpt-6-astra` short and long context, Anthropic's Opus 5.5 and Sonnet 5.5. Kimi publishes no readable per-token price, so a Kimi row is `unpriced` and the report says its cost is subscription quota, not dollars.
  - A model id outside the table is priced nothing and named in the report's unpriced list. Zero and unknown stay different words, because a report that charges an unknown model zero makes the cheapest family look free.
  - `compass routing` prints one line per family, model and agent with the task count, tokens, dollars or `unpriced`, then the totals; `--json` prints the same rows as objects; an empty or missing log prints one line saying so and exits 0.
  - Automated verification: pytest with fixture logs and a zstd session fixture built by `node` (the test skips with a named reason when `node` is absent): a known DeepSeek token count prices to the table's figure at the rate window its timestamp falls in (peak 01:00 to 04:00 and 06:00 to 10:00 UTC on weekdays), a Kimi row is `unpriced` and never 0, an unknown model is named under unpriced with no dollars, `--json` parses, an empty log exits 0, and a row with no usage is `tokens: unknown`; `python -m pytest plugin/cli/tests -q` passes.
  - Manual verification: the human reads one report showing a DeepSeek task's dollars beside a Claude task's for the same kind of work, and judges whether the difference is the one the plan promised.
  - Entry point: `python .claude/cli/compass routing`

**Pause point:** when automated verification passes, wait for the human to confirm manual verification succeeded before the next stage.

### Wave 2 (detailed): the pipeline uses the dispatcher

- [ ] TASK-462: Record the clearance fork in a decision record: which families may run work that needs the guard, what a CLI without the guard may still be sent, and the reason, so the shipped policy cites a ruling rather than a default - complexity: S, depends_on: none, files: [.compass/decisions/distribution/ADR-026-model-family-clearance.md, .compass/decisions/distribution/index.md, .compass/index.md], decisions: [SPEC-006-multi-host-agent-cli-support/D-01]
  - The record states the ruling: Claude and DeepSeek are cleared to run the work agents; Kimi and ChatGPT are not cleared until their CLI carries a Compass automatic step that the guard is shown to deny (TASK-467); a family without the guard is sent no task that writes.
  - It names the evidence behind DeepSeek's clearance. The guard's agent-identity pre-filter is unproven on a dispatched dsh child, and TASK-460's scope check measures every write against the task's `files:` and fails any `.compass/` deletion, so that check is the guard for a dispatched run. Guess: the scope check is a sufficient stand-in for the Data rule on a dispatched builder, because a run that stays inside its declared files cannot gut a vault document.
  - The record uses `## Decision` with a `D-01` bullet so `compass decisions` parses it, and names the shipped clearance table (TASK-464) as the code that reads the ruling, so the record and the policy cannot drift.
  - The number is the next free one across `.compass/decisions/` at build time; it is 026 today. The task confirms it before writing and uses that number in the file name.
  - It adds `summary:` to its properties, links itself from `.compass/decisions/distribution/index.md` and `.compass/index.md` in the same step, and carries the `[[SPEC-006-multi-host-agent-cli-support]]` dependency.
  - Automated verification: `python plugin/cli/compass decisions .compass/decisions/distribution/ADR-026-model-family-clearance.md` exits 0 and prints `parsed`; `python plugin/cli/compass coverage plans/distribution/PLAN-038-cheapest-model-routing.md` exits 0; `python -m pytest plugin/cli/tests -q` passes.
  - Manual verification: the human reads the record and agrees the clearance rule is the one to enforce, and that Kimi and ChatGPT stay off until the guard is proven.
  - Entry point: `python plugin/cli/compass decisions .compass/decisions/distribution/ADR-026-model-family-clearance.md`

- [ ] TASK-469: The dispatcher runs work that has no plan task: `--brief` carries the one-line instruction and `--files` declares the paths the run may write, so the research skill can send a researcher brief through the same walk - complexity: M, depends_on: none, files: [plugin/cli/dispatchlib.py, plugin/cli/commands/dispatch.py, plugin/cli/tests/test_dispatch_run.py, plugin/cli/tests/test_dispatch_scope.py], decisions: [SPEC-006-multi-host-agent-cli-support/D-04]
  - `compass dispatch <agent> --task <label> --brief "<one line>" --files <path[,path]>` builds the child's prompt from the brief instead of the task prompt, and the scope check reads the `--files` list instead of a plan line. The label fills the route row's `task` field, so a run that has no plan task still has a name.
  - A brief and a plan may be given together: the plan still supplies the task's size and declared files, and the brief is the instruction. `--files` together with `--plan` exits 1, because two declarations of what the run may write could let the scope check pass on the wrong one.
  - The brief must stay one line, like the task prompt, because it travels as one argv element on every family. A brief that is empty or carries a newline is a dispatcher error, never a model failure.
  - Guess: a researcher's output path is known before the run, so the research skill can name it in `--files`. A research document written at a path the caller cannot predict needs a plan-style declaration instead.
  - A brief run gets the same worktree, environment, timeout, route rows and report as a task run. The only differences are the prompt and the file declaration.
  - Automated verification: pytest with fixture CLIs: a brief run's prompt carries the brief and the two rules and stays one line; a permitted `--files` path yields `scope: ok`, an extra path fails, and an empty list permits no change; `--plan` with `--files` exits 1 naming the conflict; a brief with neither a plan nor `--files` fails `scope: unknown`; the route row's `task` is the label; `python -m pytest plugin/cli/tests -q` passes.
  - Manual verification: the human reads one brief run's header and report and confirms the child understood the brief as well as a task line.
  - Entry point: `python plugin/cli/compass dispatch vault-locator --task research-probe --brief "List the files that mention route-log." --files .compass/tmp/dispatch/research-probe.md --complexity S`

- [ ] TASK-463: The build and research skills dispatch work agents through the CLI and keep every checker on Claude: the builder and researcher spawns become dispatch runs where the policy picks a cheap family, the tester, validator and reviewer stations stay as they are, and a dispatched run's report is read by the orchestrator before its worktree is merged - complexity: L, depends_on: TASK-462, TASK-469, files: [plugin/skills/build/SKILL.md, plugin/skills/research/SKILL.md, plugin/skills/autopilot/SKILL.md, plugin/cli/tests/test_build_skill_dispatch.py, plugin/cli/tests/test_research_skill_dispatch.py, plugin/cli/tests/test_approval_loop_text.py], decisions: [SPEC-006-multi-host-agent-cli-support/D-04]
  - Build step 4 asks `compass dispatch --explain builder --task TASK-NNN --plan <plan file>` which family the task starts on. A start other than Claude sends the builder through `compass dispatch builder --task TASK-NNN --plan <plan file>`; a start on Claude keeps the Agent-tool spawn with its worktree and branch, so a machine with only Claude behaves as today. The pre-build tester, the post-build tester, the validator and the fix-loop tester keep their current spawns on Claude. The dispatch worktree is where the post-build tester runs, never the orchestrator's checkout.
  - The orchestrator reads the printed header and the report first. A run whose header says `scope=failed`, `scope=unknown`, or whose exit is nonzero, is reported to the human and never merged. A `scope=ok` run is committed on a branch created from the dispatch worktree at its recorded head, then merged with `--no-ff` in `depends_on` order, and the worktree is removed after the merge. The dispatch worktree already forks at the working branch's HEAD, so the checkpointed test files are in it.
  - Guess: a dispatched run's fix cycle is a Claude builder spawned in the dispatch worktree with the tester's diagnosis, because the headless child has exited and cannot be resumed. The fix is the one station that stays on Claude however cheap the first attempt was.
  - Research step 8 sends each researcher through `compass dispatch researcher --task research-<axis> --brief "<the axis brief>" --files <the research path> --complexity M` where the explain line starts on a cheaper family; a start on Claude keeps the current spawn. The reviewer and the consolidation stay on Claude. A research run writes only the path named in `--files`.
  - Autopilot step 4 names that build dispatches builders, so a run of the pipeline uses the same path.
  - The line ceilings in `test_approval_loop_text.py` are raised with the new text, and each edited skill stays under its raised ceiling.
  - Automated verification: the two new text tests assert that `compass dispatch` names the builder and researcher spawns, that `scope: failed` and `scope: unknown` are never merged, that the report is read before the merge, and that the tester, validator and reviewer keep their Claude spawns; `python -m pytest plugin/cli/tests -q` passes.
  - Manual verification: with `dsh` present, the human watches one task build through dispatch and sees the report before the merge, then sees a scope failure on a second run land nothing.
  - Entry point: `/compass:build next`

- [ ] TASK-464: doctor and the install skills name each family, its CLI, whether it is cleared for work that needs the guard, and the order; a family enabled without a guard is a WARN naming what is missing, and setup's model-policy section documents the `routing:` block - complexity: L, depends_on: TASK-462, files: [plugin/cli/routinglib.py, plugin/cli/commands/doctor.py, plugin/cli/tests/test_routinglib.py, plugin/cli/tests/test_doctor.py, plugin/skills/setup/SKILL.md, plugin/skills/update/SKILL.md], decisions: [SPEC-006-multi-host-agent-cli-support/D-03, SPEC-006-multi-host-agent-cli-support/D-05]
  - `routinglib` gains the clearance table the record describes: each family, whether it may run work behind the guard, and the one-line reason. The table is shipped data, and the record's `D-01` is named in its comment so a reader can trace the ruling.
  - `compass doctor` prints one row per family, cheapest first: the family, its CLI path or absent, enabled or not, cleared or not, and the reason. A family enabled and not cleared is a WARN naming the missing guard; a family enabled and cleared, or disabled, is OK.
  - The check reads the same policy `compass dispatch` reads, so a project that writes its own `routing:` block sees the order it set. A malformed block still falls back to the shipped policy with one warning, as `routinglib` already does.
  - Guess: a family's clearance is shipped data rather than a project setting. A project can change the order and the enabled set, and the clearances that follow from the ruling stay the same until the guard changes.
  - Setup's model-policy section and update's step 3 document the `routing:` block, the order, the enabled set and the clearance warning in plain words.
  - Automated verification: pytest: a machine with DeepSeek present and enabled gets a doctor row naming its CLI and clearance; a project that enables ChatGPT yields a WARN naming the missing guard; an absent family is named absent and is not a WARN; a project's own `routing:` order changes the row order; `python -m pytest plugin/cli/tests -q` passes.
  - Manual verification: the human reads `compass doctor`'s family rows on this machine and the setup and update text, and agrees the warning says what a reader needs to fix.
  - Entry point: `python plugin/cli/compass doctor`

- [ ] TASK-465: The station row carries the route: a finished dispatch records its dispatch id, family, reason and dollars beside the task and the verdict, so `compass stations` can group by family as it groups by model today - complexity: L, depends_on: TASK-463, TASK-469, files: [plugin/cli/dispatchlib.py, plugin/cli/stationlib.py, plugin/cli/commands/stations.py, plugin/cli/tests/test_dispatch_run.py, plugin/cli/tests/test_stationlib.py, plugin/cli/tests/test_stations.py, plugin/cli/tests/test_stations_post.py], decisions: [SPEC-006-multi-host-agent-cli-support/D-04]
  - A dispatched run whose task line is in its plan appends one station row when it finishes, built from the child's report through `stationlib.parse_report` so its station and verdict mean what they mean on a hook-written row, plus `dispatch_id`, `family`, `model`, `outcome`, `scope`, `reason`, `usd` and `cost_state`. The row is written once per dispatch, not once per attempt; the attempts stay in the route log.
  - The dollars come from `pricelib.price_row` on the final attempt, so a Claude run carries the child's own figure, a priced DeepSeek run carries the table's figure, and a run whose tokens are unknown carries `usd: null` with `cost_state: unknown`. The station row never stands a zero in for an unknown cost.
  - A brief run with no plan task writes no station row, because `compass stations` joins rows to a plan's task letters and a synthetic label is not one. Its route rows still record the run.
  - `compass stations` groups by letter, family, model and station, and prints a `family` column between `letter` and `model`. A row with no family prints `-` and never merges into a family group.
  - Guess: the family column belongs in the existing table rather than a second report. A reader comparing letters already looks at model and station there, and family is the third route fact.
  - Automated verification: pytest: a successful dispatch on a fixture CLI writes exactly one station row with the dispatch id, family, model, reason and priced dollars; a run that never succeeds writes one row with its outcome and no dollars; a brief run with no plan task writes no station row; `compass stations` prints the family column and groups rows by it; a row with no family stays under `-`; `python -m pytest plugin/cli/tests -q` passes.
  - Manual verification: the human runs one dispatch, then reads `compass stations --plan PLAN-038` beside `compass routing` and finds the same family and dollar figure in both.
  - Entry point: `python plugin/cli/compass stations --plan PLAN-038`

- [ ] TASK-466: Live acceptance on one real stage of a plan: one stage of this repository's own work built with DeepSeek builders through dispatch, every check run as today, the record read, the validation pass rate compared with the same kind of work done by Claude, and the result written into the research - complexity: M, depends_on: TASK-463, TASK-465, files: [.compass/research/distribution/RESEARCH-cheapest-model-routing.md], decisions: [SPEC-006-multi-host-agent-cli-support/D-02]
  - One real stage of one approved plan in this repository is built through the build skill, so its builders run through dispatch on DeepSeek and its testers, validator and reviewer run on Claude. The stage is chosen for a task whose size letter puts DeepSeek in the walk and whose files are executable source; the plan and task id are recorded in the research note.
  - The run's record is read: the route rows name the family and model, the station row names the route, `compass routing` prices the run or says unknown, and the validation verdict is recorded beside the same kind of work done by Claude from the station log. The comparison states the pass rate and the cost, and names its sample size, so one run is not read as a rate.
  - A builder run that fails its scope check or its tests is recorded as the outcome, not hidden and not re-run until it passes. The acceptance is the first real result.
  - The research note gains a section with the date, the plan and task, every attempt's family and model, the verdict, the cost or `unknown`, and whether the outcome supports the stage's premise.
  - Guess: one stage is enough to show the pipeline works. The pass-rate comparison is indicative, not a measured rate.
  - Automated verification: `python -m pytest plugin/cli/tests -q` passes; `python plugin/cli/compass routing` prints a row for the run with a family and a dollar figure or `unknown`; `python plugin/cli/compass stations --plan <plan>` shows the run; the research note carries the new section.
  - Manual verification: the human reads the research section and agrees the comparison is fair and the sample size is stated.
  - Entry point: none: this task runs a real build and records the result in the research; its deliverable is the record, not a new executable path

- [ ] TASK-467: A guard on Kimi and ChatGPT: install a Compass automatic-step file for each CLI from the one manifest the plugin already installs, establish whether its PreToolUse event carries an agent identity the guard can judge, and clear the family for work behind the guard only when the guard is shown to deny - complexity: L, depends_on: TASK-462, TASK-464, files: [plugin/cli/hostlib.py, plugin/cli/modelslib.py, plugin/cli/routinglib.py, plugin/skills/update/SKILL.md, plugin/cli/tests/test_hostlib.py, plugin/cli/tests/test_routinglib.py, .compass/decisions/distribution/ADR-026-model-family-clearance.md], decisions: [SPEC-006-multi-host-agent-cli-support/D-03]
  - `hostlib` gains a materializer for Kimi and ChatGPT that writes each CLI's automatic-step file from the one manifest, idempotently, and leaves a user's own file alone. The apply and update loop calls it when the CLI is present, the way it already materializes dsh.
  - A probe records the PreToolUse event each CLI sends: whether it carries `agent_id` or `agent_type`, whether a `compass guard` command runs, and whether a delete under `.compass/` is denied. The probe's output is the evidence for clearing.
  - `modelslib` gains a host catalog for each family this task installs for, with the model names the CLI accepts. A family with no catalog entry still resolves to `inherit`, the CLI's own default.
  - `routinglib`'s clearance table changes only for a family whose probe shows the guard denies. A family that stays uncleared keeps its shipped enabled state and its doctor WARN.
  - When a probe clears a family, the decision record from TASK-462 is updated with the probe's result and the new set, so the record and the table still agree. A family that stays uncleared gets the same note.
  - The update skill names the new automatic-step install for the two families.
  - Guess: `kimi` and `codex` each offer a hooks file with a PreToolUse event that runs a shell command and can name the agent. The probe is the first test of it. Where a CLI offers no hook, the family stays uncleared and the task records why.
  - Automated verification: pytest with fixture CLI hook files and event payloads: the materializer writes the guard entry once, a second apply changes nothing, and a user entry survives; a probe event with no identity does not clear; an event with an identity and a denied delete clears; the clearance table and doctor WARN follow; `python -m pytest plugin/cli/tests -q` passes.
  - Manual verification: on a machine with Kimi or ChatGPT, the human runs the probe, reads the event it printed, and confirms the clearance line matches.
  - Entry point: `python plugin/cli/compass doctor`

- [ ] TASK-468: Calibrate the ceilings from the route log: compare each size letter's outcome per family once the log holds enough real runs, and change the shipped ceilings when the letters were wrong - complexity: S, depends_on: TASK-466, TASK-467, files: [plugin/cli/routinglib.py, plugin/cli/tests/test_routinglib.py, .compass/research/distribution/RESEARCH-cheapest-model-routing.md]
  - The evidence bar is fixed before the log is read: at least ten finished runs per size letter per family, and a run counts only when its outcome is `ok`, `timeout` or `failed`; a dispatcher bug is not a model outcome. Fewer rows means no change and a `not enough rows` note.
  - Each letter's outcome and cost is compared per family. A small task that succeeds on DeepSeek at the same rate as a medium task on Claude suggests the letter is too strict; a large task that fails on DeepSeek and succeeds one family up suggests the ceiling is too loose.
  - `CLIMB_CEILING` changes only when the rows support it, and the research note records the before, the after and the rows behind it. Otherwise the note records that the ceiling held.
  - Guess: ten rows per cell is enough to see a difference. The first calibration is a small sample, because no published router measured these tasks.
  - Automated verification: pytest with fixture logs: a log under the bar yields no change; a log over the bar with a better outcome one family up raises the ceiling; a worse outcome tightens it; the research note carries the before and after; `python -m pytest plugin/cli/tests -q` passes.
  - Manual verification: the human reads the comparison table and agrees each change follows the rows.
  - Entry point: `python plugin/cli/compass routing --json`

**Pause point:** when automated verification passes, wait for the human to confirm manual verification succeeded before the next stage.

## Later (intent only)

These carry intent, not instructions. Each is written out in full only once the stage before it has landed and its outcome is known.

- [ ] TASK-470: Record the dsh session log on the DeepSeek route row so its tokens price: locate the log the run wrote, put its path on the row, and let `pricelib` read the zstd frames; today every DeepSeek row is `unknown` because no row names one - files: [plugin/cli/dispatchlib.py, plugin/cli/pricelib.py, plugin/cli/tests/test_dispatch_run.py, plugin/cli/tests/test_pricelib.py]

## Risks

- **`dsh --profile headless` may not carry a builder task at all.** Wave 1's live run proved a locator can run and report; a builder needs writes, a tool list and a worktree, and that is still unproven. Mitigation: TASK-463's manual check watches one task build through dispatch; if it fails, builders stay on Claude and the plan reports the mismatch before TASK-466.
- **The guard may not judge a dispatched child.** The generated dsh automatic step carries no agent identity check, and the research could not establish that dsh supplies one, so the guard may allow every call. Mitigation: TASK-460's scope check, which fails any write outside the task's files and any vault deletion; the record says the guard may have allowed the call.
- **Kimi and ChatGPT have no full Compass install.** Enabling them is the deliberate risk the callout asks about. Mitigation: they are off by default, doctor warns when one is enabled without a cleared guard, TASK-467 installs the guard's automatic step and clears a family only when the probe shows it denies, and a full install stays out of scope.
- **DeepSeek cost is unreadable until the route row names its session log.** The zstd log is readable by `pricelib` through `node`, but no route row names one today, so a DeepSeek row records `tokens: unknown`. Mitigation: TASK-470 names the log on the row; until it lands the report says unknown and never charges zero.
- **A brief run has no plan line to declare its files.** The research skill's briefs are not task lines. Mitigation: TASK-469's `--files` declaration; a brief without one fails `scope: unknown` rather than passing unmeasured.
- **A dispatched run costs an orchestrator round trip.** Reading the report and merging a worktree is manual orchestration today. Mitigation: the stage is planned for work agents, and the parallel and merge steps stay as the build skill already has them.
- **The size ceiling is a guess.** Mitigation: the shipped ceilings are data, TASK-468 recalibrates them from real rows, and a small task that fails is handed to the human rather than up the order.

## Inherited Questions (from spec)

All four questions the spec left to research are answered here.

- **How a task's difficulty is judged, and who judges it.** The plan's own size letter, read by `routinglib` from the plan file, sets a ceiling on how far up the order the task may climb; the tester's or validator's verdict is the signal that actually moves it. The orchestrator judges nothing by feel, and the child never judges itself. Guess: the letter is a usable signal for tasks like these, which no published router measured.
- **What "fails" means for a hand-off.** A coded failure on the child (dsh's terminal codes, codex's usage-limit code, a Kimi error title), a timeout, or an unavailable binary. A failed test or a failed scope check is a different outcome: it moves the task up within its ceiling and never counts as a model failure.
- **Whether an agent hands its work on itself, or the orchestrator dispatches.** The orchestrating Claude session dispatches through `compass dispatch` and stays the only party that talks to the human; a child that re-dispatched could not hold the approvals and would pay a round trip for nothing.
- **How cost is measured per model and per task.** From the tokens each child reports, priced against a vendor rate table checked in with the policy, written on the route row. Where a child reports no tokens or the row names no log, the record says unknown, and a model with no published per-token rate is `unpriced`.
