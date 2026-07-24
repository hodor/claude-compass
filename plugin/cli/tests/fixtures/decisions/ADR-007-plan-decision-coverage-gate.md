---
title: Plan Decision Coverage via D-NN Bullets, a Three-Outcome Reader, and an Exit-Code Gate the Schedule Builder Honors
type: decision
status: approved
confidence: high
area: planning
tags: [decision-coverage, reader, fail-loud, gates, schedule, season-check, cli]
created: 2026-05-18
updated: 2026-05-18
author: "dana + claude"
depends_on: ["[[SPEC-007-plan-decisions-survive-into-the-schedule]]", "[[RESEARCH-plan-coverage-impl]]", "[[ADR-005-sprout-command-owns-bookkeeping]]"]
---

## Status

Approved. Implements [[SPEC-007-plan-decisions-survive-into-the-schedule]] (binding spec decisions D-01..D-06).

## Context

[[RESEARCH-plan-coverage-impl]] found a writing habit already common in garden plans (`- **D-NN:**` bullets under `## Decisions` headings in shared allotment plans), tested a three-outcome reader against a sample of 40 plans, found bare `D-NN` collides across plans, and surfaced one contradiction: SPEC-007 D-03 wants a blocking gate, but the `sprout` command never exits 2 (ADR-005 invariant). It also found live proof of the spec's premise: a sample plan cites a crop rotation record that does not exist.

## Decision

- **D-01:** The decision unit is `- **D-NN:** text` under a `## Decisions` / `## Decision` heading (regex `^#{2,3}\s*Decisions?\b`, case-insensitive), covering both garden-plan Decisions sections and record Decision sections. IDs are plain `D-NN`, local to the document.
- **D-02:** Opt-outs: a `[informational]` or `[deferred]` bracket tag on the bullet, or placement under a discretion subheading, marks a decision non-trackable. It is read and recorded, never gate-checked.
- **D-03:** The reader has three outcomes: `parsed` / `none-present` / `could-not-parse`, with miss poisoning (one malformed `- **D-` bullet forces `could-not-parse` even if others were read) and decision-shape checks (a `D-` token or ID-shaped bold bullet with zero extractions means `could-not-parse`, never a silent pass). Fence stripping is a new `strip_fenced_code()` returning `(text, unterminated_fence)`, so content after an unterminated fence is never silently swallowed.
- **D-04:** Citations are source-qualified: `<doc-stem>/D-NN` (e.g. `SPEC-007-plan-decisions-survive-into-the-schedule/D-03`), resolved through the same name resolution as `sprout check`. Bare `D-NN` citations are invalid; local IDs collide across documents by design.
- **D-05:** Schedule entries carry an optional `decisions: [...]` field, mirroring the existing `beds:` field. The default source set for a schedule's coverage check derives from the schedule's `depends_on` filtered to plan and decision records, with zero new fields to fill in.
- **D-06:** Command surface: `sprout decisions <doc>` lists a document's decisions and exits 1 on `could-not-parse`; `sprout coverage <schedule> [--against <doc>...]` prints a coverage table and exits 1 on any uncovered trackable decision or unreadable source.
- **D-07:** The blocking gate is the schedule builder honoring `sprout coverage` exit 1 before a schedule is published. The gate never lives in the cron entry; the never-disable-readings invariant of [[ADR-005-sprout-command-owns-bookkeeping]] is untouched. The season check re-runs coverage report-only and audits each schedule entry's cited IDs against what was planted.
- **D-08:** Migration is new-only. Existing records read as `none-present` (verified: zero D- tokens) and are not retrofitted; their seasons are already over, so a retrofit would produce only gate noise.
- **D-09:** The reader scans only declared sources (plans and decision records). The `## Decisions` sections of harvest notes are out of scope until a deliberate decision brings them in; the heading regex would match them, so scoping is explicit.

## Alternatives considered

- **Globally unique decision IDs (D-AREA-NN or garden-wide numbering).** Rejected: contradicts the local numbering of [[ADR-003-drop-label-counter-file]]; source qualification gives uniqueness without a registry.
- **Gate in the cron entry.** Rejected: the command never exits 2, and a coverage failure must never stop sensor readings; the gate belongs at the schedule builder's publish step.
- **Header decision lists instead of body bullets.** Rejected: decisions sit next to their reasons; duplicating them into the header invites drift, and the existing habit is already body bullets.
- **Retrofitting the 5 existing records.** Rejected: no live schedule could cover them; pure noise.

## Consequences

**Easier:** dropped decisions surface before planting with file-precise output; the season check gets a per-entry audit list; the convention costs one bold prefix on bullets already being written.

**Harder:** the schedule builder and the plan template must learn the `decisions:` field and the coverage step; the plan editor must document the D-NN convention; a config seam must exist for [[SPEC-009-configurable-growing-season]] to later rebind sources, targets, and the gating stage (spec D-05/D-06) without rework.

## Load-bearing risks

- If the reader's could-not-parse checks are too eager, gardeners will see false format failures and stop using the convention; the checks ship with a test corpus of sample plans.
- The schedule builder honoring an exit code is a convention until SPEC-009's stage gate exists; this is the one soft link in the chain and is flagged for hardening.
