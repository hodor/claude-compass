"""The plain-text card source of a review page: a card list as Markdown.

A page is built from a card list. The list is kept beside the page as
`<page stem>.cards.md`, a file an agent reads and edits and that `grep` and
`git log -S` search. The form:

    ---
    record: .compass/plans/page.md
    title: Cache layout study
    round: 2
    commit: <full hash of the record>
    used_ids: c-1, c-2
    ---

    ## The card's headline

    id: c-1
    part: finding
    lines: 6-8
    choice: Yes
    source: https://example.org A label

    A paragraph of the card's text.

    ### A label

    The paragraph that label introduces.

    ```svg
    <svg>...</svg>
    ```

The front block holds `record`, `title`, `round`, `commit` and `used_ids` in
that order, then `since` (the commit of the last review) when the page opens
with the "Since your last review" slide. Each `##` heading opens a card whose headline it holds. A block of
key lines (`id`, `part`, `lines`, `choice`, `option`, `sync`, `source`,
`recommended`, `ask_guesses`, `order`) follows. An `option` line holds one JSON object on one line, an option of
the card's choice between pictures, texts or videos: `id`, `kind` (`picture`,
`text` or `video`), `src` for a picture or a video, `text` for a text, and an
optional `label`. A `sync: yes` line is the card's `sync` field, true: its
video options play in step. Each other block is one paragraph of text, its lines joined with
newlines; a block that is a single `###` line labels the paragraph after it;
a fenced `svg` block is the picture. `order` names the card's keys when they are not in the usual order.

`render_markdown` writes a card list only when `read_markdown` returns it
exactly; every other list raises ValueError. `read_markdown` raises
ValueError for a file `render_markdown` could not have written. Only the
standard library is used.
"""

import json
import re

KEY_LINE = re.compile(
    r"^(id|part|lines|recommended|ask_guesses|choice|option|sync|source|order): ?(.*)$")
OPTION_KINDS = ("picture", "text", "video")
FRONT_KEYS = ("record", "title", "round", "commit", "used_ids")
OPTIONAL_FRONT_KEYS = ("since",)
DOCUMENT_KEYS = FRONT_KEYS + ("cards",)
DOCUMENT_KEYS_SINCE = FRONT_KEYS + OPTIONAL_FRONT_KEYS + ("cards",)
CARD_KEYS = ("id", "part", "headline", "picture", "text", "lines",
             "sources", "choices", "options", "sync", "recommended",
             "ask_guesses")
REQUIRED_CARD_KEYS = ("id", "part", "headline", "text", "sources")
FENCE_LINES = ("```", "```svg")
WHOLE_NUMBER = re.compile(r"[0-9]+")


def _single_line(value, where):
    if not isinstance(value, str) or "\n" in value or "\r" in value:
        raise ValueError("%s is not a single-line string" % where)
    if value != value.rstrip():
        raise ValueError("%s ends with a space, which an editor may trim"
                         % where)
    return value


def _paragraph(value, where):
    """A paragraph is lines with no blank line, none that opens a heading,
    a fence or a key line, and a first line that is not a label."""
    if not isinstance(value, str) or "\r" in value or not value.strip():
        raise ValueError("%s: a paragraph is empty or not text without a "
                         "carriage return" % where)
    lines = value.split("\n")
    if any(line != line.rstrip() for line in lines):
        raise ValueError("%s: a line of a paragraph ends with a space, which "
                         "an editor may trim" % where)
    if (lines[0].startswith("### ") or any(
            not line or line.startswith(("## ", "```")) or KEY_LINE.match(line)
            for line in lines)):
        raise ValueError("%s cannot be written as a plain paragraph: %r"
                         % (where, value[:40]))
    return value


def _picture(value, where):
    if not isinstance(value, str) or "\r" in value:
        raise ValueError("%s: the picture is not text without a carriage "
                         "return" % where)
    lines = value.split("\n")
    if any(line in FENCE_LINES for line in lines):
        raise ValueError("%s: a line of the picture is a fence line" % where)
    if any(line != line.rstrip() for line in lines):
        raise ValueError("%s: a line of the picture ends with a space, which "
                         "an editor may trim" % where)
    return value


def _check_option(option, where):
    """Raises ValueError unless `option` is one the card file can hold: an object
    with an id, a kind of picture, text or video, its src or text, and an optional
    label, all strings."""
    if not isinstance(option, dict) or option.get("kind") not in OPTION_KINDS:
        raise ValueError("%s: an option is not an object of kind picture, "
                         "text or video" % where)
    if not isinstance(option.get("id"), str) or not option["id"].strip():
        raise ValueError("%s: an option has no id" % where)
    held = "src" if option["kind"] != "text" else "text"
    if not isinstance(option.get(held), str):
        raise ValueError("%s: a %s option has no %s" % (where, option["kind"], held))
    if not set(option) <= {"id", "kind", "src", "text", "label"} or not all(
            isinstance(v, str) for v in option.values()):
        raise ValueError("%s: an option holds a field that is not text" % where)


def _option_line(option, where):
    """The `option:` line of one option: a JSON object on one line."""
    _check_option(option, where)
    return "option: " + json.dumps(option, ensure_ascii=False,
                                   separators=(",", ":"))


def _front(doc):
    if list(doc) not in (list(DOCUMENT_KEYS), list(DOCUMENT_KEYS_SINCE)):
        raise ValueError("the card list holds the keys %s, not exactly %s or "
                         "%s" % (list(doc), list(DOCUMENT_KEYS),
                                 list(DOCUMENT_KEYS_SINCE)))
    if type(doc["round"]) is not int or doc["round"] < 1:
        raise ValueError("round is not a whole number from 1")
    ids = doc["used_ids"]
    if not isinstance(ids, list) or any(
            not isinstance(i, str) or not i or "," in i or i != i.strip()
            or "\n" in i or "\r" in i
            for i in ids):
        raise ValueError("used_ids holds an id that is empty, padded, spans "
                         "lines or holds a comma")
    front = ["---",
             "record: " + _single_line(doc["record"], "record"),
             "title: " + _single_line(doc["title"], "title"),
             "round: %d" % doc["round"],
             "commit: " + _single_line(doc["commit"], "commit"),
             "used_ids: " + ", ".join(ids)]
    if "since" in doc:
        front.append("since: " + _single_line(doc["since"], "since"))
    return front + ["---"]


def _source_line(source, where):
    if not isinstance(source, dict) or list(source) != ["label", "href"]:
        raise ValueError("%s: a source is not {label, href}" % where)
    href = _single_line(source["href"], where)
    if not href or href != href.strip() or " " in href:
        raise ValueError("%s: a source address is empty or holds a space"
                         % where)
    return "source: %s %s" % (href, _single_line(source["label"], where))


def _card_blocks(card):
    if not isinstance(card, dict):
        raise ValueError("a card is not an object")
    where = "card %s" % card.get("id")
    unknown = set(card) - set(CARD_KEYS)
    if unknown:
        raise ValueError("%s has fields %s" % (where, sorted(unknown)))
    for needed in REQUIRED_CARD_KEYS:
        if needed not in card:
            raise ValueError("%s has no %s" % (where, needed))
    keys = ["id: " + _single_line(card["id"], where),
            "part: " + _single_line(card["part"], where)]
    if "lines" in card:
        keys.append("lines: " + _single_line(card["lines"], where))
    if "choices" in card:
        if not isinstance(card["choices"], list) or not card["choices"]:
            raise ValueError("%s has no choices to write" % where)
        keys.extend("choice: " + _single_line(c, where)
                    for c in card["choices"])
    if "options" in card:
        if not isinstance(card["options"], list) or not card["options"]:
            raise ValueError("%s has no options to write" % where)
        keys.extend(_option_line(o, where) for o in card["options"])
    if "sync" in card:
        if card["sync"] is not True:
            raise ValueError("%s: sync is not true" % where)
        keys.append("sync: yes")
    if not isinstance(card["sources"], list):
        raise ValueError("%s: sources is not a list" % where)
    keys.extend(_source_line(s, where) for s in card["sources"])
    if "recommended" in card:
        keys.append("recommended: " + _single_line(card["recommended"], where))
    if "ask_guesses" in card:
        keys.append("ask_guesses: " + _single_line(card["ask_guesses"], where))
    if list(card) != [k for k in CARD_KEYS if k in card]:
        keys.append("order: " + " ".join(card))
    blocks = ["## " + _single_line(card["headline"], where), "\n".join(keys)]
    if not isinstance(card["text"], list):
        raise ValueError("%s: text is not a list" % where)
    for item in card["text"]:
        if isinstance(item, dict):
            if list(item) != ["label", "text"]:
                raise ValueError("%s: a text item is not {label, text}"
                                 % where)
            label = _single_line(item["label"], where)
            if not label.strip():
                raise ValueError("%s: a text label is empty" % where)
            blocks.append("### " + label)
            blocks.append(_paragraph(item["text"], where))
        else:
            blocks.append(_paragraph(item, where))
    if "picture" in card:
        blocks.append("```svg\n" + _picture(card["picture"], where) + "\n```")
    return blocks


def render_markdown(doc):
    """The Markdown for a card list. Raises ValueError for a list the file
    cannot hold, so that `read_markdown` returns every list this writes."""
    if not isinstance(doc, dict):
        raise ValueError("the card list is not an object")
    blocks = ["\n".join(_front(doc))]
    if not isinstance(doc["cards"], list):
        raise ValueError("cards is not a list")
    for card in doc["cards"]:
        blocks.extend(_card_blocks(card))
    text = "\n\n".join(blocks) + "\n"
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("the card list holds text that is not valid "
                         "Unicode")
    return text


def _read_front(lines):
    if lines[0] != "---" or "---" not in lines[1:]:
        raise ValueError("no front block")
    end = lines.index("---", 1)
    front = {}
    for line in lines[1:end]:
        name, colon, value = line.partition(":")
        if (not colon or name not in FRONT_KEYS + OPTIONAL_FRONT_KEYS
                or name in front):
            raise ValueError("front line %r is not a new front key" % line)
        front[name] = value[1:] if value.startswith(" ") else value
    missing = [k for k in FRONT_KEYS if k not in front]
    if missing:
        raise ValueError("the front block lacks %s" % ", ".join(missing))
    if not WHOLE_NUMBER.fullmatch(front["round"]) or int(front["round"]) < 1:
        raise ValueError("round %r is not a whole number from 1"
                         % front["round"])
    doc = {"record": front["record"], "title": front["title"],
           "round": int(front["round"]), "commit": front["commit"],
           "used_ids": front["used_ids"].split(", ") if front["used_ids"]
           else []}
    if "since" in front:
        doc["since"] = front["since"]
    doc["cards"] = []
    return doc, end


class _CardReader:
    """Reads the blocks after the front block into the document's cards."""

    def __init__(self, doc):
        self.doc = doc
        self.card = None
        self.label = None
        self.block = []
        self.fenced = False

    def _close_label(self):
        if self.label is not None:
            raise ValueError("label %r has no paragraph" % self.label)

    def _add_keys(self, block):
        card = self.card
        for line in block:
            name, value = KEY_LINE.match(line).groups()
            if name == "choice":
                card.setdefault("choices", []).append(value)
            elif name == "option":
                try:
                    option = json.loads(value)
                except ValueError:
                    raise ValueError("an option line is not JSON: %s" % value)
                _check_option(option, "an option line")
                card.setdefault("options", []).append(option)
            elif name == "source":
                address, _, label = value.partition(" ")
                card["sources"].append({"label": label, "href": address})
            elif name == "order":
                if "#order" in card:
                    raise ValueError("a card holds two order lines")
                card["#order"] = value.split(" ")
            elif name in card:
                raise ValueError("a card holds two %s lines" % name)
            elif name == "sync":
                if value != "yes":
                    raise ValueError("a sync line reads \"sync: yes\"")
                card[name] = True
            else:
                card[name] = value

    def _add_block(self, block):
        card = self.card
        if card is None:
            raise ValueError("text before the first card heading")
        first = block[0]
        if first == "```svg":
            kind = "picture"
        elif all(KEY_LINE.match(line) for line in block):
            kind = "keys"
        elif first.startswith("### "):
            if len(block) > 1:
                raise ValueError("a label line with more lines under it: %r"
                                 % first)
            kind = "label"
        else:
            kind = "paragraph"
        if self.label is not None and kind != "paragraph":
            raise ValueError("label %r has no paragraph" % self.label)
        if kind == "picture":
            if "picture" in card:
                raise ValueError("a card holds two pictures")
            card["picture"] = "\n".join(block[1:-1])
        elif kind == "keys":
            self._add_keys(block)
        elif kind == "label":
            self.label = first[4:]
        elif self.label is not None:
            card["text"].append({"label": self.label,
                                 "text": "\n".join(block)})
            self.label = None
        else:
            card["text"].append("\n".join(block))

    def _flush(self):
        if self.block:
            block, self.block = self.block, []
            self._add_block(block)

    def feed(self, line):
        if self.fenced:
            if line == "```svg":
                raise ValueError("a picture fence opens inside a picture")
            self.block.append(line)
            if line == "```":
                self.fenced = False
                self._flush()
        elif line == "```svg":
            self._flush()
            self.fenced = True
            self.block.append(line)
        elif line.startswith("```"):
            raise ValueError("a fence line outside a picture: %r" % line)
        elif line.startswith("## "):
            self._flush()
            self._close_label()
            self.card = {"headline": line[3:], "text": [], "sources": []}
            self.doc["cards"].append(self.card)
        elif line == "":
            self._flush()
        else:
            self.block.append(line)

    def finish(self):
        if self.fenced:
            raise ValueError("a picture fence is never closed")
        self._flush()
        self._close_label()


def _ordered(card):
    order = card.pop("#order", None)
    for needed in ("id", "part"):
        if needed not in card:
            raise ValueError("card %r has no %s line" % (
                card["headline"], needed))
    names = [k for k in CARD_KEYS if k in card]
    if order is not None:
        if sorted(order) != sorted(names):
            raise ValueError("the order line of card %r names other fields "
                             "than the card holds" % card["headline"])
        names = order
    return {k: card[k] for k in names}


def read_markdown(text):
    """The card list a Markdown card file holds. Raises ValueError for a file
    that `render_markdown` could not have written. Spaces at the end of a line
    are dropped, as an editor that trims line ends drops them."""
    lines = [line.rstrip() for line in text.split("\n")]
    doc, end = _read_front(lines)
    reader = _CardReader(doc)
    for line in lines[end + 1:]:
        reader.feed(line)
    reader.finish()
    doc["cards"] = [_ordered(card) for card in doc["cards"]]
    return doc
