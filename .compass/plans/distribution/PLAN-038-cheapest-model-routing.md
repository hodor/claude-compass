---
title: "Work Runs on the Cheapest Model That Fits"
type: plan
status: draft
confidence: medium
area: methodology
tags: [model-policy, cost, routing, deepseek, kimi, chatgpt, claude, dispatch, gates]
created: 2026-12-04
updated: 2026-12-04
spec: "[[SPEC-036-work-runs-on-the-cheapest-model-that-fits]]"
depends_on: ["[[specs/distribution/SPEC-036-work-runs-on-the-cheapest-model-that-fits]]", "[[specs/distribution/SPEC-008-central-model-resolution-table]]", "[[specs/distribution/SPEC-006-multi-host-agent-cli-support]]", "[[research/distribution/RESEARCH-cheapest-model-routing]]"]
summary: "Compass gains a dispatch that runs one agent task on the cheapest model family that fits, hands the task up the cost order on a missing, exhausted or failing child, records the model and the cost per task, and ships Kimi and ChatGPT switched off because those CLIs have no Compass guard"
---

# Work Runs on the Cheapest Model That Fits

```mermaid
flowchart TB
  subgraph W1["Stage 1: the dispatch, proven on DeepSeek"]
    T1["001 Policy: order, family, ceiling"] --> T2["002 Headless launcher, four CLIs"]
    T2 --> T3["003 Own worktree, own keys"]
    T3 --> T4["004 The run stays inside its files"]
    T2 --> T5["005 What ran, and what it cost"]
  end
  subgraph W2["Stage 2: the pipeline uses it"]
    T6["006 Decision record: which families are cleared"]
    T7["007 Build and research skills dispatch"]
    T8["008 doctor names each family"]
    T9["009 The station row carries the route"]
    T10["010 A real stage built on DeepSeek"]
    T11["011 A guard on Kimi and ChatGPT"]
    T12["012 Calibrate the ceilings"]
  end
  T4 --> T6
  T5 --> T6
  T6 --> T7 --> T8 --> T9 --> T10
  T9 --> T11
  T10 --> T12
```

> [!IMPORTANT]
> You decide: whether Compass sends pipeline work to a cheaper model, and whether it may send work to a CLI where the guard and the review approval point do not exist. Approving this plan approves DeepSeek first for builder, researcher and lookup work on any machine with the DeepSeek harness, with your checks unchanged: the pre-build tester station, the post-build tester, the validator and the review all stay where they are. This part is a condition, not a footnote: Kimi Code and Codex get no Compass install at all, so on those two CLIs there is no automatic step applying the Data rule (nothing destroys information), no vault (the project's document folder) automatic step, and no review. This plan therefore ships DeepSeek and Claude switched on, and Kimi and ChatGPT named in the order but switched off, reachable only by a line you write in the project's model policy, which prints what is missing whenever it is present. Pick one for the shipped policy, and approve the plan with it:
> 1. DeepSeek now, Kimi and ChatGPT off until a guard exists on those CLIs (Recommended). The cheapest cleared family takes the work; the two uncleared families are one policy line away when you want them.
> 2. All four families on now. DeepSeek and Kimi carry most of the work, ChatGPT follows, Claude last. The Data rule on Kimi and ChatGPT rests only on the post-run check that a run stays inside its task's files, and no review runs there.
> 3. DeepSeek and Claude only. The Kimi and ChatGPT launchers come out of the plan, not just the shipped order.

## Goal

This plan implements [[SPEC-036-work-runs-on-the-cheapest-model-that-fits]] from [[RESEARCH-cheapest-model-routing]]. Today the orchestrating Claude session spawns every agent, so all pipeline work is paid from the Claude quota; on a machine with the DeepSeek harness the same agents already route to DeepSeek, but only when the human happens to start dsh. The missing piece is a dispatcher: one command that runs a single agent task on the cheapest model family that fits, walks the task up the cost order when a child is absent, out of quota or failing, records which model ran it and what it cost, and leaves the approvals with the Claude session. The shipped order is DeepSeek, then Kimi, then ChatGPT, then Claude, cheapest first and Claude last.

## The stages

Stage 1 (the first wave below) builds the dispatcher and proves it against DeepSeek. A policy module says what the order is and how far a task may climb; a launcher runs one headless child on the chosen family and reads its failure as a coded hand-off; each run gets its own git worktree and only the environment variables its own CLI needs; a check after the run proves the work stayed inside the task's declared files; and a report says which family ran each task and what it cost. The stage ends when `compass dispatch` has run a real agent task on DeepSeek in this repository and the record names the model and the dollars.

Stage 2 makes the pipeline use it. The decision record states which families are cleared and why; the build and research skills spawn through the dispatcher for work agents and keep every checker on Claude; the doctor and the install skills name each family and whether it is cleared to run work that needs the guard; the station log carries the route beside the task; and a live run of one real stage checks the whole thing. The plan then names the work that would clear Kimi and ChatGPT, which is giving them a Compass guard, and the work that recalibrates the ceilings from real rows.

## Prerequisites

- `dsh` on `PATH` with `DEEPSEEK_API_KEY` exported, so the DeepSeek path can be exercised live. The research found the harness home present on the development machine but no `dsh` binary on `PATH`.
- [[specs/distribution/SPEC-036-work-runs-on-the-cheapest-model-that-fits]], [[specs/distribution/SPEC-008-central-model-resolution-table]] and [[specs/distribution/SPEC-006-multi-host-agent-cli-support]] approved, and [[research/distribution/RESEARCH-cheapest-model-routing]] complete.
- Git worktrees usable under `.claude/worktrees/`, and `python` on `PATH` as the CLI already requires.
- `node` on `PATH` where DeepSeek cost is to be read from a dsh session log. Without it the cost is recorded as unknown.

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
- A Compass install for Kimi or Codex: their automatic-step file, guard command, skills and agents. The intent list names that work.
- Running a checker agent on a non-Claude family. The tester and validator are the check, and this plan keeps them on the model family that leads on agentic work today, so a cheap builder is still checked by the strongest checker available.
- Reading a model's cost where its own output does not carry tokens and its log is unreadable here. The row says unknown.
- Changing the vault format, the pipeline stages or the artifact schema.
- Adding a family beyond the four named.

## Phases

### Wave 1 (detailed): dispatch one task to the cheapest family that fits

- [ ] TASK-001: The routing policy and the read-only dispatch surface: `routinglib` holds the cost order as data, the family-to-CLI map, the per-task ceiling and the reason a family was chosen; `compass dispatch --explain` prints the choice for one task without running anything - complexity: M, depends_on: none, files: [plugin/cli/routinglib.py, plugin/cli/commands/dispatch.py, plugin/cli/maincli.py, plugin/cli/tests/test_routinglib.py, plugin/cli/tests/test_dispatch_explain.py], decisions: [SPEC-006-multi-host-agent-cli-support/D-05], lessons: [LESSON-threshold-in-prose-becomes-the-criterion]
  - The shipped order is `[deepseek, kimi, chatgpt, claude]`; the shipped enabled set is `[deepseek, claude]`. A project names its own order and enabled set in a `routing:` block in `.compass/meta/models.yaml`, so the shipped default is data one line can change.
  - Difficulty sets a ceiling, never a start. Every enabled task starts at the cheapest enabled family, and the task's size, read from its `complexity:` field, says how far up the order it may climb: a small task may not leave DeepSeek, a medium task may climb one family, a large task may climb two. Guess: the size letter is a usable difficulty signal for agentic pipeline tasks. No published router was measured on tasks like these (the research's own gap), and the letter is the planner's own estimate, so the plan judges after the cheap attempt, where test verdicts are the measured signal in code work, and treats difficulty only as a ceiling.
  - Guess: a small task whose retries are spent is handed to the human rather than to a dearer family. The spec says an easy task never goes further up the order; the human is the reader who decides whether the letter was wrong.
  - `compass dispatch --explain <agent> --task TASK-NNN --plan <plan file>` prints one line naming the agent, the task, its size letter, the enabled families on this machine, the starting family, its resolved model from the model policy's resolve step (the same table that names each agent's model today), and the reason. `--complexity <letter>` overrides the plan read for ad-hoc work; a task id found in no plan and no `--complexity` prints a warning and treats the task as medium.
  - A malformed `routing:` block falls back to the shipped order with a warning and never raises; an unknown family name in the order is skipped with a warning; an empty enabled set resolves to Claude alone, so a broken policy degrades to today rather than to nothing.
  - Family detection is the machine's truth, never a question: a family is available when its CLI is on `PATH`, and an enabled family that is unavailable is absent from the printed choice.
  - Automated verification: pytest `plugin/cli/tests/test_routinglib.py` and `test_dispatch_explain.py`, with cases that a small task never chooses above DeepSeek once its retries are spent, a medium task climbs one family, a large task climbs two but never past the last, a malformed `routing:` block yields the shipped policy plus one warning and exit 0, an unknown family in the order is named in a warning, an empty enabled set yields Claude, an absent `dsh` removes DeepSeek from the printed choice, and `--explain` writes nothing to the vault or the logs; `python -m pytest plugin/cli/tests -q` passes.
  - Manual verification: the human reads `--explain` output for one small, one medium and one large task and agrees the printed reason says what actually decided it.
  - Entry point: `python .claude/cli/compass dispatch --explain builder --task TASK-001 --plan .compass/plans/distribution/PLAN-038-cheapest-model-routing.md`

- [ ] TASK-002: The headless launcher: `dispatchlib` starts one child on the chosen family, reads its failure as a coded hand-off, walks the order and records every attempt; `compass dispatch <agent> --task ...` is the run path - complexity: L, depends_on: TASK-001, files: [plugin/cli/dispatchlib.py, plugin/cli/commands/dispatch.py, plugin/cli/tests/test_dispatchlib.py, plugin/cli/tests/test_dispatch_run.py], decisions: [SPEC-006-multi-host-agent-cli-support/D-01, SPEC-006-multi-host-agent-cli-support/D-02], lessons: [LESSON-codex-exec-background-needs-closed-stdin]
  - One argv builder per family: DeepSeek is `dsh --profile headless <prompt>`; Claude is `claude -p <prompt> --model <model> --output-format json --strict-mcp-config` with the agent's own `tools:` as `--allowedTools`; Kimi is `kimi -p <prompt> --output-format stream-json --model <model>`; ChatGPT is `codex exec --json -s workspace-write -m <model> <prompt>`. Every child gets `stdin=DEVNULL`, a timeout from the config, a hidden console on Windows, and the whole prompt as one argument.
  - Guess: the Kimi and ChatGPT argv shapes work as published. Neither was run headless end to end in the research, and their launchers are exercised only by fixture CLIs until you enable them.
  - Guess: `dsh --profile headless` can carry a builder's file writes, tool list and worktree at all. No live dsh dispatch was observed in the research, so this is the premise TASK-002 tests first.
  - Failure is a code, not a message. An absent binary skips its family. A nonzero exit whose stderr carries `dsh: <CODE>:` with a terminal code (`QUOTA`, `AUTH`, `MISSING_CREDENTIAL`, `INVALID_CREDENTIAL`, `NO_ADAPTER`, `CONTEXT_WINDOW_EXCEEDED`), or a codex quota failure (read from the run's session record field `codex_error_info: "usage_limit_exceeded"`, or from the printed `ERROR: You've hit your usage limit` line, since the child's output carries no code token; whether `codex exec --json` emits the code is unverified), or a Kimi error title (`Login required`, `No model configured`, `Provider rate limit`, `Provider authentication error`), or a run past its timeout, hands the task to the next enabled family. Exit code 2, a malformed argv, stops the walk and is reported as a dispatcher bug, because handing our own argument error to another model hides it.
  - Guess: the DeepSeek route can be chosen per run. `dsh --profile headless` has no model flag and reads its profile, so this plan chooses the family and accepts the profile's DeepSeek model; choosing between DeepSeek's cheap and strong model per task needs a second profile and waits. A run that needs it prints which model the profile used.
  - The last attempt's final message is written to `.compass/tmp/dispatch/<dispatch id>/report.md`; the command prints one header line naming the family, model, attempt count and reason, then the report. Every attempt appends one row to `.compass/meta/route-log.jsonl` with the dispatch id, time, agent, task, family, model, attempt, outcome, failure code and report path.
  - `compass dispatch --probe` prints each family, its CLI path or absent, and its version line when the CLI answers one cheaply. It asks nothing.
  - Automated verification: pytest over fixture CLIs on `PATH`: a success stops the walk; a `dsh: QUOTA:` failure walks to the next enabled family; a codex fixture that prints the usage-limit line and exits 1 walks to the next enabled family; a missing binary is skipped with no question; an exit 2 fails loudly with no walk; a child that sleeps past the timeout walks and records `timeout`; the fixture asserts its stdin is at EOF; every attempt leaves exactly one route-log row and the report holds the last child's message; `--probe` names an absent family as absent; `python -m pytest plugin/cli/tests -q` passes.
  - Manual verification: on a machine with `dsh` and a key, `compass dispatch vault-locator --task TASK-002 --plan <plan file>` prints a report and `compass routing` later shows its row.
  - Entry point: `python .claude/cli/compass dispatch vault-locator --task TASK-002 --plan .compass/plans/distribution/PLAN-038-cheapest-model-routing.md`

- [ ] TASK-003: Each run gets its own worktree and only the keys its CLI needs: the launcher creates `.claude/worktrees/dispatch-<id>` at the current HEAD, runs the child there, and hands the child an allowlisted environment instead of the whole process environment - complexity: M, depends_on: TASK-002, files: [plugin/cli/dispatchlib.py, plugin/cli/tests/test_dispatch_isolation.py]
  - The orchestrator's own checkout is never the child's working directory, so a dispatched run cannot half-apply work the human has not seen, and the existing merge step keeps its meaning.
  - A machine with no git repository, or a worktree creation that fails, refuses the run and says so. Writing into the checkout instead is the failure this avoids.
  - The environment is built from a small allowlist (`PATH`, `PATHEXT`, `SystemRoot`, `HOME`, `USERPROFILE`, `TEMP`, `TMP`, the interpreter variables the CLI needs) plus that family's own credential variable and the `COMPASS_*` values the child needs. A variable whose name matches `KEY`, `TOKEN`, `SECRET` or `PASSWORD` and that the chosen family does not need is dropped.
  - Guess: the family-to-credential map is complete. It is built from each CLI's own documentation and the research's observed stores (`DEEPSEEK_API_KEY` for dsh, the `claude` login for Claude, the Kimi config file for Kimi, the Codex auth file for ChatGPT); a missing credential shows up as a coded failure and a hand-off, not as a hang.
  - Automated verification: a fixture CLI dumps its environment: with all four families' keys plus an unrelated `SOMETHING_SECRET` set, a DeepSeek run sees `DEEPSEEK_API_KEY` and none of the others, a Claude run sees no DeepSeek key, and the unrelated secret is absent from every run; a run creates a worktree at the recorded HEAD and the orchestrator's checkout gains no file; two runs of one task get two worktrees; a run in a directory that is not a git repository exits 1 and names why; `python -m pytest plugin/cli/tests -q` passes.
  - Manual verification: the human reads one printed header and finds the worktree path, and confirms the checkout was untouched after the run.
  - Entry point: `python .claude/cli/compass dispatch vault-locator --task TASK-003 --plan .compass/plans/distribution/PLAN-038-cheapest-model-routing.md` (the printed header names the worktree)

- [ ] TASK-004: The run stays inside its task's files: after a child exits 0, the dispatcher compares the worktree's changed and deleted paths with the task's `files:` list, fails the run on any path outside it, fails it on any `.compass/` deletion, and records the result on the row - complexity: M, depends_on: TASK-003, files: [plugin/cli/dispatchlib.py, plugin/cli/tests/test_dispatch_scope.py], decisions: [SPEC-006-multi-host-agent-cli-support/D-03]
  - This check is the Data rule's stand-in for a dispatched child. The Data rule's automatic step is installed for Claude Code and dsh, but the research could not establish that dsh supplies the agent identity it needs, so a dispatched dsh child may be judged by nobody, and the step's own code allows a call that names no agent. On Kimi and ChatGPT there is no Compass install at all. The check replaces a promise with a measurement.
  - The rule is the task's own declaration: a task that says it touches two files may write those two and nothing else. A task whose `files:` is empty may write nothing, and its run fails on any change.
  - A `.compass/` file deletion fails the run whatever the task declared, because no builder task needs one and the Data rule forbids it outright.
  - A non-git directory, or a git failure, reports `scope: unknown` and the run fails. Passing a run nobody measured is the defect this check exists to catch.
  - Automated verification: pytest with a fixture repository and a fixture child: permitted paths only yields exit 0 and `scope: ok`; one extra path yields exit 1, the path named, `scope: failed`; a deleted `.compass` file fails even when the task declared it; paths with spaces and a rename compare correctly; an empty `files:` fails on any change; a non-git run reports `scope: unknown` and fails; `python -m pytest plugin/cli/tests -q` passes.
  - Manual verification: the human reads one real failed run's message and agrees it names the path and the task well enough to act on.
  - Entry point: `python .claude/cli/compass dispatch vault-locator --task TASK-004 --plan .compass/plans/distribution/PLAN-038-cheapest-model-routing.md`

- [ ] TASK-005: What ran, and what it cost: `pricelib` prices a route-log row from tokens and a vendor rate table, and `compass routing` prints the record per family, model and task - complexity: M, depends_on: TASK-002, files: [plugin/cli/pricelib.py, plugin/cli/commands/routing.py, plugin/cli/maincli.py, plugin/cli/tests/test_pricelib.py, plugin/cli/tests/test_routing_command.py], lessons: [LESSON-subscription-cost-is-an-estimate-not-a-budget]
  - Tokens come from the child's own output where it prints them: the Claude result envelope's `total_cost_usd` and `modelUsage` through the parser the CLI already has for that envelope, the codex `--json` `token_count` events, the Kimi `stream-json` usage. Guess: the codex and Kimi JSON events carry per-turn usage in the shipped versions; the research read their on-disk logs, not their headless output, and both readers are fixture-tested and marked when the event is absent.
  - DeepSeek's child prints no usage, so its tokens are read from the dsh session log through a small `node` helper, because the log is a multi-frame zstd file and this Python has no zstd module. Guess: `node` is present wherever dsh is. Where it is absent, or the log cannot be read, the row records `tokens: unknown` and the report says so rather than showing zero.
  - The rate table is code data with each vendor page and the date it was read in a comment: DeepSeek flash and pro at peak and off-peak, OpenAI's `gpt-6-astra` short and long context, Anthropic's Opus 5.5 and Sonnet 5.5. Kimi publishes no readable per-token price, so a Kimi row is `unpriced` and the report says its cost is subscription quota, not dollars.
  - A model id outside the table is priced nothing and named in the report's unpriced list. Zero and unknown stay different words, because a report that charges an unknown model zero makes the cheapest family look free.
  - `compass routing` prints one line per family, model and agent with the task count, tokens, dollars or `unpriced`, then the totals; `--json` prints the same rows as objects; an empty or missing log prints one line saying so and exits 0.
  - Automated verification: pytest with fixture logs and a zstd session fixture built by `node` (the test skips with a named reason when `node` is absent): a known DeepSeek token count prices to the table's figure at the rate window its timestamp falls in (peak 01:00 to 04:00 and 06:00 to 10:00 UTC on weekdays), a Kimi row is `unpriced` and never 0, an unknown model is named under unpriced with no dollars, `--json` parses, an empty log exits 0, and a row with no usage is `tokens: unknown`; `python -m pytest plugin/cli/tests -q` passes.
  - Manual verification: the human reads one report showing a DeepSeek task's dollars beside a Claude task's for the same kind of work, and judges whether the difference is the one the plan promised.
  - Entry point: `python .claude/cli/compass routing`

**Pause point:** when automated verification passes, wait for the human to confirm manual verification succeeded before the next stage.

## Later (intent only)

These carry intent, not instructions. Each is written out in full only once the stage before it has landed and its outcome is known.

- [ ] TASK-006: Record the clearance fork in a decision record: which families may run work that needs the guard, what a CLI without the guard may still be sent, and the reason, so the shipped policy cites a ruling rather than a default - files: [.compass/decisions/distribution/ADR-0NN-model-family-clearance.md], decisions: [SPEC-006-multi-host-agent-cli-support/D-01]
- [ ] TASK-007: The build and research skills dispatch work agents through the CLI and keep every checker on Claude: the builder and researcher spawns become dispatch runs where the policy picks a cheap family, the tester, validator and reviewer stations stay as they are, and a dispatched run's report is read by the orchestrator before its worktree is merged - files: [plugin/skills/build/SKILL.md, plugin/skills/research/SKILL.md, plugin/skills/autopilot/SKILL.md], decisions: [SPEC-006-multi-host-agent-cli-support/D-04]
- [ ] TASK-008: doctor and the install skills name each family, its CLI, whether it is cleared for work that needs the guard, and the order; a family enabled without a guard is a WARN naming what is missing, and setup's model-policy section documents the `routing:` block - files: [plugin/cli/commands/doctor.py, plugin/cli/tests/test_doctor.py, plugin/skills/setup/SKILL.md, plugin/skills/update/SKILL.md], decisions: [SPEC-006-multi-host-agent-cli-support/D-03, SPEC-006-multi-host-agent-cli-support/D-05]
- [ ] TASK-009: The station row carries the route: a finished dispatch records its dispatch id, family, reason and dollars beside the task and the verdict, so `compass stations` can group by family as it groups by model today - files: [plugin/cli/stationlib.py, plugin/cli/tests/test_stationlib.py], decisions: [SPEC-006-multi-host-agent-cli-support/D-04]
- [ ] TASK-010: Live acceptance on one real stage of a plan: one stage of this repository's own work built with DeepSeek builders through dispatch, every check run as today, the record read, the validation pass rate compared with the same kind of work done by Claude, and the result written into the research - files: [.compass/research/distribution/RESEARCH-cheapest-model-routing.md], decisions: [SPEC-006-multi-host-agent-cli-support/D-02]
- [ ] TASK-011: A guard on Kimi and ChatGPT: install a Compass automatic-step file for each CLI from the one manifest the plugin already installs, establish whether its PreToolUse event carries an agent identity the guard can judge, and clear the family for work behind the guard only when the guard is shown to deny - files: [plugin/cli/hostlib.py, plugin/cli/modelslib.py, plugin/skills/update/SKILL.md, plugin/cli/tests/test_hostlib.py], decisions: [SPEC-006-multi-host-agent-cli-support/D-03]
- [ ] TASK-012: Calibrate the ceilings from the route log: compare each size letter's outcome per family once the log holds enough real runs, and change the shipped ceilings when the letters were wrong - files: [plugin/cli/routinglib.py, plugin/cli/tests/test_routinglib.py]

## Risks

- **`dsh --profile headless` may not carry a builder task at all.** No live dsh dispatch was observed in the research, and a builder needs writes, a tool list and a worktree. Mitigation: TASK-002's live run is the first test of it; if it fails, that agent stays on Claude and the plan reports the mismatch before Stage 2 rather than building a dispatcher that cannot dispatch.
- **The guard may not judge a dispatched child.** The generated dsh automatic step carries no agent identity check, and the research could not establish that dsh supplies one, so the guard may allow every call. Mitigation: TASK-004's scope check, which fails any write outside the task's files and any vault deletion; the record says the guard may have allowed the call.
- **Kimi and ChatGPT have no Compass install.** Enabling them is the deliberate risk the callout asks about. Mitigation: they are off by default, a warning names the missing guard, automatic steps and review whenever they are on, and TASK-011 is the way to clear them.
- **DeepSeek cost is unreadable without `node`.** Mitigation: the row records `tokens: unknown`, the report says so, and no unreadable model is ever charged zero.
- **A dispatched run costs an orchestrator round trip.** Reading the report and merging a worktree is manual orchestration today. Mitigation: the stage is planned for work agents, and the parallel and merge steps stay as the build skill already has them.
- **The size ceiling is a guess.** Mitigation: the shipped ceilings are data, TASK-012 recalibrates them from real rows, and a small task that fails is handed to the human rather than up the order.

## Inherited Questions (from spec)

All four questions the spec left to research are answered here.

- **How a task's difficulty is judged, and who judges it.** The plan's own size letter, read by `routinglib` from the plan file, sets a ceiling on how far up the order the task may climb; the tester's or validator's verdict is the signal that actually moves it. The orchestrator judges nothing by feel, and the child never judges itself. Guess: the letter is a usable signal for tasks like these, which no published router measured.
- **What "fails" means for a hand-off.** A coded failure on the child (dsh's terminal codes, codex's usage-limit code, a Kimi error title), a timeout, or an unavailable binary. A failed test or a failed scope check is a different outcome: it moves the task up within its ceiling and never counts as a model failure.
- **Whether an agent hands its work on itself, or the orchestrator dispatches.** The orchestrating Claude session dispatches through `compass dispatch` and stays the only party that talks to the human; a child that re-dispatched could not hold the approvals and would pay a round trip for nothing.
- **How cost is measured per model and per task.** From the tokens each child reports, priced against a vendor rate table checked in with the policy, written on the route row. Where a child reports no tokens or its log is unreadable here, the record says unknown, and a model with no published per-token rate is `unpriced`.
