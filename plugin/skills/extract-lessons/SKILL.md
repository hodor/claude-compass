---
name: extract-lessons
description: Extract lessons and project conventions from a capture opportunity, record each outcome, and close the opportunity.
version: 2.0.0
allowed-tools: [Read, Glob, Grep, Write, Edit, Bash]
when_to_use: "Read this file for the capture opportunity named by the Stop hook or build skill."
---

# Extract Lessons

Capture lessons and project conventions from the evidence in a capture opportunity.

- Read this file and follow its steps in place.
- Keep Skill-tool calls out of this pass to avoid hangs in subagents and headless workers.
- Run the pass in a spawned subagent.
- Return the report lines defined in `report-and-close.md`.
- Keep candidate details in the extraction log.

## Read the inputs

- Use the supplied capture opportunity directory.
- Use the newest open `.compass/tmp/capture-opportunities/*/opportunity.json` when no directory is supplied.
- Select an open opportunity by its `null` outcome.
- Read `opportunity-format.md` for the fields and evidence paths.
- Halt on a missing or malformed `opportunity.json`.
- Log that failure as `error: opportunity.json missing or malformed at <path>`.
- Read `phase-summary.md` for a phase opportunity's summary schema and error rules.

## Protocol

### 1. Check the mutex

- Exit silently when the opportunity's `outcome` is already set.
- Read `phase-marker.md` for the phase opportunity's `.processed` check.
- Apply that check before reading the evidence.

### 2. Read the opportunity

- Read `kind`, `triggers` and `evidence` from `opportunity.json`.
- Read `phase-summary.yaml` from the evidence directory for a phase opportunity.
- Use the opportunity's trigger list directly for signal and interval opportunities.

### 3. Check binary triggers

- Read `triggers.md` for the trigger checks and evidence table.
- Read `failure-modes.md` before running the checks.
- Set `triggered: true` when any phase trigger fires.
- Set `triggered: false` when no phase trigger fires.
- Set `triggered: true` for signal and interval opportunities opened by `compass capture-check`.
- Skip to step 7 with zero candidates when `triggered: false`.

### 4. Gather candidate findings

- Read `candidate-gathering.md` before gathering findings.
- Read each fired trigger's evidence.
- Split distinct findings into separate candidates.
- Draft each payload using that file's rules.
- Classify each candidate as lesson-shaped or convention-shaped.

### 4a. Check contradictions

- Read `contradiction-check.md` before checking lessons.
- Check each lesson candidate against active lessons.
- Check evidence that produced no candidate against active lessons too.
- Route lesson revisions and archives through `lesson-write` in step 6.
- Count those outcomes using the contradiction check's rules.
- Check convention candidates against the conventions store in step 6.

### 5. Filter candidates

- Read the Anti-list section of `lesson-write/SKILL.md`.
- Apply the anti-list to lesson-shaped candidates.
- Reject each lesson candidate that matches a bucket.
- Keep supported standing rules about project artifacts for the conventions step.
- Read `prior-passes.md` before checking prior judgments.
- Check lesson candidates against those prior judgments.
- Use `conventions.md` to compare convention candidates with prior sightings and entries.
- Record each anti-list outcome as `passed` or `matched bucket <name>`.
- Record a convention candidate's filter outcome as `routed to conventions`.

### 6. Write lessons and grow conventions

- Read `.claude/skills/lesson-write/SKILL.md` for each surviving lesson candidate.
- Follow its steps in place with the lesson payload.
- Record its return value.
- Read and follow `conventions.md` after the lesson candidates.
- Send each surviving convention candidate through that step only.
- Keep each candidate in one store.

### 7. Write the extraction log

- Read `extraction-log.md` for headers, triggers and candidate fields.
- Append the pass to `.compass/tmp/extraction-log-YYYY-MM-DD.md`.
- Record lesson and convention outcomes.
- Record lone convention sightings with their dates and evidence.
- Include the five convention counts.
- Write the no-candidates entry when no trigger fired.

### 8. Write the mutex marker

- Follow `phase-marker.md` for a phase opportunity's `.processed` marker.
- Close signal and interval opportunities through step 9.

### 9. Report to the caller

Read `report-and-close.md` for count definitions and the closing command.
Close the opportunity before returning this line:

```
extracted: opportunity=<opp-id> kind=<phase|signal|interval> triggered=<bool> candidates=<N> created=<C> recurrence=<U> refined=<F> revised=<V> archived=<A> rejected=<R> errors=<E> conventions=<added>/<seen>/<refined>/<retired>/<escalated>
```

Append each newly reported `escalated: CONV-NNN` line once.
Relay the report and new escalation lines to the human.

## Failure modes worth naming

- Use binary triggers instead of introspection prompts.
- Route every lesson write through `lesson-write`.
- Log every pass, including passes with no changes.
- Close every processed opportunity through `compass capture-close`.
- Follow `conventions.md` to preserve rule details and defer escalated changes to the human.
