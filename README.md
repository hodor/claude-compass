# Compass

**A memory and a working method for Claude Code, so the fortieth session on a project knows what the first one decided.**

![Without Compass each session starts from zero and re-asks you; with Compass every session reads the project's memory first](docs/images/hero.svg)

- **Memory that lasts.** Decisions, plans and lessons live in plain markdown files in your repo, and every session reads them before it starts.
- **You decide, agents build.** Work moves from a need to a plan to tested code, and stops for your approval at the points that matter.
- **Upkeep stays out of the conversation.** Scripts keep the memory tidy and block lost work; a background helper records lessons. None of it spends your session's context.

## The problem

You open a new Claude Code session on a project you have worked on for a month. It asks which database you picked. It reads the same files it read yesterday. It suggests the approach you rejected last week, because the reason you rejected it lived in a conversation that no longer exists.

The code remembers *what* was built. Nothing remembers *why*, what is half done, or what went wrong last time.

## A memory in your repo

Compass keeps that memory in a `.compass/` folder next to your code, called the vault. It is ordinary markdown in git, so it travels with the repo, shows up in diffs, and opens in [Obsidian](https://obsidian.md) as a linked notebook.

The vault can grow to hundreds of documents, so a session never reads all of it. It reads in layers:

![The vault in three layers: three small start-here files read by every session, folder summaries read to choose where to look, and full documents read only when a task needs them](docs/images/memory.svg)

**For example**, a session starts and reads `index.md` (a one-line map of every document), `active.md` (the open tasks) and `lessons/index.md` (what went wrong before). From those three files it knows the search feature is half built, that the plan for it was approved on Tuesday, and that the test database must be reset between runs. Then it opens only the plan.

Compass warns when those three files pass 5,000 tokens together, however big the vault gets. Nothing is ever deleted to get back under it: finished work moves to `archive/`, where any session can still find it.

## Work moves through approval points

Every piece of work follows the same path, and each step leaves a document in the vault for the next one:

![The pipeline: vision, spec, research, plan, build, validate. You approve the spec and the plan and review the research; agents do the rest on their own](docs/images/pipeline.svg)

**For example**, you say "search is too slow on big projects".

1. `/compass:spec` writes that need down in your words: the problem and what success looks like, with no solution yet. You approve it.
2. `/compass:research` sends researchers after the open questions (what makes search slow here? what have others done?) and marks each finding with how sure it is. You read it.
3. `/compass:plan` turns the spec and the research into small tasks, each with the checks that prove it done. You approve it.
4. `/compass:build` gives each task to a builder agent in its own git branch, with tests written first. A validator then checks the result against the plan.

Each agent has one job and cannot do the others': the researcher does not recommend, the validator does not edit. The further right a step is, the less it needs you.

## You approve in Obsidian, not in the terminal

When a step needs your approval, the document opens in front of you rather than as a wall of text in the chat. It starts with a picture and a **You decide** box naming the one question you are answering:

![An approval in Obsidian: the plan opens with its picture and a You decide box, and the review panel beside it lists each document with Approve and Needs changes buttons](docs/images/review.svg)

You can approve, ask for changes with a note, or edit the document itself; the agent reads your edits from git.

A review can hold several documents, such as a plan and its detail file. Answer each one whenever you are ready: the agent acts on each answer as it arrives.

The same panel works in VS Code and Cursor. Without an editor, Compass asks in the terminal.

## What runs by itself

A handful of small commands run on Claude Code's events (its hooks). Most are plain scripts that cost no tokens; recording a lesson is the one job that calls a model, in a separate background session. All of them stay out of your conversation unless something needs you:

![A session timeline: Compass updates itself at the start, keeps the index fresh after every save, refuses a helper agent's delete, warns at 80% and 95% of the context, and records lessons at the end](docs/images/session.svg)

- **Nothing is lost.** A helper agent that tries to delete a file, discard changes in git, or empty a document is refused, and told where the text can move instead. The main session, working with you, is never refused.
- **Lessons record themselves.** When something surprising happens (a test that only fails on Windows, a library that ignores a setting), a background helper writes it down as a lesson, merges it with any it repeats, and flags one that keeps coming back. You never have to ask.
- **Compaction keeps the thread.** When Claude Code compacts a long session, the open tasks, touched files and decisions are carried across.
- **Compass keeps itself current.** At session start, at most once an hour, Compass checks this repository on GitHub and updates the installed copy if it is behind. It never touches your vault, and `.compass/meta/plugin.yaml` records the commit installed.

## Quick start

You need [Claude Code](https://claude.com/claude-code) and Python 3.

```bash
git clone https://github.com/hodor/claude-compass.git
cd your-project
claude --plugin-dir "/path/to/claude-compass/plugin"
```

Then, inside Claude Code:

```text
/compass:setup
```

Setup installs Compass into your project's `.claude/` folder, creates the vault, and asks you what you are building. After that the project carries Compass itself: anyone who clones it gets the same agents and commands, and you can start Claude Code without `--plugin-dir`.

Not sure what to do next? `/compass:guide` looks at where the project stands and tells you.

## There is more

- **Ideas.** Say an idea in passing and Compass files it in your words; ask later what became of it.
- **Control loops.** Point a loop at a number (test coverage, bundle size), give it a budget, and it works toward the target in reviewed steps, from your machine or a GitHub workflow.
- **Models per agent.** Choose which Claude model and effort each agent uses.

Every command, folder and automatic step is listed in the **[reference](docs/reference.md)**. This repository is itself built with Compass: its vault is [`.compass/`](.compass/index.md).

## License

Apache 2.0.

Compass bundles the Fountain Obsidian plugin 0.34.3 by bgrundmann under the MIT license, text in `plugin/obsidian/fountain/LICENSE`.
