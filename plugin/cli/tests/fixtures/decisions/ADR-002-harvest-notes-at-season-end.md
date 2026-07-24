---
title: Harvest notes captured at season end with a single deduplicating writer
type: decision
status: approved
confidence: high
area: records
tags: [harvest, notes, season-end, dedup, filters]
created: 2026-03-02
updated: 2026-03-02
git_branch: "main"
git_commit: "pending"
author: "dana + claude"
depends_on: ["[[ADR-001-plant-catalog-as-bundled-data-pack]]", "[[SPEC-002-harvest-notes-and-season-summary]]", "[[RESEARCH-harvest-notes-architecture]]"]
---

## Status

Approved. Implemented via [[PLAN-001-harvest-notes-implementation]].

## Context

The first harvest-notes feature prompted the gardener after every watering: "did anything surprise you today?" After one full season of beta use, the median garden held 0 harvest notes and an empty summary page. The season summary also drifted stale: plantings got recorded, but the summary lost track of them.

Root causes (per [[RESEARCH-harvest-notes-architecture]]):

- Daily prompts ask the gardener to label a surprise in the moment. People either skip the prompt or type filler.
- The note prompt was the last optional screen after logging a task. Last optional screens get dismissed first.
- Saving a note touched three files (note + summary + index); partial saves were common.
- No dedup, so even when notes were written, the same observation repeated every week.
- Summary updates relied on each screen remembering to refresh it. Screens skipped the refresh.

A review of five comparable garden journals showed none of them prompt daily. Automatic capture beats reminders. Checking against existing notes before writing beats cleaning duplicates afterwards.

## Decision

**Harvest notes are captured at season end, through a single writer with a fixed shape, behind simple triggers and an exclusion list.**

Six concrete mechanisms:

1. **Season-end capture.** Extraction runs when a bed is cleared for the season, and from a nightly job as backstop. Never daily, never mid-season.
2. **Simple trigger gate.** The extractor runs only if at least one of these happened in the season: a planting failed, yield fell below half the catalog estimate, a pest was logged, a bed was replanted, a sowing date moved twice. Otherwise it writes nothing.
3. **Exclusion list.** Eight buckets that disqualify content even if a trigger fired (weather already in the forecast log, catalog facts, routine watering, store receipts, things already noted, personal taste, things obvious to any gardener, one-off visits).
4. **Single writer (`note-write`).** Every path (season-end extraction, manual capture, imports) calls one routine that loads existing notes as a dedup list, decides repeat, refinement or new, and writes note + summary + index together.
5. **Free-form 5-line body.** No template sections. The cap forces the gardener to keep what matters.
6. **Self-healing through caps and merging.** Caps on the summary page (200 lines), the index, and the notes folder (50 files) show a visible warning when exceeded. The merge tool runs only when a warning is present; it merges near-duplicates and archives notes from beds that no longer exist.

## Alternatives considered

- **Keep daily prompts, just reword them.** Rejected: none of the five comparable journals do this, and our own beta produced 0 notes.
- **Weekly capture.** Rejected: a week rarely holds a complete growing arc. The season end is the natural point to look back.
- **Manual-only capture.** Rejected as the *only* path: people forget. Manual capture stays as a companion path; season-end extraction is the primary path.
- **Similarity scoring with a language model.** Rejected: adds a model download for a problem the pre-write dedup list already solves.
- **Templated note sections.** Rejected: the cap does the work; templates add form-filling without better notes.

## Consequences

**Easier:**

- Notes get written when they are knowable (after the harvest, not during growth).
- The exclusion list lets the extractor write nothing, which removes filler.
- One writer means the summary and index can never drift from the notes on disk.
- The nightly job removes the refresh burden from every screen.
- Free-form bodies remove the "fill in five fields" friction.

**Harder:**

- The nightly job becomes load-bearing. If the operating system suspends background jobs, the system falls back to manual capture.
- Season end requires the bed editor to persist a clearing record to disk, a new step.
- The exclusion list is the single point of judgment; tuning it takes a few seasons.
- Background job settings differ per platform, which is a barrier on first install.

**Load-bearing risks:**

- If the nightly job never runs (e.g. a phone with strict battery saving), the backstop is lost. The primary path through bed clearing still works.
- The 5-line body cap may prove too tight for a complex season. The merge tool can then archive the cramped note and let the gardener rewrite it longer.
