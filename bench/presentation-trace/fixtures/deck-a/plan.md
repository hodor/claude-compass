---
title: "Station Care: Repairs Reach the Right Crew"
type: plan
status: approved
area: operations
tags: [stations, repairs, dispatch, sensors]
created: 2026-03-02
approved: 2026-03-02
summary: "A repair queue for shared-bike stations: one report file per fault, filled from sensor alerts and rider reports, sent to the nearest crew at one human gate"
---

# Station Care: Repairs Reach the Right Crew

```mermaid
flowchart TB
  subgraph S1["Stage 1: the queue, the intake, the first batch"]
    T1["TASK-101 fault report file<br/>and read view"] --> T2["TASK-102 sensor alerts<br/>fill reports"]
    T1 --> T3["TASK-103 rider reports<br/>fill reports"]
    T2 --> T4["TASK-104 first batch,<br/>one approval"]
    T3 --> T4
  end
  subgraph S2["Stage 2: the crews, the routes"]
    T5["TASK-105 crew roster file"] --> T6["TASK-107 nearest-crew match"]
    T5 --> T7["TASK-108 daily route sheet"]
  end
  subgraph S3["Stage 3: repairs close the loop"]
    T8["TASK-106 crew closes a report<br/>from the phone"]
  end
  subgraph S4["Stage 4: measure and roll out"]
    T9["TASK-109 time-to-repair report"] --> T10["TASK-110 roll out to all districts"]
  end
  S1 --> S2 --> S3 --> S4
```

## Summary

Faults at shared-bike stations are found by sensors and by riders, then lost in
a shared inbox. Station Care gives each fault one report file, keeps the queue
in order, and sends each fault to the nearest crew.
Reports are filled by hand today; the plan fills them from the two sources.
The first batch of reports is approved by the operations lead at one gate.

## Current State

The inbox holds every alert and every rider email in one stream. A dispatcher
reads it by hand each morning and copies faults into a spreadsheet.
No crew is matched by distance today. Crews choose faults by habit.
Twelve districts share the one inbox; only the harbour district has sensors.

## Desired End State

When the plan is done, a fault reaches the nearest crew with its station,
its kind and its photo, and the operations lead can see how long each repair took.

- One report file per fault: id `FLT-NNN`, station, kind, status, photo link.
- Sensor alerts and rider reports both create or update a report.
- A daily route sheet lists each crew's faults in driving order.
- A crew closes a report from the phone with one photo.

## What We're Not Doing

- No new sensor hardware.
- No automatic ordering of spare parts.
- No ranking of faults by cost: the queue keeps the order they arrived in.
- No change to the rider app, the billing system or the district map.

## Approach

Stage 1 builds the queue and fills it, and ends at one human gate: the
operations lead approves the first batch of reports. Stage 2 adds the crew
roster and the matching. Stage 3 lets a crew close a report. Stage 4 measures
time to repair before and after, then rolls out.

## Stage 1: the queue, the intake, the first batch

Each report is one file in `reports/`. A report has an id, a station code, a
fault kind from a fixed list of nine, a status of open, assigned or closed, and
a link to one photo.

The sensor intake reads alerts every 5 minutes and creates a report when a
station raises the same alert twice in a row. A single alert is kept as a note
on the station and creates no report.

The rider intake reads the shared inbox and creates a report for each email
that names a station code. An email with no station code is listed for the
dispatcher and creates nothing.

The first batch is built from the last 60 days of the inbox. A dry run gave
40 candidate reports, 31 after duplicates were merged. The operations lead
approves the batch before any crew sees it.

## Stage 2: the crews, the routes

The roster file holds one entry per crew: name, district, shift hours and
van size. A crew works one district at a time.

The match picks the nearest crew whose shift is on and whose van fits the
fault kind. When two crews are equally near, the one with fewer open
reports wins.

The route sheet is built at 06:00 and lists each crew's faults in driving order.
A fault raised after 06:00 is added to the sheet of the next crew free.

## Stage 3: repairs close the loop

A crew closes a report from the phone with one photo of the repaired station.
A report cannot be closed without a photo.
A closed report stays in the queue view for 7 days, then moves to the archive.

## Stage 4: measure and roll out

Time to repair is the time from report creation to closing. The report shows
the median and the 90th percentile per district, before and after Stage 2.
Roll-out adds one district a week, after the harbour district has run for
four weeks.

## Hooks and Limits

- The queue view loads at most 200 reports; older open reports are listed by count.
- A report keeps its photo for 90 days.
- The intake never edits a closed report.
- The match never moves a report that a crew has already accepted.

## Risks

| Risk | Answer |
|---|---|
| Sensors raise false alerts | an alert needs two in a row before it creates a report |
| Riders email without a station code | listed for the dispatcher, never guessed |
| A crew has no phone signal | the close is saved on the phone and sent when signal returns |
| Roster goes stale | the roster file shows its last-checked date; older than 30 days is flagged |

## Open Questions

- Should rider reports with a photo skip the two-alert rule? Left for Stage 3.

## Approval

Approved by the operations lead on 2026-03-02 as written. The first batch is
approved separately, at the end of Stage 1.
