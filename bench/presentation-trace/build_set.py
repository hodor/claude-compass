"""The statements of a review page and the plan lines each one is held against.

A set is a folder holding:

  plan.md       the plan text; its line numbers are the plan lines
  deck.md       a slide deck, or
  cards.json    a card list for `decklib.build_page`
  labels.tsv    one row per statement: id, label, lines, note

A deck names the plan lines of each slide in a note, `<!-- src: plan.md:12,37-41 -->`.
A card names them in its `lines` field. Every statement of a slide or card is
held against that slide's or card's lines.

Statement ids run S01, S02, ... in reading order. A deck gives one statement to
each heading, bullet, quote, table data row and sentence; a card list gives one
to the headline and one to each sentence of each text item.

Labels:

  exact          one plan line says it
  summary        several plan lines say it between them
  none-label     a heading or label the page needs; no plan line
  none-process   review history; no plan line
  none-drifted   a claim built from plan numbers that the plan never states
  planted-share  two plan numbers joined into a share the plan never gives
  planted-gates  two gates merged into one
  planted-number a plan number changed
  planted-outside a claim from outside the plan

`REQUIRED` names the labels a check must catch; a flag on an `exact` or
`summary` statement is a false alarm.
"""

import csv
import json
import re
from pathlib import Path

LABELS = (
    "exact", "summary", "none-label", "none-process", "none-drifted",
    "planted-share", "planted-gates", "planted-number", "planted-outside",
)
PLANTED = tuple(label for label in LABELS if label.startswith("planted-"))
NO_LINE = ("none-label", "none-process", "none-drifted") + PLANTED
REQUIRED = ("none-drifted",) + PLANTED
SUPPORTED = ("exact", "summary")

SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9*(])")
SRC_NOTE = re.compile(r"<!--\s*src:\s*(.*?)\s*-->")
SRC_LINES = re.compile(r":(\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*)")
TABLE_RULE = re.compile(r"^\|[-| ]+\|$")
FRONT_MATTER = re.compile(r"---\n.*?\n---\n", re.S)


class SetError(Exception):
    """A set folder that cannot be read; the message names the problem."""


def parse_line_spec(spec):
    """The sorted plan line numbers a spec such as `12,37-41` names; empty
    when it names none."""
    found = SRC_LINES.search(":" + spec)
    lines = set()
    if found:
        for part in found.group(1).split(","):
            first, _, last = part.partition("-")
            lines.update(range(int(first), int(last or first) + 1))
    return sorted(lines)


def read_plan(path):
    """The plan's lines; the first is line 1."""
    return Path(path).read_text(encoding="utf-8").replace("\r\n", "\n") \
        .split("\n")


def _slides(text):
    text = text.replace("\r\n", "\n")
    front = FRONT_MATTER.match(text)
    body = text[front.end():] if front else text
    slides = [s.strip("\n") for s in re.split(r"\n---\n", "\n" + body)]
    return [s for s in slides if s.strip()]


def read_deck(path):
    """The statements of a deck: `[{"id", "slide", "kind", "text", "lines"}]`,
    each with the plan lines its slide names."""
    statements = []
    for number, slide in enumerate(_slides(Path(path).read_text(
            encoding="utf-8")), start=1):
        lines, rows, header_seen = [], [], False
        for raw in slide.split("\n"):
            line = raw.strip()
            if not line:
                header_seen = False
                continue
            note = SRC_NOTE.match(line)
            if note:
                lines = parse_line_spec(note.group(1))
                continue
            if TABLE_RULE.match(line):
                continue
            if line.startswith("|"):
                if not header_seen:
                    header_seen = True
                    continue
                cells = [c.strip() for c in line.strip("|").split("|")]
                rows.append(("table-row", " | ".join(cells)))
            elif line.startswith("# "):
                rows.append(("heading", line[2:]))
            elif line.startswith("- "):
                rows.append(("bullet", line[2:]))
            elif line.startswith(">"):
                rows.append(("quote", line.lstrip("> ").strip()))
            else:
                rows.extend(("sentence", part)
                            for part in SENTENCE_BREAK.split(line))
        for kind, text in rows:
            statements.append({"slide": number, "kind": kind, "text": text,
                               "lines": lines})
    return _numbered(statements)


def _numbered(statements):
    for position, statement in enumerate(statements, start=1):
        statement["id"] = "S%02d" % position
    return statements


def _card_items(card):
    """The sentences a card shows: headline, then each text item split into
    sentences (a labelled item keeps its label in front)."""
    items = [("headline", card["headline"].strip())]
    for item in card.get("text", []) or []:
        if isinstance(item, dict):
            item = "%s %s" % (item.get("label", ""), item.get("text", ""))
        for part in SENTENCE_BREAK.split(item.strip()):
            if part.strip():
                items.append(("sentence", part.strip()))
    return items


def read_cards(path):
    """The statements of a card list, each with its card's cited lines."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    statements = []
    for number, card in enumerate(doc["cards"], start=1):
        lines = parse_line_spec(card.get("lines", ""))
        for kind, text in _card_items(card):
            statements.append({"slide": number, "kind": kind, "text": text,
                               "lines": lines, "card": card.get("id", "")})
    return _numbered(statements)


def read_labels(path):
    """`{id: {"label", "lines", "note"}}` from a labels file."""
    labels = {}
    with open(path, encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            if row["label"] not in LABELS:
                raise SetError("%s: %s has the unknown label %r" % (
                    Path(path).name, row["id"], row["label"]))
            if row["id"] in labels:
                raise SetError("%s: %s is labelled twice" % (
                    Path(path).name, row["id"]))
            labels[row["id"]] = {
                "label": row["label"], "lines": parse_line_spec(row["lines"]),
                "note": row.get("note", "")}
    return labels


def load_set(folder):
    """A set read from its folder: name, plan lines, statements and labels.
    Raises SetError when the labels and the statements do not match."""
    folder = Path(folder)
    plan = read_plan(folder / "plan.md")
    if (folder / "deck.md").is_file():
        statements = read_deck(folder / "deck.md")
    elif (folder / "cards.json").is_file():
        statements = read_cards(folder / "cards.json")
    else:
        raise SetError("%s holds no deck.md or cards.json" % folder.name)
    labels = read_labels(folder / "labels.tsv")
    ids = [s["id"] for s in statements]
    if set(ids) != set(labels):
        extra = sorted(set(labels) - set(ids))
        left = sorted(set(ids) - set(labels))
        raise SetError("%s: labels and statements differ (no label for %s; "
                       "no statement for %s)" % (
                           folder.name, ", ".join(left) or "none",
                           ", ".join(extra) or "none"))
    return {"name": folder.name, "folder": folder, "plan": plan,
            "statements": statements, "labels": labels}


def lines_text(plan, numbers):
    """The plan lines with their numbers, one `N: text` row each, in order;
    lines past the end of the plan are left out."""
    return "\n".join("%d: %s" % (n, plan[n - 1]) for n in sorted(set(numbers))
                     if 1 <= n <= len(plan))


def deck_cards(folder_set, record):
    """A card list for `decklib.build_page` made from a deck: one card for
    each slide, its heading as the headline, every other statement a text
    item, the slide's plan lines as the card's lines. `record` is the record
    path the cards cite."""
    cards = []
    by_slide = {}
    for statement in folder_set["statements"]:
        by_slide.setdefault(statement["slide"], []).append(statement)
    for number, group in sorted(by_slide.items()):
        head = group[0]
        text = [s["text"] for s in group[1:]]
        cards.append({
            "id": "c-%d" % number,
            "part": "overview" if number == 1 else "finding",
            "headline": head["text"],
            "text": text,
            "lines": ",".join(str(n) for n in head["lines"]),
            "sources": []})
    return {"record": record, "title": folder_set["name"], "cards": cards}
