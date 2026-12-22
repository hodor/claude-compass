---
name: compass-usage
description: Show where Compass's tokens and cost went in this project.
version: 1.2.0
allowed-tools: [Bash]
argument-hint: "[days | worth]"
when_to_use: "Use when the person asks what Compass costs, where its tokens go, or which Compass part is the dearest. Triggers: 'compass usage', 'how many tokens does compass use', 'what does compass cost me', 'is compass worth using'."
---

# /compass-usage - Where Compass's tokens went

`compass usage tokens` reads the Claude Code session files of this project on this machine and prints the exact tokens and list-price cost, the share of Compass text, of work inside Compass's agents and of everything else, and the dearest parts. It sends nothing off the machine. With `--page` it also draws the reading as a page with bars, in the vault's ignored `tmp/` folder, and opens it in the browser.

With the argument `worth`, or asked whether Compass is worth using, run no reading: follow "Is Compass worth using?".

## Run it

Where Compass is installed as a plugin:

```bash
python3 "$CLAUDE_PLUGIN_ROOT/cli/compass" usage tokens --days 7 --page
```

Where Compass's files are copied into the project:

```bash
python3 .claude/cli/compass usage tokens --days 7 --page
```

Use `python` where `python3` is absent. Replace `7` with the days the person gave; with none, leave `--days 7` as it is. `--all-compass` reads every project on the machine that has a vault.

Show the output as printed. Wait for no answer on the page the command opens. When the last line is `page not shown`, give the terminal output as the whole answer.

## Then say

At most three plain lines: the largest part under "Compass text" with its share, and that shares are estimates, the exact tokens and cost being the counted figures.

Run the command once. Open no other page.

## Is Compass worth using?

A trial runs the person's own tasks: each task twice with Compass and once without it.

First run the `show` command below without `--page`.

- When it prints `no trial`, show the guide.
- Then run `new`, and run `add` once per task with the label, prompt, test command and start commit the person gives.
- When it prints a trial, show the output as printed.
- When the trial has no task, show the guide and run `add`.
- When runs are left, name the next step: `done` after a finished run, else `next`.
- When all runs are done, run `show --page`.
- When the person wants another trial, run `new`.

Never do a run's work yourself. Never start Claude Code.

### The guide

Give the person these lines:

1. Choose 8 to 10 tasks of your own work that a test command can judge.
2. For each task, pick a start commit that has the task's test, where that test fails.
3. Write each prompt into a file.
4. Use a test command that prints one line per test, such as `pytest -v`. A run folder is a new checkout: if the test needs a virtual environment, write its full path in the test command.
5. Add every task before the first run. The list is fixed from then on.
6. For each run, ask here for the next one. Open Claude Code in the folder it names and give it the prompt. Close that session, then ask here to finish the run.
7. Repeat until all runs are done. Then open the comparison page.

Also tell the person:

- Every task first runs with Compass, then every task runs with Compass again, then every task runs without it. The two runs with Compass show how much a result changes by chance. A difference no larger than that is no result.
- Give every run the same prompt, and take the recommended option at every question, so the runs stay alike.
- Each task costs three runs of tokens.
- To say whether Compass changes test results, a trial needs at least 6 tasks whose result differs with and without Compass.
- The trial, its results and its run folders stay in Compass home (`~/.compass`) on this machine. The comparison page goes in the vault's ignored `tmp/` folder. Compass sends nothing.

### The commands

Where Compass is installed as a plugin:

```bash
python3 "$CLAUDE_PLUGIN_ROOT/cli/compass" usage trial new --label "<trial label>"
python3 "$CLAUDE_PLUGIN_ROOT/cli/compass" usage trial add --label "<task label>" --prompt-file "<file>" --test "<test command>" --start <commit>
python3 "$CLAUDE_PLUGIN_ROOT/cli/compass" usage trial next
python3 "$CLAUDE_PLUGIN_ROOT/cli/compass" usage trial done
python3 "$CLAUDE_PLUGIN_ROOT/cli/compass" usage trial show --page
```

Where Compass's files are copied into the project:

```bash
python3 .claude/cli/compass usage trial new --label "<trial label>"
python3 .claude/cli/compass usage trial add --label "<task label>" --prompt-file "<file>" --test "<test command>" --start <commit>
python3 .claude/cli/compass usage trial next
python3 .claude/cli/compass usage trial done
python3 .claude/cli/compass usage trial show --page
```

- Run every command from the project's own folder.
- Write a prompt given in the conversation to a file outside the project, word for word.
- Keep a task label to at most 40 plain ASCII characters.
- Pass the task's start commit to `--start`.
- Show the output of `next` and of `done` as printed.
- Run `next` and `done` only when the person asks.
- Run `done` in the background: the test command may take 30 minutes.
- Wait for `done` to end before the next command.
- To redo the open run, run `done --drop` in place of `done`, then `next`.
- Tell the person that a recorded run cannot be redone.
