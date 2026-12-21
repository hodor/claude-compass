---
title: "Green Row: Watering by Soil, Not by Clock"
type: plan
status: approved
area: greenhouse
tags: [watering, sensors, schedule]
created: 2026-05-11
approved: 2026-05-11
summary: "Greenhouse watering driven by soil moisture readings in three stages, with a manager approval at the end of the first"
---

# Green Row: Watering by Soil, Not by Clock

## Summary

The greenhouse waters every bench for 10 minutes at 06:00 and 18:00, whatever
the plants need. Bench 3, which holds the seedlings, dries out first and
bench 7 stays wet. Green Row waters each bench when its own soil is dry.

## Current State

A wall timer opens the water line for all 8 benches at once. Staff check the
benches by hand twice a day and note dry ones in a notebook.
Nobody keeps a record of how much water each bench gets.

## Desired End State

When the plan is done, each bench is watered by its own reading, and the grower
can see the water used per bench each week.

- One soil probe per bench, read every 15 minutes.
- A bench is watered when its reading falls under the dry line.
- Watering for a bench never runs longer than 12 minutes.
- A weekly sheet shows the litres used per bench.

## What We're Not Doing

- No change to the water line or the valves.
- No feeding or fertiliser control.
- No weather forecast input.
- No watering outside the hours of 05:00 to 20:00.

## Stage 1: probes and readings

The probes are fitted to the 8 benches and read into a log file. Nothing is
watered from the readings in this stage.
The grower reads two weeks of the log and sets the dry line for each bench.
The grower approves the dry lines at the gate that ends this stage.

## Stage 2: watering by reading

The controller waters a bench when its reading is under the dry line and the
time is inside the allowed hours. It stops after 12 minutes or when the
reading rises over the wet line, whichever comes first.
Seedling bench 3 runs on the controller first, for one week. The grower
approves the switch-over of the other 7 benches at the gate that ends that week.
The wall timer stays wired as a fallback for the first month.

## Stage 3: the weekly sheet

The sheet lists, for each bench, the litres used, the minutes watered and the
number of times the controller stopped at 12 minutes. Staff read it on Monday.

## Limits

- A probe that reports nothing for 1 hour is marked faulty and its bench goes back to the wall timer.
- The controller waters one bench at a time.
- Readings are kept for 90 days.
- A reading outside 0 to 100 percent is ignored and counted.

## Risks

| Risk | Answer |
|---|---|
| A probe drifts over months | the sheet shows readings next to litres, so a drift shows as odd use |
| The controller loses power | the wall timer stays wired as a fallback |
| Two benches dry at the same time | the controller waters them one after the other |

## Approval

Approved by the grower on 2026-05-11 as written. The dry lines are approved
separately, at the end of Stage 1.
