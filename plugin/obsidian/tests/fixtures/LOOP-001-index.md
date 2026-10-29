---
title: "Loop: latin-names"
type: loop
status: active
area: catalogue
tags: [loop, catalogue, plant-names, varieties]
created: 2026-04-11
updated: 2026-04-11
summary: "Control loop for SPEC-014: drives every catalogue variety with no Latin name down to zero, one variety per run."
---

# Loop: latin-names

Serves [[SPEC-014-every-variety-has-a-latin-name]]. `loop.json`, `actuator.md`, `golden/` and `feedback.md` hold the machine form of the choices below; `sensor-notes.md` records how the sensor was calibrated.

## Step 0: End state

Every variety page in the seed catalogue names its plant's Latin name in the page's first line, checked against the botanical name list, with the common name kept beside it.

## Step 1: Sensor

`python loops/LOOP-001-latin-names/sensor.py` scans `catalogue/varieties/*.md` for variety pages whose first line names no Latin binomial (a capitalised genus followed by a lower-case species). A page is satisfied when its first line holds a binomial that the botanical name list knows. The value is the count of unsatisfied pages; `target` 0, direction `down`. Item identity is `<path>:<heading>:<first line, 80 chars>`. `--list` prints every match with its line and state.

## Step 2: Stabilize (dampener)

`sprout loop baseline LOOP-001` records today's items; `sprout loop check LOOP-001` lists variety pages added since, run after each catalogue import.

## Step 3: Controller

`first`: the first sorted item no unreviewed increment holds. One item is the first line of one variety page.

## Step 4: Actuator

A model with Read, Edit, Glob and Grep, following `actuator.md` and `golden/one-latin-name.md`. It edits only the first line of the selected page and never changes the common name or the growing notes.

## Step 5: Schedule

Run on demand after a catalogue import; no schedule.

## Step 6: Reviewer on the loop

A catalogue editor reviews each increment after the run with `sprout loop review LOOP-001 <run-id> accept|reject --reason "..."`; a reject reason joins `feedback.md`.

## Step 7: Flow control

At most 2 unreviewed increments, $0.20 per run, $2 per day, $3 in total; the halt limits keep their defaults (3 actuator failures, 2 harmful runs, 5 runs without progress).
