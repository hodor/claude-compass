# Card file and card options

Details the web-review skill points to.

The card file:

- `<record>.cards.md` holds a front block (`record`, `title`, `round`, `commit`, `used_ids`, and `since` when the page is built with `--since`), then one `##` heading for each card, with its key lines, its paragraphs and its picture in a fenced `svg` block.
- Read and edit this file, and search it with `grep` and `git log -S`. Never read, parse or grep the page's HTML.
- `compass deck check <page>` fails when the page and the card file differ, so change the card file and build again.
- The build refuses a paragraph with a line that is a `##` heading, a fence, a `key: value` line or blank, and writes no file.
- A page with no card file reads its list from the page; the next build writes the file.


Card limits:

- A headline has at most 25 words and one sentence.
- A card holds at most 60 words below its headline: its paragraphs and its labelled parts. The words of a picture and of an answer widget do not count.
- A page holds at most 12 cards. A document that needs more goes to the human as more than one review.
- `deck check` and `deck build` refuse a page over a limit, name the card and the count, and the build leaves the earlier page in place. Make the idea simpler or split it into another card.


Card options:

- A card may list `options` for a pick between pictures, texts or videos: `"options": [{"id": "flat", "kind": "picture", "src": "flat.png", "label": "Flat"}, {"id": "keep", "kind": "text", "text": "Keep it"}]`. `id` is one word used once, `kind` is `picture`, `text` or `video`, `label` is optional. A card lists `choices` or `options`, not both; `recommended` may name an option id. The page draws the choice widget; the pick and a text field save like an answer. The card file holds one `option: {json}` line each.

Card list as JSON:

```json
{"record": "path/to/record.md",
 "cards": [{"id": "c-gate", "part": "finding", "headline": "One plain sentence.",
            "picture": "<svg>...</svg>", "text": ["..."],
            "sources": [{"label": "Name", "href": "https://example.org"}],
            "lines": "10-14"}]}
```


Question choices:

- A `question` card may list `choices`, one-word strings: `"choices": ["Flat", "Nested", "Neither"]`. The page draws them as one group of choices with a text field under the question. With none listed it offers Yes, No and Not sure. A `recommended` field names one of those choices as the one to go with; the review bar's "Go with recommended" sets it on every question still unanswered, and sets Right on every unanswered guess. Each marked guess gets Right, Wrong and Not sure and its own text field, so the human answers where the question stands.


The meaning file:

- `<record>.meaning.json` sits beside the card file. It holds, for each card id, a hash of the card's words and its cited record lines, the model that compared them and the losses found, each with the card's words and the record's words. A card whose hash still matches is not compared again.
- `compass deck check <page> --meaning` writes it and fails on every loss: a dropped condition, an inverted negation, a changed number or a claim the cited lines do not state. A card with no `lines`, or with lines past the end of the record, fails as not compared. The model is `MEANING_MODEL` in `compassapi/meaning.py`; it runs without tools, settings or project files.
