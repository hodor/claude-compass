---
title: A Python `sprout` Command Owns All Sensor Bookkeeping; the Scheduler Calls It as a Command
type: decision
status: approved
confidence: high
area: sensors
tags: [cli, python, scheduler, automation, battery, server-rejected]
created: 2026-04-20
updated: 2026-04-20
git_branch: "main"
git_commit: "pending"
author: "dana + claude"
depends_on: ["[[SPEC-004-sensor-readings-off-the-phone]]", "[[RESEARCH-sprout-command-contract]]", "[[NOTE-no-stored-bookkeeping]]", "[[ADR-003-drop-label-counter-file]]", "[[ADR-004-nested-garden-zones-with-tags]]"]
---

## Status

Approved. Implements [[SPEC-004-sensor-readings-off-the-phone]].

## Context

SPEC-004 requires every soil-moisture and temperature reading to be collected and filed by a real program on the garden hub, off the phone's battery. The bookkeeping already exists, scattered across the phone app's watering screen, the bed summary, the zone tidy-up, and a background task that wakes the phone every ten minutes. We need to choose the form of the program, its language, its command surface, and how the scheduler reaches it.

## Decision

Build a single **`sprout` command-line program in Python**, shipped at `hub/bin/sprout`. Convert the phone's background task to a hub cron entry running `sprout sync`. Shrink the phone screens to thin views that read the files the command writes.

### Why a command, not a server

A local web server was considered and rejected. The dominant cost is the **scheduler firing every ten minutes**: a fixed, non-interactive, exit-code-shaped event. Cron can already run an arbitrary command directly; routing it through a server adds a process, a protocol, and a port to a path that needs none. A server earns its keep when many clients query live data with structured arguments; here the caller is a timer. For the rare interactive case (a gardener running `sprout check` over SSH), a command is strictly simpler than a running service.

### Why Python, not Go

The goal is to **ship and prove the SPEC-004 battery claim**, not to optimize. Python has no build step, is already installed on the hub image, reads close to the pseudo-code of the operations, and keeps iteration quick while the command surface settles. Startup latency (tens of ms) is irrelevant against a ten-minute schedule. If profiling later shows Python startup matters, a rewrite is a contained follow-up; the command contract stays the same.

### Command surface

| Command | Does |
|---|---|
| `sprout sync` | Read every sensor, append readings to each bed's log, regenerate `season.md` and `meta/tag-index.yaml`; flag stale zone summaries. The scheduler's single entry point. |
| `sprout next-num <type> [zone]` | Print the next local record number for a type (bed/planting/harvest/...), max+1 from the folder per ADR-003/ADR-004. |
| `sprout check` | Check record links, required header fields, and the hot-tier size cap. Non-zero exit + precise report on any defect. |
| `sprout tree` | Render the nested zone tree. |
| `sprout hot-size` | Print the current hot-tier size against the 200 KB cap. |
| `sprout move <bed>` | Move a bed into a zone folder and rewrite links that point at it. |
| `sprout clean-tmp` | Delete `tmp/reading-*.csv` older than 30 days. |
| `sprout opened <bed>` | Record a recent-bed marker for the startup budget (ADR-004). |
| `sprout admit <bed>` | Exit 0/1 for whether the bed may enter the hot tier. |

`sync` is composite: it is reading + index regeneration + staleness and cap checks in one call, because the scheduler needs exactly one invocation per tick.

### How the scheduler calls it

The hub crontab entry changes from waking the phone to running `sprout sync`. The contract is grounded in [[RESEARCH-sprout-command-contract]]; four facts drive the implementation:

- **Fail-safe means never exit 2.** The hub supervisor treats exit `2` as fatal and disables the cron entry. `sprout sync` must trap every exception and exit `0` (or `1`), never `2`. A bug in sync must never stop future readings (SPEC-004 safe-degrade constraint).
- **Input arrives as environment variables**, not arguments: `SPROUT_GARDEN`, `SPROUT_SENSORS`. So `sprout sync` has two modes: scheduled mode (read the environment) and manual mode (no environment, operate on the default garden).
- **Loop prevention moves into code.** Sync writes `season.md` and `meta/tag-index.yaml`; a file watcher on the hub re-triggers sync on any write. In scheduled mode, sync exits 0 immediately if the changed file is one of its own outputs (`season.md`, `meta/tag-index.yaml`, `meta/pest-watch.yaml`, `meta/recent.yaml`). This is a test-suite case.
- **Silent success.** On a normal tick, sync prints nothing and exits 0. Only a real defect writes a line to the hub log.

The current three-entry cron split exists because the hub's cron dialect cannot express a step list in one line. The research found that it does accept a comma list (`*/10,*/15`), so the split may collapse to a single entry. This collapse is gated on verifying the hub image's cron version; the three-entry form is the fallback.

### How the phone shrinks

The watering screen, the bed summary, and the file-moving half of the zone tidy-up collapse to: read the files `sprout` wrote and show them. The planning screens (layout, calendar, shopping list) are untouched.

## Alternatives considered

- **Local web server.** Rejected: adds a protocol and a process to a timer-driven, exit-code-shaped path that gains nothing from live queries. See "Why a command" above.
- **Go (or Rust) binary.** Rejected: a build step and slower iteration buy runtime speed that is irrelevant on a ten-minute schedule. Revisit only if Python startup is ever shown to matter.
- **Keep the phone background task, just run it less often.** Rejected: still drains battery and still misses readings when the phone is away. Running less often reduces the symptom, not the cause.
- **A shell script instead of Python.** Rejected: the operations (header parsing, size counting, link walking) are awkward and fragile in shell.

## Consequences

**Easier:**

- Phone battery use for readings drops to about zero; the app stops waking in the background.
- Sensor bookkeeping becomes deterministic and testable with golden-output fixtures.
- Phone screens shrink from hundreds of lines of logic to a few lines of "read and show."
- One place owns numbering, indexing, and checking, instead of the same logic restated across several screens.

**Harder:**

- A new build artifact (`hub/bin/sprout`) and its tests must ship with the hub image and survive upgrades.
- Re-implementing screen logic in a command risks behavior drift; golden tests against a sample garden are the guard.
- A program on the schedule must fail safe; a crashing `sprout sync` must never disable future readings.
- Python must be present on the hub. Acceptable: the hub image already ships it.

## Load-bearing risks

- The 80% battery-saving figure in SPEC-004 is the target that could prove the design wrong. It must be measured over a real week, not asserted.
- "Identical-or-better" season output depends on pinning golden fixtures before shrinking any screen. If the fixtures are captured from a wrong state, the tests enshrine the bug.
