"""Pixel-art Compass character: design variants on a 16x16 grid.

Each variant is a compass with a face and a needle, drawn pixel by pixel into
a square grid of palette letters ('.' is clear), 16 by 16 unless the design
sets its own size. The four designs are Pocket, Hiker, Hub and Walker; the
Hiker also comes with four other faces, as a simple Hiker with five faces and
as a chibi Hiker with three bodies. Ten more designs each have their own
outline: Explorer, Sprout, Watch, Pin, Retro, Rose, Slime, Lantern, Scout and
Chibi 32, which is drawn on a 32 by 32 grid. Ten compass roses in the style
of maps and nautical charts come first: Classic, Eight Winds, Mariner,
Fleur, Bearing, Antique, Brass, Map App, Little Rose and Rose Face. In most
of them the whole rose turns in place of the needle. Ten characters made
from those roses come before them: Cardinal, Navigator, Skipper, Fleur,
Bezel, Sage, Brassy, Dot, Twirl and Zephyr. First of all come the ten
roses unchanged with a face of their own each: Sunny, Professor, Captain,
Princess, Grumpy, Grandpa, Baron, Pixel, Zippy and Sleepy. Ahead of those
come four designs of Pixel with its eyes outside the dial (Pixel Peek,
Pixel Stalks, Pixel Wide and Pixel Buddy) and four rubber-hose cartoon
characters, compass heads on bendy arms and legs: Toon Pixel, Toon Sunny,
Toon Professor and Toon Captain. First on the page come eight small
buddies of the Pixel Buddy family, each wearing a Map App disc on its belly:
Bean, Ball, Pear, Sprinter, Brick and Beeper on a 32 by 32 grid, Peanut and
Mochi on a 16 by 16 grid. A variant has three looks:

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
from typing import NamedTuple
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMPASS = REPO / "plugin" / "cli" / "compass"
VAULT_DIR = Path(os.environ.get("COMPASS_CHARACTER_DIR")
                 or REPO / "bench" / "compass-character" / "page")
RECORD = VAULT_DIR / "compass-character.md"
PAGE = VAULT_DIR / "compass-character.html"
SCRATCH = REPO / ".compass" / "tmp" / "compass-character"
TODAY = "2026-12-19"
UPDATED = "2026-12-20"

GRID = 16
LOOKS = ("working", "done", "waiting")
LOOK_NAMES = {"working": "working", "done": "done", "waiting": "waiting on you"}
LOOK_HEADING = {"working": 90, "done": 0, "waiting": 30}
SPIN_HEADINGS = [15 * i for i in range(24)]
SPIN_SECONDS = 1.2
WOBBLE_HEADINGS = [0, 30, -30, 15, -15, 0, 0, 0]
WOBBLE_SECONDS = 1.6
# The blink of a corner mark: its opacity values and the seconds they take.
MARK_BLINK = {"done": ([1, 1, 1, 0], 1.6), "waiting": ([1, 0], 0.8)}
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
    "k": "#e3c78f",   # khaki hat and bedroll
    "K": "#b08d52",   # khaki shade
    "h": "#7a5230",   # leather band and backpack
    "s": "#7fe3cf",   # teal slime
    "S": "#3aa596",   # teal slime shade
    "1": "#0f380f",   # handheld green, darkest
    "2": "#306230",   # handheld green, dark
    "3": "#8bac0f",   # handheld green, light
    "4": "#c4d97a",   # handheld green, lightest
    "i": "#4f79a8",   # chart blue ink
    "m": "#e4ecf5",   # chart pale point
    "x": "#9aa5b4",   # flat map grey
    "P": "#ead9b0",   # parchment
    "q": "#a07a45",   # sepia
    "Q": "#4a3520",   # brown ink
    "R": "#b0533c",   # faded map red
    "a": "#d6a945",   # brass
    "A": "#9a7228",   # brass shade
    "E": "#5a4214",   # engraved line
    "H": "#f6e4a8",   # polished brass
    "u": "#3d5fa8",   # blued steel
}

# The dark page of the review pages (plugin/cli/deck_template.html).
PAGE_COLOURS = {"bg": "#12161c", "surface": "#1b212a", "surface2": "#252e3a",
                "fg": "#f1f4f8", "muted": "#b9c3d0", "border": "#46546a",
                "accent": "#82c4ff"}


class Canvas:
    """A square grid of palette letters, 16 by 16 unless `size` says
    otherwise."""

    def __init__(self, size=GRID):
        self.size = size
        self.rows = [["."] * size for _ in range(size)]

    def get(self, x, y):
        return self.rows[y][x]

    def put(self, points, char):
        for x, y in points:
            if 0 <= x < self.size and 0 <= y < self.size:
                self.rows[y][x] = char

    def put_clear(self, points, char):
        """Put a letter only on pixels nothing else has drawn."""
        for x, y in points:
            if (0 <= x < self.size and 0 <= y < self.size
                    and self.rows[y][x] == "."):
                self.rows[y][x] = char

    def fill(self, x0, y0, x1, y1, char):
        self.put([(x, y) for y in range(y0, y1 + 1)
                  for x in range(x0, x1 + 1)], char)

    def cells(self):
        return [(x, y) for y in range(self.size) for x in range(self.size)]

    def disk(self, cx, cy, radius, char):
        self.put([(x, y) for x, y in self.cells()
                  if math.hypot(x + 0.5 - cx, y + 0.5 - cy) <= radius], char)

    def ellipse(self, cx, cy, rx, ry, char):
        self.put([(x, y) for x, y in self.cells()
                  if ((x + 0.5 - cx) / rx) ** 2 + ((y + 0.5 - cy) / ry) ** 2
                  <= 1], char)

    def painted(self):
        return {(x, y) for x, y in self.cells() if self.rows[y][x] != "."}

    def outline(self, char):
        """Recolour every drawn pixel that touches a clear pixel or the edge
        of the grid."""
        drawn = self.painted()
        self.put([(x, y) for x, y in drawn
                  if any((x + dx, y + dy) not in drawn
                         for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)))],
                 char)

    def shade(self, cx, cy, inner, outer, char, bias=2.6):
        """Colour the lower right of a ring between two radii."""
        self.put([(x, y) for x, y in self.cells()
                  if inner < math.hypot(x + 0.5 - cx, y + 0.5 - cy) <= outer
                  and (x + 0.5 - cx) + (y + 0.5 - cy) > bias],
                 char)

    def lines(self):
        return ["".join(row) for row in self.rows]


@lru_cache(maxsize=None)
def needle_pixels(heading, fwd, back, half_width=0.55, hub=(HUB, HUB),
                  size=GRID):
    """The needle for a heading as two pixel sets, (tip, tail).

    The needle is sampled along its length from `hub`, (8, 8) unless given.
    Its width tapers from `half_width` toward the point and never drops below
    0.3, so a needle pointing north from a hub on a grid line is two pixels
    wide at every row."""
    angle = math.radians(heading)
    dx, dy = math.sin(angle), -math.cos(angle)
    px, py = math.cos(angle), math.sin(angle)

    def side(length, sign):
        pixels, reach = set(), 0.0
        while reach <= length:
            width = max(0.3, half_width * (1 - 0.6 * reach / length))
            for step in range(-4, 5):
                across = width * step / 4
                x = hub[0] + sign * reach * dx + across * px
                y = hub[1] + sign * reach * dy + across * py
                pixels.add((math.floor(x + 1e-9), math.floor(y + 1e-9)))
            reach += 0.2
        return frozenset(p for p in pixels
                         if 0 <= p[0] < size and 0 <= p[1] < size)

    return side(fwd, 1), side(back, -1)


def eyes_arc(left, right, y):
    """Two closed-eye arcs (^ ^) whose peaks sit on row `y`."""
    points = []
    for x in (left, right):
        points += [(x - 1, y + 1), (x, y), (x + 1, y + 1)]
    return points


def corner_marks(look, size=GRID):
    """The corner mark of a look: a sparkle in the top left when done, an
    exclamation mark in the top right when waiting. Returned as the pixels it
    covers; on a grid larger than 16 each pixel grows to a square block."""
    if look == "done":
        base = [(1, 1), (0, 2), (1, 2), (2, 2), (1, 3)]
    elif look == "waiting":
        base = [(14, 0), (15, 0), (14, 1), (15, 1), (14, 2), (15, 2),
                (14, 4), (15, 4)]
    else:
        return []
    k = size // GRID
    return [(x * k + i, y * k + j) for x, y in base
            for j in range(k) for i in range(k)]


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


# ----- more designs: each one its own silhouette, most of them chibi

def _blink_face(look, face, ink, left, right, top, mouth_y, blush=None,
                width=2):
    """A small face shared by several designs: two eyes `width` wide and two
    tall with their top row on `top`, a mouth on `mouth_y`, an optional blush
    pixel under each eye. Done closes the eyes into ^ ^ and smiles; waiting
    lifts a brow over each eye and opens the mouth."""
    if look == "done":
        face.put(eyes_arc(left + width // 2, right + width // 2 - 1 + (
            width % 2), top), ink)
        face.put([(6, mouth_y), (7, mouth_y + 1), (8, mouth_y + 1),
                  (9, mouth_y)], ink)
    else:
        face.fill(left, top, left + width - 1, top + 1, ink)
        face.fill(right, top, right + width - 1, top + 1, ink)
        if look == "working":
            face.put([(7, mouth_y), (8, mouth_y)], ink)
        else:
            face.put([(left, top - 2), (left + width - 1, top - 2),
                      (right, top - 2), (right + width - 1, top - 2)], ink)
            face.fill(7, mouth_y, 8, mouth_y + 1, ink)
    if blush:
        face.put(blush, "p")


def _with_face(layers, face):
    """Copy the face onto the over layer and keep it as its own layer."""
    for x, y in face.painted():
        layers["over"].rows[y][x] = face.get(x, y)
    layers["face"] = face
    return layers


def _explorer(look):
    """A small blue compass in a khaki explorer hat with a leather band; the
    hat tips back while it waits."""
    under, over, face = Canvas(), Canvas(), Canvas()
    under.disk(8, 10, 5.4, "b")
    under.disk(8, 10, 4.4, "d")
    if look == "waiting":
        over.put([(x, 4) for x in range(1, 8)] +
                 [(x, 5) for x in range(8, 15)], "k")
        over.put([(1, 4), (14, 5)], "K")
        over.fill(3, 1, 9, 2, "k")
        over.put([(x, 3) for x in range(3, 10)], "h")
        over.put([(4, 0), (5, 0), (6, 0), (7, 0), (8, 0)], "k")
        over.put([(9, 1), (9, 2)], "K")
    else:
        over.put([(x, 5) for x in range(1, 15)], "k")
        over.put([(1, 5), (14, 5)], "K")
        over.fill(4, 2, 11, 3, "k")
        over.put([(x, 4) for x in range(4, 12)], "h")
        over.put([(x, 1) for x in range(5, 11)], "k")
        over.put([(11, 2), (11, 3), (10, 1)], "K")
    _blink_face(look, face, "w", 4, 10, 8, 12, blush=[(4, 11), (11, 11)])
    return _with_face({"under": under, "over": over, "fwd": 3.0,
                       "back": 1.6, "tail": "b", "hub": (8.0, 10.0)}, face)


def _sprout(look):
    """A round violet mascot whose body is the dial; the needle is an antenna
    on top of its head that spins, points up and sways behind the head."""
    over, face = Canvas(), Canvas()
    over.disk(8, 9.6, 6.1, "o")
    over.disk(8, 9.6, 5.3, "v")
    over.shade(8, 9.6, 3.6, 5.3, "V", bias=2.2)
    over.ellipse(8, 12.2, 3.2, 2.0, "l")
    over.put([(7, 3), (8, 3)], "V")
    _blink_face(look, face, "o", 5, 9, 8, 11, blush=[(3, 10), (12, 10)])
    if look != "done":
        face.put([(5, 8), (9, 8)], "w")
    return _with_face({"under": Canvas(), "over": over, "fwd": 2.9,
                       "back": 1.0, "tail": "V", "hub": (8.0, 3.0),
                       "half_width": 0.45}, face)


def _watch(look):
    """A gold pocket watch with a bow and chain on top and a lid hinged on the
    left: the lid stands ajar while it works or waits and swings wide open
    when it is done. The needle is the watch hand."""
    under, over, face = Canvas(), Canvas(), Canvas()
    under.disk(10, 9, 5.5, "o")
    under.disk(10, 9, 4.8, "y")
    under.shade(10, 9, 3.8, 4.8, "Y", bias=1.8)
    under.disk(10, 9, 3.8, "c")
    under.put([(9, 5), (10, 5)], "r")
    under.put([(9, 2), (10, 2)], "Y")
    under.put([(9, 0), (10, 0), (8, 1), (11, 1)], "y")
    under.put([(7, 1), (6, 2), (5, 2), (4, 3)], "Y")
    if look == "done":
        under.ellipse(2.4, 9, 2.4, 4.8, "o")
        under.ellipse(2.4, 9, 1.6, 4.0, "y")
        under.ellipse(2.4, 9.6, 0.9, 3.0, "Y")
    else:
        under.ellipse(4.0, 9, 1.0, 4.4, "o")
        under.put([(4, 7), (4, 8), (4, 9), (4, 10)], "Y")
    _blink_face(look, face, "o", 7, 12, 7, 12, width=1,
                blush=[(7, 10), (12, 10)])
    return _with_face({"under": under, "over": over, "fwd": 3.0,
                       "back": 1.6, "tail": "z", "hub": (10.0, 9.0)}, face)


def _pin(look):
    """A flat icon in two colours: a blue map pin with a white needle, white
    eyes and a white mouth, and corner marks in the same blue."""
    under, over = Canvas(), Canvas()
    under.disk(8, 7.5, 6.2, "b")
    for y, (x0, x1) in zip(range(12, 16), ((4, 11), (5, 10), (6, 9), (7, 8))):
        under.fill(x0, y, x1, y, "b")
    if look == "done":
        over.put(eyes_arc(4, 11, 5), "w")
        over.put([(5, 9), (6, 10), (7, 10), (8, 10), (9, 10), (10, 9)], "w")
    else:
        over.fill(4, 5, 4, 6, "w")
        over.fill(11, 5, 11, 6, "w")
        over.put([(7, 10), (8, 10)], "w")
        if look == "waiting":
            over.put([(3, 3), (4, 3), (11, 3), (12, 3)], "w")
            over.put([(7, 11), (8, 11)], "w")
    over.fill(7, 7, 8, 7, "w")
    return {"under": under, "over": over, "fwd": 4.2, "back": 2.0,
            "tail": "b", "tip": "w", "mark": "b", "hub": (8.0, 7.5)}


def _retro(look):
    """A handheld game in four greens: a rounded box with one big rounded
    corner, a light screen that holds the dial and the face, two buttons, a
    pad and two small feet."""
    under, face = Canvas(), Canvas()
    under.fill(4, 1, 11, 1, "1")
    under.fill(3, 2, 12, 2, "1")
    under.fill(2, 3, 13, 12, "1")
    under.fill(3, 13, 11, 13, "1")
    under.fill(4, 14, 10, 14, "1")
    under.fill(3, 3, 12, 12, "3")
    under.fill(4, 13, 10, 13, "3")
    under.put([(12, 12), (11, 13)], "1")
    under.fill(3, 10, 12, 10, "1")
    under.fill(3, 3, 12, 9, "4")
    under.fill(4, 2, 11, 2, "4")
    under.put([(12, y) for y in range(3, 10)] + [(x, 9) for x in range(4, 12)],
              "3")
    under.put([(4, 12), (5, 11), (5, 12), (6, 12), (5, 13)], "2")
    under.put([(9, 12), (11, 11)], "2")
    under.put([(5, 15), (6, 15), (9, 15), (10, 15)], "1")
    _blink_face(look, face, "1", 4, 10, 4, 8)
    return _with_face({"under": under, "over": Canvas(), "fwd": 2.4,
                       "back": 1.2, "tail": "3", "tip": "2", "mark": "3",
                       "hub": (8.0, 6.0)}, face)


def _rose(look):
    """A wind rose: an eight point gold star with a red north point and a
    cream face in the middle."""
    under, face = Canvas(), Canvas()
    for x0, x1, y in ((7, 8, 0), (7, 8, 1), (6, 9, 2), (6, 9, 3)):
        under.fill(x0, y, x1, y, "y")
        under.fill(x0, 15 - y, x1, 15 - y, "y")
        under.fill(y, x0, y, x1, "y")
        under.fill(15 - y, x0, 15 - y, x1, "y")
    under.put([(7, 0), (7, 1), (6, 2), (6, 3)], "r")
    under.put([(8, 0), (8, 1), (9, 2), (9, 3)], "n")
    under.put([(8, 15), (8, 14), (9, 13), (9, 12), (15, 8), (14, 8),
               (13, 9), (12, 9)], "Y")
    for x, y in ((3, 3), (4, 4), (12, 3), (11, 4), (3, 12), (4, 11),
                 (12, 12), (11, 11)):
        under.put([(x, y)], "Y" if x > 7 else "y")
    under.disk(8, 8, 4.4, "o")
    under.disk(8, 8, 3.6, "c")
    _blink_face(look, face, "o", 5, 10, 7, 10, width=1)
    return _with_face({"under": under, "over": Canvas(), "fwd": 2.4,
                       "back": 1.4, "tail": "z"}, face)


def _slime(look):
    """A teal slime blob with a little compass core inside it: the needle
    turns in its belly under a face set high on the dome."""
    under, over, face = Canvas(), Canvas(), Canvas()
    under.put([(x, y) for x, y in under.cells()
               if y <= 15 and ((x + 0.5 - 8) / 7.4) ** 2
               + ((y + 0.5 - 15.8) / 11.8) ** 2 <= 1], "s")
    under.outline("S")
    under.put([(4, 7), (4, 8), (5, 6)], "w")
    under.disk(8, 12, 2.6, "S")
    under.disk(8, 12, 1.9, "e")
    _blink_face(look, face, "o", 5, 9, 6, 8, blush=[(4, 9), (11, 9)])
    if look == "done":
        face.put([(6, 8), (7, 9), (8, 9), (9, 8)], ".")
        face.put([(7, 9), (8, 9)], "o")
    elif look == "waiting":
        face.put([(7, 9), (8, 9)], ".")
    return _with_face({"under": under, "over": over, "fwd": 2.2,
                       "back": 1.2, "tail": "s", "hub": (8.0, 12.0)}, face)


def _lantern(look):
    """A lantern with a handle, a cap, glass sides and a base, and the dial
    behind the glass; the glass lights up gold when it is done."""
    under, face = Canvas(), Canvas()
    glass = "y" if look == "done" else "c"
    under.put([(6, 0), (7, 0), (8, 0), (9, 0), (5, 1), (10, 1)], "z")
    under.fill(5, 2, 10, 2, "o")
    under.fill(4, 3, 11, 3, "z")
    under.fill(3, 4, 12, 12, "o")
    under.fill(4, 5, 11, 11, glass)
    under.put([(7, 4), (8, 4), (7, 12), (8, 12)], "z")
    under.fill(4, 13, 11, 13, "z")
    under.fill(3, 14, 12, 14, "o")
    if look == "done":
        under.put([(1, 7), (1, 9), (14, 7), (14, 9), (2, 12), (13, 12)], "y")
    _blink_face(look, face, "o", 5, 10, 7, 10, width=1,
                blush=[(4, 9), (11, 9)])
    return _with_face({"under": under, "over": Canvas(), "fwd": 2.6,
                       "back": 1.6, "tail": "z", "hub": (8.0, 8.5)}, face)


def _scout(look):
    """A green scout compass with a brown backpack showing on both sides, a
    rolled khaki bedroll on top and small feet."""
    under, face = Canvas(), Canvas()
    under.fill(0, 5, 15, 12, "h")
    under.fill(0, 6, 0, 11, "o")
    under.fill(15, 6, 15, 11, "o")
    under.put([(0, 5), (15, 5), (0, 12), (15, 12)], ".")
    under.fill(4, 0, 11, 1, "k")
    under.put([(4, 0), (4, 1), (11, 0), (11, 1)], "K")
    under.put([(5, 1), (10, 1)], "h")
    under.disk(8, 8, 6.1, "o")
    under.disk(8, 8, 5.4, "g")
    under.shade(8, 8, 4.4, 5.4, "G")
    under.disk(8, 8, 4.4, "e")
    under.put([(5, 14), (6, 14), (9, 14), (10, 14)], "G")
    under.put([(4, 15), (5, 15), (6, 15), (9, 15), (10, 15), (11, 15)], "h")
    under.put([(3, 4), (12, 4), (3, 12), (12, 12)], "h")
    _blink_face(look, face, "w", 4, 10, 6, 11, blush=[(4, 9), (11, 9)])
    return _with_face({"under": under, "over": Canvas(), "fwd": 3.0,
                       "back": 1.6, "tail": "g"}, face)


BIG = 32


def _chibi_big(look):
    """The chibi Hiker drawn on a 32 by 32 grid: an outlined blue ring with a
    shade and a red north mark, big eyes with a two by two shine, a three
    pixel blush under each eye, a tiny mouth and two round feet."""
    under, face = Canvas(BIG), Canvas(BIG)
    under.ellipse(11.5, 29, 3.6, 2.4, "o")
    under.ellipse(20.5, 29, 3.6, 2.4, "o")
    under.ellipse(11.5, 29, 2.6, 1.4, "B")
    under.ellipse(20.5, 29, 2.6, 1.4, "B")
    under.disk(16, 15, 13.4, "o")
    under.disk(16, 15, 12.4, "b")
    under.shade(16, 15, 10.6, 12.4, "B", bias=5.0)
    under.disk(16, 15, 10.6, "d")
    under.fill(15, 3, 16, 4, "r")
    if look == "done":
        for left in (6, 22):
            face.put([(left, 18), (left + 1, 17), (left + 2, 16),
                      (left + 3, 17), (left + 4, 18)], "w")
            face.put([(left + 1, 18), (left + 3, 18)], "w")
        face.put([(13, 22), (14, 23), (15, 23), (16, 23), (17, 23),
                  (18, 22)], "w")
    else:
        for left in (6, 22):
            face.fill(left, 15, left + 3, 19, "w")
            face.fill(left, 15, left + 1, 16, "b")
            face.put([(left + 3, 19)], "B")
        if look == "working":
            face.fill(15, 22, 16, 22, "w")
        else:
            face.put([(6, 13), (7, 12), (8, 12), (9, 11),
                      (22, 11), (23, 12), (24, 12), (25, 13)], "w")
            face.fill(15, 22, 16, 24, "w")
    face.fill(6, 21, 8, 21, "p")
    face.fill(23, 21, 25, 21, "p")
    over = Canvas(BIG)
    layers = _with_face({"under": under, "over": over, "fwd": 5.6,
                         "back": 3.2, "tail": "b", "size": BIG,
                         "hub": (16.0, 15.0), "half_width": 1.1}, face)
    over.fill(15, 14, 16, 15, "w")
    return layers


# ----- compass roses: the rose of a map or a nautical chart. In most of them
# the whole rose turns; in Eight Winds and Brass a needle turns over a fixed
# rose. A turning rose is a `turn` layer: the rose's pixels for a heading.

def _polar(cx, cy, angle, radius):
    """The point `radius` from (cx, cy) at `angle` degrees, 0 north and 90
    east."""
    a = math.radians(angle)
    return cx + radius * math.sin(a), cy - radius * math.cos(a)


def _fill_polygon(canvas, points, char):
    """Fill every pixel whose centre lies inside the polygon (even-odd)."""
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    for y in range(max(0, int(min(ys)) - 1),
                   min(canvas.size, int(max(ys)) + 2)):
        for x in range(max(0, int(min(xs)) - 1),
                       min(canvas.size, int(max(xs)) + 2)):
            px, py, inside = x + 0.5, y + 0.5, False
            for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1]):
                if (y0 > py) != (y1 > py) and px < x0 + (py - y0) * (
                        x1 - x0) / (y1 - y0):
                    inside = not inside
            if inside:
                canvas.rows[y][x] = char


def _rose_points(canvas, cx, cy, heading, points):
    """Draw star points from (cx, cy). Each point is (angle, length, shoulder
    radius, spread in degrees, left letter, right letter): a kite split along
    its axis into a left and a right half, so the rose reads two-tone."""
    for angle, length, shoulder, spread, left, right in points:
        a = angle + heading
        tip = _polar(cx, cy, a, length)
        _fill_polygon(canvas, [(cx, cy), _polar(cx, cy, a - spread, shoulder),
                               tip], left)
        _fill_polygon(canvas, [(cx, cy), tip,
                               _polar(cx, cy, a + spread, shoulder)], right)


def _star(cardinal, intercardinal=None, secondary=None,
          spreads=(45, 45, 22.5)):
    """Point lists for a rose: four cardinal points, then optionally four
    intercardinal and eight secondary ones, each a (length, shoulder, left,
    right) tuple; the cardinal tuple also holds the north pair of letters.
    `spreads` gives the angle from each kind of point to its shoulders.
    Shorter points come first so the longer ones draw over them."""
    out = []
    if secondary:
        length, shoulder, left, right = secondary
        out += [(22.5 + 45 * i, length, shoulder, spreads[2], left, right)
                for i in range(8)]
    if intercardinal:
        length, shoulder, left, right = intercardinal
        out += [(45 + 90 * i, length, shoulder, spreads[1], left, right)
                for i in range(4)]
    length, shoulder, left, right, north_left, north_right = cardinal
    out += [(90 * i, length, shoulder, spreads[0],
             north_left if i == 0 else left, north_right if i == 0 else right)
            for i in range(4)]
    return out


def _ring(canvas, cx, cy, inner, outer, char):
    canvas.put([(x, y) for x, y in canvas.cells()
                if inner < math.hypot(x + 0.5 - cx, y + 0.5 - cy) <= outer],
               char)


def _ray(canvas, cx, cy, angle, inner, outer, char):
    """A radial line from `inner` to `outer`, sampled finely."""
    steps = int((outer - inner) * 8) + 1
    canvas.put({tuple(int(math.floor(v)) for v in _polar(
        cx, cy, angle, inner + (outer - inner) * i / steps))
        for i in range(steps + 1)}, char)


def _outline_of(points, char, canvas):
    """Draw the pixels of `points` that touch a pixel outside them."""
    canvas.put([(x, y) for x, y in points
                if any((x + dx, y + dy) not in points
                       for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)))],
               char)


GLYPHS = {
    "N": ["X..X", "XX.X", "X.XX", "X..X", "X..X"],
    "E": ["XXX", "X..", "XX.", "X..", "XXX"],
    "S": [".XX", "X..", ".X.", "..X", "XX."],
    "W": ["X...X", "X...X", "X.X.X", "X.X.X", ".X.X."],
}


def _letter(canvas, glyph, left, top, char):
    canvas.put([(left + i, top + j) for j, row in enumerate(GLYPHS[glyph])
                for i, mark in enumerate(row) if mark == "X"], char)


def _glint(canvas, cx, cy, char="w"):
    """A small plus-shaped glint centred on (cx, cy)."""
    canvas.put([(cx, cy - 1), (cx - 1, cy), (cx, cy), (cx + 1, cy),
                (cx, cy + 1)], char)


def _turning(draw_rose, size=BIG):
    """A `turn` layer: the rose drawn by `draw_rose(canvas, heading)` as rows
    of palette letters, cached for each heading."""
    @lru_cache(maxsize=None)
    def turn(heading):
        canvas = Canvas(size)
        draw_rose(canvas, heading)
        return tuple(canvas.lines())
    return turn


def _north_cue(look, done_char, wait_char, rest_char):
    """The colour of a design's north cue: lit when done, alarmed while it
    waits, plain while it works."""
    return {"done": done_char, "waiting": wait_char}.get(look, rest_char)


C = 16.0   # the centre of a 32 by 32 rose, on the grid lines between pixels


@_turning
def _classic_rose(canvas, heading):
    _rose_points(canvas, C, C, heading, _star((11.5, 4.2, "m", "i", "r", "n")))


def _rose_classic(look):
    """A classic four point rose: two-tone points that turn under the letters
    N, E, S and W; done lights the N gold and puts a glint by the north
    point, waiting turns the N red."""
    over = Canvas(BIG)
    _letter(over, "N", 14, 0, _north_cue(look, "y", "n", "w"))
    _letter(over, "E", 28, 14, "w")
    _letter(over, "S", 15, 27, "w")
    _letter(over, "W", 0, 14, "w")
    over.disk(C, C, 1.6, "y")
    if look == "done":
        _glint(over, 19, 6)
    return {"under": Canvas(BIG), "over": over, "turn": _classic_rose,
            "size": BIG, "hub": (C, C)}


def _rose_eight(look):
    """Eight Winds: a fixed eight point chart rose, long white and slate
    cardinal points and short gold intercardinal points inside a thin gold
    ring, with a slim red needle turning over it; done gilds the north
    point."""
    under, over = Canvas(BIG), Canvas(BIG)
    _ring(under, C, C, 8.8, 10.0, "Y")
    north = _north_cue(look, "y", "r", "w")
    _rose_points(under, C, C, 0, _star((13.0, 4.0, "w", "z", north, "z"),
                                       (8.6, 3.2, "y", "Y")))
    over.disk(C, C, 1.8, "i")
    over.disk(C, C, 0.9, "y")
    if look == "done":
        _glint(over, 19, 3)
    return {"under": under, "over": over, "size": BIG, "hub": (C, C),
            "fwd": 10.5, "back": 7.0, "half_width": 0.9, "tail": "w"}


@_turning
def _mariner_rose(canvas, heading):
    _rose_points(canvas, C, C, heading, _star(
        (12.4, 4.4, "m", "i", "r", "n"), (9.6, 3.8, "m", "i"),
        (7.6, 3.2, "c", "z"), spreads=(22.5, 22.5, 11.25)))


def _rose_mariner(look):
    """Mariner: a sixteen point nautical chart rose with light and dark
    halves inside a navy ring; the whole rose turns, and a marker on the ring
    lights gold when done and red while it waits."""
    under, over = Canvas(BIG), Canvas(BIG)
    _ring(under, C, C, 12.5, 13.6, "i")
    marker = _north_cue(look, "y", "n", "m")
    over.put([(14, 0), (15, 0), (16, 0), (17, 0), (15, 1), (16, 1)], marker)
    over.disk(C, C, 1.4, "w")
    if look == "done":
        _glint(over, 19, 4)
    return {"under": under, "over": over, "turn": _mariner_rose,
            "size": BIG, "hub": (C, C)}


def _fleur(canvas, heading, char, shade):
    """A fleur-de-lis on the north arm of a rose turned to `heading`: a tall
    centre petal, two curled side petals and a band."""
    a = math.radians(heading)
    along, across = (math.sin(a), -math.cos(a)), (math.cos(a), math.sin(a))

    def at(u, v):
        return (C + u * along[0] + v * across[0], C + u * along[1]
                + v * across[1])

    _fill_polygon(canvas, [at(6.0, 0), at(10.2, -2.2), at(14.4, 0)], char)
    _fill_polygon(canvas, [at(6.0, 0), at(14.4, 0), at(10.2, 2.2)], shade)
    for side in (-1, 1):
        _fill_polygon(canvas, [at(7.0, side * 1.4), at(10.2, side * 5.4),
                               at(12.6, side * 4.0), at(9.6, side * 2.0)],
                      char if side < 0 else shade)
    _fill_polygon(canvas, [at(6.2, -3.4), at(6.2, 3.4), at(7.8, 3.4),
                           at(7.8, -3.4)], shade)


@_turning
def _fleur_rose(canvas, heading):
    _rose_points(canvas, C, C, heading,
                 _star((12.0, 3.8, "y", "Y", "y", "Y"), (8.4, 3.0, "m", "i")))
    _fill_polygon(canvas, [_polar(C, C, heading - 40, 3.2),
                           _polar(C, C, heading, 6.0),
                           _polar(C, C, heading + 40, 3.2)], "Y")
    _fleur(canvas, heading, "n", "r")


def _rose_fleur(look):
    """Fleur: an eight point gold rose whose north arm is a red
    fleur-de-lis; the rose turns, and done puts a glint by the fleur."""
    over = Canvas(BIG)
    over.disk(C, C, 2.4, "i")
    over.disk(C, C, 1.4, _north_cue(look, "y", "n", "c"))
    if look == "done":
        _glint(over, 20, 3)
    return {"under": Canvas(BIG), "over": over, "turn": _fleur_rose,
            "size": BIG, "hub": (C, C)}


@_turning
def _bearing_ring(canvas, heading):
    _ring(canvas, C, C, 11.2, 13.6, "i")
    for i in range(24):
        angle = heading + 15 * i
        if i == 0:
            _ray(canvas, C, C, angle, 10.8, 13.4, "n")
        elif i % 6 == 0:
            _ray(canvas, C, C, angle, 11.2, 13.4, "w")
        else:
            _ray(canvas, C, C, angle, 12.2, 13.4, "m")


def _rose_bearing(look):
    """Bearing: a small four point rose inside a navy ring with degree ticks
    every 15 degrees; the ring turns like a bezel until its red north tick
    meets the fixed marker on top, which lights gold when done."""
    under, over = Canvas(BIG), Canvas(BIG)
    _rose_points(under, C, C, 0, _star((8.6, 3.0, "m", "i", "r", "n"),
                                       (5.0, 2.2, "c", "z")))
    marker = _north_cue(look, "y", "n", "m")
    over.put([(14, 0), (15, 0), (16, 0), (17, 0), (15, 1), (16, 1)], marker)
    over.disk(C, C, 1.4, "y")
    if look == "done":
        _glint(over, 19, 1)
    return {"under": under, "over": over, "turn": _bearing_ring,
            "size": BIG, "hub": (C, C)}


# The radius of the parchment's edge every 30 degrees from north.
TORN_EDGE = (13.6, 12.4, 13.8, 11.8, 13.6, 12.2, 13.8, 11.6, 13.6, 12.0, 13.8,
             12.4)


@_turning
def _antique_rose(canvas, heading):
    _rose_points(canvas, C, C, heading, _star(
        (11.8, 3.8, "q", "Q", "R", "Q"), (8.0, 3.0, "q", "Q")))
    for i in range(8):
        _ray(canvas, C, C, heading + 22.5 + 45 * i, 3.0, 6.0, "q")


def _rose_antique(look):
    """Antique: an old map rose in sepia and brown ink on a piece of
    parchment with a torn edge, with a faded red north point; the rose
    turns, and done warms the torn edge to the red of the north point."""
    under, over = Canvas(BIG), Canvas(BIG)
    _fill_polygon(under, [_polar(C, C, 30 * i, radius) for i, radius in
                          enumerate(TORN_EDGE)], "P")
    _outline_of(under.painted(), _north_cue(look, "R", "Q", "q"), under)
    _ring(under, C, C, 9.2, 9.7, "q")
    over.disk(C, C, 1.3, "Q")
    if look == "done":
        _glint(over, 19, 6, "R")
    return {"under": under, "over": over, "turn": _antique_rose,
            "size": BIG, "hub": (C, C), "mark": "P"}


def _rose_brass(look):
    """Brass: an engraved brass compass, a polished rim, an eight point rose
    cut into the face and ticks every 30 degrees, under a blued steel needle
    that turns; done puts a glint on the rim and the centre pin turns red
    while it waits."""
    under, over = Canvas(BIG), Canvas(BIG)
    under.disk(C, C, 13.4, "a")
    under.shade(C, C, 12.0, 13.4, "A", bias=4.0)
    under.put([(x, y) for x, y in under.cells()
               if 12.0 < math.hypot(x + 0.5 - C, y + 0.5 - C) <= 13.4
               and (x + 0.5 - C) + (y + 0.5 - C) < -9], "H")
    _ring(under, C, C, 11.4, 12.0, "E")
    for i in range(12):
        _ray(under, C, C, 30 * i, 9.6, 11.4, "E")
    rose = Canvas(BIG)
    _rose_points(rose, C, C, 0, _star((10.4, 3.2, "H", "A", "H", "A"),
                                      (7.0, 2.4, "H", "A")))
    for x, y in rose.painted():
        under.rows[y][x] = rose.get(x, y)
    _outline_of(rose.painted(), "E", under)
    over.disk(C, C, 1.8, "E")
    over.disk(C, C, 0.9, "n" if look == "waiting" else "H")
    if look == "done":
        _glint(over, 8, 7)
    return {"under": under, "over": over, "size": BIG, "hub": (C, C),
            "fwd": 10.0, "back": 6.5, "half_width": 1.0, "tip": "u",
            "tail": "E"}


def _draw_app_arrow(canvas, heading):
    cx = cy = 8.0
    left = _polar(cx, cy, heading - 90, 2.8)
    right = _polar(cx, cy, heading + 90, 2.8)
    _fill_polygon(canvas, [left, _polar(cx, cy, heading, 6.2), right], "n")
    _fill_polygon(canvas, [right, _polar(cx, cy, heading + 180, 6.2), left],
                  "x")


_app_arrow = _turning(_draw_app_arrow, GRID)


def _rose_app(look):
    """Map App: a flat map-app compass, a white disc with a red and grey
    arrow that turns; done rings the disc in blue, waiting in amber."""
    under = Canvas()
    under.disk(8, 8, 7.2, {"done": "b", "waiting": "y"}.get(look, "w"))
    under.disk(8, 8, 6.3, "w")
    return {"under": under, "over": Canvas(), "turn": _app_arrow}


def _draw_little_rose(canvas, heading):
    _rose_points(canvas, 8.0, 8.0, heading, _star(
        (7.4, 2.6, "m", "i", "r", "n"), (4.8, 2.0, "c", "z")))


_little_rose = _turning(_draw_little_rose, GRID)


def _rose_little(look):
    """Little Rose: an eight point two-tone rose drawn for 16 pixels, red to
    the north; the rose turns, done puts a glint by the north point and the
    gold centre turns red while it waits."""
    over = Canvas()
    over.fill(7, 7, 8, 8, "n" if look == "waiting" else "y")
    if look == "done":
        _glint(over, 11, 2)
    return {"under": Canvas(), "over": over, "turn": _little_rose}


@_turning
def _face_rose(canvas, heading):
    _rose_points(canvas, C, C, heading, _star(
        (13.0, 4.2, "y", "Y", "r", "n"), (8.8, 3.2, "b", "B")))


def _rose_face(look):
    """Rose Face: a gold and blue rose that turns behind a small cream disc
    with a quiet face; done closes the eyes into arcs and smiles."""
    over, face = Canvas(BIG), Canvas(BIG)
    over.disk(C, C, 4.6, "o")
    over.disk(C, C, 3.8, "c")
    if look == "done":
        face.put([(13, 15), (14, 14), (15, 15), (16, 15), (17, 14),
                  (18, 15)], "o")
        face.put([(14, 18), (15, 19), (16, 19), (17, 18)], "o")
    else:
        face.fill(14, 14, 14, 15, "o")
        face.fill(17, 14, 17, 15, "o")
        face.fill(15, 18, 16, 18 if look == "working" else 19, "o")
        if look == "waiting":
            face.put([(13, 12), (14, 12), (17, 12), (18, 12)], "o")
    face.put([(13, 17), (18, 17)], "p")
    return _with_face({"under": Canvas(BIG), "over": over, "turn": _face_rose,
                       "size": BIG, "hub": (C, C)}, face)


# ----- rose characters: each compass rose style as a character with a face,
# and limbs or a body built from the rose. Working looks focused and busy,
# done hops with a happy face, waiting looks at the viewer with lifted brows.

def _per_look(draw_part, size=BIG):
    """One cached turn layer for each look: `draw_part(canvas, heading,
    look)` draws the part that turns."""
    return {look: _turning(
        lambda canvas, heading, look=look: draw_part(canvas, heading, look),
        size) for look in LOOKS}


def _shifted(canvas, dy):
    """A copy of `canvas` moved `dy` rows up."""
    out = Canvas(canvas.size)
    out.put([(x, y - dy) for x, y in canvas.painted()], ".")
    for x, y in canvas.painted():
        if 0 <= y - dy < canvas.size:
            out.rows[y - dy][x] = canvas.get(x, y)
    return out


def _hop(layers, dy, shadow):
    """The layers of a done look that hops: everything moves `dy` rows up and
    a shadow `(x0, x1, y, letter)` stays on the ground below."""
    for key in ("under", "over", "face"):
        if key in layers:
            layers[key] = _shifted(layers[key], dy)
    hx, hy = layers.get("hub", (HUB, HUB))
    layers["hub"] = (hx, hy - dy)
    if "turn" in layers:
        base = layers["turn"]

        def turn(heading):
            rows = [list(row) for row in base(heading)]
            size = len(rows)
            return tuple("".join(rows[y + dy]) if y + dy < size else
                         "." * size for y in range(size))
        layers["turn"] = turn
    x0, x1, y, letter = shadow
    layers["under"].fill(x0, y, x1, y, letter)
    return layers


def _face(face, look, lx, rx, ey, my, ink="o", shine="w", blush="p"):
    """A character face on a 32 by 32 grid. The eyes are two pixels wide with
    their left columns at `lx` and `rx` and their top on row `ey`; the mouth
    sits on row `my` under the middle. Working: eyes half closed under brows
    that slant in, a flat mouth. Done: closed ^ ^ eyes and a wide smile.
    Waiting: tall eyes with a shine looking out, raised brows, an open
    mouth."""
    mx = (lx + rx + 1) // 2 - 1
    if look == "working":
        for x in (lx, rx):
            face.fill(x, ey + 1, x + 1, ey + 2, ink)
        face.put([(lx - 1, ey - 1), (lx, ey - 1), (lx + 1, ey),
                  (rx, ey), (rx + 1, ey - 1), (rx + 2, ey - 1)], ink)
        face.put([(mx, my), (mx + 1, my)], ink)
    elif look == "done":
        for x in (lx, rx):
            face.put([(x - 1, ey + 2), (x, ey + 1), (x + 1, ey + 1),
                      (x + 2, ey + 2)], ink)
        face.put([(mx - 2, my - 1), (mx - 1, my), (mx, my), (mx + 1, my),
                  (mx + 2, my), (mx + 3, my - 1), (mx, my + 1),
                  (mx + 1, my + 1)], ink)
    else:
        for x in (lx, rx):
            face.fill(x, ey, x + 1, ey + 2, ink)
            face.put([(x, ey)], shine)
        face.put([(lx - 1, ey - 2), (lx, ey - 3), (lx + 1, ey - 3),
                  (rx, ey - 3), (rx + 1, ey - 3), (rx + 2, ey - 2)], ink)
        face.fill(mx, my, mx + 1, my + 1, ink)
    if blush:
        face.put([(lx - 1, ey + 4), (lx, ey + 4), (rx + 1, ey + 4),
                  (rx + 2, ey + 4)], blush)


def _character(under, over, face, turn=None, **needle):
    layers = {"under": under, "over": over, "size": BIG}
    if turn is not None:
        layers["turn"] = turn
    layers.update(needle)
    return _with_face(layers, face)


# Cardinal: a classic four point rose whose points are its hat, arms and
# feet; it juggles the letters N, E, S and W around itself.

def _cardinal_letters(canvas, heading, look):
    north = _north_cue(look, "y", "n", "r")
    for i, glyph in enumerate("NESW"):
        x, y = _polar(C, C, heading + 90 * i, 13.4)
        width = len(GLYPHS[glyph][0])
        _letter(canvas, glyph, int(round(x - width / 2)), int(round(y - 2.5)),
                north if glyph == "N" else "w")


CARDINAL_TURN = _per_look(_cardinal_letters)


@lru_cache(maxsize=None)
def _char_cardinal(look):
    """Cardinal: a classic two-tone four point rose as a body, the red north
    point its hat, the east and west points its arms and the south point its
    leg, with the letters N, E, S and W circling it. Working: it juggles the
    letters round. Done: the letters settle with a gold N and both arms go
    up. Waiting: one arm waves."""
    under, over, face = Canvas(BIG), Canvas(BIG), Canvas(BIG)
    arms = {"working": (90, 270), "done": (50, 310),
            "waiting": (90, 300)}[look]
    _rose_points(under, C, C, 0, [
        (180, 10.0, 4.2, 45, "m", "i"), (arms[0], 10.0, 4.2, 45, "m", "i"),
        (arms[1], 10.0, 4.2, 45, "m", "i"), (0, 10.4, 4.2, 45, "r", "n")])
    under.fill(12, 25, 14, 26, "i")
    under.fill(17, 25, 19, 26, "i")
    over.disk(C, C + 0.5, 4.9, "o")
    over.disk(C, C + 0.5, 4.1, "c")
    _face(face, look, 12, 18, 14, 19)
    return _character(under, over, face, CARDINAL_TURN[look], hub=(C, C))


# Navigator: an eight point chart rose who holds a small compass and
# studies its needle.

@lru_cache(maxsize=None)
def _char_navigator(look):
    """Navigator: an eight point chart rose with a gold ring and a face, who
    holds a small compass in both hands. Working: it looks down at the
    spinning needle. Done: the needle points north, the rose's north point
    turns gold and it hops. Waiting: it looks up at you while the needle
    wobbles."""
    under, over, face = Canvas(BIG), Canvas(BIG), Canvas(BIG)
    cy = 12.0
    _ring(under, C, cy, 7.6, 8.6, "Y")
    north = _north_cue(look, "y", "r", "w")
    _rose_points(under, C, cy, 0, _star((11.6, 4.2, "w", "z", north, "z"),
                                        (10.0, 3.4, "y", "Y")))
    under.disk(C, cy, 5.6, "o")
    under.disk(C, cy, 4.8, "c")
    under.disk(C, 24, 6.0, "o")
    under.disk(C, 24, 5.0, "w")
    under.put([(15, 19), (16, 19)], "r")
    under.fill(8, 23, 10, 25, "c")
    under.fill(21, 23, 23, 25, "c")
    under.put([(8, 23), (23, 23)], "o")
    under.fill(11, 30, 13, 31, "z")
    under.fill(18, 30, 20, 31, "z")
    over.disk(C, 24, 1.0, "o")
    _face(face, look, 12, 18, 10, 15)
    if look == "working":
        face.put([(12, 11), (13, 11), (18, 11), (19, 11)], ".")
    layers = _character(under, over, face, hub=(C, 24.0), fwd=4.4,
                        back=2.6, half_width=0.7, tail="z")
    return _hop(layers, 2, (10, 21, 31, "d")) if look == "done" else layers


# Skipper: a sixteen point mariner's rose as a ship's wheel, steered by
# two hands, under a sailor cap.

def _skipper_rose(canvas, heading, look):
    _rose_points(canvas, C, 16.0, heading, _star(
        (10.6, 4.0, "m", "i", "r", "n"), (8.6, 3.4, "m", "i"),
        (7.0, 2.8, "c", "z"), spreads=(22.5, 22.5, 11.25)))


SKIPPER_TURN = _per_look(_skipper_rose)


@lru_cache(maxsize=None)
def _char_skipper(look):
    """Skipper: a sixteen point nautical rose inside a blue ring like a
    ship's wheel, a face in the middle, a sailor cap whose pompom is the
    north marker, hands on the ring and two feet. Working: it steers, the
    rose turning behind the face. Done: the red point meets the pompom,
    which lights gold, and it hops. Waiting: one hand lets go to wave."""
    under, over, face = Canvas(BIG), Canvas(BIG), Canvas(BIG)
    _ring(under, C, 16.0, 11.0, 12.2, "i")
    over.disk(C, 16.0, 5.6, "o")
    over.disk(C, 16.0, 4.8, "c")
    over.fill(11, 3, 20, 4, "w")
    over.fill(10, 5, 21, 5, "i")
    over.fill(14, 1, 17, 2, _north_cue(look, "y", "n", "m"))
    hands = [(2, 15), (28, 15)] if look != "waiting" else [(0, 8), (28, 15)]
    for x, y in hands:
        over.fill(x, y, x + 1, y + 2, "c")
        over.put([(x, y)], "o")
    under.fill(11, 29, 13, 30, "i")
    under.fill(18, 29, 20, 30, "i")
    _face(face, look, 12, 18, 14, 19)
    layers = _character(under, over, face, SKIPPER_TURN[look],
                        hub=(C, 16.0))
    return _hop(layers, 1, (10, 21, 31, "d")) if look == "done" else layers


# Fleur: a gold rose with a red fleur-de-lis crown and a twirling skirt of
# blue points.

def _fleur_skirt(canvas, heading, look):
    _rose_points(canvas, C, 17.0, heading, [
        (45 + 90 * i, 12.0, 4.2, 45, "m", "i") for i in range(4)] + [
        (0, 15.0, 3.0, 30, "r", "n")])


FLEUR_TURN = _per_look(_fleur_skirt)


@lru_cache(maxsize=None)
def _char_fleur(look):
    """Fleur: a gold rose whose north is a red fleur-de-lis worn as a crown,
    the east and west points her arms and the south point her gown, with a
    skirt of blue points and one red point behind. Working: she twirls the
    skirt round. Done: the red point stops behind the crown, the crown
    glints, both arms rise and she hops. Waiting: the skirt sways
    and she looks up with lifted brows."""
    under, over, face = Canvas(BIG), Canvas(BIG), Canvas(BIG)
    arms = (90, 270) if look != "done" else (60, 300)
    _rose_points(over, C, 17.0, 0, [
        (180, 13.5, 4.4, 45, "y", "Y"), (arms[0], 11.5, 4.0, 45, "y", "Y"),
        (arms[1], 11.5, 4.0, 45, "y", "Y")])
    crown = Canvas(BIG)
    _fleur(crown, 0, "n", "r")
    for x, y in crown.painted():
        if y <= 10:
            over.rows[y][x] = crown.get(x, y)
    over.disk(C, 17.0, 5.6, "Y")
    over.disk(C, 17.0, 4.8, "c")
    _face(face, look, 12, 18, 15, 20)
    if look == "done":
        _glint(over, 21, 2)
    layers = _character(under, over, face, FLEUR_TURN[look], hub=(C, 17.0))
    return _hop(layers, 1, (11, 20, 31, "d")) if look == "done" else layers


# Bezel: a round bearing compass whose degree ring turns; the face is on the
# dial, over a pale four point rose.

def _bezel_ring(canvas, heading, look):
    _ring(canvas, C, 17.0, 11.4, 13.6, "i")
    for i in range(24):
        angle = heading + 15 * i
        if i == 0:
            _ray(canvas, C, 17.0, angle, 11.0, 13.4, "n")
        elif i % 6 == 0:
            _ray(canvas, C, 17.0, angle, 11.4, 13.4, "w")
        else:
            _ray(canvas, C, 17.0, angle, 12.4, 13.4, "m")


BEZEL_TURN = _per_look(_bezel_ring)


@lru_cache(maxsize=None)
def _char_bezel(look):
    """Bezel: a bearing compass with a degree ring, a pale four point rose on
    its dial and a face over the rose, a marker on top and small feet.
    Working: it turns its ring tick by tick with a focused look. Done: the
    red tick meets the marker, which lights gold, and it hops. Waiting: a
    hand comes up to wave."""
    under, over, face = Canvas(BIG), Canvas(BIG), Canvas(BIG)
    under.disk(C, 17.0, 11.4, "c")
    _rose_points(under, C, 17.0, 0, _star((10.6, 2.8, "m", "x", "r", "n")))
    under.fill(10, 30, 13, 31, "i")
    under.fill(18, 30, 21, 31, "i")
    over.fill(14, 1, 17, 2, _north_cue(look, "y", "n", "m"))
    if look == "waiting":
        over.fill(0, 10, 1, 12, "i")
        over.put([(1, 13), (2, 14)], "i")
    face_disc = Canvas(BIG)
    face_disc.disk(C, 17.0, 5.0, "c")
    for x, y in face_disc.painted():
        over.rows[y][x] = "c"
    _face(face, look, 12, 18, 15, 20)
    layers = _character(under, over, face, BEZEL_TURN[look], hub=(C, 17.0))
    return _hop(layers, 1, (10, 21, 31, "d")) if look == "done" else layers


# Sage: an old map rose on a torn piece of parchment, with round spectacles
# and a moustache; the rose on its belly turns.

def _sage_rose(canvas, heading, look):
    _rose_points(canvas, C, 21.0, heading, _star(
        (6.8, 2.2, "q", "Q", "R", "Q"), (4.6, 1.7, "q", "Q")))


SAGE_TURN = _per_look(_sage_rose)

SAGE_EDGE = (14.6, 12.0, 13.2, 11.4, 13.8, 11.8, 14.2, 11.2, 13.6, 11.6, 13.0,
             12.2)


@lru_cache(maxsize=None)
def _char_sage(look):
    """Sage: an antique map rose drawn in sepia on a torn piece of parchment,
    the parchment its body, with round spectacles, a brown moustache and
    two ink feet. Working: it peers down at the rose turning on its belly.
    Done: the rose points north, the torn edge warms to red and it hops.
    Waiting: the brows rise over the spectacles."""
    under, over, face = Canvas(BIG), Canvas(BIG), Canvas(BIG)
    _fill_polygon(under, [_polar(C, 16.5, 30 * i, r)
                          for i, r in enumerate(SAGE_EDGE)], "P")
    _outline_of(under.painted(), _north_cue(look, "R", "Q", "q"), under)
    _ring(under, C, 21.0, 7.4, 7.9, "q")
    for x in (10, 18):
        over.put([(x - 1, y) for y in range(8, 12)] +
                 [(x + 4, y) for y in range(8, 12)] +
                 [(x + i, 7) for i in range(4)] +
                 [(x + i, 12) for i in range(4)], "Q")
    over.put([(14, 9), (15, 9), (16, 9), (17, 9)], "Q")
    over.put([(12, 14), (13, 14), (14, 13), (15, 13), (16, 13), (17, 13),
              (18, 14), (19, 14)], "Q")
    under.fill(11, 30, 13, 31, "Q")
    under.fill(18, 30, 20, 31, "Q")
    if look == "waiting":
        face.put([(10, 5), (11, 4), (12, 4), (19, 4), (20, 4), (21, 5)], "Q")
    for x in (11, 19):
        if look == "done":
            face.put([(x - 1, 10), (x, 9), (x + 1, 9), (x + 2, 10)], "Q")
        elif look == "working":
            face.fill(x, 10, x + 1, 10, "Q")
        else:
            face.fill(x, 8, x + 1, 10, "Q")
    if look == "done":
        face.put([(13, 15), (14, 16), (15, 16), (16, 16), (17, 16),
                  (18, 15)], "Q")
    elif look == "working":
        face.put([(15, 15), (16, 15)], "Q")
    else:
        face.fill(15, 15, 16, 16, "Q")
    layers = _character(under, over, face, SAGE_TURN[look], hub=(C, 21.0),
                        mark="P")
    return _hop(layers, 1, (11, 20, 31, "q")) if look == "done" else layers


# Brassy: an engraved brass pocket compass with a face above its needle.

@lru_cache(maxsize=None)
def _char_brassy(look):
    """Brassy: an engraved brass compass with a polished rim, a bow on top,
    an engraved rose, hands on its rim and small feet; the eyes sit above
    the blued steel needle and the mouth below it. Working: the needle spins
    under a focused frown. Done: the needle points north, the rim glints and
    it hops. Waiting: the centre pin turns red and it looks at you."""
    under, over, face = Canvas(BIG), Canvas(BIG), Canvas(BIG)
    cy = 17.0
    under.disk(C, 2.6, 2.6, "a")
    under.disk(C, 2.6, 1.3, ".")
    under.fill(15, 4, 16, 5, "A")
    under.disk(C, cy, 12.4, "a")
    under.shade(C, cy, 11.0, 12.4, "A", bias=4.0)
    under.put([(x, y) for x, y in under.cells()
               if 11.0 < math.hypot(x + 0.5 - C, y + 0.5 - cy) <= 12.4
               and (x + 0.5 - C) + (y + 0.5 - cy) < -8], "H")
    _ring(under, C, cy, 10.4, 11.0, "E")
    rose = Canvas(BIG)
    _rose_points(rose, C, 19.0, 0, _star((7.0, 2.2, "H", "A", "H", "A"),
                                         (4.6, 1.6, "H", "A")))
    for x, y in rose.painted():
        under.rows[y][x] = rose.get(x, y)
    under.fill(9, 29, 12, 30, "A")
    under.fill(19, 29, 22, 30, "A")
    for x in (2, 28):
        under.fill(x, 18, x + 1, 20, "A")
    over.disk(C, 19.0, 1.4, "n" if look == "waiting" else "E")
    _face(face, look, 10, 20, 10, 26, ink="E", shine="H")
    if look == "done":
        _glint(over, 8, 8, "w")
    layers = _character(under, over, face, hub=(C, 19.0), fwd=5.6, back=3.4,
                        half_width=0.9, tip="u", tail="E")
    return _hop(layers, 1, (9, 22, 31, "d")) if look == "done" else layers


# Dot: the location dot of a map app, with a heading beam that turns.

def _dot_beam(canvas, heading, look):
    _fill_polygon(canvas, [_polar(C, 18.0, heading + 28, 9.0),
                           _polar(C, 18.0, heading + 14, 14.4),
                           _polar(C, 18.0, heading, 15.0),
                           _polar(C, 18.0, heading - 14, 14.4),
                           _polar(C, 18.0, heading - 28, 9.0)], "b")


DOT_TURN = _per_look(_dot_beam)


@lru_cache(maxsize=None)
def _char_dot(look):
    """Dot: the blue location dot of a map app with a white rim, a face and
    a pale blue heading beam. Working: the beam sweeps round. Done: the beam
    points north, the rim turns gold and it hops. Waiting: the beam sways
    and it looks at you."""
    under, over, face = Canvas(BIG), Canvas(BIG), Canvas(BIG)
    over.disk(C, 18.0, 9.6, _north_cue(look, "y", "w", "w"))
    over.disk(C, 18.0, 8.0, "u")
    over.fill(12, 28, 14, 28, "u")
    over.fill(17, 28, 19, 28, "u")
    _face(face, look, 12, 18, 16, 21, ink="w", shine="u", blush=None)
    layers = _character(under, over, face, DOT_TURN[look], hub=(C, 18.0))
    return _hop(layers, 2, (11, 20, 31, "d")) if look == "done" else layers


# Twirl: the little sixteen pixel rose with a tiny face; the whole rose
# twirls behind it.

def _twirl_rose(canvas, heading, look):
    _rose_points(canvas, 8.0, 8.0, heading, _star(
        (7.6, 2.6, "m", "i", "r", "n"), (5.0, 2.0, "c", "z")))


TWIRL_TURN = _per_look(_twirl_rose, GRID)


@lru_cache(maxsize=None)
def _char_twirl(look):
    """Twirl: the little eight point rose on 16 by 16 with a tiny cream face.
    Working: the rose twirls behind the face, the eyes set on the work.
    Done: it stops at north, smiles and hops. Waiting: it sways and looks up
    with wide eyes."""
    over, face = Canvas(), Canvas()
    over.disk(8, 8, 3.4, "c")
    if look == "done":
        face.put([(5, 8), (6, 7), (9, 7), (10, 8)], "o")
        face.put([(6, 9), (7, 10), (8, 10), (9, 9)], "o")
    elif look == "working":
        face.put([(6, 8), (9, 8), (7, 10), (8, 10)], "o")
    else:
        face.put([(6, 7), (6, 8), (9, 7), (9, 8), (7, 10), (8, 10)], "o")
        face.put([(5, 6), (10, 6)], "o")
    layers = {"under": Canvas(), "over": over, "turn": TWIRL_TURN[look]}
    _with_face(layers, face)
    return _hop(layers, 1, (6, 9, 15, "d")) if look == "done" else layers


# Zephyr: a wind cloud from the corner of an old map, blowing a small rose
# round.

def _zephyr_rose(canvas, heading, look):
    _rose_points(canvas, 23.0, 23.0, heading, _star(
        (7.6, 2.4, "m", "i", "r", "n"), (5.0, 1.8, "y", "Y")))


ZEPHYR_TURN = _per_look(_zephyr_rose)


@lru_cache(maxsize=None)
def _char_zephyr(look):
    """Zephyr: a puffy wind cloud like the wind heads on old maps, with
    puffed cheeks, blowing at a small rose beside it. Working: it blows and
    the rose spins. Done: the rose points north, the cloud smiles and they
    hop. Waiting: it stops to look at you with lifted brows."""
    under, over, face = Canvas(BIG), Canvas(BIG), Canvas(BIG)
    for cx, cy, rx, ry in ((12, 15, 9.0, 6.4), (8, 12, 4.6, 4.2),
                           (15, 10, 5.4, 4.6), (6, 18, 4.0, 3.4),
                           (17, 19, 4.6, 3.6)):
        under.ellipse(cx, cy, rx, ry, "w")
    under.outline("m")
    _face(face, look, 8, 14, 12, 18, blush=None)
    face.put([(6, 17), (7, 17)], "p")
    if look == "working":
        mouth = [(x, y) for x, y in face.painted() if y >= 18]
        face.put(mouth, ".")
        face.put([(13, 18), (13, 19), (12, 17), (12, 20), (11, 18),
                  (11, 19)], "o")
        face.put([(14, 17), (15, 17)], "p")
        under.put([(18, 18), (19, 19), (20, 19), (21, 20), (16, 21),
                   (17, 22)], "b")
    layers = _character(under, over, face, ZEPHYR_TURN[look],
                        hub=(23.0, 23.0))
    return _hop(layers, 1, (17, 29, 31, "d")) if look == "done" else layers


# ----- rose faces: each plain compass rose with a face of its own. The rose
# is drawn exactly as the plain rose; the face sits on a small disc over its
# centre, so the rose keeps its shape, colours and motion. Each face draws
# its eyes, its mouth and its cheeks on separate canvases.

def _copy(canvas):
    out = Canvas(canvas.size)
    out.rows = [list(row) for row in canvas.rows]
    return out


def _m(points, size=BIG):
    """Points mirrored across the vertical centre line of the grid."""
    return [(size - 1 - x, y) for x, y in points]


def _sym(points, size=BIG):
    return list(points) + _m(points, size)


def _mug_sunny(look, eyes, mouth, cheeks):
    """Sunny, a cheerful show-off: round eyes with a shine, a toothy grin."""
    if look == "working":
        eyes.put([(13, 14), (13, 15), (19, 14), (19, 15)], "o")
        mouth.put([(15, 18), (16, 18)], "o")
        mouth.put([(16, 19), (17, 19)], "p")
    elif look == "done":
        for cx in (13, 18):
            eyes.put([(cx, 13), (cx - 1, 14), (cx, 14), (cx + 1, 14),
                      (cx, 15)], "o")
        mouth.put([(x, 17) for x in range(13, 19)] + [(13, 18), (18, 18)]
                  + [(x, 19) for x in range(14, 18)], "o")
        mouth.put([(x, 18) for x in range(14, 18)], "w")
    else:
        eyes.put(_sym([(12, 14), (13, 14), (12, 15), (13, 15),
                       (11, 12), (12, 11), (13, 11)]), "o")
        eyes.put(_sym([(12, 14)]), "w")
        mouth.put([(13, 18), (18, 18)] + [(x, 17) for x in range(14, 18)],
                  "o")
        mouth.put([(x, 18) for x in range(14, 18)], "w")
    cheeks.put(_sym([(11, 17), (12, 17)]), "p")


def _mug_professor(look, eyes, mouth, cheeks):
    """The Professor, a nerdy reader: square glasses, a thinking mouth."""
    frame = [(x, 12) for x in range(11, 15)] + [(x, 15) for x in range(11, 15)]
    frame += [(11, 13), (11, 14), (14, 13), (14, 14)]
    eyes.put(_sym(frame), "o")
    if look == "working":
        eyes.put([(12, 14), (18, 14)], "o")
        mouth.put([(14, 18), (15, 18), (16, 18), (17, 17)], "o")
    elif look == "done":
        eyes.put([(12, 14), (13, 13), (18, 13), (19, 14)], "o")
        mouth.put([(13, 17), (14, 18), (15, 18), (16, 18), (17, 18),
                   (18, 17)], "o")
    else:
        eyes.put(_sym([(12, 13), (13, 13), (12, 14), (13, 14),
                       (12, 10), (13, 10), (14, 10)]), "o")
        mouth.put([(14, 18), (15, 19), (16, 18), (17, 19)], "o")


def _mug_captain(look, eyes, mouth, cheeks):
    """The Captain, a brave hero: thick brows, a wink, a smirk."""
    if look == "working":
        eyes.put(_sym([(11, 12), (12, 12), (13, 13), (14, 13), (12, 13),
                       (12, 15), (13, 15)]), "o")
        mouth.put([(x, 18) for x in range(13, 19)], "o")
    elif look == "done":
        eyes.put([(11, 15), (12, 14), (13, 15), (11, 12), (12, 12),
                   (13, 12)], "o")
        eyes.put([(18, 14), (19, 14), (18, 15), (19, 15), (18, 11),
                   (19, 11), (20, 12)], "o")
        eyes.put([(18, 14)], "w")
        mouth.put([(13, 18), (14, 18), (15, 18), (16, 18), (17, 17),
                   (18, 16)], "o")
    else:
        eyes.put([(11, 12), (12, 12), (13, 12), (18, 10), (19, 10),
                   (20, 11)], "o")
        eyes.put(_sym([(12, 14), (13, 14), (12, 15), (13, 15)]), "o")
        eyes.put(_sym([(13, 14)]), "w")
        mouth.put([(15, 18), (16, 18), (17, 18), (18, 17)], "o")


def _mug_princess(look, eyes, mouth, cheeks):
    """The Princess, graceful and shy: long lashes, red lips, a blush."""
    if look == "working":
        eyes.put(_sym([(12, 14), (13, 15), (14, 14), (11, 13)]), "o")
        mouth.put([(15, 18), (16, 18)], "r")
    elif look == "done":
        eyes.put(_sym([(12, 15), (13, 14), (14, 15), (12, 13)]), "o")
        mouth.put([(14, 17), (15, 18), (16, 18), (17, 17)], "r")
    else:
        eyes.put(_sym([(12, 13), (13, 13), (12, 14), (13, 14), (12, 15),
                       (13, 15), (11, 12), (14, 12)]), "o")
        eyes.put(_sym([(13, 13)]), "w")
        mouth.put([(15, 18), (16, 18), (15, 19), (16, 19)], "r")
    cheeks.put(_sym([(12, 17)]), "p")


def _mug_grumpy(look, eyes, mouth, cheeks):
    """Grumpy, a precise grump: heavy brows, half lidded eyes, a frown."""
    if look == "working":
        eyes.put(_sym([(11, 12), (12, 12), (13, 13), (14, 13),
                       (12, 15), (13, 15)]), "o")
        eyes.put(_sym([(12, 14), (13, 14)]), "x")
        mouth.put([(13, 19), (14, 18), (15, 18), (16, 18), (17, 18),
                   (18, 19)], "o")
    elif look == "done":
        eyes.put(_sym([(12, 15), (13, 15), (14, 15), (12, 13), (13, 13)]),
                 "o")
        mouth.put([(14, 18), (15, 19), (16, 19), (17, 18)], "o")
        cheeks.put(_sym([(11, 17)]), "p")
    else:
        eyes.put([(12, 13), (13, 13), (12, 15), (13, 15), (18, 11),
                   (19, 11), (20, 12), (18, 14), (19, 14), (18, 15),
                   (19, 15)], "o")
        eyes.put([(12, 14), (13, 14)], "x")
        mouth.put([(x, 18) for x in range(14, 18)], "o")


def _mug_grandpa(look, eyes, mouth, cheeks):
    """Grandpa, a wise old map: bushy brows and a big moustache."""
    if look == "working":
        eyes.put(_sym([(11, 12), (12, 12), (13, 12), (14, 12), (12, 13),
                       (13, 13), (14, 13)]), "q")
        eyes.put(_sym([(12, 14), (13, 14)]), "Q")
        mouth.put([(x, 17) for x in range(12, 20)] + [(11, 18), (20, 18)],
                  "Q")
    elif look == "done":
        eyes.put(_sym([(11, 11), (12, 11), (13, 11), (14, 11), (12, 12),
                       (13, 12)]), "q")
        eyes.put(_sym([(12, 15), (13, 14), (14, 15)]), "Q")
        mouth.put([(x, 17) for x in range(13, 19)] + [(12, 16), (11, 15),
                                                      (19, 16), (20, 15)],
                  "Q")
        mouth.put([(15, 19), (16, 19)], "R")
    else:
        eyes.put(_sym([(11, 10), (12, 10), (13, 10), (14, 10), (12, 11),
                       (13, 11)]), "q")
        eyes.put(_sym([(12, 13), (13, 13), (12, 14), (13, 14)]), "Q")
        mouth.put([(x, 17) for x in range(12, 20)] + [(15, 19), (16, 19),
                                                      (15, 20), (16, 20)],
                  "Q")


def _mug_baron(look, eyes, mouth, cheeks):
    """The Baron, a proud aristocrat: a monocle on a chain, a pursed mouth."""
    ring = [(x, 12) for x in range(17, 21)] + [(x, 15) for x in range(17, 21)]
    ring += [(17, 13), (17, 14), (20, 13), (20, 14)]
    eyes.put(ring + [(21, 16), (22, 17), (22, 18)], "A")
    if look == "working":
        eyes.put([(12, 14), (13, 14), (18, 13), (19, 13), (18, 14),
                   (19, 14)], "E")
        mouth.put([(14, 19), (15, 18), (16, 18), (17, 19)], "E")
    elif look == "done":
        eyes.put([(11, 15), (12, 14), (13, 14), (14, 15), (18, 14),
                   (19, 14)], "E")
        mouth.put([(x, 17) for x in range(14, 18)] + [(14, 18), (17, 18)]
                  + [(x, 19) for x in range(14, 18)], "E")
        mouth.put([(15, 18), (16, 18)], "n")
    else:
        eyes.put([(11, 11), (12, 10), (13, 10), (12, 13), (13, 13),
                   (12, 14), (13, 14), (18, 13), (19, 13), (18, 14),
                   (19, 14)], "E")
        eyes.put([(18, 13)], "H")
        mouth.put([(15, 18), (16, 18), (14, 19), (17, 19), (15, 20),
                   (16, 20)], "E")


def _mug_pixel(look, eyes, mouth, cheeks):
    """Pixel, a bubbly app: wide set eyes and a cat mouth around the arrow,
    which works as its nose; the eyes squeeze shut while it works."""
    if look == "working":
        eyes.put([(3, 4), (4, 5), (3, 6), (12, 4), (11, 5), (12, 6)], "o")
        mouth.put([(5, 12), (6, 13), (7, 12), (8, 12), (9, 13), (10, 12)],
                  "o")
    elif look == "done":
        eyes.put([(3, 5), (4, 4), (5, 5), (10, 5), (11, 4), (12, 5)], "o")
        mouth.put([(x, 12) for x in range(5, 11)]
                  + [(x, 13) for x in range(6, 10)], "o")
        cheeks.put([(2, 7), (13, 7)], "p")
    else:
        eyes.put([(4, 3), (4, 4), (4, 5), (11, 3), (11, 4), (11, 5)], "o")
        mouth.put([(7, 12), (8, 12), (7, 13), (8, 13)], "o")


def _mug_zippy(look, eyes, mouth, cheeks):
    """Zippy, a hyper spinner: dizzy eyes while it twirls, a big grin."""
    if look == "working":
        eyes.put([(5, 6), (6, 7), (10, 6), (9, 7)], "o")
        mouth.put([(6, 9), (7, 10), (8, 9), (9, 10)], "o")
    elif look == "done":
        eyes.put([(5, 7), (6, 6), (7, 7), (8, 7), (9, 6), (10, 7)], "o")
        mouth.put([(6, 9), (9, 9), (6, 10), (7, 10), (8, 10), (9, 10)], "o")
    else:
        eyes.put([(5, 6), (6, 6), (5, 7), (6, 7), (9, 6), (10, 6), (9, 7),
                   (10, 7)], "o")
        mouth.put([(7, 9), (8, 9)], "o")


def _mug_sleepy(look, eyes, mouth, cheeks):
    """Sleepy, a dozy dreamer: heavy lids, a yawn, one eye peeking."""
    if look == "working":
        eyes.put([(13, 15), (14, 15), (17, 15), (18, 15)], "o")
        eyes.put([(13, 16), (18, 16)], "z")
        mouth.put([(15, 18), (16, 18), (17, 19)], "o")
    elif look == "done":
        eyes.put([(13, 15), (14, 16), (17, 16), (18, 15)], "o")
        mouth.put([(14, 18), (15, 19), (16, 19), (17, 19), (18, 18)], "o")
    else:
        eyes.put([(13, 15), (14, 15), (17, 14), (18, 14), (17, 15),
                   (18, 15)], "o")
        mouth.put([(15, 18), (16, 18), (15, 19), (16, 19), (15, 20),
                   (16, 20)], "o")
    cheeks.put([(13, 17), (18, 17)], "p")


# For each rose: the face's key, its drawing and the disc the face sits on as
# (radius, fill, rim width, rim letter for each look).
ROSE_FACES = {
    "rose_classic": ("face_sunny", _mug_sunny, (5.6, "c", 0.8,
                                                  ("o", "o", "o"))),
    "rose_eight": ("face_professor", _mug_professor,
                   (5.8, "w", 0.8, ("Y", "Y", "Y"))),
    "rose_mariner": ("face_captain", _mug_captain,
                     (5.6, "c", 0.8, ("i", "i", "i"))),
    "rose_fleur": ("face_princess", _mug_princess,
                   (5.4, "c", 0.8, ("Y", "y", "n"))),
    "rose_bearing": ("face_grumpy", _mug_grumpy,
                     (5.6, "m", 0.8, ("x", "x", "x"))),
    "rose_antique": ("face_grandpa", _mug_grandpa,
                     (5.6, "P", 0.8, ("q", "q", "q"))),
    "rose_brass": ("face_baron", _mug_baron,
                   (5.6, "H", 0.8, ("E", "E", "n"))),
    "rose_app": ("face_pixel", _mug_pixel, (0.0, "w", 0.0, (None,) * 3)),
    "rose_little": ("face_zippy", _mug_zippy,
                    (3.4, "c", 0.9, ("y", "y", "n"))),
    "rose_face": ("face_sleepy", _mug_sleepy, (4.6, "c", 0.8, ("o",) * 3)),
}


def _rose_with_face(rose, draw_face, disc):
    """A look builder: the plain rose `rose` with the face `draw_face` on a
    disc `(radius, fill, rim width, rim letters by look)` over its centre;
    a radius of 0 draws the face straight on the rose."""
    @lru_cache(maxsize=None)
    def draw_look(look):
        layers = dict(VARIANTS[rose]["draw"](look))
        size = layers.get("size", GRID)
        centre = size / 2
        over = _copy(layers["over"])
        radius, fill, rim, rims = disc
        rim_letter = rims[LOOKS.index(look)]
        if radius and rim_letter:
            over.disk(centre, centre, radius, rim_letter)
        if radius:
            over.disk(centre, centre, radius - rim, fill)
        eyes, mouth, cheeks = Canvas(size), Canvas(size), Canvas(size)
        draw_face(look, eyes, mouth, cheeks)
        face = Canvas(size)
        for part in (cheeks, eyes, mouth):
            for x, y in part.painted():
                face.rows[y][x] = part.get(x, y)
        layers["over"] = over
        layers["eyes"], layers["mouth"] = eyes, mouth
        return _with_face(layers, face)
    return draw_look


# ----- Pixel with its eyes outside the dial, and rubber-hose cartoon
# characters. Every design here is on a 32 by 32 grid and keeps its eyes
# and mouth on their own canvases; a Pixel design also names its `dial` as
# (centre x, centre y, radius).

def _embed(canvas, ox, oy, size=BIG):
    """A `size` canvas holding `canvas` with its top left at (ox, oy)."""
    out = Canvas(size)
    for x, y in canvas.painted():
        out.put([(x + ox, y + oy)], canvas.get(x, y))
    return out


def _app_dial(look, ox, oy):
    """The Map App disc of a look, drawn with its top left at (ox, oy)."""
    return _embed(_rose_app(look)["under"], ox, oy)


def _app_arrow_at(canvas, heading, ox, oy):
    """The Map App arrow at `heading`, drawn with its grid's top left at
    (ox, oy)."""
    for y, row in enumerate(_app_arrow(heading % 360)):
        for x, char in enumerate(row):
            if char != ".":
                canvas.put([(x + ox, y + oy)], char)


def _eyeball(eyes, cx, cy, r, pupil=(0, 0), lid=0, happy=False,
             shine=False, white="w", ink="o", lid_char="B"):
    """A round cartoon eyeball centred on the grid point (cx, cy): white
    with a two by two pupil moved by `pupil`. `lid` rows from the top take
    the lid colour; `happy` draws a closed ^ arc in place of the pupil;
    `shine` puts a white pixel on the pupil."""
    ball = [(x, y) for x, y in eyes.cells()
            if math.hypot(x + 0.5 - cx, y + 0.5 - cy) <= r]
    eyes.put(ball, white)
    left, top = int(cx) - 1 + pupil[0], int(cy) - 1 + pupil[1]
    if happy:
        eyes.put([(left - 1, top + 1), (left, top), (left + 1, top),
                  (left + 2, top + 1)], ink)
    else:
        eyes.put([(left, top), (left + 1, top), (left, top + 1),
                  (left + 1, top + 1)], ink)
        if shine:
            eyes.put([(left, top)], white)
    if lid:
        first = min(y for _, y in ball)
        eyes.put([(x, y) for x, y in ball if y < first + lid], lid_char)


def _line(canvas, a, b, char, bend=0.0):
    """A one pixel line from pixel `a` to pixel `b`, bowed sideways by
    `bend` pixels at its middle."""
    (x0, y0), (x1, y1) = a, b
    length = math.hypot(x1 - x0, y1 - y0) or 1.0
    mx = (x0 + x1) / 2 - bend * (y1 - y0) / length
    my = (y0 + y1) / 2 + bend * (x1 - x0) / length
    steps = int(length * 6) + 2
    for i in range(steps + 1):
        t = i / steps
        x = (1 - t) ** 2 * x0 + 2 * (1 - t) * t * mx + t * t * x1
        y = (1 - t) ** 2 * y0 + 2 * (1 - t) * t * my + t * t * y1
        canvas.put([(int(round(x)), int(round(y)))], char)


def _pixel_peek(look):
    """Pixel Peek: the Map App disc low in the grid, with two big eyeballs
    peeking over its top rim."""
    lift = 2 if look == "done" else 0
    ox, oy = 8, 12 - lift
    cx, cy = ox + 8, oy + 8
    under, over = _app_dial(look, ox, oy), Canvas(BIG)
    eyes, mouth = Canvas(BIG), Canvas(BIG)
    ey = cy - 11
    if look == "working":
        for x in (12.0, 20.0):
            _eyeball(eyes, x, ey, 2.9, pupil=(0, 1), lid=3)
        mouth.put([(14, cy + 5), (15, cy + 5), (16, cy + 5), (17, cy + 5)],
                  "o")
        mouth.put([(16, cy + 6)], "p")
    elif look == "done":
        for x in (12.0, 20.0):
            _eyeball(eyes, x, ey, 2.9, happy=True)
        mouth.put([(x, cy + 4) for x in range(13, 19)]
                  + [(14, cy + 5), (17, cy + 5)], "o")
        mouth.put([(15, cy + 5), (16, cy + 5)], "n")
        under.fill(11, 31, 20, 31, "d")
    else:
        for x in (12.0, 20.0):
            _eyeball(eyes, x, ey, 2.9, shine=True)
        eyes.put([(10, ey - 5), (11, ey - 6), (12, ey - 6), (13, ey - 5),
                  (18, ey - 5), (19, ey - 6), (20, ey - 6), (21, ey - 5)],
                 "x")
        mouth.put([(15, cy + 4), (16, cy + 4), (14, cy + 5), (17, cy + 5),
                   (15, cy + 6), (16, cy + 6)], "o")
    return _pixel_layers(under, over, eyes, mouth, ox, oy)


def _pixel_layers(under, over, eyes, mouth, ox, oy):
    """The layers of a Pixel design: the turning arrow over the disc at
    (ox, oy), the eyes and the mouth over both."""
    face = Canvas(BIG)
    for part in (eyes, mouth):
        for x, y in part.painted():
            face.rows[y][x] = part.get(x, y)

    @_turning
    def turn(canvas, heading):
        _app_arrow_at(canvas, heading, ox, oy)

    layers = {"under": under, "over": over, "turn": turn, "size": BIG,
              "hub": (ox + 8.0, oy + 8.0), "dial": (ox + 8.0, oy + 8.0, 7.2),
              "eyes": eyes, "mouth": mouth}
    return _with_face(layers, face)


def _pixel_stalks(look):
    """Pixel Stalks: the Map App disc with its eyes on two bendy stalks
    that grow from the top of the rim."""
    lift = 2 if look == "done" else 0
    ox, oy = 8, 14 - lift
    cx, cy = ox + 8, oy + 8
    under, over = _app_dial(look, ox, oy), Canvas(BIG)
    eyes, mouth = Canvas(BIG), Canvas(BIG)
    bases = ((13, oy + 1), (18, oy + 1))
    if look == "working":
        spots, size = ((11.0, 9.0), (21.0, 9.0)), 2.0
        bend = (1.5, -1.5)
    elif look == "done":
        spots, size = ((9.0, 5.0), (23.0, 5.0)), 2.0
        bend = (-1.0, 1.0)
    else:
        spots, size = ((11.0, 6.0), (21.0, 6.0)), 2.9
        bend = (0.0, 0.0)
    for (bx, by), (sx, sy), b in zip(bases, spots, bend):
        _line(over, (bx, by), (int(sx), int(sy)), "x", b)
    for side, (sx, sy) in zip((1, -1), spots):
        if look == "working":
            _eyeball(eyes, sx, sy, size, pupil=(side, 1))
        elif look == "done":
            _eyeball(eyes, sx, sy, size, happy=True)
        else:
            _eyeball(eyes, sx, sy, size, shine=True)
    if look == "working":
        mouth.put([(14, cy + 6), (15, cy + 5), (16, cy + 6), (17, cy + 5)],
                  "o")
    elif look == "done":
        mouth.put([(x, cy + 4) for x in range(13, 19)], "o")
        mouth.put([(x, cy + 5) for x in range(14, 18)], "n")
        mouth.put([(13, cy + 5), (18, cy + 5)], "o")
        under.fill(11, 31, 20, 31, "d")
    else:
        mouth.put([(14, cy + 5), (15, cy + 4), (16, cy + 4), (17, cy + 5)],
                  "o")
    return _pixel_layers(under, over, eyes, mouth, ox, oy)


def _pixel_wide(look):
    """Pixel Wide: the Map App disc with two wide set eyes out at its
    sides, each on a short stem."""
    lift = 2 if look == "done" else 0
    ox, oy = 8, 10 - lift
    cx, cy = ox + 8, oy + 8
    under, over = _app_dial(look, ox, oy), Canvas(BIG)
    eyes, mouth = Canvas(BIG), Canvas(BIG)
    ey = cy - 3.0
    _line(over, (6, int(ey)), (8, int(ey) + 1), "x")
    _line(over, (25, int(ey)), (23, int(ey) + 1), "x")
    if look == "working":
        _eyeball(eyes, 4.0, ey, 2.9, pupil=(1, 0), lid=2)
        _eyeball(eyes, 28.0, ey, 2.9, pupil=(-1, 0), lid=2)
        mouth.put([(15, cy + 5), (16, cy + 5), (17, cy + 5)], "o")
    elif look == "done":
        for x in (4.0, 28.0):
            _eyeball(eyes, x, ey, 2.9, happy=True)
        mouth.put([(12, cy + 4), (19, cy + 4)]
                  + [(x, cy + 5) for x in range(13, 19)], "o")
        under.fill(11, 31, 20, 31, "d")
    else:
        for x in (4.0, 28.0):
            _eyeball(eyes, x, ey, 2.9, pupil=(0, -1), shine=True)
        eyes.put([(2, int(ey) - 4), (3, int(ey) - 5), (4, int(ey) - 5),
                  (27, int(ey) - 5), (28, int(ey) - 5), (29, int(ey) - 4)],
                 "x")
        mouth.fill(14, cy + 4, 16, cy + 6, "o")
        mouth.put([(15, cy + 5)], "n")
    return _pixel_layers(under, over, eyes, mouth, ox, oy)


def _pixel_buddy(look):
    """Pixel Buddy: a round blue buddy that wears the Map App disc on its
    belly, with its eyes and mouth on its head above the disc."""
    lift = 2 if look == "done" else 0
    ox, oy = 8, 13 - lift
    cx, cy = ox + 8, oy + 8
    under, over = Canvas(BIG), Canvas(BIG)
    under.ellipse(16, 19 - lift, 14.5, 12.5, "b")
    under.shade(16, 19 - lift, 9.5, 15, "B", 6)
    for x, y in _app_dial(look, ox, oy).painted():
        under.rows[y][x] = _app_dial(look, ox, oy).get(x, y)
    if look == "waiting":
        under.put([(1, 9), (2, 8), (1, 8), (2, 7), (1, 7), (2, 10),
                   (3, 11), (3, 12)], "b")
    if look == "done":
        under.put([(0, 13), (1, 12), (0, 12), (31, 13), (30, 12),
                   (31, 12)], "b")
        under.fill(10, 31, 21, 31, "d")
    eyes, mouth = Canvas(BIG), Canvas(BIG)
    top = 8 - lift
    if look == "working":
        eyes.put([(10, top + 2), (11, top + 2), (12, top + 2),
                  (19, top + 2), (20, top + 2), (21, top + 2),
                  (10, top), (11, top + 1), (21, top), (20, top + 1)], "o")
        mouth.put([(14, top + 3), (15, top + 4), (16, top + 4), (17, top + 4)],
                  "o")
    elif look == "done":
        eyes.put([(10, top + 2), (11, top + 1), (12, top + 2),
                  (19, top + 2), (20, top + 1), (21, top + 2)], "o")
        mouth.put([(x, top + 3) for x in range(14, 18)], "o")
        mouth.put([(15, top + 4), (16, top + 4)], "n")
    else:
        for x in (11, 20):
            eyes.fill(x, top, x + 1, top + 2, "o")
            eyes.put([(x, top)], "w")
        eyes.put([(10, top - 2), (11, top - 3), (12, top - 3),
                  (19, top - 3), (20, top - 3), (21, top - 2)], "B")
        mouth.put([(x, top + 4) for x in range(14, 18)]
                  + [(15, top + 5), (16, top + 5)], "o")
    return _pixel_layers(under, over, eyes, mouth, ox, oy)


# Rubber-hose cartoon characters: a compass head on thin bendy arms and
# legs with white gloves and shoes. The limbs are part of the turning layer,
# so they run while the head turns, and wave or tap a foot while it
# wobbles. Each pose gives a pair of hands and a pair of feet, every hand or
# foot as ((x, y), bend).

def _glove(canvas, x, y):
    """A puffy white glove centred on pixel (x, y)."""
    canvas.put([(x + i, y + j) for j in (-1, 0, 1) for i in (-1, 0, 1)
                if (i, j) != (-1, -1)], "w")


def _shoe(canvas, x, y, toward, char):
    """A cartoon shoe with its ankle at pixel (x, y), its toe pointing
    left when `toward` is -1 and right when it is 1."""
    canvas.put([(x, y), (x + toward, y)], char)
    canvas.put([(x - toward, y + 1), (x, y + 1), (x + toward, y + 1),
                (x + 2 * toward, y + 1)], char)
    canvas.put([(x + toward, y)], "w")


def _limbs(canvas, body, pose, before, after=None):
    """The limbs of a pose on `canvas`, with `before(canvas)` drawn over the
    arms and legs and `after(canvas)`, when given, drawn last. `body` is
    (shoulders, hips, limb letter, shoe letter); `pose` is (hands, feet)."""
    shoulders, hips, limb, shoe = body
    hands, feet = pose
    for start, ((x, y), bend) in zip(shoulders + hips, hands + feet):
        _line(canvas, start, (x, y), limb, bend)
    before(canvas)
    for (x, y), _ in hands:
        _glove(canvas, x, y)
    for toward, ((x, y), _) in zip((-1, 1), feet):
        _shoe(canvas, x, y, toward, shoe)
    if after:
        after(canvas)


def _stride(heading):
    """Which running frame a heading shows, 0 or 1; the frame changes every
    third step of the spin."""
    return (int(heading) // 45) % 2


RUN_POSES = (
    ((((5, 9), -1.5), ((26, 20), 1.5)), (((8, 27), 2.0), ((21, 26), -1.5))),
    ((((5, 20), 1.5), ((26, 9), -1.5)), (((11, 26), 1.5), ((24, 27), -2.0))),
)


def _toon(head_under, head_over, face_parts, rose, body, poses, look,
          shadow=None):
    """A rubber-hose character. `rose(canvas, heading)` draws the turning
    part of its head; `poses(look, heading)` gives the limb pose of a look
    at a heading. The face goes over the head."""
    eyes, mouth = face_parts

    @_turning
    def turn(canvas, heading):
        _limbs(canvas, body, poses(look, heading),
               lambda c: rose(c, heading))

    under = head_under
    if shadow:
        under.fill(shadow[0], 30, shadow[1], 30, "d")
    face = Canvas(BIG)
    for part in (eyes, mouth):
        for x, y in part.painted():
            face.rows[y][x] = part.get(x, y)
    return _with_face({"under": under, "over": head_over, "turn": turn,
                       "size": BIG, "hub": (16.0, 11.0), "eyes": eyes,
                       "mouth": mouth}, face)


def _toon_pixel_poses(look, heading):
    if look == "working":
        return RUN_POSES[_stride(heading)]
    if look == "done":
        return ((((3, 9), -1.5), ((28, 9), 1.5)),
                (((10, 24), 2.5), ((26, 21), -1.0)))
    tap = 26 if heading % 360 else 27
    return ((((10, 20), 3.0), ((21, 20), -3.0)),
            (((11, 28), 1.0), ((21, tap), -1.0)))


def _toon_pixel(look):
    """Toon Pixel: the Map App disc as a rubber-hose head, its eyes on top
    of the rim at each side."""
    ox, oy = 8, 3
    eyes, mouth = Canvas(BIG), Canvas(BIG)
    if look == "working":
        _eyeball(eyes, 9.0, 3.0, 2.0, pupil=(1, 0), lid=1)
        _eyeball(eyes, 23.0, 3.0, 2.0, pupil=(1, 0), lid=1)
        mouth.put([(14, 15), (15, 15), (16, 15), (17, 15), (17, 16),
                   (18, 14)], "o")
        mouth.put([(16, 16)], "n")
    elif look == "done":
        _eyeball(eyes, 9.0, 3.0, 2.0, pupil=(0, 1), happy=True)
        _eyeball(eyes, 23.0, 3.0, 2.0, pupil=(0, 1), happy=True)
        mouth.put([(12, 13), (19, 13)] + [(x, 14) for x in range(12, 20)]
                  + [(x, 15) for x in range(13, 19)], "o")
        mouth.put([(14, 15), (15, 15), (16, 15), (17, 15)], "n")
    else:
        _eyeball(eyes, 9.0, 3.0, 2.0, pupil=(1, 1), shine=True)
        _eyeball(eyes, 23.0, 3.0, 2.0, pupil=(-1, 1), shine=True)
        mouth.put([(14, 15), (15, 15), (16, 15), (17, 14), (18, 13)], "o")
    body = (((9, 13), (22, 13)), ((13, 18), (18, 18)), "x", "b")
    layers = _toon(_app_dial(look, ox, oy), Canvas(BIG), (eyes, mouth),
                   lambda c, h: _app_arrow_at(c, h, ox, oy), body,
                   _toon_pixel_poses, look,
                   shadow=(10, 21) if look == "done" else None)
    layers["dial"] = (16.0, 11.0, 7.2)
    return layers


def _toon_disc(over, radius, fill, rim):
    over.disk(16, 11, radius, rim)
    over.disk(16, 11, radius - 0.8, fill)


def _toon_sunny_poses(look, heading):
    if look == "working":
        return RUN_POSES[_stride(heading)]
    if look == "done":
        return ((((3, 11), -1.0), ((28, 6), 2.0)),
                (((11, 25), 2.5), ((20, 25), -2.5)))
    wave = {0: (5, 8), 30: (2, 4), 330: (7, 3), 15: (3, 5), 345: (6, 4)}
    return (((wave.get(heading % 360, wave[0]), -1.5), ((21, 20), -3.5)),
            (((12, 28), 1.0), ((19, 28), -1.0)))


def _toon_sunny(look):
    """Toon Sunny: the Classic four point rose as a rubber-hose head with a
    round face, a show-off who runs, jumps for joy and waves."""
    north = _north_cue(look, "y", "n", "r")
    over = Canvas(BIG)
    _toon_disc(over, 6.2, "c", "o")
    eyes, mouth = Canvas(BIG), Canvas(BIG)
    if look == "working":
        for x in (12, 18):
            eyes.fill(x, 7, x + 1, 10, "o")
            eyes.put([(x + 1, 7)], "w")
        mouth.put([(x, 13) for x in range(12, 20)]
                  + [(13, 14), (18, 14)], "o")
        mouth.put([(x, 14) for x in range(14, 18)], "w")
        mouth.put([(16, 15), (17, 15)], "n")
    elif look == "done":
        for x in (12, 19):
            eyes.put([(x, 7), (x - 1, 8), (x, 8), (x + 1, 8), (x, 9),
                      (x - 1, 10), (x + 1, 10)], "o")
        mouth.put([(x, 12) for x in range(11, 21)]
                  + [(11, 13), (20, 13), (12, 14), (19, 14)]
                  + [(x, 15) for x in range(13, 19)], "o")
        mouth.put([(x, 13) for x in range(12, 20)], "w")
        mouth.put([(x, 14) for x in range(13, 19)], "n")
    else:
        for x in (12, 18):
            eyes.fill(x, 7, x + 2, 9, "o")
            eyes.put([(x, 7)], "w")
            eyes.put([(x - 1, 5), (x, 4), (x + 1, 4), (x + 2, 4),
                      (x + 3, 5)], "o")
        mouth.put([(11, 12), (20, 12)] + [(x, 13) for x in range(12, 20)],
                  "o")
        mouth.put([(x, 14) for x in range(13, 19)], "o")
        mouth.put([(x, 13) for x in range(14, 18)], "w")
    cheeks = Canvas(BIG)
    cheeks.put([(10, 11), (11, 11), (20, 11), (21, 11)], "p")
    for x, y in cheeks.painted():
        over.rows[y][x] = "p"

    def rose(canvas, heading):
        _rose_points(canvas, 16, 11, heading,
                     _star((11.0, 4.6, "m", "i", north, north)))

    body = (((10, 15), (21, 15)), ((14, 18), (17, 18)), "x", "n")
    return _toon(Canvas(BIG), over, (eyes, mouth), rose, body,
                 _toon_sunny_poses, look,
                 shadow=(11, 20) if look == "done" else None)


def _toon_professor_poses(look, heading):
    if look == "working":
        return RUN_POSES[1 - _stride(heading)]
    if look == "done":
        return ((((16, 20), 2.5), ((28, 14), 1.0)),
                (((10, 28), 1.0), ((19, 28), -0.5)))
    wag = {30: 26, 330: 24, 15: 26, 345: 24}.get(heading % 360, 25)
    return ((((9, 20), 2.0), ((wag, 4), -2.0)),
            (((11, 26 if heading % 360 else 28), 1.0), ((20, 28), -1.0)))


def _toon_professor(look):
    """Toon Professor: the Eight Winds rose as a rubber-hose head in square
    glasses, a reader who bows when done and lifts a finger while it
    waits."""
    under, over = Canvas(BIG), Canvas(BIG)
    _ring(under, 16, 11, 7.2, 8.2, "Y")
    north = _north_cue(look, "y", "r", "w")
    _rose_points(under, 16, 11, 0, _star((10.6, 3.2, "w", "z", north, "z"),
                                         (7.0, 2.6, "y", "Y")))
    _toon_disc(over, 6.0, "w", "Y")
    eyes, mouth = Canvas(BIG), Canvas(BIG)
    frame = [(x, 7) for x in range(10, 15)] + [(x, 11) for x in range(10, 15)]
    frame += [(10, y) for y in range(8, 11)] + [(14, y) for y in range(8, 11)]
    frame += [(31 - x, y) for x, y in frame] + [(15, 8), (16, 8)]
    eyes.put(frame, "o")
    if look == "working":
        eyes.put([(12, 10), (19, 10)], "o")
        mouth.put([(13, 14), (14, 14), (15, 14), (16, 14), (17, 13),
                   (18, 13)], "o")
    elif look == "done":
        eyes.put([(11, 9), (12, 8), (13, 9), (18, 9), (19, 8), (20, 9)],
                 "o")
        mouth.put([(12, 12), (13, 13), (14, 14), (15, 14), (16, 14),
                   (17, 14), (18, 13), (19, 12)], "o")
    else:
        eyes.put([(12, 8), (12, 9), (19, 8), (19, 9), (13, 8), (13, 9),
                  (18, 8), (18, 9)], "o")
        eyes.put([(10, 5), (11, 5), (12, 5), (19, 5), (20, 5), (21, 5)],
                 "o")
        mouth.put([(15, 13), (16, 13), (15, 15), (16, 15)], "o")
        mouth.put([(15, 14), (16, 14)], "n")

    def needle(canvas, heading):
        tip, tail = needle_pixels(heading % 360, 8.6, 5.6, 0.8, (16.0, 11.0),
                                  BIG)
        canvas.put(tail, "w")
        canvas.put(tip, "n")

    body = (((9, 15), (23, 15)), ((14, 19), (17, 19)), "x", "h")
    return _toon(under, over, (eyes, mouth), needle, body,
                 _toon_professor_poses, look)


def _toon_captain_poses(look, heading):
    if look == "working":
        return (RUN_POSES[_stride(heading)][0],
                RUN_POSES[1 - _stride(heading)][1])
    if look == "done":
        return ((((12, 20), 4.0), ((24, 4), -2.0)),
                (((14, 28), 0.5), ((17, 28), -0.5)))
    point = {30: 9, 330: 13, 15: 10, 345: 12}.get(heading % 360, 11)
    return ((((2, point), -0.5), ((20, 20), -3.5)),
            (((11, 28), 1.0), ((20, 28), -1.0)))


def _toon_captain(look):
    """Toon Captain: the Mariner rose in its navy ring as a rubber-hose
    head, a hero who salutes when done and points the way while it
    waits."""
    under, over = Canvas(BIG), Canvas(BIG)
    _ring(under, 16, 11, 9.4, 10.4, "i")
    marker = _north_cue(look, "y", "n", "m")
    over.put([(15, 0), (16, 0)], marker)
    _toon_disc(over, 5.8, "c", "i")
    eyes, mouth = Canvas(BIG), Canvas(BIG)
    if look == "working":
        eyes.put([(11, 6), (12, 6), (13, 7), (14, 7), (17, 7), (18, 7),
                  (19, 6), (20, 6)], "o")
        eyes.put([(12, 8), (13, 8), (12, 9), (13, 9), (18, 8), (19, 8),
                  (18, 9), (19, 9)], "o")
        mouth.put([(x, 13) for x in range(13, 19)]
                  + [(x, 15) for x in range(13, 19)]
                  + [(13, 14), (18, 14)], "o")
        mouth.put([(x, 14) for x in range(14, 18)], "w")
    elif look == "done":
        eyes.put([(11, 6), (12, 6), (13, 6), (11, 9), (12, 8), (13, 9)],
                 "o")
        eyes.put([(18, 5), (19, 5), (20, 6), (18, 8), (19, 8), (18, 9),
                  (19, 9)], "o")
        mouth.put([(12, 13), (13, 14), (14, 14), (15, 14), (16, 14),
                   (17, 13), (18, 12), (19, 11)], "o")
    else:
        eyes.put([(11, 6), (12, 6), (13, 6), (18, 4), (19, 4), (20, 5)],
                 "o")
        eyes.fill(12, 8, 13, 10, "o")
        eyes.fill(18, 7, 19, 9, "o")
        eyes.put([(12, 8), (18, 7)], "w")
        mouth.put([(14, 14), (15, 14), (16, 13), (17, 13)], "o")

    def rose(canvas, heading):
        _rose_points(canvas, 16, 11, heading, _star(
            (9.4, 6.6, "m", "i", "r", "n"), (8.6, 6.2, "m", "i"),
            (7.6, 6.0, "c", "z"), spreads=(16, 16, 9)))

    body = (((7, 16), (24, 16)), ((14, 21), (17, 21)), "x", "B")
    return _toon(under, over, (eyes, mouth), rose, body,
                 _toon_captain_poses, look)


# ----- the buddy family: small round buddies that wear a Map App disc on
# the belly and have their face on the head above it. The disc is the Map
# App design drawn at any radius; the arms turn with the arrow, so they
# keep busy while working, go up for a hop when done and wave while
# waiting.

def _map_dial(canvas, cx, cy, radius, look):
    """The Map App disc centred on (cx, cy): a rim in the colour of the look
    and a white face, in the proportions of the 16 pixel Map App."""
    canvas.disk(cx, cy, radius,
                {"done": "b", "waiting": "y"}.get(look, "w"))
    canvas.disk(cx, cy, radius * 6.3 / 7.2, "w")


def _map_arrow(canvas, cx, cy, radius, heading):
    """The Map App arrow for a disc of `radius` centred on (cx, cy): a red
    half to the heading and a grey half away from it."""
    width, length = radius * 2.8 / 7.2, radius * 6.2 / 7.2
    left = _polar(cx, cy, heading - 90, width)
    right = _polar(cx, cy, heading + 90, width)
    _fill_polygon(canvas, [left, _polar(cx, cy, heading, length), right],
                  "n")
    _fill_polygon(canvas, [right, _polar(cx, cy, heading + 180, length),
                           left], "x")


def _thick_line(canvas, a, b, char, bend=0.0):
    """A two pixel wide line from pixel `a` to pixel `b`."""
    _line(canvas, a, b, char, bend)
    _line(canvas, (a[0] + 1, a[1]), (b[0] + 1, b[1]), char, bend)


def _mitt(canvas, x, y, char, big=True):
    """A round hand centred on pixel (x, y); a small one is a single
    pixel."""
    if big:
        canvas.put([(x, y), (x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1),
                    (x + 1, y - 1), (x + 1, y + 1)], char)
    else:
        canvas.put([(x, y)], char)


# A wave for each waiting heading: the waving hand, from rest out and
# back, with the side of the motion marks. Each style is a different wave.
WAVES = {
    "sweep": {0: (5, 9), 30: (2, 12), 330: (7, 5), 15: (3, 10),
              345: (6, 7)},
    "hello": {0: (5, 5), 30: (3, 5), 330: (7, 5), 15: (4, 5), 345: (6, 5)},
    "flap": {0: (6, 10), 30: (5, 7), 330: (6, 13), 15: (5, 8),
             345: (6, 12)},
    "big": {0: (6, 4), 30: (3, 6), 330: (9, 3), 15: (4, 5), 345: (8, 3)},
}

# The wave of a buddy on a 16 pixel grid: the hand swings out past the
# body's left edge.
SMALL_WAVE = {0: (1, 4), 30: (0, 6), 330: (2, 2), 15: (0, 5), 345: (1, 3)}


def _buddy_arms(canvas, look, heading, arms, lift):
    """The arms of a buddy at a heading. `arms` holds the shoulders, the
    resting hands, the arm letter, the wave style and whether the arms are
    thick with round hands."""
    (left, right), (rest_l, rest_r), char, wave, thick = arms
    draw = _thick_line if thick else _line
    up = lambda point: (point[0], point[1] - lift)
    shoulders = (up(left), up(right))
    if look == "working":
        bob = _stride(heading)
        hands = ((rest_l[0], rest_l[1] - bob), (rest_r[0],
                                                rest_r[1] - 1 + bob))
    elif look == "done":
        size = canvas.size
        hands = ((left[0] - 3, left[1] - 6 - lift),
                 (right[0] + 3, right[1] - 6 - lift))
        hands = tuple((min(max(x, 1), size - 2), y) for x, y in hands)
        if size == GRID:
            hands = ((1, 6 - lift), (size - 2, 6 - lift))
    else:
        table = SMALL_WAVE if canvas.size == GRID else WAVES[wave]
        x, y = table.get(heading % 360, table[0])
        hands = ((x, y), (rest_r[0], rest_r[1]))
        if wave == "flap":
            drop = 3 if canvas.size == GRID else 0
            hands = (hands[0], (canvas.size - 1 - x, y + drop))
        if heading % 360 in (30, 330) and canvas.size == BIG:
            side = -1 if heading % 360 == 30 else 1
            mx = x + 3 * side
            canvas.put([(mx, y - 1), (mx + side, y), (mx, y + 1)], "w")
    for shoulder, hand in zip(shoulders, hands):
        draw(canvas, shoulder, hand, char)
        _mitt(canvas, hand[0], hand[1], char, thick)


def _buddy(look, spec):
    """A buddy of the family from `spec`: grid size, the body drawing, the
    disc centre and radius, the arms and the face."""
    size = spec["size"]
    lift = spec["hop"] if look == "done" else 0
    under = Canvas(size)
    spec["body"](under, lift, look)
    cx, cy, radius = spec["dial"]
    cy -= lift
    _map_dial(under, cx, cy, radius, look)
    if look == "done":
        x0, x1 = spec["shadow"]
        under.fill(x0, size - 1, x1, size - 1, "d")
    eyes, mouth = Canvas(size), Canvas(size)
    spec["face"](look, eyes, mouth, lift)
    face = Canvas(size)
    for part in (eyes, mouth):
        for x, y in part.painted():
            face.rows[y][x] = part.get(x, y)
    arms = spec["arms"]

    def draw_turn(canvas, heading):
        _buddy_arms(canvas, look, heading, arms, lift)
        _map_arrow(canvas, cx, cy, radius, heading)

    turn = _turning(draw_turn, size)

    return _with_face({"under": under, "over": Canvas(size), "turn": turn,
                       "size": size, "hub": (cx, cy),
                       "dial": (cx, cy, radius), "eyes": eyes,
                       "mouth": mouth}, face)


def _body_bean(under, lift, look):
    under.ellipse(16, 20 - lift, 7.5, 9.0, "g")
    under.shade(16, 20 - lift, 5.5, 10, "G", 3)
    under.ellipse(7.6, 19 - lift, 2.2, 3.0, ".")
    under.put([(13, 29 - lift), (14, 29 - lift), (18, 29 - lift),
               (19, 29 - lift)], "G")


def _face_bean(look, eyes, mouth, lift):
    y = 14 - lift
    if look == "working":
        eyes.put([(12, y + 1), (13, y + 1), (18, y + 1), (19, y + 1),
                  (12, y - 1), (13, y), (19, y - 1), (18, y)], "o")
        mouth.put([(15, y + 3), (16, y + 4), (17, y + 3)], "o")
    elif look == "done":
        eyes.put([(11, y + 1), (12, y), (13, y), (14, y + 1), (18, y + 1),
                  (19, y), (20, y), (21, y + 1)], "o")
        mouth.put([(14, y + 3), (18, y + 3), (15, y + 4), (16, y + 4),
                   (17, y + 4)], "o")
        mouth.put([(15, y + 3), (16, y + 3), (17, y + 3)], "w")
    else:
        for x in (12, 18):
            eyes.fill(x, y, x + 1, y + 1, "o")
            eyes.put([(x, y)], "w")
        mouth.put([(16, y + 3), (16, y + 4)], "o")


def _body_round(under, lift, look):
    under.disk(16, 20 - lift, 8.0, "p")
    under.shade(16, 20 - lift, 5.5, 8.0, "r", 3)
    under.put([(12, 28 - lift), (13, 28 - lift), (19, 28 - lift),
               (20, 28 - lift)], "r")


def _face_round(look, eyes, mouth, lift):
    y = 14 - lift
    if look == "working":
        eyes.put([(11, y), (12, y + 1), (13, y), (19, y), (20, y + 1),
                  (21, y)], "o")
        mouth.put([(14, y + 3), (15, y + 3), (16, y + 3), (17, y + 2)],
                  "o")
        mouth.put([(15, y + 4)], "n")
    elif look == "done":
        for x in (12, 20):
            eyes.put([(x, y - 1), (x - 1, y), (x, y), (x + 1, y),
                      (x, y + 1)], "o")
        mouth.put([(13, y + 2), (19, y + 2)] + [(x, y + 3)
                                                for x in range(14, 19)],
                  "o")
    else:
        for x in (11, 19):
            eyes.fill(x, y - 1, x + 2, y + 1, "o")
            eyes.put([(x, y - 1)], "w")
        mouth.put([(15, y + 3), (16, y + 3), (17, y + 3), (15, y + 4),
                   (17, y + 4), (16, y + 5)], "o")


def _body_pear(under, lift, look):
    under.ellipse(16, 15 - lift, 5.0, 4.6, "v")
    under.ellipse(16, 22.5 - lift, 8.0, 6.5, "v")
    under.shade(16, 22.5 - lift, 4.5, 9, "V", 3)
    under.put([(12, 29 - lift), (13, 29 - lift), (19, 29 - lift),
               (20, 29 - lift)], "V")


def _face_pear(look, eyes, mouth, lift):
    y = 14 - lift
    if look == "working":
        eyes.put([(14, y), (18, y), (13, y - 1), (19, y - 1)], "o")
        mouth.put([(15, y + 2), (16, y + 2), (17, y + 2)], "o")
        mouth.put([(16, y + 3)], "n")
    elif look == "done":
        eyes.put([(13, y), (14, y - 1), (15, y), (17, y), (18, y - 1),
                  (19, y)], "o")
        mouth.put([(15, y + 2), (16, y + 3), (17, y + 2)], "o")
        mouth.put([(16, y + 2)], "n")
    else:
        eyes.fill(14, y - 1, 14, y, "o")
        eyes.fill(18, y - 1, 18, y, "o")
        eyes.put([(13, y - 3), (14, y - 3), (18, y - 3), (19, y - 3)], "o")
        mouth.put([(16, y + 2), (15, y + 3), (17, y + 3), (16, y + 4)],
                  "o")


def _body_legs(under, lift, look):
    under.disk(16, 18 - lift, 7.5, "s")
    under.shade(16, 18 - lift, 5, 7.5, "S", 3)
    for x in (13, 19):
        under.fill(x, 25 - lift, x, 28 - lift, "S")
        under.put([(x - 1, 29 - lift), (x, 29 - lift), (x + 1, 29 - lift)],
                  "S")


def _face_legs(look, eyes, mouth, lift):
    y = 13 - lift
    if look == "working":
        eyes.put([(11, y), (12, y), (13, y), (19, y), (20, y), (21, y)], "o")
        eyes.put([(12, y + 1), (20, y + 1)], "o")
        mouth.put([(14, y + 3), (15, y + 3), (16, y + 3), (17, y + 3),
                   (18, y + 3)], "o")
    elif look == "done":
        eyes.put([(11, y + 1), (12, y + 1), (13, y + 1), (19, y + 1),
                  (20, y + 1), (21, y + 1), (11, y), (13, y), (19, y),
                  (21, y)], "o")
        mouth.put([(13, y + 3), (14, y + 4), (15, y + 4), (16, y + 4),
                   (17, y + 4), (18, y + 3)], "o")
        mouth.put([(15, y + 3), (16, y + 3)], "n")
    else:
        for x in (12, 20):
            eyes.fill(x - 1, y - 1, x, y + 1, "o")
            eyes.put([(x, y - 1)], "w")
        mouth.put([(16, y + 3), (15, y + 4), (17, y + 4)], "o")


def _body_stubby(under, lift, look):
    top = 12 - lift
    under.fill(9, top + 2, 23, top + 15, "y")
    under.fill(11, top, 21, top + 17, "y")
    under.fill(10, top + 1, 22, top + 16, "y")
    under.fill(9, top + 12, 23, top + 15, "Y")
    under.fill(11, top + 16, 21, top + 17, "Y")
    under.put([(12, top + 18), (13, top + 18), (19, top + 18),
               (20, top + 18)], "Y")


def _face_stubby(look, eyes, mouth, lift):
    y = 15 - lift
    if look == "working":
        eyes.put([(12, y), (13, y), (18, y), (19, y), (12, y - 2),
                  (13, y - 2), (18, y - 2), (19, y - 2)], "o")
        mouth.put([(15, y + 2), (16, y + 2)], "o")
        mouth.put([(16, y + 3)], "n")
    elif look == "done":
        eyes.put([(11, y), (12, y - 1), (13, y - 1), (14, y), (17, y),
                  (18, y - 1), (19, y - 1), (20, y)], "o")
        mouth.put([(14, y + 2), (15, y + 2), (16, y + 2), (17, y + 2),
                   (14, y + 3), (17, y + 3), (15, y + 4), (16, y + 4)],
                  "o")
    else:
        for x in (12, 18):
            eyes.fill(x, y - 1, x + 1, y, "o")
            eyes.put([(x + 1, y - 1)], "w")
            eyes.put([(x - 1, y - 3), (x, y - 3), (x + 1, y - 3),
                      (x + 2, y - 3)], "o")
        mouth.put([(14, y + 3), (15, y + 2), (16, y + 2), (17, y + 2),
                   (18, y + 3)], "o")


def _body_antenna(under, lift, look):
    under.ellipse(16, 20 - lift, 7.0, 8.0, "b")
    under.shade(16, 20 - lift, 4.5, 8.5, "B", 3)
    _line(under, (16, 12 - lift), (18, 7 - lift), "B", 1.0)
    under.disk(18.5, 6.5 - lift, 1.6, _north_cue(look, "y", "n", "B"))
    under.put([(13, 28 - lift), (14, 28 - lift), (18, 28 - lift),
               (19, 28 - lift)], "B")


def _face_antenna(look, eyes, mouth, lift):
    y = 15 - lift
    if look == "working":
        eyes.put([(12, y), (13, y), (19, y), (20, y), (12, y + 1),
                  (20, y + 1)], "o")
        mouth.put([(15, y + 3), (16, y + 3), (17, y + 3), (16, y + 2)],
                  "o")
    elif look == "done":
        eyes.put([(12, y + 1), (13, y), (14, y + 1), (18, y + 1), (19, y),
                  (20, y + 1)], "o")
        mouth.put([(14, y + 3), (15, y + 3), (16, y + 3), (17, y + 3),
                   (18, y + 3), (15, y + 4), (16, y + 4), (17, y + 4)], "o")
    else:
        for x in (12, 19):
            eyes.fill(x, y - 1, x + 1, y + 1, "o")
            eyes.put([(x, y - 1), (x + 1, y + 1)], "w")
        mouth.put([(15, y + 3), (16, y + 3), (17, y + 3), (15, y + 4),
                   (16, y + 4), (17, y + 4)], "o")
        mouth.put([(16, y + 4)], "n")


def _body_mini(under, lift, look):
    under.disk(8, 9.5 - lift, 6.0, "k")
    under.shade(8, 9.5 - lift, 4, 6, "K", 2)


def _face_mini(look, eyes, mouth, lift):
    y = 6 - lift
    if look == "working":
        eyes.put([(5, y), (6, y), (9, y), (10, y)], "o")
        mouth.put([(7, y + 2), (8, y + 2), (9, y + 1)], "o")
    elif look == "done":
        eyes.put([(4, y), (5, y - 1), (6, y), (9, y), (10, y - 1),
                  (11, y)], "o")
        mouth.put([(6, y + 1), (7, y + 2), (8, y + 2), (9, y + 1)], "o")
        mouth.put([(7, y + 1), (8, y + 1)], "w")
    else:
        eyes.put([(5, y - 1), (5, y), (10, y - 1), (10, y)], "o")
        mouth.put([(7, y + 2), (8, y + 2), (7, y + 1), (8, y + 1)], "n")


def _body_mochi(under, lift, look):
    under.ellipse(8, 11 - lift, 7.0, 5.0, "l")
    under.shade(8, 11 - lift, 3.5, 7, "V", 3)


def _face_mochi(look, eyes, mouth, lift):
    y = 8 - lift
    if look == "working":
        eyes.put([(3, y), (4, y + 1), (12, y), (11, y + 1)], "o")
        mouth.put([(7, y + 1), (8, y + 2)], "o")
    elif look == "done":
        eyes.put([(2, y + 1), (3, y), (4, y), (5, y + 1), (10, y + 1),
                  (11, y), (12, y), (13, y + 1)], "o")
        mouth.put([(7, y + 1), (8, y + 1)], "n")
        mouth.put([(6, y), (9, y)], "o")
    else:
        eyes.put([(4, y - 1), (4, y), (11, y - 1), (11, y), (3, y - 2),
                  (12, y - 2)], "o")
        mouth.put([(7, y), (8, y), (7, y + 1), (8, y + 1)], "o")
        mouth.put([(8, y)], "w")


BUDDIES = {
    "buddy_bean": ("Bean", {
        "size": BIG, "hop": 2, "body": _body_bean, "face": _face_bean,
        "dial": (16.0, 23.0, 4.6), "shadow": (12, 20),
        "arms": (((9, 20), (22, 20)), ((6, 24), (25, 24)), "g", "sweep",
                 True)}),
    "buddy_round": ("Ball", {
        "size": BIG, "hop": 3, "body": _body_round, "face": _face_round,
        "dial": (16.0, 23.5, 4.0), "shadow": (11, 21),
        "arms": (((9, 21), (22, 21)), ((5, 23), (26, 23)), "p", "big",
                 True)}),
    "buddy_pear": ("Pear", {
        "size": BIG, "hop": 2, "body": _body_pear, "face": _face_pear,
        "dial": (16.0, 23.0, 4.8), "shadow": (11, 21),
        "arms": (((9, 21), (22, 21)), ((6, 25), (25, 25)), "v", "hello",
                 True)}),
    "buddy_legs": ("Sprinter", {
        "size": BIG, "hop": 3, "body": _body_legs, "face": _face_legs,
        "dial": (16.0, 21.5, 3.8), "shadow": (11, 21),
        "arms": (((10, 18), (21, 18)), ((6, 21), (25, 21)), "S", "sweep",
                 False)}),
    "buddy_stubby": ("Brick", {
        "size": BIG, "hop": 2, "body": _body_stubby, "face": _face_stubby,
        "dial": (16.0, 24.0, 4.2), "shadow": (10, 22),
        "arms": (((9, 20), (22, 20)), ((7, 22), (24, 22)), "Y", "flap",
                 True)}),
    "buddy_antenna": ("Beeper", {
        "size": BIG, "hop": 2, "body": _body_antenna, "face": _face_antenna,
        "dial": (16.0, 24.0, 4.0), "shadow": (12, 20),
        "arms": (((9, 20), (22, 20)), ((6, 23), (25, 23)), "b", "big",
                 True)}),
    "buddy_mini": ("Peanut", {
        "size": GRID, "hop": 1, "body": _body_mini, "face": _face_mini,
        "dial": (8.0, 11.5, 3.0), "shadow": (5, 10),
        "arms": (((3, 10), (12, 10)), ((1, 12), (14, 12)), "K", "sweep",
                 False)}),
    "buddy_mochi": ("Mochi", {
        "size": GRID, "hop": 1, "body": _body_mochi, "face": _face_mochi,
        "dial": (8.0, 13.0, 2.6), "shadow": (3, 12),
        "arms": (((2, 11), (13, 11)), ((1, 14), (14, 14)), "V", "flap",
                 False)}),
}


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
    "explorer": {"name": "Explorer", "short": "Explorer", "draw": _explorer},
    "sprout": {"name": "Sprout", "short": "Sprout", "draw": _sprout},
    "watch": {"name": "Watch", "short": "Watch", "draw": _watch},
    "pin": {"name": "Pin", "short": "Pin", "draw": _pin},
    "retro": {"name": "Retro", "short": "Retro", "draw": _retro},
    "rose": {"name": "Rose", "short": "Rose", "draw": _rose},
    "slime": {"name": "Slime", "short": "Slime", "draw": _slime},
    "lantern": {"name": "Lantern", "short": "Lantern", "draw": _lantern},
    "scout": {"name": "Scout", "short": "Scout", "draw": _scout},
    "chibi_big": {"name": "Chibi 32", "short": "Chibi-32",
                  "draw": _chibi_big},
    "rose_classic": {"name": "Classic", "short": "Classic",
                     "draw": _rose_classic},
    "rose_eight": {"name": "Eight Winds", "short": "Eight-Winds",
                   "draw": _rose_eight},
    "rose_mariner": {"name": "Mariner", "short": "Mariner",
                     "draw": _rose_mariner},
    "rose_fleur": {"name": "Fleur", "short": "Fleur", "draw": _rose_fleur},
    "rose_bearing": {"name": "Bearing", "short": "Bearing",
                     "draw": _rose_bearing},
    "rose_antique": {"name": "Antique", "short": "Antique",
                     "draw": _rose_antique},
    "rose_brass": {"name": "Brass", "short": "Brass", "draw": _rose_brass},
    "rose_app": {"name": "Map App", "short": "Map-App", "draw": _rose_app},
    "rose_little": {"name": "Little Rose", "short": "Little-Rose",
                    "draw": _rose_little},
    "rose_face": {"name": "Rose Face", "short": "Rose-Face",
                  "draw": _rose_face},
    "char_cardinal": {"name": "Cardinal", "short": "Cardinal",
                      "draw": _char_cardinal},
    "char_navigator": {"name": "Navigator", "short": "Navigator",
                       "draw": _char_navigator},
    "char_skipper": {"name": "Skipper", "short": "Skipper",
                     "draw": _char_skipper},
    "char_fleur": {"name": "Fleur", "short": "Fleur", "draw": _char_fleur},
    "char_bezel": {"name": "Bezel", "short": "Bezel", "draw": _char_bezel},
    "char_sage": {"name": "Sage", "short": "Sage", "draw": _char_sage},
    "char_brassy": {"name": "Brassy", "short": "Brassy",
                    "draw": _char_brassy},
    "char_dot": {"name": "Dot", "short": "Dot", "draw": _char_dot},
    "char_twirl": {"name": "Twirl", "short": "Twirl", "draw": _char_twirl},
    "char_zephyr": {"name": "Zephyr", "short": "Zephyr",
                    "draw": _char_zephyr},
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
# Ten more designs, each with its own outline: an explorer hat, an antenna
# mascot, a pocket watch, a flat two colour pin, four handheld greens, a wind
# rose, a slime, a lantern, a scout with a backpack and a 32 by 32 chibi.
MORE_ORDER = ("explorer", "sprout", "watch", "pin", "retro", "rose", "slime",
              "lantern", "scout", "chibi_big")
# Compass roses as drawn on maps and nautical charts.
ROSE_ORDER = ("rose_classic", "rose_eight", "rose_mariner", "rose_fleur",
              "rose_bearing", "rose_antique", "rose_brass", "rose_app",
              "rose_little", "rose_face")
# The compass roses as characters, each from one rose style.
CHARACTER_ORDER = ("char_cardinal", "char_navigator", "char_skipper",
                   "char_fleur", "char_bezel", "char_sage", "char_brassy",
                   "char_dot", "char_twirl", "char_zephyr")

FACE_NAMES = {"face_sunny": "Sunny", "face_professor": "Professor",
              "face_captain": "Captain", "face_princess": "Princess",
              "face_grumpy": "Grumpy", "face_grandpa": "Grandpa",
              "face_baron": "Baron", "face_pixel": "Pixel",
              "face_zippy": "Zippy", "face_sleepy": "Sleepy"}
for _rose, (_key, _draw_face, _disc) in ROSE_FACES.items():
    VARIANTS[_key] = {"name": FACE_NAMES[_key], "short": FACE_NAMES[_key],
                      "draw": _rose_with_face(_rose, _draw_face, _disc),
                      "rose": _rose}
# Each plain rose with its own face, in the order of the roses.
FACE_ROSE_ORDER = tuple(ROSE_FACES[rose][0] for rose in ROSE_ORDER)

# Pixel with its eyes outside the dial, then the rubber-hose cartoon
# characters. `base` names the design each one grows from.
TOON_DESIGNS = (
    ("pixel_peek", "Pixel Peek", _pixel_peek, "face_pixel"),
    ("pixel_stalks", "Pixel Stalks", _pixel_stalks, "face_pixel"),
    ("pixel_wide", "Pixel Wide", _pixel_wide, "face_pixel"),
    ("pixel_buddy", "Pixel Buddy", _pixel_buddy, "face_pixel"),
    ("toon_pixel", "Toon Pixel", _toon_pixel, "face_pixel"),
    ("toon_sunny", "Toon Sunny", _toon_sunny, "face_sunny"),
    ("toon_professor", "Toon Professor", _toon_professor, "face_professor"),
    ("toon_captain", "Toon Captain", _toon_captain, "face_captain"),
)
for _key, _name, _draw, _base in TOON_DESIGNS:
    VARIANTS[_key] = {"name": _name, "short": _name.replace(" ", "-"),
                      "draw": lru_cache(maxsize=None)(_draw), "base": _base}
PIXEL_ORDER = tuple(key for key, *_ in TOON_DESIGNS
                    if key.startswith("pixel_"))
TOON_ORDER = tuple(key for key, *_ in TOON_DESIGNS
                   if key.startswith("toon_"))
for _key, (_name, _spec) in BUDDIES.items():
    VARIANTS[_key] = {
        "name": _name, "short": _name, "base": "pixel_buddy",
        "draw": lru_cache(maxsize=None)(
            lambda look, spec=_spec: _buddy(look, spec))}
# The small buddies of the Pixel Buddy family.
BUDDY_ORDER = tuple(BUDDIES)


LAYER_DEFAULTS = {"size": GRID, "hub": (HUB, HUB), "half_width": 0.55,
                  "tip": "n", "mark": "y"}


def parts(variant, look):
    """The layers of one look: under, over, the needle size and tail letter.
    A design can also set its grid `size`, the needle's `hub`, `half_width`
    and `tip` letter, and the `mark` letter of its corner marks; the defaults
    are LAYER_DEFAULTS."""
    if variant not in VARIANTS or look not in LOOKS:
        raise ValueError("unknown variant or look: %r %r" % (variant, look))
    layers = dict(LAYER_DEFAULTS)
    layers.update(VARIANTS[variant]["draw"](look))
    return layers


def grid_size(variant):
    """The side of a variant's grid in pixels."""
    return parts(variant, "done")["size"]


def needle_canvas(variant, look, heading):
    """The turning part of a look at a heading as a canvas: the design's
    `turn` layer when it has one (a whole rose that turns), otherwise the
    needle, tip in the variant's tip letter ('n' unless it sets one) and tail
    in its tail letter."""
    layers = parts(variant, look)
    if "turn" in layers:
        canvas = Canvas(layers["size"])
        canvas.rows = [list(row) for row in layers["turn"](heading % 360)]
        return canvas
    tip, tail = needle_pixels(heading % 360, layers["fwd"], layers["back"],
                              layers["half_width"], layers["hub"],
                              layers["size"])
    canvas = Canvas(layers["size"])
    canvas.put(tail, layers["tail"])
    canvas.put(tip, layers["tip"])
    return canvas


def sprite(variant, look, heading=None):
    """A look as one string of palette letters for each row of its grid.
    `heading` is the needle's heading in degrees; None uses the look's own
    resting heading."""
    layers = parts(variant, look)
    heading = LOOK_HEADING[look] if heading is None else heading
    out = Canvas(layers["size"])
    for canvas in (layers["under"], needle_canvas(variant, look, heading),
                   layers["over"]):
        for x, y in canvas.painted():
            out.rows[y][x] = canvas.get(x, y)
    out.put_clear(corner_marks(look, layers["size"]), layers["mark"])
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


def mark_group(look, letter="y", size=GRID):
    pixels = corner_marks(look, size)
    if not pixels:
        return ""
    canvas = Canvas(size)
    canvas.put(pixels, letter)
    return '<g data-mark="%s">%s%s</g>' % (
        look, rects(canvas.lines()), _animate(*MARK_BLINK[look]))


def sprite_group(variant, look, x=0, y=0, scale=1, animated=True):
    """A look as an SVG group drawn at (x, y) at `scale` user units for each
    pixel. The group sets its own stroke and shape rendering so the page's
    picture styles do not outline the pixels."""
    layers = parts(variant, look)
    needle = (needle_frames(variant, look) if animated else
              '<g>%s</g>' % rects(
                  needle_canvas(variant, look, LOOK_HEADING[look]).lines()))
    marks = (mark_group(look, layers["mark"], layers["size"]) if animated
             else '<g>%s</g>' % rects(_marks_canvas(
                 look, layers["mark"], layers["size"]).lines()))
    return ('<g transform="translate(%s %s) scale(%s)" '
            'shape-rendering="crispEdges" stroke="none" '
            'data-variant="%s" data-look="%s">%s%s%s%s</g>' % (
                x, y, scale, variant, look, rects(layers["under"].lines()),
                needle, rects(layers["over"].lines()), marks))


def _marks_canvas(look, letter="y", size=GRID):
    canvas = Canvas(size)
    canvas.put(corner_marks(look, size), letter)
    return canvas


def placed_group(variant, look, x, y, scale):
    """A look drawn where a 16 by 16 look at `scale` would sit. A larger grid
    is drawn at the scale that gives it the same footprint; where no whole
    scale does, it is drawn at 1x, grown up and to the left from the same
    bottom edge."""
    size = grid_size(variant)
    fit, rest = divmod(scale * GRID, size)
    if fit and not rest:
        return sprite_group(variant, look, x, y, fit)
    extra = size - GRID * scale
    return sprite_group(variant, look, x - extra // 2, y - extra, 1)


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
        parts_.append(placed_group(variant, look, left + 16, 10, 8))
        parts_.append(placed_group(variant, look, left + 20, 150, 4))
        parts_.append(placed_group(variant, look, left + 116, 198, 1))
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


def choice_picture(order=None, pid="choice"):
    """The done look of each variant in `order` (every variant when None) at
    6x, in rows of five. `pid` names the picture."""
    if order is None:
        order = (BUDDY_ORDER + PIXEL_ORDER + TOON_ORDER + FACE_ROSE_ORDER
                 + CHARACTER_ORDER
                 + ROSE_ORDER + ALL_ORDER + SIMPLE_ORDER + CHIBI_ORDER
                 + MORE_ORDER)
    cell, row_h, per_row = 150, 150, 5
    width = cell * per_row
    height = row_h * (-(-len(order) // per_row))
    parts_ = ['<rect x="2" y="2" width="%d" height="%d" rx="6" fill="%s" '
              'stroke="%s"/>' % (width - 4, height - 4,
                                 PAGE_COLOURS["surface"], PAGE_COLOURS["border"])]
    for c, variant in enumerate(order):
        left, top = (c % per_row) * cell, (c // per_row) * row_h
        parts_.append(placed_group(variant, "done", left + 27, top + 12, 6))
        parts_.append(_text(left + cell / 2, top + row_h - 12,
                            VARIANTS[variant]["short"], size=15))
    return ('<svg id="pic-%s" role="img" aria-label="The done look of '
            'every compass character variant side by side" '
            'viewBox="0 0 %d %d">%s</svg>' % (pid, width, height,
                                              "".join(parts_)))


def pair_picture(face):
    """The design `face` grows from above `face` itself: a plain rose above
    the rose with its face, or a face above a design built on it. A row for
    each, the three looks at 8x, and the three looks of `face` at 1x beside
    its row."""
    rose = VARIANTS[face].get("rose") or VARIANTS[face]["base"]
    label_w, cell, big, gap = 150, 140, 128, 14
    width = label_w + 3 * cell + 120
    height = 30 + 2 * (big + gap)
    parts_ = ['<rect x="2" y="2" width="%d" height="%d" rx="6" fill="%s" '
              'stroke="%s"/>' % (width - 4, height - 4,
                                 PAGE_COLOURS["surface"],
                                 PAGE_COLOURS["border"])]
    for c, look in enumerate(LOOKS):
        parts_.append(_text(label_w + c * cell + cell / 2, 22,
                            LOOK_NAMES[look], size=16))
    for r, variant in enumerate((rose, face)):
        top = 30 + r * (big + gap)
        parts_.append(_text(label_w - 12, top + big // 2 + 6,
                            VARIANTS[variant]["name"], size=18,
                            anchor="end"))
        for c, look in enumerate(LOOKS):
            parts_.append(placed_group(variant, look,
                                       label_w + c * cell + (cell - big) // 2,
                                       top, 8))
    size = grid_size(face)
    strip_left = label_w + 3 * cell + 8
    for c, look in enumerate(LOOKS):
        parts_.append(sprite_group(face, look, strip_left + c * (size + 4),
                                   30 + big + gap + big // 2 - size // 2, 1))
    parts_.append(_text(strip_left + 50, 30 + 2 * big + gap - 2, "1x",
                        size=16))
    return ('<svg id="pic-%s" role="img" aria-label="%s above %s, '
            'in three looks" viewBox="0 0 %d %d"><title>%s above '
            '%s</title>%s</svg>' % (
                face.replace("_", "-"), VARIANTS[rose]["name"],
                VARIANTS[face]["name"], width, height, VARIANTS[rose]["name"],
                VARIANTS[face]["name"], "".join(parts_)))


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


def gallery_picture(order, pid, what):
    """Designs side by side: a column for each, the three looks at 4x one
    under another and the three looks at 1x below. `pid` names the picture
    and `what` describes the designs in its accessible name."""
    cell, label_w, big, strip = 112, 150, 64, 44
    top = 10
    width = label_w + cell * len(order)
    height = top + 3 * (big + 12) + strip + 36
    parts_ = ['<rect x="2" y="2" width="%d" height="%d" rx="6" fill="%s" '
              'stroke="%s"/>' % (width - 4, height - 4,
                                 PAGE_COLOURS["surface"], PAGE_COLOURS["border"])]
    for r, look in enumerate(LOOKS):
        parts_.append(_text(label_w - 12, top + r * (big + 12) + big // 2 + 5,
                            LOOK_NAMES[look], size=16, anchor="end"))
    strip_top = top + 3 * (big + 12) + 4
    parts_.append(_text(label_w - 12, strip_top + 22, "1x", size=16,
                        anchor="end"))
    for c, variant in enumerate(order):
        left = label_w + c * cell + (cell - big) // 2
        for r, look in enumerate(LOOKS):
            parts_.append(placed_group(variant, look, left,
                                       top + r * (big + 12), 4))
        size = grid_size(variant)
        step = size + 4
        first = label_w + c * cell + (cell - 3 * step + 4) // 2
        for r, look in enumerate(LOOKS):
            parts_.append(sprite_group(variant, look, first + r * step,
                                       strip_top + 32 - size, 1))
        parts_.append(_text(label_w + c * cell + cell / 2, height - 12,
                            VARIANTS[variant]["name"], size=16))
    return ('<svg id="pic-%s" role="img" aria-label="%s, three looks each, at '
            '4x and 1x" viewBox="0 0 %d %d"><title>%s</title>%s</svg>' % (
                pid, html.escape(what), width, height, html.escape(what),
                "".join(parts_)))


def more_picture():
    """All ten more designs side by side, three looks each at 4x and 1x."""
    return gallery_picture(MORE_ORDER, "more", "Ten more compass character "
                           "designs")


def preview_page():
    """A page that draws every look of every variant at true pixel sizes:
    1x (one screen pixel for each grid pixel), 4x and 8x, on the page's dark
    colours."""
    rows = []
    for variant in (BUDDY_ORDER + PIXEL_ORDER + TOON_ORDER + FACE_ROSE_ORDER
                    + CHARACTER_ORDER + ROSE_ORDER + ALL_ORDER + SIMPLE_ORDER
                    + CHIBI_ORDER + MORE_ORDER):
        cells = []
        size = grid_size(variant)
        for look in LOOKS:
            sizes = "".join(
                '<svg width="%d" height="%d" viewBox="0 0 %d %d">%s</svg>' % (
                    size * s, size * s, size, size,
                    sprite_group(variant, look, 0, 0, 1))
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

OVERVIEW = ("You decide which compass character Compass uses on the "
            "review pages: a small buddy of the Pixel Buddy family that "
            "wears the Map App disc on its belly, or Pixel Buddy itself.")

BUDDY_LINES = [
    "Each buddy is a small round creature with the Map App disc and arrow "
    "on its belly and its face on its head above the disc.",
    "The six larger buddies fill about half of a 32 by 32 grid; Peanut and "
    "Mochi are drawn on 16 by 16.",
    "Working: the arrow spins and the arms bob. Done: the arrow points "
    "north, the disc rim turns blue, arms go up and the buddy hops. "
    "Waiting: the rim turns amber and a long arm waves past the body, with "
    "motion marks at each swing.",
    "Pixel Buddy stays on the page to compare.",
]

BUDDY_SECTIONS = {
    "buddy_bean": [
        "Bean: a green bean with a dent in its side and little feet.",
        "Working: frowning brows and a small v mouth. Done: closed happy "
        "eyes and a toothy smile. Waiting: shining eyes, a small open mouth "
        "and a slow sweeping wave.",
    ],
    "buddy_round": [
        "Ball: a pink ball with tiny feet.",
        "Working: squinting eyes and a smirk, tongue out. Done: star eyes "
        "and a wide smile. Waiting: big shining eyes, an open mouth and a "
        "high wave over its head.",
    ],
    "buddy_pear": [
        "Pear: a violet pear, small on top and wide at the bottom, with "
        "close set eyes.",
        "Working: worried brows, a flat mouth and tongue. Done: happy "
        "eyes and a smile with its tongue out. Waiting: tall eyes, raised "
        "brows and a side to side wave above its head.",
    ],
    "buddy_legs": [
        "Sprinter: a teal ball on two thin legs with thin arms.",
        "Working: sleepy lidded eyes and a straight mouth. Done: happy eyes "
        "and an open grin. Waiting: big shining eyes, a surprised mouth "
        "and a sweeping wave.",
    ],
    "buddy_stubby": [
        "Brick: a square gold buddy with stubby arms.",
        "Working: square eyes under flat brows and its tongue out. Done: "
        "happy eyes and a wide open mouth. Waiting: raised brows, a frown "
        "and both arms flapping above its head.",
    ],
    "buddy_antenna": [
        "Beeper: a blue buddy with an antenna whose tip lights gold when "
        "done and red while it waits.",
        "Working: wide flat eyes and a pursed mouth. Done: happy eyes and a "
        "big smile. Waiting: shining eyes, an open mouth and a high wave.",
    ],
    "buddy_mini": [
        "Peanut: a khaki buddy drawn on 16 by 16 pixels.",
        "Working: flat eyes and a small mouth. Done: happy eyes, a toothy "
        "smile and arms up. Waiting: tall eyes, a red open mouth and a wave "
        "out past its side.",
    ],
    "buddy_mochi": [
        "Mochi: a soft, wide lilac buddy drawn on 16 by 16 pixels.",
        "Working: slanted eyes and a small mouth. Done: happy eyes, a "
        "tongue and arms up. Waiting: eyes up under raised brows, an open "
        "mouth and both arms flapping.",
    ],
}

BUDDY_HEADLINES = {
    "buddy_bean": "Bean is a small green bean buddy with a slow sweeping "
                  "wave.",
    "buddy_round": "Ball is a small pink ball buddy with a high wave.",
    "buddy_pear": "Pear is a small violet pear buddy that waves side to "
                  "side.",
    "buddy_legs": "Sprinter is a small teal buddy on thin legs.",
    "buddy_stubby": "Brick is a small square gold buddy that flaps both "
                    "arms.",
    "buddy_antenna": "Beeper is a small blue buddy with an antenna that "
                     "lights up.",
    "buddy_mini": "Peanut is a buddy drawn on 16 by 16 pixels.",
    "buddy_mochi": "Mochi is a soft wide buddy drawn on 16 by 16 pixels.",
}

BUDDY_CHOICE_NOTE = ("Beeper is the one to pick: it is small, its high wave "
                     "reads at once, and its antenna tip lights gold or "
                     "red with the state.")

BUDDY_RECOMMENDED = "Beeper"

TOON_LINES = [
    "Pixel keeps the Map App disc and arrow and moves its eyes outside the "
    "dial: over the rim, on stalks, out at the sides or on a body.",
    "The cartoon characters are compass heads on thin bendy rubber-hose "
    "arms and legs with white gloves and shoes, in a 1930s cartoon style "
    "drawn as our own design.",
    "Working: the arrow, needle or rose turns while a cartoon runs. Done: "
    "a happy face and a jump, a kick, a bow or a salute. Waiting: big eyes "
    "on you with a wave, a foot tap, a raised finger or a pointing arm.",
    "Sunny, Professor and Captain stay as they are next to their cartoon "
    "characters.",
]

TOON_SECTIONS = {
    "pixel_peek": [
        "Pixel Peek: two big eyeballs peek over the top rim of the disc.",
        "Working: heavy lids, eyes down on the arrow, tongue out. Done: "
        "closed happy eyes, a wide grin and a hop. Waiting: shining eyes, "
        "raised brows and a small o mouth.",
    ],
    "pixel_stalks": [
        "Pixel Stalks: its eyes sit on two bendy stalks that grow from the "
        "rim.",
        "Working: the stalks bend in and the eyes watch the arrow. Done: the "
        "stalks spread, happy eyes, an open grin and a hop. Waiting: tall "
        "stalks and big shining eyes.",
    ],
    "pixel_wide": [
        "Pixel Wide: two wide set eyes on short stems out at its sides.",
        "Working: half lidded eyes look in at the arrow. Done: happy eyes, a "
        "smile and a hop. Waiting: eyes up under raised brows and a tall "
        "open mouth.",
    ],
    "pixel_buddy": [
        "Pixel Buddy: a round blue buddy that wears the disc on its belly, "
        "with its face on its head.",
        "Working: focused flat eyes under frowning brows. Done: happy eyes, "
        "arms out and a hop. Waiting: shining eyes, raised brows and a "
        "wave.",
    ],
    "toon_pixel": [
        "Toon Pixel: the Map App disc as a cartoon head, its eyes on top of "
        "the rim at each side.",
        "Working: it runs with its tongue out. Done: a grin, arms up and a "
        "high kick. Waiting: hands on hips, a tapping foot and a smirk.",
    ],
    "toon_sunny": [
        "Toon Sunny: the Classic four point rose as a cartoon head with "
        "Sunny's round face, a show-off.",
        "Working: it runs with a grin and its tongue out. Done: star eyes, a "
        "huge open grin and a jump. Waiting: arched brows, a cheesy smile "
        "and a big wave.",
    ],
    "toon_professor": [
        "Toon Professor: the Eight Winds rose and needle as a cartoon head "
        "in square glasses.",
        "Working: it runs, eyes down, mouth pulled aside. Done: closed eyes, "
        "a neat smile and a bow. Waiting: wide eyes, raised brows, a small o "
        "mouth, a wagging finger and a tapping foot.",
    ],
    "toon_captain": [
        "Toon Captain: the Mariner rose in its navy ring as a cartoon head "
        "with thick brows.",
        "Working: it runs, brows down, teeth clenched. Done: a wink, a smirk "
        "and a salute. Waiting: one brow up, a side smirk and an arm that "
        "points the way.",
    ],
}

TOON_HEADLINES = {
    "pixel_peek": "Pixel Peek has big eyes that peek over the top of its "
                  "dial.",
    "pixel_stalks": "Pixel Stalks has its eyes on two bendy stalks.",
    "pixel_wide": "Pixel Wide has wide set eyes out at the sides of its "
                  "dial.",
    "pixel_buddy": "Pixel Buddy is a round buddy that wears the dial on its "
                   "belly.",
    "toon_pixel": "Toon Pixel is Pixel as a rubber-hose cartoon with eyes on "
                  "its rim.",
    "toon_sunny": "Toon Sunny is Sunny as a rubber-hose cartoon that jumps "
                  "and waves.",
    "toon_professor": "Toon Professor is the Professor as a rubber-hose "
                      "cartoon that bows.",
    "toon_captain": "Toon Captain is the Captain as a rubber-hose cartoon "
                    "that salutes.",
}

TOON_CHOICE_NOTE = ("Toon Pixel is the one to pick: it keeps the Map App "
                    "disc and arrow, puts the eyes outside the dial, and its "
                    "running, kick and foot tap show the state at a "
                    "glance.")

TOON_RECOMMENDED = "Toon-Pixel"

# The designs the page offers, in the order it shows them.
PAGE_ORDER = (PIXEL_ORDER + TOON_ORDER
              + ("face_sunny", "face_professor", "face_captain"))

CHARACTER_LINES = [
    "Ten characters, each made from one compass rose style, so the rose "
    "stays what you see first: rose points become a hat, arms, a gown or "
    "feet, and a face sits in the middle or above the needle.",
    "Working: the character is busy and focused: it turns its rose, ring, "
    "letters or needle with half closed eyes under a frown.",
    "Done: the rose or needle points north, the face smiles with closed "
    "eyes, a north cue lights up and most of them hop with a shadow below. "
    "Waiting on you: it looks out at you with wide eyes and lifted brows, "
    "the rose wobbles, some wave a hand and the exclamation mark blinks.",
]

CHARACTER_SECTIONS = {
    "char_cardinal": [
        "From Classic: a two-tone four point rose whose red north point is "
        "a hat, east and west points arms and south point a leg.",
        "Personality: a show-off juggler. Working: it juggles the letters "
        "N, E, S and W round itself.",
        "Done: the letters settle with a gold N and both arms go up. "
        "Waiting: one arm waves.",
    ],
    "char_navigator": [
        "From Eight Winds: an eight point chart rose in a gold ring with a "
        "face, holding a small compass in both hands.",
        "Personality: a careful student. Working: it looks down at the "
        "spinning needle of its compass.",
        "Done: the needle points north, the north point turns gold and it "
        "hops. Waiting: it looks up at you.",
    ],
    "char_skipper": [
        "From Mariner: a sixteen point rose inside a blue ring like a ship's "
        "wheel, under a sailor cap whose pompom is the north marker.",
        "Personality: a brave sailor. Working: it steers, the rose turning "
        "behind its face.",
        "Done: the red point meets the pompom, which lights gold, and it "
        "hops. Waiting: one hand lets go to wave.",
    ],
    "char_fleur": [
        "From Fleur: a gold rose whose red fleur-de-lis north is a crown; "
        "the east and west points are arms, the south point a gown.",
        "Personality: graceful and a little royal. Working: she twirls a "
        "skirt of blue points behind her.",
        "Done: the crown glints, both arms rise and she hops. Waiting: the "
        "skirt sways and she looks up.",
    ],
    "char_bezel": [
        "From Bearing: a round bearing compass with a ring of degree ticks, "
        "a pale rose on its dial and a big face over the rose.",
        "Personality: precise. Working: it turns its ring with a focused "
        "frown.",
        "Done: the red tick meets the marker on top, which lights gold, and "
        "it hops. Waiting: a hand comes up to wave.",
    ],
    "char_sage": [
        "From Antique: a torn piece of parchment with a sepia rose on its "
        "belly, round spectacles and a brown moustache.",
        "Personality: an old, wise map. Working: it peers down at the rose "
        "on its belly.",
        "Done: the rose points north, the torn edge warms to red and it "
        "hops. Waiting: the brows rise over the spectacles.",
    ],
    "char_brassy": [
        "From Brass: an engraved brass compass with a polished rim, a bow on "
        "top, hands on its rim and small feet.",
        "Personality: sturdy and proud. Working: the blued needle spins "
        "between its eyes and mouth.",
        "Done: the needle points north, the rim glints and it hops. "
        "Waiting: the centre pin turns red.",
    ],
    "char_dot": [
        "From Map App: the blue location dot of a map app with a white rim, "
        "a face and a pale blue heading beam.",
        "Personality: friendly and modern. Working: the beam sweeps round.",
        "Done: the beam points north, the rim turns gold and it hops. "
        "Waiting: the beam sways and it looks at you.",
    ],
    "char_twirl": [
        "From Little Rose: the eight point rose on 16 by 16 with a tiny "
        "cream face, for the smallest places.",
        "Personality: small and full of energy. Working: the whole rose "
        "twirls behind its face.",
        "Done: it stops at north, smiles and hops. Waiting: it sways and "
        "looks up with wide eyes.",
    ],
    "char_zephyr": [
        "New: a puffy wind cloud like the wind heads in the corners of old "
        "maps, blowing at a small rose beside it.",
        "Personality: playful. Working: it puffs its cheeks and blows, and "
        "the rose spins.",
        "Done: the rose points north, the cloud smiles and they hop. "
        "Waiting: it stops blowing to look at you.",
    ],
}

CHARACTER_CHOICE_NOTE = ("Bezel is the character to pick: its round outline "
                         "and big face read at 16 px, and the ring of ticks "
                         "with a red north tick says compass at a glance.")

CHARACTER_RECOMMENDED = "Bezel"

FACE_LINES = [
    "Each of the ten compass roses keeps its exact shape, colours and motion "
    "and gains a face of its own on a small disc over its centre.",
    "No two faces share eyes or a mouth, and each face has its own "
    "personality with its own expression in every look.",
    "Working: the rose or needle turns while the face works in character. "
    "Done: it points north, the north cue lights and the face is happy in "
    "its own way. Waiting: it wobbles, the exclamation mark blinks and the "
    "face reacts to you.",
]

FACE_SECTIONS = {
    "face_sunny": [
        "Classic with Sunny, a cheerful show-off: round eyes, blush and a "
        "toothy grin.",
        "Working: eyes glance aside and the tongue pokes out. Done: star "
        "eyes and a big grin with teeth. Waiting: arched brows and a cheesy "
        "smile.",
    ],
    "face_professor": [
        "Eight Winds with the Professor, a nerdy reader in square glasses.",
        "Working: eyes down on the needle, mouth pulled aside. Done: eyes "
        "close behind the glasses with a neat smile. "
        "Waiting: wide eyes, brows above the glasses and a wavy mouth.",
    ],
    "face_captain": [
        "Mariner with the Captain, a brave hero with thick brows.",
        "Working: brows down, narrow eyes and a clenched mouth. Done: a wink "
        "with a glint and a smirk. Waiting: one brow up and a small smirk.",
    ],
    "face_princess": [
        "Fleur with the Princess, graceful and shy: long lashes, red lips "
        "and a blush.",
        "Working: eyes lowered. Done: happy lashed eyes and a red smile. "
        "Waiting: tall shining eyes and lips in a small o.",
    ],
    "face_grumpy": [
        "Bearing with Grumpy, a precise grump: heavy brows, half lidded "
        "eyes and a frown.",
        "Working: a scowl. Done: eyes shut, a grudging smile and a blush. "
        "Waiting: one brow raised in doubt and a flat mouth.",
    ],
    "face_grandpa": [
        "Antique with Grandpa, a wise old map with bushy brows and a big "
        "moustache, in map ink only.",
        "Working: a squint under heavy brows. Done: the moustache curls up "
        "over a red smile. Waiting: the brows rise and the mouth opens.",
    ],
    "face_baron": [
        "Brass with the Baron, a proud aristocrat with a monocle on a chain.",
        "Working: a squint and a pursed mouth. Done: a laugh with the mouth "
        "wide open. Waiting: a raised brow, a stare through the monocle and "
        "a round mouth.",
    ],
    "face_pixel": [
        "Map App with Pixel, a bubbly app with a cat mouth and the arrow "
        "for a nose.",
        "Working: eyes squeezed shut in effort. Done: happy eyes and an open "
        "mouth. Waiting: tall eyes and a small mouth.",
    ],
    "face_zippy": [
        "Little Rose with Zippy, a hyper spinner.",
        "Working: dizzy eyes and a wobbly mouth. Done: a wide happy face and "
        "an open grin. Waiting: big round eyes.",
    ],
    "face_sleepy": [
        "Rose Face with Sleepy, a dozy dreamer with heavy lids and a blush.",
        "Working: half asleep. Done: content closed eyes and a smile. "
        "Waiting: one eye peeks open over a yawn.",
    ],
}

FACE_CHOICE_NOTE = ("Sunny on Classic is the one to pick: the N, E, S and W "
                    "say map at once, and its big grin and star eyes read at "
                    "16 px.")

FACE_RECOMMENDED = "Sunny"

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


CHIBI_CHOICE_NOTE = ("Chibi Feet is the chibi to pick: at the smallest size "
                     "its two feet give the plainest round outline, so the "
                     "low wide eyes, the blush and the tiny mouth are what "
                     "you see.")

ROSE_LINES = [
    "Ten compass roses as drawn on maps and nautical charts: star points in "
    "two tones, rings, degree ticks and direction letters. A face is "
    "optional and, where one is drawn, small and in the middle.",
    "Eight are drawn on a 32 by 32 grid for the detail a rose needs; Map App "
    "and Little Rose are drawn on 16 by 16 to read at the smallest size.",
    "Working: the whole rose turns, or a needle turns over a fixed rose. "
    "Done: it points north and a north cue lights up, such as a gold N, a "
    "gold marker or a glint by the north point. Waiting: it wobbles, the "
    "exclamation mark blinks and the north cue turns red.",
]

ROSE_SECTIONS = {
    "rose_classic": [
        "A classic four point rose with light and dark halves and a red "
        "north point, under the letters N, E, S and W.",
        "The rose turns under the fixed letters.",
        "Done: the N lights gold and a glint shows by the north point. "
        "Waiting: the N turns red.",
    ],
    "rose_eight": [
        "Eight Winds: a fixed eight point chart rose, long white and slate "
        "cardinal points and short gold ones between them, inside a thin "
        "gold ring.",
        "A slim red needle turns over the rose.",
        "Done: the needle points north and the north point turns gold.",
    ],
    "rose_mariner": [
        "Mariner: a sixteen point nautical chart rose with light and dark "
        "halves inside a large blue ring, with a marker on top of the ring.",
        "The whole rose turns inside the ring.",
        "Done: the red north point meets the marker, which lights gold. "
        "Waiting: the marker turns red.",
    ],
    "rose_fleur": [
        "Fleur: an eight point gold rose whose north arm is a red "
        "fleur-de-lis, the old chart sign for north.",
        "The rose turns with the fleur-de-lis.",
        "Done: the fleur-de-lis stands at the top with a glint and the "
        "centre lights gold.",
    ],
    "rose_bearing": [
        "Bearing: a small four point rose inside a blue ring with a degree "
        "tick every 15 degrees and a red north tick.",
        "The ring turns like the bezel of a hiking compass.",
        "Done: the red tick meets the fixed marker on top, which lights "
        "gold.",
    ],
    "rose_antique": [
        "Antique: an old map rose in sepia and brown ink on a parchment "
        "disc, with a faded red north point and fine ink rays.",
        "The rose turns on the parchment.",
        "Done: the rim warms to the faded red of the north point. Waiting: "
        "the rim darkens.",
    ],
    "rose_brass": [
        "Brass: an engraved brass compass, a polished rim, ticks and an "
        "eight point rose cut into the face.",
        "A blued steel needle turns over the engraving.",
        "Done: the needle points north and a glint shows on the rim.",
    ],
    "rose_app": [
        "Map App: a flat map-app compass, a white disc with a red and grey "
        "arrow, drawn on 16 by 16.",
        "The arrow turns.",
        "Done: a blue ring shows round the disc. Waiting: the ring is amber.",
    ],
    "rose_little": [
        "Little Rose: an eight point two-tone rose with a red north point "
        "and a gold centre, drawn on 16 by 16.",
        "The whole rose turns.",
        "Done: the rose points north and a glint shows by the north point.",
    ],
    "rose_face": [
        "Rose Face: a gold and blue rose with a red north point behind a "
        "small cream disc with a quiet face.",
        "The rose turns behind the face.",
        "Done: the eyes close into arcs and the mouth smiles. Waiting: the "
        "brows lift.",
    ],
}

ROSE_CHOICE_NOTE = ("Classic is the rose to pick: its N, E, S and W read as "
                    "a map at once, and the N lighting gold is the plainest "
                    "done cue.")

ROSE_RECOMMENDED = "Classic"

MORE_LINES = [
    "Ten more designs, each with its own outline rather than a new face on "
    "the same case. Most stay tiny and cute: big eyes, blush and a small "
    "mouth.",
    "Nine are drawn on the 16 by 16 grid. Chibi 32 is drawn on a 32 by 32 "
    "grid for larger places, with the same three looks.",
    "Every design keeps the three looks: the needle spins while it works, "
    "points north with a smile and a sparkle when done, and wobbles with "
    "lifted brows and a blinking exclamation mark while it waits.",
]

MORE_SECTIONS = {
    "explorer": [
        "A small blue compass in a khaki explorer hat with a brown band; the "
        "brim is wider than the case.",
        "Waiting: the hat tips back on one side while the brows lift.",
        "Done: closed eyes and a smile under the hat, the needle pointing "
        "north.",
    ],
    "sprout": [
        "A round violet mascot whose whole body is the dial. The needle is an "
        "antenna on top of its head.",
        "The antenna spins and sways behind the head, so it never crosses "
        "the face.",
        "Done: the antenna stands straight up and the eyes close into a "
        "smile.",
    ],
    "watch": [
        "A gold pocket watch with a bow and chain on top and a lid hinged on "
        "the left. The needle is the watch hand.",
        "The lid stands ajar while it works or waits.",
        "Done: the lid swings wide open beside the face.",
    ],
    "pin": [
        "A flat icon in two colours: a blue map pin with a white needle, "
        "white eyes and a white mouth.",
        "Even the corner marks are drawn in the pin's blue, so the icon "
        "never needs a third colour.",
        "Done: closed eyes and a wide smile under a needle pointing up.",
    ],
    "retro": [
        "A handheld game drawn in four greens only: a rounded box with one "
        "big rounded corner, a light screen, a pad, two buttons and feet.",
        "The dial and the face sit on the screen; the needle is dark green.",
        "Done: closed eyes and a smile on the screen.",
    ],
    "rose": [
        "A wind rose: an eight point gold star with a red north point and a "
        "cream face in the middle.",
        "The star's points are the outline, so it reads as a compass at a "
        "glance.",
        "Done: the needle lines up with the red north point.",
    ],
    "slime": [
        "A teal slime blob with a little compass core in its belly. The face "
        "sits high on the dome.",
        "The needle turns inside the core, below the face.",
        "Done: closed eyes, a small smile and the needle pointing north in "
        "the core.",
    ],
    "lantern": [
        "A lantern with a handle, a cap, glass sides and a base. The dial and "
        "the face are behind the glass.",
        "The glass is pale while it works or waits.",
        "Done: the glass lights up gold and small sparks of light show on "
        "both sides.",
    ],
    "scout": [
        "A green scout compass with a brown backpack showing on both sides, "
        "a rolled khaki bedroll on top and small boots.",
        "The backpack and the bedroll make a wide square outline.",
        "Done: closed eyes and a smile on the dark green dial.",
    ],
    "chibi_big": [
        "The chibi Hiker drawn on a 32 by 32 grid: an outlined blue ring "
        "with a shade, a red north mark, big eyes with a large shine, a "
        "blush under each eye, a tiny mouth and two round feet.",
        "The longer needle never touches the eyes or the mouth at any "
        "heading.",
        "Done: the eyes close into arcs and the mouth smiles.",
    ],
}

MORE_CHOICE_NOTE = ("Sprout is the new design to pick: its needle is an "
                    "antenna above the head, so the face stays clear and the "
                    "spin, the point north and the sway all read at 16 px.")

NOTE_N1 = ("The Hiker keeps its colour scheme and gains alternative "
           "eyes and mouths.")

FACE_NOTE = ("Shine is the Hiker face to pick: its big eyes and grin stay "
             "clear at the smallest size, and the colours do not "
             "change.")

LOOK_LINES = [
    "Working: the needle, or the whole rose, turns through 24 headings in "
    "1.2 seconds.",
    "Done: the needle points north and a sparkle twinkles.",
    "Waiting on you: the needle wobbles in 1.6 seconds, the brows lift and "
    "an exclamation mark blinks.",
]


def record_text(commit="", branch=""):
    """The page's Markdown record and the lines each card cites."""
    lines = [
        "---",
        'title: "Compass character: the Pixel Buddy family"',
        "type: research",
        "status: draft",
        "confidence: low",
        "area: frontend",
        "tags: [character, pixel-art, "
        "prototype]",
        "created: %s" % TODAY,
        "updated: %s" % UPDATED,
        'summary: "Eight small buddies of the Pixel Buddy family that '
        'wear the Map App disc on the belly, beside Pixel Buddy, the '
        'cartoon characters, rose faces, plain roses and earlier designs, '
        'each with a working, a done and a waiting look in plain SVG '
        'animation; you pick the one the review pages use"',
        'git_branch: "%s"' % branch,
        'git_commit: "%s"' % commit,
        'author: "builder agent"',
        "---",
        "",
        "# Compass character: the Pixel Buddy family",
        "",
    ]
    cites = {}
    lines.append(OVERVIEW)
    cites["overview"] = str(len(lines))
    lines += ["", "Each design is a square pixel grid with crisp edges, "
              "drawn with the colours of the review pages and one palette of "
              "%d colours. Every design has three looks:" % len(PALETTE)]
    lines += ["- %s" % line for line in LOOK_LINES]
    cites["looks"] = "%d-%d" % (len(lines) - 2, len(lines))
    lines.append("")
    lines.append("## Buddy family")
    first = len(lines) + 1
    lines += ["- %s" % line for line in BUDDY_LINES]
    cites["buddies"] = "%d-%d" % (first, len(lines))
    lines.append("")
    for key in BUDDY_ORDER:
        lines.append("### %s" % VARIANTS[key]["name"])
        first = len(lines) + 1
        lines += ["- %s" % line for line in BUDDY_SECTIONS[key]]
        cites[key] = "%d-%d" % (first, len(lines))
        lines.append("")
    lines.append("## Pixel and cartoon characters")
    first = len(lines) + 1
    lines += ["- %s" % line for line in TOON_LINES]
    cites["toons"] = "%d-%d" % (first, len(lines))
    lines.append("")
    for key in PIXEL_ORDER + TOON_ORDER:
        lines.append("### %s" % VARIANTS[key]["name"])
        first = len(lines) + 1
        lines += ["- %s" % line for line in TOON_SECTIONS[key]]
        cites[key] = "%d-%d" % (first, len(lines))
        lines.append("")
    lines.append("## Rose faces")
    first = len(lines) + 1
    lines += ["- %s" % line for line in FACE_LINES]
    cites["faces"] = "%d-%d" % (first, len(lines))
    lines.append("")
    for key in FACE_ROSE_ORDER:
        lines.append("### %s on %s" % (VARIANTS[key]["name"],
                                       VARIANTS[VARIANTS[key]["rose"]][
                                           "name"]))
        first = len(lines) + 1
        lines += ["- %s" % line for line in FACE_SECTIONS[key]]
        cites[key] = "%d-%d" % (first, len(lines))
        lines.append("")
    lines.append("## Rose characters")
    first = len(lines) + 1
    lines += ["- %s" % line for line in CHARACTER_LINES]
    cites["characters"] = "%d-%d" % (first, len(lines))
    lines.append("")
    for key in CHARACTER_ORDER:
        lines.append("### %s" % VARIANTS[key]["name"])
        first = len(lines) + 1
        lines += ["- %s" % line for line in CHARACTER_SECTIONS[key]]
        cites[key] = "%d-%d" % (first, len(lines))
        lines.append("")
    lines.append("## Compass roses")
    first = len(lines) + 1
    lines += ["- %s" % line for line in ROSE_LINES]
    cites["roses"] = "%d-%d" % (first, len(lines))
    lines.append("")
    for key in ROSE_ORDER:
        lines.append("### %s" % VARIANTS[key]["name"])
        first = len(lines) + 1
        lines += ["- %s" % line for line in ROSE_SECTIONS[key]]
        cites[key] = "%d-%d" % (first, len(lines))
        lines.append("")
    lines.append("## Earlier designs")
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
    lines.append("## More designs")
    first = len(lines) + 1
    lines += ["- %s" % line for line in MORE_LINES]
    cites["more"] = "%d-%d" % (first, len(lines))
    lines.append("")
    for key in MORE_ORDER:
        lines.append("### %s" % VARIANTS[key]["name"])
        first = len(lines) + 1
        lines += ["- %s" % line for line in MORE_SECTIONS[key]]
        cites[key] = "%d-%d" % (first, len(lines))
        lines.append("")
    question = [
        "## Question",
        "- Which character should Compass use on the review pages?",
        "- %s" % BUDDY_CHOICE_NOTE,
        "- %s" % TOON_CHOICE_NOTE,
        "- %s" % FACE_CHOICE_NOTE,
        "- %s" % CHARACTER_CHOICE_NOTE,
        "- %s" % ROSE_CHOICE_NOTE,
        "- Hub keeps its face clear at the smallest size, because the needle "
        "sits behind the face and a bare point shows around it.",
        "- Walker is the closest to a mascot with arms and feet; its face is "
        "the smallest of the four designs.",
        "- %s" % FACE_NOTE,
        "- %s" % SIMPLE_CHOICE_NOTE,
        "- %s" % CHIBI_CHOICE_NOTE,
        "- %s" % MORE_CHOICE_NOTE,
    ]
    first = len(lines) + 2
    lines += question
    cites["choice"] = "%d-%d" % (first, len(lines))
    lines.append("")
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


def _finding(card_id, headline, picture, done, found, why, lines):
    return {"id": card_id, "part": "finding", "headline": headline,
            "picture": picture,
            "text": [{"label": "What was done", "text": done},
                     {"label": "What was found", "text": found},
                     {"label": "Why it matters to this project", "text": why}],
            "lines": lines}


ROSE_HEADLINES = {
    "rose_classic": "Classic is a four point rose under the letters N, E, S "
                    "and W.",
    "rose_eight": "Eight Winds is a fixed chart rose with a red needle "
                  "turning over it.",
    "rose_mariner": "Mariner is a sixteen point nautical chart rose in a "
                    "ring.",
    "rose_fleur": "Fleur is a gold rose with a red fleur-de-lis for north.",
    "rose_bearing": "Bearing is a rose inside a ring of degree ticks that "
                    "turns like a bezel.",
    "rose_antique": "Antique is an old map rose in sepia ink on parchment.",
    "rose_brass": "Brass is an engraved brass compass with a blued steel "
                  "needle.",
    "rose_app": "Map App is a flat map-app compass arrow on a white disc.",
    "rose_little": "Little Rose is an eight point rose drawn for 16 pixels.",
    "rose_face": "Rose Face is a turning rose behind a small quiet face.",
}

ROSE_FOUND = {
    "rose_classic": "Two-tone points with a red north point turn under the "
                    "fixed letters. Done: the N lights gold. Waiting: the N "
                    "turns red.",
    "rose_eight": "White, slate and gold points in a gold ring stay still; "
                  "the needle turns. Done: the north point turns gold.",
    "rose_mariner": "Sixteen two-tone points turn inside a blue ring. Done: "
                    "the north point meets the marker, which lights gold.",
    "rose_fleur": "The fleur-de-lis is the old chart sign for north. Done: "
                  "it stands at the top with a glint.",
    "rose_bearing": "Ticks every 15 degrees with a red north tick. Done: the "
                    "red tick meets the marker on top, which lights gold.",
    "rose_antique": "Sepia and brown ink points with a faded red north turn "
                    "on parchment. Done: the rim warms to red.",
    "rose_brass": "Polished rim, engraved ticks and an engraved eight point "
                  "rose. Done: the needle points north with a glint.",
    "rose_app": "A red and grey arrow turns on a white disc. Done: a blue "
                "ring. Waiting: an amber ring.",
    "rose_little": "Eight two-tone points and a gold centre turn. Done: a "
                   "glint by the north point.",
    "rose_face": "Gold and blue points turn behind a small cream face. "
                 "Done: closed eyes and a smile.",
}

WHY_ROSE = "A map rose says compass at a glance, and its motion says state."


CHARACTER_HEADLINES = {
    "char_cardinal": "Cardinal is a classic rose that juggles the letters N, "
                     "E, S and W.",
    "char_navigator": "Navigator is an eight point rose studying the compass "
                      "in its hands.",
    "char_skipper": "Skipper is a mariner's rose steering itself like a "
                    "ship's wheel.",
    "char_fleur": "Fleur is a gold rose wearing her fleur-de-lis as a "
                  "crown.",
    "char_bezel": "Bezel is a bearing compass with a big face and a turning "
                  "ring.",
    "char_sage": "Sage is an old parchment map with spectacles and a "
                 "moustache.",
    "char_brassy": "Brassy is a proud brass compass with a needle under its "
                   "eyes.",
    "char_dot": "Dot is a map app's location dot with a heading beam.",
    "char_twirl": "Twirl is the little 16 pixel rose that twirls behind its "
                  "face.",
    "char_zephyr": "Zephyr is an old map's wind cloud blowing a rose round.",
}

WHY_CHARACTER = "The face shows Compass's state."


FACE_HEADLINES = {
    "face_sunny": "Classic gets Sunny, a cheerful show-off with a toothy "
                  "grin.",
    "face_professor": "Eight Winds gets the Professor, a nerdy reader in "
                      "glasses.",
    "face_captain": "Mariner gets the Captain, a brave hero who winks.",
    "face_princess": "Fleur gets the Princess, shy, with lashes and red "
                     "lips.",
    "face_grumpy": "Bearing gets Grumpy, a precise grump with a frown.",
    "face_grandpa": "Antique gets Grandpa, a wise old map with a moustache.",
    "face_baron": "Brass gets the Baron, a proud aristocrat with a monocle.",
    "face_pixel": "Map App gets Pixel, a bubbly app with a cat mouth.",
    "face_zippy": "Little Rose gets Zippy, a hyper spinner with dizzy eyes.",
    "face_sleepy": "Rose Face gets Sleepy, a dozy dreamer who peeks.",
}


def cards(cites):
    order = ("pixel_buddy",) + BUDDY_ORDER
    out = [{
        "id": "c-overview", "part": "overview",
        "headline": "You decide which small buddy the review pages use.",
        "picture": choice_picture(order, "cast"),
        "text": [
            "Each buddy wears the Map App disc on its belly and has its "
            "face on its head.",
            "They are smaller than Pixel Buddy, with their own shapes, "
            "colours, faces and waves.",
            "Pixel Buddy is first, to compare.",
        ],
        "lines": cites["overview"],
    }]
    for key in BUDDY_ORDER:
        out.append(_finding(
            "c-%s" % key.replace("_", "-"), BUDDY_HEADLINES[key],
            pair_picture(key),
            "Drew it on %d by %d pixels, below Pixel Buddy." % (
                grid_size(key), grid_size(key)),
            BUDDY_SECTIONS[key][1], "The buddy shows Compass's state.",
            cites[key]))
    out.append({
        "id": "q-choice", "part": "question",
        "headline": "Which buddy should Compass use on the review pages?",
        "picture": choice_picture(order),
        "choices": [VARIANTS[key]["short"] for key in order] + ["None"],
        "recommended": BUDDY_RECOMMENDED,
        "text": [BUDDY_CHOICE_NOTE,
                 "The cartoons, faces, roses and earlier designs stay in the "
                 "record.",
                 "Pick one, or say none and tell me what to change."],
        "lines": cites["choice"],
    })
    return out


# ----- state looks: Pixel Buddy for every state and event of the review
# state list (plugin/obsidian/compass-review/machine.js). A pose is one still
# picture of the buddy built from named parts: eyes, mouth, arms, the colour
# of the disc rim, a corner mark, a body tone and a lift or lean. A look is a
# list of steps (a pose, a heading of the arrow and a time). A state's look
# plays in a loop; an event's look plays once and settles into the look of the
# state it leads to. A new state or event is one entry of STATE_LOOKS.

TONES = {
    "blue": ("b", "B"), "grey": ("x", "z"), "green": ("g", "G"),
    "violet": ("v", "V"), "teal": ("s", "S"), "ghost": ("b", "B"),
}
RIMS = {"white": "w", "blue": "b", "amber": "y", "red": "n", "grey": "x",
        "green": "g", "violet": "v", "dark": "d"}
FIGURE_TOP = 7        # the top row of the standing body
FACE_ROW = 8          # the row the eyes' tops sit on
DISC_AT = (8, 13)     # the top left of the 16 by 16 disc grid
EYE_LEFT, EYE_RIGHT = 9, 18   # the left columns of the eye blocks


def _blocks(left, top, right=None):
    """The rows of a left eye and, when it differs, of the right eye; `top`
    is the first row, relative to the row the eyes sit on."""
    return {"left": left, "right": right, "top": top}


def _ball(px, py):
    """A white eyeball with an ink pupil, the pupil `px` columns and `py`
    rows from the top left of the ball's inside."""
    rows = [list(row) for row in (".ooo.", "owwwo", "owwwo", "owwwo",
                                  ".ooo.")]
    for dy in (0, 1):
        rows[2 + py + dy - 1][1 + px] = "o"
    return ["".join(row) for row in rows]


EYES = {
    "dot": _blocks(["..wo.", "..oo.", "..oo."], 0),
    "focus": _blocks([".o...", "..o..", ".ooo."], 0),
    "happy": _blocks(["..o..", ".o.o."], 1),
    "shut": _blocks([".ooo."], 2),
    "wide": _blocks([".ooo.", "owwwo", "owowo", "owowo", ".ooo."], -1),
    "lookl": _blocks(_ball(0, 0), -1),
    "lookr": _blocks(_ball(2, 0), -1),
    "looku": _blocks(_ball(1, 0), -1),
    "lookd": _blocks(_ball(1, 1), -1),
    "cross": _blocks(["o...o", ".o.o.", "..o..", ".o.o.", "o...o"], -1),
    "dizzy": _blocks([".ooo.", "o...o", "o.o.o", "o....", ".ooo."], -1),
    "wink": _blocks(["..wo.", "..oo.", "..oo."], 0,
                    ["..o..", ".o.o."]),
    "tear": _blocks(["..wo.", "..oo.", "..oo.", "w....", "w...."], 0),
    "lid": _blocks([".ooo.", ".owo."], 2),
    "star": _blocks(["..y..", ".yyy.", "..y.."], 0),
    "angry": _blocks(["oo...", ".ooo.", ".....", "..oo.", "..oo."], -2),
    "worried": _blocks(["...oo", ".oo..", ".....", "..oo.", "..oo."], -2),
    "squint": _blocks(["o....", ".oo..", "..o..", ".oo..", "o...."], -1),
}

MOUTHS = {
    "flat": [".oooo.", "......"],
    "slant": [".o....", "..ooo."],
    "smile": ["o....o", ".oooo."],
    "grin": [".oooo.", "..nn.."],
    "o": ["..oo..", ".o..o.", "..oo.."],
    "bigo": [".oooo.", ".onno.", ".oooo."],
    "frown": ["..oo..", ".o..o."],
    "wavy": ["o.o.o.", ".o.o.o"],
    "dot": ["......", "..oo.."],
    "tongue": ["oooooo", "..pp..", "..pp.."],
    "teeth": ["oooooo", "owwwwo", ".oooo."],
    "smirk": ["....o.", ".ooo.."],
    "yawn": [".oooo.", "o....o", ".oooo."],
}

# Each arm is a hand position (x, y) for the left and the right arm; None
# keeps the arm out of the picture.
ARMS = {
    "down": ((1, 25), (30, 25)),
    "wl": ((2, 7), (30, 25)),
    "wr": ((1, 25), (29, 7)),
    "ll": ((0, 14), (30, 25)),
    "lr": ((1, 25), (31, 14)),
    "cheer": ((2, 5), (29, 5)),
    "out": ((0, 18), (31, 18)),
    "front": ((6, 24), (25, 24)),
    "cheeks": ((6, 12), (25, 12)),
    "shrug": ((0, 15), (31, 15)),
}
SHOULDERS = ((4, 20), (27, 20))

# The corner marks: pixel rows of palette letters and the slots they take.
MARKS = {
    "excl": ["yy", "yy", "yy", "yy", "..", "yy", "yy"],
    "ques": [".yyy.", "y...y", "....y", "..yy.", "..y..", ".....", "..y.."],
    "zzz": ["...www", "....w.", "..w.w.", "...w..", "www...", ".w....",
            "www..."],
    "cross": ["n...n", ".n.n.", "..n..", ".n.n.", "n...n"],
    "check": ["....gg", "...gg.", "g.gg..", ".gg...", "..g..."],
    "dots": ["ww.ww.ww", "ww.ww.ww"],
    "bolt": ["..yyy", "..yy.", ".yyy.", ".yy..", "yy...", "y...."],
    "drop": ["..b..", "..b..", ".bbb.", "bbbbb", "bbbbb", ".bbb."],
    "mail": ["wwwwwww", "wxwwwxw", "wwxwxww", "wwwxwww", "wwwwwww"],
    "disk": ["wwwwww", "wxxxxw", "wxxxxw", "wwwwww", "w.oo.w", "wwwwww"],
    "clock": [".www.", "w.w.w", "w.ww.", "w...w", ".www."],
    "reload": [".wwww", "w...w", "w..ww", "w...w", ".www."],
    "link": ["www.www", "w.w.w.w", "www.www"],
    "signal": ["..gggg", ".g....", "g..gg.", "..g..g", "..g..."],
    "page": ["wwww.", "wxxww", "wxxxw", "wwwww", "wxxxw", "wwwww"],
    "tabs": [".wwwww", ".w...w", "wwwww.w", "w...w.w", "w...www", "wwwww.."],
    "play": ["w....", "ww...", "www..", "ww...", "w...."],
    "pause": ["ww.ww", "ww.ww", "ww.ww", "ww.ww", "ww.ww"],
    "stop": [".nnn.", "nnnnn", "nnnnn", "nnnnn", ".nnn."],
    "spark": ["..y..", "..y..", "yyyyy", "..y..", "..y.."],
    "gear": ["w.w.w", ".www.", "ww.ww", ".www.", "w.w.w"],
    "hourglass": ["wwwww", ".www.", "..w..", ".www.", "wwwww"],
    "up": ["..w..", ".www.", "w.w.w", "..w..", "..w.."],
    "plus": ["..g..", "..g..", "ggggg", "..g..", "..g.."],
    "swap": [".w.....", "wwwwwww", ".w....w", "w....w.", "wwwwwww",
             ".....w."],
    "lock": [".www.", "w...w", "wwwww", "wwowx", "wwwww"],
    "bell": ["..y..", ".yyy.", ".yyy.", "yyyyy", "..y.."],
    "eye": ["..www..", ".w...w.", "w..x..w", ".w...w.", "..www.."],
    "heart": [".n.n.", "nnnnn", "nnnnn", ".nnn.", "..n.."],
    "wave": ["w.w.w", ".w.w.", "w.w.w"],
    "none": [],
}
SLOTS = ("tl", "tc", "tr")


class Pose(NamedTuple):
    """One still of the buddy; see the section comment."""
    eyes: str = "dot"
    mouth: str = "flat"
    arms: str = "down"
    rim: str = "white"
    mark: str = "none"
    slot: str = "tr"
    tone: str = "blue"
    lift: int = 0
    lean: int = 0
    dx: int = 0


def _blit(canvas, rows, x, y):
    for j, row in enumerate(rows):
        for i, char in enumerate(row):
            if char != ".":
                canvas.put([(x + i, y + j)], char)


def _mirrored(rows):
    return [row[::-1] for row in rows]


def _lean(canvas, cut, lean):
    """The rows of `canvas` above row `cut` slid sideways, most at the top
    and none at `cut`, so the head leans over the belly."""
    if not lean:
        return canvas
    out = Canvas(canvas.size)
    top = FIGURE_TOP - 2
    for y in range(canvas.size):
        shift = 0
        if y < cut:
            shift = round(lean * (cut - y) / max(cut - top, 1))
        for x in range(canvas.size):
            char = canvas.get(x, y)
            if char != ".":
                out.put([(x + shift, y)], char)
    return out


def _shift(canvas, dx, dy=0):
    if not dx and not dy:
        return canvas
    out = Canvas(canvas.size)
    for x, y in canvas.painted():
        out.put([(x + dx, y + dy)], canvas.get(x, y))
    return out


def _body_of(pose):
    fill, shade = TONES[pose.tone]
    cy = 19 - pose.lift
    body = Canvas(BIG)
    body.ellipse(16, cy, 14.5, 12.5, fill)
    body.shade(16, cy, 9.5, 15, shade, 6)
    if pose.tone == "ghost":
        body.put([(x, y) for x, y in body.painted() if (x + y) % 2 == 0],
                 ".")
    return body


def _eyes_of(pose):
    spec = EYES[pose.eyes]
    top = FACE_ROW - pose.lift + spec["top"]
    eyes = Canvas(BIG)
    _blit(eyes, spec["left"], EYE_LEFT, top)
    right = spec["right"] or _mirrored(spec["left"])
    _blit(eyes, right, EYE_RIGHT, top)
    return eyes


def _mouth_of(pose):
    mouth = Canvas(BIG)
    _blit(mouth, MOUTHS[pose.mouth], 13, FACE_ROW + 3 - pose.lift)
    return mouth


def _arms_of(pose):
    arms = Canvas(BIG)
    hands = ARMS[pose.arms]
    for shoulder, hand in zip(SHOULDERS, hands):
        if hand is None:
            continue
        a = (shoulder[0], shoulder[1] - pose.lift)
        b = (hand[0], hand[1] - pose.lift)
        _thick_line(arms, a, b, "B")
        arms.put([(b[0] + i, b[1] + j) for i in (0, 1) for j in (0, 1)],
                 "w")
    return arms


def _mark_of(pose):
    mark = Canvas(BIG)
    rows = MARKS[pose.mark]
    if not rows:
        return mark
    width = max(len(row) for row in rows)
    x = {"tl": 0, "tc": (BIG - width) // 2, "tr": BIG - width}[pose.slot]
    _blit(mark, rows, x, 0)
    return mark


def pose_layers(pose):
    """A pose as (under, over, disc): `under` holds the body, the disc and
    the shadow; the arrow is drawn over it; `over` holds the arms, the eyes,
    the mouth and the mark; `disc` is where the arrow grid's top left sits."""
    cut = DISC_AT[1] - pose.lift
    under = _lean(_body_of(pose), cut, pose.lean)
    ox, oy = DISC_AT[0], DISC_AT[1] - pose.lift
    disc = Canvas(GRID)
    disc.disk(8, 8, 7.2, RIMS[pose.rim])
    disc.disk(8, 8, 6.3, "w")
    placed = _embed(disc, ox, oy)
    for x, y in placed.painted():
        under.rows[y][x] = placed.get(x, y)
    over = Canvas(BIG)
    for part in (_arms_of(pose),
                 _lean(_eyes_of(pose), cut, pose.lean),
                 _lean(_mouth_of(pose), cut, pose.lean)):
        for x, y in part.painted():
            over.rows[y][x] = part.get(x, y)
    if pose.lift:
        under.fill(10, BIG - 1, 21, BIG - 1, "d")
    under = _shift(under, pose.dx)
    over = _shift(over, pose.dx)
    mark = _mark_of(pose)
    for x, y in mark.painted():
        over.rows[y][x] = mark.get(x, y)
    return under, over, (ox + pose.dx, oy)

class Step(NamedTuple):
    """One step of a look: the pose, the heading of the arrow in degrees and
    the milliseconds the step lasts."""
    pose: Pose
    heading: int
    ms: int


class Look(NamedTuple):
    """A look of the buddy. A state's look (`kind` "state") loops. An event's
    look (`kind` "event") plays once; the page holding it then shows the look
    of the state the event leads to."""
    id: str
    kind: str
    name: str
    steps: tuple
    loop: bool
    still: int
    recipe: str


STATE_MOVES = ("still", "bob", "blink", "sway", "spin", "slow", "ccw",
               "wobble", "swing", "jitter", "pulse")
EVENT_MOVES = ("hop", "shake", "blink", "nod", "spin", "swing", "lean",
               "jitter", "pulse")
HOLD_MS = 700
STATE_LOOKS = {}


def _pose_of(recipe):
    """The pose, the heading and the other options of a recipe string:
    `eyes mouth arms rim mark[@slot]` then `key=value` options (`tone`,
    `lift`, `lean`, `h` for the heading in degrees)."""
    words = recipe.split()
    eyes, mouth, arms, rim, mark = words[:5]
    slot = "tr"
    if "@" in mark:
        mark, slot = mark.split("@")
    options = dict(word.split("=") for word in words[5:])
    pose = Pose(eyes=eyes, mouth=mouth, arms=arms, rim=rim, mark=mark,
                slot=slot, tone=options.get("tone", "blue"),
                lift=int(options.get("lift", 0)),
                lean=int(options.get("lean", 0)))
    return pose, int(options.get("h", 0))


def _check_pose(pose, where):
    """Refuses a pose naming a part the buddy does not have or a mark that
    covers the arms."""
    for field, table in (("eyes", EYES), ("mouth", MOUTHS), ("arms", ARMS),
                         ("rim", RIMS), ("mark", MARKS), ("tone", TONES)):
        if getattr(pose, field) not in table:
            raise ValueError("%s: unknown %s %r" % (
                where, field, getattr(pose, field)))
    if pose.slot not in SLOTS:
        raise ValueError("%s: unknown slot %r" % (where, pose.slot))
    covered = _mark_of(pose).painted() & _arms_of(pose).painted()
    if covered:
        raise ValueError("%s: the mark covers the arms at %r" % (
            where, sorted(covered)[:3]))


def _state_steps(pose, heading, move):
    if move == "still":
        return [Step(pose, heading, 1000)], False
    if move == "bob":
        return [Step(pose, heading, 700),
                Step(pose._replace(lift=pose.lift + 1), heading, 700)], True
    if move == "blink":
        return [Step(pose, heading, 2200),
                Step(pose._replace(eyes="shut"), heading, 140)], True
    if move == "sway":
        return [Step(pose._replace(lean=pose.lean - 1), heading, 600),
                Step(pose._replace(lean=pose.lean + 1), heading, 600)], True
    if move == "pulse":
        return [Step(pose, heading, 700),
                Step(pose._replace(mark="none"), heading, 350)], True
    paths = {"spin": (list(SPIN_HEADINGS), 50),
             "slow": (list(SPIN_HEADINGS), 130),
             "ccw": (list(reversed(SPIN_HEADINGS)), 50),
             "wobble": (list(WOBBLE_HEADINGS), 200),
             "swing": ([0, 45, 0, -45], 450),
             "jitter": ([0, 15, -15, 15, -15, 0], 80)}
    sequence, ms = paths[move]
    return [Step(pose, h % 360, ms) for h in sequence], True


def _event_steps(pose, heading, move):
    """The reaction of an event: a few quick steps that end on the held
    reaction pose."""
    held = Step(pose, heading, HOLD_MS)
    if move == "hop":
        return [Step(pose._replace(lift=pose.lift + 2), heading, 160),
                Step(pose, heading, 200), held]
    if move == "shake":
        return [Step(pose._replace(dx=dx), heading, 80)
                for dx in (-1, 1, -1, 1)] + [held]
    if move == "blink":
        return [Step(pose, heading, 200),
                Step(pose._replace(eyes="shut", mark="none"), heading, 120),
                Step(pose, heading, 200), held]
    if move == "nod":
        return [Step(pose._replace(lift=pose.lift + 1), heading, 180), held]
    if move == "lean":
        return [Step(pose._replace(lean=pose.lean + 2), heading, 200),
                Step(pose._replace(lean=pose.lean - 1), heading, 200), held]
    if move == "pulse":
        return [Step(pose._replace(rim="white"), heading, 150),
                Step(pose, heading, 150),
                Step(pose._replace(rim="white"), heading, 150), held]
    if move == "spin":
        return [Step(pose, h, 40) for h in SPIN_HEADINGS[::2]] + [held]
    if move == "swing":
        return [Step(pose, h % 360, 150) for h in (0, 45, -45, 30)] + [held]
    return [Step(pose, h % 360, 70) for h in (0, 15, -15, 15)] + [held]


def _register(look_id, kind, name, recipe, move, steps, loop):
    if look_id in STATE_LOOKS:
        raise ValueError("look %s is defined twice" % look_id)
    for step in steps:
        _check_pose(step.pose, look_id)
    still = len(steps) - 1 if kind == "event" else 0
    STATE_LOOKS[look_id] = Look(look_id, kind, name, tuple(steps), loop,
                                still, "%s | %s" % (recipe, move))


def state_look(key, name, recipe, move="still"):
    """Define the look of the state `key` ("part.state"): its short plain
    name, the recipe of its pose and how it moves (one of STATE_MOVES)."""
    if move not in STATE_MOVES:
        raise ValueError("%s: unknown move %r" % (key, move))
    pose, heading = _pose_of(recipe)
    steps, loop = _state_steps(pose, heading, move)
    _register("state_" + key.replace(".", "_"), "state", name, recipe, move,
              steps, loop)


def event_look(key, name, recipe, move="hop"):
    """Define the look of the event `key` ("part.event"): its short plain
    name, the recipe of its reaction and how it moves (one of
    EVENT_MOVES)."""
    if move not in EVENT_MOVES:
        raise ValueError("%s: unknown move %r" % (key, move))
    pose, heading = _pose_of(recipe)
    _register("event_" + key.replace(".", "_"), "event", name, recipe, move,
              _event_steps(pose, heading, move), False)


def look_id(kind, part, name):
    """The id of the look of a state or an event of the state list."""
    return "%s_%s_%s" % (kind, part, name)


def look_rows(look, step=None):
    """The rows of a look at one step (its still step when `step` is None)
    as strings of palette letters: body, arrow, then arms, face and mark."""
    item = STATE_LOOKS[look] if isinstance(look, str) else look
    chosen = item.steps[item.still if step is None else step]
    under, over, disc = pose_layers(chosen.pose)
    out = Canvas(BIG)
    for x, y in under.painted():
        out.rows[y][x] = under.get(x, y)
    for y, row in enumerate(_app_arrow(chosen.heading % 360)):
        for x, char in enumerate(row):
            if char != ".":
                out.put([(x + disc[0], y + disc[1])], char)
    for x, y in over.painted():
        out.rows[y][x] = over.get(x, y)
    return out.lines()

# ----- the states. Quiet states (the buddy has nothing to add) are calm;
# a state that needs the reader's eye has an amber, red or grey rim.

state_look("lifecycle.requested", "Asked for",
           "wide smile wl amber bell@tr", "wobble")
state_look("lifecycle.open", "Open",
           "dot smile down white none", "blink")
state_look("lifecycle.part_answered", "Some answered",
           "dot smile wr blue check@tl")
state_look("lifecycle.all_answered", "All answered",
           "happy smile down blue check@tc", "bob")
state_look("lifecycle.closed", "Finished",
           "lid smile front blue lock@tl")
state_look("lifecycle.withdrawn", "Withdrawn",
           "lookd frown shrug grey cross@tl tone=grey")
state_look("lifecycle.replaced", "Replaced",
           "lookr smirk shrug violet swap@tr")

state_look("send.idle", "No send",
           "dot flat front white none h=90")
state_look("send.sending", "Sending",
           "focus slant wr white mail@tr", "spin")
state_look("send.refused", "Not sent",
           "squint frown shrug red cross@tr", "jitter")
state_look("send.saved_waiting", "Saved, heard",
           "happy smile wl green disk@tl", "wobble")
state_look("send.saved_unheard", "Saved, unheard",
           "dot o down amber zzz@tr", "sway")
state_look("send.taken", "Picked up",
           "happy teeth front blue check@tr")
state_look("send.working", "Working",
           "focus flat front white gear@tr", "spin")
state_look("send.stopped", "Stopped",
           "cross flat down grey pause@tr h=270")
state_look("send.handed_off", "Waiting elsewhere",
           "lookr smile lr amber link@tr", "sway")
state_look("send.done", "Done",
           "happy grin out blue spark@tr", "bob")
state_look("send.touring", "Touring",
           "lookr smile wr white eye@tl", "swing")
state_look("send.stranded", "Left unanswered",
           "lookl o shrug amber ques@tr h=180")

state_look("answer.idle", "No answer waits",
           "shut flat out grey none")
state_look("answer.saved_waiting", "Answer saved",
           "wide smile cheeks amber disk@tl h=270", "sway")
state_look("answer.taken", "Answer taken",
           "dot smile ll blue dots@tl", "slow")

state_look("agent.listening", "Listening",
           "dot smile wl green signal@tr", "wobble")
state_look("agent.not_listening", "Not listening",
           "lid flat down grey zzz@tr h=90")
state_look("agent.busy", "Busy",
           "focus slant front amber dots@tr", "slow")
state_look("agent.session_gone", "Session closed",
           "cross frown shrug grey cross@tl tone=ghost")
state_look("agent.ended", "Wait ended",
           "shut yawn down blue hourglass@tl h=180")

state_look("connection.connected", "Connected",
           "dot smile down green link@tr h=45")
state_look("connection.reconnecting", "Reconnecting",
           "worried o shrug amber signal@tr", "jitter")
state_look("connection.service_down", "Service down",
           "cross bigo down red link@tr tone=ghost")
state_look("connection.restarted", "Restarted",
           "star grin out white reload@tr", "spin")
state_look("connection.other_port", "Moved",
           "lookr smirk lr violet link@tl", "sway")
state_look("connection.wrong_project", "Wrong project",
           "lookl wavy shrug violet lock@tr")

state_look("page.idle", "Ready",
           "dot smirk lr white none h=30")
state_look("page.writing", "Typing",
           "lookd smile front white dots@tr", "bob")
state_look("page.stale", "Out of date",
           "lid wavy down amber clock@tr")
state_look("page.reloading", "Reloading",
           "dizzy slant down white reload@tr", "ccw")
state_look("page.rebuilt", "Rebuilt",
           "wink tongue ll green page@tl")
state_look("page.offer_newer", "Newer waits",
           "looku smile lr violet up@tr", "wobble")

state_look("tab.owner", "This tab",
           "dot teeth down white tabs@tr h=315")
state_look("tab.other_tab", "Other tab",
           "lookl flat cheeks violet tabs@tr")

state_look("verdict.unanswered", "Not answered",
           "dot dot down white ques@tl h=225")
state_look("verdict.approved", "Approved",
           "wink grin lr green check@tr")
state_look("verdict.changes", "Changes asked",
           "angry flat wr amber excl@tr")

state_look("next.no_next", "No next",
           "dot yawn out white none h=180")
state_look("next.preparing", "Preparing",
           "focus smile front violet hourglass@tr", "slow")
state_look("next.next_ready", "Next ready",
           "star smile wr green plus@tl", "wobble")

# ----- the events: each reaction plays once, then the state the event leads
# to takes over.

event_look("lifecycle.page_claims", "Claimed",
           "lookr grin cheeks amber eye@tl")
event_look("lifecycle.first_answer", "One answered",
           "happy smirk ll white check@tl")
event_look("lifecycle.only_answer", "Answered",
           "happy grin cheer green check@tc")
event_look("lifecycle.last_answer", "Last answered",
           "happy teeth out green check@tr", "blink")
event_look("lifecycle.answer_revised", "Answer changed",
           "wink smirk wl white swap@tr", "nod")
event_look("lifecycle.finish_pressed", "Finish pressed",
           "star grin cheer blue spark@tc")
event_look("lifecycle.finish_refused_working", "Finish refused",
           "squint flat out red lock@tr", "shake")
event_look("lifecycle.finish_refused_open_questions", "Finish asks first",
           "worried slant front amber ques@tr", "shake")
event_look("lifecycle.close_command", "Closed by Compass",
           "focus smile out blue lock@tr", "nod")
event_look("lifecycle.time_closes", "Closed by time",
           "lid yawn front blue clock@tr", "nod")
event_look("lifecycle.cancelled", "Cancelled",
           "lookr frown wl grey cross@tr", "nod")
event_look("lifecycle.newer_review", "Newer review",
           "lookr o wr violet up@tr")
event_look("lifecycle.answer_refused_ended", "Answer too late",
           "dizzy bigo shrug red cross@tl", "shake")

event_look("send.send_pressed", "Send pressed",
           "lookr smile lr white mail@tl", "lean")
event_look("send.save_with_listener", "Saved with listener",
           "star smile front green disk@tr")
event_look("send.save_without_listener", "Saved, no listener",
           "lookl smile down amber disk@tr", "nod")
event_look("send.send_failed", "Send failed",
           "worried frown shrug red mail@tr", "shake")
event_look("send.reload_during_send", "Reload mid-send",
           "dizzy o down amber mail@tl", "shake")
event_look("send.repeat_send_kept_once", "Kept once",
           "wide smirk lr white mail@tr", "blink")
event_look("send.send_back_on", "Send on again",
           "happy tongue wl green mail@tr")
event_look("send.listener_lost", "Listener lost",
           "tear smirk down amber signal@tr", "nod")
event_look("send.waiter_takes_send", "Taken",
           "star grin lr blue check@tl", "hop")
event_look("send.second_waiter_refused", "Second refused",
           "angry slant out red check@tr", "shake")
event_look("send.delivery_repeated", "Printed twice",
           "wide wavy cheeks white page@tr", "blink")
event_look("send.agent_working", "Started",
           "focus grin wr white play@tr", "spin")
event_look("send.agent_done", "Finished round",
           "wide grin lr green spark@tr", "hop")
event_look("send.stale_done_ignored", "Old done ignored",
           "lid smirk down grey check@tr", "nod")
event_look("send.agent_stopped", "Compass stopped",
           "cross frown down red pause@tr", "shake")
event_look("send.agent_hands_off", "Handed on",
           "wink smirk ll amber link@tl", "swing")
event_look("send.agent_returns", "Back",
           "wide smile wl green play@tl", "hop")
event_look("send.tour_starts", "Tour starts",
           "looku grin ll white eye@tl", "swing")
event_look("send.tour_ends", "Tour ends",
           "shut grin lr white eye@tl", "nod")
event_look("send.send_stranded", "Send stranded",
           "lookd bigo shrug amber ques@tl", "shake")
event_look("send.send_refused_nothing", "Nothing to send",
           "dot flat shrug white excl@tr", "nod")
event_look("send.reload_keeps_send", "Reload kept it",
           "wink o cheeks green disk@tl", "blink")

event_look("answer.answer_written", "Answer written",
           "star smile shrug white mail@tl h=45", "nod")
event_look("answer.waiter_takes_answer", "Answer taken up",
           "star smile lr green play@tr", "hop")
event_look("answer.agent_done_with_answer", "Answer done",
           "wide smile wl white check@tc", "hop")
event_look("answer.answer_ends_with_review", "Answer dropped",
           "lid flat shrug amber stop@tr h=270", "nod")

event_look("agent.wait_started", "Wait started",
           "star grin ll green signal@tl", "hop")
event_look("agent.wait_stopped", "Wait stopped",
           "shut slant front grey signal@tr", "nod")
event_look("agent.wait_hands_on", "Handed on",
           "focus teeth front amber mail@tr", "lean")
event_look("agent.turn_ends", "Turn ended",
           "shut o front grey zzz@tl", "nod")
event_look("agent.session_ends", "Session ends",
           "cross o shrug grey stop@tr tone=grey", "shake")
event_look("agent.session_returns", "Session back",
           "happy smirk wl green play@tr", "hop")
event_look("agent.wait_sees_end", "Saw the end",
           "lookr yawn lr blue hourglass@tr", "nod")

event_look("connection.stream_lost", "Link dropped",
           "worried wavy down red signal@tl", "jitter")
event_look("connection.stream_back", "Link back",
           "happy smile lr green signal@tr", "hop")
event_look("connection.service_stops", "Service stops",
           "cross flat down red link@tl", "nod")
event_look("connection.service_respawns", "Respawned",
           "wide grin cheeks amber bolt@tr", "hop")
event_look("connection.restart_catches_up", "Caught up",
           "lookd smile out green reload@tr", "spin")
event_look("connection.service_moves", "Service moves",
           "lookl grin wr violet link@tr", "swing")
event_look("connection.port_taken", "Address taken",
           "angry o shrug violet lock@tl", "shake")
event_look("connection.page_follows", "Page follows",
           "lookr grin cheeks green link@tl", "lean")
event_look("connection.port_freed", "Address free",
           "lookd frown ll white link@tr", "nod")
event_look("connection.service_back", "Service back",
           "star tongue out green link@tr", "hop")

event_look("page.note_typed", "Note typed",
           "lookd smirk cheeks white dots@tl", "nod")
event_look("page.note_saved", "Note saved",
           "happy smirk lr green disk@tr", "hop")
event_look("page.page_file_changed", "File changed",
           "wide frown ll amber page@tr", "jitter")
event_look("page.reload_when_quiet", "Reload starts",
           "dizzy grin down amber reload@tr", "spin")
event_look("page.reload_finished", "Reload done",
           "happy yawn down white reload@tl", "nod")
event_look("page.rebuilt_replays", "Drafts back",
           "wink grin wl green page@tr", "blink")
event_look("page.replay_done", "Replay done",
           "shut smile down green page@tl", "nod")
event_look("page.newer_with_unsaved", "Newer, unsaved",
           "tear frown wl violet up@tl", "lean")

event_look("tab.second_tab_opens", "Second tab",
           "looku dot down white tabs@tl", "blink")
event_look("tab.tab_loses_review", "Tab loses it",
           "tear flat shrug violet tabs@tl", "nod")
event_look("tab.use_this_tab", "Use this tab",
           "star smirk cheer white tabs@tc", "hop")

event_look("verdict.rival_answer_refused", "Rival refused",
           "angry teeth lr red swap@tr", "shake")
event_look("verdict.approve_pressed", "Approve",
           "lid teeth wl green check@tl", "hop")
event_look("verdict.changes_pressed", "Needs changes",
           "worried smirk wr amber excl@tl", "nod")
event_look("verdict.same_answer_again", "Same answer",
           "wide dot down grey check@tl", "blink")
event_look("verdict.finish_approves", "Left approved",
           "star smile out green check@tc", "hop")
event_look("verdict.answer_refused_working", "Answer waits",
           "lid o shrug red hourglass@tr", "shake")
event_look("verdict.approve_refused_open_questions", "Approve asks first",
           "wide frown lr amber ques@tl", "shake")

event_look("next.changes_pending", "Changes wait",
           "wide smirk cheeks violet plus@tr", "lean")
event_look("next.next_exists", "Next exists",
           "star grin wl green plus@tl", "hop")
event_look("next.last_changes_approved", "No next needed",
           "lid flat down green plus@tr", "nod")
event_look("next.time_drops_next", "Next dropped",
           "shut o down grey clock@tl", "nod")
event_look("next.cancel_drops_next", "Withdrawn, no next",
           "lid smirk cheeks grey cross@tl", "nod")
event_look("next.next_opened", "Opened next",
           "wide teeth wr green up@tl", "hop")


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
