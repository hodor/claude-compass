---
name: conventions
description: Mine the project's own conventions from its code and git history, draft the rules with evidence links, and put the drafted set in front of the human as one review whose verdict activates, edits or keeps each entry draft.
version: 1.0.0
allowed-tools: [Read, Write, Edit, Glob, Grep, Bash, Agent]
when_to_use: "Run when the human asks to seed the project's convention store, to re-mine conventions after the code changed a lot, or to review a drafted set."
---

# Conventions

Seeds `.compass/conventions/`, the store that holds the project's own rules as one file per convention. A convention carries an id (`CONV-NNN`), a status (`draft`, `active`, `retired`), a tier (`mechanical`, `judgment`), the path globs it governs, and a summary line of at most 120 characters. Draft entries load nowhere: the fetch and the index read active entries only, so nothing reaches an agent before the human's one gate.

## Protocol

### 1. Build the evidence pack

Run `compass conventions mine <repository>` from the project root. The repository argument is the root of the project being mined; omit it to mine the project that owns the current vault. The command reads the syntax tree of the tracked Python files, measures per folder the dominant identifier case and the verb-first rate of function names, each with its measured strength, and reads the git history for rename and style-fix commits with their shas. It writes the pack under `.compass/tmp/`, prints it, and drafts the mechanical entries it can settle itself, each with evidence links and status `draft`. A folder whose code is inconsistent is recorded in the pack as "no convention here" and never drafted as a rule.

### 2. Run the mining agent on the cheapest family

The mining agent turns the pack into the drafted set: it checks each mechanical draft against its evidence, corrects what the evidence does not support, and proposes the entries the pack supports beyond the mechanical ones, every entry carrying evidence links and status `draft`. Its own writes are only draft entries under `.compass/conventions/` and scratch under `.compass/tmp/`, never a file of the mined project.

Route it through the free-form dispatch where it exists. Run `compass dispatch --explain builder --task conventions-mine --complexity M` and read `start=` from the line it prints. When a family can run, dispatch the work with `compass dispatch builder --task conventions-mine --brief "<one line naming the pack and the drafting rule>" --files <the entry paths the mine command printed, comma separated>`. The dispatched child works in its own worktree at HEAD: it re-runs the mine command there to re-derive the same pack and drafts, then corrects only the declared entry files in place, so the run's scope check stays green; an entry it would add goes in its report, not a new file. Read the printed header and the report: a run whose exit is nonzero, or whose header prints `scope=failed` or `scope=unknown`, goes to the human and its worktree is never merged; a run whose header prints `scope=ok` is committed on a branch from its worktree and merged with `--no-ff`, which brings the corrected entries home. Write the entries the report proposes under `.compass/conventions/` yourself, with the next free `CONV-NNN` ids. When no family can run, spawn a subagent with the same one-line brief and the same write limits instead, and its entries land directly in the checkout.

### 3. Present the drafted set as one review

Commit the drafted entries first, in the repository that holds the vault (`git -C .compass ...` when it is its own): `compass review` refuses files with uncommitted changes. Then put every entry of the drafted set in front of the human in one review. Where a review surface is configured, make each entry's page through the `web-review` skill, run `compass review <entry file> <entry page>...` and wait for the verdict; otherwise print each entry in full and ask for the verdict in plain text. The verdict acts per entry: an approved entry flips to `status: active`, an edited entry keeps the human's edits, and everything else stays `draft`.
