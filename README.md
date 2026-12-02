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

- **Compaction keeps the thread.** When Claude Code compacts a long session, the open tasks, touched files and decisions are carried across.
- **Compass keeps itself current.** At session start, at most once an hour, Compass checks the Compass repository on GitHub and updates the installed copy if it is behind. It never touches your vault.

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

Setup installs Compass into your project's `.claude/` folder, creates the vault, and asks you what you are building. After that the project carries Compass itself: commit the `.claude/` folder and anyone who clones the project gets the same agents and commands, and you can start Claude Code without `--plugin-dir`.

Not sure what to do next? `/compass:guide` looks at where the project stands and tells you.

## A closer look

### Research you can weigh

A plan is only as good as what it rests on, and an agent's confident summary of a web search is hard to weigh.

![Research: your questions go first, one researcher per question, a reviewer merges the findings, and each finding carries a confidence level, its source and checks on that source](docs/images/research.svg)

**For example**, three findings come back for the slow search. One is *high*: the researcher read `src/search.py` and measured it. One is *medium*: a paper says a trigram index helps, and a second source agrees. One is *low*: a single blog post, so it shows as a gap for you to see, not a fact the plan builds on.

Every finding names where it came from: a file and line in your code, or one of the research sources Compass knows how to reach (arXiv, Crossref, OpenAlex, Semantic Scholar, GitHub and more; `compass sources` lists them). For a paper, the researcher records whether it was peer reviewed or is a preprint, whether it was retracted, and how often it is cited.

Your own questions go first, before the ones the agent derives from the spec. Researchers describe; deciding stays with you and the plan.

### Tasks are proven, not claimed

"All tests pass" means little when the agent that wrote the code also wrote the tests, or edited them until they passed.

![How a task is proven done: tests written and seen failing first, the code built in its own branch, the tests passing untouched, failing again with the new code removed, and a validator checking everything against the plan](docs/images/proof.svg)

**For example**, the task "cache search results" gets its tests from a tester agent, from the plan's own wording, before any code exists, and Compass records them failing. The builder then writes the cache in a separate git branch. When the tests pass, Compass checks they are the same tests it recorded.

Then a validator that cannot edit anything takes over. It removes the new code and runs the tests again: they must fail, or they never tested the cache. It checks that every changed line actually ran, runs each check the plan lists, and keeps each command and its output so anyone can run it again. A failure goes back to the same builder up to three times, then to you. Tasks that touch different files build side by side.

### Nothing is lost

Agents clean up. Sometimes they clean up the one file that held the reasoning behind a design.

![The guard: a helper agent's rm is refused before it runs, with the reason and a git mv into the archive offered instead; scratch folders stay deletable and the main session is never refused](docs/images/guard.svg)

Before every shell command, write and edit a helper agent makes, `compass guard` reads it. Deleting files, discarding git changes, emptying a file or blanking a long passage of the vault is refused, and the agent is told where the text can go instead: the archive, or a Record section in the same document. Scratch folders stay deletable. The main session, working with you, is never refused. `compass guard "<command>"` shows the verdict any command would get.

### Lessons record themselves

The same mistake, made in session 3 and again in session 30, is the cost of a memory that only holds decisions.

![How a lesson records itself: a surprise becomes a note, a background helper filters out the obvious, writes a short tagged lesson or updates the one it repeats, and flags a lesson seen three times](docs/images/lessons.svg)

**For example**, a builder finds a test that only fails with Windows paths and leaves a one-line note. At the end of the turn a background helper judges it: not obvious, not a one-off, so it becomes a five-line lesson tagged with its area. The next planner working in that area gets it in its ranked list, and the plan task names it. If the same lesson is learned a third time, it is flagged for you: it is either worded too vaguely, or agents are not finding it when they should.

You never have to write or approve a lesson. `/compass:learned` adds one yourself, and `/compass:clone-old` harvests lessons from sessions that ran before Compass was installed.

### Ideas keep your words

An idea said in passing ("what if reviews opened in VS Code too?") is usually lost by the next session, or comes back reworded until you do not recognise it.

![An idea's life: filed in your words, then exploring, adopted and done, or parked or dropped, with a dated history that compass idea find shows](docs/images/ideas.svg)

Compass files each idea you state in your exact words, with a status and a dated history. When a spec or plan grows out of it, the document names the idea, so `compass idea find "vs code reviews"` answers what became of it and where it led.

### Control loops

Some work is a long walk toward a number: removing a deprecated client from 37 files, raising coverage, shrinking a bundle.

![A control loop: a sensor counts what is left, a controller picks the next small piece, an agent changes it, and you review each run, toward an end state, within budgets](docs/images/loop.svg)

`/compass:control-loop` sets one up with you, step by step: the end state in words a reader could check, a script that measures it, a rule for the next small piece, and the instructions the agent follows. Each run is a fresh session with a budget per run, per day and in total. You accept or reject each run, and a rejection becomes guidance for the next. Loops run on your machine or as a GitHub workflow that opens a pull request.

### Models per agent

Every agent has a built-in model and effort level. `.compass/meta/models.yaml`, or an environment variable per agent, overrides them, and `compass models` shows which choice won and why.

Every command, folder and automatic step is listed in the **[reference](docs/reference.md)**. This repository is itself built with Compass: its vault is [`.compass/`](.compass/index.md).

## License

Apache 2.0.

Compass bundles the Fountain Obsidian plugin 0.34.3 by bgrundmann under the MIT license, text in `plugin/obsidian/fountain/LICENSE`.
