---
name: update
description: Update an existing Compass install in this project from GitHub - refreshes agents, rules, skills, the compass CLI, and hooks. Pulls from the canonical git repository, never from a local copy. Does not touch the .compass vault except install metadata and the generated conventions/index.md.
version: 1.0.0
allowed-tools: [Read, Write, Bash, AskUserQuestion]
argument-hint: "[--repository <url>]"
when_to_use: "Use to pull the latest Compass plugin into a project that already has it installed. Triggers: 'update compass', 'compass update', 'pull the latest compass'. For first-time setup use /compass:setup instead."
---

# /compass:update - Update a Compass install from GitHub

Refresh the installed plugin files in `.claude/` from the canonical GitHub repository.
Preserve vault documents except the generated `.compass/conventions/index.md`.

**Always pulls from git, never from a local install folder.** A developer's local copy may be stale, hand-edited, or on a branch; the repository is the single source of truth for releases. The whole update copies from the clone - no filesystem rediscovery of a local plugin.

## Protocol

### 1. Resolve the repository

Read `.compass/meta/plugin.yaml` `repository:`. If `--repository <url>` was passed, use that instead. If neither is available, ask the human for the repository URL through `AskUserQuestion`, exactly one question per call: "Which repository should Compass update from?". Offer the canonical Compass repository first, labelled "(Recommended)", each option one short line saying what choosing it does, and leave "Other" open for a custom URL. Several questions are never batched in one message or one call. Stop until the human answers.

### 2. Clone shallow into the project temp folder

```bash
REPO="<resolved repository url>"
TEST_RUNS_DIR="../.compass-test-runs/$(basename "$PWD")"
mkdir -p "$TEST_RUNS_DIR"
UPDATE_DIR="$(mktemp -d "$TEST_RUNS_DIR/update-XXXXXX")"
git clone --depth=1 "$REPO" "$UPDATE_DIR/clone"
SRC="$UPDATE_DIR/clone/plugin"
[ -f "$SRC/.claude-plugin/plugin.json" ] || { echo "ERROR: clone has no plugin at $SRC"; exit 1; }
```

### 3. Report the version delta

Read `$SRC/.claude-plugin/plugin.json` `version` and the project's `.compass/meta/plugin.yaml` `plugin.version`. If equal, tell the human and ask whether to force-refresh anyway, through `AskUserQuestion` with exactly one question per call: "Versions match. Force-refresh anyway?". The recommended option comes first, labelled "(Recommended)"; each option is one short line saying what choosing it does; "Other" stays open for free text:

- **Stop (Recommended):** the install is already current; nothing is copied.
- **Force-refresh:** continue to step 4 and copy everything from the clone.

Never put several questions in one message or one call. If the clone is newer, proceed.

The release also carries the routing policy behind `compass dispatch`. A project's optional `routing:` block in `.compass/meta/models.yaml` sets the cost order dispatch walks: `order` lists the model families cheapest first, and `enabled` names the ones dispatch may run. The shipped order is DeepSeek, Kimi, Gemini, ChatGPT, Claude. DeepSeek and Claude are enabled. A project that omits the block gets that default. The update never rewrites the block. Kimi, Gemini and ChatGPT ship named in the order but switched off. None is cleared for work that writes. `compass doctor` prints one row per family naming its CLI, whether the project enables it, whether it is cleared for work that writes, and the reason. It warns when a project enables a present family without that clearance.

### 4. Copy everything from the clone (one Bash call)

```bash
# Save any shipped file edited by hand before the copy replaces it, and record
# what this release ships; the clone's own CLI does it, so it runs the new code
python "$SRC/cli/compass" self-update --keep-edits "$SRC" || exit 1
# Agents, rules, skills, slash commands
mkdir -p .claude/agents .claude/rules .claude/commands
cp "$SRC/templates/agents/"*.md .claude/agents/
cp "$SRC/templates/rules/"*.md  .claude/rules/
cp "$SRC/templates/commands/"*.md .claude/commands/ 2>/dev/null
for d in "$SRC/skills/"*/; do
  n=$(basename "$d"); mkdir -p ".claude/skills/$n"; cp "$d"*.md ".claude/skills/$n/"
done
# Remove skills Compass has renamed or retired, so their stale command does not
# linger. ONLY these named Compass skills are removed - user-authored project
# skills in .claude/skills/ are never touched. Add a name here when a Compass
# skill is renamed or deleted (e.g. bootstrap -> setup; tree became the /tree
# command file).
for retired in bootstrap taxonomize tree; do
  [ -d ".claude/skills/$retired" ] && rm -rf ".claude/skills/$retired" && echo "removed retired Compass skill: $retired"
done

# The compass CLI the PostToolUse/Stop/SubagentStop hooks run
python "$SRC/cli/compass" self-update --install-tree "$SRC/cli" .claude/cli

# The review service: the build manifest and the binary for this system
python "$SRC/cli/compass" self-update --install-service "$SRC" .claude/service

# The Compass Review Obsidian plugin, and its copy into the project's
# Obsidian vault when Obsidian has opened one (never creates .obsidian/); the
# VS Code and Cursor extensions are installed only for the project's review editor.
# A project whose review_editor names a Markdown editor without a review_prefers: markdown
# line is moved to the browser first, and the command prints one line saying so.
python "$SRC/cli/compass" self-update --install-tree "$SRC/obsidian" .claude/obsidian
if command -v python3 >/dev/null 2>&1; then
  python3 .claude/cli/compass review --install --selected
else
  python .claude/cli/compass review --install --selected
fi

# Hooks manifest. This file is the source of truth the next step translates
# from - Claude Code itself never reads it directly (see step 5).
mkdir -p .claude/hooks
cp "$SRC/hooks/hooks.json" .claude/hooks/hooks.json

echo "Updated: $(ls .claude/agents/*.md | wc -l) agents, $(ls -d .claude/skills/*/ | wc -l) skills, $(ls .claude/cli/commands/*.py | wc -l) CLI modules, hooks.json"

# The hook runs `python3` if present else `python`; verify one exists.
if ! command -v python3 >/dev/null 2>&1 && ! command -v python >/dev/null 2>&1; then
  echo "WARNING: neither python3 nor python on PATH. The vault-sync hook will be a silent no-op (it never blocks writes) until Python 3 is installed."
fi

# Write the resolved model policy into the refreshed agents. Rewrites only the
# model:/effort: frontmatter of the 14 Compass agent files, honoring the
# project override in .compass/meta/models.yaml; any other file in
# .claude/agents/ is user-authored and never touched.
if command -v python3 >/dev/null 2>&1; then
  python3 .claude/cli/compass apply-models
elif command -v python >/dev/null 2>&1; then
  python .claude/cli/compass apply-models
fi
```

### 4a. Regenerate host materializations

A machine with DeepSeek Harness on it (detected: `dsh` on PATH, or a harness home directory - no roster field, no question, SPEC-006 D-05) also gets the dsh materializations regenerated from the source just copied - same run, same version, so the hosts never skew. Per project: `.dsh/hooks.json` (absolute-path commands), `.dsh/skills/`, the `AGENTS.md` rules section. Global: the project-agnostic bundle under the harness home (`$DSH_HOME` or `~/.dsh`) plus the dsh-first bootstrap beside it (a plugin snapshot, a bootstrap script, and the hooks file the bundle's second bridge mount reads - a Compass project's first-ever dsh session materializes itself from these), all copied into every profile there, so the user starts dsh in any Compass project and it just works:

```bash
if command -v python3 >/dev/null 2>&1; then PYBIN=python3; else PYBIN=python; fi
"$PYBIN" -c "import sys; sys.path.insert(0,'.claude/cli'); import hostlib
if 'dsh' in hostlib.effective_hosts('.compass'):
    hostlib.materialize_dsh_hooks('.', '.claude/hooks/hooks.json')
    hostlib.materialize_dsh_skills('.', '$SRC/skills')
    hostlib.materialize_dsh_instructions('.', '$SRC/templates/rules')
    home = hostlib.dsh_home()
    hostlib.materialize_dsh_bundle(home, '$SRC')
    print('bundle installed into profiles:', hostlib.install_dsh_bundle(home))"
```

The skills and rules build from the clone's shipped files, so a project's own skills never become `compass-*` copies, and each shipped name's local addition (`.compass/meta/local/{skills,rules}/<name>.md`) is appended under its marker as it is built.

A machine without dsh makes this a no-op - zero dsh-shaped writes.

A machine with `kimi` or `codex` on PATH also runs the family automatic-step writer from the same manifest. Codex gets a project hooks file; Kimi has no project-level file to write, and the writer reports that:

```bash
if command -v python3 >/dev/null 2>&1; then PYBIN=python3; else PYBIN=python; fi
"$PYBIN" -c "import sys; sys.path.insert(0,'.claude/cli'); import hostlib
print('automatic steps:', hostlib.materialize_family_hooks('.', '.claude/hooks/hooks.json'))"
```

Codex reads the step from `.codex/hooks.json`; the writer is idempotent, leaves a `.codex/hooks.json` without the Compass marker alone, and regenerates a marked file. Codex stays uncleared for work that writes: its PreToolUse event carries no agent identity for the guard to judge and project hooks need a trust review. Kimi reads hook rules only from its user-level `config.toml` or an installed plugin and has no project-level hooks file, so Compass writes no Kimi step and reports `None`; Kimi stays uncleared until its CLI offers a project-level automatic step that the guard is shown to deny. `compass doctor` prints the clearance and the reason per family.

### 4b. Re-apply project-local overlays

```bash
if command -v python3 >/dev/null 2>&1; then PYBIN=python3; else PYBIN=python; fi
"$PYBIN" .claude/cli/compass overlay --apply
```

Step 4 replaced every shipped agent, rule, and skill; this appends back the project's own additions from `.compass/meta/local/` (ADR-020). Report what it names, including any ORPHAN line - an overlay whose target is no longer installed. `CLAUDE.md` is never touched by any step here.

### 5. Register hooks in `.claude/settings.json`

`.claude/hooks/hooks.json`, just copied, is a manifest - Claude Code loads hooks only from a settings file's `hooks` key or a registered plugin, never from a bare `hooks.json` on disk. Translate the manifest into `.claude/settings.json`, merging into whatever is already there rather than overwriting it: preserve unrelated top-level keys (`permissions`, etc.) and any non-Compass hook entries a project has added by hand. Never write hook registration to `.claude/settings.local.json` - that file is user-owned.

```bash
if command -v python3 >/dev/null 2>&1; then PYBIN=python3; else PYBIN=python; fi
"$PYBIN" -c "import sys; sys.path.insert(0, '.claude/cli')
from commands import self_update
self_update.merge_settings('.', '.claude/hooks/hooks.json')
print('Hooks registered in .claude/settings.json')"
```

Re-running this is idempotent: it replaces only the hooks Compass registers (commands the manifest ships, or a `.claude/cli/compass <subcommand> --hook` command an earlier version registered) and leaves every other hook, matcher group and key in `settings.json` as written and in place, apart from the one key below. A project hook inside a group that also holds Compass hooks stays in that group. When nothing changes, the file keeps its exact bytes.

The same merge sets `includeGitInstructions: false` when `settings.json` lacks the key. Claude Code then leaves its git snapshot (the branch, `git status` and recent commits) and its built-in commit and pull-request instructions out of each session and subagent start; the snapshot changes between sessions, so leaving it out lets the next session reuse the cached start. Compass's own commit rules live in the `methodology` skill and the builder agent, and the agents that need git state run git themselves. A project that wants the snapshot sets the key to `true`; the merge never changes a value already there. The first session after the key appears rewrites the cache once.

### 5b. Regenerate the conventions index

Create `.compass/conventions/` if the folder is missing.
Regenerate `.compass/conventions/index.md` on every update with the conventions index writer used by `compass sync`.
Leave all convention entry files unchanged.
Never write or remove a convention entry file.

```bash
if command -v python3 >/dev/null 2>&1; then PYBIN=python3; else PYBIN=python; fi
"$PYBIN" -c "import sys; sys.path.insert(0, '.claude/cli')
from pathlib import Path
from commands import sync
vault = Path('.compass')
(vault / 'conventions').mkdir(exist_ok=True)
count = sync._sync_conventions_index(vault)
print(f'conventions: {count} active')"
```

Verify `conventions --hook` covers Read, Edit, Write and MultiEdit in each effective host's PostToolUse entries.
Check `.claude/settings.json` for Claude Code and `.dsh/hooks.json` for dsh.

### 5c. Remove the privacy git hooks

The privacy guard checks only a repository that sets `git config compass.privacyGuard true`. Take its block out of this project's git hooks; the hooks' other lines stay, and a hook that held only the guard is deleted.

```bash
if command -v python3 >/dev/null 2>&1; then PYBIN=python3; else PYBIN=python; fi
"$PYBIN" .claude/cli/compass code -c "from compassapi import privacy; print(privacy.remove_hooks('.'))"
```

### 6. Record the new version

Update `.compass/meta/plugin.yaml`: set `version` to the clone's version, `commit: $(git -C "$UPDATE_DIR/clone" rev-parse HEAD)`, `installed_at: <today>`, `installed_mode: update`. Preserve `repository:` and `source:` (the latter documents the original install, not the update channel). If `plugin.yaml` does not exist, create it with the fields from [[setup]] step 2's template.

`commit:` is the sha gate `compass self-update` compares against `git ls-remote` at every session start - after this update lands, the install keeps itself current automatically (SessionStart hook, mandatory per SPEC-020) and this skill is only needed to force a refresh or repair a broken install.

### 7. Verify with `compass doctor`, clean up, and report

Include step 5b's `conventions: N active` line in the update report.

```bash
if command -v python3 >/dev/null 2>&1; then
  python3 .claude/cli/compass doctor
else
  python .claude/cli/compass doctor
fi
rm -rf "$UPDATE_DIR"
```

When step 4 printed a line starting `reviews now open in your browser`, relay that line as it is, so the human learns where reviews open and how to keep his editor. A line starting `reviews could not be moved to your browser` is relayed with it. Report: version delta (old -> new), counts of files refreshed, whether the python check passed, step 4b's lines in the notice's words (`local additions re-applied: <names>`, `no shipped file: <names>`, and `local additions not applied (run compass doctor)` when any failed; nothing when the project has no additions), any `hand edits saved to meta/local/kept: <names>` with the pointer that `compass overlay --extract <name>` turns lines added after the shipped text into a local addition and names each change it cannot express, and doctor's table. A WARN or FAIL row means the update landed only partway - name the failing check and the fix command doctor prints, rather than reporting the update as clean. The `obsidian review` row is the exception: a WARN there means the human has not yet turned the plugin on, which Obsidian lets only him do; relay its steps to him as they are. The `obsidian fountain` row WARNs in two kinds. A WARN that Fountain is off, or that its app reload is pending or needs recovery, is a step only the human can take; relay its steps to him as they are, like the review row. A WARN that Fountain is missing or incomplete, or names an unreadable file or an extension conflict with another plugin, needs the repair doctor prints: name the failing check and that fix command and run it; the reload sequence a fix ends with is the human's last step. `verify.md` in the setup skill's folder holds the full wording.

### 8. What reloads live, and what Obsidian reloads

`.claude/settings.json`'s `hooks` key reloads live in a running session, so the `compass sync`, `compass capture-check`, and `compass capture-signal` hooks registered in step 5 take effect on the next matching event without restarting. Agents are also hot-reloaded: the refreshed `.claude/agents/` and their applied model policy are live immediately. Re-running `compass apply-models` after editing `.compass/meta/models.yaml` also takes effect without a restart.

Obsidian's reload is a separate step from that live refresh. When step 4 added Fountain or another bundled plugin to an open Obsidian that already runs Compass Review, the automatic app reload runs once the editor and review notes are saved. When the notice carries the fallback (Compass Review off, restricted mode on, or reload unavailable), give the human its sequence as printed: trust the vault or turn on community plugins, then run "Reload app without saving" before touching any plugin switch.

## What this does NOT do

- Change a vault document. The one exception is the generated `.compass/conventions/index.md`.
- Write or remove a convention entry file.
- Modify `CLAUDE.md`. A project's own instructions are its own; nothing in Compass reads, writes, or moves that file.
- Run vision/spec scaffolding. That is `/compass:setup` territory.

## Failure modes worth naming

- Copying from a local install instead of the clone - defeats the point. Every `cp` source above is `$SRC` (the clone).
- Forgetting the CLI or hooks copy - then the new CLI-wrapper skills call a `compass` binary that is not there, and vault sync silently stops. Both are non-negotiable parts of step 4.
- Overwriting `.claude/settings.json` instead of merging - destroys a project's own permissions or hand-added hooks. Step 5's script reads-merges-writes; never replace the file wholesale.
- Writing hook registration to `.claude/settings.local.json` - that file is user-owned; Compass hooks always register in `.claude/settings.json`.
- Skipping step 7's `compass doctor` run and reporting the update as clean anyway - a FAIL there is exactly the class of drift this step exists to catch before the human finds out the hard way.
