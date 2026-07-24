---
title: Decisions Made in a Garden Plan Must Survive Into the Planting Schedule and the Season Check
type: spec
status: approved
confidence: high
area: planning
tags: [decision-coverage, traceability, accuracy, gates, schedule, season-check]
created: 2026-05-11
updated: 2026-05-12
approved: 2026-05-12
depends_on: ["[[SPEC-001-seedling-vision-and-architecture]]", "[[RESEARCH-allotment-planning-practice]]"]
---

# Decisions Made in a Garden Plan Must Survive Into the Planting Schedule and the Season Check

## Problem

A decision made early in the season can silently vanish before anything is planted. A garden plan settles a rotation question, a decision record picks a bed for the squash, a note rules out a variety, and nothing in Seedling checks that the decision is carried into the planting schedule, carried out, and confirmed at the season check. Each stage trusts the previous stage to remember what was decided, but memory across stages is exactly what fails: the schedule builder reads the plan and schedules most of it, one decision is dropped, the planting list never shows it, and the season check has no list of decisions to check against. The loss is invisible until potatoes go back into the bed the plan reserved for beans.

This is the most common planning failure in a multi-stage garden workflow, and it strikes directly at the app's first goal (correct advice) and its second (complete records): a decision that does not reach the schedule is a fact the garden silently forgot.

## Who is affected

- The gardener, who decides something in a plan and later finds the schedule ignored it, with no early signal that it was dropped.
- The schedule builder and the planting list, which have no authoritative, checkable list of the decisions their output must honor.
- The season check, which compares the schedule to what was planted but has no decision list to audit coverage against.

## Desired Outcome

Every decision recorded in a garden plan is traceable from where it was made, through the schedule that must honor it, to the season check that confirms it. When a decision is not accounted for by any schedule, the gap is surfaced before planting, not discovered at harvest. A decision may be deliberately deferred or left to the gardener's judgment, but that must be an explicit, recorded choice, never a silent omission.

## Needs (what a solution must satisfy)

- Decisions in Seedling records (garden plans, decision records, and the notes that precede a schedule) are identifiable as discrete, referenceable units, not buried in prose where nothing can point at them.
- A mechanical check can determine whether each decision is covered by the schedule, and report the uncovered ones.
- Deliberate non-coverage is expressible and recorded (a decision can be explicitly deferred, left to judgment, or marked informational) so the check distinguishes "dropped by accident" from "chose not to schedule this yet."
- The check runs on the garden hub, not the phone (it is mechanical bookkeeping, per [[ADR-005-sprout-command-owns-bookkeeping]]), and its blocking-vs-warning behavior is a deliberate setting, not a guess.
- The mechanism degrades safely: if it cannot read the decisions it must fail loud (report "could not read decisions"), never silently pass as though there were none to check.
- The season check can audit decision coverage as part of its final pass.

## Decisions (binding)

- **D-01:** Decision records are in scope as decision sources. The rulings inside a record's Decision section become discrete ID'd units, not only prose; citing the record is not coverage of its individual rulings.
- **D-02:** The fail-loud reading contract is required: "decisions present but unreadable" must be distinguishable from "no decisions present" and must never pass silently.
- **D-03:** The blocking coverage gate fires at the schedule boundary: a schedule is not published while a trackable decision is unclaimed.
- **D-04:** Coverage extends to schedule entries as citation and audit, not as gates: entries cite the decision IDs they carry out, and the season check audits each entry's cited IDs; there is no mid-season per-entry blocking.
- **D-05:** Because season stages are configurable ([[SPEC-009-configurable-growing-season]]), a season layout must declare which stage change carries the coverage gate; the gate is bound to a stage change, not hardcoded to one stage name.
- **D-06:** The source and target of coverage are roles a season layout declares, not fixed record types: a layout names which stage's records bear decisions and which stage's records must cover them. The shipped default is plans and decision records covered by schedules; a custom layout (e.g. one with no schedule stage, or with a soil-test stage producing its own decision records) binds the same mechanism to its own records.

## Hypothesis (falsifiable)

If decisions are recorded as discrete referenceable units and a mechanical coverage check runs between planning and planting (and again at the season check), then a decision dropped between stages is caught before it is planted, at negligible cost, without forcing the gardener to hand-check every schedule against every plan.

## Falsification criteria

The spec's premise is wrong if any hold after implementation:
- A decision recorded in a plan can be dropped from the schedule and reach a passing season check with no warning at any stage.
- The coverage check cannot distinguish a deliberately deferred decision from an accidentally dropped one, forcing either false alarms or missed drops.
- A malformed or unreadable decision list causes the check to report "nothing to check" (a silent pass) instead of failing loud.
- The check drains the phone battery rather than running on the hub.
- Honoring the check requires so much form-filling that gardeners stop recording decisions as discrete units.

## Success criteria

- Every decision in a plan, record, or note is a discrete, referenceable unit a tool can list.
- Running the coverage check reports, for a given schedule, which decisions are covered and which are not.
- A deliberately deferred or informational decision is recorded as such and does not register as an accidental gap.
- The check runs on the hub and its blocking behavior is configured, not improvised per run.
- An unreadable decision set fails loud, never a silent pass.
- The season check includes decision coverage in its final audit.

## Constraints

- Mechanical work lives in the `sprout` command on the hub ([[ADR-005-sprout-command-owns-bookkeeping]]).
- Reuses existing garden record conventions (headers, markdown, links) rather than inventing a parallel decision database.
- Cross-platform, LF line endings, `python`/`python3`, per existing hub constraints.
- Must not turn plan writing into heavy form-filling; recording a decision as a discrete unit should be nearly as light as writing the sentence.

## Non-Goals

- Choosing the decision-ID grammar, the coverage-check algorithm, or where exactly the gate fires; those belong to the research and design stages.
- Tracking every sentence in a plan. Only genuine decisions (a resolved question, a chosen trade-off, a ruled-out variety) are in scope.
- A general farm-management system. This is decision survival across one garden's season, nothing broader.

## Open questions (for research, after approval)

- The decision-unit format: how a decision is marked as a discrete, referenceable unit inside a plan without heavy form-filling (an ID convention, a header list, a tagged block). Shared allotment plans that number rulings as `D-NN` with a trackable flag are direct prior art, see [[RESEARCH-allotment-planning-practice]] and the sample plans (`samples/plan-a.md`, `samples/plan-b.md`).
- How "deliberately not covered" is expressed (some plans use a `### Gardener's Discretion` heading plus `informational`/`deferred` tags).
- How existing records migrate: whether rulings in past plans get IDs retroactively or only from now on.
- How a configured season layout names the stage change that carries the blocking gate (per D-05).
- The fail-loud contract: how the check tells "no decisions present" apart from "decisions present but unreadable" so a format mismatch can never masquerade as a clean pass.
- How this composes with the existing plan and record templates, and whether harvest notes also carry decisions worth tracing.
- Whether decision coverage belongs in `sprout check`, a new `sprout decisions` subcommand, or both.
