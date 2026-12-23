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
- A page holds as few cards as the record needs, three when three are enough, and at most 12. A document that needs more goes to the human as more than one review.
- `deck check` and `deck build` refuse a page over a limit, name the card and the count, and the build leaves the earlier page in place. Make the idea simpler or split it into another card.


Card options:

- A card may list `options` for a pick between pictures, texts or videos: `"options": [{"id": "flat", "kind": "picture", "src": "flat.png", "label": "Flat"}, {"id": "keep", "kind": "text", "text": "Keep it"}]`. `id` is one word used once, `kind` is `picture`, `text` or `video`, `label` is optional. A card lists `choices` or `options`, not both; `recommended` may name an option id. The page draws the choice widget, with Other last; the pick and a text field save like an answer. The card file holds one `option: {json}` line each.
- A `src` is a file beside the record or a `data:` address, as the list of pictures and videos below says. The saved pick of a `data:` video holds only the head of that address.
- `"sync": true` on a card with at least two video options plays them in step: the videos sit side by side, carry no controls of their own, and share one play, pause and seek control. Each video keeps its own pick. The longest video sets the time, and only the first video is heard. The card file holds a `sync: yes` line. Use it when the reader compares the videos moment by moment.

Pictures and videos:

- A picture or a video may be a file in the record's folder or in a folder below it, named by a relative address: `"picture": "<img src=\"shots/list.png\" alt=\"The list\">"`, `<image href="shots/list.png">` inside an `svg`, or an option's `"src": "clips/run.webm"`. Write the address with `/`.
- Name videos and large pictures as files: the page stays light and a video seeks. A small picture may be a `data:image/png;base64,` address.
- `deck build` and `deck check` refuse a file that is missing, an address with `..` or one that starts at a root or a host, and a type the review page does not serve. Pictures are `.png`, `.jpg`, `.gif`, `.webp` and `.svg`; videos are `.mp4` and `.webm`.
- Commit the files with the record and the page. Give a changed picture or video a new name: "Since your last review" compares the address, not the bytes of the file.

Card list as JSON:

```json
{"record": "path/to/record.md",
 "cards": [{"id": "c-gate", "part": "finding", "headline": "One plain sentence.",
            "picture": "<svg>...</svg>", "text": ["..."],
            "sources": [{"label": "Name", "href": "https://example.org"}],
            "lines": "10-14"}]}
```


Question choices:

- A `question` card may list `choices`, one-word strings: `"choices": ["Flat", "Nested", "Neither"]`. The page draws them as one group of choices with a text field under the question. With none listed it offers Yes, No and Not sure. A `recommended` field names one of those choices as the one to go with; the review bar's "Go with recommended" sets it on every question still unanswered, and sets Right on every unanswered guess answer.
- Never list Other on a card. The page adds it last to every question, with `choices` or `options`, and takes a listed Other, in any case, as that one. Read `other` as his own answer, explained in its text. Expect the card to stay open until he writes that text. A marked guess offers no Other.
- A marked guess draws the Waiting on you mark on every card. On a card with `"ask_guesses": "yes"` each guess also gets Right, Wrong and Not sure and its own text field, right after the guess. The card file holds it as an `ask_guesses: yes` line.


The meaning file:

- `<record>.meaning.json` sits beside the card file. It holds, for each card id, a hash of the card's words and its cited record lines, the model that compared them and the losses found, each with the card's words and the record's words. A card whose hash still matches is not compared again.
- `compass deck check <page> --meaning` writes it and fails on every loss: a dropped condition, an inverted negation, a changed number or a claim the cited lines do not state. A card with no `lines`, or with lines past the end of the record, fails as not compared. The model is `MEANING_MODEL` in `compassapi/meaning.py`; it runs without tools, settings or project files.

The words file and the reader's result file:

- The words file is a plain text file holding the human's own words that started the work, quoted exactly. `compass deck check <page> --cold-read --words <file>` reads it; without `--words` the file is `~/.compass/private/words/<record name>.md` (under `COMPASS_HOME` when that is set). A missing or empty file fails with a sentence naming its path. It stays outside the repository: nothing of it is written into the page, the card file or the result file.
- `<record>.coldread.json` sits beside the card file. It holds, for each card id, a hash of the card's words and of the words file, the model, the ratings of "understand" and "could act" (yes, partly or no), the score (yes 2, partly 1, no 0, summed to 0 to 4) and the words of the card the reader could not make out, quoted from the card only. A card whose two hashes still match is not read again.
- `compass deck check <page> --cold-read` writes it. The reader sees his words and one card's words (headline, text, labelled parts, the labels of the picture) and nothing else; it runs from an empty folder with no tools, settings, slash commands or MCP servers, on the model `COLD_READ_MODEL` of `compassapi/coldread.py`. It runs only when the page has no other problem, after `--meaning` when both are given. While `PASS_MARK` in that module is `None`, each card's score and unclear words print as warnings and the exit is 0; with a whole number, a card scoring under it fails.
