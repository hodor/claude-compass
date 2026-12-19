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
2. Write the card list as JSON under `.compass/tmp/`: one card per point, each opening with its plain sentence.
3. Build the page: `compass deck build <cards.json>`. It writes the page and its card file `<record>.cards.md` beside the record, and checks the page.
4. Read the page against its record. The page shows only what its record holds; a claim the record lacks goes into the record first.
5. Check it: `compass deck check <page>`. Fix every problem line. Explain each shorthand the warnings list, because the human reads the page cold.
6. Commit the record, the page and the card file `<record>.cards.md` in one commit, so `git diff` shows what the human answered about.
7. Send both in one review: `compass review <record> <page> --title "<the question>"`. One review holds both files, and one verdict covers them.

The card file:

- `<record>.cards.md` holds a front block (`record`, `title`, `round`, `commit`, `used_ids`, and `since` when the page is built with `--since`), then one `##` heading for each card, with its key lines, its paragraphs and its picture in a fenced `svg` block.
- Read and edit this file, and search it with `grep` and `git log -S`. Never read, parse or grep the page's HTML.
- `compass deck check <page>` fails when the page and the card file differ, so change the card file and build again.
- The build refuses a paragraph with a line that is a `##` heading, a fence, a `key: value` line or blank, and writes no file.
- A page with no card file reads its list from the page; the next build writes the file.

The card list as JSON, the input of a new page:

```json
{"record": "path/to/record.md",
 "cards": [{"id": "c-gate", "part": "finding", "headline": "One plain sentence.",
            "picture": "<svg>...</svg>", "text": ["..."],
            "sources": [{"label": "Name", "href": "https://example.org"}],
            "lines": "10-14"}]}
```

Card rules, each with its reason:

- The first card is the overview. It says what the page shows and what the human decides, and it names every guess in the record.
- Make each card stand alone. State what it is about and what it answers first: an answer shown without its question cannot be judged.
- Write a point you did not check as `[guess: the words]` in the card text. The record keeps that marker. The page draws it with the "Waiting on you" icon and the words "Waiting on you", so the human sees what you did not check.
- A `question` card may list `choices`, one-word strings: `"choices": ["Flat", "Nested", "Neither"]`. The page draws them as one group of choices with a text field under the question. With none listed it offers Yes, No and Not sure. A `recommended` field names one of those choices as the one to go with; the review bar's "Go with recommended" sets it on every question still unanswered, and sets Right on every unanswered guess. Each marked guess gets Right, Wrong and Not sure and its own text field, so the human answers where the question stands.
- A card may list `options` when the human picks one of several pictures, texts or videos: `"options": [{"id": "flat", "kind": "picture", "src": "flat.png", "label": "Flat"}, {"id": "nested", "kind": "text", "text": "Folders inside folders"}, {"id": "demo", "kind": "video", "src": "demo.mp4"}]`. `id` is one word (letters, digits, `_`, `.`, `-`) used once in the card, `kind` is `picture`, `text` or `video`, a picture or a video holds its `src`, a text holds its `text`, and `label` is optional. The page draws them with the choice widget, and the pick and a text field save like an answer. The card file holds each option on one line, `option: {json}`.
- A picture shows that card's own content: its structure, numbers, flow or the thing itself. Never use decoration: it scored below text alone and lowered learning.
- Convert the content into the picture. Draw numbers as bars, steps as their real flow, options side by side. Sentences placed inside boxes are still text, not a picture.
- `compass deck check` fails a picture that holds a text of more than 3 words, draws fewer than 3 shapes, or uses words covering more than 40% of the card's own key words. Before sending, screenshot the page and have a fresh-context subagent answer, for each card, "if the picture were removed, would anything be lost?"; redraw every card where the answer is no.
- Never ask the human to download, save or move a file. The page saves each answer itself.
- Keep task numbers and other internal ids out of pictures and headlines. Name each step by what it does; draw a plan's order as a Gantt chart or a critical path.
- The picture's kind follows the card's shape. Steps are drawn as a flow, parts as a grid, options side by side.
- A picture on a claim sits with its source, because pictures raise belief more than understanding.
- Icons carry a text label, so meaning never rests on a symbol alone.
- A finding card has three labelled parts: what was done, what was found with its numbers explained, and why it matters to this project.
- Never use a plain table of text rows. Colour every cell and add a legend, or draw one picture per item.
- Never ship a card without a picture.
- Ideas come last, after every question and finding, even when questions are added in a later round. Part names are `overview`, `question`, `finding`, `constraint`, `idea` and `sources`.

## Waiting for a send

Run `compass review --wait <id>` in the background. A send ends the wait with one line per open note, and the review stays open. The human may send again, so start a new wait after each round.

The address you give the human is the review bar's (`/r/<id>/<token>`, as `--serve` prints it), never a page's.

The page has two levels of answer. Inside each document's panel, "Approve this document" and "Needs changes" answer that document alone and leave the review open: the human can keep adding notes or change the answer. At the end of the bar, "Finish review" approves every document still open in this review and closes it (a document a newer review lists or took over is left as it is), so the wait ends with the approved answer and the next wait prints `closed <id>`. On `closed <id>` after Finish review, stop waiting on the review and run no `--close`: the page already closed it. Finish review is off while you work on a send, so finish the round with `--progress <id> done` first.

## Answering a send

Work in this order. Each step needs the one before it.

1. At the start of each round, report progress with `compass review --progress <id> working "<what you are doing>"`. For long work add the count: `compass review --progress <id> working "<text>" --step <K> --of <M>`. The page turns Send off while you work, so the human sees you are busy.
2. Reply in each open note, as Compass: `compass review --reply <id> <note> "<text>"`. One reply for each note, in the note's own thread, never one answer for several. Sign nothing with a model's name.
3. Propose ideas that follow from the notes inside the note that sparked them. Never apply an idea unasked.
4. Revise the record first and commit it. A decision the human marked on a card goes into the record's "Decisions from the review" section.
5. Read the card list back with `compass deck cards <page>`, which reads `<record>.cards.md` and prints it as JSON, and keep every id in it. The ids are what keep notes on their cards, so a fresh list would strand every note. Save the JSON under `.compass/tmp/` and edit it for the new round.
6. Rebuild against the human's last review: `compass deck build <cards.json> --since <commit>`, the commit that `compass review` printed with the last answer. The build takes the next round and the record's new commit and rewrites the card file. To correct words within the same round, edit `<record>.cards.md` and run `compass deck build <record>.cards.md`: it keeps the round, the commit and the `--since` commit from the front block. The page opens with "Since your last review". The build names every card whose picture changed: check the notes on each, because a replaced picture keeps its marks silently.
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
- Also add each step's text to its note as a message with `--reply`, so the change sits inside the note it answers.

```json
[{"note": "n-1", "text": "The gate card now names its owner. You asked who decides."},
 {"note": "n-2", "text": "The second picture shows both options side by side."}]
```

## Adding a widget

A widget is a control with one factory and one type. The type says what the widget shows and what saved data it owns. Register the factory with its type. The layer needs no other change.

- Declare the type as `{ name, fields }`. Give `name` a short word nothing else uses. List the saved data in `fields`.
- Write the factory as a function that takes a host, `{ doc, save(record) }`, and returns the widget.
- Give the widget `draw(parent)`, which puts it on the page and returns its root element.
- Give the widget `state()`, which returns its fields.
- Give the widget `save()`, which returns `{ type, ...state() }`.
- Give the widget `restore(record)`, which sets it from a saved record, so it comes back after a reload.
- Call `host.save(widget.save())` after each change by the human. This is the one way a widget saves.
- Register each type once. The registry refuses a factory with no type, and a type that is taken.
- Expect a saved record whose type has no factory to stay in the file whole. The page draws it as a marker with `data-widget-missing`.
- Find the built-in widgets in `plugin/obsidian/compass-review/widgets/index.js`: `note`, `mark`, `answer`, `choice`, `waiting`, `verdict` and `done`. The `choice` widget offers a pick between pictures, texts or videos.

A small widget that counts clicks:

```js
const type = { name: "example-counter", fields: ["id", "count"] };

function factory(host) {
  let id = "";
  let count = 0;
  let label = null;
  const widget = {
    draw(parent) {
      const button = host.doc.createElement("button");
      label = host.doc.createTextNode(String(count));
      button.appendChild(label);
      button.addEventListener("click", () => {
        count += 1;
        label.nodeValue = String(count);
        host.save(widget.save());
      });
      parent.appendChild(button);
      return button;
    },
    state() { return { id, count }; },
    save() { return { type: type.name, id, count }; },
    restore(record) {
      id = record.id || "";
      count = record.count || 0;
      if (label) label.nodeValue = String(count);
    },
  };
  return widget;
}

const registry = CompassNotes.createWidgetRegistry();
registry.register(type, factory);
```

## Failure modes worth naming

- Building the page before the record is committed. Its source lines then point at text that moved.
- Rebuilding from a fresh card list. Every id changes and every note loses its card.
- Committing the page without its card file. History then holds the words only inside HTML.
- Never add a tour button: the tour starts by itself when you report done.
- Never queue sends: while Compass works Send is off, and notes written meanwhile are saved like any other.
- Moving a note without asking. Propose it in the note and wait for the human.
