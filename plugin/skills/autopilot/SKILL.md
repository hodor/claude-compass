---
name: autopilot
description: Run the full Compass pipeline (research → plan → build → test → validate) for S/M tasks. Orchestrates the actual agents with human checkpoints.
version: 1.0.0
allowed-tools: [Read, Grep, Glob, Write, Edit, Bash, Agent, AskUserQuestion]
when_to_use: "Use for small-to-medium tasks that should run the full pipeline autonomously with checkpoints. Triggers: 'autopilot', 'run the full pipeline', 'do this task with compass'."
argument-hint: "<task description or TASK-NNN>"
---

# Autopilot - Full Pipeline Orchestrator

Runs the full Compass pipeline by spawning the dedicated agents in sequence. You orchestrate; you don't reimplement their work.

S/M complexity only - hard exit on L or larger. Spawn the agents. Pause at checkpoints for real human confirmation.

## When to use

Appropriate when the task has clear acceptance criteria, complexity is S or M (single file to ~5 files), risk is low (not auth, payments, data migration), and it is self-contained.

Not appropriate for L+ tasks, ambiguous requirements (run `/compass:spec` first), or sensitive systems.

## Protocol

### 1. Orient

Read `.compass/index.md`, `.compass/active.md`, `.compass/lessons/index.md`. Read the parent plan and source spec. If complexity is L+, exit:

> "This task is too large for autopilot (complexity: [L/XL]). Use the full pipeline with human approval at each stage."

### 2. Research

Run the research entry point, the `research` skill (`/compass:research`), on the task's source spec, following its "Deriving scope from a spec" protocol in full. It derives the axes from the whole spec, puts the human's own questions first, discloses the grading it intends to apply, and holds its gate before any researcher spawns. That gate is the run's one research stop: the axis list and the grading disclosure reach the human there, and his answer settles `grading: allowed` or `grading: refused` for every researcher brief. The entry point spawns one researcher per axis and the reviewer that consolidates them. A gap the review cannot close becomes another research pass through the same entry point, never a plan.

Keep the gate's grading answer; the plan checkpoint below shows it.

### 3. Plan

Spawn the `planner` agent with the spec and research. Wait for completion.

**Checkpoint (plan approval, the human-owned gate):**
```
Research: [one-line summary with confidence]
grading: [allowed | refused, as the research gate settled it]
Plan ready for: [task description]
[Summary of phases, tasks, complexity, verification]
```

The `grading:` line repeats the research gate's answer so the human approving the plan sees whether graded evidence shaped it; the checkpoint never asks about grading again.

When a review surface is configured, the plan file goes through the review rule in the pipeline rules (`compass review <plan file> <plan page> --title "Proceed with implementation?"`, the page made first through the `web-review` skill) and nothing is asked here. Otherwise ask "Proceed with implementation?" through `AskUserQuestion`, exactly one question per call. The recommended option comes first, labelled "(Recommended)"; each option is one short line saying what choosing it does; "Other" stays open for free text:

- **Approve (Recommended):** the plan is approved; build starts.
- **Redirect:** you say what to change; the plan is revised and shown again.
- **Abort:** the run stops here.

Never put several questions in one message or one call.

### 4. Build

Delegate to `/compass:build`. It sends each builder through `compass dispatch` when the routing policy starts that task on a family below Claude, and every checker runs on Claude: the pre-build tester, the post-build tester, the fix-loop tester and the validator keep their Claude spawns. A start on Claude keeps the Agent tool's `isolation: "worktree"` spawn, so the builder works in its own worktree. The build reads each dispatched run's printed header and report before any merge; a run whose exit is nonzero, or whose header prints `scope=failed` or `scope=unknown`, goes to the human and is never merged. Build runs the fix loop, then merges task branches back in `depends_on` order with the tester re-spawned after each merge to catch integration issues. Builders never run tests; the tester does. Halts and escalates if a merge conflicts (would only happen if `files:` ownership was wrong).

### 5. Validate

Spawn the `validator` agent with the plan file.

- **PASS** → proceed to vault update.
- **FAIL** → present report, then ask whether to respawn the builder or abort.
- **PARTIAL** → present what passed/failed, then ask how to proceed.

Ask each of these through `AskUserQuestion`, exactly one question per call. The recommended option comes first, labelled "(Recommended)"; each option is one short line saying what choosing it does; "Other" stays open for free text. For FAIL:

- **Respawn builder (Recommended):** a builder is respawned on the failures; validation runs again.
- **Abort:** the run stops here with the report as the record.

For PARTIAL, the options are the ways forward the report supports (for example, fix the failed items or accept the partial result), the recommended one first. Never put several questions in one message or one call.

### 6. Update the vault

Verify completed tasks are closed - checked off in the plan, and gone from `active.md` (the sync sweep moves checked lines to `archive/done.md`); ADRs exist for significant decisions, `index.md` includes any new documents (PostToolUse hook auto-syncs). Lessons are captured retrospectively by `extract-lessons` at phase boundary, not here.

### 7. Commit (if the human approved)

1. Stage specific files with `git add <file>` - never `-A` or `.`.
2. Never stage `.compass/tmp/`.
3. Commit message explains *why*.
4. `git log --oneline -3` to confirm.

### 8. Report

Field lengths: one line per change, one line per decision/lesson. Omit Decisions, Lessons, Estimation Calibration if empty.

```markdown
## Autopilot Report: [Task]

### Pipeline
| Phase | Agent | Status | Key Output |
|-------|-------|--------|------------|
| Research | research entry point | complete | [N axes, N findings, grading allowed/refused] |
| Plan | planner | complete | [N tasks / M phases] |
| Build | builder | complete | [N files changed] |
| Test | tester | complete | [N tests pass] |
| Validate | validator | [PASS/FAIL/PARTIAL] |

### Changes
- [[file.py]] - [one line]

### Test Results
`<command>` - [verbatim ≤125 char excerpt]

### Decisions
- [decision] → [[ADR-NNN-name]]

### Lessons
- [surprise] → [[LESSON-name]]

### Estimation Calibration
Estimated [S/M] | Actual [S/M/L] | [one line why if differed]
```

## Failure modes worth naming

- Doing the research yourself, or spawning the `researcher` agent directly, instead of running the research entry point: a direct spawn skips the axis derivation, the gate and the grading disclosure, and its findings come back ungraded.
- Writing a quick inline plan instead of spawning the planner.
- Writing code yourself instead of spawning the builder.
- Skipping the tester because "this is small." It always runs.
- Skipping the validator because "everything passed." It's the final gate.
- Rushing checkpoints - present findings and wait for real confirmation.
- Continuing to the plan past a research gap instead of running another pass through the research entry point.
- Proceeding on an L+ task instead of hard-exiting.
