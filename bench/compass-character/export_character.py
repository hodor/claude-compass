"""Export Pixel Buddy from draw.py as the pixel data of the review pages'
character (plugin/obsidian/compass-review/character.js).

character.js holds one statement `const ART = {...};` between the lines
`// ART begin` and `// ART end`. This script draws every look of Pixel Buddy
with draw.py and writes that statement:

  grid      the side of the grid in cells
  palette   the colour of each letter the figure uses
  arrow     the Map App arrow on its own 16 by 16 grid, by heading in degrees
  looks     for each look: `under` (body, arms, disc and shadow) and `face`
            as rows of letters, `disc` (the cell where the arrow grid's top
            left sits), `headings` (the arrow's headings in the order they
            play, one per step), `seconds` (one pass of the headings, or null
            when the arrow holds still), `mark` (the corner mark as rows, or
            null) and `blink` (the mark's opacity values and seconds, or null)

Commands (run from the repository root):

  python bench/compass-character/export_character.py           write character.js
  python bench/compass-character/export_character.py --check   exit 1 when it differs
"""

import json
import sys

import draw

VARIANT = "pixel_buddy"
ARROW_GRID = draw.GRID
CHARACTER_JS = (draw.REPO / "plugin" / "obsidian" / "compass-review" /
                "character.js")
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


def statement():
    """The lines from BEGIN to END as they belong in character.js."""
    return "%s%s\n%sconst ART = %s;\n%s%s\n" % (
        INDENT, BEGIN, INDENT, _json(art(), 1), INDENT, END)


def _split(text):
    """character.js as (before, the ART lines, after)."""
    start = text.index(INDENT + BEGIN + "\n")
    stop = text.index(INDENT + END + "\n", start) + len(INDENT + END + "\n")
    return text[:start], text[start:stop], text[stop:]


def written(text):
    """`text` of character.js with its ART lines made from draw.py."""
    before, _, after = _split(text)
    return before + statement() + after


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    text = CHARACTER_JS.read_text(encoding="utf-8")
    fresh = written(text)
    if args == ["--check"]:
        if fresh != text:
            print("character.js differs from draw.py's Pixel Buddy; run "
                  "python bench/compass-character/export_character.py")
            return 1
        return 0
    if args:
        print(__doc__)
        return 2
    if fresh != text:
        CHARACTER_JS.write_bytes(fresh.encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
