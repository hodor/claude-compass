"""Builds the review pages that show Pixel Buddy's look and words for every
state and event of the review state list.

The records and the pages:

  PLAN-045-character-looks.md             the main record: how a look is made,
                                          the pairs that may share a look
  PLAN-045-character-looks-<group>.md     one record for each group of parts,
                                          listing each state and event with
                                          its words and what its look shows

Each record has a page beside it, made by `compass deck build`: the main page
holds the overview and one question for each proposed pair; each group page
holds an overview and one question for every five looks or fewer, with the
looks moving. A state loops. An event plays once and then gives way to the
state it leads to, and the page repeats that cycle.

The looks are read from the preview character.js that
`export_character.py --out` writes, so the page draws what the shipped file
will draw.

Commands (run from the repository root):

  python bench/compass-character/states_page.py record [--project <dir>]
        write the records into <dir>/.compass/plans/human-surface
  python bench/compass-character/states_page.py build [--project <dir>]
        write the records, commit them in the vault repository and build and
        check every page

<dir> is the repository root unless given. A page is built from a record that
is committed, so `build` commits the records it writes, with specific paths,
in the repository that holds `<dir>/.compass`.
"""

import html
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import draw
import export_character

STEM = "PLAN-045-character-looks"
FOLDER = Path(".compass") / "plans" / "human-surface"
TODAY = "2026-12-21"
PREVIEW_NAME = "character-preview.js"
LOOKS_PER_CARD = 5
WORDS_PER_CARD = 54
FIGURE = 88
CELL_W, CELL_H = 108, 138
EVENT_COLOUR, STATE_COLOUR = "#ffd166", "#82c4ff"

GROUPS = (
    ("lifecycle", "The review", ("lifecycle",)),
    ("send", "Sending", ("send",)),
    ("agent-tab", "Agent and tabs", ("agent", "tab")),
    ("connection-page", "Connection and page", ("connection", "page")),
    ("verdict-next", "Answers and next", ("verdict", "next")),
)

EYES_PLAIN = {
    "dot": "round eyes", "focus": "narrowed eyes",
    "happy": "happy closed eyes", "shut": "shut eyes", "wide": "wide eyes",
    "lookl": "eyes looking left", "lookr": "eyes looking right",
    "looku": "eyes looking up", "lookd": "eyes looking down",
    "cross": "crossed-out eyes", "dizzy": "dizzy eyes",
    "wink": "one eye winking", "tear": "teary eyes", "lid": "heavy lids",
    "star": "star eyes", "angry": "angry brows", "worried": "worried brows",
    "squint": "squeezed eyes",
}
MOUTHS_PLAIN = {
    "flat": "a flat mouth", "slant": "a slanted mouth", "smile": "a smile",
    "grin": "a grin with a red tongue", "o": "a small round mouth",
    "bigo": "a wide open mouth", "frown": "a frown", "wavy": "a wavy mouth",
    "dot": "a tiny mouth", "tongue": "a tongue sticking out",
    "teeth": "a toothy grin", "smirk": "a smirk", "yawn": "a big yawn",
}
ARMS_PLAIN = {
    "down": "arms down", "wl": "the left hand waving",
    "wr": "the right hand waving", "ll": "the left hand half raised",
    "lr": "the right hand half raised", "cheer": "both hands up",
    "out": "arms held out", "front": "hands on the belly",
    "cheeks": "hands on the cheeks", "shrug": "a shrug",
}
MARKS_PLAIN = {
    "excl": "an exclamation mark", "ques": "a question mark",
    "zzz": "sleep marks", "cross": "a red cross", "check": "a green tick",
    "dots": "three dots", "bolt": "a lightning bolt", "drop": "a sweat drop",
    "mail": "an envelope", "disk": "a save disk", "clock": "a clock",
    "reload": "a reload arrow", "link": "a chain link",
    "signal": "signal waves", "page": "a page", "tabs": "two windows",
    "play": "a play mark", "pause": "a pause mark", "stop": "a stop sign",
    "spark": "a sparkle", "gear": "a gear", "hourglass": "an hourglass",
    "up": "an up arrow", "plus": "a plus", "swap": "swapping arrows",
    "lock": "a lock", "bell": "a bell", "eye": "an eye", "heart": "a heart",
    "wave": "waves", "none": "no mark",
}
SLOTS_PLAIN = {"tl": "top left", "tc": "top middle", "tr": "top right"}
TONES_PLAIN = {
    "blue": "", "grey": "a grey body", "ghost": "a faded see-through body",
    "green": "a green body", "violet": "a violet body",
    "teal": "a teal body",
}
STATE_MOVES_PLAIN = {
    "still": "It holds still.", "bob": "It bobs up and down.",
    "blink": "It blinks.", "sway": "It sways side to side.",
    "spin": "The arrow spins.", "slow": "The arrow turns slowly.",
    "ccw": "The arrow turns backwards.", "wobble": "The arrow wobbles.",
    "swing": "The arrow swings.", "jitter": "The arrow shakes.",
    "pulse": "The mark blinks.",
}
EVENT_MOVES_PLAIN = {
    "hop": "It hops.", "shake": "It shakes.", "blink": "It blinks.",
    "nod": "It nods.", "spin": "The arrow spins once.",
    "swing": "The arrow swings.", "lean": "It leans in.",
    "jitter": "The arrow shakes.", "pulse": "The rim flashes.",
}
DIRECTIONS = {0: "north", 45: "north east", 90: "east", 135: "south east",
              180: "south", 225: "south west", 270: "west",
              315: "north west", 30: "north north east"}


def describe(look):
    """A look in plain words: what the buddy's face, hands, disc rim and mark
    show, and how it moves."""
    recipe, move = look.recipe.split(" | ")
    words = recipe.split()
    eyes, mouth, arms, rim, mark = words[:5]
    slot = "tr"
    if "@" in mark:
        mark, slot = mark.split("@")
    options = dict(w.split("=") for w in words[5:])
    parts = [EYES_PLAIN[eyes], MOUTHS_PLAIN[mouth], ARMS_PLAIN[arms],
             "a %s disc rim" % rim]
    if TONES_PLAIN[options.get("tone", "blue")]:
        parts.append(TONES_PLAIN[options["tone"]])
    if mark != "none":
        parts.append("%s at the %s" % (MARKS_PLAIN[mark], SLOTS_PLAIN[slot]))
    heading = int(options.get("h", 0))
    moves = (STATE_MOVES_PLAIN if look.kind == "state" else
             EVENT_MOVES_PLAIN)
    text = "%s. %s" % (", ".join(parts[:-1]) + " and " + parts[-1]
                       if len(parts) > 1 else parts[0], moves[move])
    if heading and look.kind == "state":
        text += " The arrow points %s." % DIRECTIONS[heading]
    return text[0].upper() + text[1:]


def items_of(machine, parts):
    """The states then the events of each part, as (kind, part, item)."""
    out = []
    for part in parts:
        for kind, key in (("state", "states"), ("event", "events")):
            out += [(kind, part, item) for item in machine[key]
                    if item["part"] == part]
    return out


def look_of(item):
    return draw.STATE_LOOKS[item["look"]]


def group_record(group, machine, commit="", branch=""):
    """A group's record text and, for each look id, the record lines that
    hold it as a range string."""
    slug, title, parts = group
    lines = [
        "---",
        'title: "Character looks: %s"' % title,
        "type: plan",
        "status: review",
        "area: frontend",
        "tags: [character, review-state, looks]",
        "created: %s" % TODAY,
        "updated: %s" % TODAY,
        'summary: "The look and the words of Pixel Buddy for every state and '
        'event of %s"' % title.lower(),
        'git_branch: "%s"' % branch,
        'git_commit: "%s"' % commit,
        'author: "builder agent"',
        'depends_on: ["[[%s]]"]' % STEM,
        "---",
        "",
        "# Character looks: %s" % title,
        "",
        "Each state loops. Each event plays once and then gives way to the "
        "state it leads to. The words are what the page or the character "
        "says. Part of [[%s]]." % STEM,
        "",
    ]
    cites = {"overview": str(len(lines) - 1)}
    for part in parts:
        lines += ["## %s" % machine["parts"][part]["label"], ""]
        for kind in ("state", "event"):
            chosen = [i for k, p, i in items_of(machine, (part,))
                      if k == kind]
            if not chosen:
                continue
            lines += ["### %ss" % kind.capitalize(), ""]
            for item in chosen:
                look = look_of(item)
                first = len(lines) + 1
                lines += ["#### %s" % look.name,
                          "- Words: %s" % item["message"],
                          "- Looks like: %s" % describe(look)]
                if kind == "event":
                    target = export_character.settle_of(item)
                    lines.append("- Then: %s" % draw.STATE_LOOKS[
                        target].name)
                cites[item["look"]] = "%d-%d" % (first, len(lines))
                lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n", cites


def main_record(machine, commit="", branch=""):
    """The main record's text and the line ranges its cards cite."""
    total = len(machine["states"]) + len(machine["events"])
    lines = [
        "---",
        'title: "Character looks for every review state and event"',
        "type: plan",
        "status: review",
        "area: frontend",
        "tags: [character, review-state, looks]",
        "created: %s" % TODAY,
        "updated: %s" % TODAY,
        'summary: "Pixel Buddy has its own look and its own words for each of '
        '%d states and events of the review; you approve them and decide '
        'five pairs that may share a look"' % total,
        'git_branch: "%s"' % branch,
        'git_commit: "%s"' % commit,
        'author: "builder agent"',
        'depends_on: ["[[PLAN-045-the-review-round-trip-always-shows-its-'
        'state]]"]',
        "---",
        "",
        "# Character looks for every review state and event",
        "",
    ]
    cites = {}
    lines.append("You decide whether the look and the words of each state and "
                 "event tell it apart from all the others.")
    cites["overview"] = str(len(lines))
    lines += [
        "",
        "## How a look is made",
        "",
        "Pixel Buddy is the round blue buddy with the Map App disc on its "
        "belly. Each of the %d states and events has its own look: eyes, "
        "mouth, hands, the colour of the disc rim, a mark in a top corner "
        "and a body tone, with a heading and a motion of the arrow." % total,
    ]
    cites["made"] = "%d-%d" % (len(lines) - 1, len(lines))
    lines += [
        "A state's look loops. An event's look plays once, holds its last "
        "step and gives way to the look of the state it leads to.",
    ]
    cites["motion"] = str(len(lines))
    lines += [
        "No two looks are equal, and any two differ in at least two of the "
        "face, hands, rim, mark and body tone.",
    ]
    cites["apart"] = str(len(lines))
    lines += [
        "",
        "## The records",
        "",
    ]
    for slug, title, _ in GROUPS:
        lines.append("- [[%s-%s]]: %s" % (STEM, slug, title))
    lines += ["", "## Pairs that may share a look", ""]
    lines.append("These pairs may mean the same to you. Each look is its own "
                 "until you decide. If you choose Share, both use the look of "
                 "the first of the pair.")
    cites["pairs"] = str(len(lines))
    names = {item["look"]: item for item in
             machine["states"] + machine["events"]}
    for number, (first, second) in enumerate(machine["proposed_pairs"], 1):
        lines += ["", "### Pair %d" % number]
        start = len(lines) + 1
        for key in (first, second):
            lines.append("- %s: %s" % (look_of(names[key]).name,
                                       names[key]["message"]))
        cites["pair-%d" % number] = "%d-%d" % (start, len(lines))
    lines += ["", "## Adding a state or an event", ""]
    lines.append("A new state or event is one look in the drawing program and "
                 "one message in the state list.")
    cites["adding"] = str(len(lines))
    return "\n".join(lines) + "\n", cites


# ----- pictures

def load_art(project):
    """The ART data of the preview character.js, written by the exporter."""
    scratch = Path(project) / ".compass" / "tmp"
    scratch.mkdir(parents=True, exist_ok=True)
    preview = scratch / PREVIEW_NAME
    if export_character.main(["--out", str(preview)]) != 0:
        raise RuntimeError("the exporter wrote no preview")
    text = preview.read_text(encoding="utf-8")
    found = re.search(r"const ART = (\{.*?\});\n\s*// ART end", text,
                      re.DOTALL)
    return json.loads(found.group(1))


def _paths(art, rows, at=(0, 0)):
    by_letter = {}
    for y, row in enumerate(rows):
        x = 0
        while x < len(row):
            letter = row[x]
            if letter == ".":
                x += 1
                continue
            end = x
            while end + 1 < len(row) and row[end + 1] == letter:
                end += 1
            by_letter.setdefault(letter, []).append(
                "M%d %dh%dv1h-%dz" % (at[0] + x, at[1] + y, end - x + 1,
                                      end - x + 1))
            x = end + 1
    return "".join('<path fill="%s" d="%s"/>' % (art["palette"][k],
                                                 "".join(v))
                   for k, v in by_letter.items())


def _timed(group, steps, shown, uid):
    values = [1 if shown(s) else 0 for s in steps]
    if all(values):
        return group
    total = sum(s[2] for s in steps)
    at, times = 0, []
    for step in steps:
        times.append("%.5f" % (at / total))
        at += step[2]
    return group[:-4].replace(">", ' opacity="%d">' % values[0], 1) + \
        '<animate attributeName="opacity" calcMode="discrete" ' \
        'values="%s" keyTimes="%s" dur="%dms" repeatCount="indefinite"/>' \
        % (";".join(str(v) for v in values), ";".join(times), total) + \
        "</g>"


def look_steps(art, look_id):
    """The steps one cycle of a look plays: a state's steps; an event's
    steps followed by the steps of the state it settles into."""
    data = art["looks"][look_id]
    steps = list(data["steps"])
    if data["kind"] == "event":
        steps += art["looks"][data["settle"]]["steps"]
    return steps


def figure(art, look_id, x, y, size):
    """One look as a nested svg: the moving figure, and under reduced motion
    a still copy of the look's still step."""
    data = art["looks"][look_id]
    steps = look_steps(art, look_id)
    body = []
    layers = []
    for key in ("under", "over"):
        found = []
        for pose in dict.fromkeys(s[0] for s in steps):
            rows = [art["rows"][i] for i in art["poses"][pose][key]]
            found.append(_timed(
                "<g>%s</g>" % _paths(art, rows), steps,
                lambda s, pose=pose: s[0] == pose, look_id))
        layers.append("".join(found))
    arrows, seen = [], set()
    for pose, heading, _ in steps:
        disc = art["poses"][pose]["disc"]
        key = (heading, tuple(disc))
        if key in seen:
            continue
        seen.add(key)
        arrows.append(_timed(
            "<g>%s</g>" % _paths(art, art["arrow"][str(heading)], disc),
            steps, lambda s, key=key: (s[1], tuple(
                art["poses"][s[0]]["disc"])) == key, look_id))
    body.append('<g class="cn-live">%s%s%s</g>' % (
        layers[0], "".join(arrows), layers[1]))
    pose, heading, _ = data["steps"][data["still"]]
    still = ("%s%s%s" % (
        _paths(art, [art["rows"][i] for i in art["poses"][pose]["under"]]),
        _paths(art, art["arrow"][str(heading)], art["poses"][pose]["disc"]),
        _paths(art, [art["rows"][i] for i in art["poses"][pose]["over"]])))
    body.append('<g class="cn-still" display="none">%s</g>' % still)
    return ('<svg x="%d" y="%d" width="%d" height="%d" viewBox="0 0 32 32" '
            'shape-rendering="crispEdges">%s</svg>' % (
                x, y, size, size, "".join(body)))


PART_SHORT = {"lifecycle": "The review", "send": "Send round",
              "agent": "The agent", "connection": "Connection",
              "page": "The page", "tab": "Browser tabs",
              "verdict": "One answer", "next": "Next version"}
STYLE = ("<style>.cn-still{display:none}@media (prefers-reduced-motion:"
         "reduce){.cn-live{display:none}.cn-still{display:inline}}</style>")


def looks_picture(art, look_ids, pid, label):
    """A row of framed looks numbered from 1, as the card's text numbers
    them; an event has an amber frame and a state a blue one."""
    width = CELL_W * len(look_ids)
    parts = []
    for index, look_id in enumerate(look_ids):
        data = art["looks"][look_id]
        left = index * CELL_W
        colour = EVENT_COLOUR if data["kind"] == "event" else STATE_COLOUR
        parts.append('<rect x="%d" y="4" width="%d" height="%d" rx="8" '
                     'fill="#1b212a" stroke="%s"/>' % (
                         left + 4, CELL_W - 8, CELL_H - 8, colour))
        parts.append(figure(art, look_id, left + (CELL_W - FIGURE) // 2, 14,
                            FIGURE))
        parts.append('<text x="%d" y="%d" text-anchor="middle" '
                     'font-size="12" fill="#f1f4f8">%s</text>' % (
                         left + CELL_W // 2, FIGURE + 34,
                         index + 1))
    return ('<svg id="%s" xmlns="http://www.w3.org/2000/svg" '
            'viewBox="0 0 %d %d" role="img" aria-label="%s">%s%s</svg>' % (
                pid, width, CELL_H, html.escape(label), STYLE,
                "".join(parts)))


def bars_picture(pid, label, rows):
    """Horizontal bars, one for each (label, number)."""
    top = max(n for _, n in rows)
    parts = []
    for index, (name, number) in enumerate(rows):
        y = 10 + index * 34
        parts.append('<text x="6" y="%d" font-size="13" fill="#f1f4f8">%s'
                     '</text>' % (y + 17, html.escape(name)))
        parts.append('<rect x="170" y="%d" width="%d" height="22" rx="3" '
                     'fill="%s"/>' % (y, round(300 * number / top),
                                      STATE_COLOUR))
        parts.append('<text x="%d" y="%d" font-size="13" fill="#f1f4f8">%d'
                     '</text>' % (176 + round(300 * number / top), y + 17,
                                  number))
    parts.append('<line x1="168" y1="4" x2="168" y2="%d" stroke="#94a3b8" '
                 'stroke-width="2"/>' % (14 + 34 * len(rows)))
    return ('<svg id="%s" xmlns="http://www.w3.org/2000/svg" '
            'viewBox="0 0 520 %d" role="img" aria-label="%s">%s</svg>' % (
                pid, 20 + 34 * len(rows), html.escape(label),
                "".join(parts)))


# ----- cards

def _chunks(entries):
    """Split (look id, text) entries into runs of at most LOOKS_PER_CARD
    looks and WORDS_PER_CARD words."""
    out, run, words = [], [], 0
    for entry in entries:
        count = len(entry[1].split())
        if run and (len(run) == LOOKS_PER_CARD
                    or words + count > WORDS_PER_CARD):
            out.append(run)
            run, words = [], 0
        run.append(entry)
        words += count
    if run:
        out.append(run)
    return out


def group_cards(art, machine, group, cites, uid):
    slug, title, parts = group
    items = items_of(machine, parts)
    rows = []
    for part in parts:
        for kind in ("state", "event"):
            rows.append(("%s %ss" % (PART_SHORT[part], kind), sum(
                1 for k, q, _ in items if q == part and k == kind)))
    cards = [{
        "id": "c-%s-overview" % slug, "part": "overview",
        "headline": "You decide whether each look and its words fit its "
                    "state or event.",
        "picture": bars_picture(
            "pic-%s-count" % slug, "Looks in each part of %s" % title,
            rows),
        "text": ["Each look plays on its own. A state loops. An event plays "
                 "once, then gives way to the state it leads to.",
                 "Press Approve on a card, or Change and write what to "
                 "change."],
        "sources": [], "lines": cites["overview"],
    }]
    for part in parts:
        label = machine["parts"][part]["label"]
        for kind in ("state", "event"):
            chosen = [(i["look"], "%s: %s" % (look_of(i).name, i["message"]),
                       i) for k, p, i in items_of(machine, (part,))
                      if k == kind]
            for number, run in enumerate(_chunks(
                    [(a, b) for a, b, _ in chosen]), 1):
                ids = [a for a, _ in run]
                cards.append({
                    "id": "q-%s-%s-%s-%d" % (slug, part, kind, number),
                    "part": "question",
                    "headline": "Do these %s looks of %s fit their %ss?" % (
                        len(ids), label.lower(), kind),
                    "picture": looks_picture(
                        art, ids, "pic-%s-%s-%s-%d" % (slug, part, kind,
                                                       number),
                        "%s %ss moving" % (label, kind)),
                    "text": ["%d. %s" % (n, b) for n, (_, b) in
                             enumerate(run, 1)],
                    "choices": ["Approve", "Change"],
                    "recommended": "Approve",
                    "sources": [],
                    "lines": ",".join(cites[i] for i in ids),
                })
    return cards


def main_cards(art, machine, cites):
    names = {i["look"]: i for i in machine["states"] + machine["events"]}
    rows = []
    for slug, title, parts in GROUPS:
        rows.append((title, sum(len(items_of(machine, (p,)))
                                for p in parts)))
    cards = [{
        "id": "c-overview", "part": "overview",
        "headline": "You decide whether every look and its words tell the "
                    "state or event apart from the rest.",
        "picture": bars_picture("pic-main-count",
                                "Looks in each group of pages", rows),
        "text": ["Pixel Buddy has its own look and words for each state and "
                 "event of the review.",
                 "Five pages hold them, one group each. This page holds five "
                 "pairs that may share a look."],
        "sources": [], "lines": cites["overview"],
    }]
    for number, (first, second) in enumerate(machine["proposed_pairs"], 1):
        pair = [names[first], names[second]]
        cards.append({
            "id": "q-pair-%d" % number, "part": "question",
            "headline": "Should %s and %s share one look?" % (
                look_of(pair[0]).name, look_of(pair[1]).name),
            "picture": looks_picture(
                art, [first, second], "pic-pair-%d" % number,
                "Two looks that may be shared"),
            "text": ["%d. %s: %s" % (n, look_of(i).name, i["message"])
                     for n, i in enumerate(pair, 1)],
            "choices": ["Share", "Separate"], "recommended": "Share",
            "sources": [], "lines": cites["pair-%d" % number],
        })
    return cards


# ----- build

def _git(folder, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    done = subprocess.run(["git", *args], cwd=str(folder), env=env,
                          capture_output=True, timeout=120)
    return (done.returncode,
            done.stdout.decode("utf-8", errors="replace").strip()
            + done.stderr.decode("utf-8", errors="replace").strip())


def write_records(project, machine=None):
    """Write the main record and every group record under the project's vault
    folder. Returns ({record name: path}, {record name: line ranges})."""
    machine = machine or export_character.load_machine()
    folder = Path(project) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    vault = Path(project) / ".compass"
    commit = _git(vault, "rev-parse", "--short", "HEAD")[1][:12] \
        if (vault / ".git").exists() else ""
    branch = _git(Path(project), "branch", "--show-current")[1]
    written, cites = {}, {}
    text, found = main_record(machine, commit, branch)
    written[STEM] = folder / (STEM + ".md")
    cites[STEM] = found
    written[STEM].write_bytes(text.encode("utf-8"))
    for group in GROUPS:
        text, found = group_record(group, machine, commit, branch)
        name = "%s-%s" % (STEM, group[0])
        written[name] = folder / (name + ".md")
        cites[name] = found
        written[name].write_bytes(text.encode("utf-8"))
    return written, cites


def _compass(project, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["CLAUDE_PROJECT_DIR"] = str(project)
    env["PYTHONIOENCODING"] = "utf-8"
    env["COMPASS_NO_LAUNCH"] = "1"
    return subprocess.run([sys.executable, str(draw.COMPASS), *args],
                          cwd=str(project), env=env, capture_output=True,
                          timeout=600)


def cards_for(art, machine, cites):
    """The card list of each record name."""
    out = {STEM: main_cards(art, machine, cites[STEM])}
    for group in GROUPS:
        name = "%s-%s" % (STEM, group[0])
        out[name] = group_cards(art, machine, group, cites[name], name)
    return out


def build(project, commit=True):
    """Write and commit the records, then build and check every page.
    Returns a list of (page path, problems text, exit code)."""
    project = Path(project)
    machine = export_character.load_machine()
    art = load_art(project)
    written, cites = write_records(project, machine)
    vault = project / ".compass"
    if commit:
        paths = [str(p.relative_to(vault)) for p in written.values()]
        _git(vault, "add", "--", *paths)
        code, out = _git(vault, "commit", "-m",
                         "Record the character looks of every review state "
                         "and event", "--", *paths)
        if code not in (0, 1):
            raise RuntimeError("commit failed: " + out)
    scratch = vault / "tmp"
    titles = {STEM: "Character looks for every review state and event"}
    titles.update({"%s-%s" % (STEM, g[0]): "Character looks: %s" % g[1]
                   for g in GROUPS})
    results = []
    for name, cards in cards_for(art, machine, cites).items():
        listing = scratch / (name + ".cards.json")
        listing.write_text(json.dumps({
            "record": (FOLDER / (name + ".md")).as_posix(),
            "title": titles[name], "cards": cards}), encoding="utf-8")
        built = _compass(project, "deck", "build", str(listing))
        out = built.stdout.decode("utf-8", errors="replace") + \
            built.stderr.decode("utf-8", errors="replace")
        page = written[name].with_suffix(".html")
        results.append((page, out, built.returncode))
    return results


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    project = draw.REPO
    if "--project" in argv:
        at = argv.index("--project")
        project = Path(argv[at + 1])
        del argv[at:at + 2]
    if argv == ["record"]:
        for path in write_records(project)[0].values():
            print(path)
        return 0
    if argv == ["build"]:
        failed = 0
        for page, out, code in build(project):
            print(page)
            if code:
                print(out)
                failed = 1
        return failed
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
