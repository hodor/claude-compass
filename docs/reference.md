# Compass reference

The lists behind the [README](../README.md): every slash command, every `compass` CLI command, every automatic step, and every vault folder.

## Slash commands

### Setup and upkeep

| Command | What it does |
|---|---|
| `/compass:setup` | First-time setup: installs agents, rules, skills, the `compass` CLI and the automatic steps into `.claude/`, creates the vault, and proposes CLAUDE.md additions. |
| `/compass:update` | Refreshes an existing install from GitHub. Never touches the vault. |
| `/compass:guide` | Works out where you are in the pipeline and tells you what to do next. |
| `/compass:checkup` | Finds drift: stale handoffs, broken links, missing agents or config. |
| `/compass:vault-health` | Checks the vault's properties, links and orphans through `compass validate`. |
| `/compass:index-sync` | Runs `compass sync` on demand (it already runs after every vault save). |
| `/tree` | Prints the whole vault with each document's summary, at zero agent tokens. |
| `/compass:annotate` | Manages notes attached to files, shown when the file is read. |
| `/compass:report-bug` | Files a Compass bug as a GitHub issue, skipping duplicates. |
| `/compass:compass-usage` | Shows where Compass's tokens and cost went in this project, with `compass usage tokens`. |

### Capture and design

| Command | What it does |
|---|---|
| `/compass:vision` | Captures the project goal and the list of needs that become specs. |
| `/compass:spec` | Drafts one spec from what you already said, asking only where your words read two ways. |
| `/compass:specs` | Turns a braindump into several specs at once. |
| `/compass:research` | Researches a spec: one researcher per question, your own questions first, then a reviewer that merges the findings. |
| `/compass:research-methods` | A catalog of research methods (scoping review, mapping study, snowballing, and more) agents choose from. |
| `/compass:research-codebase` | Documents how the code and the vault cover a topic, with parallel search agents. |
| `/compass:research-papers` | Follows a paper's citations backward and forward. |
| `/compass:papers` | Fetches and searches papers on Hugging Face and arXiv. |
| `/compass:plan` | Turns an approved spec into small ordered tasks, or edits an existing plan. |

### Build

| Command | What it does |
|---|---|
| `/compass:build` | Runs the planned tasks, in parallel where they touch different files, each in its own git branch. |
| `/compass:autopilot` | Runs the whole pipeline for a small task, stopping at your approval points. |
| `/compass:validate` | The final check of the work against its plan. |
| `/compass:diagnose` | Investigates an error in a separate agent, so the main session keeps its context. |
| `/compass:control-loop` | Sets up a control loop with you, from the end state to a dry run. |

### Continuity and learning

| Command | What it does |
|---|---|
| `/compass:handoff` | Writes notes to resume from at the end of a session, or resumes from them. |
| `/compass:learned` | Records a lesson you just noticed (agents record their own automatically). |
| `/compass:clone-old` | Harvests lessons from past sessions through temporary copies; the originals are untouched. |
| `/compass:consolidate` | When a size limit warns: merges lessons and proposes topic folders for a crowded index. |
| `/compass:consolidate-memory` | Condenses the project's Claude Code memory files. |
| `/compass:retroactive` | Documents work done before the project used Compass. |
| `/compass:promote-spec` | Turns a spec file into a folder when it gets parts. |

Agents also load reference skills on their own: `methodology`, `obsidian`, `lessons`, `test-design`, and the internal `extract-lessons` and `lesson-write`.

## The `compass` CLI

A standard-library Python script installed at `.claude/cli/compass`. Bare `compass` lists every command; `compass <command> --help` explains one. Commands that change files print what they would do and write only with `--apply`.

| Group | Commands |
|---|---|
| Vault upkeep | `sync`, `sweep`, `validate`, `fix-frontmatter`, `next-num`, `drift`, `hot-path`, `doctor` |
| Seeing the vault | `tree`, `graph`, `canvas`, `placement`, `usage` |
| Reshaping the vault | `promote`, `demote`, `move`, `make-domain`, `make-unit`, `unit-check`, `overlay` |
| Ideas | `idea add`, `idea status`, `idea find`, `idea import` |
| Approvals | `review` (send documents to the review panel and wait for your answer) |
| Plans and checks | `decisions`, `coverage`, `requirements`, `reach`, `ablate`, `evidence`, `test-checkpoint`, `test-smells`, `stations`, `sizing` |
| Lessons | `lessons`, `lesson-check`, `lesson-coverage`, `capture-note`, `capture-stats`, `sessions`, `clone` |
| Models | `models`, `resolve-model`, `apply-models` |
| Control loops | `loop new`, `status`, `activate`, `pause`, `resume`, `review`, `run`, `check`, `baseline`, `schedule` |
| Sessions and cost | `cache`, `retention`, `session-state` |
| Research | `sources` |
| Bugs | `capture-bug`, `file-bugs` |
| Run by automatic steps | `guard`, `self-update`, `context-check`, `capture-check`, `capture-signal`, `capture-worker`, `capture-close` |

## Automatic steps

Claude Code hooks Compass installs in `.claude/settings.json`. Each one is a `compass` command, silent when it has nothing to say.

| Event | Command | What it does |
|---|---|---|
| Session start | `self-update` | Pulls the newest Compass from GitHub when the installed one is behind. Throttled; never touches the vault. |
| Session start | `drift` | Checks that the vault's references to code still match the code. |
| Session start, Stop | `capture-check` | Decides whether this is a moment to record a lesson and starts a background helper for it. |
| Before compaction, after it | `session-state` | Keeps the open tasks, touched files, decisions and git state across a context compaction. |
| Before Bash, Write, Edit | `guard` | Refuses a helper agent's delete, git discard, or a write that empties a file, and names a safer place for the text. The main session, working with you, is never refused. |
| After every tool | `context-check` | Shows one note at 80% and one at 95% of the context window, naming `/compass:handoff`; work carries on. |
| After Write, Edit | `sync` | Rebuilds the index and tag index, moves finished tasks to the done list, and checks size limits. |
| Subagent stop | `capture-signal` | Notes a finished agent's report as a possible lesson. |

## The vault

| Path | Holds |
|---|---|
| `index.md` | The map of every document: one line each. Read first by every session. |
| `active.md` | Open tasks. Read second. Finished tasks move to `archive/done.md` by themselves. |
| `vision.md` | The project goal and its list of needs. |
| `specs/` | One spec per problem: the need, never the solution. |
| `research/` | Evidence for a spec, each finding with a confidence level. |
| `plans/` | Small ordered tasks with their checks, from an approved spec. |
| `decisions/` | Decision records for choices the code cannot explain by itself. |
| `lessons/` | Surprises worth remembering, tagged so later sessions find them. `lessons/index.md` is read third. |
| `ideas/` | Your ideas in your words, with their status and where they led. |
| `handoffs/` | Notes to resume from, written when you ask. |
| `loops/` | Control loops: a sensor, a controller and an actuator under a budget. |
| `archive/` | Retired documents and the done list. Nothing in Compass deletes; old work moves here. |
| `meta/` | Generated indexes, the install record, and the model overrides (`models.yaml`). |
| `.annotations/` | Notes attached to specific files. |

## Models per agent

Every agent has a built-in model and effort. `.compass/meta/models.yaml`, or the `COMPASS_MODEL_<AGENT>` and `COMPASS_EFFORT_<AGENT>` environment variables, override them; `compass apply-models` writes the result into the installed agent files.

## This repository

| Path | Ships to users? | Holds |
|---|---|---|
| `plugin/` | Yes | Agents, skills, rules, automatic steps, the `compass` CLI, and the Obsidian and VS Code plugins. `/compass:setup` and `/compass:update` copy from here. |
| `bench/` | No | The harness that measures Compass against plain Claude Code. |
| `.compass/` | No | Compass's own vault: the plugin is built with its own method. |
| `docs/` | No | This reference, the README's pictures, and [how the README explains](how-we-explain.md). |
