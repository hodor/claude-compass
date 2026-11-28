---
title: "Screenplays in the Vault"
type: plan
status: approved
approved: 2026-11-19
confidence: medium
area: methodology
tags: [obsidian, fountain, screenplay, vscode, install, human-surface]
created: 2026-11-19
updated: 2026-11-28
git_branch: "master"
git_commit: "36b30f3"
author: "planner"
depends_on: ["[[specs/human-surface/SPEC-032-screenplays-in-the-vault]]", "[[research/human-surface/RESEARCH-screenplays-in-the-vault]]"]
summary: "the confirmed editor checks support LF screenplays and an Obsidian reload after plugin installation; Stage 2 adds agent rules, bundled installation, a text check and acceptance in two vaults before completion"
---

# Screenplays in the Vault

```mermaid
flowchart LR
  subgraph S1["Stage 1: prove it on the real editors"]
    T285["285 Bundle Fountain 0.34.3<br/>with its license"]
    T286["286 Live-check kit:<br/>scratch vault, fixtures, hashes"]
    T287["287 Check 1: round-trip hashes"]
    T288["288 Check 2: links"]
    T289["289 Check 3: agent edit reload"]
    T290["290 Check 4: install"]
    T291["291 Check 5: preview parity"]
  end
  subgraph L["Stage 2: install, edit and accept"]
    T292["292 fountain skill:<br/>rules for agents"]
    T293["293 Bundled plugins,<br/>app reload and doctor"]
    T294["294 Setup and update<br/>name the Fountain step"]
    T295["295 compass fountain-check"]
    T296["296 Check 6: the text check"]
    T297["297 LF checkout and<br/>attachment behavior"]
    T298["298 Install here,<br/>accept in this vault"]
    T299["299 Release, push, fleet"]
    T300["300 Accept in one<br/>other project"]
  end
  T285 --> T286
  T286 --> T287 & T288 & T289 & T290 & T291
  T287 & T288 & T289 & T291 --> T292
  T290 --> T293
  T292 & T293 --> T294
  T292 --> T295 --> T296
  T287 & T288 & T289 & T292 --> T297
  T294 & T296 & T297 --> T298 --> T299 --> T300
```

> [!note] Approved 2026-11-19
> The human approved the five live checks you run in Obsidian and VS Code, in one sitting on a scratch vault outside this repo, as the gate for every later task; and that Compass then installs Fountain into every project with an Obsidian vault, listing it as switched on when it first installs it, so a plugin you later turn off stays off (unless check 4 shows Obsidian drops that entry by itself).

## Goal

Fountain is a plain-text screenplay format. Fountain (by bgrundmann) is also the name of an Obsidian plugin that writes and previews it, and BetterFountain is the VS Code extension the human already uses for it. This plan builds what [[specs/human-surface/SPEC-032-screenplays-in-the-vault|Screenplays Live in the Vault (SPEC-032)]], the spec (what we need), asks for, along the six choices (forks) the human approved in [[research/human-surface/RESEARCH-screenplays-in-the-vault#Forks]]: Fountain by bgrundmann is the Obsidian plugin; scripts stay `.fountain` on disk; Obsidian notes link in with the extension written (`[[pilot.fountain]]`) and scripts link out with `[[>target]]`, the Fountain plugin's link written inside a script; Compass bundles the plugin's release files and widens its installer beyond Compass Review; Compass's own tools change only where a live check shows the need; agents follow a rule list and a text check that needs no parser.

The first five live checks are confirmed in [[research/human-surface/RESEARCH-screenplays-in-the-vault#Live check results]]. Stage 2 uses their results; check 6 verifies the text checker before acceptance. Findings are cited by the research's labels (A1 to E9), each glossed where it is used.

## The waves

**Stage 1** establishes the editor behavior with a bundled Fountain 0.34.3, a scratch-vault kit and five live checks. All five passed; their recorded results have human confirmation. Scripts use LF, and adding a plugin entry to a running Obsidian requires an app reload before another plugin switch can overwrite the listing.

**Stage 2** supplies the editing skill, bundled-plugin installation and reload, a doctor row and a text check. Live check 6 and acceptance in this vault precede release; acceptance in one other project completes the stage. The human owns the release and project-selection gates.

## Current State

The baseline below is read against `36b30f3`. Stage 2's task details are verified against `d12fd09` and name the work already present.

- `plugin/cli/review_surfaces/obsidian.py:29-32` names one plugin: `PLUGIN_ID = "compass-review"`, `PLUGIN_FILES`, and `install_plugin`, `plugin_state`, `plugin_current`, `shipped_plugin_dir` and `doctor` all assume it. `install_plugin` (`:240-282`) copies the files atomically, appends the id to `community-plugins.json` keeping other entries, and leaves a list that does not parse untouched.
- `plugin/cli/review_surfaces/obsidian.py:137-143`: a review installs Compass Review on demand, without Bases views. `install` (`:285`) and `prepare` (`:166`) install plugin and Bases views; `reviewlib.install` (`plugin/cli/reviewlib.py:761`) runs every surface's `install`, and `self_update.py:447-457` calls it after copying `plugin/obsidian/` into `.claude/obsidian/`.
- The setup and update skills copy the whole `plugin/obsidian/` folder (`plugin/skills/setup/SKILL.md:89-90`, `plugin/skills/update/SKILL.md:71-72`), and `self_update.py:434-439` copies every `plugin/skills/*/` folder, so a new `plugin/obsidian/fountain/` and a new `plugin/skills/fountain/` ship with no copy code changed.
- `plugin/cli/commands/doctor.py:656-661` makes one `<surface> review` row per surface from `reviewlib.doctor_rows`.
- `install_plugin` checks only that a `.obsidian/` folder exists (`obsidian.py:250`), and `prepare` creates one when no vault holds the project (`:171-174`).
- `.gitattributes` sets `* text=auto eol=lf`, so git rewrites line endings of any text file committed here unless a path opts out.
- `plugin/cli/tests/test_doctor.py:685,716,776,1553,1624` count 16 doctor rows and `:902` lists the rows of every run; `test_review_editor_selection.py:371` expects the listing `["compass-review"]` after `review --editor obsidian`; `test_review_post_build.py:105` replaces `shipped_plugin_dir` with a no-argument function; `test_self_update.py:310-325` ships only Compass Review and expects `["dataview","compass-review"]`.
- BetterFountain's `big_fish_crlf.fountain` and `brick_and_steel_crlf.fountain` at commit `4f109ec` hold LF line endings only (its repo normalizes them), so a CRLF test file has to be made by the kit. BetterFountain 1.14.3 is installed here; the research read 1.14.2.
- Fountain 0.34.3 is the latest release (2026-08-29), MIT; its assets are `main.js` (sha256 `4a8815180e5fb35bbf03870579352360e5f0ab6dcd2b8ac560a331cb5924ea8a`), `manifest.json` (`797ede0e7ea10cfa5b82b087e67988a04f9a6a123b6e8fa8b175be49a5e9581f`) and `styles.css` (`cfdc14afce627463150ae8edde35e5b2a37d55056ee581a42b9fa3771457fe2c`), read through `gh release view` on 2026-11-19.
- This repo's vault already has `.compass/.obsidian/` with Compass Review on.

## Desired End State

- In every project with an `.obsidian/` folder, an update installs the Fountain 0.34.3 bundle with its license, or preserves a newer installed version [guess]. A first installation lists Fountain as enabled when the enabled-plugin list and conflict settings are readable and no other enabled plugin owns the extension; otherwise doctor names the repair. Later installs preserve an intentional disable. Doctor shows an `obsidian fountain` row.
- A `.fountain` file opens in Obsidian's Fountain view and in VS Code's BetterFountain, and round-trips with the byte changes Stage 1 recorded and no others.
- An Obsidian note's `[[pilot.fountain]]` opens the script; the script's `[[>target]]` opens the note.
- An agent about to edit a script loads the `fountain` skill, edits by its rules, and runs `compass fountain-check` for TASK-295's structural and byte checks. A clean edit produces no diagnostic. The agent also inspects the diff for rules that depend on how the editors parse a line.
- `plugin/.claude-plugin/plugin.json` carries a new minor version, pushed, and the projects on this machine run it.

## What We're NOT Doing

- Making scripts full vault documents: no index lines, tag index entries or reading of links inside scripts (fork 5, option 3).
- Fountain Reference Panel or any second third-party plugin (fork 3, option 2).
- Downloading plugins at install time (fork 4, option 2).
- Any screenwriting feature beyond what Fountain and BetterFountain give (spec Non-Goals).
- Committing BetterFountain's sample screenplays, which are third-party scripts: the kit downloads them into the scratch vault at run time.
- Writing the other project's path, name or details anywhere in Compass.

## Prerequisites

- Obsidian desktop and VS Code with BetterFountain installed on this machine, and `code` on the PATH.
- `gh` signed in, to download the release files.
- No other plugin in the scratch vault registers `.fountain` (the kit's vault holds none).

## Overlap with the idea-tracking plan

The plan for [[SPEC-033-ideas-keep-their-status|Ideas Keep Their Status (SPEC-033)]] ([[PLAN-030-ideas-keep-their-status]], its TASK-272 to TASK-284) ships a `.base` file through the same installer. Files both plans may touch, and the rule for each:

| File | This plan | Rule |
|---|---|---|
| `plugin/cli/review_surfaces/obsidian.py` | TASK-293 adds the bundled-plugin list and leaves `BASE_FILES` and `install_bases` as they are | whichever lands second rebases; PLAN-030's edit to `BASE_FILES` and this plan's plugin functions sit in separate functions |
| `plugin/cli/commands/doctor.py`, `plugin/cli/reviewlib.py` | TASK-293 adds the `obsidian fountain` row | same; rows are appended, never reordered |
| `plugin/cli/tests/test_doctor.py`, `test_review_editor_selection.py`, `test_review_post_build.py`, `test_self_update.py` | TASK-293 updates the row count, the listing and the stubs named in Current State | second to land rebases and recounts doctor rows |
| `plugin/skills/setup/SKILL.md`, `plugin/skills/update/SKILL.md` | TASK-294 names the Fountain step | same |
| `plugin/skills/obsidian/SKILL.md` | TASK-292 adds one row to the link table | PLAN-030 appends properties keys to its frontmatter block; separate sections, second to land rebases |
| `plugin/cli/maincli.py` | TASK-295 appends one `COMMAND_SPECS` entry | append-only; second to land rebases |
| `plugin/.claude-plugin/plugin.json` | TASK-299 bumps the minor version | the second release takes the next minor number |

TASK-293 also extends the existing review-surface tests and Obsidian JavaScript harness; its file list names both.

## Phases

### Wave 1 (detailed): prove it on the real editors

- [x] TASK-285: Bundle Fountain 0.34.3 with its license - complexity: S, depends_on: none, files: [plugin/obsidian/fountain/main.js, plugin/obsidian/fountain/manifest.json, plugin/obsidian/fountain/styles.css, plugin/obsidian/fountain/LICENSE, .gitattributes, README.md, plugin/cli/tests/test_obsidian_bundled_fountain.py]
  - `gh release download 0.34.3 -R bgrundmann/obsidian-fountain` into `plugin/obsidian/fountain/`; `LICENSE` from the repo at tag `0.34.3`, byte for byte. `.gitattributes` gains `plugin/obsidian/fountain/** -text` and `plugin/cli/tests/fixtures/fountain/** -text`, so git never rewrites these bytes or the test scripts' line endings. The README's License section gains one line: Compass bundles the Fountain Obsidian plugin 0.34.3 by bgrundmann under the MIT license, text in `plugin/obsidian/fountain/LICENSE`.
  - Automated verification: the new test asserts the SHA-256 of each of the three release files equals the digest in Current State, `manifest.json` reads `id` `fountain` and `version` `0.34.3`, and `LICENSE` begins `MIT License`; `git check-attr text plugin/obsidian/fountain/main.js plugin/cli/tests/fixtures/fountain/pilot.fountain` prints `unset` for both; `grep -n "Fountain" README.md` shows the line; `python -m pytest plugin/cli/tests -q` passes.
  - Manual verification: none.

- [x] TASK-286: The live-check kit: a scratch vault, test scripts and fingerprints - complexity: M, depends_on: TASK-285, files: [bench/fountain/livecheck.py, bench/fountain/tests/test_livecheck.py, plugin/cli/tests/fixtures/fountain/pilot.fountain]
  - `pilot.fountain` holds every construct the research names: a title page with an indented continuation line, a `# Snippets` section, nested `/* /* */ */` boneyard, `[[>links]]` pointing at the kit's note, a Fountain note `[[a note]]`, `=` synopses, dual dialogue with `^`, a `#1#` scene number, a transition, `>THE END<`, and a dialogue block held together by a two-space line.
  - `livecheck.py`, standard library only, with subcommands:
    - `setup <dir> [--offline]`: builds the scratch vault: `pilot.fountain` and three variants made from it at run time (`pilot-crlf`, `pilot-bom`, `pilot-no-final-newline`), BetterFountain's `big_fish_crlf.fountain` and `brick_and_steel_crlf.fountain` downloaded from its repo at commit `4f109ec` (skipped with `--offline`) and saved as they come, plus a CRLF copy of each made by the kit, a `links.md` note holding `[[pilot.fountain]]`, `[[pilot]]`, `![[pilot.fountain]]` and `[[missing.fountain]]`, `.obsidian/plugins/fountain/` and `.obsidian/plugins/compass-review/` copied from `plugin/obsidian/`, `community-plugins.json` listing both, `.vscode/settings.json` with `fountain.general.numberScenesOnSave` off, and the baseline fingerprints in `<dir>/.livecheck/`. It refuses a folder that is not empty and has no `.livecheck/`.
    - `open <dir> <script> [--editor obsidian|vscode|both]`: opens the script through `obsidian://open?path=<absolute path>` and `code <dir> -g <path>`, so VS Code reads the folder's settings.
    - `scenes <dir> on|off`: sets `fountain.general.numberScenesOnSave` in the folder's VS Code settings.
    - `hash <dir> --step <name>`: fingerprints every script, appends the step to `<dir>/.livecheck/steps.jsonl`, and prints one line per script, `unchanged` or `changed` with its CRLF, LF and lone-CR counts, byte-order mark, final newline, and the first 20 lines of the diff.
    - `listing <dir> [--add <id> | --remove <id>]`: prints `community-plugins.json`, or edits it the way the installer does (atomic write, other entries kept, a list that does not parse left untouched and named).
    - `report <dir>`: a markdown table, one row per script, one column per step.
    - `versions`: the bundled Fountain version and BetterFountain's version from `code --list-extensions --show-versions`.
  - Automated verification: `python -m pytest bench/fountain/tests -q` passes: `setup --offline` builds the tree and listing named above and the CRLF, BOM and no-final-newline variants differ from `pilot.fountain` only in those bytes; `setup` refuses a non-empty foreign folder; `hash` on an untouched vault reads `unchanged` for every script; one CRLF line turned LF, a byte-order mark removed, a final newline added and one changed character each read `changed` with the matching counts; `listing --add` keeps the other ids and leaves an unparseable listing byte-identical; `scenes on` then `scenes off` leaves the setting off and the rest of the settings file unchanged; `report` renders a row per script; the fixture holds each construct listed above; one test runs `setup` online, downloads both samples and finds CRLF in the kit-made copies, and is skipped when GitHub cannot be reached. `python bench/fountain/livecheck.py setup <scratch> --offline` then `hash <scratch> --step baseline` prints `unchanged` for every script.
  - Manual verification: none.

- [x] TASK-287: Live check 1, round-trip hashes - complexity: S, depends_on: TASK-286, files: [.compass/research/human-surface/RESEARCH-screenplays-in-the-vault.md]
  - The agent runs `setup` (online) in a scratch folder outside the repo and `versions`, then walks the human through each step and runs `hash --step <name>` after it: open the folder as a vault in Obsidian and switch on Fountain; open and close every script in Obsidian; type and delete one character in each and let Obsidian save; the same two steps in VS Code; then the agent runs `scenes on` and the human repeats the type-and-delete step in VS Code.
  - **Pass:** open and close change no fingerprint in either editor; type, delete and save change none with `numberScenesOnSave` off. Recorded as facts, not failures: a change of line endings, byte-order mark or final newline, and scene numbers BetterFountain adds with `numberScenesOnSave` on; each becomes a rule in TASK-292. **Fail:** any other byte change; the plan stops and forks 1 and 2 return to the human with the diff.
  - The agent appends `## Live check results` to the research: date, Obsidian, Fountain and BetterFountain versions, the `report` table, and the confidence of finding B3 (line endings after an Obsidian edit) moved to what the check showed. Each result is one table row whose first cell is its id: `1.1`, `1.2`, and so on for check 1.
  - Automated verification: `grep -n "## Live check results" .compass/research/human-surface/RESEARCH-screenplays-in-the-vault.md` finds the section, and `grep -cE '^\| 1\.[0-9]+ \|'` on the same file counts one row per script per step; `python .claude/cli/compass validate` reports nothing new for the research.
  - Manual verification: the human performs the editor steps and confirms the recorded table matches what he did.

- [x] TASK-288: Live check 2, links on the current Obsidian build - complexity: S, depends_on: TASK-286, files: [.compass/research/human-surface/RESEARCH-screenplays-in-the-vault.md], lessons: [LESSON-obsidian-bare-link-creates-stray-note]
  - In the scratch vault with Fountain on, the human clicks each link in `links.md` and the `[[>links]]` link inside `pilot.fountain`, types `[[pil` in a note, opens the script's backlinks pane and the graph with attachments shown, then renames `pilot.fountain` and `links.md` in Obsidian. The agent lists the vault folder after each click, since a click on a missing target creates a file.
  - **Pass:** `[[pilot.fountain]]` opens the script in Fountain's view, and `[[>links]]` opens `links.md`. Recorded as facts: whether the `[[` suggester lists the script, whether the backlinks pane lists `links.md`, whether the graph shows a node, what `[[pilot]]` and `![[pilot.fountain]]` do, whether "Show all file types" is needed, whether `[[missing.fountain]]` leaves `missing.fountain` or `missing.fountain.md` on disk, and whether each rename rewrites the link pointing at the renamed file. **Fail:** `[[pilot.fountain]]` does not open the script; fork 3 returns to the human.
  - Automated verification: `grep -cE '^\| 2\.[0-9]+ \|'` on the research counts one row per item above, and `grep -n "settled"` finds the backlinks and graph-node contradictions marked settled.
  - Manual verification: the human performs the clicks and confirms the recorded rows.

- [x] TASK-289: Live check 3, an agent's edit reloads in both editors - complexity: S, depends_on: TASK-286, files: [.compass/research/human-surface/RESEARCH-screenplays-in-the-vault.md]
  - With `pilot.fountain` open in Fountain's view, in a second Obsidian pane, and in VS Code, the agent changes one dialogue line with its Edit tool. The human then types one word in the Obsidian pane and later one in VS Code; the agent runs `hash` after each.
  - **Pass:** the agent's line shows in all three views without reopening, and after both human edits the file holds the agent's line and both words. **Fail:** any view keeps the old text or saves it back; the fountain skill then tells agents to edit only scripts closed in the editors, and the human hears this before TASK-292.
  - Automated verification: `grep -cE '^\| 3\.[0-9]+ \|'` on the research counts a row per view plus the final diff.
  - Manual verification: the human watches the three views and types the two words.

- [x] TASK-290: Live check 4, install the way Compass will - complexity: S, depends_on: TASK-286, files: [.compass/research/human-surface/RESEARCH-screenplays-in-the-vault.md]
  - Part one, before Obsidian opens: a fresh `setup` vault whose listing holds both plugins; the human opens it, turns off restricted mode if asked, and the agent records whether Fountain is on with no further step. Part two, with Obsidian running: `listing --remove fountain`, reload, then `listing --add fountain` while Obsidian stays open (an update landing mid-session); the human switches Compass Review off and on; the agent runs `listing` to see whether Obsidian kept `fountain`, and records whether Fountain loads before and after "Reload app without saving". The agent also reads the Custom File Extensions plugin's id and settings file from its repo, since finding A3 (only one plugin can own `.fountain`) says that plugin set to `.fountain` crashes Fountain.
  - **Pass:** with the files and the listing in place, a reload, or the switch the human flips, opens `.fountain` in Fountain's view. Recorded as facts, for TASK-293's enable steps: whether Obsidian rewrites the listing from memory and drops an entry added while it runs, and which step the human needs. **Fail:** Fountain never loads from files Compass placed; fork 4 returns to the human.
  - Automated verification: `grep -cE '^\| 4\.[0-9]+ \|'` on the research counts a row per step, each holding the listing printed after it.
  - Manual verification: the human flips the switches and reloads.

- [x] TASK-291: Live check 5, the two previews side by side - complexity: S, depends_on: TASK-286, files: [.compass/research/human-surface/RESEARCH-screenplays-in-the-vault.md]
  - The human opens each script in BetterFountain's preview and in Fountain's read-only view and names every element the two show differently; the agent records them against finding B4 (the syntax the two parsers read differently).
  - **Pass:** each difference is one finding B4 names, or a new one that becomes a rule in TASK-292. **Fail:** one preview drops text the other shows outside boneyard, notes and snippets; the plan stops and fork 1 returns to the human.
  - Automated verification: `grep -cE '^\| 5\.[0-9]+ \|'` on the research counts a row per difference, each naming the B4 item it matches or "new".
  - Manual verification: the human compares the previews.

**Stage 1 gate: passed.** The five results have human confirmation (`d12fd09`); Stage 2 carries their implementation and acceptance checks.

### Wave 2 (detailed): ship the screenplay workflow

> [!IMPORTANT]
> You decide: approve these task details, including preserving a newer installed Fountain version [guess], an 800-word limit for the fountain skill [guess], and a one-use reload request handled by Compass Review [guess]? Approval binds those choices; push and installation in other projects retain their human gates.

The five confirmed checks in [[research/human-surface/RESEARCH-screenplays-in-the-vault#Live check results]] establish LF scripts, extension-bearing links, edits that reload in open editors, and an app reload after adding a plugin entry. Stage 2 ends with acceptance in a second project. TASK-296 and TASK-298 must pass before release.

- [ ] TASK-292: Give agents the Fountain editing rules - complexity: M, depends_on: TASK-287, TASK-288, TASK-289, TASK-291, files: [plugin/skills/fountain/SKILL.md, plugin/skills/obsidian/SKILL.md, plugin/cli/tests/test_fountain_skill_text.py], lessons: [LESSON-obsidian-bare-link-creates-stray-note]
  - Create the `fountain` skill with a description that triggers before reading, writing or editing `.fountain`. Keep it within 800 words [guess]. Add one row to the obsidian skill's link table directing script work to it. A Fountain title page, when present, comes first; scripts carry no YAML properties block.
  - Carry finding D1's rules: preserve line breaks, blank lines and two-space lines; uppercase cues need a preceding blank line and following dialogue; `!` forces action; retain scene-heading prefixes and forced headings, scene numbers, transitions ending `TO:`, centered `>text<`, sections, synopses and underline syntax. Preserve characters without typographic substitution. Keep notes on one line and boneyards closed. Use known title-page keys and indent continuations at least three spaces or a tab. Keep `^` at the end of a dual-dialogue cue. Avoid adding nested boneyards; retain existing text and explain the preview difference.
  - Use LF for scripts. Separate an existing script's CRLF-to-LF conversion from a scene edit, retain its BOM and final-newline state, and establish the LF baseline before checking the scene edit. Ordinary saves preserve those two states; renaming a linked note can remove the script's BOM, so inspect script diffs after renames. Keep BetterFountain's `fountain.general.numberScenesOnSave` off for a text-only edit; enabling it appends scene numbers.
  - Notes link with the `.fountain` extension; scripts link out with `[[>target]]` or its alias form, followed in Fountain's read-only view. A plain `[[...]]` inside a script is a note. A bare note link can create a stray `.md`; an embed shows a file card; a missing script link creates an empty script in the markdown editor. Create scripts explicitly. Inbound backlinks and attachment graph nodes work; outbound script links remain outside Obsidian's index. Note renames rewrite script links, and script renames require accepting Obsidian's link-update prompt.
  - Edits may occur while the script is open in both editors, as check 3 confirms. Preserve the known preview differences: title-page presentation, nested boneyards, notes and links, snippets and scene-number display. Run `compass fountain-check` after every edit, using `HEAD` only when it matches the established LF baseline, otherwise an LF `--before` snapshot taken before the scene edit; inspect the diff as well, since the check cannot diagnose parser-dependent action/cue changes.
  - Automated verification: `python -m pytest plugin/cli/tests/test_fountain_skill_text.py -q` checks the trigger, rule topics, LF and rename guidance, command forms, link-table pointer and word limit. TASK-296 verifies behavior with an agent using the skill.
  - Manual verification: in TASK-296, the human checks that the rules are understandable and that the clean edit preserves both previews.
  - Entry point: the `fountain` skill when an agent opens a `.fountain` file.

- [ ] TASK-293: Install bundled plugins and reload Obsidian after enabling one - complexity: L, depends_on: TASK-285, TASK-290, files: [plugin/cli/review_surfaces/obsidian.py, plugin/cli/reviewlib.py, plugin/cli/commands/doctor.py, plugin/cli/commands/self_update.py, plugin/obsidian/compass-review/main.js, plugin/obsidian/compass-review/manifest.json, plugin/obsidian/tests/test_main.js, plugin/cli/tests/test_obsidian_bundled_plugins.py, plugin/cli/tests/test_doctor.py, plugin/cli/tests/test_review_surfaces.py, plugin/cli/tests/test_review_editor_selection.py, plugin/cli/tests/test_review_post_build.py, plugin/cli/tests/test_self_update.py]
  - Complete: the Fountain 0.34.3 bundle and its license (`9561a44`), and byte-preserving copying into the installed asset tree (`1e91867`). Use the existing copy path and `plugin/cli/tests/test_obsidian_bundled_fountain_install.py`.
  - Add `BUNDLED_PLUGINS` entries carrying id, files and whether reviews need the plugin. Compass Review retains its three files and re-enabling behavior; Fountain carries its three release files and `LICENSE`. Parameterize `plugin_state`, `plugin_current` and `shipped_plugin_dir` with an id defaulting to `compass-review`; preserve existing call signatures and no-argument test stubs. `install` and `prepare` install the bundle and then Bases; review `configuration` installs Compass Review alone. Keep `BASE_FILES`, existing Bases and selected-editor behavior intact: automatic installs include an existing Obsidian vault even when reviews use VS Code or Cursor. Setup's selected-editor path is completed in TASK-294.
  - Copy files atomically. Add Fountain to the enabled list only when its installation folder was absent. Later installs preserve a human-disabled Fountain. Preserve other ids and malformed or non-list listing bytes, report skipped writes, and let a missing plugin bundle leave the other plugins installable. Skip projects without an Obsidian vault except `prepare`, which already creates one. Leave a valid newer Fountain version and all its files in place [guess]; compare numeric version components, and report an unreadable version without overwriting that installation.
  - Before enabling Fountain, inspect enabled plugins other than Fountain for `registerExtensions` calls whose literal extension list contains `fountain`. Also inspect `obsidian-custom-file-extensions-plugin/data.json`: desktop `types`, plus `mobileSettings.types` when `mobileSettings.enabled` is true. A conflict copies Fountain but adds no enabled entry, changes no existing enable choice and names the owner. Unreadable conflict settings leave Fountain unenabled with a diagnostic.
  - After all files and enabled-list writes succeed, atomically publish a one-use reload request in Compass Review's plugin folder [guess]. Its existing polling loop waits for layout readiness and complete pending-review scanning and carried-state restoration before consuming a request. Serialize consumption across overlapping polls, then invoke `app:reload` when an added plugin is absent from the running enabled set. On startup, already-loaded additions acknowledge the request without another reload. Consume only a well-formed request for installed bundled ids still present in the enabled list; preserve a later disable and prevent repeated reloads. Confirm pending editor writes and review notes, comments and verdicts are persisted before reload. Make `saveCarried` report success or failure; its existing caught write error must block this reload. If persistence cannot be confirmed or reload fails, retain a visible recovery step. Bump Compass Review's manifest version so its existing version watcher loads the handler. The existing app-reload command is at `7a9ca74`; `reloadWhenUpdated` at `ebac800` reloads Compass Review alone.
  - If Compass Review is off, restricted mode is on, or reload is unavailable, print the recovery sequence: trust the vault or enable community plugins, then run "Reload app without saving" before touching plugin switches; if the entry was dropped, switch Fountain on in Settings. Carry install problems and the reload step through `self_update._apply` into both local and repository update notices, including a same-version refresh. A disk listing alone proves listing state, not a loaded view.
  - Add optional `extra_doctor_rows(compass_vault)` with complete row labels, preserving existing `<surface> review` labels and their order. Append `obsidian fountain`: OK when no Obsidian vault exists; WARN for missing/incomplete files with `compass review --install`; WARN for off or pending reload with the sequence above; WARN for a conflict naming its owner; OK when installed and listed, naming the version and the reload/trust caveat. Doctor stays read-only and WARN retains exit 0.
  - Automated verification: temporary-vault tests cover exact four-file bytes, one enabled entry, existing ids, repeated installs, disabled and newer copies, numeric version ordering, malformed listings and manifests, missing bundles, both conflict forms, disabled conflicts, Fountain's own registration, no-vault skips, nested-vault discovery, review-only installation, Bases preservation, selected-editor installs, and every doctor state. Exercise real `self-update` paths and same-version notices. Run `python -m pytest plugin/cli/tests -q`; update row-count and label assertions from the code's 17-row fixtures, including `test_review_surfaces.py`. Run `node --test plugin/obsidian/tests/test_main.js`: request delivery, one reload, already-loaded startup, state retention, later disable, malformed request, failed save/reload and repeat polling each have a behavioral assertion. Delay startup scanning after a plugin-version reload and overlap polls: carried notes survive, editor writes finish before reload, and the app reloads once.
  - Manual verification: in a scratch vault, install before first open and during a running Obsidian session. Confirm trust loads Fountain, automatic reload loads a new entry before another plugin toggle, that toggle retains Fountain, and a later install leaves Fountain off after an intentional disable. Exercise the recovery sequence with Compass Review off and confirm an unsent review note and saved script edit survive reload. Record results without machine identifiers.
  - Entry point: `compass review --install` and `compass self-update --force`.

- [ ] TASK-294: Make setup and update explain Fountain installation - complexity: M, depends_on: TASK-292, TASK-293, files: [plugin/skills/setup/SKILL.md, plugin/skills/setup/verify.md, plugin/skills/update/SKILL.md, plugin/cli/tests/test_fountain_skill_text.py]
  - Keep the existing whole-tree copies. After setup chooses the review editor, run `compass review --install --selected` so a project with an Obsidian vault receives Fountain even when another editor handles reviews; Obsidian `prepare` supplies the vault when selected. Update already runs that command.
  - Name the automatic app reload, first-open trust step and fallback sequence from TASK-293. Separate an `obsidian fountain` WARN requiring trust, reload or enabling from missing files, unreadable settings and extension conflicts, which need the printed repair. Update the setup verification side file and the update skill's restart wording so they distinguish live agent/hook refresh from Obsidian's reload.
  - Automated verification: `python -m pytest plugin/cli/tests/test_fountain_skill_text.py -q` checks command order, the verification side-file guidance and both kinds of WARN. TASK-293's integration tests cover the command's installed result.
  - Manual verification: follow setup with VS Code selected and an existing Obsidian vault, then update with Obsidian running; the printed steps lead to an open Fountain view.
  - Entry point: `/compass:setup` and `/compass:update`.

- [ ] TASK-295: Check a Fountain edit against its earlier bytes - complexity: M, depends_on: TASK-292, files: [plugin/cli/commands/fountain_check.py, plugin/cli/maincli.py, plugin/cli/tests/test_fountain_check.py, plugin/cli/tests/fixtures/fountain/breaks/]
  - Implement `compass fountain-check <file> [--before <path> | --rev <git rev>]` with the standard library and register it in `COMMAND_SPECS`. Default to the tracked file at `HEAD`; read revision bytes through git without text-mode newline conversion. Missing files, missing revision baselines, invalid UTF-8 and conflicting options return a clear diagnostic and exit 1. A new script requires `--before`; never silently compare it with empty text. Read only, with no parser dependency.
  - Report one sentence per break with file, 1-based line and code: unmatched boneyard opening, an existing two-space line emptied, an added plain Fountain note whose target resolves to a vault document, a title page displaced from the beginning, changed line endings, changed BOM, and changed final-newline state. Also reject non-LF script line endings, including an unchanged CRLF baseline. Separate LF normalization from the checked scene edit as TASK-292 specifies. Treat an initial BOM as encoding, and use nested delimiter accounting so the balanced nested fixture is not reported as unclosed; its rendering limitation remains a skill rule.
  - Align changed lines so inserting text above a two-space line does not report it as lost. Resolve document-naming notes within the Obsidian vault containing the script; when none exists, use its enclosing Compass vault. A script outside either vault requires only the structural and byte checks. Cover the scratch kit's `.obsidian/` vault with no `.compass/`. Resolve aliases and heading suffixes; ordinary notes and `[[>target]]` are clean. Distinguish title-page movement from a title-value edit and dialogue containing a colon; scripts without title pages remain valid. Compare newline styles rather than counts so adding or deleting LF dialogue lines stays clean. Exit 1 on any break and 0 with no output on a clean edit; report all breaks in a run without rewriting either file.
  - Automated verification: `python -m pytest plugin/cli/tests/test_fountain_check.py -q` covers one defect per code, combined defects, line numbers, balanced nested boneyards, ordinary notes, aliases, unknown targets, allowed links, shifted two-space lines, title-value edits, scripts without title pages, clean LF line insertions and deletions, tracked CRLF history with an LF before-snapshot, BOM/no-final-newline preservation, CRLF and mixed endings, missing and untracked baselines, `--before`, default `HEAD`, older `--rev` and malformed arguments. Temporary Compass and Obsidian-only vaults verify target resolution, and a standalone script verifies the structural checks. A temporary git repository exercises the CLI dispatch and stored bytes. Hash both inputs before and after; they stay unchanged. Run the full CLI suite after registering the command.
  - Manual verification: TASK-296 checks the diagnostics against deliberate agent edits and their visible previews.
  - Entry point: `compass fountain-check <file>`.

- [ ] TASK-296: Run live check 6 with an agent using the skill - complexity: S, depends_on: TASK-292, TASK-295, files: [.compass/research/human-surface/RESEARCH-screenplays-in-the-vault.md]
  - In the scratch vault built by `bench/fountain/livecheck.py`, copy the CLI and fountain skill from TASK-292 and TASK-295 into its `.claude/cli/` and `.claude/skills/fountain/`, and verify their bytes match the source. Retain an LF baseline and independent copies for each TASK-295 defect, including non-LF input, plus one clean dialogue edit. Have an agent load that skill and produce each requested edit. Run the staged `python .claude/cli/compass fountain-check` with `--before` for each copy and inspect both editors for the clean edit.
  - Append check-6 rows to [[research/human-surface/RESEARCH-screenplays-in-the-vault#Live check results]]: defect, expected and actual code/line, exit code, clean-edit output, and whether the transcript shows the skill loaded. Keep transcript locations and machine identifiers out of the research. Every defect must be detected and the clean edit must be silent; resolve a failed check before TASK-298.
  - Automated verification: run the actual command over each independent copy; compare diagnostics and exit status with the expected row, and hash the baseline and checked input to confirm the command is read-only. The clean edit returns 0 with empty output. `python -m pytest plugin/cli/tests/test_fountain_check.py -q` passes.
  - Manual verification: the human confirms the check-6 table, the skill's usability and the clean edit in both previews.
  - Entry point: `compass fountain-check <file> --before <baseline>`.

- [ ] TASK-297: Document LF checkout and the attachment-only tool behavior - complexity: S, depends_on: TASK-287, TASK-288, TASK-289, TASK-292, files: [plugin/skills/fountain/SKILL.md, .compass/research/human-surface/RESEARCH-screenplays-in-the-vault.md]
  - Complete: `.gitattributes` supplies `* text=auto eol=lf` at `c533ab2`, and exempts bundled bytes and test fixtures at `9561a44`. Keep those rules. Document `*.fountain text eol=lf` for projects whose effective attributes permit CRLF checkout, preserving fixture exceptions and reviewing any existing script normalization separately.
  - Complete: registered hooks cover script writes (`9f83c5a7`, `c533ab25`); registration strips the manifest's markdown-only `if` fields, and `sync --hook` accepts vault paths without an extension filter. It runs sync and records an eligible write signal; artifact scans still read markdown only. Record this distinction and the conclusion against checks 1 to 3: editor reload needs no new hook, scripts remain attachment targets with no properties or outbound-link scan, explicit-extension links resolve, and the skill warns about bare links. Retain the existing sync and validate behavior.
  - Automated verification: `git check-attr text eol -- .compass/screenplays/sample.fountain plugin/cli/tests/fixtures/fountain/pilot.fountain` shows LF policy for the sample and `text: unset` for the fixture. In a temporary vault, exercise registered settings, `sync --hook` and validate: a script write reaches sync and its write signal, the script is absent from the artifact index, a note's explicit-extension link resolves, and a bare link is reported missing. Confirm the script-only folder adds no vault-document warning.
  - Manual verification: in TASK-298, confirm the committed LF sample has no checkout or editor round-trip churn, and the note opens it in Fountain's view.
  - Entry point: the fountain skill's checkout guidance; existing `compass sync --hook` and `compass validate`.

- [ ] TASK-298: Install and accept the workflow in this vault - complexity: M, depends_on: TASK-294, TASK-296, TASK-297, files: [.compass/screenplays/sample.fountain, .compass/research/human-surface/RESEARCH-screenplays-in-the-vault.md]
  - Verify the recorded local source resolves to this repository's `plugin/`, then run `python plugin/cli/compass self-update --force`. Keep install-generated local state separate from the sample and research changes. Create and commit an original LF sample in the script-only `.compass/screenplays/` folder, with a title page, scene, dialogue, two-space line and outward link to the research. Add its explicit-extension inbound link to the research, leaving scripts outside the vault index.
  - Run installed `doctor`, confirm the Fountain version and listed state, and perform any trust or reload step it names. Record baseline hashes and status before either editor opens the sample. Open it in both editors and follow the note's link and the script's read-only link, then ask an agent to edit a scene through the installed skill and checker. Inspect its transcript for skill loading without recording a transcript identifier.
  - Automated verification: `python -m pytest plugin/cli/tests -q` and `node --test plugin/obsidian/tests/test_main.js` pass. Installed `python .claude/cli/compass doctor --json` contains `obsidian fountain` with the expected version and no install failure. Installed `fountain-check .compass/screenplays/sample.fountain` returns 0 silently. Compare the script's bytes and scoped git diff before and after the editor round-trip: only the intended scene edit remains, with BOM/final-newline state and the two-space line preserved. Record acceptance rows in the research.
  - Manual verification: the human confirms both previews, both link directions, automatic reload or the recovery step, and the intended edit. Acceptance is required before TASK-299.
  - Entry point: `python plugin/cli/compass self-update --force`, followed by an agent edit of the sample.

- [ ] TASK-299: Release the feature and refresh installed projects - complexity: S, depends_on: TASK-298, files: [plugin/.claude-plugin/plugin.json]
  - Read the version at merge time and bump the next minor, then commit `Release X.Y.0: screenplays live in the vault`. Keep Fountain pinned at 0.34.3; Compass Review's handler version is changed in TASK-293. Push only on the human's word. Run `python bench/scripts/fleet_update.py` as a dry run, inspect its targets, then use `--apply` within the authorized fleet scope. Other machines receive the release at session start. Keep project names, paths and fleet output outside repository documents.
  - Automated verification: the manifest contains the expected next minor and the release diff contains only intended files; the CLI and Obsidian suites pass for the release commit. After the authorized push, the remote head matches the release. The fleet dry run writes nothing; each target's installed metadata shows the Compass release, and its doctor row separately shows Fountain 0.34.3 or a preserved newer version, with no install failures and pending human steps named explicitly.
  - Manual verification: the human authorizes the push and fleet targets and confirms any trust, conflict or reload steps the refreshed vaults require.
  - Entry point: `python bench/scripts/fleet_update.py`, then its authorized `--apply` run.

- [ ] TASK-300: Accept the released workflow in one other project - complexity: S, depends_on: TASK-299, files: [.compass/research/human-surface/RESEARCH-screenplays-in-the-vault.md]
  - Use the project and script the human names at execution; keep their identifiers out of this repository. Run that project's installed self-update from its repository channel and confirm the release version and Fountain doctor row. Complete the trust or reload step, establish an LF baseline separately if its script is CRLF, and record hashes before opening it in both editors.
  - Follow a note's explicit-extension link and the script's outward link in read-only view. Have an agent load the installed fountain skill, edit a scene and run the installed check. Record only anonymized pass/fail results and software versions under a second-project acceptance heading in the research.
  - Automated verification: the installed version matches TASK-299; doctor names Fountain; open/close hashes are unchanged; the installed checker exits 0 silently; the diff against the LF baseline contains only the intended scene edit with BOM, final newline and two-space lines preserved. Use a saved LF `--before` copy when the committed baseline is missing or still contains CRLF.
  - Manual verification: the human confirms the selected script opens and previews in both editors, links work, and the agent's edit appears without reopening. Every acceptance item passes before the task is complete.
  - Entry point: that project's `compass self-update --force`, followed by an agent edit through the fountain skill.

## Risks

- **Fountain has one maintainer and has been quiet for 12 weeks** (finding A2, the plugin's maintenance): the bundle is pinned, so a stall changes nothing until Obsidian breaks it; a newer upstream release is a one-task bump of TASK-285's files and digests.
- **CRLF breaks end-of-line markup in Fountain:** TASK-292 requires LF, TASK-297 documents checkout attributes, and TASK-298 and TASK-300 check the diff against an LF baseline. Any CRLF normalization is separate from a scene edit.
- **Compass updates revert a Fountain copy the human installed from Obsidian** (the cost fork 4 names): TASK-293 leaves a newer installed version in place [guess].
- **An agent edits a script without loading the skill:** the skill's description names `.fountain`, and TASK-298's acceptance asks an agent to edit a scene and checks its transcript for the skill; `compass guard`, the automatic step that stops an agent from emptying a vault file, still blocks gutting a script.
- **Obsidian drops a listing entry added while it runs:** check 4 confirms this. TASK-293 reloads the app after adding an entry and provides the trust/reload/enable recovery sequence when the handler cannot run.

## Inherited Questions (from spec)

- The spec's one question, whether an existing Obsidian plugin beats a Compass-built one, is resolved by fork 1: Fountain by bgrundmann. The five confirmed live checks support that choice.

## Record

### Intent and installer detail retained from 2026-11-19

```markdown
## Later (intent only)

- [ ] TASK-292: The `fountain` skill, loaded when an agent reads, writes or edits a `.fountain` file: finding D1's rules (what an agent keeps when editing a script), the rules the results of checks 1, 3 and 5 add, the link conventions (notes link with the extension, scripts link out with `[[>target]]`, no properties block in a script), and `compass fountain-check` after every edit; one row in the obsidian skill's link table points to it; a text test holds its rules and size - files: [plugin/skills/fountain/SKILL.md, plugin/skills/obsidian/SKILL.md, plugin/cli/tests/test_fountain_skill_text.py]
- [ ] TASK-293: The installer and doctor handle a list of bundled plugins - complexity: M, depends_on: TASK-285, TASK-290, files: [plugin/cli/review_surfaces/obsidian.py, plugin/cli/reviewlib.py, plugin/cli/commands/doctor.py, plugin/cli/tests/test_obsidian_bundled_plugins.py, plugin/cli/tests/test_doctor.py, plugin/cli/tests/test_review_editor_selection.py, plugin/cli/tests/test_review_post_build.py, plugin/cli/tests/test_self_update.py], commit-upfront: `obsidian.py` is shared with PLAN-030, so its shape is fixed now for both plans to merge against
  - `obsidian.py` gains `BUNDLED_PLUGINS`, one entry per plugin: id, files, and whether a review needs it. Compass Review keeps its three files and is re-enabled on every install as today; Fountain carries its three release files and `LICENSE`, and is listed as enabled when its folder was absent before the install. If check 4 shows Obsidian keeps an entry added while it runs, later installs leave the listing alone, so a plugin the human switched off stays off; if Obsidian drops such an entry, the doctor row's `off` fix and the update notice carry the switch-on step instead. `plugin_state`, `plugin_current` and `shipped_plugin_dir` take the plugin id, defaulting to `compass-review`, so their callers and tests stay as they are. `install` and `prepare` install every bundled plugin and then the Bases views; a bundled plugin whose shipped files are missing is skipped and named while the others still install; a review's on-demand install (`configuration`) installs Compass Review only.
  - Fountain is copied but not enabled, and the result line names the other plugin, when another enabled plugin owns `.fountain`: a plugin other than `fountain` whose `main.js` matches `registerExtensions\(\s*\[[^\]]*["']fountain["']`, or Custom File Extensions with `fountain` in its settings (id and settings file as check 4 read them). Only one plugin can own an extension. A Fountain copy whose installed `manifest.json` version is newer than the bundled one is left in place [guess: the human updated it in Obsidian].
  - A surface may answer `extra_doctor_rows(compass_vault)`; `reviewlib.doctor_rows` appends them and doctor names each by its own label. Obsidian's `obsidian fountain` row: OK with no Obsidian vault; WARN absent, with `compass review --install`; WARN off, with the enable steps check 4 found; WARN when another plugin owns `.fountain`, naming it; OK on, with the installed version.
  - Automated verification: the new test file, on temporary vaults: an install writes four Fountain files byte-equal to the bundle and lists `fountain` once, keeping other ids; a second install with `fountain` removed from the listing leaves it removed; a vault with a fake enabled plugin whose `main.js` calls `registerExtensions(["fountain"], ...)` gets the files, no listing entry, and a line naming that plugin; the bundled Fountain `main.js`, which itself calls `registerExtensions(["fountain"]`, never counts as a conflict; an installed manifest at `0.35.0` is left in place; a missing Fountain bundle still installs Compass Review; a review's `configuration` installs no Fountain files; doctor shows each `obsidian fountain` state above with its fix; an unparseable listing stays byte-identical. `python plugin/cli/compass doctor` in this repo shows the row; the four existing test files named in Current State pass with the doctor row count, the listing and the stub updated; `python -m pytest plugin/cli/tests -q` passes.
  - Manual verification: the human reads the doctor row's wording in this repo after TASK-298.
- [ ] TASK-294: The setup and update skills name the Fountain switch in the step they hand the human, and the update skill counts an `obsidian fountain` WARN, like the review row, as a step only the human can take - files: [plugin/skills/setup/SKILL.md, plugin/skills/update/SKILL.md, plugin/cli/tests/test_fountain_skill_text.py]
- [ ] TASK-295: `compass fountain-check <file> [--before <path> | --rev <git rev>]` compares a script with its earlier text (default `HEAD`) and reports, one sentence per break with its line and code, an unclosed `/*`, a two-space line emptied, an added plain `[[...]]` whose text names a vault document, a title page no longer first, and a changed line ending, byte-order mark or final newline; exit 1 on any break - files: [plugin/cli/commands/fountain_check.py, plugin/cli/maincli.py, plugin/cli/tests/test_fountain_check.py, plugin/cli/tests/fixtures/fountain/breaks/]
- [ ] TASK-296: Live check 6: in a scratch vault, an agent with the fountain skill makes one edit per rule the check names that breaks it, and one edit that keeps every rule; pass when the check reports each break and nothing on the clean edit - files: [.compass/research/human-surface/RESEARCH-screenplays-in-the-vault.md]
- [ ] TASK-297: From checks 1 to 3, decide whether a Compass tool changes (the sync automatic step on script writes, a validate hint for a bare link to an existing script, a `.gitattributes` note for scripts); no change unless a check showed the need, and the reason goes in the research - files: [.compass/research/human-surface/RESEARCH-screenplays-in-the-vault.md]
- [ ] TASK-298: Install here with `python plugin/cli/compass self-update --force` and accept in this vault: doctor shows Fountain, the human switches it on, a script committed at `.compass/screenplays/sample.fountain` (a folder holding only scripts, kept as the vault's example) opens in both editors, a note's link to it opens it, an agent edit through the skill passes `fountain-check` and its transcript shows the skill loaded, and after the round-trip `git status` shows only the agent's edit to that script
- [ ] TASK-299: Release: bump `plugin/.claude-plugin/plugin.json` to the next minor at merge time, commit "Release X.Y.0: screenplays live in the vault", push on the human's word, then `python bench/scripts/fleet_update.py` (dry run) and `--apply` so the Compass projects on this machine run it; other machines update at their next session start - files: [plugin/.claude-plugin/plugin.json]
- [ ] TASK-300: Accept in one other Compass project the human names at the time: its self-update pulls the release, doctor shows Fountain, the human switches it on, one of his scripts opens unchanged in both editors, a note links to it, an agent edits a scene through the skill and the check, and `git diff` shows only that edit
```

### Related plan text retained from 2026-11-19

```text
  T293 --> T294

updated: 2026-11-19

summary: "five live checks of the Fountain plugin in Obsidian and BetterFountain in VS Code come first, in one sitting; then Compass bundles Fountain 0.34.3, installs it into every project with an Obsidian vault, gives agents a fountain skill and a text check, and ships after acceptance here and in one other project"

  subgraph L["Later"]

    T293["293 Installer and doctor<br/>for bundled plugins"]

    T297["297 Tool changes the checks<br/>asked for, if any"]

  T287 & T291 --> T292

  T287 & T288 & T289 --> T297

Every behaviour the research reports was read from source code, so the six live checks it lists come first, and each later task names the check it rests on. Findings are cited by the research's labels (A1 to E9), each glossed where it is used.

**Stage 1** proves the approach on the real editors before any shipped behaviour changes. Compass first commits the plugin's release files, pinned to version 0.34.3, and a small kit that builds a scratch vault holding test scripts, the plugin, and a note linking to the scripts, and records a fingerprint (SHA-256 hash) of every script. You then run five checks in one sitting [guess: 45 minutes]: you open and edit the scripts in both editors while the kit tells which bytes changed; you click the links; you watch an agent's edit appear in both editors; you switch the plugin on the way an install leaves it; you compare the two previews. The stage ends at a gate: the results sit in the research document and you confirm them. A check that fails stops the plan and its fork comes back to you.

**Later** turns the results into the shipped feature: a skill agents load only when they touch a `.fountain` file, the installer and doctor (Compass's health check) rows for the bundled plugin, a text check after agent edits, any tool change the checks asked for, then acceptance in this repo, the release, and acceptance in one other Compass project the human names at the time.

Read against `36b30f3`.

Every other test this plan adds lives in a new file.

**Pause point:** when the five results sit in the research, the human confirms them; the Later tasks are detailed from those results.

- **Git rewrites line endings in projects that normalize them:** this repo's `.gitattributes` turns CRLF into LF on commit, and other projects may do the same. TASK-298 and TASK-300 check `git status` on a committed script after the round-trip; a churn found there goes to TASK-297's decision.

- **Obsidian drops a listing entry added while it runs:** check 4 measures it before TASK-293 writes its enable steps.

- The spec's one question, whether an existing Obsidian plugin beats a Compass-built one, is resolved by fork 1: Fountain by bgrundmann. Stage 1's checks confirm it on the real editors, and a failed check returns the fork to the human.
```

### Editing and reload criteria

```markdown
  - Create the `fountain` skill with a description that triggers before reading, writing or editing `.fountain`. Keep it within 800 words [guess]. Add one row to the obsidian skill's link table directing script work to it. Scripts have a Fountain title page first and no YAML properties block.
  - Edits may occur while the script is open in both editors, as check 3 confirms. Preserve the known preview differences: title-page presentation, nested boneyards, notes and links, snippets and scene-number display. Run `compass fountain-check` after every edit, using `HEAD` for a tracked script or a saved `--before` copy when no committed baseline exists; inspect the diff as well, since the check cannot diagnose parser-dependent action/cue changes.
  - After all files and enabled-list writes succeed, atomically publish a one-use reload request in Compass Review's plugin folder [guess]. Its existing polling loop consumes the request and invokes `app:reload` when an added plugin is absent from the running enabled set. On startup, already-loaded additions acknowledge the request without another reload. Consume only a well-formed request for installed bundled ids still present in the enabled list; preserve a later disable and prevent repeated reloads. Confirm pending editor writes and review notes, comments and verdicts are persisted before reload. Make `saveCarried` report success or failure; its existing caught write error must block this reload. If persistence cannot be confirmed or reload fails, retain a visible recovery step. Bump Compass Review's manifest version so its existing version watcher loads the handler. The existing app-reload command is at `7a9ca74`; `reloadWhenUpdated` at `ebac800` reloads Compass Review alone.
  - Align changed lines so inserting text above a two-space line does not report it as lost. Resolve document-naming notes within the Obsidian vault containing the script; when none exists, use its enclosing Compass vault. A script outside either vault requires only the structural and byte checks. Cover the scratch kit's `.obsidian/` vault with no `.compass/`. Resolve aliases and heading suffixes; ordinary notes and `[[>target]]` are clean. Distinguish title-page movement from a title-value edit and dialogue containing a colon. Exit 1 on any break and 0 with no output on a clean edit; report all breaks in a run without rewriting either file.
  - Automated verification: `python -m pytest plugin/cli/tests/test_fountain_check.py -q` covers one defect per code, combined defects, line numbers, balanced nested boneyards, ordinary notes, aliases, unknown targets, allowed links, shifted two-space lines, title-value edits, BOM/no-final-newline preservation, CRLF and mixed endings, missing and untracked baselines, `--before`, default `HEAD`, older `--rev` and malformed arguments. Temporary Compass and Obsidian-only vaults verify target resolution, and a standalone script verifies the structural checks. A temporary git repository exercises the CLI dispatch and stored bytes. Hash both inputs before and after; they stay unchanged. Run the full CLI suite after registering the command.
  - Automated verification: the installed version matches TASK-299; doctor names Fountain; open/close hashes are unchanged; the installed checker exits 0 silently; the diff against the LF baseline contains only the intended scene edit with BOM, final newline and two-space lines preserved. A missing committed baseline uses a saved `--before` copy.
  - Automated verification: temporary-vault tests cover exact four-file bytes, one enabled entry, existing ids, repeated installs, disabled and newer copies, numeric version ordering, malformed listings and manifests, missing bundles, both conflict forms, disabled conflicts, Fountain's own registration, no-vault skips, nested-vault discovery, review-only installation, Bases preservation, selected-editor installs, and every doctor state. Exercise real `self-update` paths and same-version notices. Run `python -m pytest plugin/cli/tests -q`; update row-count and label assertions from the code's 17-row fixtures, including `test_review_surfaces.py`. Run `node --test plugin/obsidian/tests/test_main.js`: request delivery, one reload, already-loaded startup, state retention, later disable, malformed request, failed save/reload and repeat polling each have a behavioral assertion.
```

### End-state wording retained from 2026-11-19

```text
- In every Compass project with an `.obsidian/` folder, an update leaves Fountain 0.34.3 in `.obsidian/plugins/fountain/` with its license, listed as enabled the first time, and doctor shows an `obsidian fountain` row.

- An agent about to edit a script loads the `fountain` skill, edits by its rules, and runs `compass fountain-check`, which reports each break the rules name and nothing on a clean edit.
```

### Acceptance wording

```markdown
  - Run installed `doctor`, confirm the Fountain version and listed state, and perform any trust or reload step it names. Open the sample in both editors and follow the note's link and the script's read-only link. Record baseline hashes and status, then ask an agent to edit a scene through the installed skill and checker. Inspect its transcript for skill loading without recording a transcript identifier.
```
