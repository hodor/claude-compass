---
title: "Translation step researcher notes: question 2"
type: research
status: complete
confidence: medium
area: methodology
tags: [human-surface, jargon]
depends_on: ["[[RESEARCH-translation-step]]"]
summary: "what Compass already translates for the human, and where nothing does"
created: 2026-11-29
updated: 2026-11-29
author: researcher
---

# Existing translation and remaining exposure routes

**The plugin already has broad plain-language rules and several implemented translators. Coverage is incomplete: human-facing templates sometimes prescribe the internal vocabulary those rules replace.** Confidence: **high** for the documented conflict; **medium** for the absence of a general outgoing-message translator. Sources: [word rules](plugin/skills/obsidian/documents.md:40), [build report](plugin/skills/build/SKILL.md:95), [hook configuration](plugin/hooks/hooks.json:3).

This inventory distinguishes **written instructions**, **implemented rendering**, and **synthetic observations**. It covers the six requested surfaces. Private transcripts were not inspected, and no repository files were edited.

## Where translation already exists

| Place | Rule or mechanism | Surface covered | Confidence and source |
|---|---|---|---|
| Plain-word vocabulary | **45 documented mappings** replace internal terminology with ordinary wording. They cover document properties, folders, stages, task fields, checks, evidence and results. Program-parsed spelling remains in stored files. | Documents, views and reports | **High**, instruction: [vocabulary and storage boundary](plugin/skills/obsidian/documents.md:40) |
| Explanations for retained terms | Document identifiers follow their titles; retained workflow nouns receive first-use explanations; decision identifiers and source names receive explanations. | Human-readable documents | **High**, instruction: [retained terms](plugin/skills/obsidian/documents.md:42) |
| Reader-oriented writing | Summaries explain what happens and why. Documents must stand alone and receive a fresh-reader check. | Documents and other authored text | **High**, instruction: [summary rule](plugin/skills/obsidian/writing-principles.md:3), [reader check](plugin/skills/obsidian/writing-principles.md:19) |
| Document composition | Opening diagrams, explicit approval callouts, decision callouts, risk labels, folded background and linked sections organize the reader’s decision. | Specs, plans and research documents | **High**, instruction: [document forms](plugin/skills/obsidian/documents.md:16) |
| Question presentation | One question per call; recommended option first; each option explains its consequence. Document approvals move to the configured review editor, with a terminal fallback. | Questions and approval requests | **High**, instruction: [question and review rules](plugin/templates/rules/compass-pipeline.md:16) |
| Conversation reduction | Outcome-first replies, one-line agent-result relays and omission of repeated material reduce reading. Agent prompts also bound report fields and omit empty sections. These govern length, rather than supplying a semantic rewrite. | Chat and agent-result relays | **High**, instruction: [conversation rules](plugin/templates/rules/compass-pipeline.md:30), [agent output rules](plugin/skills/methodology/agent-frontmatter.md:20) |
| Workflow-specific explanations | Research questions name where answers will come from; guide responses depend on workflow state; planner stage summaries explain their purpose; vision explains workspace creation; update reports explain local additions and incomplete installation. | Questions, guidance and reports | **High**, instructions: [research](plugin/skills/research/SKILL.md:51), [guide](plugin/skills/guide/SKILL.md:48), [planner](plugin/templates/agents/planner.md:66), [vision](plugin/skills/vision/SKILL.md:80), [update](plugin/skills/update/SKILL.md:164) |
| Review cards | Titles, review reasons, reading state, notes and approval controls frame the decision. Both editor implementations still open the original document. | Obsidian, VS Code and Cursor reviews | **High**, implementation: [request fields](plugin/cli/reviewlib.py:397), [Obsidian opening](plugin/obsidian/compass-review/main.js:1933), [VS Code titles and opening](plugin/vscode/compass-review/extension.js:623) |
| Plan view | Parsed tasks become dependency graphs, status counts, a task table and answerable choices. Some status labels expand into explanatory phrases. | Obsidian document view | **High**, implementation: [status labels](plugin/obsidian/compass-review/main.js:1298), [plan board](plugin/obsidian/compass-review/main.js:3188) |
| Spec view | Problem and desired outcome become separate panels; decisions become answerable cards; document relationships become progress, approval and next-task displays. | Obsidian document view | **High**, implementation: [spec and progress views](plugin/obsidian/compass-review/main.js:3357) |
| Research view | Finding tables become confidence bars, filters and evidence rows. The grade label becomes “weight.” | Obsidian document view | **High**, implementation: [research view](plugin/obsidian/compass-review/main.js:3507), [finding row](plugin/obsidian/compass-review/main.js:3564) |
| Loop and change views | Run records become reading and cost charts. Document diffs become changes grouped by heading with differing words highlighted. | Obsidian document view | **High**, implementation: [loop charts](plugin/obsidian/compass-review/main.js:3078), [change display](plugin/obsidian/compass-review/main.js:3154) |
| Custom document views | A document can name an agent-written script that draws its own view. This extends the four built-in document types. | Obsidian document view | **High**, instruction and implementation: [custom-view rules](plugin/skills/obsidian/documents.md:29), [script execution](plugin/obsidian/compass-review/main.js:3037) |
| Catalogs and spec canvas | Three Base definitions rename selected properties and organize records. The canvas represents spec relationships as connected document cards. These change presentation without rewriting prose. | Obsidian navigation and catalogs | **High**, implementation: [ideas](plugin/obsidian/bases/ideas.base:5), [lessons](plugin/obsidian/bases/lessons.base:6), [review inbox](plugin/obsidian/bases/review-inbox.base:6), [canvas](plugin/cli/commands/canvas.py:124) |
| Diagnostic translation | **16 recognized diagnostic codes** become sentences ending with the original code. `make-unit` reuses this formatter. | Validation CLI output and structural-change reports | **High**, implementation: [diagnostic mappings](plugin/cli/commands/validate.py:490), [shared formatter](plugin/cli/commands/make_unit.py:64) |
| Selected CLI wording | Doctor checks, workstream-candidate reports, command descriptions and update notices contain plain-word labels and explanations. | CLI help, diagnostics and installation reports | **High**, implementation: [doctor](plugin/cli/commands/doctor.py:347), [candidate reports](plugin/cli/commands/unit_check.py:125), [command descriptions](plugin/cli/maincli.py:19), [update notices](plugin/cli/commands/self_update.py:524) |
| Automatic-step messages | Status strings explain background actions. Context warnings turn measured usage into a stop reason and suggested action. These are fixed messages, rather than a filter over assistant replies. | Host status displays and interruption messages | **High**, implementation: [status messages](plugin/hooks/hooks.json:18), [context warnings](plugin/cli/commands/context_check.py:64) |

## Where translation is skipped or incomplete

These are **verified code paths or prescribed presentation formats**, not measurements of how frequently people encounter them.

| Surface | Remaining exposure route | Confidence and source |
|---|---|---|
| **Chat replies** | General translation rules apply, but individual skills prescribe internal vocabulary or unchanged relays. Guide examples expose agents, scaffolding and hooks; checkup requests doctor output verbatim; handoff resume uses scenario letters and “Plan breadcrumb.” | **High**, instructions: [guide examples](plugin/skills/guide/SKILL.md:37), [checkup relay](plugin/skills/checkup/SKILL.md:17), [handoff report](plugin/skills/handoff/SKILL.md:137) |
| **Task lists** | Build lists available tasks and guide presents active work. Planner approval examples retain stage terminology, complexity letters and raw coverage results. The implemented plan table displays task IDs, dependency IDs, “Wave” and raw status values. Stored task grammar is explicitly permitted; presentation is where translation remains incomplete. | **High**, instructions and implementation: [task selection](plugin/skills/build/SKILL.md:20), [planner approval](plugin/templates/agents/planner.md:111), [task table](plugin/obsidian/compass-review/main.js:3259) |
| **Build reports** | The build template prescribes identifier-first rows, “Red Evidence,” `not-required`, agent roles and uppercase status codes. Autopilot reports expose grading state, agent names and complexity letters. Its failure paths explicitly present validator reports. | **High**, instructions: [build report](plugin/skills/build/SKILL.md:95), [autopilot failure relay](plugin/skills/autopilot/SKILL.md:64), [autopilot report](plugin/skills/autopilot/SKILL.md:88) |
| **Questions** | Numbered options organize choices without rewriting their wording. The build fix question contains a raw task identifier; autopilot offers “Respawn builder” and exposes `grading: allowed/refused` at approval. The review rule sends the supplied question title directly to the review mechanism. | **High**, instructions and implementation: [build question](plugin/skills/build/SKILL.md:42), [approval checkpoint](plugin/skills/autopilot/SKILL.md:40), [failure options](plugin/skills/autopilot/SKILL.md:72), [request construction](plugin/cli/reviewlib.py:397) |
| **Review documents** | Transport opens the original files. Built-in views select and format source text; they do not generally rewrite it. Task dependencies can appear as bare IDs, decision cards retain numbered IDs and internal tags, and research cards preserve finding/evidence wording. Unsupported types require a custom view. | **High**, implementation: [original-file transport](plugin/cli/reviewlib.py:397), [text rendering](plugin/obsidian/compass-review/main.js:1306), [unsupported types](plugin/obsidian/compass-review/main.js:3015), [decision cards](plugin/obsidian/compass-review/main.js:3443), [research rows](plugin/obsidian/compass-review/main.js:3564) |
| **CLI output** | Plain command descriptions do not ensure translated command results. Usage prints internal activity categories and `NEVER USED`; coverage commands print internal classifications; review prints its transport protocol. Unknown validation diagnostics pass through unchanged. Dispatch returns each command’s output without a shared language adapter. | **High**, implementation: [usage](plugin/cli/commands/usage.py:119), [coverage](plugin/cli/commands/coverage.py:269), [lesson coverage](plugin/cli/commands/lesson_coverage.py:254), [review protocol](plugin/cli/commands/review.py:683), [unknown diagnostics](plugin/cli/commands/validate.py:510), [dispatch](plugin/cli/maincli.py:135) |

Additional human-facing templates preserve the same inconsistency:

- **High, instruction:** Setup reports expose configuration keys and installation internals; update instructions combine plain notices with unchanged diagnostic relays. Sources: [setup report](plugin/skills/setup/SKILL.md:342), [update report](plugin/skills/update/SKILL.md:164).
- **High, instruction:** Plan iteration reports retain bookkeeping-oriented headings and references. Source: [iteration report](plugin/skills/plan/SKILL.md:123).
- **High, instruction:** Research templates retain “Marks/Grade,” while the vocabulary table specifies replacements. Consolidated reviews also retain convergence categories and decision identifiers. Sources: [research template](plugin/skills/obsidian/templates.md:124), [reviewer output](plugin/templates/agents/reviewer.md:91).
- **High, instruction:** Pull-request descriptions prescribe internal document/task references and automated-check classifications. Source: [PR description format](plugin/templates/agents/pr-describe.md:84).

**Internal agent reports are not automatically human exposures.** Build captures them into report files, while the global conversation rule requests a short relay. Autopilot failures provide an explicit route to present validator reports. Confidence: **high**. Sources: [report capture](plugin/skills/build/SKILL.md:52), [relay rule](plugin/templates/rules/compass-pipeline.md:35), [failure presentation](plugin/skills/autopilot/SKILL.md:64).

## Read-only checks

| Check | Aggregate result | Confidence |
|---|---|---|
| In-memory `node -` probe of the shipped task parser and table renderer | Two synthetic tasks produced **three raw identifier cells**, **one internal stage header**, and **one unchanged coined term**. | **High**, synthetic observation; exercised [task rendering](plugin/obsidian/compass-review/main.js:3259) |
| In-memory `python -B -` probe of the diagnostic formatter | **16 mappings exercised; 16 code suffixes retained; one unknown diagnostic preserved unchanged.** | **High**, synthetic observation; exercised [formatter](plugin/cli/commands/validate.py:510) |
| Hook configuration and shipped-file inventory | **13 command-hook entries; zero output-style filenames found.** The configured Stop handler records lessons; the subagent completion handler captures the report rather than translating it. | **High** for the inventory, **medium** for broader absence; [configuration](plugin/hooks/hooks.json:3), [Stop handling](plugin/cli/commands/capture_check.py:100), [report capture](plugin/cli/commands/capture_signal.py:201) |

## Gaps

- Actual exposure counts by surface require the separate transcript-counting investigation.
- Live editor behavior, installed local additions and custom view scripts were not tested.
- Static inspection cannot establish which competing instruction an agent follows.
- Information lost through selective views or shortened task titles remains unmeasured.
- Host-level interception capabilities and translation placement belong to the separate mechanism investigation.