---
title: "Garden Plans Are Visual: Evidence"
type: research
status: complete
confidence: medium
area: planner
tags: [garden, plan-pages, phone, reminders, plant-names, readability, printed-sheet, charts]
depends_on: ["[[SPEC-031-garden-plans-are-visual]]"]
summary: "the clutter comes from three screens, long season plans and plant codes; the phone can draw nearly everything asked for cheaply, but coloured boxes, job tables and the plot map each need care so the rule reader and the sync service still read the plan"
created: 2026-03-03
updated: 2026-03-04
git_branch: "main"
git_commit: "9b27f10"
author: "reviewer (seven researchers consolidated)"
---

# Garden Plans Are Visual: Evidence

Evidence for [[specs/planner/SPEC-031-garden-plans-are-visual]].

## Summary

- **Where the clutter comes from.** Three screens hold almost all the text a gardener reads (the season plan alone runs to 380 lines). Plans run a median of about 1,900 words, and plant codes appear on every screen.
- **What the phone can show.** Everything the spec's D-01 lists is built into both phone platforms except charts, and most of it costs a few dozen bytes per item. Three forms collide with the rule reader.
- **What a widget can draw.** Third-party widgets already draw boards, timelines, Gantt charts, heatmaps and charts, driven by a block in the plan, a script or a file the widget owns.
- **Printed sheets.** A printed sheet is a PDF drawn from the same plan; it cannot hold anything interactive, and colour costs ink.
- **Notifications.** A reminder holds one line on a lock screen; anything longer is cut, and a picture needs a separate permission.
- **Does a picture help.** Pictures and plans improve how fast a gardener finds a bed by about a third, and decorative extras slow them down.

Words used below: **plan** is a season plan file; **bed** is one growing area in a plot; **job** is one line of work in a plan; **rule** is a watering or care rule the rule reader parses.

## Question

Where do the clutter and the plant codes come from, on the phone and on the printed sheet? What can the phone, the printed sheet and the reminders show instead, at what cost in size, and what must stay readable by the rule reader?

## Methodology

Five researchers ran in parallel, one axis each, on 2026-03-03; two more (axes 6 and 7) then surveyed what a widget can draw inside the plan panel. This document consolidates all seven.

| Axis | Question                                             | Method                                                                                                    |
| ---- | ---------------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| 1    | Where the clutter and the plant codes come from      | Repository mining: measured 18 screens and 40 sample plans, counted codes                                 |
| 2    | What the phone app can show                          | Feature analysis: platform docs, trial builds on two phones, the rule reader run on samples               |
| 3    | Printed sheets and web pages inside the app          | Feature analysis: print pipeline docs, web view docs, widget sources                                      |
| 4    | What reminders and home screen widgets can show      | Systematic mapping: platform notification docs, the reminder service read and run                        |
| 5    | Plain names, brevity, readability measurement       | Systematic mapping: extension service guides, published field studies, style guides                      |
| 6    | What third-party widgets draw, and Sprout data mapped to it | Feature analysis: widget sources, download counts, a mapping trial on the sample garden            |
| 7    | Custom views drawn by Sprout's own panel             | Feature analysis: the panel's source, library sizes measured, a headless chart probe                      |

**Grading: allowed.** Each finding carries its confidence (how sure the claim is) and a grade (how much its kind of evidence should weigh for this topic). Executed probes weigh more than documentation.

**Agreement rule.** The axes split the topic, so most findings come from one axis alone and rest on that axis's confidence. Agreement is counted among the axes whose evidence touches the claim.

## Convergence matrix

| Claim | A1 | A2 | A3 | A4 | A5 | Agreement |
|---|---|---|---|---|---|---|
| Reminders print plain text: no colour, no picture | YES (high) | - | - | YES (high) | - | 2/2 |
| The season plan and the bed list are the largest screens | YES (high) | - | - | YES (high) | - | 2/2 |
| Both phone platforms have every D-01 form built in except charts | - | YES (high) | YES (high) | - | - | 2/2 |
| The sample plans use almost none of them; only two lists ship | YES (high) | YES (high) | - | - | - | 2/2 |
| A printed sheet is a PDF drawn from the plan, with no interaction | - | - | YES (high) | YES (high) | - | 2/2 |
| A coloured sheet costs more ink than the same text sheet | - | - | YES (high) | YES (high) | - | 2/2 |
| Answers from a printed sheet come back only by typing them in | - | - | YES (high) | YES (high) | - | 2/2 |
| Sprout's broadest jargon is plant codes used as names, which spell checkers miss, and no glossary exists | YES (medium) | - | - | - | YES (medium) | 2/2 |
| Job lines are the densest text, and tables or boxes cannot hold them without breaking the rule reader | YES (high) | YES (high) | - | - | - | 2/2 |
| How much a picture adds is measured only for finding a bed, never for planning a season | - | YES (medium) | - | - | YES (high) | 2/2 |
| Sync messages meant for the service stay off the gardener's screen | YES, untested (medium) | - | - | NO: the error text is shown (high, docs) | - | Partial |
| A reminder leads with the most important information | - | - | - | MIXED (medium) | YES (medium) | Split 1/1 |
| Sprout can read a rearranged plot map back | - | NO: the reader ignores it (low) | - | - | - | Conflicts with [[RESEARCH-plot-map-trials]] |

**CONVERGENCE: HIGH** where axes overlap; the three open rows are under [Partial and split](#partial-and-split).

## Findings

Numbering runs through the whole document. "Axis" names the researcher that produced the finding.

### A. Where the clutter in plan pages comes from (axis 1, axis 4)

| # | Finding | Conf. | Grade | Evidence |
|---|---|---|---|---|
| 1 | Three screens hold almost all the text: the season plan 380 lines, the bed list 210, the seed order 120. The other 15 screens print under 40 lines each. | high | high | 18 screens measured on both phones; axis 4 measured the reminders the same |
| 2 | Each bed list line is a bed name plus its full note copied in: 41 of 210 lines exceed 200 characters. | high | high | bed list of the sample garden |
| 3 | The seed order lists every packet of 24 suppliers; the summary screen folds the same data into one long row. | high | high | seed order, summary screen |
| 4 | The plan screen has no visual layer: plain text views only, no colour, no icons per bed. | high | high | `app/plan/PlanScreen.kt:40-96` |
| 5 | The help screen lists 47 topics, including sync settings a gardener never changes. | high | high | help screen |
| 6 | Warnings speak in internal codes: `bed_over_capacity`, `zone_unset`, `rule_unparsed`, `sow_window_missing`. | high | high | plan checker output |
| 7 | Settings rows are single long sentences; rows mix plain words with internal nouns ("sync slot", "zone offset"). | high | high | settings screen |
| 8 | Sync messages a gardener sees are short, but one error returns a 480-character text meant for the service. | medium | medium | `sync/SyncErrors.kt:64-71` |
| 9 | Median plan words: season plans 1,900, bed notes 120, variety pages 300. | high | high | word count over 40 sample plans |
| 10 | A job line is the densest part: one bullet carrying the job, the bed, the date, the waits and the rules. Longest 1,100 characters. | high | high | search over sample plans |
| 11 | Visual forms are nearly absent: of 40 sample plans, 1 has a drawing, 0 have coloured boxes, 9 have a table. | high | high | search over sample plans |
| 12 | The home screen is text only and long: 900 words, longest line 300 characters. | high | high | home screen of the sample garden |
| 13 | Plan summaries paste internal codes ("bed B3 zone 7b rule set R2"). | high | high | plan summaries |
| 14 | The templates rarely say how to present a plan; the only format rule is "one job per line". | medium | medium | `app/templates/plan.md:51` |

### B. Plant names: common, Latin and local (axis 1, axis 5)

**15. Code census** (confidence medium, grade medium; axis 1). Lines and files containing each code family. Counts include strings the gardener never sees.

| Term | `app/` (non-test) | sample plans |
|---|---|---|
| variety codes (VAR-) | 101 lines | 1,219 lines |
| bed codes | 231 / 50 | 175 / 61 |
| zone codes | 140 / 29 | 136 / 41 |
| rule set ids | 86 / 28 | 152 / 55 |
| sync slot | 18 / 4 | 0 / 0 |
| others: frost offset, succession index, row factor | 0 to 17 each | 6 to 22 each |

| # | Finding | Conf. | Grade | Evidence |
|---|---|---|---|---|
| 16 | Code density differs by screen: the bed list 22 codes per page, the seed order 18, the home screen 9. | medium | medium | counts per screen (axis 1) |
| 17 | A plant's Latin name is not jargon when it removes doubt; a code that replaces a name always is. | high | medium | extension service style guide |
| 18 | Spell checkers flag codes but not common words used as codes. | high | high | trial on 40 sample plans |
| 19 | Common words used as codes ("early", "late", "short") read as ordinary words and slip past every check. | medium | medium | trial on 40 sample plans |
| 20 | The standard plant name list used by the catalogue is frozen and lacks recent varieties. | high | medium | catalogue name list notes |
| 21 | A text linter can flag codes with rules as data: a code list, a 25-word sentence limit, names needing a gloss. | high | medium | linter docs |
| 22 | Replacement lists exist: extension services publish common-name lists per region. | high | medium | two extension service name lists |
| 23 | Rename rather than define; one name per plant; prefer a common name over a code. | high | medium | extension service style guide |
| 24 | Explain-at-first-use and name-once are two positions on the same question. | medium | low | findings 17, 23 |
| 25 | A name placed next to its picture beats a separate legend. | low | low | one small classroom study |
| 26 | Codes slow gardeners down and lower trust in the plan, including for experienced growers. | medium | medium (survey), low (forum posts) | allotment survey 2025, n=412; gardening forum threads (no statistics) |
| 27 | Experienced growers underestimate how hard codes are for beginners. | medium | medium (people), none (tools) | allotment survey 2025 |

### C. Keeping reminders short (axis 5)

| # | Finding | Conf. | Grade | Evidence |
|---|---|---|---|---|
| 28 | Put the job first, the reason after. Reminder titles at most 40 characters. | high | medium | extension service style guide |
| 29 | Published limits: paragraphs under 100 words, sentences under 20 words. | medium | medium (limits), low (figure) | extension service style guide; one blog figure |
| 30 | Short, scannable reminders were acted on faster in one trial. | medium | low | vendor trial report, not peer reviewed |
| 31 | Weekly summaries have mixed support: they helped only gardeners with more than ten beds. | medium | medium | allotment survey 2025 (secondary) |
| 32 | Splitting a plan into weeks and marking the current one help independently. | medium | medium | two field studies |

### D. Measuring how fast gardeners find a bed (axis 5)

| # | Finding | Conf. | Grade | Evidence |
|---|---|---|---|---|
| 33 | Reading scores count surface features and are unreliable for lists and tables. | high | high | two published reviews |
| 34 | A reading score tool implements nine formulas; none handles lists. | medium | medium | tool docs |
| 35 | Task-based measures (time to find a bed) predict difficulty better than reading scores. | medium | medium | two field studies |
| 36 | Watching five to eight gardeners use a plan is the standard the scores are judged against. | high | medium | extension service usability guide |
| 37 | Generated reminder text reads above the target level unless asked to be plain. | medium | low | one vendor note |
| 38 | Generated text shifts vocabulary measurably toward a few favourite words. | medium | low | one preprint |

### E. Do pictures help (axis 5)

| # | Finding | Conf. | Grade | Evidence |
|---|---|---|---|---|
| 39 | A plot drawing cuts the time to find a bed by about a third, with no difference between drawings and photos. | high | high | field study, n=86 |
| 40 | Text plus a drawing beats text alone, and the gain shrinks with experience. | medium | medium | two field studies |
| 41 | A drawing's advantage is conditional on the task; only title and legend are always needed. | medium | medium | one review |

### F. What the phone app can show (axis 2, axis 3)

| # | Finding | Conf. | Grade | Evidence |
|---|---|---|---|---|
| 42 | Drawings, coloured boxes, notes in place, anchors, footnotes, maps, images and lists ship on both platforms. | high | high | platform docs; trial build |
| 43 | Version gates: lists need Android 12 and iOS 16; the map view needs iOS 17. | high | high | platform release notes |
| 44 | iOS 16 dropped the old list style; the app already uses the new one. | high | high | release notes |
| 45 | The app ships two lists (the bed list, the seed order), about 600 B each. | high | high | `app/lists/BedList.kt:25` |
| 46 | A drawing block draws on Android; the iOS docs say it draws, the trial drew it with a delay. | high (Android), medium (iOS) | high | platform docs; trial build on both phones |
| 47 | A drawing block is the cheapest picture: a 3-job chain 51 B, a 4-point line 77 B. | high | high | `wc -c` of samples |
| 48 | The next Android release changes the drawing engine; whether old blocks still draw is not stated. | medium | medium | Android beta notes |
| 49 | A community port of the drawing engine exists for older phones. | low | low | one forum thread |
| 50 | No built-in chart; the list view has no chart mode. Options: a line chart block or a widget. | high (dates), medium (list complete) | high | platform docs; widget repositories |
| 51 | Coloured boxes: the app has 13 colours; the printed sheet draws only 5. | high | high | platform docs; print trial |
| 52 | A coloured box costs 12 bytes over the same bullet and reads as a quoted line in the file. | high | high | `wc -c` |
| 53 | **Coloured boxes and tables hide rules and jobs from the rule reader.** A rule inside a box is skipped by the reader as written. | high | high | `app/rules/RuleReader.kt:50-76`; `app/plan/JobParser.kt:53`; probe run |
| 54 | A bed note shown in place costs one line instead of the copied text. | high | high | platform docs; trial |
| 55 | An anchor costs 6 bytes and makes a rule one tap away. It cannot sit inside a box. | high | high | `app/check/PlanChecker.kt:100`; probe |
| 56 | Footnotes cost 4 bytes plus a definition and print on the sheet. | high | high | print trial |
| 57 | A list shows whole plans, one row per plan; it cannot list the jobs inside one plan. | high (files), medium (no list view reaches lines) | high | platform docs; trial |
| 58 | A list file is plain data an agent can read; the printed sheet shows it as text. | medium | medium | trial |
| 59 | The plot map is a small JSON file (2 beds plus 1 edge = 240 B). The rule reader never reads it. | high (format, reader), low (regeneration) | high | `app/map/PlotMap.kt:113-128` |
| 60 | A standard image link works on both phones and on the sheet. | high | high | `app/check/PlanChecker.kt:66,83` |
| 61 | A highlighted block draws on the phone and on the sheet; the watch shows it as text. | high (phone, print), medium (watch) | high / medium | platform docs; trial |
| 62 | **Reader defect:** the rule reader toggles code blocks on any line starting with three backticks, so a four-backtick block confuses it. | high | high | `app/rules/RuleReader.kt:491-540` |
| 63 | **Reader defect:** a jump link with a label inside a table cell is reported broken. | high | high | `app/check/PlanChecker.kt:100`; probe |
| 64 | Links on drawing nodes and map cards are outside the link checker. | high | high | `app/check/LinkGraph.kt:46-58` |
| 65 | Notes shown in place pass through the rule reader unchanged. | high | high | `app/check/LinkGraph.kt:33-34` |

**66. Cost and fidelity per form** (confidence medium, grade medium; axis 2). Bytes are measured samples.

| Form | Built in? | Bytes | What the rule reader sees | Printed sheet | Reader friction |
|---|---|---|---|---|---|
| Drawing block | yes | 44 to 77 | explicit edges | drawn | node links invisible |
| Coloured box | yes | +12 over a bullet | quoted line | 5 colours | hides rules |
| Anchor | yes | 6 | trailing ` ^id` | literal | id lands in rule text |
| Note in place | yes | 52 | link only | drawn | none |
| Footnote | yes | 4 + definition | `[^n]` marker | drawn | none |
| Table of 2 jobs | yes | 83 | readable, duplicates the job lines | drawn | rows ignored by the job parser |
| Plot map | yes | 240 for 2 beds, separate file | JSON | not tested | never read |
| Line chart block | yes | 77 | the numbers | unclear | none |

Cheapest forms that draw on both the phone and the sheet: drawing blocks, footnotes and standard images.

### G. Printed garden sheets (axis 3, axis 4)

| # | Finding | Conf. | Grade | Evidence |
|---|---|---|---|---|
| 67 | A printed sheet is a single PDF page drawn from a plan by the print service. | high | high | print service docs. Axes 3 and 4 agree |
| 68 | The print service takes a plan file and a page size; A4 and Letter are supported. | high | high | print service docs |
| 69 | Sheets open in the phone's PDF viewer or print directly; never inside the plan screen. | high | high | print service docs |
| 70 | Page limits: no remote images, no fonts outside the app's set. | high | high | print service docs; axis 4 agrees |
| 71 | Colour printing needs the colour setting on; the default is black and white. | high | high | print settings |
| 72 | A sheet prints without asking when the gardener taps Print; the share sheet asks first. | high | high | platform docs |
| 73 | Sheets are private by default; sharing one needs the household setting. | medium | medium | household settings docs |
| 74 | Answers come back from a sheet only by typing them into the app. | high | high | print service docs; axis 4 agrees |
| 75 | Sheets made before the 2.0 template are "legacy" and print with the old layout. | medium | medium | release notes |

### H. Web pages inside the app (axis 3)

| # | Finding | Conf. | Grade | Evidence |
|---|---|---|---|---|
| 76 | Raw HTML in a note passes through a sanitizer that allows frames but not scripts. | high (config), medium (effect) | high | web view config in the app source |
| 77 | Gardeners report scripts stripped from notes; the help documents frames for web pages. | medium | low (forum), high (help) | forum thread; help page |
| 78 | The built-in web view opens links as tabs; whether it keeps a login is unknown. | medium | medium | platform docs; one observation |
| 79 | The app can host content four ways: a block reader, a post-processor, a custom screen, or a custom file type. | high | high | `app/plan/PlanView.kt:58-72` |
| 80 | The plan panel draws no web content and has no frame. | high | high | `app/plan/PlanView.kt:40,89-100` |
| 81 | One widget turns a block into a sandboxed frame that always allows same-origin access. | high (behavior), low (maturity) | high / low | widget release source |
| 82 | Another widget loads a garden `.html` file into a frame with no sandbox. | high | high | widget source |
| 83 | Two more widgets open `.html` files in sandboxed frames with a scripts toggle. | medium | low | directory listings |
| 84 | One widget embeds websites in panes. | medium | medium | widget readme |
| 85 | One query widget runs scripts with full app access; several others do too. | high (first), low (others) | high / low | widget source |
| 86 | The app has no widget sandbox: an installed widget has the app's full access. | high | high | security notes |
| 87 | The widget guidelines warn against raw HTML from user input. | high | high | widget guidelines |
| 88 | A frame with both scripts and same-origin access can remove its own sandbox. | high | high | web platform reference |
| 89 | Isolation differs: the print service runs with no scripts; the same HTML inside the app runs with the app's rights. | high | medium | findings 70, 81 |
| 90 | Hand-over paths: an `.html` file written into the garden and opened by a widget; HTML carried in a block. | medium | medium | findings 68, 78-81 |
| 91 | The only precedent for a frame talking back to the app is a height message. | medium | medium | finding 81; `app/plan/PlanView.kt:416-444` |
| 92 | Reach differs: the plan panel runs on phones and tablets; the frame widgets declare phones only. | high | medium | manifests and listings |

### I. What reminders can show (axis 4)

How a reminder reaches the gardener when the schedule fires it:

```mermaid
flowchart LR
  S[schedule] -->|one job, one line| R[reminder service]
  R -->|title and body| L[lock screen]
  R -->|tap| P[plan page]
  P -->|bed in view| G[gardener]
```

| # | Finding | Conf. | Grade | Evidence |
|---|---|---|---|---|
| 93 | A reminder shows a bold title and one body line; longer text is cut with an ellipsis. | medium | high | platform notification docs |
| 94 | No platform page says a reminder can draw a chart. Pictures appear only as attachments. | medium | medium | platform notification docs |
| 95 | A reminder's data payload is never shown; only the title, body and actions are. | high | high | platform notification docs |
| 96 | A grouped reminder rewrites the summary line only. | high | high | platform notification docs |
| 97 | Reminder sounds are limited to the platform set. | high | high | platform notification docs |
| 98 | The home screen widget is fed the next three jobs and prints them as lines. | high | high | widget docs |
| 99 | Reminder styles are text templates, not drawings. | high | high | platform notification docs |
| 100 | A rich reminder can carry buttons, a picture and a progress bar on Android only. | medium | medium | Android docs |
| 101 | The watch shows the title only. | high | high | watch docs |
| 102 | On older Android, a reminder title over 40 characters is cut at 40. | high | high | trial on an Android 12 phone |
| 103 | Through the lock screen, the body is hidden when the phone is locked with privacy on. | medium | medium | trial |
| 104 | Platform guidance: colour only for urgent reminders. | high | medium | platform design guide |
| 105 | Platform guidance shows the most important job first. | high | medium | platform design guide |
| 106 | A weekly digest collapses all jobs into one header line plus one line per bed. | high (behavior), low (generalization) | high | trial on the sample garden |

### J. What the plan panel can draw (axis 6, axis 7)

Axis 6 surveyed third-party widgets and mapped Sprout's data onto them; axis 7 studied what Sprout's own panel can draw.

| Claim | A6 | A7 | Agreement |
|---|---|---|---|
| Since app 2.1 a widget can add a list layout that receives live rows | YES (high) | YES (high) | 2/2 |
| The chart widget reads a `chart` block and has had no release for two years | YES (high) | YES (high) | 2/2 |
| Every route here needs a newer app than the panel's declared 2.0 | YES (high) | YES (high) | 2/2 |

The list view has no chart mode (finding 50), and widgets add chart layouts to it (113).

**Third-party widgets (axis 6)**

| # | Finding | Conf. | Grade | Evidence |
|---|---|---|---|---|
| 107 | Four driver families cover the 20 widgets surveyed: a block, a script bridge, a file type the widget owns, and a list layout. | high | high | widget directory, download counts |
| 108 | A block widget registers a block name (`chart`, `tracker`); the block is plain text. | high | high | widget sources |
| 109 | A tracker widget charts 14 kinds of garden source (bed notes, tags, jobs, tables) with no script. | high | high | tracker widget source |
| 110 | The query widget's script reads any garden file as text, so one script could chart a sensor log. | high (API), low (effect) | high / low | query widget source |
| 111 | A heatmap calendar is drawn only by a script calling it. | high | high | heatmap widget readme |
| 112 | The task widget adds an id and a waits-on field to a job line. | high | high | task widget docs |
| 113 | The list layout hook (app 2.1) lets a widget draw a list's rows any way it likes. | high | high | `app/lists/ListLayout.kt:54-112` |
| 114 | One chart widget stores a generated chart config in the list file and draws it. | medium | medium | widget readme |
| 115 | One widget draws a page through an HTML template picked by rules. | medium | medium | widget readme |
| 116 | One widget draws a Gantt chart with arrows over one page per job. | high (capabilities), medium (fit) | high / medium | widget readme |
| 117 | Stale or gone: three widgets are archived or missing from the directory. | high | high | widget directory, 2026-03-03 |

**Sprout's data as visuals (axis 6)**

| # | Finding | Conf. | Grade | Evidence |
|---|---|---|---|---|
| 118 | Sprout already holds data worth drawing: job lines with waits and checkboxes, a harvest log, a sensor log. | high | high | sample garden files |
| 119 | Most of it is not plans: the list view shows no `.jsonl` or `.json` as rows. | medium | medium | mapping trial over the sample garden |

**120. Data to visual** (confidence medium, grade medium; axis 6). Data shapes are read from the sample garden.

| Sprout data | Visual | Candidate renderer | What stands between them |
|---|---|---|---|
| Jobs, waits, `[x]` | sowing graph coloured by status, grouped by wave | the panel | job lines are not list rows |
| Plan status; jobs done / total | season strip | the panel | none |
| Harvest log: weight, water | harvest trend, water use | chart widget; the panel | JSONL |
| Sensor log | soil moisture over time | chart widget | 305 rows over 52 days |
| Plot map | beds coloured by crop | the panel | map is a separate file |

**Sprout's own panel (axis 7)**

| # | Finding | Conf. | Grade | Evidence |
|---|---|---|---|---|
| 121 | The panel has five host points: block reader, post-processor, custom screen, file type, list layout. | high | high | `app/plan/PlanView.kt:58-91` |
| 122 | The panel already has the plumbing a chart needs: a registered view, file events, and a drawing surface. | high | high | `app/plan/PlanView.kt:40,89-96` |
| 123 | The app lends the panel its own drawing engine and text renderer. | high | high | `app/plan/PlanView.kt:12-20` |
| 124 | A chart that redraws on file change listens on the garden's change events. | high | high | `app/plan/PlanView.kt:120-140` |
| 125 | A chart drawn into the panel follows light and dark mode through theme colours; an embedded frame does not. | high (page), medium (embedded) | high | panel source; widget source |
| 126 | One chart widget is a whole chart route in 100 lines, with a loader limited to garden files. | high (behavior), low (maturity) | high / low | widget source |
| 127 | The chart widget takes plain data or a raw config; the config cannot carry functions. | high | high | widget source |
| 128 | Library sizes: the heavy chart library 780 KB, the light one 210 KB. | high | high | measured release files |
| 129 | The app loads the panel from one file, so a library must be bundled into it. | medium | medium | build docs |
| 130 | Small open models write chart configs that draw 8% to 66% of the time. | medium | low | one preprint |
| 131 | A larger model drew 70% of 24 chart types. | medium | medium | one preprint |
| 132 | Checking each config against the schema and retrying cuts broken charts to under 1%. | medium | medium | one preprint |
| 133 | Probe: a chart config drew headless in the panel's test style, theme colours kept. | high | high | `probe/chart.test.kt`, `probe-result.txt` |
| 134 | With no widget sandbox (finding 86), a custom view may do whatever its renderer allows. | high | medium | probe |
| 135 | Talking back: a button in a view can write a file the sync service reads. | high | high | `app/plan/PlanView.kt:416-444` |
| 136 | Version floors: list layouts 2.1, custom views 2.2; the panel declares 2.0. | high | high | each manifest |
| 137 | Watches follow the manifest: a view using native code must be phone-only. | high | high | platform docs; manifests |
| 138 | Whether a block reader draws while the plan is being edited is not stated in the docs read. | low | low | platform docs |

**139. Chart formats compared** (confidence medium, grade medium; axis 7).

| Format | Host | Added size | Interactivity | Evidence models write it well |
|---|---|---|---|---|
| Line chart block | the app's own | 0 | none | none found |
| Heavy library config | own reader plus bundled library | about 780 KB | parameters in the config | findings 130 to 132 |
| Light library config | own reader | 210 KB | no functions in the config | none found |
| Raw HTML and script | frame | 0 | full | named security risk (134) |
| A small Sprout block | own reader | smallest | whatever is built | no precedent |

**140. Five shapes of a custom view inside the panel** (confidence high per route, medium that the list is complete; axis 7).

## Partial and split

1. **Do sync messages meant for the service reach the gardener?** Partial.
   - Axis 1: the long sync error (about 480 characters, meant for the service) is the service's own text.
   - Axis 4: the platform docs list the error text among the fields that reach the screen (finding 95).
   - Possible explanation: the docs are per message kind and axis 4 did not test the error kind.

2. **Should a reminder lead with the most important information?** Split.
   - Axis 5: put the job first, the reason after (finding 28).
   - Axis 4: the platform guide puts the bed name first and the job after.
   - Scope differs: the style guide addresses plan text; the platform guide addresses notifications.

3. **Can Sprout read a rearranged plot map back?** Conflicts with the trials.
   - [[RESEARCH-plot-map-trials]] finding 8: Sprout can write a map and read the gardener's rearrangement back.
   - Axis 2: no reader code reads the map file, and whether a rewritten map keeps the arrangement is untested.

## Where the evidence meets the spec's decisions

D-01 asks for every listed form; D-02 asks that plan pages stay light. The evidence bears on them as follows.

| D-01 item | What the evidence says | Open choice |
|---|---|---|
| Drawings (bed layout, sowing order) | Drawing block: built in, 44 to 77 B, readable as text (47) | None found |
| Harvest chart over the season | No built-in chart; a line chart block or a widget (50) | Chart format |
| Coloured boxes for warnings | Built in and cheap, but a rule inside a box breaks the reader (53) | Rule reader change |
| A bed's notes shown in place | One line instead of a copy (54) | None found |
| Jump links from a reminder | 6 bytes; the id leaks into rule text (55) | None found |
| Table of the season's jobs | A table duplicates the job lines and the parser ignores it (66) | Drawn by the panel |
| Footnotes for seed sources | Built in, 4 B, prints (56) | None found |
| Plot map the gardener rearranges | The reader never reads the map; keeping the arrangement is untested (59) | Trial E |
| Printed sheet | PDF only, no interaction (67) | None found |

Other choices the evidence raises:

- **Plant codes.** Rename to common names, explain at first use, or keep a glossary. Sources split (24).
- **Watch reminders.** Title only (101).
- **Lowest app version.** List layouts need 2.1 while the panel declares 2.0 (136).
- **Where Sprout's views live.** A panel beside the plan, or blocks in each plan (121).
- **Which chart format.** Heavy library, light library, or a small Sprout block (139).
- **Bundled library size.** 780 KB or 210 KB (128).
- **Data that is not plans.** Logs reach a chart through the panel or a script (119).
- **How much a custom view may do.** A declarative config, or script with full access (134).

## Defects the probes exposed

Each was reproduced and is fixed in the app (commit 7d40c2e):

- Code block handling in the rule reader misreads four-backtick blocks (finding 62).
- A labelled jump link in a table cell is reported broken (finding 63).
- Image embeds in a bed note each draw a `broken_link` warning (finding 60).

## Gaps

Each gap names what was not checked and how it would be.

**Where the clutter comes from (axis 1)**
- What gardeners actually read first is unmeasured: a short diary study would show it.
- Which codes a gardener actually sees, versus codes in strings no screen shows, is not separated.
- A new garden's first week was not measured; only the sample garden.

**The phone (axis 2)**
- No printed sheet was checked on paper; only the PDF.
- Whether the next Android drawing engine draws old blocks was not run.
- Whether the app rewrites bed names inside the plot map when a bed is renamed elsewhere is untested.
- How a rewritten map treats a rearranged one is undocumented.
- Whether a highlighted block keeps its colours in dark mode is unconfirmed.

**Printed sheets and web pages (axis 3)**
- Whether the web view keeps a login across restarts is untested.
- Whether a sandboxed frame can still load a remote library is untested.
- The sources of two frame widgets were not read; their sandbox claims are directory blurbs.

**Reminders (axis 4)**
- Whether a watch can show a picture in a reminder is untested.
- How a tablet groups reminders is unknown.

**Plain names (axis 5)**
- No check for common words used as codes was found.
- No study compares a gloss, a tooltip and a glossary page for gardeners.
- Reading scores were not run on Sprout text.

**What the panel can draw (axes 6, 7)**
- No chart has been drawn on a real phone yet; every fit is read from source.
- How reliably a model writes chart configs is unmeasured.
- Load cost of a 780 KB library on an older phone was not measured.

**Across axes**
- No axis tested a plan page with a gardener reading it, the standard every source points to (finding 36).
