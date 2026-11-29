---
title: Active Tasks
updated: 2026-09-13
---

# Active Tasks

## PLAN-019: stop and suggest a handoff at 80% context

Plan: [[PLAN-019-stop-at-80-percent-context]]. TASK-137 and TASK-138 shipped as v0.26.0.

- [ ] TASK-139: Live acceptance in an interactive Claude Code session - the human watches the stop and the handoff (`COMPASS_CONTEXT_THRESHOLD` lowers the line).

## PLAN-028 Wave 1: the pilot

Plan: [[PLAN-028-whole-overhead-on-real-projects]]; each task's full text, files and checks are there.

- [ ] TASK-249: You grade four pilot builds - complexity: S, depends_on: TASK-248

## PLAN-031 Wave 2: ship the screenplay workflow

Plan: [[PLAN-031-screenplays-in-the-vault]]; each task's full text, files and checks are there. The human approved Wave 2 on 2026-11-28.

- [ ] TASK-292: Give agents the Fountain editing rules - complexity: M
- [ ] TASK-293: Install bundled plugins and reload Obsidian after enabling one - complexity: L
- [ ] TASK-294: Make setup and update explain Fountain installation - complexity: M, depends_on: TASK-292, TASK-293
- [ ] TASK-295: Check a Fountain edit against its earlier bytes - complexity: M, depends_on: TASK-292
- [ ] TASK-296: Run live check 6 with an agent using the skill - complexity: S, depends_on: TASK-292, TASK-295
- [ ] TASK-297: Document LF checkout and the attachment-only tool behavior - complexity: S, depends_on: TASK-292
- [ ] TASK-298: Install and accept the workflow in this vault - complexity: M, depends_on: TASK-294, TASK-296, TASK-297
- [ ] TASK-299: Release the feature and refresh installed projects - complexity: S, depends_on: TASK-298
- [ ] TASK-300: Accept the released workflow in one other project - complexity: S, depends_on: TASK-299

## PLAN-037 Stage 1: measure accuracy and lost meaning

Plan: [[PLAN-037-a-translation-step-between-agents-and-the-human]]; each task's full text, files and checks are there. The human approved it on 2026-11-28.

- [ ] TASK-442: Measure detector accuracy on flagged and unflagged text - complexity: L
- [ ] TASK-443: Measure what a plain version loses or changes - complexity: L
- [ ] TASK-444: Record the measured limits and the checks delivery must pass - complexity: S, depends_on: TASK-442, TASK-443

## PLAN-033 Wave 4: the task in progress and the judge

Plan: [[PLAN-033-compaction-keeps-the-session-state]]; each task's full text, files and checks are there. The human approved the subscription runs with the arm comparison.

- [ ] The human marks the 40 answers of the judge's grading sheet under the probe's private root; `python bench/overhead/probe_judge.py agreement` then prints the agreement.

## PLAN-034 Wave 3: the station ablation by planted defects

Plan: [[PLAN-034-checking-cost-follows-task-and-model]]; the task's full text, files and checks are there. TASK-354 ran and its candidate rubric was not kept.

- [ ] Resume the station-ablation batch after the usage limit resets on 2026-11-30 16:00: 56 of the 100 approved defects are unread; the run commands resume from their progress files
