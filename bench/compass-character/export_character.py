"""Export Pixel Buddy from draw.py as the character of the review pages
(plugin/obsidian/compass-review/character.js) and as the three looks of the
deck pictures (plugin/cli/compassapi/character_looks.json).

character.js is the renderer of preview_character.js with one statement
`const ART = {...};` between the lines `// ART begin` and `// ART end`. The
statement holds the art of every look in draw.STATE_LOOKS, one for each state
and event of the review state list (machine.js):

  grid, palette, arrow   the side of the grid in cells, the colour of each
                         letter the figure uses, and the Map App arrow on its
                         own 16 by 16 grid by heading in degrees
  rows      the pool of distinct 32 letter rows every pose draws from
  poses     for each pose: `under` and `over`, 32 row indexes each, and
            `disc`, the cell where the arrow grid's top left sits
  looks     for each look: `kind` ("state" or "event"), `name`, `loop`,
            `still` (the step that stands for the look), `steps` (pose id,
            heading in degrees and milliseconds for each step) and, for an
            event, `settle`, the state look that follows it
  rest      the state look a character starts in

character_looks.json holds `looks`, `names` and `art` for compassapi/anim.py,
which draws the older looks working, done and waiting into deck pictures:
`art` holds `grid`, `palette`, `arrow` and, for each look, `under` and `face`
(rows of letters), `disc`, `headings`, `seconds`, `mark` and `blink`.

Commands (run from the repository root):

  python bench/compass-character/export_character.py           write both files
  python bench/compass-character/export_character.py --check   exit 1 when
                                                  either differs from draw.py
  python bench/compass-character/export_character.py --out <file>
                                                  write a copy of character.js
"""

import json
import re
import sys
from pathlib import Path

import draw

VARIANT = "pixel_buddy"
ARROW_GRID = draw.GRID
CHARACTER_JS = (draw.REPO / "plugin" / "obsidian" / "compass-review" /
                "character.js")
MACHINE_JS = (draw.REPO / "plugin" / "obsidian" / "compass-review" /
              "machine.js")
DECK_JSON = (draw.REPO / "plugin" / "cli" / "compassapi" /
             "character_looks.json")
DECK_NAMES = {
    "working": "Compass character, working",
    "done": "Compass character, done",
    "waiting": "Compass character, waiting on you",
}
PREVIEW_TEMPLATE = Path(__file__).resolve().with_name("preview_character.js")
BEGIN = "// ART begin"
END = "// ART end"
INDENT = "  "


def _sequence(look):
    """The arrow's headings of a look in the order they play, and the seconds
    one pass takes (None when the arrow holds still)."""
    if look == "working":
        headings, seconds = draw.SPIN_HEADINGS, draw.SPIN_SECONDS
    elif look == "waiting":
        headings, seconds = draw.WOBBLE_HEADINGS, draw.WOBBLE_SECONDS
    else:
        headings, seconds = [draw.LOOK_HEADING[look]], None
    return [h % 360 for h in headings], seconds


def _disc(look):
    """The cell where the arrow's 16 by 16 grid has its top left."""
    hx, hy = draw.parts(VARIANT, look)["hub"]
    half = ARROW_GRID // 2
    return [int(hx) - half, int(hy) - half]


def _arrow(look, heading):
    """The arrow of a look at a heading, cut out of the full grid at the
    disc. Raises ValueError when a pixel of the turning layer falls outside
    the disc's grid."""
    canvas = draw.needle_canvas(VARIANT, look, heading)
    ox, oy = _disc(look)
    for x, y in canvas.painted():
        if not (ox <= x < ox + ARROW_GRID and oy <= y < oy + ARROW_GRID):
            raise ValueError("the arrow of %s at %d leaves its disc at %r"
                             % (look, heading, (x, y)))
    return ["".join(canvas.get(ox + x, oy + y) for x in range(ARROW_GRID))
            for y in range(ARROW_GRID)]


def art():
    """The pixel data of every look, as the dict that `const ART` holds."""
    size = draw.grid_size(VARIANT)
    arrow, looks, letters = {}, {}, set()
    for look in draw.LOOKS:
        layers = draw.parts(VARIANT, look)
        headings, seconds = _sequence(look)
        for heading in dict.fromkeys(headings):
            rows = _arrow(look, heading)
            known = arrow.setdefault(str(heading), rows)
            if known != rows:
                raise ValueError("the arrow at %d differs between looks"
                                 % heading)
        mark = draw._marks_canvas(look, layers["mark"], size)
        blink = draw.MARK_BLINK.get(look)
        looks[look] = {
            "under": layers["under"].lines(),
            "face": layers["over"].lines(),
            "disc": _disc(look),
            "headings": headings,
            "seconds": seconds,
            "mark": mark.lines() if mark.painted() else None,
            "blink": ({"values": ";".join(str(v) for v in blink[0]),
                       "seconds": blink[1]} if blink else None),
        }
        for key in ("under", "face", "mark"):
            for row in looks[look][key] or ():
                letters.update(row)
    for rows in arrow.values():
        for row in rows:
            letters.update(row)
    letters.discard(".")
    return {"grid": size,
            "palette": {k: draw.PALETTE[k] for k in sorted(letters)},
            "arrow": arrow, "looks": looks}


def _json(value, depth):
    """`value` as JSON with each row of letters on its own line."""
    pad = INDENT * (depth + 1)
    if isinstance(value, dict):
        items = ['%s%s: %s' % (pad, json.dumps(k), _json(v, depth + 1))
                 for k, v in value.items()]
        return "{\n%s\n%s}" % (",\n".join(items), INDENT * depth)
    if isinstance(value, list) and value and isinstance(value[0], str):
        return "[\n%s\n%s]" % (",\n".join(pad + json.dumps(row)
                                          for row in value), INDENT * depth)
    return json.dumps(value)


def _split(text):
    """character.js as (before, the ART lines, after)."""
    start = text.index(INDENT + BEGIN + "\n")
    stop = text.index(INDENT + END + "\n", start) + len(INDENT + END + "\n")
    return text[:start], text[start:stop], text[stop:]


def written(text):
    """`text` of character.js with its ART lines made from draw.py and the
    state list."""
    before, _, after = _split(text)
    return before + _statement() + after


def deck_data():
    """The three looks of the deck pictures, as the dict the deck file holds."""
    return {"looks": list(draw.LOOKS), "names": dict(DECK_NAMES), "art": art()}


def deck_text():
    """The text of the deck file."""
    return _json(deck_data(), 0) + "\n"


def load_machine(path=None):
    """The review state list: the JSON between the MACHINE markers of
    machine.js as a dict."""
    text = Path(path or MACHINE_JS).read_text(encoding="utf-8")
    found = re.search(r"// MACHINE begin\s*const MACHINE = (.*?);\s*"
                      r"// MACHINE end", text, re.DOTALL)
    if not found:
        raise ValueError("machine.js holds no table between its MACHINE "
                         "markers")
    return json.loads(found.group(1))


def settle_of(event):
    """The id of the state look an event settles into: the state it leads to,
    or the first state it starts from when it leaves the state as it is."""
    target = event["from"][0] if event["to"] == "=" else event["to"]
    return draw.look_id("state", event["part"], target)


def looks_art(machine=None):
    """The ART data of every look of the state list, as the dict the preview's
    `const ART` holds. Raises ValueError naming each state or event of the
    list that has no look in draw.STATE_LOOKS, and each look the list does
    not use."""
    machine = machine or load_machine()
    wanted = {item["look"] for item in machine["states"] + machine["events"]}
    missing = sorted(wanted - set(draw.STATE_LOOKS))
    extra = sorted(set(draw.STATE_LOOKS) - wanted)
    if missing or extra:
        raise ValueError("the state list and draw.STATE_LOOKS disagree: no "
                         "look drawn for %s; no state or event for %s" % (
                             ", ".join(missing) or "none",
                             ", ".join(extra) or "none"))
    rows, row_ids, poses, pose_ids, arrow, looks = [], {}, {}, {}, {}, {}

    def row_id(row):
        if row not in row_ids:
            row_ids[row] = len(rows)
            rows.append(row)
        return row_ids[row]

    def pose_id(pose):
        under, over, disc = draw.pose_layers(pose)
        key = (tuple(under.lines()), tuple(over.lines()), tuple(disc))
        if key not in pose_ids:
            pose_ids[key] = "p%d" % len(poses)
            poses[pose_ids[key]] = {
                "under": [row_id(r) for r in key[0]],
                "over": [row_id(r) for r in key[1]], "disc": list(disc)}
        return pose_ids[key]

    for look_id in (item["look"] for item in
                    machine["states"] + machine["events"]):
        look = draw.STATE_LOOKS[look_id]
        steps = []
        for step in look.steps:
            heading = step.heading % 360
            pid = pose_id(step.pose)
            if str(heading) not in arrow:
                arrow[str(heading)] = [r[:] for r in draw._app_arrow(heading)]
            steps.append([pid, heading, step.ms])
        looks[look_id] = {"kind": look.kind, "name": look.name,
                          "loop": look.loop, "still": look.still,
                          "steps": steps}
    for event in machine["events"]:
        looks[event["look"]]["settle"] = settle_of(event)
    letters = set()
    for row in rows:
        letters.update(row)
    for grid in arrow.values():
        for row in grid:
            letters.update(row)
    letters.discard(".")
    rest = machine["rest"].replace(".", "_")
    return {"grid": draw.BIG,
            "palette": {k: draw.PALETTE[k] for k in sorted(letters)},
            "arrow": dict(sorted(arrow.items(), key=lambda i: int(i[0]))),
            "rows": rows, "poses": poses, "looks": looks,
            "rest": "state_" + rest}


def _preview_json(art):
    """The preview's ART as JSON with one row, pose or look on each line."""
    pad = INDENT * 2
    sections = []
    for key, value in art.items():
        if key in ("rows",):
            body = "[\n%s\n%s]" % (",\n".join(
                pad + INDENT + json.dumps(r) for r in value), pad)
        elif key in ("poses", "looks"):
            body = "{\n%s\n%s}" % (",\n".join(
                '%s%s%s: %s' % (pad, INDENT, json.dumps(k), json.dumps(v))
                for k, v in value.items()), pad)
        elif key == "arrow":
            body = _json(value, 2)
        else:
            body = json.dumps(value)
        sections.append('%s%s: %s' % (pad, json.dumps(key), body))
    return "{\n%s\n%s}" % (",\n".join(sections), INDENT)


def _statement(machine=None):
    """The lines from BEGIN to END as they belong in character.js."""
    return "%s%s\n%sconst ART = %s;\n%s%s\n" % (
        INDENT, BEGIN, INDENT, _preview_json(looks_art(machine)), INDENT, END)


def preview_text(machine=None):
    """The whole character.js: the renderer with the art of every look between
    its ART lines."""
    text = PREVIEW_TEMPLATE.read_text(encoding="utf-8")
    start = text.index(INDENT + BEGIN + "\n")
    stop = text.index(INDENT + END + "\n", start) + len(INDENT + END + "\n")
    return text[:start] + _statement(machine) + text[stop:]


def _stale():
    """The names of the files that differ from what draw.py and the state
    list make."""
    found = []
    if not CHARACTER_JS.is_file() or CHARACTER_JS.read_text(
            encoding="utf-8") != preview_text():
        found.append(CHARACTER_JS.name)
    if not DECK_JSON.is_file() or DECK_JSON.read_text(
            encoding="utf-8") != deck_text():
        found.append(DECK_JSON.name)
    return found


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args == ["--check"]:
        stale = _stale()
        if stale:
            print("%s differs from draw.py and machine.js; run python "
                  "bench/compass-character/export_character.py" %
                  " and ".join(stale))
            return 1
        return 0
    if len(args) == 2 and args[0] == "--out":
        target = Path(args[1])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(preview_text().encode("utf-8"))
        return 0
    if args:
        print(__doc__)
        return 2
    for path, text in ((CHARACTER_JS, preview_text()),
                       (DECK_JSON, deck_text())):
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            path.write_bytes(text.encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
