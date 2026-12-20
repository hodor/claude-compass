---
name: specs
description: Capture a braindump of ideas, break them into separate specs, and write them all in batch with minimal repeated questioning. Use when you have multiple specs in your head at once.
version: 1.0.0
allowed-tools: [Read, Write, Edit, Glob, Grep, Bash, Agent, AskUserQuestion]
when_to_use: "Use when the user has multiple specs to create. Triggers: 'I have a bunch of specs', 'multiple specs', 'braindump', 'organize my ideas into specs'."
---

# Specs - Braindump to Multiple Specs

For when the human has many ideas at once and shouldn't be asked the same setup questions N times. Batch shared context. One spec per concern. Never run the full spec interview per spec.

## Protocol

### 1. Capture the braindump

Ask through `AskUserQuestion`, exactly one question per call, the recommended option first and labelled "(Recommended)", each option one short line saying what choosing it does, and "Other" left open for free text. The question:

> "Tell me everything you have in your head about what you want to build. Don't worry about structure - just get it all out. I'll organize it into specs after."

- **I'll type it all out (Recommended):** the braindump arrives as free text through "Other"; I organize it into specs after.
- **I have a document to point you to:** you give the path; I read it as the braindump.

Never put several questions in one message or one call; the next question waits for this answer.

Organizing means routing the human's sentences to the right spec - each spec's Problem and Desired Outcome carry his words verbatim, per the `spec` skill's extraction rule; your words only connect them. A garbled word gets `[unclear: heard "X"]` and a question, asked the same way through `AskUserQuestion`, one question per call; anything you add is bracketed `[guess: ...]`. Each spec is placed into the topic tree per the `spec` skill's taxonomy review (step 5).

Wait for the response. Don't interrupt.

### 2. Propose the spec list

Identify distinct concerns from the braindump. Each becomes one spec. Draft each at its best-fit domain and run `compass placement <path>` on it, and across the batch on pairs of drafts that would share a domain. The batch is shown as a tree of where each spec would live, a candidate parent or pair marked with the evidence `compass placement` printed:

```
I see N specs:

specs/
  <domain>/
    1. **SPEC: [name]** - [one-line problem]
    2. **SPEC: [name]** - [one-line problem]   (pair with 1: shared craft)
  3. **SPEC: [name]** - [one-line problem]   (child of SPEC-NNN-parent)

Confirm, or tell me what to merge / split / remove?
```

Show the tree, then ask through `AskUserQuestion`, exactly one question per call: "Confirm this spec list?". The recommended option comes first, labelled "(Recommended)"; each option is one short line saying what choosing it does; "Other" stays open for free text:

- **Confirm (Recommended):** the list and its placements are final; I move on to shared context.
- **Merge:** you say which specs to combine; I revise the list.
- **Split:** you say which spec to divide; I revise the list.
- **Remove:** you say which specs to drop; I revise the list.

Never put several questions in one message or one call; the next question waits for this answer. Iterate until approved.

### 3. Capture shared context once

> "Shared questions for the whole batch:
> 1. Who is the user/audience?
> 2. Shared constraints (deadlines, budget, infrastructure)?
>
> (Skip any that don't apply.)"

Ask these through `AskUserQuestion`, exactly one question per call and in order: audience first, then constraints. The recommended option comes first, labelled "(Recommended)"; each option is one short line saying what choosing it does, including a "Skip, doesn't apply" option; "Other" stays open for free text. Never put several questions in one message or one call; the next question waits for this answer.

Save as shared context.

### 4. Write each spec lightweight

For each approved spec, write a draft at its confirmed placement using shared context + the braindump content for that spec. A confirmed child or pair runs the `spec` skill's step 5 move (`compass promote` or `compass make-domain`, then `compass move`) once its drafts exist. Ask only spec-specific questions that aren't already answered:
- What's the desired outcome for THIS spec?
- Anything specific to THIS spec not covered by shared context?

Save each as `status: draft`.

### 5. Batch review

```
N specs drafted (all status: draft):

1. [[SPEC-NNN-name]] - [one line]
2. [[SPEC-NNN-name]] - [one line]
...
```

When a review surface is configured, each drafted spec is reviewed one by one, in order, through the review rule in the pipeline rules (`compass review <spec file> <spec page> --title "Approve this spec?"`, the page made first through the `web-review` skill) and nothing is asked here. Otherwise ask through `AskUserQuestion`, exactly one question per call: "How do you want to review these specs?". The recommended option comes first, labelled "(Recommended)"; each option is one short line saying what choosing it does; "Other" stays open for free text:

- **Approve all (Recommended):** marks every spec approved.
- **Review one by one:** each spec is shown and approved on its own.
- **Approve some, refine others:** you name the ones to approve; the rest are refined.

Never put several questions in one message or one call; the next question waits for this answer.

Update statuses. Update `index.md` with all new specs.

### 6. Suggest order

```
Suggested order:
1. SPEC-NNN - foundation
2. SPEC-NNN, SPEC-NNN - parallel after #1
3. SPEC-NNN - depends on #2
```

## When NOT to use

- Single spec → `/compass:spec` (deep interview).
- Need deep clarity per spec → `/compass:spec` per spec.
- Specs are deeply interconnected → `/compass:spec` for the parent first.

## Failure modes worth naming

- Asking shared setup questions per spec instead of once.
- Spawning the full spec-writer per spec (hundreds of repeated questions).
- Collapsing multiple concerns into one spec to be efficient.
- Making implementation decisions in any spec.
- Skipping the braindump and starting structured questions immediately.
