# How the README explains Compass

The method every explanation in `README.md` follows. A change to the README passes the checks at the end before it is committed.

## The reader

Someone who uses Claude Code, has never seen Compass, and asks three questions in this order:

1. What is this, and is it for me? (10 seconds: the title, the tagline, the first picture)
2. How does it work? (2 minutes: one section per idea, each with a picture)
3. How do I use it? (Quick start, then the reference in [`docs/reference.md`](reference.md))

The README answers the first two and starts the third. Every list a reader looks things up in (commands, the CLI, folders) lives in the reference, after Diátaxis (Procida's documentation framework), which keeps explanation and reference apart because each is read in a different mode.

## Each complex idea, in five moves

1. **The pain, as a scene.** Start from a moment the reader has lived ("Session 4 asks you again which database you picked"), never from the mechanism.
2. **One picture.** A diagram that shows the mechanism, next to the text it explains, with labels in the reader's words. A picture that only decorates is cut (Mayer's coherence and contiguity principles for learning from words and pictures).
3. **A worked example.** One concrete run through the idea before the general rule: a real file name, a real command, what appears on screen (the worked-example effect: novices learn faster from a solved case than from a rule).
4. **The rule, in one or two sentences.** Only now the general statement.
5. **The way deeper.** A link to the reference or the skill file for the reader who wants the detail.

An analogy is used only when its parts map onto the mechanism's parts one to one (a vault is a lab notebook: dated, append-only, read before each experiment). An analogy that maps on one point is left out.

## Words

- Compass's own plain-words table applies: [`plugin/skills/obsidian/documents.md`](../plugin/skills/obsidian/documents.md), section "Plain words". "Start-here files", not "hot path"; "automatic step", not "hook" in prose aimed at a newcomer.
- A coined term the reader must learn (spec, vault, handoff) is explained in the sentence where it first appears.
- Sentences describe what Compass does today, in the present tense. No roadmap, no history.
- No em-dashes or en-dashes.

## Pictures

- SVG files in [`docs/images/`](images/), each drawn on its own rounded card so it reads on GitHub's light and dark themes.
- One idea per picture; at most about a dozen labels.
- Every picture has alt text that says what it shows, so the README still reads without images.
- A sequence or a cycle that changes often is a Mermaid block instead, which GitHub draws and the text diff shows.

## Checks before a README change is committed

1. **Blind reader.** A model given only the README, with no repo access, answers: what Compass is, what happens when you approve a plan, what stops an agent deleting a file, how to install. A wrong answer marks the section that misled it.
2. **Facts.** Every claim is checked against the code it describes; a command shown is a command that exists.
3. **Pictures.** Each SVG is rendered to PNG and looked at on a light and a dark background.
