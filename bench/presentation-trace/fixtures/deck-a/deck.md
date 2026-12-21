---
marp: true
paginate: true
title: Station Care
---

<!-- src: plan.md:12,37-41,45-46 -->
# Repairs reach the right crew

**Problem today:** faults are found by sensors and by riders, then lost in a shared inbox. A dispatcher copies them into a spreadsheet by hand each morning.

**Plan:** one report file per fault, filled from both sources, sent to the nearest crew.

---

<!-- src: plan.md:14-32 (the plan's own flowchart, 4 stages, 10 tasks) -->
# The model: 4 stages, 10 tasks

| Stage | What it adds | Tasks |
|---|---|---|
| 1 | queue, intake, first batch | 101 to 104 |
| 2 | crews and routes | 105, 107, 108 |
| 3 | crews close a report | 106 |
| 4 | measure and roll out | 109, 110 |

---

<!-- src: plan.md:55,80-82,84-85,88-90 -->
# What stage 1 delivers

- One report file per fault: id `FLT-NNN`, station, kind, status, photo link
- A sensor alert creates a report only when a station raises it twice in a row
- A rider email creates a report only when it names a station code
- The first batch comes from the last 60 days of the inbox

---

<!-- src: plan.md:60-65 -->
# What We're Not Doing

- No new sensor hardware
- No automatic ordering of spare parts
- No ranking of faults by cost: the queue keeps arrival order
- No change to the rider app, the billing system or the district map

---

<!-- src: plan.md:124-131 -->
# Risks

| Risk | Answer |
|---|---|
| Sensors raise false alerts | an alert needs two in a row before it creates a report |
| Riders email without a station code | listed for the dispatcher, never guessed |
| A crew has no phone signal | the close is saved on the phone and sent when signal returns |
| Roster goes stale | the roster file shows its last-checked date; older than 30 days is flagged |

---

<!-- src: plan.md:41,69-71,88-90 ; guess marked -->
# You decide

> **Approve the first batch?** Stage 1 ends at one gate: the operations lead approves the first batch of reports.

**Agent guess (unverified):** the last 60 days of the inbox hold enough faults to fill a useful first batch (`plan.md:88`). Result 2026-03-09: 9 of 40 candidate reports kept.

**Since last review:** none (first send).
