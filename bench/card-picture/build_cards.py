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
    drawn, size, cols = [], 15, 10
    for cell in range(cells):
        x, y = 14 + (cell % cols) * (size + 3), 14 + (cell // cols) * (size + 3)
        if cell < len(colours):
            stroke = RED if cell >= total else colours[cell]
            drawn.append(_r(x, y, size, size, fill=colours[cell],
                            stroke=stroke, rx=3, width=2 if cell >= total
                            else 1))
        else:
            drawn.append(_r(x, y, size, size, stroke=GREY, rx=3, dash="2 2"))
    rows = (cells + cols - 1) // cols
    bottom = 14 + rows * (size + 3)
    drawn.append(_p("M14 %.1fh%d" % (bottom + 4, cols * (size + 3) - 3),
                    "currentColor"))
    drawn.append(_t(14 + cols * (size + 3) / 2, bottom + 20,
                    "%d notes" % total, 13, weight="bold"))
    for index, (n, word, colour) in enumerate(parts):
        y = 22 + index * 34
        drawn.append(_r(230, y - 12, 18, 18, fill=colour, stroke=colour, rx=3))
        drawn.append(_t(258, y + 3, str(n), 18, "start", "bold"))
        drawn.append(_t(296, y + 2, word, 13, "start"))
    return max(bottom + 30, 30 + len(parts) * 34), drawn


def _draw_tour(card):
    limit = _number(card["headline"], 2)
    items = _items(card)
    names = next((i for i in items if _pick(i, ["names"])), None)
    says = next((i for i in items if _pick(i, ["changed"])), None)
    drawn = [_r(14, 14, 120, 90, fill=GREY, stroke=GREY, rx=6, opacity=0.08),
             _c(96, 50, 11, fill=AMBER, stroke=AMBER)]
    if names:
        drawn.append(_t(96, 80, _pick(names, ["note"]), 12))
    bx, by, bw = 190, 14, 270
    bh = 30 + limit * 26
    drawn.append(_r(bx, by, bw, bh, fill=BLUE, stroke=BLUE, rx=12,
                    opacity=0.12))
    drawn.append(_p("M%d %dl-22 12l22 4" % (bx, by + 26), BLUE, fill=BLUE))
    drawn.append(_t(bx + bw - 10, by + 18, "%d sentences" % limit, 11, "end"))
    labels = [_pick(says, ["changed"]), _pick(says, ["why"])] if says else []
    for slot in range(limit):
        y = by + 34 + slot * 26
        if slot < len(labels):
            drawn.append(_p("M%d %dh%d" % (bx + 16, y, 150), BLUE, width=5))
            drawn.append(_t(bx + 180, y + 4, labels[slot], 12, "start"))
        else:
            drawn.append(_p("M%d %dh%d" % (bx + 16, y, 150), GREY, dash="4 4"))
    if names:
        drawn.append(_arrow(bx - 6, by + 40, 112, 54, AMBER, width=2))
        drawn.append(_t(150, 36, _pick(names, ["names"]), 12))
    return max(by + bh + 12, 118), drawn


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
    import math
    slots = _number(card["headline"])
    items = _items(card)
    count = max(slots, len(items), 1)
    cx, cy, outer, inner = 150, 92, 72, 40
    drawn = []
    for index in range(count):
        start = -math.pi / 2 + index * 2 * math.pi / count + 0.04
        end = -math.pi / 2 + (index + 1) * 2 * math.pi / count - 0.04
        points = (cx + outer * math.cos(start), cy + outer * math.sin(start),
                  outer, outer, 1 if end - start > math.pi else 0,
                  cx + outer * math.cos(end), cy + outer * math.sin(end),
                  cx + inner * math.cos(end), cy + inner * math.sin(end),
                  inner, inner, 1 if end - start > math.pi else 0,
                  cx + inner * math.cos(start), cy + inner * math.sin(start))
        d = ("M%.1f %.1fA%.1f %.1f 0 %d 1 %.1f %.1fL%.1f %.1f"
             "A%.1f %.1f 0 %d 0 %.1f %.1fZ" % points)
        mid = (start + end) / 2
        if index < len(items):
            colour = PART_COLOURS[index % 5]
            stroke = RED if index >= slots else colour
            drawn.append(_p(d, stroke, fill=colour, width=2))
            word = items[index].rstrip(".")
            word = _pick(word, ["research"]) if len(word.split()) > 1 else word
            ix = cx + (outer + 22) * math.cos(mid)
            iy = cy + (outer + 22) * math.sin(mid)
            drawn.append(_choice_icon(word, ix, iy, colour))
            anchor = "start" if math.cos(mid) > 0.2 else (
                "end" if math.cos(mid) < -0.2 else "middle")
            lx = cx + (outer + 40) * math.cos(mid)
            ly = cy + (outer + 40) * math.sin(mid) + 4
            drawn.append(_t(lx, ly, word, 13, anchor))
        else:
            drawn.append(_p(d, GREY, dash="4 3"))
    drawn.append(_p("M%d %dh24l8 8v24h-32z" % (cx - 16, cy - 20), AMBER,
                    fill=AMBER))
    drawn.append(_t(cx, cy + 34, "note", 11))
    drawn.append(_t(400, 96, str(slots), 40, weight="bold"))
    drawn.append(_t(400, 118, _pick(card["headline"], ["choices"]) or "", 13))
    return 190, drawn


def _draw_fix_loop(card):
    import math
    cycles = _number(card["headline"], 3)
    items = _items(card)
    checker = next((_pick(i, ["tester", "validator"]) for i in items
                    if _pick(i, ["tester", "validator"])), None)
    fixer = next((_pick(i, ["fix builder"]) for i in items
                  if _pick(i, ["fix builder"])), None)
    human = next((_pick(i, ["human"]) for i in items if _pick(i, ["human"])),
                 None)
    drawn, r = [], 30
    for cycle in range(cycles):
        cx, cy = 52 + cycle * 96, 58
        drawn.append(_p("M%.1f %.1fA%d %d 0 1 1 %.1f %.1f"
                        % (cx - r, cy, r, r, cx - r * math.cos(0.5),
                           cy + r * math.sin(0.5)), GREY, width=2))
        drawn.append(_arrow(cx - r * math.cos(0.9), cy + r * math.sin(0.9),
                            cx - r, cy + 2, GREY, width=2))
        if checker:
            drawn.append(_c(cx, cy - r, 9, fill=RED, stroke=RED))
            drawn.append(_cross(cx, cy - r, "#ffffff", 3))
        if fixer:
            drawn.append(_c(cx, cy + r, 9, fill=BLUE, stroke=BLUE))
            drawn.append(_p("M%.1f %.1fl6 -6" % (cx - 3, cy + r + 3),
                            "#ffffff", width=2.5))
        if cycle + 1 < cycles:
            drawn.append(_arrow(cx + r + 4, cy, cx + 96 - r - 6, cy, GREY))
    last = 52 + (cycles - 1) * 96
    drawn.append(_t(last, 64, str(cycles), 18, weight="bold"))
    if checker:
        drawn.append(_t(52, 14, checker, 12))
    if fixer:
        drawn.append(_t(52, 116, fixer, 12))
    if human:
        drawn.append(_arrow(last + r + 4, 58, last + r + 60, 58, RED, width=2))
        drawn.append(_person(last + r + 84, 58, AMBER))
        drawn.append(_t(last + r + 84, 92, human, 12))
    return 126, drawn


def _draw_messages(card):
    lanes = _number(card["headline"])
    items = _items(card)
    words = ["Saved notes", "draft", "send", "tour step", "accepted move"]
    count = max(lanes, len(items), 1)
    top, gap = 16, 30
    bottom = top + count * gap
    drawn = [_file(14, top + (count * gap) / 2 - 34, BLUE, w=52, h=64),
             _t(40, top + (count * gap) / 2 + 48, "page", 12),
             _r(400, top - 4, 66, count * gap + 4, fill=GREY, stroke=GREY,
                rx=6, opacity=0.1),
             _p("M400 %.1fh66" % (top + 8), GREY),
             _t(433, bottom + 18, "host", 12)]
    for index in range(count):
        y = top + index * gap + gap / 2
        if index < len(items):
            colour = PART_COLOURS[index % 5] if index < lanes else RED
            word = _pick(items[index], words) or ""
            drawn.append(_p("M72 %.1fH100" % y, colour))
            drawn.append(_envelope(100, y - 9, colour, fill=BG))
            drawn.append(_t(134, y + 4, word, 12, "start"))
            drawn.append(_arrow(142 + 7 * len(word), y, 396, y, colour))
        else:
            drawn.append(_p("M72 %.1fH396" % y, GREY, dash="3 4"))
            drawn.append(_envelope(100, y - 9, GREY, dash="3 3", fill=BG))
    return bottom + 26, drawn


def _feature_icon(word, x, y, colour):
    lower = word.lower()
    if "page" in lower and "own" not in lower:
        return _file(x - 9, y - 12, colour, w=18, h=22)
    if "files" in lower:
        return (_file(x - 6, y - 14, colour, w=16, h=20)
                + _file(x - 11, y - 9, colour, w=16, h=20))
    return (_r(x - 8, y - 4, 16, 12, fill=colour, stroke=colour, rx=2)
            + _p("M%.1f %.1fv-5a5 5 0 0 1 10 0v5" % (x - 5, y - 4), colour,
                 width=2))


def _draw_differences(card):
    rows = _number(card["headline"])
    items = _items(card)
    count = max(rows, len(items), 1)
    old = _pick(card["headline"], ["prototype"]) or ""
    new = _pick(card["headline"], ["note service"]) or ""
    drawn = [_server(98, 8), _t(115, 56, old, 12),
             _server(318, 8, GREEN, fill=GREEN), _t(335, 56, new, 12)]
    for index in range(count):
        y = 80 + index * 34
        if index < len(items):
            word = _pick(items[index], ["page itself", "review files",
                                        "own pages"]) or ""
            colour = BLUE if index < rows else RED
            drawn.append(_r(150, y - 14, 140, 28, fill=colour, stroke=colour,
                            rx=14, opacity=0.12))
            drawn.append(_feature_icon(word, 168, y, colour))
            drawn.append(_t(186, y + 4, word, 12, "start"))
            drawn.append(_c(115, y, 8, stroke=GREY, dash="2 2"))
            drawn.append(_c(335, y, 10, fill=GREEN, stroke=GREEN))
            drawn.append(_tick(335, y, "#ffffff"))
        else:
            drawn.append(_r(150, y - 14, 140, 28, stroke=GREY, rx=14,
                            dash="4 3"))
    return 80 + count * 34, drawn


def _draw_recurrences(card):
    keep = _number(card["headline"], 3)
    items = _items(card)
    dated = next((i for i in items if _pick(i, ["date"])), None)
    flagged = next((i for i in items if _pick(i, ["escalated"])), None)
    cleared = next((i for i in items if _pick(i, ["clears"])), None)
    drawn = [_file(16, 20, BLUE, fill="none", w=70, h=92),
             _t(51, 128, "lesson", 12)]
    drawn.append(_p("M110 66H%d" % (140 + (keep + 1) * 56), GREY, width=2))
    for slot in range(keep):
        x = 140 + slot * 56
        drawn.append(_c(x, 66, 8, fill=BLUE, stroke=BLUE))
        if dated:
            drawn.append(_r(26, 40 + slot * 20, 44, 12, fill=BLUE, stroke=BLUE,
                            rx=2, opacity=0.5))
            drawn.append(_p("M%d 58Q%d 30 72 %d" % (x, x - 30, 46 + slot * 20),
                            BLUE, dash="3 3", width=1))
    if dated:
        drawn.append(_t(140 + (keep - 1) * 28, 96, _pick(dated, ["date"]), 12))
    x = 140 + keep * 56
    drawn.append(_c(x, 66, 8, fill=RED if flagged else GREY,
                    stroke=RED if flagged else GREY))
    if flagged:
        drawn.append(_flag(x + 8, 56))
        drawn.append(_t(x + 16, 96, _pick(flagged, ["escalated"]), 12))
    if cleared:
        drawn.append(_person(x + 80, 56, AMBER))
        drawn.append(_arrow(x + 64, 40, x + 32, 30, AMBER, width=2))
        drawn.append(_t(x + 80, 96, _pick(cleared, ["human"]), 12))
    return 140, drawn


def _draw_editors(card):
    slots = _number(card["headline"], 3)
    items = _items(card)
    colours = (PURPLE, BLUE, GREY, AMBER, GREEN)
    count = max(slots, len(items), 1)
    opener = _pick(card["headline"], ["Open"]) or ""
    drawn = [_r(10, 14, 64, 30, fill=GREEN, stroke=GREEN, rx=15),
             _t(42, 34, opener, 13, weight="bold")]
    links = ["otherwise", "last"]
    px, py = 74, 29
    for index in range(count):
        x, y = 110 + index * 120, 20 + index * 34
        if index < len(items):
            word = _pick(items[index], ["Obsidian", "Visual Studio",
                                        "system"]) or ""
            colour = colours[index % 5] if index < slots else RED
            drawn.append(_r(x, y, 44, 44, fill=colour, stroke=colour, rx=10,
                            opacity=0.85))
            drawn.append(_r(x + 10, y + 12, 24, 20, fill="#ffffff",
                            stroke="#ffffff", rx=2, opacity=0.8))
            drawn.append(_t(x + 22, y + 60, word, 12))
            link = _pick(items[index], links)
            if link and index:
                drawn.append(_t((px + x) / 2 + 8, (py + y) / 2 - 2, link, 11,
                                "start"))
            vault = _pick(items[index], ["vault"])
            if vault:
                drawn.append(_t(x + 22, y + 74, "(" + vault + ")", 11))
        else:
            drawn.append(_r(x, y, 44, 44, stroke=GREY, rx=10, dash="4 3"))
        drawn.append(_arrow(px, py, x - 4, y + 22, GREY, width=1.5))
        px, py = x + 22, y + 44
    return 20 + (count - 1) * 34 + 90, drawn


def _draw_lesson_search(card):
    numbers = [int(n) for n in NUMBER.findall(card["headline"])] or [3]
    low, high = numbers[0], numbers[-1]
    items = _items(card)
    run = next((i for i in items if _pick(i, ["command"])), None)
    read = next((i for i in items if _pick(i, ["Read"])), None)
    apply = next((i for i in items if _pick(i, ["Apply"])), None)
    drawn = [_file(14, 40, BLUE, w=40, h=52),
             _t(34, 30, _pick(card["headline"], ["lesson search"]) or "", 11)]
    start = 58
    if run:
        drawn.append(_r(84, 48, 64, 36, fill="#1b1f24", stroke=GREEN, rx=4))
        drawn.append(_p("M92 60l6 5l-6 5M102 72h10", GREEN, width=2))
        drawn.append(_t(116, 102, _pick(run, ["lessons"]), 11))
        drawn.append(_arrow(58, 66, 80, 66, GREY))
        start = 152
    for index in range(8):
        x, y = 220 + (index % 4) * 40, 30 + (index // 4) * 44
        if read and index < low:
            colour, fill, dash = BLUE, BLUE, None
        elif read and index < high:
            colour, fill, dash = BLUE, "none", "3 2"
        else:
            colour, fill, dash = GREY, "none", None
        drawn.append(_file(x, y, colour, fill=fill, dash=dash))
        if read and index < high:
            drawn.append(_p("M%d 66L%d %d" % (start, x, y + 14), BLUE,
                            dash="2 3", width=1))
    if read:
        drawn.append(_t(296, 18, "%d to %d" % (low, high), 12,
                        weight="bold"))
    if apply:
        drawn.append(_p("M300 112Q180 150 46 98", GREEN, width=2))
        drawn.append(_arrow(56, 106, 40, 96, GREEN, width=2))
        drawn.append(_t(190, 148, _pick(apply, ["Apply"]), 12))
    return 156, drawn


def _draw_settings(card):
    columns = _number(card["headline"])
    items = _items(card)
    count = max(columns, len(items), 1)
    width = (DRAW_W - 20) / count
    drawn = []
    for index in range(count):
        x = 10 + index * width + width / 2
        if index < len(items):
            item = items[index]
            colour = BLUE if index < columns else RED
            drawn.append(_r(x - 30, 14, 24, 20, fill=colour, stroke=colour,
                            rx=2, opacity=0.5))
            for line in range(3):
                drawn.append(_p("M%.1f %dh22" % (x + 2, 18 + line * 7), GREY))
            if re.search(r"\bno\b", item, re.IGNORECASE):
                drawn.append(_p("M%.1f 80h40" % (x - 20), GREY, width=4))
                outcome = ("no difference" if _pick(item, ["difference"])
                           else _pick(item, ["no"]))
            else:
                dash = "5 4" if _pick(item, ["depending"]) else None
                drawn.append(_arrow(x, 100, x, 54, GREEN, dash=dash, width=4))
                outcome = _pick(item, ["depending", "raised", "better"])
            word = _pick(item, ["Icon arrays", "credibility", "risk",
                                "screening"]) or ""
            drawn.append(_t(x, 126, word, 12))
            if outcome:
                drawn.append(_t(x, 142, outcome, 11))
        else:
            drawn.append(_r(x - 30, 14, 60, 92, stroke=GREY, rx=6,
                            dash="4 3"))
    return 152, drawn


def _draw_states(card):
    slots = _number(card["headline"])
    items = _items(card)
    count = max(slots, len(items), 1)
    width = (DRAW_W - 20) / count
    drawn = []
    for index in range(count):
        x = 10 + index * width + width / 2
        if index >= len(items):
            drawn.append(_c(x, 34, 18, stroke=GREY, dash="4 3"))
            continue
        item = items[index]
        off = index >= slots
        warning = _pick(item, ["warning"])
        if warning:
            drawn.append(_p("M%.1f 14l20 36h-40z" % x, AMBER, fill=AMBER))
            drawn.append(_p("M%.1f 28v10M%.1f 43v1" % (x, x), "#1b1f24",
                            width=2.5))
        elif _pick(item, ["nothing runs"]):
            drawn.append(_c(x, 34, 18, stroke=GREEN, width=3))
            drawn.append(_tick(x, 34, GREEN))
        else:
            drawn.append(_c(x, 34, 18, fill=GREEN, stroke=GREEN))
            drawn.append(_tick(x, 34, "#ffffff"))
        if off:
            drawn.append(_c(x, 34, 24, stroke=RED, width=2))
        label = warning or _pick(item, ["OK"]) or ""
        drawn.append(_t(x, 70, label, 13, weight="bold"))
        if _pick(item, ["nothing runs"]):
            drawn.append(_server(x - 17, 82, GREY))
            drawn.append(_t(x, 128, "nothing runs", 11))
        elif _pick(item, ["not answer"]):
            drawn.append(_server(x - 17, 82, RED))
            drawn.append(_cross(x + 22, 96, RED))
            drawn.append(_t(x, 128, "not answer", 11))
        else:
            drawn.append(_server(x - 17, 82, GREEN, fill=GREEN))
            drawn.append(_p("M%.1f 96q4 -6 8 0q4 6 8 0" % (x + 20), GREEN,
                            width=2))
            drawn.append(_t(x, 128, "runs", 11))
    return 140, drawn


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
