---
title: "The Seed Catalogue Covers Every Growing Region, From Checked Suppliers, Until Each Bed Has a Sowing Date"
type: spec
status: approved
approved: 2026-02-09
confidence: high
area: catalogue
tags: [catalogue, regions, suppliers, sowing, climate, frost-dates]
created: 2026-02-09
updated: 2026-02-09
depends_on: ["[[SPEC-001-sprout-vision-and-architecture]]"]
summary: "the seed catalogue covers every growing region, never only the regions the first users live in; suppliers are checked and grower trials beat packet text; the catalogue grows until every bed in a plan has a sowing date"
---

# The Seed Catalogue Covers Every Growing Region, From Checked Suppliers, Until Each Bed Has a Sowing Date

## Problem

The seed catalogue covers only the regions that the first gardeners lived in. A gardener in a colder or drier region opens a plan and finds beds with no sowing date, or a date copied from a region with a different frost calendar.

Nothing in the catalogue says how a variety's sowing window derives from a region. The import scripts know two shapes, supplier sheets and trial records, and each import guesses the windows. The cheapest derivation copies the window printed on the packet, which ignores the region entirely.

## Decisions (made by the product owner)

- **D-01:** The catalogue covers every growing region, always. Several importers. The region field on a supplier sheet is only a hint; it never limits which regions get a sowing window.
- **D-02:** Missing windows are fine to show, and there is no need to hide the variety. They must not become the default view. If a gardener asks about a variety, that variety comes first; otherwise the plan's beds come first.
- **D-03:** Every variety comes from a checked supplier: a seed bank, a university trial or a grower with published trial records. Never a pile of shop listings only. A specialist grower's notes are fine for understanding a variety.
- **D-04:** Trial records beat packet text. Where a trial exists for a region, its dates win over the dates printed on the packet.
- **D-05:** The catalogue grows until every bed in a plan has a sowing date; a gap found while planning opens a new import, as [[SPEC-012-imports-report-their-gaps]] describes.
- **D-06:** Each import follows a method chosen for its source, and the import record names the method used.
- **D-07:** Some gardeners connect a weather station. The catalogue uses its frost dates when one is connected.
- **D-08 [deferred]:** Community-submitted varieties are parked until moderation exists: profiled in [[research/catalogue/RESEARCH-community-varieties]], not in the shipped catalogue.
- **D-09:** A variety with no checked source is never dropped; it is marked unchecked and shown last.

## Desired Outcome

Every plan, in every region, shows a sowing date for every bed. Each date comes from a source whose reliability was checked, and a gardener can see which source and which region it came from.

## Needs

- A way to derive a sowing window from a region and a variety, so that a plan never borrows another region's dates.
- A list of import methods, one per source shape; each import states the one it used.
- Supplier checks: every variety carries the name of its source and whether that source was checked.
- One importer per checked supplier, so reliability lives in where the data comes from.
- A supplier ledger: imports that brought wrong dates, and trial results that overturn a packet, visible to the next import.
- A starting list of checked suppliers, shipped with the catalogue.
- Trial records over packet text wherever a trial exists.
- Weather stations a gardener connects are found and their frost dates used.
- An import can conclude that a region still has gaps, and that conclusion opens the next import.
- A gardener's own question about a variety weighs more than the catalogue's default order.

## Success criteria

- A gardener opening a plan finds no bed without a sowing date.
- Every sowing window is traceable to a region and a source, not only to a packet.
- Every variety names a checked source, or is marked unchecked.
