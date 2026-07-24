---
title: Plant catalog as a bundled data pack, garden state in a local plain-text store
type: decision
status: approved
confidence: high
area: architecture
tags: [catalog, data-pack, storage, plain-text, foundational]
created: 2026-03-02
updated: 2026-03-02
git_branch: "main"
git_commit: "pending"
author: "dana + claude"
---

## Status

Approved. Foundational decision; supersedes nothing.

## Context

The Seedling garden planner needs reference data about plants (spacing, sowing windows, companion pairs) and persistent records of each user's garden between launches. Two questions had to be answered together:

1. **Where does the plant catalog live?** Hardcoding it in the app bloats every release and duplicates across the phone and desktop builds. Fetching it from a server on every launch fails offline, which is exactly where a garden is. An external wiki the app scrapes is brittle.
2. **Where does garden state live?** A hosted database requires accounts and servers no hobby gardener wants. A pile of loose files with no schema becomes unreadable. The state must be machine-readable AND readable by a person opening the folder.

These questions are coupled: the catalog has to know how beds and plantings are recorded, and the garden records have to reference catalog entries by a stable key.

## Decision

**The plant catalog ships as a versioned data pack (`data/catalog/plants.yaml`) bundled with each release.** The app and the planting assistant read the pack rather than carrying plant facts inline. Each platform build stays thin (a small loader that points at the pack). The catalog is reusable across builds without copy and paste.

**Garden state lives in a per-garden `garden/` directory of plain-text files with YAML headers.** Subdirectories by record type: `beds/`, `plantings/`, `harvests/`, `notes/`, `photos/`, `archive/`. The "season view" (`season.md` + `tasks.md` + this week's plantings) is always loaded; everything else is read on demand.

The two choices reinforce each other. The catalog loader knows the garden layout, and the garden layout is shaped by what the catalog describes.

## Alternatives considered

- **Catalog compiled into the app binary.** Rejected: every plant fix needs a full release; data duplicates per platform; no reuse.
- **Catalog as per-screen inline constants.** Rejected: the same spacing rules get repeated across the bed editor, the calendar, the shopping list, etc. Drift is inevitable.
- **Hosted database for garden state.** Rejected: server burden; needs accounts; not editable in a text editor.
- **Single garden.json file.** Rejected: everything loads on every launch, even archived seasons.
- **Third-party notes app as storage.** Rejected: the app cannot read it without API plumbing; not local; not versioned.

## Consequences

**Easier:**

- The catalog iterates centrally; one edit reaches every platform on the next release.
- Garden records can be backed up or synced with any file tool.
- A user can open `garden/` in a text editor and read every record.
- New screens inherit plant facts by reading the pack; no copy and paste.
- The season-view and archive split keeps startup fast.

**Harder:**

- The data pack becomes a release prerequisite. A build without the pack shows empty plant pickers.
- Catalog changes must remain backward-compatible with existing `garden/` folders, or a migration must ship.
- The folder structure is opinionated; gardens with very different shapes (e.g. a greenhouse with hydroponic racks) may need extensions.

**Load-bearing for later decisions:** [[ADR-002-harvest-notes-at-season-end]] sits on top of this. The harvest log assumes the garden folder structure and the bundled catalog keys.
