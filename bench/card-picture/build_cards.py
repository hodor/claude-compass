"""Build the judged cards: half with a picture, and in each half a quarter of
all cards (count // 4) with a planted flaw. Any count of 4 or more works; the
default source holds 12.

    python build_cards.py --out DIR [--source FILE] [--seed N]

The assignment of picture and flaw to each card is written to
DIR/assignment.json before anything else; a DIR that already holds one keeps
it. Then DIR/versions.json holds both versions of every card, and
`compass deck build` draws the page of the assigned versions beside a copy of
the record committed in DIR.

The two versions of a card differ in `picture` alone: a drawing made from the
card's own words with each mark labelled, or a frame saying the card has
no picture. A planted flaw is in both. A card source is
{"title", "record", "record_text", "overview", "cards"} and may hold "design",
{card id: {"shape", "flaws"}}, naming how a card is drawn and which kinds of
flaw it may carry. Without --source the cards are DEFAULT_CARDS: facts of the
Compass review and build process.
"""

import argparse
import copy
import html
import json
import os
import random
import re
import subprocess
import sys
from pathlib import Path

COMPASS = Path(__file__).resolve().parents[2] / "plugin" / "cli" / "compass"
DEFAULT_SEED = 570
NUMBER = re.compile(r"\d+")
FLAW_KINDS = ("number", "step")

OVERVIEW_WORDS = (
    "You decide which of these cards are right.",
    ["Mark every card Good or Bad with the note layer.",
     "Start the mark with sure, maybe or guess."],
)

# (headline, items, shape). A "count" card's number is the length of its list,
# a "sum" card's number is the total of its items, so a changed number shows by
# arithmetic. A "steps" card lists the steps of a process under a limit, so a
# missing step shows only against the record.
DEFAULT_CARDS = [
    ("A sample of 30 notes sorts into three groups.",
     ["5 notes need research.", "7 notes are ideas.",
      "18 notes are instructions or corrections."], "sum"),
    ("A tour step holds at most 2 sentences.",
     ["It names the note it answers.",
      "It says in one or two sentences what changed and why."], "steps"),
    ("Each note on the labelling page offers 4 choices.",
     ["Needs research.", "Idea.", "Instruction.", "Correction."], "count"),
    ("A failing task gets at most 3 fix cycles.",
     ["The tester reports the failing tests.",
      "A fix builder gets only that failure, not the whole task.",
      "A failure still standing after the third cycle goes to the human."],
     "steps"),
    ("The page layer posts 5 kinds of message to its host.",
     ["Saved notes.", "A half-typed draft.", "A send.", "A tour step seen.",
      "An accepted move."], "count"),
    ("A requirement the validator finds failing gets at most 3 fix cycles.",
     ["A targeted fix builder gets the text of the failure only.",
      "The validator runs its checks again.",
      "A failure still standing after the third cycle goes to the human."],
     "steps"),
    ("The note service differs from the prototype in 3 ways.",
     ["It serves the page itself, with the note layer.",
      "It writes the review files that the waiting command reads.",
      "It answers only its own pages."], "count"),
    ("A lesson keeps at most 3 recurrence dates.",
     ["Each recurrence adds its date to the lesson.",
      "A recurrence beyond the third sets the escalated flag with a reason.",
      "The human clears the flag after rewording the lesson or fixing how "
      "it is found."], "steps"),
    ("With no editor named, Open tries 3 editors in order.",
     ["Obsidian, when the project is a vault.", "Visual Studio Code otherwise.",
      "The system application for Markdown files last."], "count"),
    ("A lesson search reads 3 to 5 lesson files.",
     ["Run the lessons command for the document.",
      "Read the files it names that look relevant.",
      "Apply what they say."], "steps"),
    ("The gap research found pictures added to text in 4 other settings.",
     ["Icon arrays raised decisional clarity in a hypothetical treatment "
      "choice.",
      "A credibility judgment study: text with a graphic did better than a "
      "graphic alone.",
      "Reviews of visual aids in risk communication: better risk "
      "understanding, depending on graph literacy.",
      "A screening trial: no knowledge difference."], "count"),
    ("The health check row for web review has 3 states.",
     ["OK with the address while the service runs.",
      "OK when nothing runs, because the first review starts it.",
      "A warning when the recorded service does not answer."], "count"),
]
FLAWS_OF_SHAPE = {"count": ["number"], "sum": ["number"], "steps": ["step"]}
# The drawer each default card is drawn with (DRAWERS below).
DRAWN_AS = {
    "c01": "waffle", "c02": "tour", "c03": "choices", "c04": "fix-loop",
    "c05": "messages", "c06": "fix-loop", "c07": "differences",
    "c08": "recurrences", "c09": "editors", "c10": "lesson-search",
    "c11": "settings", "c12": "states",
}


def _lines_of(headline, items):
    return [headline] + list(items)


def default_source():
    """The default card source, with a record that states every card."""
    record = ["# Cards to judge", ""]

    def card(card_id, part, headline, items):
        first = len(record) + 1
        record.extend(_lines_of(headline, items))
        cited = "%d-%d" % (first, len(record))
        record.append("")
        return {"id": card_id, "part": part, "headline": headline,
                "text": list(items), "lines": cited, "sources": []}

    overview = card("c-overview", "overview", *OVERVIEW_WORDS)
    overview["picture"] = _picture("c-overview", overview, "overview")
    cards, design = [], {}
    for number, (headline, items, shape) in enumerate(DEFAULT_CARDS, start=1):
        made = card("c%02d" % number, "constraint", headline, items)
        cards.append(made)
        design[made["id"]] = {"shape": DRAWN_AS[made["id"]],
                              "flaws": FLAWS_OF_SHAPE[shape]}
    return {"title": "Judge the cards", "record": "card-picture-cards.md",
            "record_text": "\n".join(record).rstrip() + "\n",
            "overview": overview, "cards": cards, "design": design}


def make_assignment(card_ids, seed, carries=None):
    """Which cards show a picture and which carry a flaw, fixed by the seed.

    `carries` maps a card id to the kinds of flaw the card can carry; a card
    absent from it can carry both. Each half by picture takes a quarter of all
    cards as flawed, from the cards that can carry a flaw in shuffled order.
    The kinds alternate across the flawed cards, except where a card can carry
    one kind only. A half with too few capable cards takes cards that cannot
    carry the kind given, which `plant_flaw` then refuses by name.
    """
    count = len(card_ids)
    if count < 4:
        raise ValueError("%d cards cannot be halved by picture and by flaw; "
                         "at least 4 are needed" % count)
    rng = random.Random(seed)
    order = list(card_ids)
    rng.shuffle(order)
    half, quarter = count // 2, count // 4
    first = rng.randrange(2)
    preferred = FLAW_KINDS[first:] + FLAW_KINDS[:first]
    carries = carries or {}
    given = {}
    used = {kind: 0 for kind in FLAW_KINDS}

    def give(card_id, options):
        kind = min(options, key=lambda k: (used[k], preferred.index(k)))
        used[kind] += 1
        given[card_id] = kind

    for arm in (order[:half], order[half:]):
        chosen = []
        for card_id in arm:
            options = carries.get(card_id, FLAW_KINDS)
            if options and len(chosen) < quarter:
                give(card_id, options)
                chosen.append(card_id)
        for card_id in arm:
            if card_id not in chosen and len(chosen) < quarter:
                give(card_id, FLAW_KINDS)
                chosen.append(card_id)
    picture = set(order[:half])
    return {"seed": seed,
            "cards": [{"id": card_id, "picture": card_id in picture,
                       "flaw": given.get(card_id)} for card_id in card_ids]}


def flaw_kinds(card, allowed=None):
    """The kinds of flaw `plant_flaw` can plant in the card, within `allowed`."""
    items = card.get("text", [])
    words = [card["headline"]] + [_item_words(item) for item in items]
    kinds = []
    if any(NUMBER.search(word) for word in words):
        kinds.append("number")
    if len(items) >= 2:
        kinds.append("step")
    return tuple(kind for kind in kinds if allowed is None or kind in allowed)


def _item_words(item):
    return item if isinstance(item, str) else item["label"] + " " + item["text"]


def plant_flaw(card, flaw, rng):
    """A copy of the card holding one changed number or one dropped item."""
    planted = copy.deepcopy(card)
    if flaw == "step":
        if len(planted.get("text", [])) < 2:
            raise ValueError("card %s has too few items to drop one"
                             % card["id"])
        del planted["text"][rng.randrange(len(planted["text"]))]
    elif flaw == "number":
        places = []
        fields = [(planted, "headline")]
        for index, item in enumerate(planted.get("text", [])):
            if isinstance(item, str):
                fields.append((planted["text"], index))
            else:
                fields.extend([(item, "label"), (item, "text")])
        for holder, key in fields:
            places.extend((holder, key, found)
                          for found in NUMBER.finditer(holder[key]))
        if not places:
            raise ValueError("card %s holds no number to change" % card["id"])
        holder, key, found = rng.choice(places)
        old = int(found.group())
        new = old + 1 if old < 3 else old + rng.choice((-1, 1))
        text = holder[key]
        holder[key] = text[:found.start()] + str(new) + text[found.end():]
    return planted


def _shape_of(card):
    """How the card's items relate to the number in its headline."""
    total = NUMBER.search(card["headline"])
    items = [NUMBER.search(_item_words(item)) for item in card.get("text", [])]
    if total and items:
        if all(items) and sum(int(n.group()) for n in items) == int(total.group()):
            return "sum"
        if int(total.group()) == len(items):
            return "count"
    return "steps"


WIDTH = 320
ROW = 26
LABEL_CHARS = 44


def _rect(x, y, width, filled, height=18):
    paint = ('fill="#6ea8fe" fill-opacity="0.35" stroke="#6ea8fe"' if filled
             else 'fill="none" stroke="#9aa4b2" stroke-dasharray="3 2"')
    return '<rect x="%.1f" y="%d" width="%.1f" height="%d" rx="4" %s/>' % (
        x, y, max(width, 2.0), height, paint)


def _label(x, y, words):
    return '<text x="%.1f" y="%d" font-size="11" fill="currentColor">%s</text>' \
        % (x, y, html.escape(words))


def _short(words, limit=LABEL_CHARS):
    """The words cut at a word boundary to fit `limit` characters, the cut
    marked with an ellipsis; every word kept is one of the given words."""
    words = words.rstrip(".")
    if len(words) <= limit:
        return words
    kept = words[:limit].rsplit(" ", 1)[0]
    return kept.rstrip(",;:") + "\u2026"


def _svg(card_id, name, height, drawn):
    return ('<svg id="pic-%s" role="img" aria-label="%s" viewBox="0 0 %d %d" '
            'width="%d" height="%d"><title>%s</title>%s</svg>'
            % (html.escape(card_id, quote=True), name, WIDTH, height, WIDTH,
               height, name, "".join(drawn)))


def _picture(card_id, card, shape):
    """A drawing of the card's own words, each mark labelled with the words it
    stands for.

    "sum": a bar of the headline total above one bar per part, on one scale,
    each labelled with its part's words. "count": as many slots as the
    headline states, one row each; the first slots hold the items by name and
    any slot no item fills stays empty. "steps": one labelled mark per item,
    linked top to bottom.
    """
    if shape in DRAWERS:
        return _drawing(card_id, card, shape)
    items = [_item_words(item) for item in card.get("text", [])]
    name = html.escape(" ".join([card["headline"]] + items), quote=True)
    drawn = []
    total = NUMBER.search(card["headline"])
    if shape == "sum" and total:
        whole = int(total.group())
        parts = [int(found.group()) if found else 0
                 for found in map(NUMBER.search, items)]
        unit = 300.0 / max(whole, sum(parts), 1)
        drawn.append(_rect(10, 6, whole * unit, False))
        drawn.append(_label(16, 19, _short(card["headline"])))
        y = 6 + ROW + 6
        for part, words in zip(parts, items):
            drawn.append(_rect(10, y, part * unit, True))
            drawn.append(_label(16, y + 13, _short(words)))
            y += ROW
        height = y + 4
    elif shape == "count" and total:
        slots = int(total.group())
        drawn.append(_label(10, 16, _short(card["headline"])))
        y = 26
        for index in range(max(slots, len(items))):
            if index < slots:
                drawn.append(_rect(10, y, 300, index < len(items)))
            if index < len(items):
                drawn.append(_label(18, y + 13, _short(items[index], 46)))
            y += ROW
        height = y + 4
    else:
        y = 6
        for index, words in enumerate(items):
            drawn.append(_rect(10, y, 300, True))
            drawn.append(_label(18, y + 13, _short(words, 46)))
            if index + 1 < len(items):
                drawn.append('<path d="M20 %dv8" stroke="currentColor"/>'
                             % (y + 18))
            y += ROW
        height = y + 4
    return _svg(card_id, name, max(height, 40), drawn)


# Drawings of the default cards. Each drawer reads the planted card (headline
# number and items as shown), so a changed number or a dropped item changes the
# drawing the same way it changes the text. Every label is one or two words
# taken from the card's own text.

GREEN, AMBER, RED, BLUE, PURPLE, GREY = (
    "#57b36a", "#e0a84a", "#e5534b", "#6ea8fe", "#a78bfa", "#9aa4b2")
PART_COLOURS = (BLUE, AMBER, GREEN, PURPLE, "#4fc1c9")
DRAW_W = 480
BG = "#1e2227"


def _t(x, y, words, size=12, anchor="middle", weight="normal"):
    return ('<text x="%.1f" y="%.1f" font-size="%d" text-anchor="%s" '
            'font-weight="%s" fill="currentColor">%s</text>'
            % (x, y, size, anchor, weight, html.escape(words)))


def _r(x, y, w, h, fill="none", stroke=GREY, rx=4, dash=None, width=1.5,
       opacity=None):
    extra = ' stroke-dasharray="%s"' % dash if dash else ""
    if opacity is not None:
        extra += ' fill-opacity="%s"' % opacity
    return ('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="%s" '
            'fill="%s" stroke="%s" stroke-width="%s"%s/>'
            % (x, y, w, h, rx, fill, stroke, width, extra))


def _c(cx, cy, r, fill="none", stroke=GREY, dash=None, width=1.5):
    extra = ' stroke-dasharray="%s"' % dash if dash else ""
    return ('<circle cx="%.1f" cy="%.1f" r="%.1f" fill="%s" stroke="%s" '
            'stroke-width="%s"%s/>' % (cx, cy, r, fill, stroke, width, extra))


def _p(d, stroke=GREY, fill="none", width=1.5, dash=None):
    extra = ' stroke-dasharray="%s"' % dash if dash else ""
    return ('<path d="%s" fill="%s" stroke="%s" stroke-width="%s" '
            'stroke-linecap="round" stroke-linejoin="round"%s/>'
            % (d, fill, stroke, width, extra))


def _arrow(x1, y1, x2, y2, colour=GREY, dash=None, width=1.5):
    import math
    angle = math.atan2(y2 - y1, x2 - x1)
    head = [(x2 - 8 * math.cos(angle - 0.45), y2 - 8 * math.sin(angle - 0.45)),
            (x2 - 8 * math.cos(angle + 0.45), y2 - 8 * math.sin(angle + 0.45))]
    return (_p("M%.1f %.1fL%.1f %.1f" % (x1, y1, x2, y2), colour, width=width,
               dash=dash)
            + _p("M%.1f %.1fL%.1f %.1fL%.1f %.1fZ" % (head[0][0], head[0][1],
                                                      x2, y2, head[1][0],
                                                      head[1][1]),
                 colour, fill=colour, width=1))


def _person(x, y, colour=BLUE):
    return (_c(x, y - 9, 6, fill=colour, stroke=colour)
            + _p("M%.1f %.1fq%.1f -16 %.1f 0" % (x - 11, y + 12, 11, 22),
                 colour, fill=colour))


def _file(x, y, colour=GREY, fill="none", dash=None, w=22, h=28):
    fold = 7
    return (_p("M%.1f %.1fh%.1fl%.1f %.1fv%.1fh%.1fz"
               % (x, y, w - fold, fold, fold, h - fold, -w), colour, fill=fill,
               dash=dash)
            + _p("M%.1f %.1fv%.1fh%.1f" % (x + w - fold, y, fold, fold),
                 colour, dash=dash))


def _envelope(x, y, colour, dash=None, fill=None):
    return (_r(x, y, 26, 18, fill=fill or colour, stroke=colour, rx=2,
               dash=dash, opacity=0.3 if fill is None else None)
            + _p("M%.1f %.1fl13 10l13 -10" % (x, y), colour, dash=dash))


def _tick(x, y, colour=GREEN):
    return _p("M%.1f %.1fl4 4l8 -9" % (x - 6, y), colour, width=2.5)


def _cross(x, y, colour=RED, size=5):
    return _p("M%.1f %.1fl%d %dM%.1f %.1fl%d %d"
              % (x - size, y - size, 2 * size, 2 * size,
                 x + size, y - size, -2 * size, 2 * size), colour, width=2.5)


def _flag(x, y, colour=RED):
    return (_p("M%.1f %.1fv-30" % (x, y), "currentColor", width=2)
            + _p("M%.1f %.1fh18l-5 7l5 7h-18z" % (x, y - 30), colour,
                 fill=colour))


def _server(x, y, colour=GREY, fill="none"):
    return (_r(x, y, 34, 12, fill=fill, stroke=colour, rx=2)
            + _r(x, y + 15, 34, 12, fill=fill, stroke=colour, rx=2)
            + _c(x + 6, y + 6, 1.8, fill=colour, stroke=colour)
            + _c(x + 6, y + 21, 1.8, fill=colour, stroke=colour))


def _pick(item, choices):
    """The first of `choices` found in `item`, spelt as the item spells it."""
    for choice in choices:
        found = re.search(r"\b%s\b" % re.escape(choice), item, re.IGNORECASE)
        if found:
            return found.group()
    return None


def _items(card):
    return [_item_words(item) for item in card.get("text", [])]


def _number(words, default=0):
    found = NUMBER.search(words)
    return int(found.group()) if found else default


def _draw_overview(card):
    items = " ".join(_items(card))
    drawn = []
    marks = [(w, GREEN if w.lower() == "good" else RED)
             for w in (_pick(items, ["Good"]), _pick(items, ["Bad"])) if w]
    for index, (word, colour) in enumerate(marks):
        x = 20 + index * 90
        drawn.append(_r(x, 14, 64, 84, fill="#ffffff", stroke=GREY, rx=6,
                        opacity=0.06))
        for line in range(4):
            drawn.append(_p("M%d %dh%d" % (x + 10, 32 + line * 12,
                                           40 - (line % 2) * 14), GREY))
        drawn.append(_c(x + 58, 18, 13, fill=colour, stroke=colour))
        drawn.append(_tick(x + 58, 18, "#ffffff") if colour == GREEN
                     else _cross(x + 58, 18, "#ffffff", 4))
        drawn.append(_t(x + 32, 118, word, 13, weight="bold"))
    levels = [w for w in (_pick(items, ["sure"]), _pick(items, ["maybe"]),
                          _pick(items, ["guess"])) if w]
    for index, word in enumerate(levels):
        x = 240 + index * 74
        height = 70 - index * 22
        drawn.append(_r(x, 98 - height, 40, height, fill=BLUE, stroke=BLUE,
                        opacity=1 - index * 0.3))
        drawn.append(_t(x + 20, 118, word, 13))
    return 128, drawn


def _draw_waffle(card):
    total = _number(card["headline"])
    parts = []
    for index, item in enumerate(_items(card)):
        word = _pick(item, ["research", "ideas", "instructions"]) or ""
        parts.append((_number(item), word, PART_COLOURS[index % 5]))
    cells = max(total, sum(n for n, _, _ in parts))
    colours = [colour for n, _, colour in parts for _ in range(n)]
    rows, size, step = 5, 15, 18
    drawn = []
    for cell in range(cells):
        x, y = 14 + (cell // rows) * step, 14 + (cell % rows) * step
        if cell < len(colours):
            over = cell >= total
            drawn.append(_r(x, y, size, size, fill=colours[cell],
                            stroke=RED if over else colours[cell], rx=3,
                            width=2 if over else 1))
        else:
            drawn.append(_r(x, y, size, size, stroke=GREY, rx=3, dash="2 2"))
    columns = (cells + rows - 1) // rows
    bar_y = 14 + rows * step + 8
    x = 14.0
    for n, word, colour in parts:
        drawn.append(_r(x, bar_y, max(n * step / rows - 1, 2), 10,
                        fill=colour, stroke=colour, rx=2))
        x += n * step / rows
    drawn.append(_t(14 + columns * step / 2, bar_y + 28, "%d notes" % total,
                    13, weight="bold"))
    for index, (n, word, colour) in enumerate(parts):
        y = 26 + index * 34
        drawn.append(_r(250, y - 12, 18, 18, fill=colour, stroke=colour, rx=3))
        drawn.append(_t(278, y + 3, str(n), 18, "start", "bold"))
        drawn.append(_t(314, y + 2, word, 13, "start"))
    return max(bar_y + 40, 30 + len(parts) * 34), drawn


def _draw_tour(card):
    limit = _number(card["headline"], 2)
    items = _items(card)
    names = next((i for i in items if _pick(i, ["names"])), None)
    says = next((i for i in items if _pick(i, ["changed"])), None)
    drawn = [_r(14, 24, 110, 84, fill=GREY, stroke=GREY, rx=6, opacity=0.08),
             _c(70, 60, 11, fill=AMBER, stroke=AMBER)]
    if names:
        drawn.append(_t(70, 92, _pick(names, ["note"]), 12))
    bx, by, bw = 200, 14, 262
    bh = 40 + limit * 28
    drawn.append(_r(bx, by, bw, bh, fill=BLUE, stroke=BLUE, rx=12,
                    opacity=0.12))
    drawn.append(_p("M%d %dl-18 10l18 6" % (bx, by + 40), BLUE, fill=BLUE))
    drawn.append(_t(bx + bw - 12, by + 20,
                    _pick(card["headline"], ["at most %d" % limit]) or "",
                    11, "end"))
    labels = [_pick(says, ["changed"]), _pick(says, ["why"])] if says else []
    for slot in range(limit):
        y = by + 42 + slot * 28
        solid = slot == 0
        if slot < len(labels) and says:
            drawn.append(_p("M%d %dh%d" % (bx + 16, y, 150), BLUE, width=5,
                            dash=None if solid else "8 5"))
            drawn.append(_t(bx + 180, y + 4, labels[slot], 12, "start"))
        else:
            drawn.append(_p("M%d %dh%d" % (bx + 16, y, 150), GREY, dash="4 4"))
    if names:
        drawn.append(_arrow(bx - 20, by + 50, 86, 60, AMBER, width=2))
        drawn.append(_t(162, 86, _pick(names, ["names"]), 12))
    return max(by + bh + 14, 124), drawn


def _choice_icon(word, x, y, colour):
    lower = word.lower()
    if "research" in lower:
        return (_c(x - 2, y - 2, 6, stroke=colour, width=2)
                + _p("M%.1f %.1fl6 6" % (x + 2, y + 2), colour, width=2.5))
    if "idea" in lower:
        return (_c(x, y - 2, 6, fill=colour, stroke=colour)
                + _p("M%.1f %.1fh6" % (x - 3, y + 7), colour, width=2))
    if "instruction" in lower:
        return _arrow(x - 7, y, x + 7, y, colour, width=2.5)
    return _p("M%.1f %.1fl10 -10l3 3l-10 10h-3z" % (x - 6, y + 6), colour,
              fill=colour)


def _draw_choices(card):
    slots = _number(card["headline"])
    items = _items(card)
    count = max(slots, len(items), 1)
    drawn = [_r(14, 10, 452, 34 + ((count + 1) // 2) * 40, fill=AMBER,
                stroke=AMBER, rx=8, opacity=0.1),
             _p("M14 34h452", AMBER),
             _p("M26 18h120M26 26h80", AMBER, width=3),
             _t(452, 26, _pick(card["headline"], ["note"]) or "", 11, "end")]
    for index in range(count):
        x = 30 + (index % 2) * 218
        y = 44 + (index // 2) * 40
        if index < len(items):
            colour = PART_COLOURS[index % 5]
            stroke = RED if index >= slots else colour
            word = items[index].rstrip(".")
            word = _pick(word, ["research"]) if len(word.split()) > 1 else word
            drawn.append(_r(x, y, 200, 30, fill=colour, stroke=stroke, rx=15,
                            opacity=0.18, width=2))
            drawn.append(_choice_icon(word, x + 22, y + 15, colour))
            drawn.append(_t(x + 40, y + 20, word, 13, "start"))
        else:
            drawn.append(_r(x, y, 200, 30, stroke=GREY, rx=15, dash="4 3"))
    return 54 + ((count + 1) // 2) * 40, drawn


def _test_tube(x, y, colour):
    return (_p("M%.1f %.1fv14a4 4 0 0 0 8 0v-14" % (x - 4, y - 10), colour,
               width=2)
            + _p("M%.1f %.1fh12" % (x - 6, y - 10), colour, width=2)
            + _p("M%.1f %.1fv5a4 4 0 0 0 8 0v-5z" % (x - 4, y - 1), colour,
                 fill=colour))


def _checklist(x, y, colour):
    drawn = _r(x - 9, y - 11, 18, 22, stroke=colour, rx=2, width=2)
    for row in range(3):
        drawn += _p("M%.1f %.1fl2 2l3 -4M%.1f %.1fh5"
                    % (x - 6, y - 5 + row * 6, x, y - 4 + row * 6), colour,
                    width=1.5)
    return drawn


def _wrench(x, y, colour):
    return (_p("M%.1f %.1fl10 -10" % (x - 6, y + 6), colour, width=4)
            + _c(x + 5, y - 5, 4, fill=BG, stroke=colour, width=2.5))


def _draw_fix_loop(card):
    import math
    cycles = _number(card["headline"], 3)
    items = _items(card)
    checker_item = next((i for i in items
                         if _pick(i, ["tester", "validator"])), None)
    checker = _pick(checker_item or "", ["tester", "validator"])
    fixer_item = next((i for i in items if _pick(i, ["fix builder"])), None)
    human_item = next((i for i in items if _pick(i, ["human"])), None)
    drawn, r = [], 28
    for cycle in range(cycles):
        cx, cy = 58 + cycle * 100, 70
        drawn.append(_p("M%.1f %.1fA%d %d 0 1 1 %.1f %.1f"
                        % (cx - r, cy, r, r, cx - r * math.cos(0.5),
                           cy + r * math.sin(0.5)), GREY, width=2))
        drawn.append(_arrow(cx - r * math.cos(0.9), cy + r * math.sin(0.9),
                            cx - r, cy + 2, GREY, width=2))
        if checker_item:
            drawn.append(_c(cx, cy - r, 13, fill=BG, stroke=RED, width=2))
            drawn.append(_test_tube(cx, cy - r, RED) if checker == "tester"
                         or checker == "Tester" else _checklist(cx, cy - r, RED))
        if fixer_item:
            drawn.append(_c(cx, cy + r, 13, fill=BG, stroke=BLUE, width=2))
            drawn.append(_wrench(cx, cy + r, BLUE))
        for pip in range(cycles):
            drawn.append(_c(cx - (cycles - 1) * 5 + pip * 10, cy, 3,
                            fill=GREY if pip <= cycle else "none",
                            stroke=GREY, width=1))
        if cycle + 1 < cycles:
            drawn.append(_arrow(cx + r + 4, cy, cx + 100 - r - 6, cy, GREY))
        if checker_item:
            drawn.append(_t(cx, cy - r - 18, checker, 11))
        if fixer_item:
            drawn.append(_t(cx, cy + r + 26, _pick(fixer_item,
                                                   ["fix builder"]), 11))
    last = 58 + (cycles - 1) * 100
    third = _pick(human_item or "", ["third cycle"])
    if third:
        drawn.append(_t(last, 146, third, 11, weight="bold"))
    if human_item:
        drawn.append(_arrow(last + r + 4, 70, last + r + 70, 70, RED, width=2))
        drawn.append(_t(last + r + 37, 62, _pick(human_item, ["still"]) + " "
                        + (_pick(card["headline"], ["failing"]) or ""), 11))
        drawn.append(_person(last + r + 92, 70, AMBER))
        drawn.append(_t(last + r + 92, 104, _pick(human_item, ["human"]), 12))
    return 154, drawn


def _draw_messages(card):
    lanes = _number(card["headline"])
    items = _items(card)
    words = ["Saved notes", "draft", "send", "tour step", "accepted move"]
    count = max(lanes, len(items), 1)
    top, gap = 16, 30
    bottom = top + count * gap
    drawn = [_file(14, top + (count * gap) / 2 - 34, BLUE, w=52, h=64),
             _t(40, top + (count * gap) / 2 + 48,
                _pick(card["headline"], ["page layer"]) or "", 12)]
    tray_y = top + count * gap / 2 + 6
    drawn.append(_r(376, top - 6, 92, count * gap + 30, fill=GREY,
                    stroke=GREY, rx=6, opacity=0.12))
    drawn.append(_p("M376 %.1fh92" % (top + 8), GREY))
    drawn.append(_t(422, top + 4, _pick(card["headline"], ["host"]) or "",
                    11))
    stacked = min(len(items), lanes)
    for index in range(stacked):
        drawn.append(_envelope(408, tray_y + 14 - index * 6, BLUE, fill=BG))
    drawn.append(_p("M392 %.1fv22h60v-22" % (tray_y + 14), "currentColor",
                    width=2))
    for index in range(count):
        y = top + index * gap + gap / 2
        if index < len(items):
            colour = BLUE if index < lanes else RED
            word = _pick(items[index], words) or ""
            drawn.append(_p("M72 %.1fH100" % y, colour))
            drawn.append(_envelope(100, y - 9, colour, fill=BG))
            drawn.append(_t(134, y + 4, word, 12, "start"))
            drawn.append(_arrow(142 + 7 * len(word), y, 386, tray_y + 10,
                                colour, width=1))
        else:
            drawn.append(_p("M72 %.1fH360" % y, GREY, dash="3 4"))
            drawn.append(_envelope(100, y - 9, GREY, dash="3 3", fill=BG))
    return bottom + 30, drawn


def _terminal(x, y, colour):
    return (_r(x, y, 34, 24, fill="#1b1f24", stroke=colour, rx=3)
            + _p("M%.1f %.1fl4 4l-4 4M%.1f %.1fh8" % (x + 6, y + 7, x + 14,
                                                     y + 17), colour, width=2))


def _draw_differences(card):
    rows = _number(card["headline"])
    items = _items(card)
    count = max(rows, len(items), 1)
    old = _pick(card["headline"], ["prototype"]) or ""
    new = _pick(card["headline"], ["note service"]) or ""
    height = 54 + count * 52
    drawn = [_r(10, 30, 180, height - 36, fill=GREY, stroke=GREY, rx=8,
                opacity=0.08),
             _r(260, 30, 210, height - 36, fill=GREEN, stroke=GREEN, rx=8,
                opacity=0.1),
             _t(100, 20, old, 13, weight="bold"),
             _t(365, 20, new, 13, weight="bold")]
    for index in range(count):
        y = 44 + index * 52
        if index >= len(items):
            drawn.append(_r(20, y, 160, 40, stroke=GREY, rx=6, dash="4 3"))
            drawn.append(_r(270, y, 190, 40, stroke=GREY, rx=6, dash="4 3"))
            continue
        item = items[index]
        edge = RED if index >= rows else GREEN
        if index >= rows:
            drawn.append(_r(266, y - 4, 198, 48, stroke=RED, rx=8, width=2))
        if _pick(item, ["page itself"]):
            drawn.append(_file(80, y + 4, GREY, w=26, h=32))
            drawn.append(_cross(130, y + 20, GREY))
            drawn.append(_file(290, y + 4, BLUE, w=26, h=32))
            drawn.append(_r(286, y + 14, 34, 10, fill=AMBER, stroke=AMBER,
                            rx=2, opacity=0.6))
            drawn.append(_t(330, y + 16, _pick(item, ["page itself"]), 11,
                            "start"))
            drawn.append(_t(330, y + 32, _pick(item, ["note layer"]) or "",
                            11, "start"))
        elif _pick(item, ["review files"]):
            drawn.append(_terminal(80, y + 8, GREY))
            drawn.append(_cross(136, y + 20, GREY))
            drawn.append(_file(282, y + 10, BLUE, w=16, h=22))
            drawn.append(_file(288, y + 6, BLUE, w=16, h=22))
            drawn.append(_arrow(310, y + 20, 336, y + 20, edge))
            drawn.append(_terminal(340, y + 8, GREEN))
            drawn.append(_t(380, y + 16, _pick(item, ["review files"]), 11,
                            "start"))
            drawn.append(_t(380, y + 32, _pick(item, ["waiting"]) or "", 11,
                            "start"))
        else:
            drawn.append(_file(60, y + 6, GREY, w=18, h=24))
            drawn.append(_file(110, y + 6, GREY, w=18, h=24))
            drawn.append(_arrow(82, y + 18, 104, y + 18, GREY))
            drawn.append(_r(290, y + 14, 16, 14, fill=GREEN, stroke=GREEN,
                            rx=2))
            drawn.append(_p("M%d %dv-5a6 6 0 0 1 12 0v5" % (292, y + 14),
                            GREEN, width=2))
            drawn.append(_file(320, y + 6, BLUE, w=18, h=24))
            drawn.append(_tick(352, y + 18, GREEN))
            drawn.append(_t(372, y + 24, _pick(item, ["own pages"]) or "", 11,
                            "start"))
    return height, drawn


def _calendar(x, y, colour):
    return (_r(x - 10, y - 9, 20, 18, fill=BG, stroke=colour, rx=2)
            + _p("M%.1f %.1fh20" % (x - 10, y - 3), colour, width=2)
            + _p("M%.1f %.1fv-4M%.1f %.1fv-4" % (x - 5, y - 9, x + 5, y - 9),
                 colour, width=2))


def _draw_recurrences(card):
    keep = _number(card["headline"], 3)
    items = _items(card)
    dated = next((i for i in items if _pick(i, ["date"])), None)
    flagged = next((i for i in items if _pick(i, ["escalated"])), None)
    cleared = next((i for i in items if _pick(i, ["clears"])), None)
    gap = 70
    right = 40 + keep * gap
    drawn = [_p("M20 30H%d" % (right + gap), GREY, width=2),
             _r(20, 80, right - 10, 50, fill=BLUE, stroke=BLUE, rx=6,
                opacity=0.1),
             _t(30, 148, _pick(card["headline"], ["lesson"]) or "", 12,
                "start")]
    for slot in range(keep):
        x = 50 + slot * gap
        drawn.append(_calendar(x, 30, BLUE))
        if dated:
            drawn.append(_arrow(x, 42, x, 88, BLUE, width=1.5))
            drawn.append(_r(x - 16, 92, 32, 26, fill=BLUE, stroke=BLUE, rx=3,
                            opacity=0.5))
        else:
            drawn.append(_r(x - 16, 92, 32, 26, stroke=GREY, rx=3, dash="3 3"))
    if dated:
        drawn.append(_t(50 + (keep - 1) * gap / 2, 14,
                        _pick(dated, ["date"]), 11))
    x = right + 20
    drawn.append(_c(x, 30, 7, fill=RED if flagged else GREY,
                    stroke=RED if flagged else GREY))
    if flagged:
        drawn.append(_arrow(x, 40, right - 6, 78, RED, width=1.5))
        drawn.append(_flag(right - 16, 110))
        drawn.append(_t(x + 12, 20, _pick(flagged, ["escalated"]), 11,
                        "start"))
    if cleared:
        drawn.append(_person(right + 90, 104, AMBER))
        drawn.append(_arrow(right + 74, 96, right + 8, 88, AMBER, width=2))
        drawn.append(_t(right + 90, 138, _pick(cleared, ["human clears"])
                        or "", 11))
    return 156, drawn


def _draw_editors(card):
    slots = _number(card["headline"], 3)
    items = _items(card)
    colours = (PURPLE, BLUE, GREY, AMBER, GREEN)
    count = max(slots, len(items), 1)
    opener = _pick(card["headline"], ["Open"]) or ""
    drawn = [_r(10, 14, 64, 30, fill=GREEN, stroke=GREEN, rx=15),
             _t(42, 34, opener, 13, weight="bold")]
    px, py = 74, 29
    for index in range(count):
        x, y = 120 + index * 128, 14 + index * 38
        drawn.append(_arrow(px, py, x - 4, y + 22, GREY, width=1.5))
        for pip in range(index + 1):
            drawn.append(_c(x + 6 + pip * 9, y - 6, 3, fill=GREY,
                            stroke=GREY, width=1))
        if index < len(items):
            word = _pick(items[index], ["Obsidian", "Visual Studio Code",
                                        "system"]) or ""
            colour = colours[index % 5] if index < slots else RED
            drawn.append(_r(x, y, 44, 44, fill=colour, stroke=colour, rx=10,
                            opacity=0.85))
            drawn.append(_r(x + 10, y + 12, 24, 20, fill="#ffffff",
                            stroke="#ffffff", rx=2, opacity=0.8))
            drawn.append(_t(x + 52, y + 20, word, 12, "start"))
            link = _pick(items[index], ["otherwise", "last", "vault"])
            if link:
                drawn.append(_t(x + 52, y + 36, link, 11, "start"))
        else:
            drawn.append(_r(x, y, 44, 44, stroke=GREY, rx=10, dash="4 3"))
        px, py = x + 22, y + 44
    return 14 + (count - 1) * 38 + 60, drawn


def _draw_lesson_search(card):
    numbers = [int(n) for n in NUMBER.findall(card["headline"])] or [3]
    low, high = numbers[0], numbers[-1]
    items = _items(card)
    run = next((i for i in items if _pick(i, ["command"])), None)
    read = next((i for i in items if _pick(i, ["Read"])), None)
    apply = next((i for i in items if _pick(i, ["Apply"])), None)
    drawn = [_file(14, 44, BLUE, w=40, h=52),
             _t(34, 34, _pick(card["headline"], ["lesson search"]) or "", 11)]
    start = 58
    if run:
        drawn.append(_r(84, 52, 64, 36, fill="#1b1f24", stroke=GREEN, rx=4))
        drawn.append(_p("M92 64l6 5l-6 5M102 76h10", GREEN, width=2))
        drawn.append(_t(116, 106, _pick(run, ["lessons"]), 11))
        drawn.append(_arrow(58, 70, 80, 70, GREY))
        start = 152
    if read:
        for index in range(high):
            x, y = 250, 14 + index * 26
            solid = index < low
            drawn.append(_p("M%d 70L%d %d" % (start, x - 4, y + 10), BLUE,
                            dash=None if solid else "3 3", width=1))
            drawn.append(_file(x, y, BLUE, fill=BLUE if solid else "none",
                               dash=None if solid else "3 2", w=16, h=20))
        drawn.append(_p("M280 14v%dM280 %dh6M280 %dh6" % (
            low * 26 - 6, 14, 14 + low * 26 - 6), BLUE))
        drawn.append(_t(292, 14 + low * 13 + 4, str(low), 12, "start",
                        "bold"))
        drawn.append(_p("M280 %dv%dM280 %dh6" % (14 + low * 26, (high - low)
                                                 * 26 - 6, 14 + high * 26 - 6),
                        BLUE, dash="3 2"))
        drawn.append(_t(292, 14 + high * 26 - 10, "to %d" % high, 12,
                        "start", "bold"))
    if apply:
        drawn.append(_p("M300 156Q160 190 44 110", GREEN, width=2))
        drawn.append(_arrow(52, 118, 40, 104, GREEN, width=2))
        drawn.append(_t(180, 186, _pick(apply, ["Apply"]), 12))
    return 194, drawn


def _setting_glyph(item, x, y, colour):
    if _pick(item, ["Icon arrays"]):
        return "".join(_c(x - 10 + (n % 5) * 5, y - 6 + (n // 5) * 6, 2,
                          fill=colour if n < 6 else "none", stroke=colour,
                          width=1) for n in range(15))
    if _pick(item, ["credibility"]):
        return (_c(x, y - 2, 9, fill=colour, stroke=colour)
                + _p("M%.1f %.1fl-4 12l4 -3l4 3l-4 -12" % (x, y + 4), colour,
                     fill=colour) + _tick(x, y - 2, "#ffffff"))
    if _pick(item, ["risk"]):
        return (_p("M%.1f %.1fv20h24" % (x - 12, y - 12), colour)
                + _p("M%.1f %.1fl6 -6l6 3l8 -10" % (x - 10, y + 4), colour,
                     width=2))
    return (_r(x - 8, y - 10, 16, 20, stroke=colour, rx=2)
            + _r(x - 4, y - 12, 8, 4, fill=colour, stroke=colour, rx=1)
            + _p("M%.1f %.1fh8M%.1f %.1fh8" % (x - 4, y - 2, x - 4, y + 3),
                 colour))


def _draw_settings(card):
    columns = _number(card["headline"])
    items = _items(card)
    count = max(columns, len(items), 1)
    width = (DRAW_W - 20) / count
    drawn = []
    for index in range(count):
        x = 10 + index * width + width / 2
        if index >= len(items):
            drawn.append(_r(x - 30, 10, 60, 100, stroke=GREY, rx=6,
                            dash="4 3"))
            continue
        item = items[index]
        colour = BLUE if index < columns else RED
        if index >= columns:
            drawn.append(_r(x - 34, 6, 68, 140, stroke=RED, rx=6, width=2))
        drawn.append(_setting_glyph(item, x, 26, colour))
        if re.search(r"\bno\b", item, re.IGNORECASE):
            drawn.append(_p("M%.1f 80h40" % (x - 20), GREY, width=5))
            outcome = ("no difference" if _pick(item, ["difference"])
                       else _pick(item, ["no"]))
        else:
            dash = "5 4" if _pick(item, ["depending"]) else None
            drawn.append(_arrow(x, 104, x, 52, GREEN, dash=dash, width=5))
            outcome = _pick(item, ["depending", "raised", "better"])
        drawn.append(_t(x, 126, _pick(item, ["Icon arrays", "credibility",
                                             "risk", "screening"]) or "",
                        12, weight="bold"))
        if outcome:
            drawn.append(_t(x, 142, outcome, 12))
    return 152, drawn


def _draw_states(card):
    slots = _number(card["headline"])
    items = _items(card)
    count = max(slots, len(items), 1)
    width = (DRAW_W - 20) / count
    drawn = []
    centres = []
    for index in range(count):
        x = 10 + index * width + width / 2
        centres.append(x)
        if index >= len(items):
            drawn.append(_r(x - 50, 14, 100, 110, stroke=GREY, rx=8,
                            dash="4 3"))
            continue
        item = items[index]
        if index >= slots:
            drawn.append(_r(x - 56, 8, 112, 140, stroke=RED, rx=8, width=2))
        if _pick(item, ["warning"]):
            drawn.append(_server(x - 17, 24, AMBER))
            drawn.append(_p("M%.1f 78l14 24h-28z" % x, AMBER, fill=AMBER))
            drawn.append(_p("M%.1f 88v6" % x, "#1b1f24", width=2.5))
            drawn.append(_t(x, 122, _pick(item, ["warning"]), 12,
                            weight="bold"))
            drawn.append(_t(x, 138, _pick(item, ["not answer"]) or "", 11))
        elif _pick(item, ["nothing runs"]):
            drawn.append(_server(x - 17, 24, GREY))
            drawn.append(_c(x, 90, 12, stroke=GREY, width=3))
            drawn.append(_t(x, 122, _pick(item, ["OK"]) or "", 12,
                            weight="bold"))
            drawn.append(_t(x, 138, _pick(item, ["nothing runs"]), 11))
        else:
            drawn.append(_server(x - 17, 24, GREEN, fill=GREEN))
            drawn.append(_r(x - 40, 82, 80, 16, stroke=GREEN, rx=8))
            drawn.append(_t(x, 94, _pick(item, ["address"]) or "", 10))
            drawn.append(_t(x, 122, _pick(item, ["OK"]) or "", 12,
                            weight="bold"))
            drawn.append(_t(x, 138, _pick(item, ["runs"]) or "", 11))
    running = next((n for n, item in enumerate(items[:count])
                    if _pick(item, ["address"])), None)
    idle = next((n for n, item in enumerate(items[:count])
                 if _pick(item, ["first review"])), None)
    if running is not None and idle is not None:
        a, b = centres[idle], centres[running]
        drawn.append(_p("M%.1f 20Q%.1f -6 %.1f 20" % (a, (a + b) / 2, b + 12),
                        GREEN, width=2, dash="5 3"))
        drawn.append(_arrow(b + 20, 12, b + 12, 22, GREEN, width=2))
        drawn.append(_t((a + b) / 2, 38, _pick(items[idle], ["first review"]),
                        10))
    return 152, drawn


DRAWERS = {
    "overview": _draw_overview, "waffle": _draw_waffle, "tour": _draw_tour,
    "choices": _draw_choices, "fix-loop": _draw_fix_loop,
    "messages": _draw_messages, "differences": _draw_differences,
    "recurrences": _draw_recurrences, "editors": _draw_editors,
    "lesson-search": _draw_lesson_search, "settings": _draw_settings,
    "states": _draw_states,
}


def _drawing(card_id, card, shape):
    """The card drawn by the drawer named `shape`."""
    items = [_item_words(item) for item in card.get("text", [])]
    name = html.escape(" ".join([card["headline"]] + items), quote=True)
    height, drawn = DRAWERS[shape](card)
    return ('<svg id="pic-%s" role="img" aria-label="%s" viewBox="0 0 %d %d" '
            'width="%d" height="%d"><title>%s</title>%s</svg>'
            % (html.escape(card_id, quote=True), name, DRAW_W, height, DRAW_W,
               height, name, "".join(drawn)))


BLANK_WORDS = "No picture on this card"


def _blank(card_id):
    """The stand-in for a card shown without a picture: a frame that says so,
    with no word or number of the card."""
    return ('<svg id="pic-%s" role="img" aria-label="blank frame: %s" '
            'viewBox="0 0 %d 40" width="%d" height="40">'
            '<title>blank frame: %s</title><rect x="1" y="1" width="%d" '
            'height="38" rx="6" fill="none" stroke="#9aa4b2" '
            'stroke-dasharray="4 3"/>'
            '<text x="%d" y="25" font-size="12" text-anchor="middle" '
            'fill="currentColor">%s</text></svg>'
            % (html.escape(card_id, quote=True), BLANK_WORDS, WIDTH, WIDTH,
               BLANK_WORDS, WIDTH - 2, WIDTH // 2, BLANK_WORDS))


def make_versions(cards, assignment, shapes=None):
    """{card id: {"with_picture": card, "without_picture": card}}.

    `shapes` maps a card id to the shape its picture is drawn in; a card
    absent from it is drawn in the shape its own words suggest.
    """
    shapes = shapes or {}
    flaws = {entry["id"]: entry["flaw"] for entry in assignment["cards"]}
    versions = {}
    for card in cards:
        card_id = card["id"]
        rng = random.Random("%s:%s" % (assignment["seed"], card_id))
        planted = plant_flaw(card, flaws[card_id], rng)
        planted.setdefault("text", [])
        planted.setdefault("lines", "")
        shape = shapes.get(card_id) or _shape_of(card)
        drawn = dict(planted, picture=_picture(card_id, planted, shape))
        versions[card_id] = {"with_picture": drawn,
                             "without_picture": dict(planted,
                                                     picture=_blank(card_id))}
    return versions


def _write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def _run(command, cwd, env):
    done = subprocess.run(command, cwd=str(cwd), env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace",
                          timeout=120)
    if done.returncode != 0:
        raise RuntimeError("%s failed:\n%s%s" % (
            " ".join(command), done.stdout, done.stderr))
    return done.stdout


def _outside_env():
    """The environment without the variables that bind git to a repository."""
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def commit_record(out, name, text):
    """Write the record into `out` and commit it in a repository of its own."""
    env = _outside_env()
    (out / name).write_bytes(text.encode("utf-8"))
    if not (out / ".git").exists():
        _run(["git", "init", "--quiet"], out, env)
    _run(["git", "add", "--force", "--", name], out, env)
    if _run(["git", "status", "--porcelain", "--", name], out, env).strip():
        _run(["git", "-c", "user.name=card-picture",
              "-c", "user.email=card-picture@localhost",
              "commit", "--quiet", "-m", "Record of the judged cards",
              "--", name], out, env)


def recorded_assignment(out, card_ids):
    """The assignment already recorded in `out`, or None when there is none."""
    path = out / "assignment.json"
    if not path.is_file():
        return None
    assignment = json.loads(path.read_text(encoding="utf-8"))
    if sorted(entry["id"] for entry in assignment["cards"]) != sorted(card_ids):
        raise ValueError("%s records other cards than the source holds; "
                         "build into an empty folder" % path)
    return assignment


JUDGING_PAGE = "card-picture-judging.html"
NO_PICTURE_STYLE = ("<style>article.no-picture{grid-template-columns:"
                    "minmax(0,1fr);grid-template-areas:\"head\" \"body\"}"
                    "</style>")


def judging_page(page, without):
    """The page the human judges: the built page with the picture area of
    every card in `without` removed, so a card shown without a picture is
    its text alone, laid out in one column."""
    for card_id in without:
        opening = re.search(r'<article\b[^>]*data-card-id="%s"[^>]*>'
                            % re.escape(card_id), page)
        if not opening:
            raise ValueError("card %s is not on the page" % card_id)
        tag = opening.group()
        marked = (tag.replace('class="', 'class="no-picture ', 1)
                  if 'class="' in tag
                  else tag[:-1] + ' class="no-picture">')
        start = page.index('<div class="picture">', opening.end())
        end = page.index("</div>", start) + len("</div>")
        page = (page[:opening.start()] + marked
                + page[opening.end():start] + page[end:])
    return page.replace("</head>", NO_PICTURE_STYLE + "</head>", 1)


def build(out, source, seed):
    """Record the assignment, then write the versions and the page.

    A folder that already holds an assignment keeps it; a later build reads
    that file and never replaces it.
    """
    cards = source["cards"]
    design = source.get("design", {})
    out.mkdir(parents=True, exist_ok=True)
    assignment = recorded_assignment(out, [card["id"] for card in cards])
    if assignment is None:
        carries = {card["id"]: flaw_kinds(
            card, design.get(card["id"], {}).get("flaws")) for card in cards}
        assignment = make_assignment([card["id"] for card in cards], seed,
                                     carries)
        _write_json(out / "assignment.json", assignment)
    else:
        sys.stderr.write("build_cards: keeping the assignment recorded in %s "
                         "(seed %s)\n" % (out, assignment["seed"]))

    shapes = {card_id: entry["shape"] for card_id, entry in design.items()
              if entry.get("shape")}
    versions = make_versions(cards, assignment, shapes)
    _write_json(out / "versions.json", versions)
    shown = [versions[entry["id"]]["with_picture" if entry["picture"]
                                  else "without_picture"]
             for entry in assignment["cards"]]

    commit_record(out, source["record"], source["record_text"])
    listing = out / "cards.json"
    _write_json(listing, {"record": source["record"], "title": source["title"],
                          "cards": [source["overview"]] + shown})
    env = _outside_env()
    env["CLAUDE_PROJECT_DIR"] = str(out)
    env["PYTHONIOENCODING"] = "utf-8"
    built = _run([sys.executable, str(COMPASS), "deck", "build",
                  str(listing)], out, env)
    page = out / (Path(source["record"]).stem + ".html")
    without = [entry["id"] for entry in assignment["cards"]
               if not entry["picture"]]
    judged = judging_page(page.read_text(encoding="utf-8"), without)
    (out / JUDGING_PAGE).write_bytes(judged.encode("utf-8"))
    return built + "judging page: %s\n" % JUDGING_PAGE


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True)
    parser.add_argument("--source")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args(argv)
    try:
        source = (json.loads(Path(args.source).read_text(encoding="utf-8"))
                  if args.source else default_source())
        print(build(Path(args.out).resolve(), source, args.seed), end="")
    except (OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError,
            subprocess.SubprocessError) as exc:
        sys.stderr.write("build_cards: %s\n" % exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
