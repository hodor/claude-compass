"""Ready-to-embed CSS and SMIL animations for review pages, no library.

Each function returns text to put in a page: the working band, a card moving
in, the Compass character in its three looks, and four moving pictures for a
card (steps that light up, a before and an after, bars that grow, small
pieces moved by the reader). The band and the character are read from the
files the review layer ships, so a page and the layer animate the same way.
Every animation stops under the reader's `prefers-reduced-motion` setting and
shows its final state.
"""

import functools
import hashlib
import html
import json
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

LAYER_DIR = Path(__file__).resolve().parents[2] / "obsidian" / "compass-review"
CHARACTER_FILE = LAYER_DIR / "character.js"
NOTES_FILE = LAYER_DIR / "notes.js"

SVG_NS = "http://www.w3.org/2000/svg"
SVG_NS_BRACED = "{%s}" % SVG_NS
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
    """The figure's pixels, palette, motion and names, read from
    `character.js`."""
    source = CHARACTER_FILE.read_text(encoding="utf-8")
    return {name: _literal(_statement(source, name))
            for name in ("LOOKS", "NAMES", "ART")}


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


def _pixels(rows: List[str], palette: Dict[str, str],
            at: Sequence[int] = (0, 0)) -> str:
    """The rows as one `<g>` per colour, in order of first appearance, each
    holding one rect per run, moved by `at` cells."""
    ox, oy = at
    groups: Dict[str, List[str]] = {}
    for letter, x, y, length in _runs(rows):
        groups.setdefault(letter, []).append(
            '<rect x="%d" y="%d" width="%d" height="1"/>' % (
                ox + x, oy + y, length))
    return "".join('<g fill="%s">%s</g>' % (palette[letter], "".join(rects))
                   for letter, rects in groups.items())


def _blink(values: str, seconds: float) -> str:
    return ('<animate attributeName="opacity" calcMode="discrete" '
            'values="%s" dur="%gs" repeatCount="indefinite"/>' % (
                values, seconds))


def _needle(look: str, art: Dict[str, Any]) -> str:
    """The needle for a look: an animated copy holding one frame per
    heading, shown one at a time, and a still copy of the first frame; or
    one plain needle when the look does not move it."""
    data = art["looks"][look]
    sequence = data["headings"]

    def frame(heading: int) -> str:
        return _pixels(art["arrow"][str(heading)], art["palette"],
                       data["disc"])

    if data["seconds"] is None:
        return '<g data-part="needle" data-heading="%d">%s</g>' % (
            sequence[0], frame(sequence[0]))
    frames = []
    for heading in dict.fromkeys(sequence):
        values = [1 if h == heading else 0 for h in sequence]
        frames.append('<g data-heading="%d" opacity="%d">%s%s</g>' % (
            heading, values[0], frame(heading),
            _blink(";".join(str(v) for v in values), data["seconds"])))
    return ('<g class="cn-live" data-part="needle" data-heading="%d">%s</g>'
            '<g class="cn-still" display="none" data-part="needle-still" '
            'data-heading="%d">%s</g>' % (
                sequence[0], "".join(frames), sequence[0], frame(sequence[0])))


def _mark(look: str, art: Dict[str, Any]) -> str:
    """The blinking mark (sparkle or exclamation) of a look: an animated
    copy and a still copy; empty for a look without one."""
    data = art["looks"][look]
    if not data["mark"]:
        return ""
    pixels = _pixels(data["mark"], art["palette"])
    blink = data["blink"]
    return ('<g class="cn-live" data-part="mark">%s%s</g>'
            '<g class="cn-still" display="none" data-part="mark-still">%s</g>' % (
                pixels, _blink(blink["values"], blink["seconds"]), pixels))


def character(look: str, size: int = 64) -> str:
    """The Compass character in one look, as a standalone SVG string.

    The figure is Pixel Buddy, a round blue buddy wearing a Map App disc
    whose arrow is the needle. `look` is "working" (the arrow turns a full
    circle), "done" (the buddy hops, the arrow points north, the face smiles,
    a sparkle twinkles) or "waiting" (an arm waves, the arrow wobbles, the
    brows lift, an exclamation mark blinks). `size` is the width and height
    in pixels. The figure is a 32 by 32 grid of rects read from
    `character.js`; it carries its own `<style>`, so the SVG pastes into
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
    art = data["ART"]
    body = "".join([
        _pixels(art["looks"][look]["under"], art["palette"]),
        _needle(look, art),
        _pixels(art["looks"][look]["face"], art["palette"]),
        _mark(look, art),
    ])
    return ('<svg xmlns="%s" class="cn-character-art" width="%d" height="%d" '
            'viewBox="0 0 %d %d" shape-rendering="crispEdges" role="img" '
            'aria-label="%s" focusable="false"><style>%s</style>'
            '<g stroke="none">%s</g></svg>' % (
                SVG_NS, size, size, art["grid"], art["grid"],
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


# ----- moving pictures for a card

REDUCED_RULE = "@media (prefers-reduced-motion:reduce){%s}"
LABEL_WORD_LIMIT = 3
INK = "#e2e8f0"
LINE = "#94a3b8"
DIM = "#475569"
PANEL = "#1e293b"
FRAME = DEFAULT_ACCENT
LIT = "#22c55e"
FLOW_STEP_SECONDS = 0.8
FLOW_FADE_SECONDS = 0.5
BARS_SECONDS = 0.9
BARS_STAGGER_SECONDS = 0.15
BARS_VALUE_SECONDS = 0.4
AFTER_DELAY_SECONDS = 1.2
AFTER_SECONDS = 0.8
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_ROOT_TAG = re.compile(r"<svg\b[^>]*>", re.IGNORECASE)
_VIEWBOX = re.compile(r"""\bviewBox\s*=\s*["']([^"']*)["']""")
_FORBIDDEN_ELEMENTS = {"script", "foreignobject", "iframe", "object", "embed"}
GLYPH_WIDTH = 0.55

Part = Union[str, Tuple[str, str]]


def _escape(text: str) -> str:
    """Text safe inside an SVG element or a double-quoted attribute."""
    return html.escape(text, quote=True)


def _check_labels(value: Any, name: str, least: int, most: int) -> List[str]:
    """A list of `least` to `most` labels of 1 to 3 words, as a new list.

    Raises ValueError naming `name` for anything else: a string in place of a
    list, a label that is empty, longer than 3 words (the limit `compass deck
    check` sets for a picture) or holds a control character.
    """
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a list of labels, not {value!r}")
    items = list(value)
    if not least <= len(items) <= most:
        raise ValueError(f"{name} must hold {least} to {most} labels, "
                         f"not {len(items)}")
    return [_check_label(item, name) for item in items]


def _check_label(label: Any, name: str) -> str:
    """The label itself when it is 1 to 3 words of plain text."""
    if not isinstance(label, str) or not label.strip():
        raise ValueError(f"every label in {name} must be a non-empty string, "
                         f"not {label!r}")
    if _CONTROL.search(label):
        raise ValueError(f"a label in {name} holds a control character: "
                         f"{label!r}")
    if len(label.split()) > LABEL_WORD_LIMIT:
        raise ValueError(f"a label in {name} is longer than "
                         f"{LABEL_WORD_LIMIT} words: {label!r}")
    return label.strip()


def _make_picture_id(kind: str, *inputs: Any) -> str:
    """A stable id for one picture: the same inputs give the same id and
    different inputs give another, so two pictures on a page never share ids."""
    digest = hashlib.sha1(json.dumps(
        [kind, inputs], sort_keys=True, default=str).encode("utf-8"))
    return "cn-%s-%s" % (kind, digest.hexdigest()[:8])


def _wrap_picture(kind: str, ident: str, width: int, height: int,
                  label: str, css: str, body: str, attrs: str = "") -> str:
    """One standalone `<svg>`: its own `<style>`, an id, `role="img"` and the
    accessible name `label`, so it pastes into a card or saves as a file.
    `attrs` adds attributes to the root."""
    return ('<svg xmlns="%s" id="%s" class="cn-art cn-%s-art" '
            'viewBox="0 0 %d %d" role="img" aria-label="%s" '
            'focusable="false"%s><style>%s</style>%s</svg>' % (
                SVG_NS, ident, kind, width, height, _escape(label),
                " " + attrs if attrs else "", css, body))


def _draw_box(x: float, y: float, width: float, height: float,
              extra: str = "", stroke: str = FRAME, fill: str = PANEL) -> str:
    """A rounded rectangle."""
    return ('<rect x="%s" y="%s" width="%s" height="%s" rx="6" fill="%s" '
            'stroke="%s"%s/>' % (_number(x), _number(y), _number(width),
                                 _number(height), fill, stroke, extra))


def _draw_text(x: float, y: float, label: str, size: int = 13,
               anchor: str = "middle", extra: str = "",
               fit: Optional[float] = None) -> str:
    """A label as an SVG `<text>`, escaped. With `fit`, the font shrinks
    (never below 8) until the label is no wider than `fit` units."""
    if fit is not None:
        size = max(8, min(size, int(fit / (GLYPH_WIDTH * len(label)))))
    return ('<text x="%s" y="%s" font-size="%d" text-anchor="%s" '
            'fill="%s"%s>%s</text>' % (_number(x), _number(y), size, anchor,
                                       INK, extra, _escape(label)))


def flow_steps(labels: Sequence[str]) -> str:
    """Steps that light up one after another and stay lit, as one `<svg>`.

    `labels` holds 2 to 6 step names of at most 3 words each. The boxes and
    the arrows between them start dim and light in order, 0.8 seconds apart,
    left to right; the last one stays lit. Under `prefers-reduced-motion`
    every step is lit from the start. Raises ValueError for a bad `labels`.
    """
    steps = _check_labels(labels, "labels", 2, 6)
    box_w, box_h, gap, pad = 76, 40, 28, 8
    width = pad * 2 + box_w * len(steps) + gap * (len(steps) - 1)
    height = 80
    body = []
    for index, step in enumerate(steps):
        left = pad + index * (box_w + gap)
        delay = "animation-delay:%gs" % (index * FLOW_STEP_SECONDS)
        if index:
            arrow_from = left - gap
            body.append(
                '<g class="cn-flow-arrow" style="%s"><line x1="%d" y1="40" '
                'x2="%d" y2="40" stroke="%s" stroke-width="2"/>'
                '<polygon points="%d,34 %d,40 %d,46" fill="%s"/></g>' % (
                    delay, arrow_from, left - 6, LIT, left - 8, left, left - 8,
                    LIT))
        body.append(
            '<g class="cn-flow-step" style="%s">%s%s</g>' % (
                delay, _draw_box(left, 20, box_w, box_h, stroke=LIT),
                _draw_text(left + box_w / 2, 45, step, fit=box_w - 8)))
    fade = FLOW_FADE_SECONDS
    css = (
        "@keyframes cn-flow-lit{from{opacity:.25}to{opacity:1}}"
        ".cn-flow-step,.cn-flow-arrow{animation:cn-flow-lit %gs ease backwards}"
        % fade + REDUCED_RULE % ".cn-flow-step,.cn-flow-arrow{animation:none}")
    return _wrap_picture(
        "flow", _make_picture_id("flow", steps), width, height,
        "Steps in order: " + ", ".join(steps), css, "".join(body))


def _nest_svg(svg_text: Any, name: str, x: float, y: float, width: float,
              height: float) -> str:
    """Another SVG's content placed in a box of this one, as a nested `<svg>`.

    The input must be one well-formed `<svg>` with a `viewBox` or a numeric
    `width` and `height`, and hold no script, `foreignObject`, event
    attribute, namespaced attribute or link outside itself. Raises ValueError
    otherwise.
    """
    if not isinstance(svg_text, str) or not svg_text.strip():
        raise ValueError(f"{name} must be an SVG string, not {svg_text!r}")
    text = svg_text.strip()
    try:
        root = ET.fromstring(text)
    except ET.ParseError as error:
        raise ValueError(f"{name} is not well-formed SVG: {error}") from error
    if root.tag != SVG_NS_BRACED + "svg":
        raise ValueError(f"{name} must be one <svg> element")
    for element in root.iter():
        tag = element.tag.rsplit("}", 1)[-1].lower()
        if tag in _FORBIDDEN_ELEMENTS or any(
                key.lower().startswith("on") or key.startswith("{")
                for key in element.attrib):
            raise ValueError(f"{name} holds <{tag}>, an event attribute or a "
                             f"namespaced attribute; a picture is drawn with "
                             f"shapes only")
        link = element.get("href", "").strip().lower()
        if link and not link.startswith(("#", "data:image/")):
            raise ValueError(f"{name} links to {link!r}; a picture holds "
                             f"only links inside itself and embedded images")
    opening = _ROOT_TAG.search(text)
    view = _VIEWBOX.search(opening.group(0)) if opening else None
    if view is None:
        try:
            view_box = "0 0 %s %s" % tuple(
                _number(float(re.sub(r"[a-z%]+$", "", root.get(side, ""))))
                for side in ("width", "height"))
        except ValueError:
            raise ValueError(f"{name} needs a viewBox or a numeric width and "
                             f"height") from None
    else:
        view_box = view.group(1)
    inner = "" if opening.group(0).endswith("/>") \
        else text[opening.end():text.rindex("</")]
    return ('<svg x="%s" y="%s" width="%s" height="%s" viewBox="%s">%s</svg>'
            % (_number(x), _number(y), _number(width), _number(height),
               _escape(view_box), inner))


def before_after(before_svg: str, after_svg: str,
                 labels: Sequence[str] = ("Before", "After")) -> str:
    """A before picture and an after picture side by side, each labelled, as
    one `<svg>`.

    `before_svg` and `after_svg` are standalone `<svg>` strings (a `viewBox`,
    or numeric `width` and `height`; no script or `foreignObject`). `labels`
    names the two sides, at most 3 words each. The before side shows first;
    the arrow and the after side fade in 1.2 seconds later. Under
    `prefers-reduced-motion` both sides show from the start. Raises
    ValueError for a bad picture or label.
    """
    names = _check_labels(labels, "labels", 2, 2)
    panel_w, panel_h, top, pad, gap = 140, 100, 28, 8, 42
    left_x = pad
    right_x = pad + panel_w + gap
    width = right_x + panel_w + pad
    before = _nest_svg(before_svg, "before_svg", left_x + 4, top + 4,
                     panel_w - 8, panel_h - 8)
    after = _nest_svg(after_svg, "after_svg", right_x + 4, top + 4,
                    panel_w - 8, panel_h - 8)
    mid = top + panel_h / 2
    body = (
        '<g class="cn-ba-before">%s%s%s</g>'
        '<g class="cn-ba-after">'
        '<line x1="%d" y1="%s" x2="%d" y2="%s" stroke="%s" stroke-width="2"/>'
        '<polygon points="%d,%s %d,%s %d,%s" fill="%s"/>%s%s%s</g>' % (
            _draw_text(left_x + panel_w / 2, 18, names[0], 14, fit=panel_w),
            _draw_box(left_x, top, panel_w, panel_h, fill="none", stroke=DIM),
            before, left_x + panel_w + 6, _number(mid),
            right_x - 12, _number(mid), LINE, right_x - 14, _number(mid - 6),
            right_x - 6, _number(mid), right_x - 14, _number(mid + 6), LINE,
            _draw_text(right_x + panel_w / 2, 18, names[1], 14, fit=panel_w),
            _draw_box(right_x, top, panel_w, panel_h, fill="none", stroke=LIT),
            after))
    css = (
        "@keyframes cn-ba-in{from{opacity:0}to{opacity:1}}"
        ".cn-ba-after{animation:cn-ba-in %gs ease %gs backwards}" % (
            AFTER_SECONDS, AFTER_DELAY_SECONDS)
        + REDUCED_RULE % ".cn-ba-after{animation:none}")
    return _wrap_picture(
        "ba", _make_picture_id("ba", before_svg, after_svg, names), width,
        top + panel_h + pad, "%s, then %s" % (names[0], names[1]), css, body)


def bars_grow(values: Sequence[float], labels: Sequence[str]) -> str:
    """Bars that grow from nothing to their values, as one `<svg>`.

    `values` holds 2 to 8 numbers that are 0 or more, at least one above 0,
    and `labels` one name of at most 3 words for each. The longest bar fills
    the chart; the others keep their share of it, and each value shows at the
    right when its bar is full. Under `prefers-reduced-motion` the bars show
    at full length from the start. Raises ValueError for a bad `values` or
    `labels`, or when their counts differ.
    """
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ValueError(f"values must be a list of numbers, not {values!r}")
    numbers = list(values)
    names = _check_labels(labels, "labels", 2, 8)
    if len(numbers) != len(names):
        raise ValueError(f"values holds {len(numbers)} numbers but labels "
                         f"holds {len(names)}")
    for value in numbers:
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or not math.isfinite(value) or value < 0:
            raise ValueError(f"every value must be a number of 0 or more, "
                             f"not {value!r}")
    top = max(numbers)
    if top <= 0:
        raise ValueError("at least one value must be above 0")
    label_w, bar_w, value_w, row, pad = 104, 140, 48, 32, 8
    left = pad + label_w
    width = left + bar_w + value_w + pad
    body = ['<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" '
            'stroke-width="2"/>' % (left, pad, left, pad + row * len(names),
                                    LINE)]
    for index, (value, name) in enumerate(zip(numbers, names)):
        y = pad + index * row
        delay = "animation-delay:%gs" % (index * BARS_STAGGER_SECONDS)
        name_text = _draw_text(pad, y + 21, name, anchor="start",
                               fit=label_w - 8)
        value_text = _draw_text(
            left + bar_w + 8, y + 21, _number(value), anchor="start",
            extra=' class="cn-bar-value" style="animation-delay:%gs"' % (
                BARS_SECONDS + index * BARS_STAGGER_SECONDS))
        body.append(
            '%s<rect class="cn-bar" x="%d" y="%d" width="%s" height="%d" '
            'fill="%s" style="%s"/>%s' % (
                name_text, left, y + 5, _number(bar_w * value / top),
                row - 10, LIT, delay, value_text))
    css = (
        "@keyframes cn-bar-grow{from{transform:scaleX(0)}to{transform:scaleX(1)}}"
        "@keyframes cn-bar-show{from{opacity:0}to{opacity:1}}"
        ".cn-bar{transform-box:fill-box;transform-origin:0 50%%;"
        "animation:cn-bar-grow %gs cubic-bezier(.2,.8,.2,1) backwards}"
        ".cn-bar-value{animation:cn-bar-show %gs ease backwards}" % (
            BARS_SECONDS, BARS_VALUE_SECONDS)
        + REDUCED_RULE % ".cn-bar,.cn-bar-value{animation:none}")
    return _wrap_picture(
        "bars", _make_picture_id("bars", numbers, names), width,
        pad * 2 + row * len(names), "Bars: " + ", ".join(
            "%s %s" % (n, _number(v)) for n, v in zip(names, numbers)),
        css, "".join(body))


def step_through(parts: Sequence[Part]) -> str:
    """Small pieces shown one at a time, moved by the reader with Back and
    Next buttons, as one `<svg>`.

    Each of 2 to 6 `parts` is a label of at most 3 words, or a pair
    `(label, svg)` that puts a small `<svg>` string (see `before_after` for
    what it may hold) under the label. The first piece shows at the start;
    clicking Next or Back runs SMIL `<set>` elements that swap the pieces
    inside the picture, so the address and the scroll position stay as they
    are, and no script runs. Under `prefers-reduced-motion` the buttons give
    way to every piece shown in a column, each with its counter. Raises
    ValueError for a bad part.
    """
    if isinstance(parts, (str, bytes)) or not isinstance(parts, Sequence):
        raise ValueError(f"parts must be a list, not {parts!r}")
    items: List[Tuple[str, Optional[str]]] = []
    for part in parts:
        if isinstance(part, str):
            items.append((_check_label(part, "parts"), None))
        elif isinstance(part, (tuple, list)) and len(part) == 2:
            _nest_svg(part[1], "parts", 0, 0, 1, 1)
            items.append((_check_label(part[0], "parts"), part[1]))
        else:
            raise ValueError(f"each part must be a label or a (label, svg) "
                             f"pair, not {part!r}")
    if not 2 <= len(items) <= 6:
        raise ValueError(f"parts must hold 2 to 6 pieces, not {len(items)}")
    ident = _make_picture_id("steps", items)
    total = len(items)
    width, height = 260, 128
    # SMIL reads a hyphen in an id before ".click" as an offset sign, so the
    # buttons carry ids of letters and digits only.
    key = ident.replace("-", "")

    def piece(index: int, interactive: bool) -> str:
        """One piece: its frame, label, picture and counter, and, in the
        interactive copy, its Back and Next buttons."""
        number = index + 1
        label, drawing = items[index]
        if drawing is None:
            inside = _draw_text(width / 2, 58, label, 18, fit=width - 40)
        else:
            inside = _draw_text(width / 2, 26, label, 14, fit=width - 40) \
                + _nest_svg(drawing, "parts", 20, 34, width - 40, 54)
        counter = _draw_text(width / 2, 116, "%d of %d" % (number, total), 12)
        buttons = ""
        if interactive:
            if number > 1:
                buttons += _button("%sb%d" % (key, number), "Back",
                                   8, LINE)
            if number < total:
                buttons += _button("%sn%d" % (key, number), "Next",
                                   width - 72, FRAME)
        return ('%s%s%s%s' % (_draw_box(8, 6, width - 16, 88), inside,
                              counter, buttons))

    live = []
    for index in range(total):
        number = index + 1
        shows = ["%sn%d.click" % (key, number - 1)] if number > 1 else []
        shows += ["%sb%d.click" % (key, number + 1)] if number < total \
            else []
        hides = (["%sn%d.click" % (key, number)] if number < total
                 else []) + (["%sb%d.click" % (key, number)]
                             if number > 1 else [])
        switches = ""
        if shows:
            switches += ('<set attributeName="display" to="inline" '
                         'begin="%s"/>' % "; ".join(shows))
        if hides:
            switches += ('<set attributeName="display" to="none" '
                         'begin="%s"/>' % "; ".join(hides))
        live.append(
            '<g class="cn-step" id="%s-%d" role="group" '
            'aria-label="Step %d of %d"%s>%s%s</g>' % (
                ident, number, number, total,
                "" if number == 1 else ' display="none"',
                piece(index, True), switches))
    still = ['<g class="cn-step-still" transform="translate(0 %d)" '
             'role="group" aria-label="Step %d of %d">%s</g>' % (
                 index * height, index + 1, total, piece(index, False))
             for index in range(total)]
    css = (
        ".cn-step-go{cursor:pointer}"
        ".cn-steps-still{display:none}" + REDUCED_RULE % (
            "#%s{aspect-ratio:%d/%d}.cn-steps-live{display:none}"
            ".cn-steps-still{display:inline}" % (ident, width,
                                                 height * total)))
    return _wrap_picture(
        "steps", ident, width, height,
        "%d pieces to move through: %s" % (total, ", ".join(
            label for label, _ in items)),
        css, '<g class="cn-steps-live">%s</g><g class="cn-steps-still" '
        'display="none">%s</g>' % ("".join(live), "".join(still)),
        'preserveAspectRatio="xMidYMin meet"')


def _button(ident: str, label: str, x: float, stroke: str) -> str:
    """A Back or Next button of `step_through`: a group the reader clicks,
    named `ident` so the `<set>` elements of the pieces listen to it."""
    return ('<g class="cn-step-go" id="%s" role="button" tabindex="0" '
            'aria-label="%s">%s%s</g>' % (
                ident, label, _draw_box(x, 100, 64, 22, stroke=stroke),
                _draw_text(x + 32, 116, label, 12)))
