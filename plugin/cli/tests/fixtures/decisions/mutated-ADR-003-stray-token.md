---
title: Drop the label counter file; compute the next record number from the folder on demand
type: decision
status: approved
confidence: high
area: records
tags: [counters, config, on-demand, automation, storage]
created: 2026-03-09
updated: 2026-03-09
git_branch: "main"
git_commit: "pending"
author: "dana + claude"
supersedes: ""
depends_on: ["[[ADR-001-plant-catalog-as-bundled-data-pack]]"]
---

## Status

Approved. Supersedes the `counters:` block in [[SPEC-001-seedling-vision-and-architecture]] "Stored Records" section.

## Context

The original design kept BED/PLANTING/HARVEST/TRAY counters in `garden/meta/counters.yaml`. Every new record required the app to:

1. Read `counters.yaml`.
2. Parse YAML.
3. Take the current counter.
4. Write the new record with that number.
5. Edit `counters.yaml` to increment.

This is pure bookkeeping, but it costs a write per record and a file lock on shared folders. It also has a drift failure mode: if step 5 is skipped (crash, sync conflict, two devices at once), the next record reuses the same number and labels collide.

The information the counter holds is already on disk. The next bed number is `max(N for BED-N-*.md in beds/) + 1`. A directory listing computes it deterministically. There is no reason to store a number the folder already implies.

## Decision

**Drop `meta/counters.yaml` entirely.** Compute the next number on demand at record creation:

| Record | Rule |
|---|---|
| BED | `max(N from glob `garden/beds/BED-N-*.md`) + 1`, default 1 |
| PLANTING | `max(N from glob `garden/plantings/PLANTING-N-*.md`) + 1`, default 1 |
| HARVEST | `max(N from glob `garden/harvests/HARVEST-N-*.md`) + 1`, default 1 |
| TRAY | `max(N) + 1` across both `grep -oE 'TRAY-([0-9]+)' tasks.md shelf.md`, default 1 |
| NOTE | no number; uses descriptive name only |
| PHOTO | no number; uses descriptive slug |
| Backup | no number; uses `YYYY-MM-DD_HH-MM-SS_name` |

Documented as a single rule in `docs/storage.md` "Record Naming" section. Every screen that creates a numbered record calls the rule rather than re-implementing it. This supersedes ruling D-02 of the earlier draft.

## Alternatives considered

- **Keep the counter file, increment it in a background job.** Rejected: still has the drift failure mode if the job fails, and adds a job for a problem on-demand computation solves outright.
- **Ask a sync server for the next number.** Rejected: fails offline, and a network round trip for what a folder listing already answers.
- **Cache the next number in app memory.** Rejected: a second device never sees the cache; the rule is 1 line.

## Consequences

**Easier:**

- No drift possible. The folder is the source of truth.
- No increment step in any save path; that work disappears.
- Record creation drops one file write and one lock.
- New gardens need no counter file; the first record computes to 1 with no prior state.

**Harder:**

- Two devices creating records at the same moment could both compute the same next number. Mitigation: record creation is typically one person on one device; for the rare parallel case, the second writer detects the collision (file already exists) and retries with N+1.
- The settings screen's "repair counters" button becomes meaningless and is removed.
- The new-garden wizard no longer creates `meta/counters.yaml`.

**General principle (recorded as a note):** bookkeeping that the folder already implies (counters, indexes, summaries) is computed, never stored by hand. See [[NOTE-no-stored-bookkeeping]].
