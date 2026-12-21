---
name: web-review
description: Make a review page from a Markdown record, send it for review, answer the notes the human sends as Compass, report progress, revise the page and lead the human through the changes. Use whenever a document reaches the human as a record plus a page of slides and cards.
version: 1.0.0
allowed-tools: [Read, Write, Edit, Glob, Grep, Bash]
when_to_use: "Use when a record needs a page the human answers on, or when a send of notes arrives from the page. Triggers: 'make a page for this', 'review this on a page', 'answer my notes', 'a send arrived'."
argument-hint: "<record name or path>"
---

# Web Review - A Page You Answer On

The human reads a record and answers on a page beside it: notes on any area, Good or Bad, and one button that sends them. You make the page, answer each send as Compass, and lead the human through what changed. The page is where the human decides, so each rule below protects a decision.

## Making a page

1. Write the record first and commit it. The page cites the record's lines at that commit, so a later edit would move them.
2. Spawn the `teacher` agent to write the card list and build the page; the agent that built the work never writes card text. The brief names by path the full record and every result document the page covers, never a summary, notes or excerpts; quotes exactly the human's own words that started the work, from his message or the plan's Goal and "Decisions from the review"; names the question he decides; and names `glossary.md` beside this skill and the project's `.compass/glossary.md` when it exists. The teacher writes the card list as JSON under `.compass/tmp/` and runs `compass deck build <cards.json>`, which writes the page and its card file `<record>.cards.md` beside the record and checks the page.
3. Run `compass deck check <page> --meaning`. Send every loss it names back to the teacher with the record line.
4. Read the page against its record. The page shows only what its record holds; a claim the record lacks goes into the record first.
5. Check it: `compass deck check <page>`. Fix every problem line. Explain each code name or shorthand the warnings list, because the human reads the page cold.
6. Commit the record, the page and the card file `<record>.cards.md` in one commit, so `git diff` shows what the human answered about.
7. Send both in one review: `compass review <record> <page> --title "<the question>"`. One review holds both files, and one verdict covers them.

The card file `<record>.cards.md` is the page's text source: read and edit it, search it with `grep` and `git log -S`, never read the page's HTML; `compass deck check <page>` fails when they differ. Its format: `plugin/skills/web-review/card-format.md`.

The card list is JSON with `record` and `cards`, one object per card with `id`, `part`, `headline`, `picture`, `text`, `sources` and `lines`; its shape: `card-format.md`.

Card rules, each with its reason:

- Make the first card the overview: it says what the page shows and what the human decides, and names each guess in the record.
- Make one card per point, each opening with its plain sentence.
- Make each card stand alone. State what it is about and answers first: an answer without its question cannot be judged.
- Check a point yourself when you can. `[guess: the words]` marks an unchecked point that matters to the decision; the page draws it with the "Waiting on you" icon and words. `"ask_guesses": "yes"` adds an answer under each guess.
- A `question` card may list one-word `choices` (default Yes, No, Not sure) and a `recommended` one for "Go with recommended".
- A card may list `options` (pictures, texts or videos) in place of `choices`, and `recommended` may name an option id: see `card-format.md`.
- A picture shows that card's own content: its structure, numbers, flow or the thing itself. Never use decoration: it scored below text alone and lowered learning.
- Convert the content into the picture: sentences placed inside boxes are still text. Numbers are drawn as bars.
- `compass deck check` fails a picture that holds a text of more than 3 words, draws fewer than 3 shapes, or uses words covering more than 40% of the card's own key words. Before sending, screenshot the page with `compass code` (see `screenshots.md`) and have a fresh-context subagent answer, for each card, "if the picture were removed, would anything be lost?"; redraw each card answered no.
- Never ask the human to download, save or move a file; the page saves each answer.
- Before writing text, pick a ready tool or picture kind from `tools.md`; for motion, `animations.md`.
- Keep task numbers and other internal ids out of pictures and headlines. Name each step by what it does; draw a plan's order as a Gantt chart or a critical path.
- The picture's kind follows the card's shape. Steps are drawn as a flow, parts as a grid, options side by side.
- A picture on a claim sits with its source, because pictures raise belief more than understanding.
- Icons carry a text label, so meaning never rests on a symbol alone.
- A finding card has three labelled parts: what was done, what was found with its numbers explained, and why it matters to this project.
- Never use a plain table of text rows. Colour every cell and add a legend, or draw one picture per item.
- Never ship a card without a picture.
- Ideas come last, after every question and finding, even when questions are added in a later round. Part names are `overview`, `question`, `finding`, `constraint`, `idea` and `sources`.

## Waiting for a send

Run `compass review --wait <id>` in the background. A send ends the wait with one line per open note. The review stays open. A send asks for the next version: answer every note, then revise the record and the page as "Answering a send" says, every step, before the next wait. Start a new wait after each round.

The address you give the human is the review bar's (`/r/<id>/<token>`, as `--serve` prints it), never a page's.

The page has two levels of answer. In each document's panel, "Approve this document" and "Needs changes" answer that document alone and leave the review open: the human can keep adding notes or change the answer. At the end of the bar, "Finish review" approves every document still open in this review and closes it (a document a newer review lists or took over is left as it is), so the wait ends with the approved answer and the next wait prints `closed <id>`. On `closed <id>` after Finish review, stop waiting on the review and run no `--close`: the page already closed it. Finish review is off while you work on a send, so finish the round with `--progress <id> done` first.

## Answering a send

Work in this order. Each step needs the one before it.

1. At the start of each round, report progress with `compass review --progress <id> working "<what you are doing>"`. For long work add the count: `compass review --progress <id> working "<text>" --step <K> --of <M>`. The page turns Send off while you work, so the human sees you are busy.
2. Reply in each open note, as Compass: `compass review --reply <id> <note> "<text>"`. One reply for each note, in the note's own thread, never one answer for several. Sign nothing with a model's name.
3. Propose ideas that follow from the notes inside the note that sparked them. Never apply an idea unasked.
4. Revise the record first and commit it. A decision the human marked on a card goes into the record's "Decisions from the review" section.
5. Read the card list back with `compass deck cards <page>`, which reads `<record>.cards.md` and prints it as JSON, and keep every id in it. The ids are what keep notes on their cards, so a fresh list would strand every note. Save the JSON under `.compass/tmp/` and edit it for the new round.
6. The `teacher` writes the revised page too, from the notes, the revised record and the saved card list, with the brief of "Making a page". It rebuilds against the human's last review: `compass deck build <cards.json> --since <commit>`, the commit that `compass review` printed with the last answer. The build takes the next round and the record's new commit and rewrites the card file. To correct words within the same round, edit `<record>.cards.md` and run `compass deck build <record>.cards.md`: it keeps the round, the commit and the `--since` commit from the front block. The page opens with "Since your last review". The build names every card whose picture changed: check the notes on each, because a replaced picture keeps its marks silently.
7. Place every note the page cannot place. A model reads the note's stored record and the revised page, and proposes a card: `compass review --propose-move <id> <note> <card-id>`. The proposal is asked in the note, and nothing moves until the human accepts it, because a model also places notes whose content was deleted.
8. Write the tour and store it: `compass review --tour <id> <steps.json>`.
9. Commit the record, the page and the card file in one commit, then finish with `compass review --progress <id> done "<ready for your review>"`. The done status turns Send and the Finish review button on and starts the tour.

## Reading the answers

A send that carries changed answers ends its lines with one block, after the `note` lines. The first line is `answers <review-id> send <n>: <K> changed of <M>`: `K` answers changed since the previous send, `M` answers held. Each following line is one answer, `<id> <choice> <text>`:

- `<id>` is the question card's id, or `<card-id>.g<k>` for the `k`-th guess of a card. Read the words answered from the card list: `compass deck cards <page>`.
- `<choice>` is one word, or `-` when the human chose none.
- `<text>` is a JSON string. Decode it whole, because a line break or a quote inside it never ends the line.

The lines follow page order. A send with no changed answer has no block. A verdict prints the block `answers <review-id> verdict: <M> of <M>` with every answer. Act on each answer line as you act on an open note: reply where the answer calls for it, revise the record first, and rebuild the page.

After a `changes` verdict, run `compass review --progress <id> working "<what you revise>"` at once, then send the revised document as a new review. The old page shows that text, then links to the new review and moves there. The new review starts with the old review's notes, replies and tour for each document, marked as from the last version.

## The tour

Make one tour for each send, with one step for each change.

A revision never drops what the human approved or liked without saying so. Its tour names every change and why, and lists anything removed with its reason. A review of a document an earlier review listed starts with that review's tour; `--progress <id> done` is refused until you store a new one with `--tour`, when the review holds notes.

- A step is one or two sentences. Longer steps are refused whole, and model-written steps drift into line-by-line reading.
- Each step says what changed and why. One step says what stayed the same.
- Changes that others build on come first. Items placed last draw fewer comments.
- Each step names the `card` it changed and the `note` it answers, if any. The tour moves to each step's card, on any page, so each changed card gets its own step.
- Also add each step's text to its note as a message with `--reply`.

```json
[{"note": "n-1", "card": "c-gate", "text": "The gate card now names its owner. You asked who decides."},
 {"card": "c-options", "text": "The second picture shows both options side by side."}]
```

## Adding a widget

A widget is a control made by one factory registered with one type; the layer needs no other change.

- Declare the type `{ name, fields }`, a unique short `name` and the saved fields.
- Write the factory `(host) => widget`; `host` is `{ doc, save(record) }`.
- The widget has `draw(parent)`, `state()`, `save()` giving `{ type, ...state() }` and `restore(record)`; it calls `host.save(widget.save())` after each change, its one way to save.
- Register each type once; a factory with no type or a taken type is refused. A saved record of an unregistered type stays in the file, drawn as a `data-widget-missing` marker.
- Built-ins: `plugin/obsidian/compass-review/widgets/index.js`. A whole counter widget: `plugin/skills/web-review/widget-example.md`.

```js
CompassNotes.createWidgetRegistry().register({ name: "example-counter", fields: ["id", "count"] }, factory);
```

## Changing the character

The character on a review page shows the look and says the words of the state the page is in, and plays the look of an event once when it happens. Hover over the character: its title is the look id, such as `state_send_working` (a state, which loops) or `event_send_send_failed` (an event, which plays once and then settles into a state). That id names the thing to change. Run these commands in the Compass repository.

- **Words.** Open `plugin/obsidian/compass-review/machine.js` and search for `"look": "<look id>"`. On that line, edit `"message"`. Keep it plain ASCII, with no dash, at most 80 characters and different from every other message. No command is needed. Reload the page to see it.
- **Look.** Open `bench/compass-character/draw.py` and find the one entry for the id: `state_look("<part>.<state>", ...)` or `event_look("<part>.<event>", ...)`. The key is the id without its `state_` or `event_` prefix and with the first underscore turned into a dot, so `state_send_working` is `state_look("send.working", ...)`. The entry is a name, a recipe and a move:
  - The recipe is `eyes mouth arms rim mark` and then optional `tone=`, `lift=`, `lean=` and `h=` (the arrow's heading in degrees). A mark may carry a corner as `mark@tl`, `@tc` or `@tr`.
  - Each word comes from a table in `draw.py`: `EYES`, `MOUTHS`, `ARMS`, `RIMS`, `MARKS` and `TONES`.
  - The move is one of `STATE_MOVES` for a state and `EVENT_MOVES` for an event.
- **Export.** After a look change run `python bench/compass-character/export_character.py`. It writes `plugin/obsidian/compass-review/character.js` and `plugin/cli/compassapi/character_looks.json`. `python bench/compass-character/export_character.py --check` exits 1 and names each file that no longer matches `draw.py` and `machine.js`. Run `python bench/compass-character/export_character.py --out <file>` to write a copy of `character.js` for a look-only test.
- **Check.** Run `python -m pytest bench/compass-character/tests -q` and `node --test plugin/obsidian/tests/*.js`. They refuse two looks that are equal and two states that share words.
- Use `plugin/skills/web-review/glossary.md` for what each name looks like.

## Failure modes worth naming

- Building the page before the record is committed. Its source lines then point at text that moved.
- Rebuilding from a fresh card list. Every id changes and every note loses its card.
- Committing the page without its card file. History then holds the words only inside HTML.
- Never add a tour button: the tour starts when you report done.
- Never queue sends: Send is off while Compass works; notes written meanwhile are saved.
- Moving a note without asking: propose it in the note and wait.
