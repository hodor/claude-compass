---
title: "Garden Plans Are Visual"
type: plan
status: approved
approved: 2026-03-05
confidence: medium
area: planner
tags: [garden, plan-pages, phone, charts, bed-map, mockup, plant-names]
created: 2026-03-04
updated: 2026-03-06
git_branch: "main"
git_commit: "5e0b7c4"
author: "planner"
depends_on: ["[[specs/planner/SPEC-031-garden-plans-are-visual]]", "[[research/planner/RESEARCH-garden-plans-are-visual]]"]
summary: "five trials on two phones and three mockups first; then plan pages gain coloured boxes, bed notes in place, jump links and footnotes, the app draws job tables, sowing graphs, harvest charts and the plot map, and reminders use plain plant names, every view as light as its text"
---

# Garden Plans Are Visual

## Goal

This plan implements [[specs/planner/SPEC-031-garden-plans-are-visual]] from the evidence in [[research/planner/RESEARCH-garden-plans-are-visual]]. Sprout plan pages show drawings, charts, coloured boxes, bed notes in place, jump links, footnotes, a job table and a plot map where these replace text, and none grows heavier than its text-only version. The plan page view in the app draws them from the plan file itself.

## At a glance

```mermaid
flowchart LR
  subgraph W1["Wave 1: find out and agree"]
    T189["189 Trial A: the bed map on a phone"]:::done
    T190["190 Trial B: harvest charts"]:::done
    T191["191 Trial C: a heavier chart library"]:::done
    T192["192 Trial D: reading sensor logs"]:::done
    T193["193 Trial E: a rearranged plot saved back"]:::done
    T194["194 Plant names mockup"]:::done
    T195["195 Plan pages mockup"]:::done
    T196["196 Reminders mockup"]:::done
  end
  subgraph W2["Wave 2: build what was agreed"]
    T197["197 Plan views mockup"]:::done
    T198["198 Rules read inside coloured boxes"]:::done
    T199["199 Writing rules: boxes, size, names"]:::done
    T200["200 Plain names: reminders, warnings"]:::done
    T225["225 Plain names: settings, help"]:::done
    T201["201 Reminders open the plan page"]:::done
  end
  subgraph W3["Wave 3: every plan page opens in the app"]
    T226["226 Seed order and season review pages"]:::done
  end
  subgraph W4["Wave 4: the app draws"]
    T202["202 Plan panel and job board"]:::open
    T206["206 Bed and variety cards"]:::open
    T227["227 What changed since last week"]:::open
    T228["228 Each bed's season strip"]:::open
    T203["203 A garden's harvest charts"]:::open
    T204["204 Plot map"]:::open
  end
  subgraph L["Later"]
    T207["207 Custom views"]:::later
    A["205 Acceptance: a real garden on a phone"]:::later
  end
  T189 --> T190 & T191 & T192
  T192 --> T193
  T194 --> T195 & T196 & T200 & T225
  T190 --> T203
  T193 --> T204
  T197 --> T202
  T195 --> T199
  T198 --> T200
  T196 & T199 --> T201
  T202 --> T206 --> T227 --> T228 --> T203
  T203 & T204 --> T207 --> A
  classDef done fill:#cfc,color:#000
  classDef open fill:#ffa,color:#000
  classDef later fill:#eee,color:#000
```

Numbers are task ids; a wave is a group of tasks planned in detail together; later waves stay sketched until the one before is verified. Green is done, yellow is detailed and not started, grey is sketched under Later. TASK-197, done ahead of its wave, is listed under Later. Wave 4's view tasks run one after another because they all edit the app's one `PlanView.kt`; TASK-204 runs beside them.

| Choice                      | The plan's answer (recommended)                                                                                                   |
| --------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| Harvest charts              | drawn by the app from the garden's own `harvest.jsonl`                                                                            |
| Warnings in coloured boxes  | frost and pest warnings sit in coloured boxes; the rule reader learns to read them                                                |
| Bed notes in place          | show a bed's notes on the plot page instead of copying them                                                                       |
| Job table                   | drawn by the app from the job lines, never written into the plan file                                                             |
| Plot map                    | the plot as a map of beds: Sprout owns which beds exist, the gardener owns where they sit                                         |
| Printable sheet             | one A4 sheet per plan, drawn from the same views as the phone                                                                     |
| Plant names                 | common names, the Latin name at first use, no glossary page                                                                       |
| Watch face                  | none; one line naming the next job                                                                                                |
| Lowest phone OS version     | Android 12 and iOS 16, raised only if a trial needs more                                                                          |
| Where views live            | a panel beside the plan draws the view its `kind:` picks; plain lists only for lists of whole plans                               |
| Chart format                | a small Sprout chart block drawn by the built-in chart widget; a heavier library only if Trial B fails                            |
| Chart library loading       | no library is bundled into the app unless Trial B fails                                                                           |
| Data that is not plans      | the app reads sensor logs and job lines directly                                                                                  |
| Views                       | the seven ready-made views of [[research/planner/RESEARCH-plan-page-mockup]]; a custom view only when none fits                   |
| How much a view may do      | ready-made views read garden files only; a custom view is a script, reviewed before it ships                                      |

The reasons behind each choice, how page size is measured, the full task text and the earlier log entries are in [[archive/PLAN-024-garden-plans-are-visual-detail]].

## Prerequisites

One Android and one iOS test phone with the debug build installed; the sample garden "Allotment 14" loaded on both; a desktop browser for the printable sheet.

## Not Doing

- Smart watch faces, voice reminders, tablets in landscape.
- The shared plot view and household invitations: [[PLAN-025-sharing-plots-across-households]] holds them.

## Phases

### Wave 1 (detailed): trials and mockups

- [x] TASK-189: Trial A, does the bed map draw on a phone: a throwaway build draws a twelve-bed plot on both test phones and logs each frame time; creates the trials document [[research/planner/RESEARCH-view-trials-on-phones]] - complexity: S, depends_on: none, files: [trials/bed-map/BedMapTrial.kt, trials/bed-map/BedMapTrial.swift, research/planner/RESEARCH-view-trials-on-phones.md]
  - Automated verification: the trial build compiles on both platforms; `frames.jsonl` holds a frame time for each phone, or records which phone drew nothing; the trials document records both OS versions and the result.
  - Manual verification: none.
- [x] TASK-190: Trial B, harvest charts through the built-in chart widget: the trial builds a line chart from the harvest log of the sample garden and hands it to the widget; it passes when the chart draws on both phones, and the result decides the chart format - complexity: S, depends_on: TASK-189, files: [trials/bed-map/BedMapTrial.kt, research/planner/RESEARCH-view-trials-on-phones.md]
  - Automated verification: `frames.jsonl` shows a drawn chart or a recorded error for each of the four cases; the values in the drawn chart equal those parsed from `harvest.jsonl` by a script.
  - Manual verification: a tester judges whether the chart reads as a harvest chart at phone width.
- [x] TASK-191: Trial C, a heavier chart library bundled into the app: a trial build draws the same chart with the library; records the app size, the start time, both phones, and whether a remote image is refused - complexity: M, depends_on: TASK-189, files: [trials/chart-lib/build.gradle, trials/chart-lib/ChartTrial.kt, research/planner/RESEARCH-view-trials-on-phones.md]
  - Automated verification: the trial build compiles; the recorded size matches the size of the built package; the remote image is logged as refused; after the trial, the release build is byte for byte the one before it.
  - Manual verification: a tester compares this chart with Trial B's and says which reads better.
- [x] TASK-192: Trial D, reading files that are not plans: the app's file reader and the sync service each count the rows of the same `soil.jsonl` - complexity: S, depends_on: TASK-189, files: [trials/bed-map/BedMapTrial.kt, research/planner/RESEARCH-view-trials-on-phones.md]
  - Automated verification: both counts equal the line count of the file, or the failing route records its error.
  - Manual verification: none.
- [x] TASK-193: Trial E, a plot map saved back: with the plot map open, the trial rewrites the map file with a bed moved, then renames a bed outside the app; records whether the app keeps the new position and whether it rewrites the bed's name - complexity: S, depends_on: TASK-192, files: [trials/plot-map/trial.plot, research/planner/RESEARCH-view-trials-on-phones.md]
  - Automated verification: a script compares the positions and names read back after each step with those written, and the trials document records its output.
  - Manual verification: none.
- [x] TASK-194: Mockup of plain plant names: every plant code a gardener sees, its common name or first-use Latin name and where it shows, with three sample reminders rewritten - complexity: S, depends_on: none, files: [research/planner/RESEARCH-plant-names-mockup.md], lessons: [LESSON-mockup-before-build, LESSON-sample-gardens-over-lorem-ipsum]
  - Automated verification: every code in the catalogue's code list appears in the table with a name; the catalogue checker adds no warning.
  - Manual verification: a tester reads the names on a phone.
- [x] TASK-195: Mockup of plan pages: a season plan, a bed page and a variety page as a gardener reads them, each opening with a drawing of the plot and a "This week" box, each with its size table - complexity: M, depends_on: TASK-194, files: [research/planner/RESEARCH-plan-pages-mockup.md], decisions: [SPEC-031-garden-plans-are-visual/D-01, SPEC-031-garden-plans-are-visual/D-02], lessons: [LESSON-mockup-before-build, LESSON-bare-bed-link-creates-empty-bed]
  - Automated verification: each sample's before and after text is saved under `mockups/pages/` and its sizes reproduce with `wc -c`; every jump link resolves, and a script confirms each anchor exists in its target.
  - Manual verification: a tester reads the pages on a phone, including which views are worth their size.
- [x] TASK-196: Mockup of reminders: a reminder carries one line and opens the plan page; plain notification text is the fallback when the app is not installed on the watch; sample reminders sit beside each with line and byte counts - complexity: S, depends_on: TASK-194, files: [research/planner/RESEARCH-reminder-text-mockup.md], lessons: [LESSON-mockup-before-build]
  - Automated verification: the counts of every sample reproduce with `wc -lc` on the saved files; the catalogue checker adds no warning.
  - Manual verification: a tester reads the reminders on a phone.

**Pause point:** when automated verification passes and every mockup has been read, the trial results are confirmed before Wave 2 is detailed.

### Wave 2 (detailed): build what was agreed

The names come from [[research/planner/RESEARCH-plant-names-mockup]], the page shape from [[research/planner/RESEARCH-plan-pages-mockup]], the reminders from [[research/planner/RESEARCH-reminder-text-mockup]]. Every check of an app change runs the app's own test suite.

- [x] TASK-198: The rule reader reads watering rules inside a coloured box (lines opened by `>`, at any depth) under a Rules heading, and drops a trailing anchor (`^id`) from the rule text; the plan checker warns `broken_anchor` when a jump link names an anchor its target lacks - complexity: M, depends_on: none, files: [app/rules/RuleReader.kt, app/check/PlanChecker.kt, app/rules/RuleReaderTest.kt, app/check/AnchorTest.kt], decisions: [SPEC-031-garden-plans-are-visual/D-01], lessons: [LESSON-anchor-checker-skips-code]
  - Automated verification: tests, where `parsed`, `none-present` and `could-not-parse` are the states the rule reader reports: three rules in a box parse as `parsed`; the same box inside a code block is `none-present`; a malformed rule beside good ones is `could-not-parse`; a trailing ` ^r-01` is dropped from the rule text.
  - Manual verification: none.
- [x] TASK-199: The writing guide teaches the boxes and names the mockups settled on: each plan, bed and variety template opens with a drawing of the plot and a "This week" box; boxes use only five colours (note, tip, important, warning, caution); rules sit in a box under the Rules heading - complexity: M, depends_on: none (PLAN-021 TASK-163 also edits the writing guide: whichever lands second rebases), files: [docs/writing-guide.md, app/templates/plan.md, app/templates/WritingGuideTest.kt], decisions: [SPEC-031-garden-plans-are-visual/D-01, SPEC-031-garden-plans-are-visual/D-02], lessons: [LESSON-shorter-templates-first, LESSON-bare-bed-link-creates-empty-bed]
  - Automated verification: tests: the guide names the five box colours and no other, states the size rule, and carries every common name of the names table in [[research/planner/RESEARCH-plant-names-mockup]]; the template has no more lines than before; the app test suite passes.
  - Manual verification: a tester reads the guide's new section and says whether it describes the pages of the mockup.
- [x] TASK-200: Reminders and warnings use the plain names: each warning prints a plain sentence with its details first and its code last in brackets, worded as the warning table of [[research/planner/RESEARCH-plant-names-mockup]]; the codes the sync service reads stay in their code-first form - complexity: M, depends_on: TASK-198 (PlanChecker.kt), files: [app/check/PlanChecker.kt, app/reminders/ReminderText.kt, app/reminders/strings.xml, app/check/PlainWarningTest.kt]
  - Automated verification: tests: every warning code the checker can emit, collected from its source, renders as a sentence ending in `(code)`; an unknown code prints unchanged; no reminder string contains a catalogue code; the app test suite passes.
  - Manual verification: a tester reads one week of reminders and says whether they read plainly.
- [x] TASK-225: The settings screen and the help pages use the plain names: setting titles and help lines, which use terms such as bed index, zone offset, rule set and sync slot, use the names of [[research/planner/RESEARCH-plant-names-mockup]]; setting keys stay - complexity: M, depends_on: none (PLAN-022 TASK-168 edits SettingsScreen.kt; PLAN-021 TASK-161 and this plan's TASK-204 edit HelpPages.kt: whichever lands second rebases and adds no line in the old words), files: [app/settings/SettingsScreen.kt, app/help/HelpPages.kt, app/settings/PlainNamesTest.kt]
  - Automated verification: tests: no setting title or help line contains a term the mockup replaces; every setting key is unchanged; the app test suite passes.
  - Manual verification: a tester reads the settings screen and says whether it reads plainly.
- [x] TASK-201: Reminders open the plan page as drawn in [[research/planner/RESEARCH-reminder-text-mockup]]: a reminder names one job in one line and a tap opens the plan page at that bed, with its drawing and "This week" box; the notification text stays as the fallback when the app cannot open - complexity: L, depends_on: TASK-199 (templates; PLAN-025 TASK-218 edits the templates and the reminder service: whichever lands second rebases), files: [app/reminders/ReminderService.kt, app/plan/PlanScreen.kt, app/templates/plan.md, app/reminders/ReminderOpenTest.kt], decisions: [SPEC-030-plots-open-in-the-shared-view/D-04], lessons: [LESSON-sample-gardens-over-lorem-ipsum, LESSON-shorter-templates-first]
  - Automated verification: tests: each reminder opens the plan page at its bed when the app is installed and keeps the notification text otherwise; no edited file grows by more lines than it removes; the app test suite passes.
  - Manual verification: a tester taps one real reminder and says whether the page matches the mockup.

**Pause point:** when automated verification passes, the manual checks are confirmed before Wave 3 is detailed.

### Wave 3 (detailed): every page a reminder points to opens in the app

- [x] TASK-226: The seed order page and the season review page open in the app the same way: the seed order is drawn as a list per supplier with the beds each packet is for, under `orders/`, opening with a drawing of the plot - complexity: M, depends_on: none, files: [app/orders/SeedOrderScreen.kt, app/season/SeasonReviewScreen.kt, app/orders/SeedOrderTest.kt], decisions: [SPEC-030-plots-open-in-the-shared-view/D-04]
  - Automated verification: tests: each page opens from its reminder and keeps its notification fallback; the seed order names each supplier once; neither file grows by more lines than it removes plus ten; the app test suite passes.
  - Manual verification: a tester opens the next real seed order on a phone and says whether it reads as easily as a plan.

### Wave 4 (detailed): the app draws

Every view ports its drawing from the mockup build, `mockups/views/PlanViews.kt` ([[research/planner/RESEARCH-plan-page-mockup]]), reads garden files only, and uses the app's theme colours so it follows light and dark mode. The view tests run under `./gradlew :app:test`.

- [ ] TASK-202: A plan panel and the job board: a panel beside the plan follows the open page and draws the view its `kind:` picks, and shows one plain line for a kind with no view; for a plan it draws the job table (id, job, wave, status, waits on) and the sowing graph coloured by status, both parsed from the plan's job lines, and a tap on a job opens its line - complexity: M, depends_on: none, files: [app/plan/PlanView.kt, app/plan/plan_view.xml, app/plan/PlanViewTest.kt], decisions: [SPEC-031-garden-plans-are-visual/D-01, SPEC-031-garden-plans-are-visual/D-02], lessons: [LESSON-mockup-before-build]
  - Automated verification: tests: the job parser reads every job line of this plan and of [[plans/PLAN-025-sharing-plots-across-households]] with its id, status and waits, and skips job-shaped lines inside code blocks and under a `## Wave N elaborated` heading; the panel picks no view for a file with no `kind:`; the app test suite passes.
  - Manual verification: a tester opens this plan on a phone and says whether the board reads as the mockup's did.
- [ ] TASK-206: Bed and variety cards in the panel: a bed shows its soil and sun notes and one card per rule; a variety page shows bars counting its trial results per region, filters by confidence, and rows that open the result's line - complexity: M, depends_on: TASK-202 (PlanView.kt), files: [app/plan/PlanView.kt, app/plan/plan_view.xml, app/plan/PlanViewTest.kt], decisions: [SPEC-031-garden-plans-are-visual/D-01, SPEC-030-plots-open-in-the-shared-view/D-06]
  - Automated verification: tests: rules parse from plain bullets and from bullets inside a box, matching the rule reader on every sample garden; trial tables parse with number, confidence and source from [[research/planner/RESEARCH-garden-plans-are-visual]]; the app test suite passes.
  - Manual verification: a tester reads a real bed page through the cards.
- [ ] TASK-227: What changed since last week: when a plan changed since the gardener last opened it, the sync service saves the difference beside the plan as `<id>.changes.diff`; the panel shows those changes grouped under the heading each sits in, with the changed words marked, and a tap opens the line - complexity: M, depends_on: TASK-206 (PlanView.kt), files: [sync/ChangeLog.kt, sync/ChangeLogTest.kt, app/plan/PlanView.kt, app/plan/PlanViewTest.kt], decisions: [SPEC-031-garden-plans-are-visual/D-01, SPEC-030-plots-open-in-the-shared-view/D-05]
  - Automated verification: tests: a second sync of a changed plan writes a difference equal to the one the sync service computes; a first sync and an unchanged plan write none; the parser groups changes by the heading above them and marks changed words; the app and sync test suites pass.
  - Manual verification: a tester edits a plan on one phone and reads the changes on the other.
- [ ] TASK-228: Each bed's season strip: the view for a bed also shows sow, plant out, tend, harvest and clear as one strip, each stage read from the bed's dates and the plan's job lines, with what is due and what comes next - complexity: S, depends_on: TASK-227 (PlanView.kt), files: [app/plan/PlanView.kt, app/plan/plan_view.xml, app/plan/PlanViewTest.kt], decisions: [SPEC-031-garden-plans-are-visual/D-01]
  - Automated verification: tests: for the sample garden the strip names this plan with its done and open job counts equal to a count of its job lines; a bed no plan names shows only the sow stage; the app test suite passes.
  - Manual verification: none.
- [ ] TASK-203: A garden's harvest charts: the view for a garden (`kind: garden`) charts each week's harvest weight and its estimated water use from the garden's `harvest.jsonl`, drawn through the built-in chart widget, the route Trial B found drawing on both phones; the water axis is labelled an estimate, since the app has no meter - complexity: M, depends_on: TASK-228 (PlanView.kt), files: [app/plan/PlanView.kt, app/plan/ChartBlock.kt, app/plan/PlanViewTest.kt], decisions: [SPEC-031-garden-plans-are-visual/D-01], lessons: [LESSON-water-use-is-an-estimate]
  - Automated verification: tests: the chart built from the sample garden's log holds the 50 readings its `run` records carry, in order; malformed log lines are skipped and counted; a log with no `run` record draws one plain line; the app test suite passes.
  - Manual verification: a tester opens the sample garden on a phone and says whether the chart reads as a harvest chart at phone width.
- [ ] TASK-204: The plot map is written as `plot.map`, one card per bed and an edge from each bed to its neighbours; a rerun adds and removes cards for beds that appeared or left and keeps every remaining card's position and size; renaming a bed rewrites its card, since the map keeps the old name otherwise (Trial E) - complexity: M, depends_on: none, files: [app/map/PlotMap.kt, app/map/BedRename.kt, app/help/HelpPages.kt, app/map/PlotMapTest.kt, app/map/BedRenameTest.kt], decisions: [SPEC-031-garden-plans-are-visual/D-01]
  - Automated verification: tests: the map holds one card per bed; a card moved by hand keeps its position across a rerun; a removed bed's card goes and a new bed's card appears; a rename rewrites the bed's card; the file parses as a plot map; the app test suite passes.
  - Manual verification: a tester rearranges the map on a phone, reruns the layout, and says whether the cards stayed put.

**Pause point:** when automated verification passes, the manual checks run before TASK-207 is detailed.

## Later (intent only)

- [x] TASK-197: Mockup of the plan views: a plan's job table and sowing graph, a garden's harvest and water use over the season, the plot map - files: [research/planner/RESEARCH-plan-views-mockup.md], decisions: [SPEC-031-garden-plans-are-visual/D-01, SPEC-031-garden-plans-are-visual/D-02]
- [ ] TASK-207: A custom view when no ready-made view fits: a script file in the garden that a chart block names and the app runs, plus writing rules for when to use which - files: [app/plan/PlanView.kt, app/plan/PlanViewTest.kt, docs/writing-guide.md], decisions: [SPEC-031-garden-plans-are-visual/D-01]
- [ ] TASK-205: Acceptance: the next season plan uses the views, a tester reads it on both phones, and its size is compared with its text-only twin - decisions: [SPEC-031-garden-plans-are-visual/D-02]

## Wave 2 elaborated

How each Wave 2 task differs from its one-line sketch in the plan as first approved, and why.

- TASK-198: the same intent as its sketch.
- TASK-199: the name list joins the writing guide as a writing rule, because [[research/planner/RESEARCH-plant-names-mockup]] keeps the codes the sync service reads unchanged in their files; the page mockup fixes the opening drawing and the "This week" box.
- TASK-200: split; it keeps reminders and warnings; the name list moves to TASK-199, settings and help to TASK-225. The bed index keeps naming beds by their file name, since the sync service matches beds by it.
- TASK-225: split from TASK-200 so the settings and help edits merge separately from PLAN-022's changes to settings (its TASK-168).
- TASK-201: the reminder mockup settles its open questions as it draws them: a "Since last week" box, a tap target on the whole reminder, and a fallback text that names the bed.

## Wave 4 elaborated

How each Wave 4 task differs from its one-line sketch, and why. The sketches read:

```markdown
- [ ] TASK-202: The app draws a plan's job table and sowing graph from its job lines - files: [app/plan/PlanView.kt, app/plan/PlanViewTest.kt], decisions: [SPEC-031-garden-plans-are-visual/D-01, SPEC-031-garden-plans-are-visual/D-02]
- [ ] TASK-203: The app draws charts of a garden's harvest and water use from the file a chart block names, garden files only - files: [app/plan/PlanView.kt, app/plan/ChartBlock.kt, app/plan/PlanViewTest.kt], decisions: [SPEC-031-garden-plans-are-visual/D-01]
- [ ] TASK-204: The plot map keeps the gardener's card positions, and a bed rename rewrites its card - files: [app/map/PlotMap.kt, app/map/BedRename.kt, app/help/HelpPages.kt], decisions: [SPEC-031-garden-plans-are-visual/D-01]
- [ ] TASK-206: The app ships the ready-made views of [[research/planner/RESEARCH-plan-page-mockup]], each reading garden files only; the shared plot view is the panel of [[plans/PLAN-025-sharing-plots-across-households]] - files: [app/plan/PlanView.kt, app/plan/plan_view.xml, app/plan/PlanViewTest.kt], decisions: [SPEC-031-garden-plans-are-visual/D-01, SPEC-030-plots-open-in-the-shared-view/D-06]
```

- TASK-202: the job table and the graph draw in a panel that follows the open page, so a plan carries no chart block and adds no bytes; a panel was chosen over a block in each plan, since a block shows as raw text in the printed sheet.
- TASK-206: narrowed to the bed cards and variety reading of the mockup. Its shared plot view shipped in the panel of [[plans/PLAN-025-sharing-plots-across-households]]. The mockup's What changed and Season strip views become TASK-227 and TASK-228, each its own merge.
- TASK-227: new, from the mockup's What changed view, which needs the sync service to save the difference, since the app keeps no history of its own.
- TASK-228: new, from the mockup's Season strip view.
- TASK-203: the chart draws through the built-in chart widget, the route Trial B found drawing on both phones with nothing bundled; Trial C's library made the app 30 times larger. The water axis reads as an estimate, from [[lessons/LESSON-water-use-is-an-estimate]].
- TASK-204: Trial E found that an open map reloads a file rewritten outside the app and keeps the new positions, and that a bed renamed outside the app leaves its card naming the old bed, so a rename rewrites the card.

## Risks

- A future OS release may drop the built-in chart widget: a chart block keeps only its data in the plan, so the fix is an app change, never a plan change.
- The printed sheet shows a chart block's text, not its drawing: each block names its source file.
- Older app versions show rules in coloured boxes as plain quotes: only the five box colours the printed sheet draws are used (note, tip, important, warning, caution).
- If no trial passes for drawing the bed map, the map falls back to a list of beds.

## Revision Log

- 2026-03-05: TASK-195 mocks up whole plan pages as a gardener reads them.
- 2026-03-05: TASK-196 and TASK-201 cover the reminder text, not the settings text.
- 2026-03-05: TASK-196 and TASK-201 open the plan page from a reminder by default, notification text as fallback; TASK-201 gains the template file.
- 2026-03-05: Views choice added (TASK-206, TASK-207); TASK-195 and TASK-197 are answered by [[research/planner/RESEARCH-plan-page-mockup]].
- 2026-03-05: Plan shortened, detail moved to the archive file.
- 2026-03-05: TASK-206 leaves the shared plot view to the panel of [[plans/PLAN-025-sharing-plots-across-households]] and takes household names from its TASK-211.
- 2026-03-05: Wave 2 approved; the "This week" box left the plan at approval.
- 2026-03-05: TASK-226 added and approved: every page a reminder points to opens in the app, the seed order included.
- 2026-03-06: Wave 4 detailed (TASK-202, TASK-206, TASK-227, TASK-228, TASK-203, TASK-204); where the views live is decided in the Views choice.
- 2026-03-06: Wave 4 approved: views live in a panel beside the plan.
