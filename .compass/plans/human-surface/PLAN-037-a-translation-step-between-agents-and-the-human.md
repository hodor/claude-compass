---
title: "A Translation Step Between Agents and the Human"
type: plan
status: draft
confidence: medium
area: methodology
tags: [human-surface, documents, communication, tokens, jargon, measurement]
created: 2026-11-28
updated: 2026-11-28
git_branch: "master"
git_commit: "0cc499f"
author: "planner"
depends_on: ["[[specs/human-surface/SPEC-031-working-in-compass-is-visual/SPEC-035-a-translation-step-between-agents-and-the-human]]", "[[research/human-surface/RESEARCH-translation-step]]"]
summary: "measure detector accuracy and lost meaning before delivery changes; then prove delivery and agent cost, translate each human surface, and verify zero unexplained terms without losing information or review controls"
---

# A Translation Step Between Agents and the Human

```mermaid
flowchart TD
  subgraph S1["Stage 1: measure before changing delivery"]
    A["Check whether the detector finds<br/>unexplained terms and misses any"]
    B["Compare approved documents<br/>with their plain versions"]
    A --> C["You confirm the measurements"]
    B --> C
  end
  C --> S2["Stage 2: prove delivery paths<br/>and compare agent cost and errors"]
  S2 --> S3["Stage 3: translate messages,<br/>questions, documents and displays"]
  S3 --> S4["Stage 4: verify every surface<br/>and prepare release"]
```

> [!IMPORTANT]
> You decide: approve the two measurements and their checks in Stage 1, followed by the later stages' intended scope? Approval binds preservation of meaning, stored information, editing and review controls, and the zero unexplained-term bar. The sample sizes marked [guess] are proposed trial sizes. Delivery mechanisms and agent formats are selected from observed results; a loss of functionality requires a separate decision naming the loss. Publishing remains a separate approval.

## Goal

Give the human clear words at every point Compass communicates, while agents keep an efficient working form. This implements [[specs/human-surface/SPEC-031-working-in-compass-is-visual/SPEC-035-a-translation-step-between-agents-and-the-human|A Translation Step Between Agents and the Human (SPEC-035)]], the spec (what we need), using [[research/human-surface/RESEARCH-translation-step|A Translation Step Between Agents and the Human: Findings]]. The research establishes exposure routes, but leaves detector accuracy, local loss of meaning and downstream errors unmeasured.

## The stages

**Stage 1 measures trustworthiness.** Grade what the detector flags and what it misses, then compare approved Compass documents with generated plain versions. These two measurements can run independently. The stage ends when the human confirms the grading and the account of lost meaning. No delivery or storage change ships from this stage.

**Stage 2 proves the choices.** Use those grades to correct the detector and reserve fresh examples for evaluation. Exercise possible delivery steps on the supported tools and compare agent formats using the same information and downstream tasks. The stage ends with measured reach, failure behavior, errors, cost and delay, plus a selected approach that preserves existing capabilities.

**Stage 3 connects the translation step.** Carry the proven approach into instructions, reports, questions, command results and review displays. Keep the source of each edit and approval identifiable. The stage ends with integrated checks and the human's confirmation of the visible behavior.

**Stage 4 checks delivery as used.** Inspect new messages and documents in the real interfaces, including errors and fallback paths, and repeat the meaning and cost comparisons. Completion requires the human's acceptance of those checks. Release preparation follows; publication needs its own approval.

## Current state

Verified against the commit in this document's properties:

| Existing part | What the plan must address |
|---|---|
| Detector, `bench/translation/detector.py:15` | Its root resolves to the repository, and `--self-test` passes its 28 checks. |
| Identifier checks and stored grades, `bench/translation/detector.py:122` and `:392` | Explained task and decision identifiers are still flagged. The audit reuses provisional grades for one fingerprint; it does not grade new text or find missed leaks. |
| Agent format trial, `bench/translation/token_trial.py:15` | Counts tokens for three records; it has no downstream error check. One compressed variant drops fields. |
| Word rules and report template, `plugin/skills/obsidian/documents.md:40` and `plugin/skills/build/SKILL.md:95` | Existing plain-word rules coexist with identifier-first report instructions. |
| Review requests, `plugin/cli/reviewlib.py:397` | Files and commits identify what the human reviews. Edits, separate document answers and revised answers already work. |
| Task display, `plugin/obsidian/compass-review/main.js:3259` | Task and dependency identifiers, stage labels and status words reach the table directly. |
| Diagnostic sentences, `plugin/cli/commands/validate.py:510` | Known codes have explanations; an unknown finding retains its original text. |

## Prerequisites and boundaries

- The source spec is approved and its research is complete. Preserve the research's evidence limits when adding local results.
- Use source versions fixed by commit or content hash. Record unavailable items explicitly. A missing source, missing grade or inaccessible interface cannot count as a successful check.
- Preserve full source information, exact commands and program-read fields. A shorter form must retain requirements, conditions, uncertainty, evidence and traceable identifiers. Historical documents keep their original content.
- Preserve review editing, comments, per-document answers, revised answers, changes shown since the reviewed commit, cancellation, and terminal fallback. Obsidian, VS Code and Cursor are existing review editors; tool-specific delivery must also account for Claude Code and DeepSeek Harness (dsh), the tools running the agents.
- Keep private text and source-location manifests in `.compass/tmp/translation/`. Commit only anonymized aggregates and synthetic fixtures. The measurements need full context locally; the report needs no home paths, session identifiers or private project names.
- Stage 1 uses Python's standard library. Agent token trials use the existing environment at `bench/.venv/`; verify its tokenizer and the actual model usage records when Stage 2 is detailed.
- This work changes communication and its measurement. It does not replace review editors, rewrite archived evidence, remove supported tools or reduce error recovery.

## Desired End State

- Every human-facing route has an exercised translation step: interim and final chat, question text and choices, task and build reports, review documents and their rendered or embedded content, and command output shown to the human.
- Titles or plain explanations accompany identifiers and house terms where they appear. Original commands, links and identifiers remain usable.
- Agent storage and exchanges use the least costly tested form that retains the same information and meets downstream correctness checks. Count translation, repeated loading, retries and added instructions in total cost.
- Delivered samples contain zero confirmed unexplained identifiers or house terms and no unresolved meaning changes. Report sample size, missed-leak estimates and untested routes alongside the result; a finite sample does not prove all future messages are clear.

## Outcome coverage

| Required outcome | Work carrying it | Completion evidence |
|---|---|---|
| Clear communication through translation (O-01) | Meaning trial (TASK-443), delivery proof (TASK-446), shared rules and reports (TASK-448, TASK-449), command explanations (TASK-450), review binding and displays (TASK-451, TASK-452, TASK-453), live acceptance (TASK-455) | Every listed route exercised before the human reads it; source-to-version comparison and edit/approval checks pass. |
| Efficient agent storage and communication (O-02) | Same-information cost and error comparison (TASK-447), measured agent-format adoption (TASK-454), live acceptance (TASK-455) | Equal information, downstream answers and recovery behavior preserved; measured total tokens, calls and delay compared with the existing form. |
| Zero unexplained identifiers or house terms (O-03) | Graded detector sample (TASK-442), measurement report (TASK-444), detector correction (TASK-445), all delivery work (TASK-448 through TASK-453), live acceptance (TASK-455) | Corrected detector and independent full-context audit agree on zero confirmed leaks in delivered acceptance samples; unavailable routes remain explicit gaps. |

The source has outcomes but no numbered decisions. The decision checker therefore cannot establish outcome coverage; the table above carries all three outcomes.

## Phases

### Wave 1 (detailed): Stage 1, measure accuracy and lost meaning

#### Measure detector accuracy on text graded in context

- [ ] TASK-442: Measure detector accuracy on flagged and unflagged text - complexity: L, depends_on: none, files: [bench/translation/detector.py, bench/translation/test_detector.py, .compass/research/human-surface/translation-step-notes/questions-1-and-6.md], lessons: [LESSON-adversarial-plan-review-before-build, LESSON-blind-the-author-in-self-validation]
  - Accept explicit source locations. Preserve the original counting rules as the baseline. Add `--sample-out <file>` to export context and `--grades <file>` to score imported grades against that sample; keep the earlier aggregate and provisional grades identifiable. `bench/translation/test_detector.py` is a new file beside the existing detector.
  - Define a leak as a visible identifier or house term lacking its plain explanation in the displayed context. Grade explained identifiers, ordinary word uses, command/code spans, titles, diagrams and embedded text explicitly; hiding a span from the counter is not translation. Count affected messages/documents as well as occurrences and words.
  - Draw a reproducible sample from a fixed corpus, split by surface and by flagged/unflagged text. Proposed size [guess]: 120 text units, 20 each for chat, questions, task/build reports, review source documents, rendered/embedded views and displayed command results, with 10 flagged and 10 unflagged in each group where available. Keep random selection, source hashes and group population counts. Report shortages; use synthetic cases separately for missing routes.
  - Two reviewer agents independently grade every unit from full context without detector labels. Neither implements the detector or sees the provisional grades; verify their briefs and loaded context preserve that separation. The human adjudicates disagreements and checks a proposed 12 randomly selected agreements [guess], two per surface, expanding that check if labels change. Enumerate all true leak spans, including those the detector missed. Report correct flags, false alarms, missed leaks, reviewer agreement and uncertainty by group. Any overall estimate must account for the unequal sampling fractions. Keep ambiguous grades unresolved until adjudicated.
  - Automated verification: `python bench/translation/detector.py --self-test` and `python -m unittest discover -s bench/translation -p test_detector.py` pass. Tests exercise execution from another working directory, changed corpus fingerprints, deterministic selection, empty groups, explained identifiers, unflagged leaks, duplicate/missing grades, weighted estimates and unchanged source hashes. Scoring exits nonzero on incomplete or mismatched grades.
  - Manual verification: the human confirms the rubric, reviews every disagreement and the selected agreements with full context, and confirms that missing surfaces and missed leaks appear in the report. Historical detector counts remain candidate counts.
  - Entry point: `python bench/translation/detector.py --audit`. Extend this existing entry point with documented sample/grade inputs; it must report the absence of new grades without reusing the provisional sample as fresh evidence.

#### Compare approved documents with their plain versions

- [ ] TASK-443: Measure what a plain version loses or changes - complexity: L, depends_on: none, files: [bench/translation/meaning_trial.py, bench/translation/test_meaning_trial.py, .compass/research/human-surface/translation-step-notes/question-3.md], lessons: [LESSON-human-practice-rationing-assumes-human-scarcity, LESSON-walkthroughs-in-the-humans-words, LESSON-blind-the-author-in-self-validation]
  - Add the two named Python files as measurement tools. Sample approved Compass source versions, verifying approval at the selected revision. Proposed size [guess]: six documents, two specs, two plans and two decision records, including conditions, numeric limits, uncertainty, dependencies and review decisions. If a category is unavailable, report it and replace it only with the human's agreement.
  - Before generating text, have an independent reviewer agent mark the source facts a reader needs to decide, with exact source spans. The human confirms that list. A separate agent generates one plain version per source with the existing word rules in `plugin/skills/obsidian/documents.md`; preserve the original bytes. Record the model, prompt, source hash, usage and elapsed time. Counterbalance source-first and version-first reading to reduce order effects.
  - Two reviewer agents who did not generate the versions compare each version with its full source and fact list. Mark retained, omitted, changed, unsupported and uncertain content, plus whether the reader would make the same decision. The human resolves disagreements. Keep numeric details, caveats, negations, dependencies and links individually traceable. Record readability separately from fidelity.
  - Automated verification: `python -m unittest discover -s bench/translation -p test_meaning_trial.py` passes. The trial's `score` command rejects changed source hashes, missing fact grades and mismatched versions; synthetic grades for a dropped condition, inverted negation, changed number and unsupported claim produce distinct failures. An unchanged version is a passing control. Every reported total traces to a graded element; automation validates records, not semantic truth.
  - Manual verification: the human compares all six source/version pairs and confirms the loss inventory and decision impact. Record any loss as a measurement result. Shipping a candidate later requires correcting each confirmed loss and passing on fresh documents.
  - Entry point: new command `python bench/translation/meaning_trial.py prepare --out .compass/tmp/translation/meaning`; `score` reads the corresponding versions and grades. Document the remaining arguments in `--help`.

#### Turn the measurements into the next stage's constraints

- [ ] TASK-444: Record the measured limits and the checks delivery must pass - complexity: S, depends_on: TASK-442, TASK-443, files: [.compass/research/human-surface/RESEARCH-translation-step.md], lessons: [LESSON-adversarial-plan-review-before-build]
  - Append the local results with links to the two measurement notes, corpus bounds, uncertainty, disagreements and unavailable surfaces. Preserve earlier evidence. State the detector changes and meaning-preservation checks the results require; record observed translation calls, tokens and delay without treating them as a production estimate.
  - Automated verification: rerun the detector's imported-grade audit and the meaning trial's `score` command, then `python plugin/cli/compass coverage .compass/plans/human-surface/PLAN-037-a-translation-step-between-agents-and-the-human.md`. Compare every report total to the scored aggregates and check new links and properties. Missing measurements prevent this task from closing.
  - Manual verification: the human confirms that the report describes the samples and failures accurately. Confirm the readiness to detail Stage 2; a request to accept meaning loss or a smaller supported surface is a separate scope decision.
  - Entry point: none: this task records evidence and changes no executable path.

**Pause point:** after automated checks pass, wait for the human to confirm Stage 1's manual checks before detailing Stage 2. Detector correction and delivery design depend on results not yet observed. Combining stage presentations cannot supply missing human grades or waive a capability-loss decision.

## Later (intent only)

### Stage 2: prove delivery and agent efficiency

- [ ] TASK-445: Correct the detector against graded context and evaluate on fresh flagged and unflagged samples - files: [bench/translation/detector.py, bench/translation/test_detector.py]
- [ ] TASK-446: Prove where translation runs before reading, including question dialogs, streaming, failure, timeout, verbose display and terminal fallback on supported tools; measure calls and delay before selecting the mechanism - files: [plugin/hooks/hooks.json, plugin/cli/hostlib.py, plugin/cli/commands/review.py, .compass/research/human-surface/translation-step-notes/question-5.md]
- [ ] TASK-447: Compare the existing agent form with equal-information alternatives on downstream tasks, errors and total cost, including translation, cache use, retries and repeated loading - files: [bench/translation/token_trial.py, .compass/research/human-surface/translation-step-notes/question-4.md], lessons: [LESSON-human-practice-rationing-assumes-human-scarcity]

### Stage 3: connect the proven translation step

- [ ] TASK-448: Apply the proven pre-delivery check to chat, questions and document writing, with title-first explanations and a check against the source for lost meaning - files: [plugin/skills/obsidian/documents.md, plugin/skills/obsidian/writing-principles.md, plugin/skills/obsidian/templates.md, plugin/templates/rules/compass-pipeline.md, plugin/hooks/hooks.json]
- [ ] TASK-449: Replace conflicting human-facing report and choice templates while retaining complete agent evidence and program-read task grammar - files: [plugin/skills/build/SKILL.md, plugin/skills/autopilot/SKILL.md, plugin/skills/plan/SKILL.md, plugin/templates/agents/planner.md, plugin/cli/tests/test_numbered_choices_text.py]
- [ ] TASK-450: Explain command findings and reports at the human delivery boundary while preserving diagnostic details, codes, exit behavior and review protocol lines for programs - files: [plugin/cli/commands/validate.py, plugin/cli/commands/coverage.py, plugin/cli/commands/lesson_coverage.py, plugin/cli/commands/usage.py, plugin/cli/tests/test_validate_plain.py, plugin/cli/tests/test_plain_words.py]
- [ ] TASK-451: Bind translated review text to the exact source and commit while preserving edits, comments, separate and revised answers, cancellation, changes and terminal fallback - files: [plugin/cli/reviewlib.py, plugin/cli/commands/review.py, plugin/cli/tests/test_review_git.py, plugin/cli/tests/test_review_per_document_verdict.py, plugin/cli/tests/test_review_revisable.py, plugin/cli/tests/test_review_revision.py]
- [ ] TASK-452: Show plain task, dependency, decision and status labels in Obsidian, preserving complete text, source navigation, embedded content and custom views - files: [plugin/obsidian/compass-review/main.js, plugin/obsidian/tests/test_main.js, plugin/cli/tests/test_obsidian_plugin.py]
- [ ] TASK-453: Carry the same meaning and source-bound review behavior through VS Code and Cursor - files: [plugin/vscode/compass-review/extension.js, plugin/vscode/tests/test_extension.js, plugin/cli/tests/test_review_vscode.py]
- [ ] TASK-454: Adopt the agent form supported by the cost and error comparison, retaining full evidence and parser contracts and verifying the resulting instructions reach installed tools - files: [plugin/skills/methodology/agent-frontmatter.md, plugin/templates/agents/builder.md, plugin/templates/agents/reviewer.md, plugin/templates/agents/validator.md, plugin/cli/hostlib.py, bench/translation/token_trial.py]

### Stage 4: acceptance and release preparation

- [ ] TASK-455: Verify every delivery route in actual interfaces with fresh text, zero confirmed unexplained terms, source-matched meaning, retained review controls and measured total cost; record unavailable routes as incomplete - files: [bench/translation/detector.py, bench/translation/meaning_trial.py, bench/translation/token_trial.py, .compass/research/human-surface/RESEARCH-translation-step.md]
- [ ] TASK-456: Prepare the accepted behavior for installation and update, preserve local additions and existing editor support, and present the release for publication approval - files: [plugin/skills/setup/SKILL.md, plugin/skills/update/SKILL.md, plugin/cli/commands/self_update.py, plugin/cli/tests/test_self_update.py, plugin/.claude-plugin/plugin.json]

## Verification and risks

- **A detector can miss leaks.** Use both flagged and unflagged full-context samples and fresh evaluation data. The old provisional false-alarm fraction is not an accuracy result.
- **Readable text can lose meaning.** Preserve source bytes, check each decision-relevant element, and require fresh source/version comparisons after corrections. Human-readable text includes diagrams, hidden-on-load sections once opened, embedded content and custom displays.
- **A delivery mechanism can expose its input on failure.** The research records this limit for display rewriting. Test the actual visible result before adopting it. A later rewrite cannot erase an earlier exposure. A proposed restriction, blocked message or disabled fallback is a capability tradeoff requiring the human's decision.
- **A shorter agent message can cost more overall.** Compare the same information, downstream correctness, calls, input/output/cache tokens and retries. Select the least costly passing tested option; claims of a universal cheapest format require evidence beyond this trial.
- **A translated view can approve the wrong text.** Exercise source changes after translation, stale displays, human edits and reversed answers. The human must be able to see which source and meaning an approval binds.

When each later stage gains detail, split work by the verified files and give every executable change an exercised entry point, adversarial tests and human checks. Existing regression commands include `python -m unittest discover -s plugin/cli/tests -p "test_review*.py"`, `node --test plugin/obsidian/tests/test_main.js` and `node --test plugin/vscode/tests/test_extension.js`. Run the affected checks, then the required suite, before that stage is accepted.

Stage 1's two measurement tasks own separate files and can run in parallel; the results task waits for both. Later tasks sharing instructions, review code or measurement files run in dependency order when detailed. Coordinate setup, update and shared review changes with [[plans/human-surface/PLAN-031-screenplays-in-the-vault|Screenplays in the Vault (PLAN-031)]] before editing the same files.

## Draft checks

Task numbers are provisional and rechecked after approval. The task parser recognizes three detailed tasks and twelve later intentions. All named source files exist; the three new measurement files are identified above.

The decision check finds no numbered decisions to require. Its exact result is `summary: no trackable decisions in 1 source(s) -> PASS`. All three required outcomes are mapped in the coverage table. The lesson check resolves every cited lesson.
