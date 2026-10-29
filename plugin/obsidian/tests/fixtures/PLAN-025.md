---
title: "Sharing Plots Across Households"
type: plan
status: done
approved: 2026-03-05
confidence: medium
area: sharing
tags: [sharing, households, plots, sync, tablets, shared-view]
created: 2026-03-05
updated: 2026-03-06
git_branch: "main"
git_commit: "a41d07e"
author: "planner"
depends_on: ["[[specs/sharing/SPEC-030-plots-open-in-the-shared-view]]", "[[research/sharing/RESEARCH-sharing-plots-across-households]]"]
summary: "two live checks on test phones and a mockup first; then one share walks a neighbour through several beds with one answer, each card names its household and garden, edits and quiet hours stay inside their own share, and a later wave brings the same panel to tablets"
---

# Sharing Plots Across Households

## Goal

This plan implements the outcomes of [[specs/sharing/SPEC-030-plots-open-in-the-shared-view|Plots Open in the Shared View (SPEC-030)]] that the shared view does not meet yet, from the evidence in [[research/sharing/RESEARCH-sharing-plots-across-households]]. A share of several beds reaches the other household as one card with one answer.

## At a glance

```mermaid
flowchart LR
  subgraph W1["Wave 1: find out, agree, lay the ground"]
    T208["208 Live check: right phone, two households"]:::done
    T209["209 Live check: whose writes count as edits"]:::done
    T210["210 Mockup: shared panel, several beds and households"]:::done
    T211["211 Sync takes several beds"]:::done
    T212["212 PLAN-024 views point here"]:::done
  end
  subgraph W2["Wave 2: build what was agreed"]
    T213["213 The panel as the mockup"]:::done
    T214["214 Only typed edits count"]:::done
    T215["215 Each phone keeps its quiet hours"]:::done
    T217["217 Change report: full changes for the shared beds"]:::done
    T218["218 Seed orders share several pages, release"]:::done
    T219["219 Acceptance: two households, several beds"]:::done
  end
  subgraph W3["Wave 3: tablets, checked and drawn"]
    T220["220 Live check: Android tablet and iPad"]:::done
    T221["221 Mockup: the panel on a tablet"]:::done
  end
  subgraph W4["Wave 4: the share on tablets"]
    V["222 223 Phone choice, tablet layout"]:::open
    VA["224 Acceptance on tablets"]:::open
  end
  T208 --> T209
  W1 --> T213 & T217
  T213 --> T214 --> T215
  T215 & T217 --> T218 --> T219
  T219 --> T220 & T221 --> V --> VA
  classDef done fill:#bfb,color:#000
  classDef open fill:#ffa,color:#000
  classDef later fill:#eee,color:#000
```

Numbers are task ids. A wave is a stage: a group of tasks planned in detail together; later waves stay sketched until the one before is checked. Green is done, yellow is detailed and not started, grey is sketched under Later. TASK-216 was dropped after TASK-208, so it appears nowhere below.

The 15 choices below are approved. Two rows give less than the spec asks: the change report (the summary Sprout shows after an answer) gives other changed beds by name only, and a tablet may show a share during quiet hours.

| Choice | The plan's answer (recommended) |
| --- | --- |
| Several beds | one share, one card, one answer for all of them |
| Marks per bed | seen or not, plus an optional note; no accept per bed |
| When a bed counts as seen | when it is opened |
| Moving between beds | Previous, Next, Next unseen and swipe; opening a listed bed, by a link or by hand, moves the walk to it |
| Where the walk lives | in the shared panel's card; PLAN-024's TASK-206 view gives way to it |
| Telling households apart | each card names its household and its garden |
| Shares from other gardens | each phone lists its own garden's; a list across gardens stays a PLAN-024 view, reading the names this plan adds |
| Which edits count | only edits typed in the app's editor; if TASK-209 cannot tell them apart, only edits to the shared beds |
| Quiet hours | each card decides from its own phone's quiet hours |
| A link that reaches nothing | the app confirms receipt; without it, Sprout sends again, then by email; built only if the TASK-208 check shows a link can fail |
| Change report after an answer | full changes for the shared and edited beds; other changed beds by name only |
| Shares with several pages | sent as one share, such as a plan and its seed order |
| Tablets | a later wave after the phone walk passes; Android tablets use the same build, iPad too if TASK-220 finds the calls it needs |
| Two phones signed in | a household setting picks one; without it, the first found |
| Quiet hours on tablets | the tablet shows the share at once; it waits for quiet hours to end only if TASK-220 finds a way, else it shows at once |

The reasons behind each choice, which finding or open check each task answers, and the full task text are in [[archive/PLAN-025-sharing-plots-across-households-detail]].

## Prerequisites

Two test phones signed in to two sample households, the debug build on both, and the sync service running locally; the app test harness for the panel tests.

## Not Doing

- Desktop browsers, including whether a share opens in the web app: [[PLAN-022-web-app]] TASK-177 holds them.
- The views drawn inside plan pages (the job board, what changed, the list across gardens): [[plans/PLAN-024-garden-plans-are-visual]] TASK-206 holds them.
- Smart watches and car displays: none can show the shared panel.

## Phases

### Wave 1 (detailed): live checks, mockup, the share

- [x] TASK-208: Live check, the right phone: with two households signed in on two test phones, each household sends a share; record whether each share reaches its own household's phone, what happens with both phones asleep, and what happens with one phone offline - complexity: S, depends_on: none, files: [research/sharing/RESEARCH-share-live-checks.md], decisions: [SPEC-030-plots-open-in-the-shared-view/D-06]
  - Automated verification: a script reads both phones' share logs and shows one answer per phone for the two-household run, written by that phone's app; the document holds both OS versions and one table per check.
  - Manual verification: a tester says which phone showed the share each time.
- [x] TASK-209: Live check, whose writes count as edits: a throwaway build logs the app's file-changed and editor-changed events while a script rewrites one bed note, the sync service writes the season file, and a tester types in a second bed note - complexity: S, depends_on: TASK-208, files: [trials/share-edits/EditTrial.kt, trials/share-edits/EditTrial.swift, research/sharing/RESEARCH-share-live-checks.md], decisions: [SPEC-030-plots-open-in-the-shared-view/D-03]
  - Automated verification: the trial build compiles; the log holds at least the editor-changed event of the typed word, proving the build ran; a script matches each logged event to one of the three writes and records which writes fired which events.
  - Manual verification: none.
- [x] TASK-210: Mockup of the shared panel: one card walking four beds of the sample garden (Bed i of n, Previous, Next, Next unseen, a row per bed with its seen mark and note count, one Accept and one Suggest changes), a second card from another household - complexity: M, depends_on: none, files: [mockups/shared/SharedPanelMockup.kt, research/sharing/RESEARCH-shared-panel-mockup.md], decisions: [SPEC-030-plots-open-in-the-shared-view/D-03, SPEC-030-plots-open-in-the-shared-view/D-06], lessons: [LESSON-mockup-before-build]
  - Automated verification: the mockup build compiles; every answer it writes under `mockups/shared/answers/` parses as the answer shape in the detail file's TASK-211 text, at least one answer included.
  - Manual verification: a tester walks the mockup on a phone.
- [x] TASK-211: The sync service sends one share of several beds: the share keeps `bed` as the first bed and adds `beds` (each a bed id and an optional one-line note), `household` and `garden`; every bed must exist in the garden - complexity: M, depends_on: none, files: [sync/ShareService.kt, sync/ShareRequest.kt, sync/ShareGuard.kt, sync/ShareServiceTest.kt, sync/ShareGuardTest.kt], decisions: [SPEC-030-plots-open-in-the-shared-view/D-06, SPEC-030-plots-open-in-the-shared-view/D-05, SPEC-030-plots-open-in-the-shared-view/D-04]
  - Automated verification: tests cover three beds (share order kept, `bed` equals the first), one missing bed among three (refused, no share written), the guard refusing each listed bed, the status naming the bed count, and an answer naming all three.
  - Manual verification: none.
- [x] TASK-212: [[plans/PLAN-024-garden-plans-are-visual]] TASK-206 names this plan's panel as the walk through several beds, and its list across gardens depends on TASK-211 for the household and garden names - complexity: S, depends_on: none, files: [plans/PLAN-024-garden-plans-are-visual.md]
  - Automated verification: a search shows TASK-206's line naming this plan and TASK-211; the plan checker on PLAN-024 still passes.
  - Manual verification: none.

**Pause point:** when automated verification passes and the mockup has been walked, the live check results are confirmed before Wave 2 is detailed.

### Wave 2 (detailed): build what was agreed

TASK-213, TASK-214 and TASK-215 run one after another, since all three edit the panel and its test harness; TASK-217 touches only the sync service and runs beside them. TASK-218 waits for all four because it ships them as a release.

- [x] TASK-213: The shared panel becomes the mockup of [[research/sharing/RESEARCH-shared-panel-mockup]]: one card per share walks its beds (Bed i of n, Previous, Next, Next unseen, swipe, a row per bed with its seen mark and note count, one Accept and one Suggest changes) - complexity: L, depends_on: none, files: [app/share/SharedPanel.kt, app/share/shared_panel.xml, app/share/SharedPanelTest.kt], decisions: [SPEC-030-plots-open-in-the-shared-view/D-03, SPEC-030-plots-open-in-the-shared-view/D-06, SPEC-030-plots-open-in-the-shared-view/D-04], lessons: [LESSON-mockup-before-build]
  - Automated verification: the app test suite and the sync test suite pass, with harness tests for: a four-bed share drawing one card at "Bed 1 of 4" with four rows in share order; Next moving to bed 2; Next unseen skipping seen beds.
  - Manual verification: a tester walks a real share of four beds through the panel and says it matches the mockup.
- [x] TASK-214: A bed counts as edited only when the app's editor-changed event fires for it during the share; the edit goes to every card that lists the bed, and an edit to a bed no card lists goes to no card - complexity: S, depends_on: TASK-213, files: [app/share/SharedPanel.kt, app/share/SharedPanelTest.kt], decisions: [SPEC-030-plots-open-in-the-shared-view/D-03]
  - Automated verification: harness tests show a file-changed event with no editor-changed event listing nothing; an editor-changed event on a bed one of two cards lists, landing on that card only; on a bed both cards list, landing on both.
  - Manual verification: during a real share of two beds, the sync service runs and a script rewrites one listed bed while a tester types a word in the other; the answer's `edited` names only the typed bed.
- [x] TASK-215: Each phone keeps its own quiet hours: a share arriving during quiet hours waits silently, and after the last answer on that phone the panel closes only when the phone was not in use before the share arrived - complexity: S, depends_on: TASK-214, files: [app/share/SharedPanel.kt, app/share/SharedPanelTest.kt], decisions: [SPEC-030-plots-open-in-the-shared-view/D-02, SPEC-030-plots-open-in-the-shared-view/D-06]
  - Automated verification: harness tests with a clock stub show a share arriving in quiet hours shown after they end; a share arriving outside them shown at once; the panel staying open when the phone was in use.
  - Manual verification: with both phones in use, a script sends a share from the second household during quiet hours; it appears after they end.
- [x] TASK-217: The change report after an answer shows the full changes only for the shared beds and the beds the answer lists as edited, and one `changed <bed>` line for every other changed bed; new beds stay named one per line - complexity: M, depends_on: none, files: [sync/ChangeReport.kt, sync/ShareService.kt, sync/ChangeReportTest.kt], decisions: [SPEC-030-plots-open-in-the-shared-view/D-05]
  - Automated verification: tests show a change to a shared bed printing its changes; a change to a bed in the answer's `edited` printing its changes; another bed changed during the share giving one `changed` line and none of its change lines.
  - Manual verification: after a real share during which another bed changed, a tester reads the report and confirms that bed appears by name only.
- [x] TASK-218: Pages that belong together are shared as one share: the seed order goes with its plan, and the season review goes with the season's harvest page - complexity: S, depends_on: TASK-213, TASK-214, TASK-215, TASK-217, files: [app/orders/SeedOrderScreen.kt, app/season/SeasonReviewScreen.kt, app/share/ShareTextTest.kt, app/build.gradle, sync/build.gradle, release/version.yaml], decisions: [SPEC-030-plots-open-in-the-shared-view/D-06, SPEC-030-plots-open-in-the-shared-view/D-04]
  - Automated verification: a text test finds a two-page share on both screens, and each edited screen within the line ceiling the test file sets for it; the release build reports the new version on both platforms.
  - Manual verification: none; TASK-219 runs on this build.
- [x] TASK-219: Acceptance: two households each send a share of three beds, and a second phone in the first household sends a one-bed share at the same time; a tester walks each on its own phone, opens a second bed in split view, and renames one bed during the walk - complexity: S, depends_on: TASK-218, files: [research/sharing/RESEARCH-share-live-checks.md], decisions: [SPEC-030-plots-open-in-the-shared-view/D-06]
  - Automated verification: a script reads both phones' share logs and shows one answer per share, written by its own phone's app, each three-bed answer with a `beds` list naming all three and the renamed bed under its new name.
  - Manual verification: a tester says each walk kept its place across the split view and the rename, and that the two cards on one phone were told apart by household.

**Pause point:** when automated verification passes, each manual check is confirmed; TASK-219's result is what Wave 3 is detailed from.

### Wave 3 (detailed): tablets, checked and drawn

TASK-220 and TASK-221 run side by side: one checks the tablets live, the other draws the panel. TASK-222 to TASK-224 stay intent until the drawing is agreed and the live check says whether a tablet can hold a share for quiet hours.

- [x] TASK-220: Live check of an Android tablet and an iPad: which device a share reaches with a phone and a tablet signed in to the same household, and whether a tablet can hold a share until quiet hours end - complexity: S, depends_on: none, files: [research/sharing/RESEARCH-share-live-checks.md], decisions: [SPEC-030-plots-open-in-the-shared-view/D-01, SPEC-030-plots-open-in-the-shared-view/D-02]
  - Automated verification: the throwaway build under `trials/tablet-probe/` logs each share it receives with its device name, and each hold it tries with whether it worked, to `events.jsonl`; a script summarises the log in the live checks document.
  - Manual verification: a tester says which device showed the share for each case, and the result is in the live checks document.
- [x] TASK-221: Mockup of the shared panel on a tablet: a side panel holding the phone card (Bed i of n, Previous, Next, Next unseen, a row per bed with its seen mark and note count, "On this bed", one Accept and one Suggest changes) beside the plot map - complexity: M, depends_on: none, files: [research/sharing/RESEARCH-tablet-panel-mockup.md], decisions: [SPEC-030-plots-open-in-the-shared-view/D-01, SPEC-030-plots-open-in-the-shared-view/D-03], lessons: [LESSON-mockup-before-build]
  - Automated verification: the mockup build compiles; every answer it writes under `mockups/tablet/answers/` parses as the answer shape of TASK-211, at least one answer included.
  - Manual verification: a tester walks the mockup on both tablets, or says what to change.

**Pause point:** when automated verification passes, the tablet mockup is agreed and the live check is recorded, TASK-222 to TASK-224 are detailed from both.

### Wave 4 (detailed): the share on tablets

TASK-222 and TASK-223 touch different files and run side by side; TASK-224 tries the release live. The full text of each task is in [[archive/PLAN-025-sharing-plots-across-households-detail#Wave 4 task text]].

- [x] TASK-222: A household setting, `share_device: phone | tablet | both` in the household settings, picks the device that shows shares when more than one is signed in; without it the first signed in wins; a setting naming a device that is not signed in falls back to the first - complexity: S, depends_on: none, files: [sync/HouseholdSettings.kt, app/settings/SettingsScreen.kt, sync/HouseholdSettingsTest.kt], decisions: [SPEC-030-plots-open-in-the-shared-view/D-01]
  - Automated verification: tests show two devices signed in and no setting picking the first; the setting picking the second; a setting naming a device not signed in falling back to the first with one warning naming it.
  - Manual verification: none.
- [x] TASK-223: A tablet layout, serving Android tablets and iPads: the panel of the mockup ([[research/sharing/RESEARCH-tablet-panel-mockup]]) shows beside the plot map and claims every share for its household - complexity: L, depends_on: none, files: [app/share/__init__.kt, app/share/TabletPanel.kt, app/share/tablet_panel.xml, app/share/TabletCard.kt, app/share/TabletCard.swift, app/build_tablet.gradle, app/share/TabletPanelTest.kt, sync/TabletShareTest.kt, release/update.yaml, docs/setup.md], decisions: [SPEC-030-plots-open-in-the-shared-view/D-01, SPEC-030-plots-open-in-the-shared-view/D-03, SPEC-030-plots-open-in-the-shared-view/D-06], lessons: [LESSON-mockup-before-build]
  - Automated verification: tests show the tablet layout chosen when the screen is wide enough, the share delivered to the tablet with the household's garden open, and the phone layout kept on a narrow screen.
  - Manual verification: none; TASK-224 tries it live.
- [x] TASK-224: Acceptance: with `share_device: tablet`, a household sends a three-bed share; the tablet shows it, a tester walks the beds in the panel, leaves a note on a bed outside the share and answers - complexity: S, depends_on: TASK-222, TASK-223, files: [research/sharing/RESEARCH-share-live-checks.md], decisions: [SPEC-030-plots-open-in-the-shared-view/D-01]
  - Automated verification: a script reads the share log and shows one answer per share with a `beds` list naming all three beds and the outside note in `comments`.
  - Manual verification: a tester says the right device showed the share and the panel matched the mockup.

**Pause point:** when automated verification passes and TASK-224 is confirmed, the plan is done.

## Later (intent only)


## Risks

- TASK-213 and PLAN-024's TASK-206 both edit the panel and its harness: TASK-213 merges first and TASK-206 rebases onto it.
- TASK-218 adds to the share text PLAN-024's TASK-201 wrote and rewrites none of it.
- An old app version gets a share of several beds: it shows the first bed as before, and the answer carries no marks per bed.
- A share reaches no phone: the answer still arrives when the app next opens, since the app checks for waiting shares at start-up.

## Wave 2 elaborated

- TASK-213 changed: the panel builds every part of the mockup ([[research/sharing/RESEARCH-shared-panel-mockup]], TASK-210), the swipe included.
- TASK-214 changed: "the edits TASK-209 shows were typed" became beds with an editor-changed event during the share. [[research/sharing/RESEARCH-share-live-checks]] found that only typing in the app fires that event.
- TASK-215 changed: the app's own quiet hours check stays, read only for a share the app finds at start-up, which has no arrival of its own to measure.
- TASK-216 dropped: TASK-208 saw every share reach its own household, two households in the same second, a sleeping phone and an awake one. Its decisions stay carried by TASK-215.
- TASK-217: unchanged - intent held.
- TASK-218 changed: the plan page and its seed order already go as one share (TASK-201), so they drop out of the task's files; the task adds the season review page.
- TASK-219 changed: a second phone in the first household joins, since TASK-211 now puts household names on shares, so one phone shows two cards told apart by household.

## Wave 3 elaborated

- TASK-220 changed: the iPad joins the check, since the sample household has one (finding 3.17 of [[research/sharing/RESEARCH-sharing-plots-across-households]]); the check uses a throwaway build that logs which device each share reaches. The superseded intent line:

  ```markdown
  - [ ] TASK-220: Live check of tablets: which device a share reaches with a phone and a tablet signed in, and whether a tablet can hold a share for quiet hours
  ```
- TASK-221 changed: the phone card was walked in a real four-bed share (TASK-213) and again in TASK-219, so the tablet panel copies that card. The superseded intent line:

  ```markdown
  - [ ] TASK-221: Mockup of the shared panel on a tablet - files: [research/sharing/RESEARCH-tablet-panel-mockup.md], decisions: [SPEC-030-plots-open-in-the-shared-view/D-01]
  ```

## Wave 4 elaborated

- TASK-222 changed: the setting lives in the household settings, the file the sync service already reads for each household; `app/share/__init__.kt` moved to TASK-223, which registers the tablet layout there. The superseded intent line:

  ```markdown
  - [x] TASK-222: A household setting picks the device that shows shares when two are signed in - files: [sync/HouseholdSettings.kt, app/share/__init__.kt, app/settings/SettingsScreen.kt]
  ```
- TASK-223 changed: [[research/sharing/RESEARCH-share-live-checks]] found that a share goes to the last device used whatever garden is open, so the tablet claims shares by household. The superseded intent line:

  ```markdown
  - [ ] TASK-223: A tablet layout: each tablet claims the shares of its own household and shows the panel - files: [app/share/TabletPanel.kt, app/share/tablet_panel.xml, app/share/TabletCard.kt]
  ```
- TASK-224 changed: the iPad joins, and the note on a bed outside the share is checked here too. The superseded intent line:

  ```markdown
  - [ ] TASK-224: Acceptance: a share of several beds answered on a tablet - decisions: [SPEC-030-plots-open-in-the-shared-view/D-01]
  ```
