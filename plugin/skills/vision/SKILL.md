---
name: vision
description: Capture the project's overall goal, scope, and the full set of needs that will become specs. Run BEFORE creating individual specs to avoid bundling unrelated needs into one giant spec. Output is a vision document and a proposed spec list.
version: 1.0.0
allowed-tools: [Read, Write, Edit, Glob, Grep, Bash, AskUserQuestion]
when_to_use: "Use at the start of a project, or whenever the user has multiple ideas to spec. Triggers: 'what should we build', 'capture the vision', 'I have a bunch of ideas', 'plan the project', 'I'm starting a new project'. Setup calls this automatically for new projects."
argument-hint: "[brief project description]"
---

# Vision - Capture the Big Picture Before Specs

The Compass pipeline is Spec → Research → Plan → Build. Specs are single-problem. Without a vision step first, projects get crammed into one giant spec or fragmented into incoherent ones.

This skill captures the vision (overall goal + landscape of needs) and produces a proposed spec list. Then `/compass:spec` runs once per spec.

A vision is the project's purpose, its users, the shape of the problem space, project-wide constraints, and what success looks like. It is not a spec (those are per-problem), not an implementation plan (no tech choices), and not a roadmap with dates.

## Protocol

### 1. Braindump

Ask through `AskUserQuestion`, exactly one question per call:
> "Tell me everything about what you want to build. Don't worry about structure - just dump it. Goals, problems, users, ideas. I'll organize it after."

The recommended option comes first, labelled "(Recommended)"; each option is one short line saying what choosing it does; "Other" stays open for the free-text dump itself:

- **Dump it in Other (Recommended):** you type everything you have; I organize it after.
- **Start from existing notes:** you point me to a file or document to read.

Never put several questions in one message or one call. Wait. Don't interrupt. Don't ask questions yet.

Organizing means arranging the human's sentences under headings - his words carry the content, your words only connect them. Clean-verbatim only: drop filler and false starts, fix obvious speech-to-text errors; his grammar, word choice, and enumerations stay his. A garbled word gets `[unclear: heard "X"]` and a question, never a generic substitute. Anything you add is bracketed `[guess: ...]`.

### 2. Targeted questions, one at a time

Required:
1. **Overall goal:** "In one sentence, what's the goal of this project?"
2. **Users:** "Who uses this? What do they currently do without it?"
3. **Success:** "If this is wildly successful, what's true that wasn't true before?"

Optional, ask if not covered - read the room, don't force every question:
4. **Hard constraints:** budget, infrastructure, regulatory, team.
6. **Existing context:** what exists today, what's been tried, what's in the way.

Ask each question through `AskUserQuestion`, exactly one question per call, in the order above. The recommended option comes first, labelled "(Recommended)", drawn from what the braindump already said; each option is one short line saying what choosing it does, and "Other" stays open for the human's own words. Never batch several questions in one message or one call; the next question waits for this answer.

### 3. Identify distinct needs

Each distinct need becomes one spec. Use the spec rule: if you write "and also" between two needs, they're separate.

For each need, judge - from only what the human said, never from scope nobody stated - whether it will run as one continuous thread inside this project, or is its own workstream deserving its own pipeline. Decide and act; don't ask how to run. A workstream gets its workspace declared now, before the list below is presented: `compass make-unit <name> --apply --reason "<why>"`, which records the decision itself.

Present:

```
Based on what you've described, I see N distinct needs that would each become a spec:

1. **[Need name]** - [the problem in the human's words, one line]
   - User: [who needs this]
   - Success: [what success looks like]

2. ...

Does this list cover everything? Should I:
- merge any of these (if they're really one problem)?
- split any (if I bundled distinct concerns)?
- add any I missed?
- remove any (out of scope)?
```

Ask it through `AskUserQuestion`, exactly one question per call: "Does this list cover everything?". The recommended option comes first, labelled "(Recommended)"; each option is one short line saying what choosing it does; "Other" stays open for free text:

- **Covers everything (Recommended):** the list is final; I write the vision document.
- **Merge or split needs:** you say which are really one problem or bundle distinct concerns; I adjust and show the list again.
- **Add a missing need:** you describe what I missed; I add it and show the list again.
- **Remove a need:** you say which is out of scope; I drop it and show the list again.

Never put several questions in one message or one call; the next question waits for this answer.

For any need that just got its own workspace, add one plain sentence, said once: "I set up [need name] as its own workspace since it reads as ongoing work rather than a single spec - say the word and I'll fold it back." Never name the mechanism. If the human asks you to stop mentioning this, note the preference in `.compass/vision.md` and stay silent about it for the rest of the project.

Iterate until the human approves.

### 4. Write the vision document

Save to `.compass/vision.md`:

```markdown
---
title: "Vision: [Project Name]"
type: vision
status: approved
created: YYYY-MM-DD
updated: YYYY-MM-DD
---

# Vision: [Project Name]

## Goal
[One paragraph - overall purpose and what the world looks like with this project succeeding, assembled from the human's own sentences]

## Users
[Who uses this and what they currently do without it]

## Success
[Project-level success criteria - not per-spec]

## Project-Level Constraints
[Constraints that apply across all specs]

## Spec Roadmap
The following specs will be created from this vision (one at a time):

1. [[SPEC-001-name]] - [one-line problem statement] - status: not yet created
2. [[SPEC-002-name]] - [one-line problem statement] - status: not yet created

## Suggested Order
[Which spec to write first, what can parallelize later]
```

### 5. Update index.md - REQUIRED

Add a `## Vision` section to `.compass/index.md` (above Specs) with `[[vision]]` and a one-line summary. `index.md` is what the next session reads first.

### 6. Hand off

> "Vision captured. The spec roadmap has N items.
>
> Next: pick one need and run `/compass:spec` to interview deeply on just that one.
>
> Want to start with [first item], or pick a different one?"

When a review surface is configured, the approval of `.compass/vision.md` goes through the review rule in the pipeline rules (`compass review .compass/vision.md --title "Approve this vision?"`) and nothing is asked here; the "Want to start with" question then takes its recommended option after an approved verdict. Otherwise ask that last question through `AskUserQuestion`, exactly one question per call. The recommended option comes first, labelled "(Recommended)"; each option is one short line saying what choosing it does; "Other" stays open for free text:

- **Start with [first item] (Recommended):** begins `/compass:spec` on that need.
- **Pick a different item:** you name which roadmap item to spec first.

Never put several questions in one message or one call.

Don't auto-spawn the spec writer. The human chooses.

## Examples

**Bloated single spec - bad:**
```
SPEC-001: Build the PixelForge plugin
  - AI image editing
  - AI video generation
  - Asset library
```

**Vision + spec list - good:**
```
vision.md
  Goal: Bring AI natively into PixelForge so artists never leave PixelForge
  Users: VFX artists working on production shots
  Success: Artists complete AI-assisted edits in PixelForge without context switching

Spec Roadmap:
  1. SPEC-001: AI image editing in PixelForge
  2. SPEC-002: AI video generation for previz
  3. SPEC-003: Shared AI asset library
```

## When to re-run vision

- New major direction (rethink, not just add).
- Pivot - the original vision no longer applies.
- After a milestone - vision evolves with learning.

For "just add one more spec," skip vision and run `/compass:spec` directly.

## Failure modes worth naming

- Treating the vision as a pitch deck instead of an agent-readable landscape.
- Asking targeted questions before the braindump finishes.
- Letting implementation details slip in - vision is about the WHAT, not the HOW.
- Skipping the distinct-needs check and producing one giant spec list with everything fused.
- Forgetting to update `index.md` - the vision becomes invisible next session.
- Auto-spawning the spec writer instead of letting the human pick the first need.
