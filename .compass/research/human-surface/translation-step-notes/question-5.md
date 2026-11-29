---
title: "Translation step researcher notes: question 5"
type: research
status: complete
confidence: medium
area: methodology
tags: [human-surface, jargon]
depends_on: ["[[RESEARCH-translation-step]]"]
summary: "where a translation step can run in Claude Code and in Compass"
created: 2026-11-29
updated: 2026-11-29
author: researcher
---

• I'll start by reading the spec and the approved research questions.

• The hooks doc is large (273K chars) and saved to a file. Let me read Compass's hooks.json and grep the hooks doc for the decision-control sections of Stop, PostToolUse, UserPromptSubmit, and MessageDisplay.

• PostToolUse confirmed: `updatedToolOutput` rewrites what Claude sees, never the human's screen. Now the output styles doc and the Compass review surface code, in parallel.

• Output styles captured. Now the Compass review surface: how a document reaches the human and where rendering happens.

• No translate command exists in the CLI. Now let me pin down the writing-rules files for citations.

• One more precedent to pin: the fresh-eyes check (a cheap sub-agent reading a document before it's presented), in writing-principles.md.

• Two final checks: any other "rewrite" capability in the hooks doc, and a version note for MessageDisplay.

• All evidence is in. Writing the findings document now.

• # Findings: Question 5 - Where the translation step can run

  Traces to: [[SPEC-035-a-translation-step-between-agents-and-the-human]], question 5 in [[RESEARCH-translation-step]].

  The spec names three surfaces where agent output reaches the human: chat replies in the terminal (O-01), documents sent for review (O-03 "a message or document"), and question dialogs at gates (via [[SPEC-029-questions-to-the-human-are-clear-and-visual|SPEC-029]]). Below, "covers" names which of these three each place can reach.

  The short answer: exactly one documented point can change what the human sees in chat without involving the model again - the `MessageDisplay` hook, and it is display-only. Every other point either steers the model before it writes (rules, output style, injected context), forces the model to write again (Stop block), rewrites tool traffic the human never sees (PreToolUse/PostToolUse), or translates documents before or during review rendering. A cheap model fits as a judge at Stop or as a pre-delivery translator for review documents; a deterministic script fits everywhere a table-driven substitution is safe.

  ## 1. The agent's own writing rules

  What it is: the rules Compass already loads into context - the "No Verbiage" section of the pipeline rules (`plugin/templates/rules/compass-pipeline.md:30`), the plain-words table and "A view or a report shows the plain word; the file keeps the one the program parses" (`plugin/skills/obsidian/documents.md:38-42`), and per-agent output rules inlined in each subagent prompt (the AGENTS.md "Output rules" paragraph points at the methodology skill).

  - Can change: everything the model writes, on all three surfaces, because the same model writes chat, documents, and questions. It is the only place that improves the first draft rather than catching the finished one.
  - Cannot change: nothing is enforced. The output-styles doc states the general principle for instruction-level features: "It's an instruction Claude follows, so nothing enforces it" ([output styles](https://code.claude.com/docs/en/output-styles), "Choose between an output style and other features"). Leaks still happen under load, which is the spec's Problem section.
  - Cost and delay: zero added latency and zero extra calls. The rules are input tokens on every request, softened by prompt caching; Compass's rules already load, so the marginal cost of strengthening them is a few lines of tokens. Confidence: high (mechanism), from the two cited files and the output-styles doc.
  - Covers: chat, documents, questions - all three, at draft time, with no guarantee.

  ## 2. An output style

  What it is: a Markdown file of session-wide instructions (`.claude/output-styles/`, user level, or shipped in a plugin's `output-styles/` directory, where `force-for-plugin: true` applies it automatically). Source: [output styles](https://code.claude.com/docs/en/output-styles).

  - Can change: the voice, length, and format of every main-conversation response, from the next message after switching. A custom "plain words for the human" style is possible today with no code.
  - Cannot change: subagent output - "Other subagents run their own system prompt, so styles don't change how they respond" - and therefore anything a Compass subagent writes into a document. It also does not touch files already in the vault, and it is unenforced instruction, same as rules. On the full system prompt a custom style drops Claude Code's built-in software-engineering section unless `keep-coding-instructions: true` is set, so a Compass style would need that flag.
  - Cost and delay: style instructions ride every request as input tokens (prompt-cached after the first); no added calls, no added latency. Switching mid-session costs one cache miss on the next message. Confidence: high, all from the cited doc.
  - Covers: chat replies of the main agent only. Not documents (subagents write them, and files are already written), not question content beyond general tone.

  ## 3. Hooks that see the reply before the human

  Sources: [hooks reference](https://code.claude.com/docs/en/hooks) throughout; Compass's hook config at `plugin/hooks/hooks.json`.

  **MessageDisplay - the one hook that rewrites what the human sees.** It fires while assistant text streams; each batch of completed lines is held until the hook returns, and the hook's `displayContent` "replaces the displayed text on screen. Display-only: the transcript and what Claude sees keep the original" (decision-control table). It has no decision control (cannot block), supports only `command`, `http`, and `mcp_tool` types (no `prompt` or `agent`), defaults to a 10-second timeout, and fires once per complete message in `-p`/SDK runs instead of per batch. "The hook receives assistant message text only, so tool results and the text you type render unchanged."

  - Can change: the exact pixels of every chat reply, including interim messages, before the human reads them. A deterministic plain-words substitution runs in milliseconds and fits the per-batch budget.
  - Cannot change: the stored transcript, what the model later sees of its own message, question dialogs, or vault documents. An LLM call per batch would stall streaming (each batch waits on the hook), so model-based translation fits only the `-p` one-call-per-message mode.
  - Cost and delay: milliseconds for a script; up to the 10 s timeout worst case per batch. Confidence: high, from the MessageDisplay section of the hooks doc.

  **Stop - can force a rewrite, cannot edit the text.** The hook receives `last_assistant_message` (the final reply's text) plus a `stop_hook_active` flag. Returning `decision: "block"` with a `reason` "prevents Claude from stopping" and feeds the reason back as the next instruction; after 8 consecutive continuations Claude Code overrides the block and ends the turn. `hookSpecificOutput.additionalContext` continues the conversation as labeled "Stop hook feedback". Stop does not run on user interrupt.

  - Can change: the final chat message indirectly - a leak detector (script or prompt hook) blocks with "rewrite in plain words" and the model regenerates. This is a working enforcement loop with no new infrastructure: Compass already runs a command hook at Stop (`compass capture-check`, 30 s timeout, `plugin/hooks/hooks.json:106-117`).
  - Cannot change: what was already displayed. The jargon version was on screen before Stop fired; the rewrite arrives as an additional message. Mid-turn interim messages are never rechecked. The 8-block cap bounds loops.
  - Cost and delay: a deterministic check adds milliseconds at turn end. A `prompt`-type Stop hook adds one background-model call (30 s default timeout) per turn end. Each block costs one extra main-model turn: seconds of delay plus that turn's output tokens. Confidence: high, from the Stop sections of the hooks doc.

  **UserPromptSubmit - sees the human's prompt, not the reply.** It can block the prompt or inject `additionalContext` alongside it; it "can't replace the prompt; it only injects additionalContext" (rewrite summary, hooks doc). Command hooks here default to a 30 s timeout and block model processing until done.

  - Can change: nothing in the reply directly; it can inject a per-prompt reminder of the plain-words rules (steering, like place 1).
  - Cost and delay: runs before every prompt; a shell-prefiltered script is milliseconds. Compass already uses this prefilter pattern in its PreToolUse guard (`plugin/hooks/hooks.json:13`). Confidence: high.

  **PreToolUse / PostToolUse - rewrite tool traffic, not chat.** PreToolUse's `updatedInput` "replaces a tool's arguments before it runs"; PostToolUse's `updatedToolOutput` "replaces the tool's output ... before it is sent to Claude" and "only changes what Claude sees". The hooks doc's rewrite list is exhaustive: PreToolUse, PermissionRequest, PostToolUse, and MessageDisplay, with UserPromptSubmit explicitly unable to replace content.

  - Can change: because `AskUserQuestion` is a tool, a PreToolUse hook matching it could rewrite the question and option text via `updatedInput` before the dialog renders - the only hook-level handle on the questions surface. Confidence: medium; the docs establish `updatedInput` and that AskUserQuestion flows through the hook pipeline (it is named in the PostToolUse Cowork caveat), but no doc states explicitly that the dialog renders from post-hook input, and in Cowork cloud sessions the related output rewrite is ignored for AskUserQuestion.
  - Cannot change: the assistant's chat text in any way. PostToolUse on other tools rewrites only model-bound content.
  - Cost and delay: milliseconds for a script; PreToolUse default timeout 600 s (Compass sets 15 s for its guard). Confidence: high for the mechanism.

  **Direct answer to the assigned sub-question:** no documented hook can rewrite the assistant's stored final text. Stop receives it and can force the model to continue; MessageDisplay replaces only the on-screen rendering. Confidence: high, from the decision-control table and the exhaustive rewrite list in the hooks doc.

  ## 4. The review surface rendering a document

  What it is: `compass review <file>` writes a request naming committed files; the selected surface renders them. Obsidian opens the actual vault note and inserts a review bar into the existing view (`plugin/cli/review_surfaces/obsidian.py:1-16`, `plugin/obsidian/compass-review/main.js:2362`); VS Code opens the actual file in an editor with a webview verdict panel beside it (`plugin/vscode/compass-review/extension.js:618,655`). The request carries the file path and the surface reads the file at display time (`plugin/cli/commands/review.py:8-17`); nothing transforms the document today.

  - Can change: everything the human sees in a review, at two possible points. Before delivery: `compass review` (or the skill driving it) generates a human-layer rendering of the committed document - a translated copy, cached by commit sha since only committed files go out (`review.py:86-88`). At render time: the two add-ons transform while drawing. Compass already has the concept of a generated human-facing view next to the agent file (`plugin/skills/obsidian/documents.md:29-36`, "A view an agent writes"), so a translated rendering has a native home.
  - Cannot change: chat or questions. A render-time transform in the add-ons touches two codebases (Obsidian `main.js`, VS Code `extension.js`) and would show text that differs from the file on disk, which the human can also edit during review - a conflict the pre-delivery copy avoids by being a separate file.
  - Cost and delay: the review wait is already asynchronous (the agent waits in the background for a verdict), so a translation step adds no stall the human feels; a deterministic transform is milliseconds, an LLM translation is one cheap-model call per document per revision, cacheable by sha. Confidence: high for how the surface works (cited code); medium for the sha-caching sketch, which is my inference from the committed-files rule.

  ## 5. A cheap separate model

  Three documented placements:

  - **Prompt-type hook** (`type: "prompt"`): one LLM call that judges hook input and returns `{ok, reason}`. On Stop, `ok: false` feeds the reason back and the turn continues. The input includes `last_assistant_message` via `$ARGUMENTS`. Model defaults to "the model Claude Code uses for background functionality"; a `model` field overrides it. Default timeout 30 s. Source: hooks doc, "Prompt hook configuration" and "Response schema". Confidence: high.
  - **Agent-type hook** (`type: "agent"`): a subagent with tool access, up to 50 turns, 60 s default timeout, marked experimental ("For production workflows, prefer command hooks"). Overkill for a style check. Confidence: high.
  - **Any external cheap model from a command hook or CLI script**: a command hook or a `compass` subcommand can call any API; Compass's fresh-eyes check is the in-repo precedent - "a cheap sub-agent reads it holding only the document and these rules" before any document is presented (`plugin/skills/obsidian/writing-principles.md:25-27`). Confidence: high that the precedent exists.

  - Can change: nothing by itself. A judge model at Stop triggers the main model's rewrite (same already-displayed caveat as Stop above). A translator model before review delivery produces the human-layer document of place 4. A cheap model cannot sit inside MessageDisplay, because MessageDisplay accepts only command/http/mcp_tool hooks, though a command hook could itself call an API within the 10 s per-batch budget - feasible in `-p` mode's one-call-per-message, impractical interactively.
  - Cost and delay: one small-model call (seconds, small token spend) per check; at Stop that is per turn end, at review it is per document per revision. Confidence: high on mechanics, medium on real-world latency figures, which the docs do not give.

  ## 6. A deterministic script

  What it is: a table-driven transform or detector - the Terms table with regexes over "prose a person reads", exempting program-read spans (backticked commands, `compass <command>` mentions, `--flags`), already encoded in `plugin/cli/tests/test_plain_words.py:34-68`. Compass's hook philosophy already mandates this tier: "Every entry runs a command, never an agent, so no hook costs a turn of the agent's token budget" (`plugin/hooks/hooks.json:2`), and `compass guard` shows a deterministic PreToolUse decision shipped as a plugin hook (`plugin/hooks/hooks.json:13`).

  - Can change: at MessageDisplay, the displayed chat text (term substitution, "Working in Compass Is Visual (SPEC-031)"-style id expansion per the existing plain-words convention, `documents.md:42`); at Stop, leak detection precise enough to block with a named offending line; at PreToolUse on AskUserQuestion, question text; before review delivery, a translated document copy.
  - Cannot change: anything requiring judgment - whether a coined term carries its plain words in context, whether a number list is "weird". Table substitution also risks mangling program-read text, which is why the existing detector exempts those spans; the same exemptions would be mandatory in a display rewrite. False-positive rates are question 6's territory, not settled here.
  - Cost and delay: milliseconds, zero tokens, trivially inside every timeout budget (10 s MessageDisplay, 15-30 s Compass hook timeouts). Confidence: high.

  ## Comparison

  | Place | Changes chat display | Changes stored reply | Changes documents | Changes questions | Enforced | Added cost per use | Added delay |
  |---|---|---|---|---|---|---|---|
  | Writing rules | at draft | at draft | at draft | at draft | no | input tokens, cached | none |
  | Output style | main agent only | no | no | tone only | no | input tokens, cached | none |
  | MessageDisplay hook | yes, display-only | no | no | no | yes (display) | ms (script) | ms per batch, 10 s cap |
  | Stop hook (block) | next message only | no (adds a turn) | no | no | yes (loop, cap 8) | 0 to 1 cheap call + 1 model turn | ms check; seconds per rewrite |
  | PreToolUse on AskUserQuestion | no | no | no | yes (medium conf.) | yes | ms | ms |
  | Review surface | no | no | yes, both points | no | yes | ms to 1 cheap call per doc | none felt (async wait) |
  | Cheap model (prompt hook / script) | via Stop loop only | no | via review pre-delivery | possible judge | via the hook it rides | 1 small call per check | seconds per call |
  | Deterministic script | yes (via MessageDisplay) | no | yes (via review) | yes (via PreToolUse) | yes | ms, 0 tokens | ms |

  The pattern the evidence supports: rules and output style steer the draft, a deterministic MessageDisplay script is the only guaranteed pre-read catch for chat, a Stop loop (script judge or cheap-model judge) catches what display substitution cannot fix, and documents translate best before review delivery, where the wait is already asynchronous and the fresh-eyes cheap-subagent precedent already lives.

  ## Gaps

  - Whether a PreToolUse `updatedInput` on `AskUserQuestion` really rewrites the rendered dialog: the docs establish the mechanism and never name this tool for input rewriting; needs a live probe. (Medium confidence above.)
  - Which model "the model Claude Code uses for background functionality" resolves to, and its per-call price and latency: the hooks doc does not name it, and no cost figures are published for prompt hooks.
  - The Claude Code version that introduced MessageDisplay, and whether the project's minimum supported version has it: the hooks doc gives version floors for other features (Concise v2.1.237, `/output-style` non-interactive v2.1.269) but none for MessageDisplay in the sections I read.
  - Whether Obsidian or VS Code add-ons could render a translated view while keeping edit-and-verdict on the real file: the add-on code shows the current render-the-real-file design; the effort of a dual view was not assessed.
  - Mods (plugin-registered JavaScript function hooks that "can draw in the interface"): documented as existing in the hooks doc's opening, with behavior covered in a separate "React to events" page I did not fetch; they may offer a richer display-rewrite surface than MessageDisplay.
  - Real latency of a prompt-type Stop hook in practice (docs give the 30 s default timeout, not typical latency), and the interaction of a per-batch MessageDisplay script with very fast streaming beyond the documented hold-until-return behavior.

