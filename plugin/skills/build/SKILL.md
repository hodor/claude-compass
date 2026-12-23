---
name: build
description: Execute tasks from active.md by spawning builder agents. Handles parallel execution for non-overlapping tasks, the fix loop, and validation.
version: 1.0.0
allowed-tools: [Read, Glob, Grep, Bash, Agent, Write, Edit, AskUserQuestion]
when_to_use: "Use when the user wants to execute planned tasks. Triggers: 'build this', 'execute the tasks', 'run the plan', 'start building', 'implement this'."
argument-hint: "[TASK-NNN | next | all | all-phases]"
---

# Build

Spawn builder agents to execute tasks. The main conversation orchestrates; it does not code directly.

## Arguments

- `TASK-NNN` - execute that specific task
- `next` - pick the first unchecked task with no unmet dependencies
- `all` - execute all ready tasks (respecting dependencies, parallel when files don't overlap)
- `all-phases` - same as `all` but skip the per-phase pause for manual verification. Run end-to-end, pause only after the last phase.
- (no argument) - list available tasks, then ask which through `AskUserQuestion`, exactly one question per call: "Which task should I build?". The recommended task (the `next` pick) comes first, labelled "(Recommended)"; each option is one short line naming the task and what choosing it does; "Other" stays open for free text. Never put several questions in one message or one call.

## Protocol

1. **Read** `.compass/active.md` and `.compass/index.md`. Identify unchecked tasks, their parent plan, `depends_on` chains, and `files:` ownership.

2. **Select** tasks per the argument. Prerequisites: parent plan must be `approved` or `active`; `depends_on` tasks must be `[x]`. If blocked, report and stop.

3. **Test-first station.** For each selected task whose `files:` include executable source:
   - Spawn the `tester` in pre-build mode, handing it exactly the task body, the plan's acceptance criteria, and the task's automated-verification bullets. No diff exists yet and none is given.
   - Commit the test files it wrote on the working branch: `git commit -m "test(TASK-NNN): failing tests before implementation"`. In a workspace of nested repositories, commit in the repository that holds the test files.
   - Run `compass test-checkpoint record TASK-NNN <files> --commit <sha> --red-evidence <path>`, pointing `--red-evidence` at the tester's recorded red-run output. The checkpoint binds to the repository holding the files, so `<sha>` is that repository's commit; files from two repositories are two checkpoints.
   - Only then spawn the builder for that task. The checkpoint commit must exist on the working branch before the builder's worktree forks from it, or the fork will not contain it.

   A task whose `files:` carry no executable source runs `compass test-checkpoint record TASK-NNN --not-required` instead of skipping the command outright, so "the station correctly did not apply" and "the station never ran" stay distinguishable later.

   In a parallel phase, every selected task's pre-build pass and checkpoint completes before any builder in that phase spawns. The station is a wave of its own, not interleaved with the build wave it gates.

4. **Execute:**
   - **Choose the family first.** For each selected task run `compass dispatch --explain builder --task TASK-NNN --plan <plan file>` and read `start=` from the line it prints. A start other than `claude` sends the builder through `compass dispatch builder --task TASK-NNN --plan <plan file>`. That run creates its own worktree at `<repo>/.claude/worktrees/dispatch-<dispatch id>`, forked at the working branch's HEAD, so the checkpointed test files from step 3 are in it, and it writes the child's report to `.compass/tmp/dispatch/<dispatch id>/report.md`. A start on `claude` keeps the Agent-tool spawn below. Every checker keeps its Claude spawn: the pre-build tester, the post-build tester, the fix-loop tester and the validator spawn as they do today, and dispatch carries work agents only.
   - **Read the report before the merge.** Read the printed header, whose fields are `id`, `agent`, `task`, `family`, `model`, `attempts`, `scope` and `reason`, then read the report at the path it names. A run whose exit is nonzero, or whose header prints `scope=failed` or `scope=unknown`, goes to the human with its header and report, and its worktree is never merged.
   - **Merge a passing run.** A run whose header prints `scope=ok` is committed on a branch created from the dispatch worktree at its recorded head, then merged with `--no-ff` in `depends_on` order as step 6 merges a Claude builder's branch. Remove the dispatch worktree after its merge.
   - **Spawn a Claude builder through the Agent tool.** Parallel-safe tasks (non-overlapping `files:`): spawn one builder per task in parallel. Spawn each builder in its own worktree: the Agent tool's `isolation: "worktree"` parameter creates one, and so does `isolation: worktree` in the agent's frontmatter. With `worktree.baseRef: "head"` in the project settings the worktree forks from local HEAD; without it, it forks from the remote default branch and misses unpushed commits. The builder then runs in `.claude/worktrees/agent-<id>` on branch `worktree-agent-<id>`, and the spawn result names both. Record the (task, branch, worktree) tuple for each; for a dispatched run record the task, the dispatch id and the dispatch worktree instead. The builder's first action, before writing any code, is to fast-forward its worktree branch to the working branch and confirm the checkpointed test files from step 3 exist; it halts loudly and reports if they do not. Once a builder finishes, spawn the `tester` in post-build mode against its diff, handing it the builder's worktree path, which for a dispatched run is the dispatch worktree, so it reads and runs the suite there, never in the orchestrator's checkout.
   - Serial tasks: spawn one at a time in dependency order, wait for the builder and its post-build tester before the next.

5. **Fix loop.** If testers report bugs, ask: "Tester found N issues in TASK-NNN. Fix? (yes / skip / abort)". On yes, send the bug diagnosis (not the full task) to the same builder with SendMessage, so the fix lands in its existing worktree and branch; a fresh spawn would open a second worktree that knows nothing of the first. When the first attempt ran through dispatch, its headless child has exited and cannot be resumed: spawn a Claude builder in the dispatch worktree, handed the tester's diagnosis only, so the fix lands in that worktree and branch. The fix cycle is the one station that keeps a Claude builder whatever family the first attempt used. Then run `compass test-checkpoint verify TASK-NNN --tree <worktree path> --expect-checkpoint` against that builder's worktree - without `--tree` the check reads the orchestrator's own checkout, where nothing in the fix loop is changing, and stays silent through the entire cycle. A `modified` result is surfaced to the human before the cycle continues, naming the changed assertion, rather than folded silently into the next one. Spawn the tester in post-build mode again to confirm the fix, then run `compass test-checkpoint cycle TASK-NNN --evidence <the run file the tester verified against>` - once at fix-loop entry (cycle 0), then after every confirmation. It prints `cycle N: helpful|neutral|harmful` and `escalate: yes|no`; a harmful cycle ends the loop and goes to the human with the new and vanished tests the command lists. Green at fix-loop entry and at every cycle after means **no failures outside `compass test-checkpoint open-ids`** - the checkpointed tests of tasks not yet landed are expected reds, not new bugs. Max 3 cycles per task, then escalate.

6. **Merge branches back.** Once all builders + testers for a phase pass - pass meaning green as defined above, no failures outside `compass test-checkpoint open-ids` - merge each task branch into the orchestrator's branch in `depends_on` order:
   ```bash
   git merge --no-ff <task-branch> -m "Merge TASK-NNN: <description>"
   ```
   After each merge, spawn the `tester` agent on the merged state to catch cross-task integration issues, then run the mandatory post-merge `compass test-checkpoint verify TASK-NNN --against-run <that tester's run file>` against the merged branch for that task - the only check that sees what actually landed rather than what a worktree contained mid-build. With `--against-run` it lands the checkpoint and takes the task's tests out of `open-ids`. Name each accepted skip again with `--accept-skip` and `--reason`. Do not run tests yourself; the tester handles all test execution. If a merge conflicts, halt and present the list of remaining branches to the human - planner enforces file exclusivity so conflicts mean either a planner bug or a builder that wrote outside its `files:`.

7. **Phase pause.** When all tasks in a phase are done and the post-merge tester and post-merge verify both report passing, run 7a, then 7b, then 7d, then 7c in that order:

   **7a. Assemble phase reports from SubagentStop captures.** The SubagentStop hook has already captured each subagent's final message to `.compass/tmp/subagent-captures/<timestamp>_<agent_type>.md`. For this phase:

   1. List captures created since this phase started (orchestrator knows the phase start time from when it began Phase N).
   2. For each capture, match the agent_type and the spawn history to a task. Rename and move into `.compass/tmp/phase-reports/<phase-id>/`:
      - builder capture → `task-<NNN>-build.md`
      - tester capture → `task-<NNN>-test.md`
      - debug capture → `task-<NNN>-debug.md`
      - validator capture → `validator.md`
   3. Write `phase-summary.yaml` with structured signals: `phase_id`, `plan`, `tasks` list, `completed_at`, `fix_loop_cycles` per task (read from the last `cycle N` that `compass test-checkpoint cycle` printed for the task, 0 when it never ran), `validator_deviations`, `debug_invocations`, `stop_and_report_events`, `plan_revisions`. See `extract-lessons/phase-summary.md` for the exact schema.

   Only `phase-summary.yaml` is original content the orchestrator writes; the per-task reports are just renames of hook-captured files. Bookkeeping stays with the hooks, never with an agent, for subagent reports too.

   **7b. Invoke extract-lessons.** Run `compass capture-check --hook < /dev/null` so it detects the phase-summary.yaml just written and opens a `.compass/tmp/capture-opportunities/OPP-<UTC>/` directory for it - the same detection the Stop hook runs on every turn. The `< /dev/null` closes its input: run by hand, the command otherwise waits forever for the Stop event a hook would send. The hook spawns the detached capture worker, which runs the pass off-conversation and records its result in the capture ledger. Do not run the pass in this session and do not narrate it; at the pause, read the ledger's one `extracted:` line for the phase and include it in the report. If the ledger shows the worker failed, the quiet channel has already handed the pass to a subagent.

   **7d. Elaborate the next wave.** For a plan written in the rolling-wave format (a plan carrying a `## Later (intent only)` section), this step runs after 7a's phase reports and 7b's lessons, and before 7c's pause. In `all-phases` mode it still runs when 7c's pause is skipped - it is the wave-promotion step itself, not the human checkpoint - and it completes before the next phase's step 3, so no tester is ever handed a task with no verification bullets to write against. For a plan with no `## Later` section, 7d is a no-op.

   Read the wave's verified outcomes: the phase reports 7a just assembled, `compass coverage` and `compass lesson-coverage`'s live output, and the recorded answer of any `kind: prototype` task in the phase - a prototype's deliverable is an answer rather than shipped code, and that answer lives in its own phase report (SPEC-015 D-02), not in the plan until this step transcribes it.

   Promote the next coherent set of intent lines into full task blocks. Land them under a new `### Wave N (detailed)` heading placed under `## Phases`, above the `## Later` heading - a level-3 heading does not close a Later region, so it is placement relative to the `## Later` boundary, not heading level, that keeps a promoted block detailed. Delete each consumed intent line from the Later region rather than editing it where it sits, and move its task id from `backlog.md` to `active.md` so the build flow's task selection can see it.

   Append a `## Wave N elaborated` section recording, for every promoted line, either what changed and which verified outcome changed it, or literally "unchanged - intent held". A promoted line with no entry is a defect, not a shortcut. Quote superseded intent lines only inside a fence or backtick span - unfenced it still claims nothing, but it reads as a live, unclaimed task to a human, and to any tool that scans for the task-line grammar.

   Present the delta (what was learned, what the next wave is) to the human as part of 7c's pause; do not re-approve the plan.

   **Editing discipline**: anchor structural edits (heading insertions, section moves, deletions) on whole heading lines, never on substring matches - a backticked mention of a heading in prose is not the heading, and a substring replace can splice the wrong paragraph.

   **7c. Pause for human.** Present manual verification items from the plan, plus the extract-lessons summary and 7d's elaboration delta if it ran. When a review surface is configured, the pause goes through the review rule in the pipeline rules (`compass review <plan file> <plan page> <result document> <result page>... --title "<the wave's manual verification checks>" --why "<plan file>=<the manual checks>" --why "<result document>=<what the wave's tasks recorded there>"`), the plan and the documents the wave's tasks wrote results into going as one review, the page is made through the web-review skill, so the `teacher` writes it from the wave's phase reports, which reach it whole, an approved verdict means Proceed, and nothing is asked here. Otherwise ask through `AskUserQuestion`, exactly one question per call: "Proceed to the next phase?". The recommended option comes first, labelled "(Recommended)"; each option is one short line saying what choosing it does; "Other" stays open for free text:

   - **Proceed (Recommended):** the manual items are confirmed; the next phase starts.
   - **Needs changes:** you say what failed or what to adjust; I address it before the next phase.

   Never put several questions in one message or one call; when the manual verification items need individual answers, ask them one per call, in order. Wait for the answer before proceeding to next phase.

   Skip the pause (but NOT 7a, 7b or 7d) in `all-phases` mode; pause only after the last phase. Reports, extraction and elaboration still run between phases so lessons and wave promotion happen incrementally.

8. **Validate.** For every phase holding a code task (a task whose `files:` include executable source), first run the comment pass: read `.claude/skills/no-comments/SKILL.md` and follow it on the phase's merged diff, mapping its Cursor names with `.claude/skills/no-comments/references/claude-code-harness.md`; it runs before review, so a reviewer that did not write the comments strips them. Commit its accepted edits with `git commit -m "Strip comments from <phase>"`. Then spawn the validator with the plan file once the phase's merges and post-merge checks pass; a phase with no code task skips it. Its report carries Reachability, Change Dependence and Spec Conformance sections, and each FAIL item names its owning task or `unowned`.
   - **Owned FAIL.** A Reachability or Spec Conformance FAIL item owned by a task goes to a targeted fix builder on the merged branch, handed the FAIL text only. The validator then reruns those checks: `compass evidence rerun <record>` for each recorded check, then the validator step itself. A task gets at most 3 such cycles; a FAIL still standing after the third goes to the human as an escalation naming the task and the FAIL text.
   - **Unowned FAIL.** A requirement of the spec that no task owns is appended to the plan under a `## Proposed by validation` heading (created on first use, at the end of the plan) as one `- [ ] TASK-NNN: <gap> per <spec>/<id>` line, with no `decisions:` field. These lines are never written to `active.md`. The phase pause (7c) names them, and `/compass:plan iterate` presents them for approval.
   - **Clean run.** A validator run with no FAIL items leaves the plan byte-identical.
   - **Change Dependence.** Its findings go into the phase report only; they raise no fix cycle and add nothing to the plan.

9. **Vault.** Verify each completed task is closed: checked off in the plan, and no longer open in `active.md` - builders check it off there, and the sync sweep moves the checked line to `archive/done.md`. If a builder skipped the checkoff, do it now. The SDK auto-cleans worktrees once their branches are merged.

## Report

```markdown
## Build Report

| Task | Red Evidence | Builder | Tester | Status |
|------|--------------|---------|--------|--------|
| TASK-NNN: [desc] | recorded | complete | 5 tests pass | DONE |
| TASK-NNN: [desc] | not-required | complete | 3 tests, 1 fail → fixed (cycle 1) | DONE |
| TASK-NNN: [desc] | - | blocked | - | BLOCKED by TASK-NNN |

Next: manual verification items from the plan?
```

Ask the "Next" question through `AskUserQuestion`, exactly one question per call: "Review the manual verification items from the plan?". The recommended option comes first, labelled "(Recommended)"; each option is one short line saying what choosing it does; "Other" stays open for free text.
