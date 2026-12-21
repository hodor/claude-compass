---
name: fountain
description: Use before reading, writing or editing any .fountain screenplay. Preserve Fountain syntax, script bytes and links across Obsidian Fountain and VS Code BetterFountain.
---

# Fountain screenplays

Keep scripts as plain-text `.fountain` files with no YAML properties block. Edits may occur while a script is open in both Obsidian and VS Code BetterFountain; both editors reload outside edits without reopening.

## Editing rules

- Preserve line breaks, blank lines and two-space lines. Two spaces alone hold dialogue or a Fountain note together. Never strip trailing whitespace. Preserve characters without typographic substitution, including smart quotes.
- An uppercase character cue needs a preceding blank line and following dialogue. Uppercase action followed by text can become a cue; `!` forces action. Keep `^` at the end of a dual-dialogue cue.
- Preserve scene-heading prefixes `INT`, `EXT`, `EST`, `INT./EXT`, `INT/EXT` and `I/E`, followed by a dot or space. Keep forced headings beginning with `.` and scene numbers such as `#1A#`.
- Keep transitions ending `TO:` and centered `>text<`. A line starting `>` without a closing `<` is a forced transition. Preserve sections (`#`), synopses (`=`) and `_text_` underline syntax, never italics.
- A title page, when present, comes first and ends at the first blank line. Use known keys such as `Title:`, `Credit:`, `Author:` and `Draft date:`. An unknown first key ends BetterFountain's title page. Indent continuation lines at least three spaces or a tab.
- Keep notes on one line. Close every boneyard `/* ... */`. An unclosed opener swallows the rest of the script. Add no nested boneyard. Retain an existing one and explain its preview difference below.

## Bytes and verification

Use LF line endings for scripts. Convert an existing script's CRLF to LF as a separate change from a scene edit, retaining its byte-order mark (BOM) and final-newline state. Establish the LF baseline before the scene edit. Ordinary saves preserve BOM and final-newline state. Renaming a linked note can remove the script's BOM, so inspect script diffs after renames.

Keep BetterFountain's `fountain.general.numberScenesOnSave` off for a text-only edit; enabling it appends scene numbers.

Run the fountain check after every edit, through `compass code`. Use `HEAD` only when its bytes match the established LF baseline:

```text
compass code -c "from compassapi import fountain; fountain.report('<script.fountain>', rev='HEAD')"
```

Otherwise, including untracked scripts or a committed CRLF version, save a byte-for-byte LF snapshot before the scene edit and pass it as `before`:

```text
compass code -c "from compassapi import fountain; fountain.report('<script.fountain>', before='<baseline.fountain>')"
```

Always pass `rev` or `before`. A clean edit prints nothing and exits 0; each break prints `<file>:<line>: <code>: <sentence>` and exits 1. Inspect the diff as well: the check cannot diagnose parser-dependent action/cue changes. Confirm the intended scene change, preserved BOM and final-newline state, and intact two-space lines.

## Vault links

- Notes link to scripts with the extension: `[[pilot.fountain]]`. A bare `[[pilot]]` can create a stray `pilot.md`. An embed `![[pilot.fountain]]` shows a file card. A missing script link creates an empty script in the markdown editor. Create scripts explicitly.
- Scripts link out with `[[>target]]` or the alias form `[[>target|label]]`; follow these links in Fountain's read-only view. Plain `[[text]]` inside a script is a Fountain note.
- Inbound backlinks work, and scripts appear as graph nodes with attachments shown. Outbound script links remain outside Obsidian's index.
- Note renames rewrite script links. When renaming a script, accept Obsidian's link-update prompt.

## Checkout and Compass tools

- When a project's git attributes can check files out with CRLF, add `*.fountain text eol=lf` to `.gitattributes`. Keep `-text` on fixture scripts whose bytes must not change. Review any existing script's line-ending normalization as its own change, apart from a scene edit.
- A script write reaches `compass sync --hook` and records its write signal. Compass reads only markdown for properties, index lines and outbound links, so a script stays an attachment target: no index entry, no properties check, no scan of the links inside it. Editors reload an outside edit with no extra hook.
- `compass validate` resolves a note's `[[pilot.fountain]]` and reports a bare `[[pilot]]` as a link to a missing document.

## Preview differences

Preserve the source text and explain these differences when comparing previews:

- Fountain shows title-page source lines, including keys; BetterFountain shows a formatted page of values.
- Fountain stops a nested boneyard at its first closing delimiter and exposes the remaining text; BetterFountain hides the whole nested boneyard.
- Fountain displays notes and clickable links; BetterFountain hides both as notes.
- A `# Snippets` section (text kept aside for reuse) has different heading capitalization in the two previews; its synopsis appears in both.
- Fountain displays scene numbers beside headings; BetterFountain's preview omits them.
