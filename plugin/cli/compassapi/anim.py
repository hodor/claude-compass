"""Ready-to-embed CSS and SMIL animations for review pages, no library.

Each function returns text to put in a page: the working band, a card moving
in, and the Compass character in its three looks. The band and the character
are read from the files the review layer ships, so a page and the layer
animate the same way. Every animation stops under the reader's
`prefers-reduced-motion` setting.
"""

import functools
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

LAYER_DIR = Path(__file__).resolve().parents[2] / "obsidian" / "compass-review"
CHARACTER_FILE = LAYER_DIR / "character.js"
NOTES_FILE = LAYER_DIR / "notes.js"

SVG_NS = "http://www.w3.org/2000/svg"
DEFAULT_ACCENT = "#82c4ff"
BAND_WORDS = "Compass is working"
CARD_FROM_PX = -240
CARD_SECONDS = 0.8
CARD_EASE = "cubic-bezier(.2,.8,.2,1)"

# The CSS the character's figure carries: the animated needle and mark show
# by default and their still copies replace them under reduced motion.
CHARACTER_CSS = (
    ".cn-character-art .cn-still{display:none}"
    "@media (prefers-reduced-motion:reduce){"
    ".cn-character-art .cn-live{display:none}"
    ".cn-character-art .cn-still{display:inline}}"
)

_STRING = re.compile(r'("(?:[^"\\]|\\.)*")')
_BARE_KEY = re.compile(r"([{,]\s*)([A-Za-z_]\w*)\s*:")
_TRAILING_COMMA = re.compile(r",(\s*[\]}])")
_FREEZE = re.compile(r"^Object\.freeze\((.*)\)$", re.DOTALL)
_SAFE_COLOR = re.compile(
    r"#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})|[A-Za-z]+")
_CSS_WIDE = ("inherit", "initial", "unset", "revert", "revert-layer")
_BAND_RULE = re.compile(r'^\s*"((?:\.cn-band|@keyframes cn-sweep)[^"]*)",?\s*$',
                        re.MULTILINE)


def _statement(source: str, name: str) -> str:
    """The text between `const <name> =` and the `;` that ends it, skipping
    any `;` inside a string."""
    match = re.search(r"\bconst\s+%s\s*=\s*" % re.escape(name), source)
    if not match:
        raise ValueError(f"{CHARACTER_FILE.name} defines no {name}")
    start = match.end()
    quote = None
    skip = False
    for index in range(start, len(source)):
        char = source[index]
        if skip:
            skip = False
        elif quote:
            if char == "\\":
                skip = True
            elif char == quote:
                quote = None
        elif char in "\"'":
            quote = char
        elif char == ";":
            return source[start:index].strip()
    raise ValueError(f"{CHARACTER_FILE.name}: {name} has no closing semicolon")


def _literal(text: str) -> Any:
    """A JavaScript data literal (bare keys, trailing commas) as Python."""
    freeze = _FREEZE.match(text)
    if freeze:
        text = freeze.group(1)
    parts = _STRING.split(text)
    for index in range(0, len(parts), 2):
        part = _BARE_KEY.sub(r'\1"\2":', parts[index])
        parts[index] = _TRAILING_COMMA.sub(r"\1", part)
    return json.loads("".join(parts))


@functools.lru_cache(maxsize=1)
def _character_data() -> Dict[str, Any]:
    """The figure's grids, palette, names and motion, read from
    `character.js`."""
    source = CHARACTER_FILE.read_text(encoding="utf-8")
    names = ("GRID", "HUB", "LOOKS", "NAMES", "PALETTE", "UNDER", "NEEDLE",
             "FACE", "MARK", "SPIN_STEPS", "WOBBLE", "MOTION", "MARK_BLINK")
    return {name: _literal(_statement(source, name)) for name in names}


def _number(value: float) -> str:
    """A number as the shortest text that keeps five decimals."""
    text = ("%.5f" % value).rstrip("0").rstrip(".")
    return text or "0"


def _runs(rows: List[str]) -> List[Tuple[str, int, int, int]]:
    """`(letter, x, y, length)` for each horizontal run of one letter, in
    reading order; `.` is clear."""
    found = []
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
            found.append((letter, x, y, end - x + 1))
            x = end + 1
    return found


def _pixels(rows: List[str], palette: Dict[str, str]) -> str:
    """The rows as one `<g>` per colour, in order of first appearance, each
    holding one rect per run."""
    groups: Dict[str, List[str]] = {}
    for letter, x, y, length in _runs(rows):
        groups.setdefault(letter, []).append(
            '<rect x="%d" y="%d" width="%d" height="1"/>' % (x, y, length))
    return "".join('<g fill="%s">%s</g>' % (palette[letter], "".join(rects))
                   for letter, rects in groups.items())


def _needle(look: str, data: Dict[str, Any]) -> str:
    """The needle for a look: an animated copy and a still copy, or one
    plain needle when the look does not move it."""
    hub = data["HUB"]
    motion = data["MOTION"][look]
    pixels = _pixels(data["NEEDLE"], data["PALETTE"])
    if look == "done":
        return '<g data-part="needle" data-heading="%g">%s</g>' % (
            motion["rest"], pixels)
    if look == "working":
        steps = data["SPIN_STEPS"]
        headings = [motion["rest"] + 360.0 * i / steps
                    for i in range(steps + 1)]
    else:
        headings = list(data["WOBBLE"]) + [data["WOBBLE"][0]]
    last = len(headings) - 1
    turn = 'transform="rotate(%g %d %d)"' % (motion["rest"], hub, hub)
    animation = (
        '<animateTransform attributeName="transform" type="rotate" '
        'calcMode="discrete" values="%s" keyTimes="%s" dur="%gs" '
        'repeatCount="indefinite"/>' % (
            ";".join("%g %d %d" % (h, hub, hub) for h in headings),
            ";".join(_number(i / last) for i in range(last + 1)),
            motion["seconds"]))
    return ('<g class="cn-live" data-part="needle" data-heading="%g" %s>%s%s'
            '</g><g class="cn-still" display="none" data-part="needle-still" %s>%s</g>' % (
                motion["rest"], turn, pixels, animation, turn, pixels))


def _mark(look: str, data: Dict[str, Any]) -> str:
    """The blinking mark (sparkle or exclamation) of a look: an animated
    copy and a still copy; empty for a look without one."""
    rows = data["MARK"].get(look)
    if not rows:
        return ""
    pixels = _pixels(rows, data["PALETTE"])
    blink = data["MARK_BLINK"][look]
    animation = ('<animate attributeName="opacity" calcMode="discrete" '
                 'values="%s" dur="%gs" repeatCount="indefinite"/>' % (
                     blink["values"], blink["seconds"]))
    return ('<g class="cn-live" data-part="mark">%s%s</g>'
            '<g class="cn-still" display="none" data-part="mark-still">%s</g>' % (
                pixels, animation, pixels))


def character(look: str, size: int = 64) -> str:
    """The Compass character in one look, as a standalone SVG string.

    `look` is "working" (the needle turns a full circle), "done" (the needle
    points north, the face smiles, a sparkle twinkles) or "waiting" (the
    needle swings, the brows lift, an exclamation mark blinks). `size` is the
    width and height in pixels. The figure is a 16 by 16 grid of rects read
    from `character.js`; it carries its own `<style>`, so the SVG pastes into
    a page or saves as a file, and it holds still under
    `prefers-reduced-motion`. Raises ValueError for an unknown look or a
    `size` that is not a positive whole number.
    """
    data = _character_data()
    if not isinstance(look, str) or look not in data["LOOKS"]:
        raise ValueError(
            f"unknown look {look!r}: use one of {', '.join(data['LOOKS'])}")
    if isinstance(size, bool) or not isinstance(size, int) or size < 1:
        raise ValueError(f"size must be a whole number of at least 1, "
                         f"not {size!r}")
    body = "".join([
        _pixels(data["UNDER"], data["PALETTE"]),
        _needle(look, data),
        _pixels(data["FACE"][look], data["PALETTE"]),
        _mark(look, data),
    ])
    return ('<svg xmlns="%s" class="cn-character-art" width="%d" height="%d" '
            'viewBox="0 0 %d %d" shape-rendering="crispEdges" role="img" '
            'aria-label="%s" focusable="false"><style>%s</style>'
            '<g stroke="none">%s</g></svg>' % (
                SVG_NS, size, size, data["GRID"], data["GRID"],
                data["NAMES"][look], CHARACTER_CSS, body))


def _accent(accent: Optional[str]) -> str:
    """The `--cn-accent` declaration for a colour, or nothing for None."""
    if accent is None:
        return ""
    if not isinstance(accent, str) or not _SAFE_COLOR.fullmatch(accent) \
            or accent.lower() in _CSS_WIDE:
        raise ValueError(f"accent must be a hex colour or a colour name, "
                         f"not {accent!r}")
    return ".cn-band{--cn-accent:%s}" % accent


def working_band(accent: Optional[str] = DEFAULT_ACCENT) -> Tuple[str, str]:
    """The working band: a light sweeping along the top edge of the page.

    Returns `(html, css)`. Put `html` as the first child of `<body>` and
    `css` in a `<style>`. The band is fixed to the top, takes no clicks, and
    holds a screen-reader line "Compass is working" with role "status".
    `accent` is a hex colour or a colour name for the sweep; None leaves the
    colour to the page's own `--cn-accent`. The rules are the band rules of
    `notes.js`. Under `prefers-reduced-motion` the sweep stops and the band
    stays lit.
    """
    rules = _BAND_RULE.findall(NOTES_FILE.read_text(encoding="utf-8"))
    has_band = any(rule.startswith(".cn-band{") for rule in rules)
    has_sweep = any(rule.startswith("@keyframes cn-sweep") for rule in rules)
    if not (has_band and has_sweep):
        raise ValueError(f"{NOTES_FILE.name} holds no band rules")
    reduced = "@media (prefers-reduced-motion:reduce){.cn-band{animation:none}}"
    css = "\n".join(filter(None, [_accent(accent), *rules, reduced]))
    html = ('<div class="cn-band" role="status"><span class="cn-band-words">'
            '%s</span></div>' % BAND_WORDS)
    return html, css


def _balanced(text: str) -> bool:
    """True when every `[` and `(` of `text` is closed in order."""
    closing = {"]": "[", ")": "("}
    open_marks: List[str] = []
    for char in text:
        if char in "[(":
            open_marks.append(char)
        elif char in closing:
            if not open_marks or open_marks.pop() != closing[char]:
                return False
    return not open_marks


def card_enter(css_selector: str) -> str:
    """CSS that slides the cards matching `css_selector` in from the left.

    Each match moves 240 pixels to its place in 0.8 seconds, easing out, once
    when it appears. Returns the CSS for a `<style>`. `css_selector` is a
    plain selector such as `article.card` or `[data-card-id="c-1"]`; a
    selector that is empty or holds a brace, a semicolon, an `@`, a `<`, a
    comment mark or a line break raises ValueError. Under
    `prefers-reduced-motion` the card appears in place with no movement.
    """
    if not isinstance(css_selector, str) or not css_selector.strip():
        raise ValueError("css_selector must be a non-empty string")
    if re.search(r"[{};@<]|/\*|\*/|[\r\n]|\\$", css_selector.strip()) \
            or css_selector.count('"') % 2 or css_selector.count("'") % 2 \
            or not _balanced(css_selector):
        raise ValueError(f"css_selector is not a plain selector: "
                         f"{css_selector!r}")
    selector = css_selector.strip()
    return (
        "@keyframes cn-card-enter{from{transform:translateX(%dpx)}"
        "to{transform:translateX(0)}}\n"
        "%s{animation:cn-card-enter %gs %s backwards}\n"
        "@media (prefers-reduced-motion:reduce){%s{animation:none}}" % (
            CARD_FROM_PX, selector, CARD_SECONDS, CARD_EASE, selector))
