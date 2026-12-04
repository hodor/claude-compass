---
title: Active Tasks
updated: 2026-09-13
---

# Active Tasks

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

## PLAN-038 Wave 1: dispatch one task to the cheapest family that fits

Plan: [[PLAN-038-cheapest-model-routing]]; each task's full text, files and checks are there. The human approved it on 2026-12-04 (DeepSeek and Claude on, Kimi and ChatGPT off).

- [ ] TASK-457: Routing policy and `compass dispatch --explain` - complexity: M
- [ ] TASK-458: Headless launcher with hand-off up the cost order - complexity: L, depends_on: TASK-457
- [ ] TASK-459: Own worktree and allowlisted keys per run - complexity: M, depends_on: TASK-458
- [ ] TASK-460: A run stays inside its task's files - complexity: M, depends_on: TASK-459
- [ ] TASK-461: Price each run and `compass routing` record - complexity: M, depends_on: TASK-458

## PLAN-037 Stage 1: measure accuracy and lost meaning

Plan: [[PLAN-037-a-translation-step-between-agents-and-the-human]]; each task's full text, files and checks are there. The human approved it on 2026-11-28.

- [ ] TASK-442: Measure detector accuracy on flagged and unflagged text - complexity: L
- [ ] TASK-443: Measure what a plain version loses or changes - complexity: L
- [ ] TASK-444: Record the measured limits and the checks delivery must pass - complexity: S, depends_on: TASK-442, TASK-443

## PLAN-034 Wave 3: the station ablation by planted defects

Plan: [[PLAN-034-checking-cost-follows-task-and-model]]; the task's full text, files and checks are there. TASK-354 ran and its candidate rubric was not kept.

- [ ] Resume the station-ablation batch after the usage limit resets on 2026-11-30 16:00: 56 of the 100 approved defects are unread; the run commands resume from their progress files
