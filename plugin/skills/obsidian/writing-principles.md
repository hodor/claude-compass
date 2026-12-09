The ornamental test, applied to every sentence: it helps the document do its job for a later reader, or it goes.

Summaries explain - what happens and why, in words a newcomer understands. An enumeration of internal names is not a summary: "grappling hook, boss key, shield; ends with the tree dying" tells nothing to someone who has not played the game.

A document carries only what its own job needs. What another document already holds is a wikilink, never a restatement - a plan holds what to do, a spec holds the need, research holds the evidence.

Documents describe what IS. The story of a document's making lives in git history and commit messages; a sentence that only makes sense to someone who watched the document get written is deleted.

Documents speak with their own authority. A rule is stated as the rule, and the human's phrasing survives as the document's own prose; who spoke, and when, lives in git.

State principles positively. Listing what a rule is not about makes that list read as the rule's real subject.

Brevity binds your own prose only. The human's captured words (spec problems, vision goals, quoted rulings) are content, and they stay in his sentences at whatever length he spoke them.

Research is the exception: it captures evidence and can be as long as required.

Decisions consolidate by topic: a ruling that refines an existing decision merges into it. The section heading is `## Decisions`.

## Scope of the reader test

The test binds everything an agent writes, not only vault documents: code comments, test names and assertion messages, commit bodies, skill and agent text. Each must make sense to a first-time reader who has only the file. State what the thing is, positively; a sentence that only makes sense to someone who watched it get written goes.

Compass documents should be a pleasure to read. Easy to read, short, sweet. Long only when needed. Never verbose. The forms (opening picture, callouts, embeds) are in the `obsidian` skill, file `documents.md`, section "Documents the human reads"; the plain words a human reads are in the same skill, file `documents.md`, section "Plain words".

## Simplified Technical English

Text a human reads follows Simplified Technical English (ASD-STE100): replies in conversation, Markdown documents, reports and review pages. The rules:

- One topic per sentence. One instruction per sentence.
- An instruction has 20 words or fewer. A description has 25 words or fewer.
- A paragraph has one topic and six sentences or fewer.
- Use the active voice. Name who or what does the action.
- Use simple tenses: present, simple past, simple future.
- Write instructions as commands: "Run the tests", not "The tests should be run".
- One word has one meaning. Use the same word for the same thing in the whole text.
- Use common words. Prefer "use" to "utilize", "start" to "initiate", "help" to "facilitate".
- Keep the articles and the small words: "Run the test on the file", not "Run test on file".
- A noun group has three words or fewer. Break a longer group with "of", "for" or a clause.
- Put a list of steps or conditions in a vertical list.
- A warning starts with the command, then gives the reason: "Stop the pilot first. A running pilot writes to the file."

Some text keeps its own words: the human's captured words, quotations, code, commands, file paths, identifiers and the terms a program reads (`documents.md`, section "Plain words").

## Fresh-eyes check

Before presenting any document, have fresh eyes read it: a cheap sub-agent holding only the document and these rules, never the conversation. A sentence the fresh reader cannot justify from the document alone is conversation residue; it goes. The fresh reader also marks each sentence that breaks a Simplified Technical English rule, and the writer rewrites it.

## Indexing a new vault document

After creating ANY vault document (spec, plan, research, ADR, lesson, vision, handoff, review), add a link to it in `.compass/index.md` under the appropriate section. This is mandatory in the same step that creates the document, not a follow-up. Documents not in index.md are invisible to the next session.

The index is an index. Its one-line description is a copy of the document's own `summary:` frontmatter, never the only place that text exists. Write `summary:` when you create the document; `compass validate` warns when it is missing. An index that stores what it should point at cannot be shortened without losing it.
