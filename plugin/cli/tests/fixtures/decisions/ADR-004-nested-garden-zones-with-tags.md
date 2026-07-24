---
title: Nested Garden Zones with a Tag Overlay and a Three-Tier Load Model
type: decision
status: approved
confidence: high
area: records
tags: [hierarchy, tags, zones, loading, season-view, startup-budget]
created: 2026-04-14
updated: 2026-04-14
git_branch: "main"
git_commit: "pending"
author: "dana + claude"
depends_on: ["[[SPEC-003-nested-garden-zones]]", "[[RESEARCH-garden-zone-organization]]"]
---

## Status

Approved. Implementation tracked in `PLAN-003-nested-zones-implementation.md`.

## Context

The flat garden folder scales poorly: the bed list grows with every new bed, beds that belong to two areas (a herb strip that is also a pollinator border) have no good home, and large allotments become long lists that are slow to scroll and slow to load on older phones. [[SPEC-003-nested-garden-zones]] frames the need; [[RESEARCH-garden-zone-organization]] gathered 11 findings across file-manager layouts, library classification, and mobile startup profiling.

## Decision

Adopt a four-part structure for the garden folder:

### Part 1: Three-tier loading

- **Hot tier (loaded at startup):** root `season.md` pointers + one-line summaries + open task IDs + the pest-watch list. Hard cap 200 KB. Read before any screen draws.
- **Warm tier (loaded on navigation):** zone-level `index.md` files. Each summarizes its child beds: what the zone is for, one line per child.
- **Cold tier (loaded only on demand):** full bed records, photos, and past seasons. The app reaches these by following a pointer from hot or warm.

Movement between tiers is driven by the screen the gardener opens. Eviction from hot occurs when the cap is reached.

### Part 2: Nested zone folders

A zone earns its own folder when it has 3 or more beds OR its record would exceed roughly 2,000 lines. The folder's `index.md` is the zone record at that level. Numbering is local per folder (resets at each level). Path is identity. Children inside follow the same rule recursively.

```
garden/beds/
├── BED-001-front-step-pots.md
├── BED-002-back-allotment/
│   ├── index.md
│   ├── BED-001-asparagus-crown.md
│   └── BED-002-three-sisters/
│       ├── index.md
│       └── BED-001-climbing-beans.md
```

### Part 3: Tag overlay

Every bed carries `tags: [tag1, tag2, ...]` in its header. The tags are free-form, not a fixed vocabulary. A bed belongs to whatever tags describe it: a climbing-bean bed is `tags: [legumes, back-allotment, vertical, summer]` even though its folder is `back-allotment/`.

A generated `garden/meta/tag-index.yaml` maps each tag to the beds that carry it. This is how a bed is found from more than one angle. The app reaches multi-area beds by reading the tag index, not by walking folders.

### Part 4: Startup budget

Before adding any new content to the hot tier, the app checks the working set: how many beds has the gardener opened in the last N days, and would adding the candidate push the hot tier over its 200 KB cap? If yes, refuse. The bed stays reachable through the tag index or folder navigation instead.

The working set is tracked in `garden/meta/recent.yaml`: a rolling window of (bed_path, days_ago) entries.

## Decision details on the four open questions

1. **Generated vs hand-written zone summaries.** Generated when a bed is saved, with a confirm step in the zone editor. Cheap and consistent; the gardener confirms before it is written.
2. **Tag vocabulary.** Free-form `tags:` per bed. A yearly tidy-up proposes merging synonyms ("herbs" and "herb") and retiring unused tags; the gardener confirms.
3. **Pest-watch list in the hot tier.** Stays as a single file (`garden/meta/pest-watch.yaml`) in the hot tier. Bed tags describe beds, not pests. Pests carry their own tags; the two tag sets are independent but can share words.
4. **Startup budget signal.** Beds opened in the last 10 days (configurable) plus a 200 KB hard ceiling on the hot tier. Both must hold.

## Alternatives considered

- **Stay flat.** Rejected: slow scrolling, slow startup, and multi-area beds are not theoretical, and they get worse as gardens grow.
- **Strict tree, no tags.** Rejected: library classification showed long ago that a strict tree cannot place an item that belongs to two areas.
- **Tags only, no tree.** Rejected: allotments vary by orders of magnitude. Without folders, a large allotment becomes one huge record that loads slowly on every open.
- **Global numbering across the tree.** Rejected: breaks moving a zone. With local numbering, a zone can be moved or exported without renumbering.
- **Predictive preloading of likely beds.** Rejected: unproven, and it spends battery on guesses.

## Consequences

**Easier:**

- The hot tier stays bounded regardless of garden size.
- Multi-area beds are reachable from every area they belong to, without moving files.
- Large allotments split into folders without the parent becoming useless.
- Moves are non-destructive: existing tags and references survive when new beds arrive.

**Harder:**

- New files to maintain: tag index, recent-beds tracker, generated zone summaries.
- Free-form tag sprawl is a real risk. The yearly tidy-up is the mitigation, but it depends on the gardener running it.
- Zone summary drift: a zone `index.md` can fall out of sync with its beds. The sync job flags staleness, the tidy-up refreshes.
- Measurement must show the claimed 30% faster startup is real. If profiling shows the nesting adds overhead without benefit, the design is wrong.

## Load-bearing risks

- The fanout guideline (8 to 20 beds per zone) is a guess, not a measured value. It needs tuning on real gardens.
- The 2,000-line threshold for "a zone earns a folder" is a design heuristic. It needs tuning.
- The 200 KB hot-tier cap is conservative but arbitrary. It should be re-evaluated once a real garden holds 100 or more beds.
