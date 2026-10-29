---
title: Watering Rules Set in a Plan Must Survive Into the Schedule and the Season Report
type: spec
status: approved
confidence: high
area: schedule
tags: [watering, traceability, schedule, rules, season-report, reminders]
created: 2026-01-12
updated: 2026-01-13
approved: 2026-01-13
depends_on: ["[[SPEC-001-sprout-vision-and-architecture]]", "[[RESEARCH-irrigation-schedulers-compared]]"]
summary: "watering rules set in a garden plan must survive into the schedule and the season report, not silently vanish between them"
---

# Watering Rules Set in a Plan Must Survive Into the Schedule and the Season Report

## Problem

A watering rule set early in a plan can silently vanish before the schedule runs. A gardener marks a bed as drought tolerant, a note says the tomatoes get water only at the root, a frost rule pauses the sprinklers - and nothing in Sprout checks that the schedule still honours any of it.

This is the most common reason a season goes wrong in the app's support tickets: a rule that never reaches the schedule is as good as never set, and the gardener only finds out when the plants show it.

## Who is affected

- The gardener, who sets a rule in a plan and later finds the schedule ignored it, with no early sign that it was dropped.
- The schedule builder, which has no checkable list of the rules its timetable must honour.
- The season report, which today shows what was watered but has no rule list to check it against.

## Desired Outcome

Every watering rule in a plan is traceable from where it was set, through the schedule that must honour it, to the season report that confirms it. When no schedule accounts for a rule, the gardener sees it before the first watering, not after the harvest.

## Needs (what a solution must satisfy)

- Rules in a plan (bed notes, plant notes, and the frost settings) are identifiable as separate, named units - not buried in a note where nothing can point at them.
- A check can tell whether each rule is honoured by the schedule, and list the ones that are not.
- Deliberately skipping a rule can be recorded (a rule can be paused, left to the gardener on the day, or marked as a reminder only) so the check tells "dropped by accident" from "skipped on purpose".
- The check runs on the device without a network call, and whether it blocks the schedule or only warns is a setting, not a guess.
- The check fails safely: if it cannot read the rules it says so ("could not read the rules"), never passes as though there were none.
- The season report can list rule coverage as part of its summary.

## Decisions (made by the product owner)

- **D-01:** Bed notes are rule sources. Each rule inside a bed's note becomes a separate named unit, not only text; a schedule that names the bed does not cover the bed's individual rules.
- **D-02:** The fail-loud reading contract is required: "rules present but unreadable" must be told apart from "no rules present" and must never pass silently.
- **D-03:** The blocking check runs when a schedule is saved: a schedule is not saved while a tracked rule is unhonoured.
- **D-04:** Coverage reaches each watering slot as a reference and an audit, not as a gate: each slot names the rules it follows, and the season report audits them; no slot is blocked on its own.
- **D-05:** Because seasons and zones are set by the gardener ([[SPEC-009-gardener-defined-seasons]]), a season must say which change of state carries the check; the check is bound to that change, not to one season name.
- **D-06:** The source and the target of coverage are roles a garden declares, not fixed page types: a garden names which pages hold rules and which pages must honour them. The default is plans and bed notes honoured by schedules; a garden with no plan page, or with its own design page, binds the same check to its own pages.

## Hypothesis (falsifiable)

If watering rules are recorded as separate named units and a check runs between the plan and the schedule (and again in the season report), then a rule dropped between them is caught before the first watering.

## Falsification criteria

The premise is wrong if any of these hold after it ships:
- A rule set in a plan can be dropped from the schedule and reach the season report with no warning at any point.
- The check cannot tell a deliberately paused rule from an accidentally dropped one, forcing either false alarms or missed drops.
- An unreadable rule list makes the check report "nothing to check" (a silent pass) instead of failing loud.
- The check needs a network call rather than running on the device.
- Honouring the check needs so much setup that gardeners stop writing rules as separate units.

## Success criteria

- Every rule in a plan is a separate, named unit a tool can list.
- Running the check reports, for a given schedule, which rules are honoured and which are not.
- A deliberately paused or reminder-only rule is recorded as such and does not show as an accidental gap.
- The check runs on the device and whether it blocks is a setting, not decided per run.
- An unreadable rule set fails loud, never a silent pass.
- The season report includes rule coverage in its summary.

## Constraints

- The check runs offline, on the device ([[ADR-005-checks-run-on-the-device]]).
- Reuses the existing plan format (bed notes, plant notes, frost settings) rather than a second rule database.
- Works on both phone platforms and in the printed sheet export.
- Must not turn writing a plan into a form; recording a rule as a unit should be nearly as light as writing the sentence.

## Non-Goals

- Choosing the rule format, the check's method, or exactly when it runs - that is for research and the plan.
- Tracking every sentence in a bed note. Only real rules (a watering amount, a timing, a pause) are in scope.
- A general garden automation system. This is rule survival from plan to schedule, nothing broader.

## Open questions (for research, after approval)

- The rule format: how a rule is marked as a separate unit inside a bed note without a heavy form (a prefix, a list, a tagged line).
- How "deliberately not honoured" is expressed (a "Gardener's choice" heading plus `paused` or `reminder` tags).
- How existing plans migrate: whether rules in last season's plans get names afterwards or only from now on.
- How a garden names the change of state that carries the blocking check (per D-05).
- The fail-loud contract: how the check tells "no rules present" from "rules present but unreadable" so a format mismatch never looks like a clean pass.
- How this fits the existing plan and bed note templates, and whether harvest notes also carry rules worth tracing.
- Whether rule coverage belongs in the schedule screen, a new rules screen, or both.
