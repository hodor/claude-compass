# Conventions baseline

Counts from the benchmark pilot repositories, taken with `conventions_measure.measure_repository`, the function used by `measure --repo`. The counts are pooled aggregates; no repository, location or session is named.

## Before measurement

| Measure | Count |
|---|---:|
| Pilot repositories | 30 |
| Repositories with commit history | 29 |
| Repositories with no history | 1 |
| Eligible tasks | 188 |
| Clean tasks | 177 |
| Tasks with rework | 11 |
| Later eligible commits | 15 |
| Untied fix commits | 9 |
| Available station logs | 29 |
| Missing station logs | 1 |
| Recorded fix-cycle rows for measured tasks | 2 |
| Tasks with recorded fix-cycle rows | 2 |

Clean share: 177 / 188 = 0.9414893617021277, or 94.1%. This reproduces the research's rounded before share. Counts are pooled across repositories; repeated task ids in different repositories remain separate tasks.

The untied sweep and recorded retries are separate observations. A missing log yields default zero counts in the tool; it does not establish that no in-session repairs occurred. The empty repository contributes no tasks and has an unavailable share.

The share depends on one rule: a commit whose whole description is `check off in plan and active` counts as housekeeping. The pilots hold four such commits. Counted as builder commits they give 173 clean of 188, or 92.0%.

## Counting rule

Only subjects beginning with a complete `TASK-` plus digits and a colon enter task histories. A commit with more than one parent is never eligible. Tester subjects begin with `test(` or with `pre-build` or `post-build` and contain a whole `test` or `tests` word; they are excluded both before and after the task prefix, as is the exact subject `check off in plan and active` with an optional `.md` suffix. Other housekeeping subjects start with `chore`, `docs`, `sync`, `archive` or `merge`; the exclusion reads the start of the whole subject, so a builder subject such as `TASK-3: docs-site generator` stays eligible. These subject forms identify the tester and bookkeeping commits in the measured histories.

A clean task has exactly one eligible commit. The command's follow-up groups include the initial eligible commit for context; the classification table contains only subsequent eligible commits, in oldest-first topological order within each repository. The untied sweep matches opening fix words and excludes subjects naming a task id.

## Hand classification

Kind assignments are hand calls after diff inspection, independently reviewed. Each row receives a primary kind from functional fix, balance retune, test update, style, docs or refactor. The evidence column records mixed content. The rows below are invented examples that show the table's form, one per later eligible commit, with the same kind totals as the hand calls; the classified commits themselves stay with the pilot repositories.

| Repository | SHA | Subject | Primary kind | Diff evidence |
|---|---|---|---|---|
| repository 01 | 3f1c2a7 | TASK-004: update the search test to expect the trimmed query | test update | Changes the expected query string after input trimming; no production change. |
| repository 02 | 8b0e5d1 | TASK-002: refuse an empty output path | functional fix | Rejects an empty output argument; includes a regression test. |
| repository 03 | c47a9e0 | TASK-006: retune the spawn rate after the new level size | balance retune | Changes spawn weights and timers; updates dependent tests. |
| repository 03 | 5d2b8f4 | TASK-006: update the pinned spawn count after the retune | test update | Corrects a pinned expectation after tuning. |
| repository 04 | a90f3c6 | TASK-001: fix date parsing for two-digit years | functional fix | Reads two-digit years in a fixed window. |
| repository 04 | 1e6d7b2 | TASK-001: fix time-zone offsets past twelve hours | functional fix | Accepts offsets up to fourteen hours. |
| repository 04 | 7c3a5e9 | TASK-003: fix trailing commas being read as an empty column | functional fix | Ignores one trailing comma per row. |
| repository 04 | e28b4d0 | TASK-003: fix the row counter after a skipped header | functional fix | Starts the row count after the header line. |
| repository 05 | 4b9f1a3 | TASK-005: fix escaped quotes in exported names | functional fix | Escapes quotes once in exported names. |
| repository 05 | 9a7c2e5 | TASK-007: fix the help text naming a removed flag | functional fix | Removes the retired flag from usage output. |
| repository 06 | d15e8c7 | TASK-009: look up the loader by name so the test double sees every call | refactor | Changes function lookup for test isolation; behavior is unchanged. |
| repository 07 | 6f4d0b8 | TASK-008: add a held-out check on label balance and close the task | test update | Adds held-out assertions and closes the task records. |
| repository 08 | b3a6e1f | TASK-011: stunned units skip one turn only | functional fix | Clears the stun after one turn. |
| repository 09 | 0d8c5a2 | TASK-002: flush buffered lines before a read error | functional fix | Delivers complete buffered lines before reporting the error. |
| repository 09 | f7e2b94 | TASK-002: stop reading after a held error | functional fix | Stops further reads after a held error. |

## Totals from hand calls

| Kind | Count |
|---|---:|
| balance retune | 1 |
| functional fix | 10 |
| refactor | 1 |
| test update | 3 |

Total classified: 15. These totals are computed from the hand-assigned rows, not inferred from subject keywords.

There is no primary style or docs classification. Documentation is present in mixed diffs. A lookup change made for test isolation is classified as refactor; a held-out balance check is classified as test update because it adds assertions without retuning production values.

## After measurement

This file records the before side only. The paired after run uses the same pilot pool once conventions have grown in it. Measure each paired build with the same command and compare its saved results before pooling counts. The counter reports both all-task and paired-task clean-share differences and identifies unpaired task ids. No confidence interval is claimed; the research's goal-share build-count estimate does not estimate this measure's variance.
