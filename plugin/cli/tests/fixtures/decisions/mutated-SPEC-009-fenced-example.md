---
title: The Growing Season Is a Configurable Sequence of Stages, Not One Hardcoded Order
type: spec
status: draft
confidence: high
area: planning
tags: [season, stages, configurable, layout, customization, hub]
created: 2026-05-11
updated: 2026-05-11
depends_on: ["[[SPEC-001-seedling-vision-and-architecture]]"]
---

# The Growing Season Is a Configurable Sequence of Stages, Not One Hardcoded Order

## Problem

Seedling's season is fixed: Plan, Sow, Transplant, Grow, Harvest, Review, baked into the screens, the reminders, and the schedule builder's assumptions. But there is no single right sequence. One gardener runs Plan, Sow, Harden Off, Transplant, Harvest, Save Seed. Another wants a lightweight Sow, Harvest for a windowsill, or an extra Soil Test stage, or a Frost Check before Transplant. Today none of that is possible without changing the app itself. The season is a strong default presented as a law, and it forces every garden into one shape regardless of how that gardener actually grows.

This blocks adoption (gardeners reject a planner that will not bend to their practice) and it contradicts the app's data-over-code principle: which stages exist and in what order is configuration data, not something hardwired into many screens.

## Who is affected

- Gardeners whose real season differs from Seedling's default and who currently cannot express it.
- The gardener who cannot scale the season to the size of the work (full sequence for an allotment, short one for a balcony pot).
- The app itself, whose stage assumptions are scattered across screens instead of declared in one place.

## Desired Outcome

Seedling ships a sensible default season, and a garden can configure its own: reorder stages, drop stages it does not want, and add stages it does. The stage vocabulary is declared as configuration the hub reads, not hardcoded into each screen. A gardener picks or defines a season layout once, and the reminders, the screens, and the guidance follow it.

## Needs (what a solution must satisfy)

- A shipped default season that works with zero configuration.
- A garden-level way to reorder and subset the built-in stages.
- A way to define additional stages beyond the built-in vocabulary.
- The active season layout is declared as data the hub resolves, so no screen hardcodes "the next stage is X."
- Guidance and reminders adapt to the configured layout rather than assuming the default sequence.
- Degrades safely: a garden with no configuration gets the default; a malformed configuration fails loud, not silently into a wrong sequence.

## Decisions (binding)

- **D-01:** A season layout configures the contracts between stages, not only their order. Cross-stage rules that today hardcode record types (decision coverage from plans into schedules per [[SPEC-007-plan-decisions-survive-into-the-schedule]]; sowing traces to an approved plan; transplanting traces to a sowing record; the season check compares the schedule to what was planted) are roles a layout declares: which stage's records bear decisions, which stage's records must cover them, what traces to what, and which stage change carries each gate. The shipped default layout declares the current contracts, so an unconfigured garden behaves exactly as it does without a layout.

The convention, as it renders in a spec body:

```markdown
- **D-77:** a fenced example bullet, never a decision of this document
```

## Hypothesis (falsifiable)

If the season is a declared, hub-resolved layout with a shippable default and garden-level override, then a gardener can run their own stage sequence (e.g. Plan, Sow, Harden Off, Transplant, Harvest, Save Seed) without changing the app, and Seedling's guidance follows the configured layout rather than the default.

## Falsification criteria

The premise is wrong if any hold after implementation:
- Changing the stage sequence for a garden requires changing app screens rather than a garden configuration.
- A screen still hardcodes "after stage X comes stage Y" in a way that ignores the configured layout.
- A garden cannot add a stage the default vocabulary does not include.
- A malformed layout configuration silently runs the default (or a wrong sequence) instead of failing loud.
- The default stops working out of the box for gardens that never configure anything.

## Success criteria

- The default season runs with no configuration.
- A garden can reorder and subset the built-in stages via configuration, no app change.
- A garden can add a stage beyond the built-in set.
- The active layout is declared as data; the hub resolves "what is the next stage" from it.
- Seedling's guidance and reminders reflect the configured layout.
- A malformed layout configuration fails loud.

## Constraints

- Layout resolution is mechanical: the hub reads the configured layout, per [[SPEC-001-seedling-vision-and-architecture]]'s data-over-code principle and [[ADR-005-sprout-command-owns-bookkeeping]].
- Reuses existing config conventions rather than a new config system.
- Must compose with [[SPEC-006-multi-controller-support]] (layout config is controller-agnostic) and with the record types each stage produces.
- Cross-platform, LF, `python`/`python3`.

## Non-Goals

- Choosing the configuration format, the built-in stage vocabulary's final contents, or how a custom stage binds its reminders and records; those belong to the research and design stages.
- A visual season builder.
- Per-day ad-hoc stage invention. This is declared, garden-level layout configuration, not improvisation mid-season.
- Changing what any individual stage does internally.

## Open questions (for research, after approval)

- The layout-declaration format and where it lives (a `meta/` config file, a record header, a dedicated command).
- How a custom stage declares its reminders, the record type(s) it produces, and its entry and exit gates. Prior art: some allotment societies publish stage checklists that declare a gate per stage (see [[RESEARCH-allotment-planning-practice]]); study the shape, not the society's rules.
- How the gardener's involvement maps onto custom stages (which new stages ask for confirmation and which run on their own).
- How reordering interacts with record dependencies (transplanting traces to a sowing record; a layout that puts transplanting before sowing must be caught or allowed deliberately).
- The edge-declaration format for cross-stage contracts (per D-01): how a layout names its decision-bearing role, its covering role, its tracing edges, and its gate stage changes, and how much of that a minimal custom layout must fill in vs inherit from defaults.
- The default stage vocabulary and its exact names.
