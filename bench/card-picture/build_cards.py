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
    overview["picture"] = _picture("c-overview", overview, "steps")
    cards, design = [], {}
    for number, (headline, items, shape) in enumerate(DEFAULT_CARDS, start=1):
        made = card("c%02d" % number, "constraint", headline, items)
        cards.append(made)
        design[made["id"]] = {"shape": shape, "flaws": FLAWS_OF_SHAPE[shape]}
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
    return _run([sys.executable, str(COMPASS), "deck", "build",
                 str(listing)], out, env)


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
