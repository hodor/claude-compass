"""Pixel-art Compass character: design variants on a 16x16 grid.

Each variant is a round compass case with a face and a needle, drawn pixel by
pixel into a 16x16 grid of palette letters ('.' is clear). The four designs
are Pocket, Hiker, Hub and Walker; the Hiker also comes with four other faces
and as a simple Hiker with five faces. A variant has three looks:

  working   the needle spins through 24 headings
  done      the needle points north, the face smiles, a sparkle twinkles
  waiting   the needle wobbles, the brows lift, an exclamation mark blinks

The needle is a set of pixels rasterised for a heading in degrees (0 is north,
90 is east). Animated drawings hold one group of needle pixels for each
heading and switch them with SMIL `animate` elements on opacity, so every
frame is a crisp pixel image. Nothing here needs a script or a library.

Commands (run from the repository root):

  python bench/compass-character/draw.py record    write the Markdown record
  python bench/compass-character/draw.py cards     write the card list
  python bench/compass-character/draw.py build [--since <commit>]
                                                   card list, then the page
  python bench/compass-character/draw.py preview <out.html>
                                                   every look at 1x, 4x, 8x
"""

import html
import json
import math
import os
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMPASS = REPO / "plugin" / "cli" / "compass"
VAULT_DIR = REPO / "bench" / "compass-character" / "page"
RECORD = VAULT_DIR / "compass-character.md"
PAGE = VAULT_DIR / "compass-character.html"
SCRATCH = REPO / ".compass" / "tmp" / "compass-character"
TODAY = "2026-12-19"

GRID = 16
LOOKS = ("working", "done", "waiting")
LOOK_NAMES = {"working": "working", "done": "done", "waiting": "waiting on you"}
LOOK_HEADING = {"working": 90, "done": 0, "waiting": 30}
SPIN_HEADINGS = [15 * i for i in range(24)]
SPIN_SECONDS = 1.2
WOBBLE_HEADINGS = [0, 30, -30, 15, -15, 0, 0, 0]
WOBBLE_SECONDS = 1.6
HUB = 8.0
SIMPLE_FWD, SIMPLE_BACK = 2.8, 1.6

PALETTE = {
    "o": "#0b1118",   # outline and face ink
    "y": "#ffd166",   # gold, amber marks
    "Y": "#c98f1a",   # gold shade
    "c": "#fff1cf",   # cream dial
    "b": "#82c4ff",   # blue case
    "B": "#4a86c4",   # blue shade
    "d": "#252e3a",   # dark dial
    "w": "#f1f4f8",   # white
    "g": "#62d68f",   # green case
    "G": "#2f9a60",   # green shade
    "e": "#1d3b30",   # deep green dial
    "v": "#c4a5ff",   # violet case
    "V": "#8666cf",   # violet shade
    "l": "#ece4ff",   # light violet dial
    "n": "#ff5a52",   # needle tip
    "r": "#ff8078",   # north mark on a bezel
    "z": "#5d6b80",   # slate needle tail
    "p": "#ff9eb5",   # cheeks
}

# The dark page of the review pages (plugin/cli/deck_template.html).
PAGE_COLOURS = {"bg": "#12161c", "surface": "#1b212a", "surface2": "#252e3a",
                "fg": "#f1f4f8", "muted": "#b9c3d0", "border": "#46546a",
                "accent": "#82c4ff"}


class Canvas:
    """A 16x16 grid of palette letters."""

    def __init__(self):
        self.rows = [["."] * GRID for _ in range(GRID)]

    def get(self, x, y):
        return self.rows[y][x]

    def put(self, points, char):
        for x, y in points:
            if 0 <= x < GRID and 0 <= y < GRID:
                self.rows[y][x] = char

    def put_clear(self, points, char):
        """Put a letter only on pixels nothing else has drawn."""
        for x, y in points:
            if 0 <= x < GRID and 0 <= y < GRID and self.rows[y][x] == ".":
                self.rows[y][x] = char

    def fill(self, x0, y0, x1, y1, char):
        self.put([(x, y) for y in range(y0, y1 + 1)
                  for x in range(x0, x1 + 1)], char)

    def disk(self, cx, cy, radius, char):
        self.put([(x, y) for y in range(GRID) for x in range(GRID)
                  if math.hypot(x + 0.5 - cx, y + 0.5 - cy) <= radius], char)

    def shade(self, cx, cy, inner, outer, char, bias=2.6):
        """Colour the lower right of a ring between two radii."""
        self.put([(x, y) for y in range(GRID) for x in range(GRID)
                  if inner < math.hypot(x + 0.5 - cx, y + 0.5 - cy) <= outer
                  and (x + 0.5 - cx) + (y + 0.5 - cy) > bias],
                 char)

    def lines(self):
        return ["".join(row) for row in self.rows]


@lru_cache(maxsize=None)
def needle_pixels(heading, fwd, back, half_width=0.55):
    """The needle for a heading as two pixel sets, (tip, tail).

    The needle is sampled along its length from the hub at (8, 8). Its width
    tapers from `half_width` toward the point and never drops below 0.3, so a
    needle pointing north is two pixels wide at every row."""
    angle = math.radians(heading)
    dx, dy = math.sin(angle), -math.cos(angle)
    px, py = math.cos(angle), math.sin(angle)

    def side(length, sign):
        pixels, reach = set(), 0.0
        while reach <= length:
            width = max(0.3, half_width * (1 - 0.6 * reach / length))
            for step in range(-4, 5):
                across = width * step / 4
                x = HUB + sign * reach * dx + across * px
                y = HUB + sign * reach * dy + across * py
                pixels.add((math.floor(x + 1e-9), math.floor(y + 1e-9)))
            reach += 0.2
        return frozenset(p for p in pixels
                         if 0 <= p[0] < GRID and 0 <= p[1] < GRID)

    return side(fwd, 1), side(back, -1)


def eyes_arc(left, right, y):
    """Two closed-eye arcs (^ ^) whose peaks sit on row `y`."""
    points = []
    for x in (left, right):
        points += [(x - 1, y + 1), (x, y), (x + 1, y + 1)]
    return points


def corner_marks(look):
    """The corner mark of a look: a sparkle when done, an exclamation mark
    when waiting. Returned as the pixels it covers."""
    if look == "done":
        return [(1, 1), (0, 2), (1, 2), (2, 2), (1, 3)]
    if look == "waiting":
        return [(14, 0), (15, 0), (14, 1), (15, 1), (14, 2), (15, 2),
                (14, 4), (15, 4)]
    return []


# ----- the four variants

def _pocket(look):
    """Gold pocket compass: a crown on top, cream dial, the needle over a
    face with cheeks."""
    under, over = Canvas(), Canvas()
    under.put([(7, 0), (8, 0)], "Y")
    under.put([(6, 0), (9, 0)], "o")
    under.disk(8, 8, 7.1, "o")
    under.disk(8, 8, 6.2, "y")
    under.shade(8, 8, 4.9, 6.2, "Y")
    under.disk(8, 8, 4.9, "c")
    over.put([(4, 8), (11, 8)], "p")
    if look == "working":
        over.put([(5, 5), (5, 6), (10, 5), (10, 6)], "o")
        over.put([(7, 11), (8, 11)], "o")
    elif look == "done":
        over.put(eyes_arc(5, 10, 5), "o")
        over.put([(5, 10), (6, 11), (7, 12), (8, 12), (9, 11), (10, 10)], "o")
    else:
        over.put([(5, 6), (5, 7), (10, 6), (10, 7)], "o")
        over.put([(5, 4), (6, 4), (9, 4), (10, 4)], "o")
        over.put([(7, 11), (8, 11), (7, 12), (8, 12)], "o")
    over.fill(7, 7, 8, 8, "Y")
    return {"under": under, "over": over, "fwd": 4.4, "back": 2.6, "tail": "z"}


def _hiker_dial():
    """The dial of the Hiker compass: dark face disc, blue bezel with a shade
    on the lower right, a red north mark and three dark ticks."""
    under = Canvas()
    under.disk(8, 8, 7.7, "o")
    under.disk(8, 8, 6.9, "b")
    under.shade(8, 8, 5.2, 6.9, "B")
    under.disk(8, 8, 5.2, "d")
    under.put([(7, 2), (8, 2)], "r")
    under.put([(13, 7), (13, 8), (7, 13), (8, 13), (2, 7), (2, 8)], "o")
    return under


def _hiker_layers(under, over):
    """The Hiker's layers around a face drawn in `over`."""
    over.fill(7, 7, 8, 8, "w")
    return {"under": under, "over": over, "fwd": 4.6, "back": 2.6, "tail": "b"}


def _hiker(look):
    """Blue hiking compass: dark dial, bezel ticks with a red north mark,
    big square eyes."""
    over = Canvas()
    if look == "working":
        over.fill(4, 5, 5, 6, "w")
        over.fill(10, 5, 11, 6, "w")
        over.put([(7, 11), (8, 11)], "w")
    elif look == "done":
        over.put(eyes_arc(5, 10, 5), "w")
        over.put([(5, 10), (6, 11), (7, 12), (8, 12), (9, 11), (10, 10)], "w")
    else:
        over.fill(4, 6, 5, 7, "w")
        over.fill(10, 6, 11, 7, "w")
        over.put([(4, 4), (5, 4), (10, 4), (11, 4)], "w")
        over.put([(7, 11), (8, 11), (7, 12), (8, 12)], "w")
    return _hiker_layers(_hiker_dial(), over)


def mirror(points):
    """The points reflected across the vertical centre line of the grid."""
    return [(GRID - 1 - x, y) for x, y in points]


def both(points):
    """Points drawn on the left half plus their mirror on the right half."""
    return list(points) + mirror(points)


def _face_dots(look, over):
    """Round dot eyes (a plus of five pixels) and a small open mouth."""
    if look == "waiting":
        over.put(both([(5, 5), (4, 6), (5, 6), (6, 6), (5, 7)]), "w")
        over.put(both([(4, 4), (5, 3), (6, 3)]), "w")
        over.put([(6, 12), (7, 11), (8, 11), (9, 12)], "w")
        return
    over.put(both([(5, 5), (4, 6), (5, 6), (6, 6), (5, 7)]), "w")
    if look == "working":
        over.put([(7, 10), (8, 10), (6, 11), (9, 11), (7, 12), (8, 12)], "w")
    else:
        over.put([(x, 10) for x in range(5, 11)], "w")
        over.put([(x, 11) for x in range(6, 10)], "w")
        over.put([(7, 12), (8, 12)], "w")


def _face_cat(look, over):
    """Wide eyes and a cat mouth: a nose over two small arches."""
    over.put([(7, 10), (8, 10)], "w")
    if look == "working":
        over.fill(4, 5, 6, 6, "w")
        over.fill(9, 5, 11, 6, "w")
        over.put([(5, 11), (6, 12), (7, 11), (8, 11), (9, 12), (10, 11)], "w")
    elif look == "done":
        over.put(both([(3, 6), (4, 5), (5, 5), (6, 6)]), "w")
        over.put([(4, 10), (5, 11), (6, 12), (7, 11), (8, 11), (9, 12),
                  (10, 11), (11, 10)], "w")
    else:
        over.fill(3, 6, 5, 7, "w")
        over.fill(10, 6, 12, 7, "w")
        over.put([(5, 3), (6, 3), (10, 4), (11, 4)], "w")
        over.put([(5, 11), (6, 12), (7, 11), (8, 11), (9, 12), (10, 11)], "w")


def _face_sleepy(look, over):
    """Sleepy arc eyes (the lid line curving down) and a flat smile."""
    over.put(both([(4, 6), (5, 7), (6, 6)]), "w")
    if look == "waiting":
        over.put([(x, 4) for x in (4, 5, 6, 9, 10, 11)], "w")
    if look == "done":
        over.put([(5, 10), (6, 11), (7, 11), (8, 11), (9, 11), (10, 10)], "w")
    else:
        over.put([(x, 11) for x in range(6, 10)], "w")


def _face_shine(look, over):
    """Big square eyes with a dark glint and a grin with a tooth."""
    over.fill(4, 4, 6, 6, "w")
    over.fill(9, 4, 11, 6, "w")
    over.put([(5, 5), (10, 5)], "d")
    if look == "working":
        over.put([(5, 10), (6, 11), (7, 11), (8, 11), (9, 11), (10, 10)], "w")
        over.put([(7, 12), (8, 12)], "w")
    elif look == "done":
        over.put([(x, 10) for x in range(5, 11)], "w")
        over.put([(6, 11), (9, 11), (7, 12), (8, 12)], "w")
    else:
        over.put([(x, 11) for x in range(6, 10)], "w")
        over.put([(7, 12), (8, 12)], "w")
        over.put([(5, 3), (6, 3), (9, 3), (10, 3)], "w")


def _hiker_face(face):
    """A Hiker look builder whose dial, needle and hub match the Hiker's and
    whose eyes and mouth come from `face`."""
    def draw_look(look):
        over = Canvas()
        face(look, over)
        return _hiker_layers(_hiker_dial(), over)
    return draw_look



# ----- the simple Hiker: a plain case, a short needle and faces kept clear of it

def _simple_dial():
    """The simple Hiker's dial: a one-colour blue ring around a plain dark
    dial, with one red north mark on the ring."""
    under = Canvas()
    under.disk(8, 8, 7.2, "b")
    under.disk(8, 8, 6.0, "d")
    under.put([(7, 1), (8, 1)], "r")
    return under


def _simple_layers(face):
    """A simple Hiker look builder. The eyes and brows sit on rows 3 to 5 and
    the mouth on rows 11 and 12; the short needle turns around the hub between
    them without touching either. The hub is drawn apart from the face."""
    def draw_look(look):
        face_canvas, over = Canvas(), Canvas()
        face(look, face_canvas)
        over.put([(x, y) for y in range(GRID) for x in range(GRID)
                  if face_canvas.get(x, y) != "."], "w")
        for y in range(GRID):
            for x in range(GRID):
                if face_canvas.get(x, y) != ".":
                    over.rows[y][x] = face_canvas.get(x, y)
        over.fill(7, 7, 8, 8, "w")
        return {"under": _simple_dial(), "over": over, "face": face_canvas,
                "fwd": SIMPLE_FWD, "back": SIMPLE_BACK, "tail": "b"}
    return draw_look


def _simple_face_hiker(look, over):
    """Square eyes and a short mouth."""
    if look == "done":
        over.put(eyes_arc(4, 11, 4), "w")
        over.put([(5, 11), (6, 12), (7, 12), (8, 12), (9, 12), (10, 11)], "w")
        return
    over.fill(4, 4, 5, 5, "w")
    over.fill(10, 4, 11, 5, "w")
    if look == "working":
        over.put([(7, 11), (8, 11)], "w")
    else:
        over.put([(4, 3), (5, 3), (10, 3), (11, 3)], "w")
        over.put([(7, 11), (8, 11), (7, 12), (8, 12)], "w")


def _simple_face_dots(look, over):
    """Tall dot eyes and a round mouth."""
    over.put([(5, 4), (5, 5), (10, 4), (10, 5)], "w")
    if look == "done":
        over.put([(5, 11), (6, 12), (7, 12), (8, 12), (9, 12), (10, 11)], "w")
        return
    over.put([(7, 11), (8, 11), (7, 12), (8, 12)], "w")
    if look == "waiting":
        over.put([(4, 3), (5, 3), (6, 3), (9, 3), (10, 3), (11, 3)], "w")


def _simple_face_cat(look, over):
    """Wide eyes and a cat mouth."""
    mouth = [(5, 11), (6, 12), (7, 11), (8, 11), (9, 12), (10, 11)]
    if look == "done":
        over.put(both([(3, 5), (4, 4), (5, 4)]), "w")
        over.put(mouth, "w")
        return
    over.fill(3, 4, 5, 5, "w")
    over.fill(10, 4, 12, 5, "w")
    over.put(mouth, "w")
    if look == "waiting":
        over.put([(3, 3), (4, 3), (5, 3)], "w")


def _simple_face_sleepy(look, over):
    """Arc eyes and a flat mouth."""
    over.put(both([(4, 4), (5, 5), (6, 4)]), "w")
    if look == "done":
        over.put([(6, 11), (7, 12), (8, 12), (9, 11)], "w")
        return
    over.put([(x, 11) for x in range(6, 10)], "w")
    if look == "waiting":
        over.put([(x, 3) for x in (4, 5, 6, 9, 10, 11)], "w")


def _simple_face_shine(look, over):
    """Big square eyes with a dark glint and a grin."""
    over.fill(3, 4, 5, 5, "w")
    over.fill(10, 4, 12, 5, "w")
    over.put([(5, 4), (10, 4)], "d")
    if look == "working":
        over.put([(x, 11) for x in range(6, 10)], "w")
        over.put([(7, 12), (8, 12)], "w")
    elif look == "done":
        over.put([(x, 11) for x in range(5, 11)], "w")
        over.put([(x, 12) for x in range(6, 10)], "w")
    else:
        over.put([(x, 11) for x in range(6, 10)], "w")
        over.put([(x, 3) for x in (3, 4, 5, 10, 11, 12)], "w")


# ----- the chibi Hiker: a body that is mostly head, low wide eyes, blush, a
# tiny mouth and small feet or hands

CHIBI_FWD, CHIBI_BACK = 2.8, 1.6


def _chibi_dial():
    """The chibi case: a blue ring with a plain dark dial that fills the head,
    and one red north mark on the ring. Row 0 and row 15 stay free for a loop
    and feet, and columns 0 and 15 for hands."""
    under = Canvas()
    under.disk(8, 8, 7.0, "b")
    under.disk(8, 8, 6.0, "d")
    under.put([(7, 1), (8, 1)], "r")
    return under


def _chibi_face(look, face):
    """Big white eyes with a blue shine, set low and wide, a blush pixel under
    each, and a tiny mouth. The open eyes and brows sit left of
    column 5 or right of column 10 and the mouth below row 10, so the short
    needle never reaches them while it spins or wobbles. Done closes the eyes
    into ^ ^ while the needle points north; waiting lifts slanted brows."""
    if look == "done":
        face.put([(3, 9), (4, 8), (5, 9), (10, 9), (11, 8), (12, 9)], "w")
        face.put([(6, 11), (7, 12), (8, 12), (9, 11)], "w")
    else:
        for left in (3, 11):
            face.fill(left, 8, left + 1, 10, "w")
        face.put([(3, 8), (11, 8)], "b")
        if look == "working":
            face.put([(7, 12), (8, 12)], "w")
        else:
            face.put([(3, 7), (4, 6), (11, 6), (12, 7)], "w")
            face.put([(7, 12), (8, 12), (7, 13), (8, 13)], "w")
    face.put([(5, 11), (10, 11)], "p")


def _chibi_feet(look, under):
    """Two small feet under the case."""
    under.fill(5, 15, 6, 15, "B")
    under.fill(9, 15, 10, 15, "B")


def _chibi_loop(look, under):
    """A gold hanging loop on top, like a pocket compass bow, and small feet."""
    under.fill(6, 0, 9, 0, "y")
    _chibi_feet(look, under)


def _chibi_hands(look, under):
    """Two small hands gripping the sides of the case: both low while working,
    the left one up while waiting, both up when done."""
    low_left, low_right = (0, 9), (14, 9)
    high_left, high_right = (0, 4), (14, 4)
    if look == "working":
        spots = [low_left, low_right]
    elif look == "done":
        spots = [high_left, high_right]
    else:
        spots = [high_left, low_right]
    for x, y in spots:
        under.fill(x, y, x + 1, y + 1, "B")


def _chibi_layers(body):
    """A chibi Hiker look builder: the chibi dial, the chibi face over it and
    the body parts `body` draws."""
    def draw_look(look):
        face, over, under = Canvas(), Canvas(), _chibi_dial()
        _chibi_face(look, face)
        for y in range(GRID):
            for x in range(GRID):
                if face.get(x, y) != ".":
                    over.rows[y][x] = face.get(x, y)
        over.fill(7, 7, 8, 8, "w")
        body(look, under)
        return {"under": under, "over": over, "face": face,
                "fwd": CHIBI_FWD, "back": CHIBI_BACK, "tail": "b"}
    return draw_look


def _hub(look):
    """Green compass whose hub is the face: a cream head sits on top of a
    long needle, so only the point and the tail show around it."""
    under, over = Canvas(), Canvas()
    under.disk(8, 8, 7.2, "o")
    under.disk(8, 8, 6.4, "g")
    under.shade(8, 8, 5.4, 6.4, "G")
    under.disk(8, 8, 5.4, "e")
    over.disk(8, 8, 3.9, "o")
    over.disk(8, 8, 3.1, "c")
    if look == "working":
        over.put([(6, 7), (6, 8), (9, 7), (9, 8)], "o")
        over.put([(7, 10), (8, 10)], "o")
    elif look == "done":
        over.put([(5, 7), (6, 7), (9, 7), (10, 7)], "o")
        over.put([(6, 9), (7, 10), (8, 10), (9, 9)], "o")
        over.put([(5, 9), (10, 9)], "p")
    else:
        over.put([(6, 6), (6, 7), (6, 8), (9, 6), (9, 7), (9, 8)], "o")
        over.put([(7, 10), (8, 10)], "o")
    return {"under": under, "over": over, "fwd": 6.5, "back": 5.0, "tail": "w"}


def _walker(look):
    """Violet compass with a hanging loop, arms and feet; the arms rise when
    Compass is done or waits."""
    under, over = Canvas(), Canvas()
    under.fill(6, 0, 9, 0, "o")
    under.put([(6, 1), (9, 1)], "o")
    under.disk(8, 8, 5.9, "o")
    under.disk(8, 8, 5.1, "v")
    under.shade(8, 8, 4.0, 5.1, "V")
    under.disk(8, 8, 4.0, "l")
    under.fill(5, 14, 6, 15, "V")
    under.fill(9, 14, 10, 15, "V")
    if look == "working":
        under.fill(0, 8, 1, 9, "V")
        under.fill(14, 8, 15, 9, "V")
        over.put([(5, 6), (5, 7), (10, 6), (10, 7)], "o")
        over.put([(7, 11), (8, 11)], "o")
    elif look == "done":
        under.fill(0, 4, 1, 5, "V")
        under.fill(14, 4, 15, 5, "V")
        over.put(eyes_arc(5, 10, 6), "o")
        over.put([(5, 10), (6, 11), (7, 11), (8, 11), (9, 11), (10, 10)], "o")
    else:
        under.fill(0, 4, 1, 5, "V")
        under.fill(14, 8, 15, 9, "V")
        over.put([(5, 6), (5, 7), (10, 6), (10, 7)], "o")
        over.put([(5, 5), (10, 5)], "o")
        over.put([(7, 11), (8, 11), (7, 12), (8, 12)], "o")
    over.fill(7, 7, 8, 8, "V")
    return {"under": under, "over": over, "fwd": 3.5, "back": 2.0, "tail": "z"}


VARIANTS = {
    "pocket": {"name": "Pocket", "short": "Pocket", "draw": _pocket},
    "hiker": {"name": "Hiker", "short": "Hiker", "draw": _hiker},
    "dots": {"name": "Hiker Dots", "short": "Dots",
             "draw": _hiker_face(_face_dots)},
    "cat": {"name": "Hiker Cat", "short": "Cat",
            "draw": _hiker_face(_face_cat)},
    "sleepy": {"name": "Hiker Sleepy", "short": "Sleepy",
               "draw": _hiker_face(_face_sleepy)},
    "shine": {"name": "Hiker Shine", "short": "Shine",
              "draw": _hiker_face(_face_shine)},
    "hub": {"name": "Hub", "short": "Hub", "draw": _hub},
    "walker": {"name": "Walker", "short": "Walker", "draw": _walker},
    "simple": {"name": "Simple Hiker", "short": "Simple-Hiker",
               "draw": _simple_layers(_simple_face_hiker)},
    "simple_dots": {"name": "Simple Dots", "short": "Simple-Dots",
                    "draw": _simple_layers(_simple_face_dots)},
    "simple_cat": {"name": "Simple Cat", "short": "Simple-Cat",
                   "draw": _simple_layers(_simple_face_cat)},
    "simple_sleepy": {"name": "Simple Sleepy", "short": "Simple-Sleepy",
                      "draw": _simple_layers(_simple_face_sleepy)},
    "simple_shine": {"name": "Simple Shine", "short": "Simple-Shine",
                     "draw": _simple_layers(_simple_face_shine)},
    "chibi_feet": {"name": "Chibi Feet", "short": "Chibi-Feet",
                   "draw": _chibi_layers(_chibi_feet)},
    "chibi_loop": {"name": "Chibi Loop", "short": "Chibi-Loop",
                   "draw": _chibi_layers(_chibi_loop)},
    "chibi_hands": {"name": "Chibi Hands", "short": "Chibi-Hands",
                    "draw": _chibi_layers(_chibi_hands)},
}
# The four designs, then the Hiker with its four other faces.
VARIANT_ORDER = ("pocket", "hiker", "hub", "walker")
FACE_ORDER = ("dots", "cat", "sleepy", "shine")
ALL_ORDER = ("pocket", "hiker") + FACE_ORDER + ("hub", "walker")
# The simple Hiker with its four other faces, in the same order as the Hiker.
SIMPLE_ORDER = ("simple", "simple_dots", "simple_cat", "simple_sleepy",
                "simple_shine")
# The chibi Hiker: feet, a loop with feet, and hands.
CHIBI_ORDER = ("chibi_feet", "chibi_loop", "chibi_hands")


def parts(variant, look):
    """The layers of one look: under, over, the needle size and tail letter."""
    if variant not in VARIANTS or look not in LOOKS:
        raise ValueError("unknown variant or look: %r %r" % (variant, look))
    return VARIANTS[variant]["draw"](look)


def needle_canvas(variant, look, heading):
    """The needle pixels of a heading as a canvas: tip in 'n', tail in the
    variant's tail letter."""
    layers = parts(variant, look)
    tip, tail = needle_pixels(heading % 360, layers["fwd"], layers["back"])
    canvas = Canvas()
    canvas.put(tail, layers["tail"])
    canvas.put(tip, "n")
    return canvas


def sprite(variant, look, heading=None):
    """A look as 16 strings of 16 palette letters. `heading` is the needle's
    heading in degrees; None uses the look's own resting heading."""
    layers = parts(variant, look)
    heading = LOOK_HEADING[look] if heading is None else heading
    out = Canvas()
    for canvas in (layers["under"], needle_canvas(variant, look, heading),
                   layers["over"]):
        for y in range(GRID):
            for x in range(GRID):
                if canvas.get(x, y) != ".":
                    out.rows[y][x] = canvas.get(x, y)
    out.put_clear(corner_marks(look), "y")
    return out.lines()


# ----- SVG

def runs(rows):
    """Horizontal runs of equal letters as (letter, x, y, length)."""
    found = []
    for y, row in enumerate(rows):
        x = 0
        while x < len(row):
            char = row[x]
            if char == ".":
                x += 1
                continue
            end = x
            while end + 1 < len(row) and row[end + 1] == char:
                end += 1
            found.append((char, x, y, end - x + 1))
            x = end + 1
    return found


def rects(rows):
    """One `g` for each colour, holding one rect for each run of that colour."""
    by_colour = {}
    for char, x, y, length in runs(rows):
        by_colour.setdefault(char, []).append(
            '<rect x="%d" y="%d" width="%d" height="1"/>' % (x, y, length))
    return "".join('<g fill="%s">%s</g>' % (PALETTE[char], "".join(items))
                   for char, items in by_colour.items())


def _animate(values, seconds):
    return ('<animate attributeName="opacity" calcMode="discrete" '
            'values="%s" dur="%.1fs" repeatCount="indefinite"/>' % (
                ";".join(str(v) for v in values), seconds))


def needle_frames(variant, look):
    """The needle groups of a look and the headings that play, in order.
    A static look holds one group."""
    if look == "working":
        sequence, seconds = SPIN_HEADINGS, SPIN_SECONDS
    elif look == "waiting":
        sequence, seconds = WOBBLE_HEADINGS, WOBBLE_SECONDS
    else:
        sequence, seconds = [LOOK_HEADING[look]], None
    sequence = [h % 360 for h in sequence]
    out = []
    for heading in dict.fromkeys(sequence):
        canvas = needle_canvas(variant, look, heading)
        if seconds is None:
            out.append('<g data-heading="%d">%s</g>' % (
                heading, rects(canvas.lines())))
            continue
        values = [1 if h == heading else 0 for h in sequence]
        out.append('<g data-heading="%d" opacity="%d">%s%s</g>' % (
            heading, values[0], rects(canvas.lines()),
            _animate(values, seconds)))
    return "".join(out)


def mark_group(look):
    pixels = corner_marks(look)
    if not pixels:
        return ""
    canvas = Canvas()
    canvas.put(pixels, "y")
    blink = {"done": ([1, 1, 1, 0], 1.6), "waiting": ([1, 0], 0.8)}[look]
    return '<g data-mark="%s">%s%s</g>' % (
        look, rects(canvas.lines()), _animate(*blink))


def sprite_group(variant, look, x=0, y=0, scale=1, animated=True):
    """A look as an SVG group drawn at (x, y) at `scale` user units for each
    pixel. The group sets its own stroke and shape rendering so the page's
    picture styles do not outline the pixels."""
    layers = parts(variant, look)
    needle = (needle_frames(variant, look) if animated else
              '<g>%s</g>' % rects(
                  needle_canvas(variant, look, LOOK_HEADING[look]).lines()))
    marks = mark_group(look) if animated else (
        '<g>%s</g>' % rects(_marks_canvas(look).lines()))
    return ('<g transform="translate(%s %s) scale(%s)" '
            'shape-rendering="crispEdges" stroke="none" '
            'data-variant="%s" data-look="%s">%s%s%s%s</g>' % (
                x, y, scale, variant, look, rects(layers["under"].lines()),
                needle, rects(layers["over"].lines()), marks))


def _marks_canvas(look):
    canvas = Canvas()
    canvas.put(corner_marks(look), "y")
    return canvas


COLUMN = 160
VARIANT_W, VARIANT_H = COLUMN * 3, 252


def _text(x, y, words, size=14, anchor="middle"):
    return ('<text x="%s" y="%s" text-anchor="%s" font-size="%s">%s</text>'
            % (x, y, anchor, size, html.escape(words)))


def variant_picture(variant):
    """One variant: a column for each look, each showing the look at 8x, 4x
    and 1x with its label below."""
    parts_ = []
    for i, look in enumerate(LOOKS):
        left = i * COLUMN
        parts_.append(
            '<rect x="%d" y="2" width="%d" height="%d" rx="6" fill="%s" '
            'stroke="%s"/>' % (left + 3, COLUMN - 6, VARIANT_H - 4,
                               PAGE_COLOURS["surface"], PAGE_COLOURS["border"]))
        parts_.append(sprite_group(variant, look, left + 16, 10, 8))
        parts_.append(sprite_group(variant, look, left + 20, 150, 4))
        parts_.append(sprite_group(variant, look, left + 116, 198, 1))
        parts_.append(_text(left + COLUMN / 2, 240, LOOK_NAMES[look]))
    name = VARIANTS[variant]["name"]
    return ('<svg id="pic-%s" role="img" aria-label="The %s compass character '
            'in three looks, each at 8x, 4x and 1x" viewBox="0 0 %d %d">'
            '<title>The %s compass character in three looks</title>%s</svg>'
            % (variant, name, VARIANT_W, VARIANT_H, name, "".join(parts_)))


def grid_picture():
    """Every variant side by side: a column for each variant and a row for
    each look, at 4x."""
    cell, label_w, height = 96, 120, 3 * 76 + 40
    width = label_w + cell * len(ALL_ORDER)
    parts_ = ['<rect x="2" y="2" width="%d" height="%d" rx="6" fill="%s" '
              'stroke="%s"/>' % (width - 4, height - 4,
                                 PAGE_COLOURS["surface"], PAGE_COLOURS["border"])]
    for r, look in enumerate(LOOKS):
        parts_.append(_text(label_w - 12, 42 + r * 76, LOOK_NAMES[look],
                            anchor="end"))
    for c, variant in enumerate(ALL_ORDER):
        left = label_w + c * cell + (cell - 64) // 2
        for r, look in enumerate(LOOKS):
            parts_.append(sprite_group(variant, look, left, 6 + r * 76, 4))
        parts_.append(_text(label_w + c * cell + cell / 2, height - 12,
                            VARIANTS[variant]["short"], size=14))
    return ('<svg id="pic-grid" role="img" aria-label="Eight compass character '
            'variants in a grid, one column each, three looks in rows" '
            'viewBox="0 0 %d %d">%s</svg>' % (width, height, "".join(parts_)))


def choice_picture():
    """The done look of every variant at 6x, in rows of five."""
    order = ALL_ORDER + SIMPLE_ORDER + CHIBI_ORDER
    cell, row_h, per_row = 150, 150, 5
    width = cell * per_row
    height = row_h * (-(-len(order) // per_row))
    parts_ = ['<rect x="2" y="2" width="%d" height="%d" rx="6" fill="%s" '
              'stroke="%s"/>' % (width - 4, height - 4,
                                 PAGE_COLOURS["surface"], PAGE_COLOURS["border"])]
    for c, variant in enumerate(order):
        left, top = (c % per_row) * cell, (c // per_row) * row_h
        parts_.append(sprite_group(variant, "done", left + 27, top + 12, 6))
        parts_.append(_text(left + cell / 2, top + row_h - 12,
                            VARIANTS[variant]["short"], size=15))
    return ('<svg id="pic-choice" role="img" aria-label="The done look of '
            'every compass character variant side by side" '
            'viewBox="0 0 %d %d">%s</svg>' % (width, height, "".join(parts_)))


def simple_picture():
    """The original Hiker beside the five simple faces: a column for each, the
    three looks at 8x one under another, and the three looks at 1x below."""
    order = ("hiker",) + SIMPLE_ORDER
    cell, label_w, big, strip = 136, 160, 128, 40
    top = 8
    width = label_w + cell * len(order)
    height = top + 3 * (big + 8) + strip + 44
    parts_ = ['<rect x="2" y="2" width="%d" height="%d" rx="6" fill="%s" '
              'stroke="%s"/>' % (width - 4, height - 4,
                                 PAGE_COLOURS["surface"], PAGE_COLOURS["border"])]
    for r, look in enumerate(LOOKS):
        parts_.append(_text(label_w - 12, top + r * (big + 8) + big // 2 + 5,
                            LOOK_NAMES[look], size=20, anchor="end"))
    parts_.append(_text(label_w - 12, top + 3 * (big + 8) + 28, "1x", size=20,
                        anchor="end"))
    for c, variant in enumerate(order):
        left = label_w + c * cell + (cell - big) // 2
        for r, look in enumerate(LOOKS):
            parts_.append(sprite_group(variant, look, left,
                                       top + r * (big + 8), 8))
        for r, look in enumerate(LOOKS):
            parts_.append(sprite_group(variant, look, left + 8 + r * 40,
                                       top + 3 * (big + 8) + 12, 1))
        parts_.append(_text(label_w + c * cell + cell / 2, height - 14,
                            VARIANTS[variant]["name"], size=20))
    return ('<svg id="pic-simple" role="img" aria-label="The original Hiker and '
            'the five simple Hiker faces, three looks each, at 8x and 1x" '
            'viewBox="0 0 %d %d"><title>The original Hiker beside the five '
            'simple faces</title>%s</svg>' % (width, height, "".join(parts_)))


def chibi_picture():
    """Simple Shine beside the three chibi Hikers: a column for each, the
    three looks at 8x one under another, and the three looks at 1x below."""
    order = ("simple_shine",) + CHIBI_ORDER
    cell, label_w, big, strip = 150, 160, 128, 40
    top = 8
    width = label_w + cell * len(order)
    height = top + 3 * (big + 8) + strip + 44
    parts_ = ['<rect x="2" y="2" width="%d" height="%d" rx="6" fill="%s" '
              'stroke="%s"/>' % (width - 4, height - 4,
                                 PAGE_COLOURS["surface"], PAGE_COLOURS["border"])]
    for r, look in enumerate(LOOKS):
        parts_.append(_text(label_w - 12, top + r * (big + 8) + big // 2 + 5,
                            LOOK_NAMES[look], size=20, anchor="end"))
    parts_.append(_text(label_w - 12, top + 3 * (big + 8) + 28, "1x", size=20,
                        anchor="end"))
    for c, variant in enumerate(order):
        left = label_w + c * cell + (cell - big) // 2
        for r, look in enumerate(LOOKS):
            parts_.append(sprite_group(variant, look, left,
                                       top + r * (big + 8), 8))
        for r, look in enumerate(LOOKS):
            parts_.append(sprite_group(variant, look, left + 8 + r * 40,
                                       top + 3 * (big + 8) + 12, 1))
        parts_.append(_text(label_w + c * cell + cell / 2, height - 14,
                            VARIANTS[variant]["name"], size=20))
    return ('<svg id="pic-chibi" role="img" aria-label="Simple Shine and the '
            'three chibi Hikers, three looks each, at 8x and 1x" '
            'viewBox="0 0 %d %d"><title>Simple Shine beside the three chibi '
            'Hikers</title>%s</svg>' % (width, height, "".join(parts_)))


def preview_page():
    """A page that draws every look of every variant at true pixel sizes:
    1x (16 px), 4x and 8x, on the page's dark colours."""
    rows = []
    for variant in ALL_ORDER + SIMPLE_ORDER + CHIBI_ORDER:
        cells = []
        for look in LOOKS:
            sizes = "".join(
                '<svg width="%d" height="%d" viewBox="0 0 16 16">%s</svg>' % (
                    16 * s, 16 * s, sprite_group(variant, look, 0, 0, 1))
                for s in (8, 4, 1))
            cells.append('<div class="cell">%s<p>%s</p></div>' % (
                sizes, html.escape(LOOK_NAMES[look])))
        rows.append('<h2>%s</h2><div class="row">%s</div>' % (
            html.escape(VARIANTS[variant]["name"]), "".join(cells)))
    return ('<!doctype html><meta charset="utf-8"><title>Compass character '
            'sizes</title><style>body{background:%s;color:%s;font:16px '
            'system-ui;margin:24px}.row{display:flex;gap:24px}.cell{'
            'background:%s;border:1px solid %s;border-radius:8px;padding:12px;'
            'display:flex;gap:12px;align-items:flex-end;flex-wrap:wrap;'
            'width:330px}.cell p{flex-basis:100%%;margin:4px 0 0;color:%s}'
            'svg{display:block}</style>%s' % (
                PAGE_COLOURS["bg"], PAGE_COLOURS["fg"], PAGE_COLOURS["surface"],
                PAGE_COLOURS["border"], PAGE_COLOURS["muted"], "".join(rows)))


# ----- the record and the cards

OVERVIEW = ("You decide which of eight compass characters Compass uses on the "
            "review pages: a round case with a face and a needle.")

SECTIONS = {
    "pocket": [
        "A gold pocket compass with a crown on top and a cream dial.",
        "Pink cheeks sit under the eyes; the needle sits behind the face.",
        "Done: closed happy eyes, a wide smile, a sparkle in the top left.",
    ],
    "hiker": [
        "A blue hiking compass with a dark dial and four marks on the rim.",
        "The mark at the top is red, so a needle pointing north meets it.",
        "Done: white closed eyes and a white smile on the dark dial.",
    ],
    "dots": [
        "The Hiker's blue case, dark dial, red north mark and needle, with "
        "round dot eyes and a small open mouth.",
        "Done: the mouth opens into a smile. Waiting: both brows lift and the "
        "mouth turns down.",
        "Only the eyes and mouth differ from the Hiker.",
    ],
    "cat": [
        "The Hiker's blue case, dark dial, red north mark and needle, with "
        "wide eyes and a cat mouth: a nose over two small arches.",
        "Done: the eyes become wide happy arcs and the cat smile widens. "
        "Waiting: the eyes drop and one brow lifts.",
        "Only the eyes and mouth differ from the Hiker.",
    ],
    "sleepy": [
        "The Hiker's blue case, dark dial, red north mark and needle, with "
        "sleepy arc eyes and a flat smile.",
        "Done: the flat smile turns up at both ends. Waiting: wide brows lift "
        "above the arcs.",
        "Only the eyes and mouth differ from the Hiker.",
    ],
    "shine": [
        "The Hiker's blue case, dark dial, red north mark and needle, with "
        "big square eyes that hold a dark glint, and a grin with a tooth.",
        "Done: the grin opens. Waiting: two brows lift and the grin shrinks "
        "to a line with a tooth.",
        "Only the eyes and mouth differ from the Hiker.",
    ],
    "hub": [
        "A green compass whose centre is the face, drawn over a long needle.",
        "Only the red point and the pale tail show around the face.",
        "Done: closed eyes, a smile and pink cheeks on the face itself.",
    ],
    "walker": [
        "A violet compass with a hanging loop, two arms and two feet.",
        "The arms are down while it works, one is raised while it waits "
        "and both are raised when it is done.",
        "Done: both arms up, closed eyes and a wide smile.",
    ],
}

SIMPLE_LINES = [
    "The Hiker's blue case and dark dial with far less drawn on them: one "
    "blue ring with no outline and no shade, a plain dial with no tick marks, "
    "one red north mark and a short needle. It uses five colours where the "
    "Hiker uses seven.",
    "The eyes and brows sit above the needle and the mouth sits below it, so "
    "the needle turns around the hub and never touches either at any heading.",
    "Five faces: the Hiker's own, Dots, Cat, Sleepy and Shine, each redrawn "
    "to match. Working: the needle spins. Done: the needle points north and "
    "the face smiles. Waiting: the needle wobbles and the brows lift.",
]

SIMPLE_ASK = "A simpler Hiker body keeps the face readable at 16 px."

SIMPLE_RECOMMENDED = "Simple-Shine"

SIMPLE_CHOICE_NOTE = ("Simple Shine is the simple face to pick: at the "
                      "smallest size its wide eyes and wide grin are the "
                      "two shapes that still read, and the needle stays "
                      "clear of both.")

CHIBI_LINES = [
    "The simple Hiker's blue ring, dark dial and red north mark with a chibi "
    "face: big white eyes with a blue shine, set low and wide, a pink blush "
    "pixel under each eye and a tiny mouth.",
    "Three bodies: Chibi Feet has two small feet. Chibi Loop adds a gold loop "
    "on top, like a pocket compass bow. Chibi Hands has two small hands that "
    "grip the case and rise when it is done.",
    "Working: the needle spins. Done: the needle points north and the eyes "
    "close into ^ ^. Waiting: the needle wobbles and slanted brows lift. The "
    "needle never touches an eye, a brow or the mouth.",
]

CHIBI_ASK = ("The character is drawn chibi: tiny, cute and mostly "
             "head.")

CHIBI_RECOMMENDED = "Chibi-Feet"

CHIBI_CHOICE_NOTE = ("Chibi Feet is the chibi to pick: at the smallest size "
                     "its two feet give the plainest round outline, so the "
                     "low wide eyes, the blush and the tiny mouth are what "
                     "you see.")

NOTE_N1 = ("The Hiker keeps its colour scheme and gains alternative "
           "eyes and mouths.")

FACE_NOTE = ("Shine is the Hiker face to pick: its big eyes and grin stay "
             "clear at the smallest size, and the colours do not "
             "change.")

LOOK_LINES = [
    "Working: the needle spins through 24 headings in 1.2 seconds.",
    "Done: the needle points north and a sparkle twinkles.",
    "Waiting on you: the needle wobbles in 1.6 seconds, the brows lift and "
    "an exclamation mark blinks.",
]


def record_text(commit="", branch=""):
    """The page's Markdown record and the lines each card cites."""
    lines = [
        "---",
        'title: "Compass character: pixel-art designs and Hiker faces"',
        "type: research",
        "status: draft",
        "confidence: low",
        "area: frontend",
        "tags: [character, pixel-art, "
        "prototype]",
        "created: %s" % TODAY,
        "updated: %s" % TODAY,
        'summary: "Four original pixel-art compass characters and four other '
        'faces for the Hiker on a 16 by 16 grid, plus a simple Hiker with five '
        'faces and a chibi Hiker with three bodies, each with a working, a done and a waiting look drawn in plain '
        'SVG animation; you pick the one the review pages use"',
        'git_branch: "%s"' % branch,
        'git_commit: "%s"' % commit,
        'author: "builder agent"',
        "---",
        "",
        "# Compass character: pixel-art designs and Hiker faces",
        "",
    ]
    cites = {}
    lines.append(OVERVIEW)
    cites["overview"] = str(len(lines))
    lines += ["", "Each design is a 16 by 16 pixel grid with crisp edges, "
              "drawn with the colours of the review pages and one palette of "
              "%d colours. Every design has three looks:" % len(PALETTE)]
    lines += ["- %s" % line for line in LOOK_LINES]
    cites["looks"] = "%d-%d" % (len(lines) - 2, len(lines))
    lines.append("")
    for key in ALL_ORDER:
        lines.append("## %s" % VARIANTS[key]["name"])
        first = len(lines) + 1
        lines += ["- %s" % line for line in SECTIONS[key]]
        cites[key] = "%d-%d" % (first, len(lines))
        lines.append("")
    lines.append("## Simple Hiker")
    first = len(lines) + 1
    lines += ["- %s" % line for line in SIMPLE_LINES]
    cites["simple"] = "%d-%d" % (first, len(lines))
    lines.append("")
    lines.append("## Chibi Hiker")
    first = len(lines) + 1
    lines += ["- %s" % line for line in CHIBI_LINES]
    cites["chibi"] = "%d-%d" % (first, len(lines))
    lines.append("")
    lines += [
        "## Question",
        "- Which character should Compass use on the review pages?",
        "- Hub keeps its face clear at the smallest size, because the needle "
        "sits behind the face and a bare point shows around it.",
        "- Walker is the closest to a mascot with arms and feet; its face is "
        "the smallest of the four designs.",
        "- %s" % FACE_NOTE,
        "- %s" % SIMPLE_CHOICE_NOTE,
        "- %s" % CHIBI_CHOICE_NOTE,
        "",
    ]
    cites["choice"] = "%d-%d" % (len(lines) - 6, len(lines) - 1)
    lines += [
        "## Decisions from the review",
        "- Hiker faces: %s" % NOTE_N1,
        "- The Hiker keeps its blue case, dark dial, red north mark and "
        "needle. Four faces were added that change only the eyes and mouth: "
        "Dots, Cat, Sleepy and Shine.",
        "- Simple Hiker: %s" % SIMPLE_ASK,
        "- The simple Hiker keeps the Hiker's colours and draws far "
        "less: one blue ring, a plain dial, one red north mark and a short "
        "needle that never crosses the face. All five faces were redrawn in "
        "it.",
        "- Chibi Hiker: %s" % CHIBI_ASK,
        "- The character is chibi, tiny and cute: the chibi Hiker keeps the "
        "Hiker's colours and gives the case a body that is mostly head, big "
        "eyes set low and wide with one shine pixel, a blush pixel under each "
        "eye, a tiny mouth and small feet or hands. Three bodies were drawn "
        "on the simple Hiker.",
        "",
    ]
    cites["decisions"] = "%d-%d" % (len(lines) - 6, len(lines) - 1)
    return "\n".join(lines), cites


def read_cites():
    """The cited lines of the record as it is written now."""
    return record_text()[1]


SIMPLE_HEADLINE = ("The simple Hiker keeps the colours and draws far less, so "
                   "the face stays clear.")

CHIBI_HEADLINE = ("The chibi Hiker is tiny and cute: mostly head, low wide "
                  "eyes, blush and small feet or hands.")

HEADLINES = {
    "pocket": "Pocket is a gold pocket compass with a crown and cheeks.",
    "hiker": "Hiker is a blue compass with a dark dial and a red north mark.",
    "dots": "Hiker Dots keeps the Hiker's colours with round dot eyes and a "
            "small open mouth.",
    "cat": "Hiker Cat keeps the Hiker's colours with wide eyes and a cat "
           "mouth.",
    "sleepy": "Hiker Sleepy keeps the Hiker's colours with sleepy arc eyes "
              "and a flat smile.",
    "shine": "Hiker Shine keeps the Hiker's colours with big shiny eyes and "
             "a grin with a tooth.",
    "hub": "Hub is a green compass whose face sits over a long needle.",
    "walker": "Walker is a violet compass with arms and feet that raise "
              "with its mood.",
}


def cards(cites):
    out = [{
        "id": "c-overview", "part": "overview",
        "headline": "You decide which of eight compass characters the review "
                    "pages use.",
        "picture": grid_picture(),
        "text": [
            "Each character is a round compass with a face and a needle, drawn "
            "pixel by pixel on a 16 by 16 grid. Every one has a working look "
            "where the needle spins, a done look where it points north and "
            "smiles, and a waiting look where it wobbles.",
            "The Hiker has four more faces, Dots, Cat, Sleepy and Shine. They "
            "keep its colours and needle and change only the eyes and mouth.",
            "The pictures move. They use plain animation inside the picture "
            "itself, with no script and no library.",
            "Each design card shows its three looks large (8x), medium (4x) "
            "and smallest (1x).",
        ],
        "lines": cites["overview"],
    }]
    for key in ALL_ORDER:
        name = VARIANTS[key]["name"]
        out.append({
            "id": "c-%s" % key, "part": "finding",
            "headline": HEADLINES[key],
            "picture": variant_picture(key),
            "text": [
                {"label": "What was done",
                 "text": "Drew the %s %s on a 16 by 16 grid and animated "
                         "its three looks." % (
                             name, "face" if key in FACE_ORDER else "design")},
                {"label": "What was found",
                 "text": " ".join(SECTIONS[key])},
                {"label": "Why it matters to this project",
                 "text": "The character gives the review page's messages a "
                         "face, and its needle shows at a glance whether "
                         "Compass is working, finished or waiting on you."},
            ],
            "lines": cites[key],
        })
    out.append({
        "id": "c-simple-hiker", "part": "finding",
        "headline": SIMPLE_HEADLINE,
        "picture": simple_picture(),
        "text": [
            {"label": "What was done",
             "text": "Drew a simpler Hiker with five faces and set it beside "
                     "the original Hiker, each in three looks at 8x and 1x."},
            {"label": "What was found",
             "text": " ".join(SIMPLE_LINES)},
            {"label": "Why it matters to this project",
             "text": "At 16 pixels the Hiker's needle crossed the eyes and "
                     "mouth and the case spent pixels on rim and shade. The "
                     "simple Hiker leaves those pixels to the face."},
        ],
        "lines": cites["simple"],
    })
    out.append({
        "id": "c-chibi-hiker", "part": "finding",
        "headline": CHIBI_HEADLINE,
        "picture": chibi_picture(),
        "text": [
            {"label": "What was done",
             "text": "Drew three chibi Hikers on the simple Hiker's body and "
                     "set them beside Simple Shine, each in three looks at 8x "
                     "and 1x."},
            {"label": "What was found",
             "text": " ".join(CHIBI_LINES)},
            {"label": "Why it matters to this project",
             "text": "The character is tiny and cute. A "
                     "body that is mostly head with low wide eyes and blush "
                     "is the chibi shape, and small feet or hands give it a "
                     "body without spending face pixels."},
        ],
        "lines": cites["chibi"],
    })
    out.append({
        "id": "q-choice", "part": "question",
        "headline": "Which character should Compass use on the review pages?",
        "picture": choice_picture(),
        "choices": [VARIANTS[key]["short"]
                    for key in ALL_ORDER + SIMPLE_ORDER + CHIBI_ORDER] + [
                        "None"],
        "recommended": CHIBI_RECOMMENDED,
        "text": ["Hub keeps its face clear at the smallest size, because the "
                 "needle sits behind the face and a bare point shows around "
                 "it.",
                 "Walker is the closest to a mascot with arms and feet; its "
                 "face is the smallest of the four designs.",
                 FACE_NOTE,
                 SIMPLE_CHOICE_NOTE,
                 CHIBI_CHOICE_NOTE,
                 "Pick one, or say none and tell me what to change."],
        "lines": cites["choice"],
    })
    return out


def _git(*args):
    done = subprocess.run(["git", *args], cwd=str(REPO), capture_output=True,
                          timeout=60)
    return done.stdout.decode("utf-8", errors="replace").strip()


def write_record():
    VAULT_DIR.mkdir(parents=True, exist_ok=True)
    text, _ = record_text(commit=_git("rev-parse", "--short", "HEAD"),
                          branch=_git("branch", "--show-current"))
    RECORD.write_bytes((text + "\n").encode("utf-8"))


def write_cards():
    SCRATCH.mkdir(parents=True, exist_ok=True)
    listing = SCRATCH / "cards.json"
    listing.write_text(json.dumps({
        "record": RECORD.relative_to(REPO).as_posix(),
        "title": "Compass character",
        "cards": cards(read_cites())}), encoding="utf-8")
    return listing


def _compass(*args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["CLAUDE_PROJECT_DIR"] = str(REPO)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run([sys.executable, str(COMPASS), *args],
                          cwd=str(REPO), env=env, capture_output=True,
                          timeout=300)


def build_page(since=None):
    """Build the review page from the committed record, then check it. With
    `since`, the page lists what changed since that commit."""
    args = ["deck", "build", str(write_cards())]
    if since:
        args += ["--since", since]
    built = _compass(*args)
    out = built.stdout.decode("utf-8", errors="replace")
    if built.returncode != 0:
        raise RuntimeError("deck build failed:\n%s%s" % (
            out, built.stderr.decode("utf-8", errors="replace")))
    checked = _compass("deck", "check", str(PAGE))
    return out + checked.stdout.decode("utf-8", errors="replace"), \
        checked.returncode


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    command = argv[0] if argv else ""
    if command == "record":
        write_record()
        print(RECORD)
    elif command == "cards":
        print(write_cards())
    elif command == "build" and (len(argv) == 1 or (
            len(argv) == 3 and argv[1] == "--since")):
        out, code = build_page(argv[2] if len(argv) == 3 else None)
        print(out)
        return code
    elif command == "preview" and len(argv) == 2:
        Path(argv[1]).write_text(preview_page(), encoding="utf-8")
        print(argv[1])
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
