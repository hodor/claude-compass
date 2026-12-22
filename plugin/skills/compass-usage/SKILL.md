---
name: compass-usage
description: Show where Compass's tokens and cost went in this project.
version: 1.0.0
allowed-tools: [Bash]
argument-hint: "[days]"
when_to_use: "Use when the person asks what Compass costs, where its tokens go, or which Compass part is the dearest. Triggers: 'compass usage', 'how many tokens does compass use', 'what does compass cost me'."
---

# /compass-usage - Where Compass's tokens went

`compass usage tokens` reads the Claude Code session files of this project on this machine and prints the exact tokens and list-price cost, the share of Compass text, of work inside Compass's agents and of everything else, and the dearest parts. It sends nothing off the machine and writes nothing but the command counter.

## Run it

Where Compass is installed as a plugin:

```bash
python3 "$CLAUDE_PLUGIN_ROOT/cli/compass" usage tokens --days 7
```

Where Compass's files are copied into the project:

```bash
python3 .claude/cli/compass usage tokens --days 7
```

Use `python` where `python3` is absent. Replace `7` with the days the person gave; with none, leave `--days 7` as it is. `--all-compass` reads every project on the machine that has a vault.

Show the output as printed.

## Then say

At most three plain lines: the largest part under "Compass text" with its share, and that shares are estimates, the exact tokens and cost being the counted figures.

Do not run the command again and do not open a page.
