---
title: Done Log
summary: "completed tasks swept out of active.md by compass sweep, verbatim, newest day last"
---

# Done Log

## 2026-08-28

### Shipped

- [x] [[PLAN-001-lessons-and-index-implementation]] - 12 tasks (2026-05-24)
- [x] [[PLAN-002-compass-cli-implementation]] - CLI + command-hook cutover, ~99.8% bookkeeping-token reduction (2026-06-14)
- [x] [[PLAN-003-hybrid-hierarchy]], [[PLAN-004-decision-coverage]], [[PLAN-005-model-table]] - 23/23 tasks, validator BATCH PASS (2026-07-24)
- [x] [[PLAN-006-learning-loop]] - v0.5.0, 16 tasks, VALIDATED 9/9 probes, fleet-wide 2026-08-06. Root cause found en route: hooks load only from settings files ([[LESSON-hooks-load-only-from-settings]]), so no Compass hook had ever fired anywhere before that date.
- [x] [[PLAN-007-test-quality]] - v0.6.0-v0.6.3, 12 live tasks (Phase C parked behind named unpark triggers). The paired experiment validated the bar: Arm B 15/15 vs Arm A 13/15 on 77 tests vs 109 ([[RESEARCH-test-quality-bar-validation]]).
- [x] [[PLAN-008-rolling-wave]] - v0.7.0, 12 tasks across 3 waves + 2 live elaborations, fleet-wide in 48/48 vaults 2026-08-11.

### Sizing + discoverability initiative
- [x] [[SPEC-016-sizing-work-beyond-one-spec]] APPROVED, D-01..D-05. Both creation paths ship; Compass sizes and acts without asking; the notice is said once and silenceable; internal vocabulary never surfaced; configurable and callable.
- [x] [[SPEC-017-capabilities-are-reachable-and-measured]] APPROVED, D-01..D-02. Adopt both hermes mechanisms (progressive-disclosure index + usage measurement). Audit: `make-unit`, `unit-check`, `admit-check`, `touched`, `resolve-model` reachable from nothing; `clean-tmp` and `tree` redundant with `sync`. Admission control from [[ADR-004-hierarchical-specs-with-facets]] has never run in any vault.
- [x] Two consolidate-gate defects fixed in passing: its trigger markers did not match the literals `sync` writes, and the aggregate hot-path cap had no marker or responder at all. `sync` now writes a hot-path marker carrying a per-file breakdown.

### Active-set hygiene initiative
- [x] [[SPEC-019-active-holds-only-active-work]] APPROVED 2026-08-28 - active.md accumulates done tasks forever; hot path pays for history every turn.
- [x] [[RESEARCH-active-set-prior-art]] - 3 parallel axes (Claude Code harness, hermes-agent, classic OSS), 49 findings. Flag-then-sweep dominates; no system lets intelligence decide membership; PostToolUse `compass sync` is the already-owned zero-token trigger.
- [x] [[ADR-014-active-sweep-on-sync]] accepted: flag-then-sweep inside sync; wholesale section moves; archive/done.md; validate drift warning.

### Scaffolding-noise initiative
- [x] Capture re-nag spaced to every 5 turns (commit fc9ce75) - the per-turn 'still open' spam is gone.

### PLAN-009 wave 1 (approved 2026-08-23)

[[PLAN-009-sizing-mechanism]] APPROVED. Wave 1 is the shape-change mechanism end to end; the prose waits on TASK-083.

- [x] TASK-078: `compass make-unit` accepts zero artifacts (M) - creates the dir itself, refuses colliding names, splits the existing usage test
- [x] Off-plan fix: `test-checkpoint verify` false-positived TASK-078's checkpoint when the checkpoint commit also carried an unrelated markdown file, AST-parsing it and reporting a tokenizer error as `modified`. Fixed by [[ADR-012-test-checkpoint-py-membership-git-authoritative]]: `.py` membership stays git-authoritative (the JSON-tamper regression test still passes), a bundled non-`.py` file is classified only when explicitly recorded.
- [x] TASK-079: the inverse of every shape change - `compass demote`, `make-unit --undo` (M, after 078)
- [x] TASK-080: sizing decisions record themselves from the commands that perform them, keyed on a stable `sizing_id` (L, after 078/079) - `commands/sizing.py`; `make-unit`, `promote`, `demote` each require `--reason` on `--apply` and write a `log:` row to `.compass/meta/sizing-log.yaml`; `promote` gained the dry-run/`--apply` gate it lacked; a malformed row is skipped, never raised; `compass sizing stats` names the audit-denominator gap on a zero correction rate
- [x] TASK-081: `validate` reconciles shapes on disk against the log (S, after 080) - every unit folder and folder spec is checked for a `sizing_id` that resolves in `sizing-log.yaml`; no id -> `sizing_unrecorded`, an id naming no row -> `sizing_orphaned_id`, both warnings only, never the exit code; a missing log file produces only unrecorded warnings, no crash
- [x] TASK-082: `compass doctor` reports unit-promotion candidates (S, after 078) - advisory row wraps `unit_check.find_candidates` in its own try/except, degrading to WARN on a scan failure so it can never collapse the other rows into one FAIL
- [x] TASK-083: prototype COMPLETE, pre-registered ESCALATION band (2026-08-23): kappa gain +0.084 CI [-0.140,+0.361] includes zero; both arms 40.0% accuracy vs 46.7% constant-majority baseline; raters up-size vs the human shape; D-02 gives a two-way answer for a three-way choice and raters mapped breadth->unit, contradicting ADR-011 D-06. Full record: .compass/tmp/sizing-prototype/RESULTS.md. RESOLVED 2026-08-24 by SPEC-016 D-06: every spec is born folder-like if that simplifies; the flat-vs-folder judgment dissolves. Wave-2 elaboration folds the ruling in.

Elaboration fires at the merge gate once wave 1's outcomes are verified. Later tasks are in [[backlog]].

### PLAN-009 wave 2 (elaborated 2026-08-24)

Prose rewritten around SPEC-016 D-06/D-07: the walk is gone; every spec born a folder, recursively; only the unit question survives to vision.

- [x] TASK-085: spec skill - every spec born a folder, recursively (M, first: 084/086 depend on it)
- [x] TASK-084: vision skill - only the unit question, plain words, once - judges root-spec-vs-workspace from what the human said, acts via make-unit, never asks; notice one plain sentence, silenceable, reversible; net -2 lines
- [x] TASK-086: spec authoring routes into the owning unit (S, after 085)
- [x] TASK-087: parent/child authoring template (S, after 086)

### PLAN-009 wave 3 (elaborated 2026-08-24)

- [x] TASK-088: methodology documents the sizing surface, callable by name (S)
- [x] TASK-089: acceptance PASS from installed copy (2026-08-24): doctor 0 FAIL, suite 625 green, coverage --strict 18/18, lesson-coverage PASS, scratch round trip decision+correction joined by id. PLAN-009 COMPLETE: 12/12 live tasks across 3 waves + 2 elaborations; TASK-090 parked in Later behind its accumulate-decisions trigger.

### PLAN-010 wave 1 (approved 2026-08-24)

[[PLAN-010-invisible-capture]] APPROVED. Capture moves off the conversation; ADR-013 D-01..D-11 bind.

- [x] TASK-091: worker wrapper + ledger vocabulary (L, first - 092/093 read its vocabulary)
- [x] TASK-092: capture-check spawns, gates recursion, orders fallbacks (L, after 091)
- [x] TASK-093: doctor reconciles the worker ledger (S, after 091, parallel with 092) - new "worker ledger" row wraps `capturelib.read_log`/`load_config`/`load_state` in its own try/except; WARNs on an unfinished spawn past `worker_grace_seconds`, the `no_headless_at` latch, or the last three completed spawns all failing, OK otherwise, never FAIL. One sanctioned collateral edit in test_doctor.py's older `UnitPromotionCandidateTests` (bumped 3 hardcoded row-count literals 7→8, extended `KNOWN_BASELINE_CHECKS` after `PRE_TASK_093_CHECKS` is computed) - see `.compass/.annotations/plugin--cli--tests--test_doctor.py.json`.
- [x] TASK-092: capture-check spawns, gates recursion, orders fallbacks (L, after 091). Code review caught and fixed two real bugs pre-handoff: `worker-spawn-error` rows were invisible to the ladder (missing from `WORKER_EVENTS`, delaying retry by a full grace window) and a respawn's own Popen failure double-spent the two-attempt budget in one call (`_spawn_worker` no longer spends; spending is centralized in `_respawn_or_quiet`). Re-ran suite after the fix: same result, no regressions. Suite: 675 passed, 1 skipped, 63 subtests passed; 19 failed = test_doctor.py's 18 expected TASK-093 reds + 1 discovered pre-existing casualty (`CaptureCheckTests::test_concurrent_check_blocked_by_run_lock`, out of the six sanctioned test edits, asserts the old block-on-due contract on an unmocked due path - needs a 7th edit in a fix cycle).
- [x] TASK-093: doctor reconciles the worker ledger (S, after 091, parallel with 092)
- [x] TASK-094: live fire PASS on path/cost, FAIL on cheap-tier quality (blind judge: reasoning) -> tier bumped to balanced, re-fire pending

- [x] TASK-099: root cause found in the worker's transcript (it hand-inserted rows the hook had appended); sync now collapses duplicate rows and reports it; lesson-write's carve-out closed
- [x] TASK-095: re-fire PASS (worker 5/5 vs in-session 4/5, $0.96); v0.8.0 distributed to 50/50 vaults, all doctor-clean (2026-08-24)

- [x] TASK-096/097/098 (2026-08-24): POSIX pinned-not-observed, SessionStart pickup registered fleet-wide, between-gates silence in the pipeline rule and build skill. PLAN-010 COMPLETE.
- [x] Off-plan fix v0.8.2 (2026-08-24): live defect in daschie-sort - the agent handed the human `/compass:learned` because no agent-callable capture path existed. [[ADR-013-detached-worker-quiet-fallback]] D-12: `compass capture-note` files the observation as evidence plus a strong signal; six skill/rule sites rewritten to forbid suggesting the slash command. 696 tests green.

### Active-set hygiene initiative

- [x] TASK-091: sweep engine + `compass sweep` dry-run/apply ([[PLAN-011-active-sweep]])
- [x] TASK-092: wire into sync + `active_done` validate warning (after 091)
- [x] TASK-093: doc alignment - builder, build, checkup, CLAUDE.md (after 092)
- [x] TASK-094: local install refresh + live acceptance: sweep moved 36 lines, hot path 10172->8489, validate 0 errors (after 093)

### Self-update initiative

- [x] TASK-095: `compass self-update` command - sha gate, throttle, local-source mode, staged apply ([[PLAN-012-self-update]])
- [x] TASK-096: SessionStart(startup) hook entry + setup/update skill alignment (after 095)
- [x] TASK-097: live acceptance: applied-local 0.8.2 -> 0.10.0, throttle held on rerun, settings registered, doctor 0 FAIL (after 096)

## 2026-08-29

### Human's-words initiative

- [x] [[SPEC-021-capture-in-the-humans-words]] approved; [[RESEARCH-humans-words-fidelity]] complete (54 findings, 3 axes); [[ADR-016-capture-by-extraction]] accepted.
- [x] TASK-098: spec skill extract-and-arrange rewrite ([[PLAN-013-capture-by-extraction]])
- [x] TASK-099: vision + specs + retroactive skills, same discipline (after 098)
- [x] TASK-100: pipeline-rule scope line, 0.11.0, suite 734 green, pushed, fleet pull verified (after 099)

### Sizing + discoverability initiative
- [x] [[ADR-017-capability-index-and-usage-record]] accepted for [[SPEC-017-capabilities-are-reachable-and-measured]].
- [x] TASK-101: usage.py + dispatch recording + report ([[PLAN-014-capability-usage]])
- [x] TASK-102: doctor never-used advisory, 14-day window before WARN (after 101)
- [x] TASK-103: retire clean-tmp/tree; reachability line; methodology note (after 101)
- [x] TASK-104: suite 746 green, v0.12.0, pushed, fleet pull verified (after 102/103)

### Scaffolding-noise initiative

- [x] [[SPEC-018-scaffolding-invisible-to-the-human]] approved 2026-08-24 and SHIPPED via [[ADR-013-detached-worker-quiet-fallback]]/PLAN-010 (stale line corrected).

### Next Up
- [x] [[ADR-018-graph-queries-jit-over-markdown]] accepted for [[SPEC-011-vault-graph-queries]].
- [x] TASK-105: vaultgraph + compass graph orphans/hubs/impact ([[PLAN-015-graph-queries]])
- [x] TASK-106: unit-check hub-dominance guard, cap 10 (after 105)
- [x] TASK-107: vault-health/checkup/planner consumers (after 105)
- [x] TASK-108: live validation PASS - SPEC-001 tally 21=21, ADR-005 off-by-one audited in graph's favor, 3 true orphans; suite 768 green (after 106/107)

### Next Up
- [x] [[SPEC-014-update-safe-customizations]] APPROVED 2026-08-29 (issue #6); self-update raised the stakes, folded into the Problem.

### Next Up
- [x] SubagentStop FIXED ([[ADR-019-subagentstop-redelivery-and-teammate-typing]]): inline spawns were always typed; double-delivery found and deduped; teammates typed from name. Suite 775 green.

### Next Up
- [x] [[RESEARCH-update-safe-customization]] complete: prior art charted; the Defold benchmark corpus was found empty
- [x] [[ADR-020-local-overlays-appended-after-refresh]] accepted and SHIPPED v0.14.0: `.compass/meta/local/` overlays appended after each refresh, `compass overlay`, doctor row, CLAUDE.md pinned untouched by test. Live round-trip verified.

## 2026-08-30

### Per-domain organization initiative
- [x] [[ADR-021-index-speaks-in-domains]] accepted + SHIPPED v0.15.0: root index lists depth-0 only; taxonomize retired into consolidate as its Structure pass

### Per-domain organization initiative
- [x] [[RESEARCH-taxonomy-for-unambiguous-placement]] complete (50 findings, 3 axes, science primary).
- [x] [[ADR-022-domains-scope-notes-shallow-when-unsure]] accepted on the human's go ("sounds great let's give it a shot go").

### Per-domain organization initiative
- [x] [[PLAN-016-domain-taxonomy]] APPROVED 2026-08-30; the human reviews the migrated vault, not the tasks.

### Per-domain organization initiative
- [x] TASK-109: record names, count refresh, loop guard, piped links
- [x] TASK-110: make-domain + validate suggestions
- [x] TASK-111: link rules

### Per-domain organization initiative
- [x] TASK-112: skill contracts
- [x] TASK-118: born flat - folder at the second member; self-update normalizes over-shaped vaults

### Per-domain organization initiative
- [x] TASK-116: compass tree

### Per-domain organization initiative
- [x] TASK-117: useless-token baseline

### Per-domain organization initiative
- [x] TASK-113: proposal by the atomic rule + Wikipedia score (diff approved 2026-08-30)

### Per-domain organization initiative
- [x] TASK-114: migrate this vault, drills, re-measure (finder 9/10, filer 4/5 unanimous, probes -30%; cap shortfall -> consolidate lessons pass)

### Per-domain organization initiative
- [x] TASK-115: ship + fleet verify + handoff (v0.16.0, doctor 0 FAIL on knowledge-curation)

### Per-domain organization initiative
- [x] TASK-120: taxonomize decisions/ and lessons/ (SPEC-022 D-12) - applied; 52 moves, 0 errors, catalog untouched

### Per-domain organization initiative
- [x] TASK-120: taxonomize decisions/ and lessons/ (SPEC-022 D-12) - applied; 52 moves, 0 errors, catalog untouched

### Per-domain organization initiative
- [x] TASK-121: lessons load like everything else (D-14) - hot path 3,332/5,000, under cap for the first time

### Per-domain organization initiative
- [x] TASK-119: measurement empirically proven (runs 2-3: 12/12 recall, 0 hallucination, 0.0000 token error); D-11 binding active

## 2026-08-31

### GitHub issues from live v0.17 use (filed 2026-08-31)

- [x] Fix and test #14 - sync lists depth>0 folder children in the root index (ADR-021 D-01)
- [x] Fix and test #15 - make-domain refuses unit-internal paths
- [x] Fix and test #16 - fix-frontmatter cannot add `summary:` although validate warns on it
- [x] Fix and test #17 - `_sync_index` is append-only, never prunes relocated entries
- [x] Fix and test #18 - no link-preserving move for domain grouping in make-domain
- [x] Fix and test #19 - validate flags abbreviated bare-stem wikilinks that rules/wikilinks.md sanctions
- [x] Fix and test #20 - consolidate skill states a false premise that destroys information (Step 7)

## 2026-09-05

### PLAN-017 dsh host support - Wave 1 (approved 2026-09-05)

- [x] TASK-001: stand up a live dsh rig - install dsh, scratch dual-host project, record version + harness home ([[PLAN-017-dsh-host-support]])
- [x] TASK-002: hand-author the minimal Compass profile bundle; prove a vault write inside dsh fires compass sync
- [x] TASK-003: live probe - Stop-block contract, capture loop survival, SessionStart source literal
- [x] TASK-004: instruction-surface placement matrix - each host loads each instruction exactly once
- Pause point after Wave 1: human confirms manual verification before any Later wave elaborates.

### PLAN-017 dsh host support - Wave 2 (human ruling at the Wave 1 gate: every wave verifies suite-green plus live under both hosts)
- [x] TASK-014: PostToolUse matcher legal on both hosts - manifest, setup translation, merge_settings moved together
- [x] TASK-005: host seam - plugin.yaml roster, per-host _apply loop, generated .dsh/hooks.json; dual-host live bar passed

### PLAN-017 dsh host support - Wave 2 (human ruling at the Wave 1 gate: every wave verifies suite-green plus live under both hosts)
- [x] Wave 2 pause point confirmed; human: "feel free to go"
- [x] TASK-007: tool-name map, platform-resolved shell (pwsh on win32)
- [x] TASK-006: skill materializer - 32 skills in dsh dialect, catalog + load proven live
- [x] TASK-008: bundle generator - delegation to compass_debug proven live; relative configPath works

### PLAN-017 dsh host support - Wave 2 (human ruling at the Wave 1 gate: every wave verifies suite-green plus live under both hosts)

- [x] Wave 3 pause point confirmed; TASK-012 ruling delegated ("do what will be the best for all compass users")
- [x] TASK-010: rules folded into AGENTS.md managed section; dsh quotes them verbatim
- [x] TASK-009: dsh model column - delegation routed on deepseek-v4-pro live
- [x] TASK-011: host-aware doctor - materializations, skew, capture posture
- [x] TASK-012: host-aware capture worker - dsh headless completed a real extract pass, claude masked
- [x] TASK-013: dual-host acceptance - both CLIs drove the pipeline, validate 0 errors; PLAN-017 COMPLETE

### PLAN-017 Wave 5 - cold start (human: "I just start deepseek on the same folder and it should just work")

- [x] Global project-agnostic bundle under the harness home, auto-installed into every profile on apply - no manual dsh plugin add, ever
- [x] Per-project hooks file bakes absolute paths; the mount is inert in non-Compass folders (empty-folder boot clean)
- [x] Cold-start proven: fresh project + one apply -> one dsh session does write/sync, delegation, skills; claude -p works in the same project
- [x] Fourth unwidened matcher copy found in the update skill and fixed

### PLAN-017 Wave 6 - zero-decision (SPEC-006 D-05; the human's bar, verbatim in the spec)
- [x] TASK-015: automatic host detection - no roster question, no plugin.yaml field, no setup ask

### PLAN-017 Wave 6 - zero-decision (SPEC-006 D-05; the human's bar, verbatim in the spec)

- [x] TASK-016: dsh-first bootstrap - a project whose first session is dsh materializes itself
- [x] TASK-017: both-direction zero-decision acceptance on fresh projects

## 2026-09-13

### Research covers the whole spec (SPEC-023)
- [x] Rulings on [[research/pipeline/research-scope/REVIEW-spec-023-research-consolidation]] recorded as D-02, D-03, D-08, D-09.
- [x] [[PLAN-018-research-covers-the-whole-spec]] approved 2026-09-13.

### PLAN-018 Wave 1: research covers the whole spec
- [x] TASK-126: Let codebase research reach outside the repository - the same skill that documents this repo also fetches and reads a library's canonical source, matched to the installed version where the ecosystem allows it - complexity: M, depends_on: none, files: [plugin/skills/research-codebase/SKILL.md], decisions: [SPEC-023-research-covers-the-whole-spec/D-04, SPEC-023-research-covers-the-whole-spec/D-07]

### PLAN-018 Wave 1: research covers the whole spec
- [x] TASK-120: Ship the curated source list with a retriever apiece - a data file holding one entry per source the spec names as shipped, each carrying its coverage, its access route, its key requirement, whether it is reachable by script or only through a browser, and the retrieval call that actually fetches from it; plus the sources tested and found dead or closed, kept as a do-not-try record rather than dropped; and the parser that reads it - complexity: M, depends_on: none, files: [plugin/cli/sources.yaml, plugin/cli/sourceslib.py, plugin/cli/tests/test_sourceslib.py], decisions: [SPEC-023-research-covers-the-whole-spec/D-03, SPEC-023-research-covers-the-whole-spec/D-09]
- [x] TASK-122: Ship the methodology catalog as a skill - each methodology the research found, with its own steps, inputs, output, the question shape it fits, and the failure modes its own authors name, so an agent picks one and says which - complexity: M, depends_on: none, files: [plugin/skills/research-methods/SKILL.md], decisions: [SPEC-023-research-covers-the-whole-spec/D-06, SPEC-023-research-covers-the-whole-spec/D-03, SPEC-023-research-covers-the-whole-spec/D-09]

### PLAN-018 Wave 1: research covers the whole spec
- [x] TASK-123: Put the marks and the grade on the findings - amend the research document template so every finding carries its mechanical marks and records whether a grade was applied, and replace both copies of the four-approach list with a pointer at the catalog - complexity: S, depends_on: TASK-122, files: [plugin/skills/obsidian/SKILL.md], decisions: [SPEC-023-research-covers-the-whole-spec/D-09, SPEC-023-research-covers-the-whole-spec/D-03]

### PLAN-018 Wave 1: research covers the whole spec
- [x] TASK-121: Give the source list a command - `compass sources` prints the list, and `--check` judges a source by the response content type rather than its status code - complexity: M, depends_on: TASK-120, files: [plugin/cli/commands/sources.py, plugin/cli/maincli.py, plugin/cli/tests/test_sources.py], decisions: [SPEC-023-research-covers-the-whole-spec/D-03]
- [x] TASK-124: Turn the research entry point from a router into a scope derivation - it reads the whole spec, walks its sections into investigation axes, inserts the human's own questions ahead of everything, tells him what grading the run intends to apply and accepts his refusal, blocks on his reply, and enumerates what the session offers before any agent runs - complexity: M, depends_on: TASK-120, files: [plugin/skills/research/SKILL.md], decisions: [SPEC-023-research-covers-the-whole-spec/D-01, SPEC-023-research-covers-the-whole-spec/D-02, SPEC-023-research-covers-the-whole-spec/D-07, SPEC-023-research-covers-the-whole-spec/D-09], lessons: [LESSON-verify-wiring-by-call-site-grep]

### PLAN-018 Wave 1: research covers the whole spec
- [x] TASK-127: Rewrite the Research section of the shipped pipeline rules so the invariants hold wherever research runs, not only inside one skill - complexity: S, depends_on: TASK-123, TASK-124, files: [plugin/templates/rules/compass-pipeline.md], decisions: [SPEC-023-research-covers-the-whole-spec/D-01, SPEC-023-research-covers-the-whole-spec/D-02, SPEC-023-research-covers-the-whole-spec/D-05, SPEC-023-research-covers-the-whole-spec/D-09]

### PLAN-018 Wave 1: research covers the whole spec
- [x] TASK-125: Teach the researcher agent the whole-spec habit - it states the methodology it chose, marks and grades every finding under the disclosure the gate made, reads a library's own source rather than its documentation, uses what the session offers, and reports a gap it cannot close as a gap rather than filling it - complexity: M, depends_on: TASK-122, TASK-123, TASK-124, files: [plugin/templates/agents/researcher.md], decisions: [SPEC-023-research-covers-the-whole-spec/D-01, SPEC-023-research-covers-the-whole-spec/D-04, SPEC-023-research-covers-the-whole-spec/D-06, SPEC-023-research-covers-the-whole-spec/D-07, SPEC-023-research-covers-the-whole-spec/D-09], lessons: [LESSON-verify-wiring-by-call-site-grep]

### PLAN-018 Wave 1: research covers the whole spec

Plan: [[PLAN-018-research-covers-the-whole-spec]] (approved 2026-09-13). Pause after wave 1 for the human's manual checks.

- [x] TASK-128: Close the wave by making the changes real in this repo and stamping the release - refresh the local install from `plugin/`, bump the plugin version, and confirm the installed copy reports healthy - complexity: S, depends_on: TASK-120, TASK-121, TASK-122, TASK-123, TASK-124, TASK-125, TASK-126, TASK-127, files: [plugin/.claude-plugin/plugin.json]

## 2026-10-17

### PLAN-020: clone old sessions to harvest their lessons
- [x] TASK-140: The transcript reader and the central folder
- [x] TASK-141: `compass retention` and the doctor row

### PLAN-020: clone old sessions to harvest their lessons
- [x] TASK-142: `compass sessions list`, `show` and `record`
- [x] TASK-144: Setup offers longer session retention

### PLAN-020: clone old sessions to harvest their lessons
- [x] TASK-145: `/compass:clone-old` skill and version 0.27.0

### PLAN-020: clone old sessions to harvest their lessons
- [x] TASK-143: `compass clone`

## 2026-10-18

### PLAN-021 Wave 1: control loops
- [x] TASK-153: prototype - how do the turn and budget caps behave past one turn and across resume?

### PLAN-021 Wave 1: control loops
- [x] TASK-156: prototype - what does a fresh CI-style checkout of a Compass project run?

### PLAN-021 Wave 1: control loops
- [x] TASK-154: prototype - how accurate is an agent judging natural-language rules, against planted violations?

### PLAN-021 Wave 1: control loops
- [x] TASK-155: prototype - can an agent draft accurate ast-grep rules from natural-language rules?

### PLAN-021 Wave 1: control loops
- [x] TASK-147: `loops` becomes a vault artifact type
- [x] TASK-148: `looplib`: definition, state machine, state file, ledger and lock
- [x] TASK-149: `sensorlib`: result event, domain sensor, budget sums, change judgment

### PLAN-021 Wave 1: control loops
- [x] TASK-152: The fix loop tells a helpful cycle from a harmful one

### PLAN-021 Wave 1: control loops
- [x] TASK-147: `loops` becomes a vault artifact type
- [x] TASK-148: `looplib`: definition, state machine, state file, ledger and lock
- [x] TASK-149: `sensorlib`: result event, domain sensor, budget sums, change judgment
- [x] TASK-150: `compass loop` new, status, activate, pause, resume, review

### PLAN-021 Wave 1: control loops
- [x] TASK-147: `loops` becomes a vault artifact type
- [x] TASK-148: `looplib`: definition, state machine, state file, ledger and lock
- [x] TASK-149: `sensorlib`: result event, domain sensor, budget sums, change judgment
- [x] TASK-150: `compass loop` new, status, activate, pause, resume, review
- [x] TASK-151: `looprunner`: one iteration, the dry run and the dampener

### PLAN-021 Wave 1: control loops

Plan: [[PLAN-021-control-loops]].

- [x] TASK-157: Ship 0.28.0 and run a loop live in a scratch project

### PLAN-021 Wave 2: judge, schedule, ast-grep sensor, skill, release
- [x] TASK-158: Judge sensors: an agent reading plain-language rules reports voted findings beside the deterministic sensor, advisory only - complexity: L, depends_on: none
- [x] TASK-159: The schedule: `compass loop schedule` writes a GitHub Actions workflow that installs Compass with `compass self-update`, or prints the local-lane line - complexity: L, depends_on: none

## 2026-10-25

### PLAN-022: review documents in Obsidian
- [x] TASK-165: ship the Compass Review plugin with a test harness - complexity: M, depends_on: none

### PLAN-023: taxonomy review at spec creation
- [x] TASK-179: `compass placement` lists a spec's candidate parents, pairs and domains - complexity: M, depends_on: none
- [x] TASK-180: spec and specs run a taxonomy review and propose the deeper home - complexity: M, depends_on: none

### PLAN-023: taxonomy review at spec creation
- [x] TASK-181: refresh the install and bump the version - complexity: S, depends_on: TASK-179, TASK-180

### PLAN-023: taxonomy review at spec creation

Plan: [[PLAN-023-taxonomy-review-at-spec-creation]] (files and verification per task).

- [x] TASK-182: run the review on this vault's pending hints - complexity: M, depends_on: TASK-181

### PLAN-022: review documents in Obsidian
- [x] TASK-166: `compass review <file>` sends a review and waits for the verdict - complexity: M, depends_on: none
- [x] TASK-167: guard denies agent writes to a file under review - complexity: S, depends_on: TASK-166
- [x] TASK-178: generic review core; Obsidian becomes its first surface - complexity: M, depends_on: TASK-166, TASK-167, TASK-168

### PLAN-022: review documents in Obsidian
- [x] TASK-170: experiment: does a verdict land while a question is open - complexity: S, depends_on: TASK-166

### PLAN-022: review documents in Obsidian
- [x] TASK-185: the review bar follows the human through links and embeds; notes on other files - complexity: M, depends_on: none
- [x] TASK-186: `compass review` prints comments and edits; `--cancel` withdraws a request - complexity: S, depends_on: none
- [x] TASK-171: document gates go through review and ask nothing in the terminal - complexity: M, depends_on: TASK-186

### PLAN-022: review documents in Obsidian
- [x] TASK-187: the review moves into one side panel (layout B) - complexity: M, depends_on: none
- [x] TASK-188: `compass review` requires a commit and prints the git diff after the verdict - complexity: S, depends_on: none

## 2026-10-27

### PLAN-024: working in Compass is visual
- [x] TASK-189: Trial A, a plugin code block draws while editing

### PLAN-024: working in Compass is visual
- [x] TASK-194: Mockup: plain words

### PLAN-024: working in Compass is visual
- [x] TASK-196: Mockup: approval loop in the md editor, terminal as fallback - after: TASK-194

### PLAN-024: working in Compass is visual
- [x] TASK-195: Mockup: documents as read for approval - after: TASK-194

### PLAN-024: working in Compass is visual
- [x] TASK-193: Trial E, a canvas Compass rewrites - after: TASK-192

### [[PLAN-025-review-across-files-and-sessions]]
- [x] TASK-212: PLAN-024 TASK-206 points here

### [[PLAN-024-working-in-compass-is-visual]]
- [x] TASK-192: Trial D, reading a ledger

### [[PLAN-024-working-in-compass-is-visual]]

- [x] TASK-190: Trial B, Mermaid charts
- [x] TASK-191: Trial C, bundled Vega-Lite

### [[PLAN-025-review-across-files-and-sessions]]
- [x] TASK-210: Mockup: panel over several files

### [[PLAN-025-review-across-files-and-sessions]]
- [x] TASK-211: one review of several files

### [[PLAN-024-working-in-compass-is-visual]]
- [x] TASK-198: decisions read inside callouts
- [x] TASK-199: writing rules: forms, bytes, words

### [[PLAN-024-working-in-compass-is-visual]]
- [x] TASK-225: plain words in doctor, command list

### [[PLAN-024-working-in-compass-is-visual]]
- [x] TASK-201: approval loop in the editor, after 199

### [[PLAN-024-working-in-compass-is-visual]]

- [x] TASK-200: plain words in validate, hook lines

### [[PLAN-025-review-across-files-and-sessions]]
- [x] TASK-208: Live check: right window per project

### [[PLAN-024-working-in-compass-is-visual]]

- [x] TASK-226: taxonomy proposal and bulk vault fix reviewed in the editor - complexity: M, depends_on: none

### [[PLAN-025-review-across-files-and-sessions]]

- [x] TASK-209: Live check: whose writes are edits, after 208

### PLAN-025 Wave 2: the review panel across files and sessions
- [x] TASK-213: the panel as the approved mockup - complexity: L, depends_on: none
- [x] TASK-217: change report, full diff for the review's files only - complexity: M, depends_on: none

### PLAN-025 Wave 2: the review panel across files and sessions
- [x] TASK-214: only typed edits count - complexity: S, depends_on: TASK-213
- [x] TASK-215: each window steps aside on its own - complexity: S, depends_on: TASK-214
- [x] TASK-218: gates send several documents; release 0.30.0 - complexity: S, depends_on: TASK-213, TASK-214, TASK-215, TASK-217

## 2026-10-28

### PLAN-025 Wave 2: the review panel across files and sessions

Plan: [[PLAN-025-review-across-files-and-sessions]].

- [x] TASK-219: live acceptance, two projects - complexity: S, depends_on: TASK-218

### PLAN-025 Wave 3: VS Code, checked and drawn

Plan: [[PLAN-025-review-across-files-and-sessions]].

- [x] TASK-220: live check of VS Code and Cursor windows - complexity: S, depends_on: none
- [x] TASK-221: mockup of the review panel in VS Code - complexity: M, depends_on: none

### PLAN-025 Wave 4: the review in VS Code and Cursor
- [x] TASK-222: a project setting picks the review editor - complexity: S, depends_on: none

### PLAN-025 Wave 4: the review in VS Code and Cursor

Plan: [[PLAN-025-review-across-files-and-sessions]].

- [x] TASK-223: a VS Code surface, also serving Cursor - complexity: L, depends_on: none
- [x] TASK-224: live acceptance in VS Code and Cursor - complexity: S, depends_on: TASK-222, TASK-223

### PLAN-024 Wave 4: the plugin draws
- [x] TASK-202: A Compass view panel and the plan board - complexity: M
- [x] TASK-206: Spec and research cards in the view panel - complexity: M, depends_on: TASK-202
- [x] TASK-204: `compass canvas` writes the spec tree and `compass move` rewrites card paths - complexity: M

### PLAN-024 Wave 4: the plugin draws
- [x] TASK-227: What changed since a review - complexity: M, depends_on: TASK-206
- [x] TASK-228: Each spec's pipeline strip - complexity: S, depends_on: TASK-227

### PLAN-024 Wave 4: the plugin draws

Plan: [[PLAN-024-working-in-compass-is-visual]]. Approved; drawings live in a view panel.

- [x] TASK-203: A loop's charts - complexity: M, depends_on: TASK-228

### PLAN-024 Wave 5: views agents write, and a real plan
- [x] TASK-205: Live acceptance on the next plan Compass writes - complexity: M, depends_on: TASK-207

### PLAN-024 Wave 5: views agents write, and a real plan

Plan: [[PLAN-024-working-in-compass-is-visual]].

- [x] TASK-207: A view an agent writes, named by `view:` and kept under `views/` - complexity: M

### PLAN-026 Stage 1: local additions tell the truth
- [x] TASK-229: `compass overlay` knows four states per addition, and `--apply` replaces an out-of-date block - complexity: M
- [x] TASK-230: The doctor row reads the four states - complexity: S, depends_on: TASK-229
- [x] TASK-231: The update notice names what it re-applied - complexity: S, depends_on: TASK-229

### PLAN-026 Stage 1: local additions tell the truth

Plan: [[PLAN-026-local-additions-tell-the-truth]].

- [x] TASK-232: dsh gets local additions - complexity: M, depends_on: TASK-231
- [x] TASK-233: Release build and offline round-trip - complexity: S, depends_on: TASK-230, TASK-232

### PLAN-026 Stage 2: the release from GitHub, and old hand edits
- [x] TASK-234: Push to GitHub and update a scratch project from it - complexity: S, depends_on: TASK-233

## 2026-10-29

### PLAN-026 Stage 2: the release from GitHub, and old hand edits

Plan: [[PLAN-026-local-additions-tell-the-truth]].

- [x] TASK-235: Keep old hand edits: save a hand-edited file before update replaces it, and `compass overlay --extract` - complexity: M, depends_on: TASK-234

### PLAN-022: review documents in Obsidian

Plan: [[PLAN-022-review-in-obsidian]] (files and verification per task).

- [x] TASK-168: setup/update install the plugin; doctor walks the human through enabling it - complexity: M, depends_on: TASK-165
- [x] TASK-169: review inbox and lessons table as Bases - complexity: S, depends_on: none

### PLAN-027: every choice is a numbered list

Plan: [[PLAN-027-numbered-choices]].

- [x] TASK-237: Number every choice in the pipeline rules - complexity: S, depends_on: none
- [x] TASK-238: The guide skill asks its closing questions through the rule - complexity: S, depends_on: TASK-237
- [x] TASK-239: Install the change here and release 0.34.2 - complexity: S, depends_on: TASK-237, TASK-238

## 2026-11-01

### Bug: a review waits forever when its editor add-on is missing

- [x] TASK-240: `compass review` checks the review editor's add-on (VS Code and Cursor extension, Obsidian plugin) is installed and current before sending, installs it when it is not, and stops waiting with `not configured:` when no editor confirms the request within 60 s - complexity: M
- [x] TASK-242: An updated review add-on takes effect in an editor that is already open: the Obsidian plugin reloads itself keeping unsent notes, VS Code and Cursor offer a Reload button - complexity: S, depends_on: TASK-240

### PLAN-021 Wave 2: judge, schedule, ast-grep sensor, skill, release
- [x] TASK-241: The context sensor counts all of Compass's shipped text, each source weighted by how often real sessions load it (`compass loop usage-scan` writes project-free counts to `~/.compass/usage/`) - complexity: M, depends_on: TASK-236

### Bug: a review of several documents has one verdict for all

- [x] TASK-243: Each document in a several-file review gets its own Approve or Needs changes, and `compass review` prints each file's verdict - complexity: M, depends_on: TASK-242

### PLAN-021 Wave 2: judge, schedule, ast-grep sensor, skill, release
- [x] TASK-236: A loop on this repository shrinks the context Compass adds to every session - complexity: L, depends_on: TASK-158, TASK-159

### PLAN-028 Wave 1: the pilot
- [x] TASK-245: Sandbox - complexity: L, depends_on: none

### PLAN-028 Wave 1: the pilot
- [x] TASK-244: You log the sandbox config into your Claude subscription - complexity: S, depends_on: none
- [x] TASK-246: The session driver and the simulated human - complexity: L, depends_on: TASK-245
- [x] TASK-247: Topics - complexity: L, depends_on: TASK-245

## 2026-11-19

### PLAN-030 Stage 1: ideas keep their status
- [x] TASK-272: Record what `UserPromptSubmit` hands a command on this machine - complexity: S, depends_on: none
- [x] TASK-273: Topic folders keep their scope text on undo, and can be renamed - complexity: M, depends_on: none
- [x] TASK-274: Ideas are a numbered artifact type - complexity: S, depends_on: none

### PLAN-031 Wave 1: prove screenplays on real editors
- [x] TASK-285: Bundle Fountain 0.34.3 with its license - complexity: S, depends_on: none
- [x] TASK-286: The live-check kit: a scratch vault, test scripts and fingerprints - complexity: M, depends_on: TASK-285

### PLAN-030 Stage 1: ideas keep their status
- [x] TASK-275: The idea record and `compass idea add|status|find` - complexity: M, depends_on: TASK-274

### PLAN-030 Stage 1: ideas keep their status
- [x] TASK-276: `compass idea import <file>` reads a hand-made table grouped by category headings - complexity: M, depends_on: TASK-273, TASK-275

### PLAN-030 Stage 1: ideas keep their status
- [x] TASK-277: sync lists ideas and moves status when a document names one - complexity: M, depends_on: TASK-275

### PLAN-030 Stage 1: ideas keep their status
- [x] TASK-278: Schema, the Bases view, and the lookup rule - complexity: M, depends_on: TASK-275, TASK-277

### PLAN-030 Stage 1: ideas keep their status

Plan: [[PLAN-030-ideas-keep-their-status]]; each task's full text, files and checks are there.

- [x] TASK-279: Live check of stage 1 on this repo - complexity: S, depends_on: TASK-276, TASK-278
- [x] TASK-280: Release 0.36.0 - complexity: S, depends_on: TASK-279

## 2026-11-21

### PLAN-034 Wave 1: checking cost follows task and model
- [x] TASK-342: ADR recording ruling 1: a task-difficulty class assigned by judgment under a written rubric and recorded by the harness is allowed under... - complexity: S, depends_on: none
- [x] TASK-343: Variant arms and the build's model, repo-local in `bench/overhead/` - complexity: L, depends_on: none
- [x] TASK-344: A noninferiority guard in `compare.py` - complexity: S, depends_on: TASK-343
- [x] TASK-345: The builder's review attributed - complexity: S, depends_on: none
- [x] TASK-346: Every checking spawn recorded, shipped in `plugin/` - complexity: M, depends_on: none
- [x] TASK-347: The letter parsed and the stations report, shipped in `plugin/` - complexity: M, depends_on: TASK-346
- [x] TASK-349: The bench reads the station record - complexity: S, depends_on: TASK-343, TASK-346

## 2026-11-22

### PLAN-033 Wave 1: compaction keeps the session state
- [x] TASK-336: Pilot on recorded compactions - complexity: S, depends_on: TASK-335

### PLAN-032 Wave 1: consolidation grounded in sources
- [x] TASK-301: Register `drift` and `lesson-check` in `COMMAND_SPECS` with one-line help each; handlers arrive in TASK-305 and TASK-306 and report... - complexity: S, depends_on: none
- [x] TASK-302: Sync refreshes existing catalog rows from their lesson files: `status`, `category`, `area`, `tags`, `score` and `escalated` are... - complexity: M, depends_on: none
- [x] TASK-303: `driftlib.py` code-reference classifier - complexity: M, depends_on: none
- [x] TASK-304: Add the text checks to `driftlib.py`: each `[[link]] - desc` line in every `index.md` (parsed with sync's `ENTRY_PATTERN`) against its... - complexity: S, depends_on: TASK-303
- [x] TASK-305: `compass drift` command - complexity: M, depends_on: TASK-301, TASK-304
- [x] TASK-306: `compass lesson-check <lesson> [--base REV]` mechanical admission check, base default `HEAD` - complexity: M, depends_on: TASK-301, TASK-305
- [x] TASK-307: Skills edit lessons by delta - complexity: M, depends_on: TASK-302, TASK-306
- [x] TASK-308: Seeded-staleness probe for the script half ([[AXIS-5-gap-pass]] f4-f5) - complexity: M, depends_on: TASK-305

### PLAN-033 Wave 1: compaction keeps the session state

Plan: [[PLAN-033-compaction-keeps-the-session-state]]; each task's full text, files and checks are there.

- [x] TASK-330: Transcript readers for the session state - complexity: M, depends_on: none
- [x] TASK-331: `compass session-state` prints the state block - complexity: M, depends_on: TASK-330
- [x] TASK-332: Register the compaction hooks - complexity: S, depends_on: TASK-331
- [x] TASK-333: The handoff takes its mechanical sections from the command - complexity: S, depends_on: TASK-331
- [x] TASK-334: Live compaction trial in this repo - complexity: S, depends_on: TASK-332, TASK-333
- [x] TASK-335: Probe runner in `bench/overhead` - complexity: M, depends_on: none

### PLAN-036 Wave 1: verification beyond test-pass
- [x] TASK-400: `compass requirements <spec>` lists a spec's requirements - complexity: M, depends_on: none
- [x] TASK-401: `compass reach --report <file> --diff <range> [--repo <dir>]` intersects a coverage report with a diff - complexity: L, depends_on: none
- [x] TASK-402: `compass ablate TASK-NNN --cmd "<test command with {tests}>" [--refactor] [--merge <sha>]` checks that the task's tests depend on its code - complexity: L, depends_on: none
- [x] TASK-403: `compass evidence run --task TASK-NNN --check <slug> -- <command...>` keeps a check rerunnable; `compass evidence rerun <record>` reruns... - complexity: M, depends_on: none
- [x] TASK-405: Model family - complexity: S, depends_on: none
- [x] TASK-404: Register the commands: four `COMMAND_SPECS` lines in `plugin/cli/maincli.py` for `requirements`, `reach`, `ablate` and `evidence`, in... - complexity: S, depends_on: TASK-400, TASK-401, TASK-402, TASK-403, TASK-405
- [x] TASK-407: The entry point is named in the plan, and research reports name their model - complexity: S, depends_on: none
- [x] TASK-406: Validator steps 4h, 4i and 4j in `plugin/templates/agents/validator.md`, each per task, each run through `compass evidence run --task... - complexity: M, depends_on: TASK-404, TASK-407
- [x] TASK-408: The builder's review adds correctness against the spec - complexity: S, depends_on: TASK-404
- [x] TASK-409: The build loop takes the validator's new FAILs - complexity: M, depends_on: TASK-404
- [x] TASK-410: The reviewer matrix records model family - complexity: S, depends_on: TASK-404, TASK-407

### PLAN-032 Wave 1: consolidation grounded in sources

Plan: [[PLAN-032-consolidation-grounded-in-sources]]; each task's full text, files and checks are there.

- [x] TASK-309: Ship Wave 1: bump `plugin/.claude-plugin/plugin.json` minor version and copy the changed `plugin/` files (both new command modules,... - complexity: S, depends_on: TASK-307, TASK-308

### PLAN-034 Wave 1: checking cost follows task and model
- [x] TASK-348: Release and local refresh: bump `plugin/.claude-plugin/plugin.json` to the next minor, run `python plugin/cli/compass self-update... - complexity: S, depends_on: TASK-346, TASK-347

### PLAN-035 Wave 1: prompt cache as a design input

Plan: [[PLAN-035-prompt-cache-is-a-design-input]]; each task's full text, files and checks are there.

- [x] TASK-420: Cache readers over host transcripts, in a new `plugin/cli/cachelib.py`, standard library only, read-only, never raising on a malformed... - complexity: M, depends_on: none
- [x] TASK-421: `compass cache [--all-compass] [--days N] [--json] [--save [FILE]] [--compare FILE]` in `plugin/cli/commands/cache.py`, registered in... - complexity: M, depends_on: TASK-420
- [x] TASK-422: Ship Wave 1 to this repo: bump the minor version in `plugin/.claude-plugin/plugin.json` from its value at merge, and copy `cachelib.py`,... - complexity: S, depends_on: TASK-421
- [x] TASK-423: Record the baseline - complexity: S, depends_on: TASK-421

### PLAN-036 Wave 1: verification beyond test-pass
- [x] TASK-411: Release and local refresh: bump `plugin/.claude-plugin/plugin.json` to the next minor, run `python plugin/cli/compass self-update... - complexity: S, depends_on: TASK-406, TASK-408, TASK-409, TASK-410

### PLAN-032 Wave 2: the scan runs itself and fixes what git proves
- [x] TASK-321: Ship Wave 2 (release: push only on the human's word): version bump and `self-update --force` - complexity: S, depends_on: TASK-309, TASK-311, TASK-312

### PLAN-035 Wave 2: the cached start stays stable

Plan: [[PLAN-035-prompt-cache-is-a-design-input]]; the task's full text, files and checks are there.

- [x] TASK-427: Tests pin that every non-compaction SessionStart command prints nothing on a no-op run, and that no new one joins unproven - complexity: S, depends_on: none

### PLAN-032 Wave 2: the scan runs itself and fixes what git proves

Plan: [[PLAN-032-consolidation-grounded-in-sources]]; each task's full text, files and checks are there.

- [x] TASK-310: ADR: the drift recheck runs outside consolidation's no-cadence rule; host, run gate, report dedupe and auto-fix boundary - complexity: S, depends_on: none
- [x] TASK-312: `compass drift --apply` rewrites git-proven refs and target-newer index lines; net-zero shifts become `unchanged` - complexity: M, depends_on: none
- [x] TASK-311: The scan runs itself from the `SessionStart` hook, detached and gated on HEAD; report dedupe; doctor row - complexity: L, depends_on: TASK-310, TASK-312

### PLAN-036 Wave 2: authored ids, red kinds, reach runs the entry point

Plan: [[PLAN-036-verification-beyond-test-pass]]; each task's full text, files and checks are there.

- [x] TASK-414: Requirement ids written at spec time - complexity: M, depends_on: TASK-400
- [x] TASK-415: The checkpoint keeps the kind of each red, and `compass ablate` names a test whose only red was a collection error as unproven - complexity: M, depends_on: TASK-402
- [x] TASK-416: `compass reach --run "<command>" --lang python|node` produces the coverage report itself, then intersects it as `--report` does - complexity: L, depends_on: TASK-401, TASK-406

### PLAN-033 Wave 2: the mechanical block as a probe arm, and the arm comparison
- [x] TASK-337: `session-state` renders the state as it stood at a compaction boundary - complexity: M, depends_on: none
- [x] TASK-432: Probe grading takes the pilot's three lessons, and the report gains paired intervals - complexity: M, depends_on: none
- [x] TASK-433: The probe gains `mechanical` and `compass` arms - complexity: M, depends_on: TASK-337, TASK-432

## 2026-11-23

### PLAN-033 Wave 2: the mechanical block as a probe arm, and the arm comparison

Plan: [[PLAN-033-compaction-keeps-the-session-state]]; each task's full text, files and checks are there. TASK-339 runs headless model sessions and waits for the human's go.

- [x] TASK-339: The arm comparison on every recorded compaction (needs the human's go) - complexity: S, depends_on: TASK-433

### PLAN-033 Wave 3: the revised block and the reference arms

Plan: [[PLAN-033-compaction-keeps-the-session-state]]; each task's full text, files and checks are there. The human approved the subscription runs of TASK-435, TASK-434 and TASK-338 with the arm comparison.

- [x] TASK-341: The state block always lists the edited files - complexity: M, depends_on: none
- [x] TASK-435: Rerun the block arms on every point with the revised block - complexity: S, depends_on: TASK-341
- [x] TASK-436: Prototype: does a session rebuilt at a compaction point load headless - complexity: S, depends_on: none
- [x] TASK-434: The probe gains a `before` arm, the KPI's reference - complexity: M, depends_on: TASK-436
- [x] TASK-338: The probe gains a `handoff` arm - complexity: M, depends_on: TASK-434

### PLAN-033 Wave 4: the task in progress and the judge
- [x] TASK-437: The state block names the task in progress - complexity: S, depends_on: TASK-341
- [x] TASK-340: A judge for the free-text probes, with a hand-graded agreement sample - complexity: M, depends_on: TASK-437

## 2026-11-24

### PLAN-033 Wave 5: the summary names the task in progress

Plan: [[PLAN-033-compaction-keeps-the-session-state]]; each task's full text, files and checks are there. The human approved this wave and its subscription runs on 2026-11-24.

- [x] TASK-438: The PreCompact instructions name the task in progress - complexity: S, depends_on: TASK-437
- [x] TASK-439: The probe gains two re-compaction arms, `recompact-task` and its control `recompact` - complexity: M, depends_on: TASK-438
- [x] TASK-440: Run both arms on every point; results on the reference-arms page - complexity: S, depends_on: TASK-439

### PLAN-036 Wave 1: verification beyond test-pass

Plan: [[PLAN-036-verification-beyond-test-pass]]; each task's full text, files and checks are there.

- [x] TASK-412: The planted-defect probe, the spec's KPI. `bench/verification/planted.py` builds a throwaway Python project in a temp folder with its... - complexity: M, depends_on: TASK-411

### PLAN-036 Wave 3: the probe on Node, evidence on Windows, release
- [x] TASK-413: 4j's split kept: the probe showed no miss and no false alarm - complexity: S, depends_on: TASK-412
- [x] TASK-441: `compass evidence run` starts a relative forward-slash path on Windows - complexity: S, depends_on: none
- [x] TASK-418: A second planted-defect probe on a Node project - complexity: L, depends_on: TASK-412

## 2026-11-26

### PLAN-034 Wave 1: checking cost follows task and model

Plan: [[PLAN-034-checking-cost-follows-task-and-model]]; each task's full text, files and checks are there.

- [x] TASK-350: Letter repeatability, measured - complexity: M, depends_on: none
- [x] TASK-351: Two smoke builds on the subscription, one at a time - complexity: S, depends_on: TASK-343, TASK-346, TASK-349
- [x] TASK-352: The per-part spread pilot - complexity: M, depends_on: TASK-344, TASK-345, TASK-351

### PLAN-036 Wave 3: the probe on Node, evidence on Windows, release

Plan: [[PLAN-036-verification-beyond-test-pass]]; each task's full text, files and checks are there.

- [x] TASK-419: Release of the later wave and local refresh - complexity: S, depends_on: TASK-441, TASK-418

### PLAN-034 Wave 3: the station ablation by planted defects
- [x] TASK-353: Station ablation by planted defects - complexity: L, depends_on: TASK-352

## 2026-11-27

### PLAN-031 Wave 1: prove screenplays on real editors

Plan: [[PLAN-031-screenplays-in-the-vault]]; each task's full text, files and checks are there.

- [x] TASK-287: Live check 1, round-trip hashes - complexity: S, depends_on: TASK-286
- [x] TASK-288: Live check 2, links on the current Obsidian build - complexity: S, depends_on: TASK-286
- [x] TASK-289: Live check 3, an agent's edit reloads in both editors - complexity: S, depends_on: TASK-286
- [x] TASK-290: Live check 4, install the way Compass will - complexity: S, depends_on: TASK-286
- [x] TASK-291: Live check 5, the two previews side by side - complexity: S, depends_on: TASK-286

### PLAN-020: clone old sessions to harvest their lessons

Plan: [[PLAN-020-clone-old-sessions]].

- [x] TASK-146: Live acceptance on this repo

### PLAN-018 Wave 2: prove the stop rule, exercise the list, close the autopilot gap

Plan: [[PLAN-018-research-covers-the-whole-spec]]. Wave 1 shipped as v0.24.0 on 2026-09-14; its manual checks await the human. Wave 2 starts on his word.

- [x] TASK-129: Run the completeness scorer on a real spec and research
- [x] TASK-131: Exercise every shipped retriever against its live source
- [x] TASK-135: Autopilot research calls the research entry point

### PLAN-021 Wave 2: judge, schedule, ast-grep sensor, skill, release

Plan: [[PLAN-021-control-loops]].

- [x] TASK-161: The ast-grep sensor adapter, pinned to saved scan output - complexity: M, depends_on: TASK-158, TASK-159, TASK-236
- [x] TASK-160: `/compass:control-loop`: guided creation through steps 0 to 7 - complexity: M, depends_on: TASK-158, TASK-159, TASK-161
- [x] TASK-162: The Maya recipe on the local lane, marked untested on this machine - complexity: S, depends_on: TASK-160
- [x] TASK-163: Teach the vault conventions about loops and ship the next minor release - complexity: M, depends_on: TASK-158, TASK-159, TASK-160, TASK-161, TASK-162, TASK-236

## 2026-11-28

### PLAN-018 Wave 3: how a run detects its own gap

Plan: [[PLAN-018-research-covers-the-whole-spec]].

- [x] TASK-130: The reviewer's spec coverage table checks every Need and Decision against a finding; an empty row is a gap

### PLAN-031 pause point: the human confirms the live checks

Plan: [[PLAN-031-screenplays-in-the-vault]]. Checks 1 to 5 passed and sit in [[RESEARCH-screenplays-in-the-vault#Live check results]]; the Later tasks are detailed once the human confirms them.

- [x] The human confirms the five live check results.

## 2026-12-01

### PLAN-019: stop and suggest a handoff at 80% context

Plan: [[PLAN-019-stop-at-80-percent-context]]. TASK-137 and TASK-138 shipped as v0.26.0.

- [x] TASK-139: Live acceptance in an interactive Claude Code session - the human watches the stop and the handoff (`COMPASS_CONTEXT_THRESHOLD` lowers the line). Accepted through everyday use: the human files a bug if the stop misbehaves (2026-12-01).

### PLAN-033 Wave 4: the task in progress and the judge

Plan: [[PLAN-033-compaction-keeps-the-session-state]]; each task's full text, files and checks are there. The human approved the subscription runs with the arm comparison.

- [x] The judge's 40-answer grading sheet is graded by ChatGPT and Kimi in place of the human (his choice, 2026-12-01); each agrees with the judge on 37, recorded in [[RESEARCH-probe-reference-arms]].
