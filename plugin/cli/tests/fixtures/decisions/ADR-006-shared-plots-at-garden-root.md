---
title: Shared Plots at the Garden Root, Classified by Reserved Names Plus a Marker
type: decision
status: approved
confidence: high
area: records
tags: [hierarchy, shared-plots, classification, links, migration, notes, sync, check]
created: 2026-05-18
updated: 2026-05-18
author: "dana + claude"
depends_on: ["[[SPEC-010-shared-community-plots]]", "[[RESEARCH-shared-plots-impl]]", "[[ADR-004-nested-garden-zones-with-tags]]", "[[NOTE-folder-discovery-needs-content-signal]]"]
---

## Status

Approved. Implements [[SPEC-010-shared-community-plots]].

## Context

SPEC-010 decided the shape: a community plot shared by several gardeners is a folder at the garden root named for the plot itself, holding its own record subfolders with local numbering. [[RESEARCH-shared-plots-impl]] ran the `sprout` command against a sample garden with shared plots and found: folder discovery misclassifies or hides plot folders; sync and check disagree on link identity (sync writes folder-relative links, check resolves names and garden-relative paths); name collisions across plots are undetectable (name set, not map); path-qualified links already resolve end to end; moving the allotment-society beds breaks zero inbound links; harvest notes inside plots would vanish from the season summary.

## Decision

- **D-01:** Root folders are classified by a reserved-name list PLUS an explicit plot marker. The reserved record dirs are `beds`, `plantings`, `harvests`, `notes`, `photos`, `meta`, `archive`, `trays`, `tmp` (reconciling SPEC-010's list, which omitted `trays` and `tmp`, with the command's actual sets). A plot folder declares itself with `type: plot` in the header of its `index.md`. The content-signal rule for custom record dirs is preserved per [[NOTE-folder-discovery-needs-content-signal]]; an unmarked, unreserved root folder is ignored and reported by `check`, never guessed at.
- **D-02:** Sync emits path-qualified links (`[[<plot>/beds/BED-001-name]]`) for plot records, and sync's link identity is unified with check's resolution (garden-relative), removing the contradiction between `sync` link output and `check` resolution.
- **D-03:** `check` gains an `ambiguous_link` warning: the resolvable-name set becomes a name-to-paths map, and a name that resolves to more than one path is flagged instead of silently collapsing to one.
- **D-04:** Plots can hold `notes/`. The summary build in `sync` gathers harvest notes from plot note dirs into `meta/season-notes.yaml`, so nested notes stay in the season summary, because the plot hierarchy is about organization, not about hiding records.
- **D-05:** The plot-promotion trigger is detection plus a confirm step: the command reports when 3 or more gardeners log plantings in one bed group (shared use), and the plot owner confirms whether to promote. Same detection and confirmation split as moving a bed into a zone.
- **D-06:** Migration is a command operation (`sprout` reuses the existing move helper from `move`), non-destructive, offered never forced. The first migration is the allotment-society set (BED-004, BED-005, BED-009, the two shared watering notes). Root `season.md` entries are rewritten as part of the operation, because sync only appends and cannot heal them.
- **D-07:** Plot numbering is local: `next-num` computes max+1 within the plot's own record dir, per [[ADR-003-drop-label-counter-file]].

## Alternatives considered

- **Pure name-list classification (no marker).** Rejected: any stray root folder with records becomes a plot; this is the exact overfit failure of [[NOTE-folder-discovery-needs-content-signal]].
- **Content-signal-only classification.** Rejected: a plot before its first record is invisible, and the research showed exactly this hidden-folder failure on the sample garden.
- **Keeping name-only links with a shortest-path tiebreak.** Rejected: silently picks the wrong file on cross-plot collisions; path-qualified links are already supported and unambiguous.
- **Notes stay root-global.** Rejected in favor of keeping a plot's notes with the plot; the cost is summary gathering in sync, which is bounded.

## Consequences

**Easier:** a plot is one folder a gardener opens and sees whole; deletes and renames inside plots heal on regeneration; the scheduler needs zero changes (it already walks every depth).

**Harder:** folder scanning, sync link output, check resolution, `tree`, header repair, and the summary build all need plot awareness; the sync and check link-identity change must land together with the new output or flat gardens regress; ambiguity warnings may surface old collisions nobody noticed.

## Load-bearing risks

- The sync and check link change touches every generated summary line; golden fixtures from a sample garden must be captured before the change, or the tests enshrine drift.
- Local numbering makes bare names genuinely ambiguous across plots; the app must write path-qualified links for plot records or it will produce ambiguous references.
