---
title: Abstract Watering Tiers Resolved at Install Time by sprout apply-tiers
type: decision
status: approved
confidence: high
area: watering
tags: [watering-policy, tiers, apply-tiers, setup, update, water-use, cost]
created: 2026-05-18
updated: 2026-05-18
author: "dana + claude"
depends_on: ["[[SPEC-008-central-watering-table]]", "[[RESEARCH-watering-tiers-impl]]", "[[SPEC-006-multi-controller-support]]", "[[ADR-005-sprout-command-owns-bookkeeping]]"]
---

## Status

Approved. Implements [[SPEC-008-central-watering-table]].

## Context

[[RESEARCH-watering-tiers-impl]] inventoried the current state: 13 zone files in three inconsistent header states (5 hardcoded `4l`, 6 `inherit`, 2 with no volume field), a flat `frequency: daily` everywhere, drip mode used nowhere, and watering policy leaking into help text. It checked the mechanism against the valve controller manual: the zone header fields `volume:`/`frequency:` are read on every cycle with a documented precedence, and unknown values fall back to inherit. Setup and update copy zone templates verbatim with no transformation step.

An example catalog:

```yaml
heavy: 4l

## Decision

- **D-01:** The policy vocabulary is abstract tiers: `heavy`, `moderate`, `light`, `inherit`. A per-controller catalog maps tiers to concrete volumes; the drip controller catalog ships first, and a controller without volume control maps every tier to nothing, falling back to inherit (the [[SPEC-006-multi-controller-support]] constraint).
- **D-02:** Resolution happens at install time: setup and update run `sprout apply-tiers` after copying templates, which rewrites the `volume:` and `frequency:` header fields of the known Seedling zone files only (per [[NOTE-installer-removes-only-what-it-installed]]), LF line endings preserved. No per-cycle query: a lookup on every valve cycle costs battery and depends on the controller staying online.
- **D-03:** Default assignments: `heavy` = tomatoes, squash, celery, sweetcorn; `moderate` = beans, peas, lettuce, brassicas, roots, herbs; `light` = succulents, lavender, rosemary, and the dormant winter cycle of [[SPEC-005-dormant-season-schedule]].
- **D-04:** Precedence: built-in defaults (shipped in the command) < garden override (`garden/meta/watering.yaml`) < environment. Resolution bottoms out at `inherit` and never exits 2, matching the command's exit contract.
- **D-05:** Command surface: `sprout resolve-tier <zone>` prints the resolved volume and frequency (result on stdout, warnings on stderr); `sprout tiers` prints the full resolved table for inspection.
- **D-06:** Frequency is part of the same table row as volume; the flat `frequency: daily` default is replaced by per-tier defaults (light zones drop to weekly unless overridden).

## Alternatives considered

- **Per-cycle resolution (the controller queries the hub each cycle).** Rejected: costs a network round trip per cycle and fails when the hub is offline; install-time injection is deterministic and free at runtime.
- **Concrete volumes in the table.** Rejected: welds the policy to one emitter size and breaks on SPEC-006 controllers; tiers plus a per-controller catalog keep the table portable.
- **Leaving the two field-less zones as-is.** Rejected: the inconsistency is the problem being solved; apply-tiers normalizes all 13.

## Consequences

**Easier:** one file retunes a whole garden's water use; light zones actually run light (drip mode enters the roster for the first time); the health check stops flagging field-less zone files.

**Harder:** setup and update gain a transformation step that must be idempotent and tested; the tier catalog is one more thing SPEC-006's per-controller research must fill in per controller.

## Load-bearing risks

- The light-tier claim (herbs on weekly watering lose nothing) is unmeasured; if yields drop, the garden override is the escape hatch and the default gets revisited.
- Per-cycle volume overrides exist in the controller firmware but are untested here; nothing in this design depends on them, but future work should not assume them without a one-week trial.
