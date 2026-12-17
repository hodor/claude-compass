"""Tests for the web seam of `iconlib` and for `compass icons sheet`.

Contract pinned here (TASK-615):

- `iconlib.icon_id(meaning)` returns the sprite symbol id of a meaning;
  `iconlib.sprite()` returns the built sprite, one `<symbol>` per icon, to be
  embedded once in a page; `iconlib.inline(meaning, size=16)` returns one icon
  as inline SVG. All three draw with `currentColor` and `aria-hidden`; the
  caller places the word.
- `compass icons sheet` writes one page and opens it in the browser unless
  `--no-open` is given; `--out FILE` names the page. Every icon sits beside
  its word at the sizes 14, 16, 18, 24 and 32, in a light half and a dark
  half, with the contrast of icon against background printed under each half
  and a contrast under 3 to 1 printed as a failure. `--sizes` replaces the
  sizes, each at 1x and 2x. `--guess` hides the words, shuffles the icons and
  offers one text input per icon; `iconlib.save_guesses` writes one answers
  file per sitting, each answer with its size.
- The page is one self-contained file: no network address, no sibling file,
  no `<table>`, a dark half that is dark, no absolute path, no em or en dash.

Page markup the tests rely on (the plan names none, so the builder takes
these from here): each drawn icon is an `<svg>` carrying `data-icon` (the
meaning id), `data-size`, `data-scale` (`1` or `2`), `width` and `height`
equal to size times scale, `aria-hidden="true"`, and a `<use href="#id">`;
each half is an element with `data-theme="light"` or `data-theme="dark"`
holding one element with `data-contrast` (the ratio to two decimals),
`data-contrast-status` (`pass` or `fail`), `data-foreground` and
`data-background` (hex colours), whose text prints the ratio and the status
word. `iconlib.build_sheet(guess=False, sizes=None, colors=None)` returns the
page text.

Adversarial themes: a meaning mapped to another meaning's picture, a sprite
that loses the line attributes, an inline icon that keeps a fixed colour or
a stale size, a page that draws an icon the sprite lacks or embeds the sprite
twice, a dark half that is only named dark, a contrast of 2.995 that rounds
to the printed 3.00 and passes, a failing half that hides behind a passing
one, a guess page that leaks a word, a page that loads anything from outside
itself, a path of the machine that wrote the page, and a browser that opens
under test.
"""

import io
import json
import os
import re
import subprocess
import sys
import webbrowser
import xml.etree.ElementTree as ElementTree
from contextlib import redirect_stderr, redirect_stdout
from html.parser import HTMLParser
from pathlib import Path

import pytest

CLI_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = CLI_DIR.parent.parent
sys.path.insert(0, str(CLI_DIR))

import iconlib  # noqa: E402

DEFAULT_SIZES = {14, 16, 18, 24, 32}
THEMES = ("light", "dark")
VOID_TAGS = frozenset((
    "meta", "link", "input", "img", "br", "hr", "source", "area", "base",
    "col", "embed", "param", "track", "wbr"))
NAMESPACE = "http://www.w3.org/2000/svg"

LIGHT_PASSING_EDGE = {"foreground": "#949494", "background": "#ffffff"}
LIGHT_FAILING_EDGE = {"foreground": "#959595", "background": "#ffffff"}
DARK_PASSING_EDGE = {"foreground": "#696969", "background": "#1e1e1e"}
DARK_FAILING_EDGE = {"foreground": "#686868", "background": "#1e1e1e"}
LIGHT_STRONG = {"foreground": "#222222", "background": "#fafafa"}
DARK_STRONG = {"foreground": "#eeeeee", "background": "#101010"}


class Node:
    """One element of a parsed page, in document order."""

    def __init__(self, tag, attrs, parent, sequence):
        self.tag = tag
        self.attrs = dict(attrs)
        self.parent = parent
        self.sequence = sequence
        self.items = []


class PageParser(HTMLParser):
    """Builds a tree of `Node` from page text, tolerant of unclosed tags."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", [], None, 0)
        self.current = self.root
        self.counter = 0

    def make_node(self, tag, attrs):
        self.counter += 1
        node = Node(tag, attrs, self.current, self.counter)
        self.current.items.append(node)
        return node

    def handle_starttag(self, tag, attrs):
        node = self.make_node(tag, attrs)
        if tag not in VOID_TAGS:
            self.current = node

    def handle_startendtag(self, tag, attrs):
        self.make_node(tag, attrs)

    def handle_endtag(self, tag):
        probe = self.current
        while probe is not self.root and probe.tag != tag:
            probe = probe.parent
        if probe is not self.root:
            self.current = probe.parent

    def handle_data(self, data):
        self.current.items.append(data)


def parse_page(html):
    parser = PageParser()
    parser.feed(html)
    parser.close()
    return parser.root


def list_nodes(node):
    for item in node.items:
        if isinstance(item, Node):
            yield item
            yield from list_nodes(item)


def collect_text(node):
    """Visible text under `node`: script and style bodies are left out."""
    if node.tag in ("script", "style"):
        return ""
    parts = []
    for item in node.items:
        parts.append(collect_text(item) if isinstance(item, Node) else item)
    return " ".join(parts)


def find_cells(root):
    return [n for n in list_nodes(root)
            if n.tag == "svg" and "data-icon" in n.attrs]


def find_theme(node):
    while node is not None:
        if "data-theme" in node.attrs:
            return node.attrs["data-theme"]
        node = node.parent
    return None


def find_halves(root):
    return {n.attrs["data-theme"]: n for n in list_nodes(root)
            if "data-theme" in n.attrs}


def key_cells(cells):
    return {(c.attrs["data-icon"], c.attrs["data-size"],
             c.attrs.get("data-scale"), find_theme(c)) for c in cells}


def read_meanings():
    return iconlib.load()


def list_icon_meanings():
    return [m for m in read_meanings() if m.get("icon")]


def strip_namespace(tag):
    return tag.rsplit("}", 1)[-1]


def measure_luminance(colour):
    digits = colour.lstrip("#")
    channels = []
    for start in (0, 2, 4):
        value = int(digits[start:start + 2], 16) / 255
        channels.append(
            value / 12.92 if value <= 0.03928
            else ((value + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def compute_contrast(first, second):
    high, low = sorted((measure_luminance(first), measure_luminance(second)),
                       reverse=True)
    return (high + 0.05) / (low + 0.05)


def list_fixed_colours(element):
    """Every fill, stroke, colour or style value in the tree that is not
    `currentColor` or `none`."""
    found = []
    for node in element.iter():
        for name, value in node.attrib.items():
            if name in ("fill", "stroke", "color", "stop-color",
                        "flood-color") and value not in (
                            "currentColor", "none"):
                found.append((strip_namespace(node.tag), name, value))
            if name == "style":
                found.append((strip_namespace(node.tag), name, value))
    return found


def list_shapes(element):
    return [(strip_namespace(child.tag), dict(child.attrib))
            for child in element if strip_namespace(child.tag) != "title"]


class DummyProcess:
    """Stands in for a launched process so no program starts."""

    returncode = 0

    def __init__(self, *args, **kwargs):
        self.args = args

    def communicate(self, *args, **kwargs):
        return ("", "")

    def wait(self, *args, **kwargs):
        return 0

    def poll(self):
        return 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def guard_browser(monkeypatch):
    """Replace every way a program opens a page with a recorder."""
    calls = []

    def record(name):
        def recorder(*args, **kwargs):
            calls.append((name, args, kwargs))
            return True
        return recorder

    for name in ("open", "open_new", "open_new_tab"):
        monkeypatch.setattr(webbrowser, name, record(f"webbrowser.{name}"))
    monkeypatch.setattr(os, "startfile", record("os.startfile"),
                        raising=False)
    monkeypatch.setattr(os, "system", record("os.system"))

    def launch(*args, **kwargs):
        calls.append(("subprocess.Popen", args, kwargs))
        return DummyProcess(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", launch)
    return calls


def run_icons(args):
    """Run `compass icons` in-process; return (exit code, stdout, stderr)."""
    from commands import icons

    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = icons.run(args)
    return code, out.getvalue(), err.getvalue()


def run_sheet(tmp_path, *flags, open_page=False):
    """Run `compass icons sheet` into an empty folder; return the exit code,
    the page text (None when no page was written), stdout, stderr and the
    folder."""
    folder = tmp_path / "out"
    folder.mkdir()
    page = folder / "sheet.html"
    args = ["sheet", "--out", str(page), *flags]
    if not open_page:
        args.append("--no-open")
    code, out, err = run_icons(args)
    text = page.read_text(encoding="utf-8") if page.exists() else None
    return code, text, out, err, folder


def build_page(**options):
    return iconlib.build_sheet(**options)


def expect_cells(meanings, sizes, scales, themes):
    return {(m["id"], str(size), str(scale), theme)
            for m in meanings for size in sizes for scale in scales
            for theme in themes}


# ---------------------------------------------------------------- the seam


def test_icon_id_returns_the_sprite_symbol_id_of_each_meaning():
    """Adversarial where: a page that asks `icon_id` for a meaning and gets
    another meaning's symbol, or an id the sprite never defines, draws the
    wrong picture or nothing; every meaning with an icon must map to its own
    symbol, one symbol each, and two meanings must never share an id."""
    sprite = ElementTree.fromstring(iconlib.sprite().split("-->", 1)[-1])
    symbols = [e.attrib["id"] for e in sprite.iter()
               if strip_namespace(e.tag) == "symbol"]
    problems = []
    seen = {}
    for meaning in list_icon_meanings():
        found = iconlib.icon_id(meaning["id"])
        if symbols.count(found) != 1:
            problems.append(f"{meaning['id']}: {found!r} is in the sprite "
                            f"{symbols.count(found)} times")
        if found in seen:
            problems.append(f"{meaning['id']} and {seen[found]} share {found}")
        seen[found] = meaning["id"]
    expected = {"note": "compass-message-square",
                "review": "compass-circle-check",
                "approved": "compass-thumbs-up"}
    for meaning_id, symbol in expected.items():
        if iconlib.icon_id(meaning_id) != symbol:
            problems.append(f"{meaning_id}: expected {symbol}")
    assert not problems, "\n".join(problems)


def test_icon_id_gives_no_invented_id_for_a_word_only_or_unknown_meaning():
    """Adversarial where: a meaning with no icon (`confidence-high` is shown
    as its word alone) or an id nobody defined must not come back as a
    plausible `compass-...` id, because a page would then draw a `<use>` of
    a symbol that does not exist; each row returns None or raises."""
    rows = {
        "word-only meaning": "confidence-high",
        "unknown id": "no-such-meaning",
        "empty id": "",
        "a symbol id in place of a meaning id": "compass-message-square",
    }
    problems = []
    for name, value in rows.items():
        try:
            got = iconlib.icon_id(value)
        except (LookupError, ValueError):
            continue
        if got is not None:
            problems.append(f"{name}: returned {got!r}")
    assert not problems, "\n".join(problems)


def test_sprite_returns_the_built_sprite_with_one_symbol_per_icon():
    """Adversarial where: a sprite that differs from the built file, carries
    a symbol twice, loses the line attributes a symbol needs once it leaves
    the root, loads anything by network address or drops the licence notice
    would break every page that embeds it."""
    built = (iconlib.BUILD_DIR / "sprite.svg").read_bytes().decode("utf-8")
    text = iconlib.sprite()
    assert text.replace("\r\n", "\n") == built.replace("\r\n", "\n")
    root = ElementTree.fromstring(text)
    symbols = [e for e in root if strip_namespace(e.tag) == "symbol"]
    ids = [s.attrib["id"] for s in symbols]
    assert sorted(ids) == sorted(
        iconlib.icon_id(m["id"]) for m in list_icon_meanings())
    assert len(set(ids)) == len(ids)
    problems = []
    for symbol in symbols:
        for name, value in (("stroke", "currentColor"), ("stroke-width", "2"),
                            ("viewBox", "0 0 24 24")):
            if symbol.attrib.get(name) != value:
                problems.append(f"{symbol.attrib['id']}: {name} is "
                                f"{symbol.attrib.get(name)!r}")
    assert not problems, "\n".join(problems)
    assert not list_fixed_colours(root)
    assert "ISC License" in text
    assert "http" not in text.replace(f'xmlns="{NAMESPACE}"', "")


def test_inline_draws_each_meaning_with_the_shapes_of_its_file():
    """Adversarial where: an inline icon built from the wrong file, from a
    scaled copy, with a fixed colour, with its line attributes left on the
    file's root and so lost, visible to a screen reader or carrying its own
    text would put a second word or a wrong picture on a page; every meaning
    with an icon must match its source file shape for shape."""
    problems = []
    for meaning in list_icon_meanings():
        text = iconlib.inline(meaning["id"])
        root = ElementTree.fromstring(text)
        source = ElementTree.parse(
            iconlib.ICONS_DIR / iconlib.SVG_FOLDER / meaning["icon"]
        ).getroot()
        label = meaning["id"]
        if strip_namespace(root.tag) != "svg":
            problems.append(f"{label}: root is {root.tag}")
            continue
        if list_shapes(root) != list_shapes(source):
            problems.append(f"{label}: shapes differ from {meaning['icon']}")
        if root.attrib.get("aria-hidden") != "true":
            problems.append(f"{label}: not aria-hidden")
        for name in ("viewBox", "stroke", "stroke-width", "stroke-linecap",
                     "stroke-linejoin", "fill"):
            if root.attrib.get(name) != source.attrib.get(name):
                problems.append(f"{label}: {name} is "
                                f"{root.attrib.get(name)!r}")
        if list_fixed_colours(root):
            problems.append(f"{label}: {list_fixed_colours(root)}")
        if "".join(root.itertext()).strip():
            problems.append(f"{label}: carries text")
        if any(strip_namespace(e.tag) in ("title", "desc")
               for e in root.iter()):
            problems.append(f"{label}: carries a title")
    assert not problems, "\n".join(problems)


def test_inline_sets_the_requested_size():
    """Adversarial where: a size argument that is ignored, or applied to the
    width and not the height, leaves every icon at 16; the default must be 16
    and each other size must reach both width and height (rows use 14, 18,
    24 and 32, the sizes the places draw, and 16 as the default)."""
    problems = []
    for label, size, expected in (("default", None, "16"), ("14", 14, "14"),
                                  ("18", 18, "18"), ("24", 24, "24"),
                                  ("32", 32, "32")):
        text = (iconlib.inline("note") if size is None
                else iconlib.inline("note", size=size))
        root = ElementTree.fromstring(text)
        for name in ("width", "height"):
            if root.attrib.get(name) != expected:
                problems.append(f"{label}: {name} is "
                                f"{root.attrib.get(name)!r}")
    assert not problems, "\n".join(problems)


def test_inline_refuses_an_unknown_or_word_only_meaning():
    """Adversarial where: an unknown id answered with an empty or invented
    drawing hides a typo in a page task until a person sees a blank space;
    each row must raise instead of returning markup."""
    rows = {
        "unknown id": "no-such-meaning",
        "empty id": "",
        "symbol id in place of a meaning id": "compass-note",
        "word-only meaning": "confidence-high",
        "path in place of an id": "../note",
    }
    problems = []
    for name, value in rows.items():
        try:
            got = iconlib.inline(value)
        except (LookupError, ValueError):
            continue
        problems.append(f"{name}: returned {got!r}")
    assert not problems, "\n".join(problems)


def test_contrast_ratio_follows_the_wcag_formula():
    """Adversarial where: a luminance computed without the gamma step, or a
    ratio that depends on which colour is given first, mis-prints every
    contrast under the sheet's halves; the known pairs below fix the formula
    (black on white 21, mid grey #767676 on white 4.54, equal colours 1)."""
    problems = []
    rows = (("black on white", "#000000", "#ffffff", 21.0),
            ("white on black", "#ffffff", "#000000", 21.0),
            ("mid grey on white", "#767676", "#ffffff", 4.5422),
            ("edge grey on white", "#959595", "#ffffff", 2.9953),
            ("equal colours", "#336699", "#336699", 1.0))
    for name, first, second, expected in rows:
        got = iconlib.contrast_ratio(first, second)
        if abs(got - expected) > 0.005:
            problems.append(f"{name}: {got}")
    assert not problems, "\n".join(problems)


# -------------------------------------------------------------- the page


def test_page_holds_every_icon_at_each_size_in_both_halves():
    """Adversarial where: a sheet that draws light only, drops one size
    (16 is drawn twice in the places, so a set-based sheet can lose it), adds
    a size no place draws, draws an icon whose symbol the embedded sprite
    lacks, embeds the sprite twice or draws a size other than the one it
    declares; the page must hold the sizes 14, 16, 18, 24 and 32 exactly."""
    page = build_page()
    root = parse_page(page)
    cells = find_cells(root)
    keys = key_cells(cells)
    missing = expect_cells(list_icon_meanings(), sorted(DEFAULT_SIZES), (1,),
                           THEMES) - keys
    assert not missing, sorted(missing)[:10]
    assert {c.attrs["data-size"] for c in cells} == {
        str(s) for s in DEFAULT_SIZES}
    ids = {m["id"] for m in list_icon_meanings()}
    assert {c.attrs["data-icon"] for c in cells} <= ids
    symbols = [n.attrs["id"] for n in list_nodes(root) if n.tag == "symbol"]
    problems = []
    for cell in cells:
        use = [n for n in list_nodes(cell) if n.tag == "use"]
        expected = "#" + iconlib.icon_id(cell.attrs["data-icon"])
        if len(use) != 1 or use[0].attrs.get("href") != expected:
            problems.append(f"{cell.attrs['data-icon']}: use is "
                            f"{[u.attrs for u in use]}")
        elif symbols.count(expected[1:]) != 1:
            problems.append(f"{expected} is in the sprite "
                            f"{symbols.count(expected[1:])} times")
        declared = int(cell.attrs["data-size"]) * int(
            cell.attrs.get("data-scale", "1"))
        for name in ("width", "height"):
            if cell.attrs.get(name) != str(declared):
                problems.append(f"{cell.attrs['data-icon']}: {name} is "
                                f"{cell.attrs.get(name)!r}, not {declared}")
        if cell.attrs.get("aria-hidden") != "true":
            problems.append(f"{cell.attrs['data-icon']}: not aria-hidden")
    assert not problems, "\n".join(problems[:20])
    assert "<img" not in page.lower()


def test_page_puts_each_icon_beside_its_own_word():
    """Adversarial where: an icon drawn without a word, or beside another
    meaning's word, breaks the rule that a word sits beside every icon; the
    element holding each icon must hold that meaning's word (rows are every
    meaning with an icon, at every size)."""
    words = {m["id"]: m["word"] for m in list_icon_meanings()}
    root = parse_page(build_page())
    problems = []
    for cell in find_cells(root):
        text = " ".join(collect_text(cell.parent).lower().split())
        word = words[cell.attrs["data-icon"]].lower()
        if not re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", text):
            problems.append(f"{cell.attrs['data-icon']} "
                            f"{cell.attrs['data-size']}: {text[:60]!r}")
    assert not problems, "\n".join(problems[:20])


def test_sizes_option_replaces_the_sizes_each_at_one_and_two_times():
    """Adversarial where: `--sizes 10,12` that only appends to the default
    sizes, shows 1x without 2x, draws the 2x at the 1x size or loses the
    light or dark half leaves the person reading the wrong sizes; the sizes
    must be exactly 10 and 12 (values no default size equals), each at both
    scales, in both halves, drawn at size times scale."""
    root = parse_page(build_page(sizes=[10, 12]))
    cells = find_cells(root)
    missing = expect_cells(list_icon_meanings(), (10, 12), (1, 2),
                           THEMES) - key_cells(cells)
    assert not missing, sorted(missing)[:10]
    assert {c.attrs["data-size"] for c in cells} == {"10", "12"}
    drawn = {(c.attrs["data-size"], c.attrs["data-scale"], c.attrs["width"])
             for c in cells}
    assert drawn == {("10", "1", "10"), ("10", "2", "20"),
                     ("12", "1", "12"), ("12", "2", "24")}


def test_each_half_prints_its_contrast_and_a_contrast_under_three_is_a_failure():
    """Adversarial where: a threshold of `>` instead of `>=` or a status
    taken from the rounded ratio (2.9953 prints as 3.00 and would pass), a
    failure of one half hidden by the other half passing, a printed ratio
    that is not the one computed from the half's own colours, and a status
    word that disagrees with the status attribute. Rows hold one half at the
    edge either side of 3 to 1 with the other half strong."""
    rows = (
        ("light just above", {"light": LIGHT_PASSING_EDGE,
                              "dark": DARK_STRONG}, "light", "pass"),
        ("light just below, prints 3.00", {"light": LIGHT_FAILING_EDGE,
                                           "dark": DARK_STRONG},
         "light", "fail"),
        ("dark just above", {"light": LIGHT_STRONG,
                             "dark": DARK_PASSING_EDGE}, "dark", "pass"),
        ("dark just below", {"light": LIGHT_STRONG,
                             "dark": DARK_FAILING_EDGE}, "dark", "fail"),
    )
    problems = []
    for name, colours, half_name, status in rows:
        root = parse_page(build_page(colors=colours))
        halves = find_halves(root)
        for theme in THEMES:
            half = halves.get(theme)
            if half is None:
                problems.append(f"{name}: no {theme} half")
                continue
            contrast = [n for n in list_nodes(half)
                        if "data-contrast" in n.attrs]
            if len(contrast) != 1:
                problems.append(f"{name}: {theme} has {len(contrast)} "
                                "contrast lines")
                continue
            line = contrast[0]
            wanted = (status if theme == half_name else "pass")
            colour = colours[theme]
            true_ratio = compute_contrast(colour["foreground"],
                                          colour["background"])
            text = collect_text(line).lower()
            numbers = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)]
            if not any(abs(n - true_ratio) < 0.006 for n in numbers):
                problems.append(f"{name}: {theme} prints {text!r}, "
                                f"ratio is {true_ratio:.4f}")
            if line.attrs.get("data-contrast-status") != wanted:
                problems.append(f"{name}: {theme} status "
                                f"{line.attrs.get('data-contrast-status')!r}"
                                f", wanted {wanted}")
            other = "fail" if wanted == "pass" else "pass"
            if wanted not in text or other in text:
                problems.append(f"{name}: {theme} text {text!r} lacks "
                                f"the word {wanted} alone")
            last_cell = max(c.sequence for c in find_cells(half))
            if line.sequence < last_cell:
                problems.append(f"{name}: {theme} contrast is above "
                                "its icons")
    assert not problems, "\n".join(problems)


def test_the_dark_half_is_dark_and_the_default_colours_pass_three_to_one():
    """Adversarial where: a half named dark whose background is light, a dark
    half whose icons are darker than its background, or default colours that
    fail the 3 to 1 rule the sheet itself prints; the declared colours must
    be dark (luminance under 0.1) and light (over 0.5), the icons lighter
    than the dark background, both pairs at or above 3 to 1, and each
    declared background must appear in the page's own styling."""
    page = build_page()
    halves = find_halves(parse_page(page))
    assert set(halves) == set(THEMES)
    declared = {}
    for theme, half in halves.items():
        line = [n for n in list_nodes(half) if "data-contrast" in n.attrs][0]
        declared[theme] = (line.attrs["data-foreground"],
                           line.attrs["data-background"])
    light_fg, light_bg = declared["light"]
    dark_fg, dark_bg = declared["dark"]
    assert measure_luminance(dark_bg) < 0.1
    assert measure_luminance(light_bg) > 0.5
    assert measure_luminance(dark_fg) > measure_luminance(dark_bg)
    assert measure_luminance(light_fg) < measure_luminance(light_bg)
    assert compute_contrast(light_fg, light_bg) >= 3
    assert compute_contrast(dark_fg, dark_bg) >= 3
    lowered = page.lower()
    for colour in (light_bg, dark_bg):
        assert colour.lower() in lowered, colour


def test_guess_page_hides_every_word_shuffles_and_offers_an_input_per_icon():
    """Adversarial where: a guess page that keeps one word (in text, a title
    or a label), keeps the meaning-list order, drops a size or leaves an icon
    without a place to type; `--sizes 10,12` rows (10 and 12 are in no
    default) must appear at both scales."""
    page = build_page(guess=True, sizes=[10, 12])
    root = parse_page(page)
    cells = find_cells(root)
    needed = {(m["id"], str(size), str(scale))
              for m in list_icon_meanings() for size in (10, 12)
              for scale in (1, 2)}
    assert needed <= {(c.attrs["data-icon"], c.attrs["data-size"],
                       c.attrs["data-scale"]) for c in cells}
    shown = [collect_text(root)]
    for node in list_nodes(root):
        for name in ("title", "aria-label", "alt", "placeholder", "value"):
            if name in node.attrs:
                shown.append(node.attrs[name])
    visible = " ".join(" ".join(shown).lower().split())
    leaked = [m["word"] for m in list_icon_meanings()
              if re.search(rf"(?<![a-z]){re.escape(m['word'].lower())}"
                           r"(?![a-z])", visible)]
    assert not leaked, leaked
    order = []
    for cell in cells:
        if cell.attrs["data-icon"] not in order:
            order.append(cell.attrs["data-icon"])
    assert order != [m["id"] for m in list_icon_meanings()]
    inputs = [n for n in list_nodes(root) if n.tag in ("input", "textarea")]
    assert len(inputs) >= len(needed)


# ---------------------------------------- one file that reads on its own


@pytest.mark.parametrize("options", [
    {}, {"guess": True}, {"sizes": [10, 12]}], ids=["sheet", "guess", "sizes"])
def test_page_is_one_self_contained_file_without_a_table(options):
    """Adversarial where: a page that loads a style sheet, script, font or
    image by address or from a sibling file, draws an icon as an image file,
    or lays its icons out as a plain `<table>` of rows would not open on its
    own or breaks the rule against plain tables; the whole page text is
    scanned in the sheet, guess and `--sizes` modes."""
    page = build_page(**options)
    root = parse_page(page)
    stripped = page.replace(f'xmlns="{NAMESPACE}"', "")
    problems = []
    if re.search(r"https?://|ftp://|wss?://|(?<![\w:])//[\w.-]+\.", stripped):
        problems.append("a network address is in the page")
    if re.search(r"@import|fetch\(|XMLHttpRequest|WebSocket|sendBeacon",
                 stripped):
        problems.append("the page reaches out in its styling or script")
    for match in re.finditer(r"url\(\s*['\"]?([^'\")\s]*)", stripped):
        if not match.group(1).startswith("#"):
            problems.append(f"url({match.group(1)})")
    for node in list_nodes(root):
        if node.tag in ("link", "img", "iframe", "object", "embed", "video",
                        "audio", "source", "base", "table", "tr", "td", "th"):
            problems.append(f"<{node.tag}> element")
        if node.tag == "script" and "src" in node.attrs:
            problems.append("script with src")
        for name in ("href", "src", "xlink:href", "srcset", "action"):
            if name in node.attrs and not node.attrs[name].startswith("#"):
                problems.append(f"{node.tag} {name}={node.attrs[name]!r}")
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("options", [
    {}, {"guess": True}, {"sizes": [10, 12]}], ids=["sheet", "guess", "sizes"])
def test_page_leaks_no_path_dash_or_encoding_trap(options):
    """Adversarial where: a page that bakes in the path of the machine that
    wrote it (the repository, the home folder or any drive path), carries an
    em or en dash as a character or an entity, has no charset line so that a
    browser reading the saved file may misread its text, or leaves a fixed
    stroke or fill colour on an icon, would fail the rules every page shown
    to a person must meet."""
    page = build_page(**options)
    problems = []
    leaks = [str(REPO_ROOT), str(CLI_DIR), str(Path.home()),
             str(REPO_ROOT).replace("\\", "/"), str(CLI_DIR).replace("\\", "/"),
             str(Path.home()).replace("\\", "/")]
    for leak in leaks:
        if leak and leak in page:
            problems.append(f"path {leak}")
    for pattern in (r"(?<![A-Za-z])[A-Za-z]:[\\/]", r"file:", r"/Users/",
                    r"/home/", r"\\Users\\"):
        if re.search(pattern, page):
            problems.append(f"path pattern {pattern}")
    for dash in ("\u2014", "\u2013", "&mdash;", "&ndash;", "&#8212;",
                 "&#8211;", "&#x2014;", "&#x2013;"):
        if dash.lower() in page.lower():
            problems.append(f"dash {dash!r}")
    if not re.search(r"<meta[^>]+charset=[\"']?utf-8", page, re.I):
        problems.append("no utf-8 charset line")
    if not re.search(r"<!doctype html", page, re.I):
        problems.append("no doctype")
    if re.search(r"(stroke|fill)\s*[:=]\s*[\"']?\s*(#|rgb|hsl)", page, re.I):
        problems.append("a fixed stroke or fill colour")
    assert not problems, "\n".join(problems)


def test_page_carries_the_licence_notice_of_the_drawings_it_embeds():
    """Adversarial where: a page that embeds Lucide-derived drawings and
    drops the licence notice that must ship word for word with every output
    holding them."""
    assert "ISC License" in build_page()


# ------------------------------------------------------- the command


def test_sheet_writes_one_page_and_nothing_else(tmp_path, guard_browser):
    """Adversarial where: a command that writes a sibling file (an icon
    folder, a script, a style sheet) or leaves the page unwritten while
    exiting 0 breaks the one-file rule; the folder must hold exactly the
    named page afterwards, the page must hold the default sizes, and nothing
    may open."""
    code, text, out, err, folder = run_sheet(tmp_path)
    assert code == 0, out + err
    assert [p.name for p in folder.iterdir()] == ["sheet.html"]
    assert text is not None and "data-icon" in text
    assert guard_browser == []
    cells = find_cells(parse_page(text))
    assert {c.attrs["data-size"] for c in cells} == {
        str(s) for s in DEFAULT_SIZES}


@pytest.mark.parametrize("flags, expect_words, expect_sizes", [
    ((), True, {14, 16, 18, 24, 32}),
    (("--sizes", "10,12"), True, {10, 12}),
    (("--guess",), False, {14, 16, 18, 24, 32}),
    (("--guess", "--sizes", "10,12"), False, {10, 12}),
], ids=["sheet", "sizes", "guess", "guess-sizes"])
def test_sheet_flags_reach_the_page(tmp_path, guard_browser, flags,
                                    expect_words, expect_sizes):
    """Adversarial where: a flag parsed and then dropped on the way to the
    page (`--guess` that still shows words, `--sizes` that falls back to the
    default sizes, `--guess` that discards `--sizes`); each row checks the
    sizes and the presence of the word of every icon on the written page."""
    code, text, out, err, _ = run_sheet(tmp_path, *flags)
    assert code == 0, out + err
    root = parse_page(text)
    cells = find_cells(root)
    assert {int(c.attrs["data-size"]) for c in cells} == expect_sizes
    visible = " ".join(collect_text(root).lower().split())
    present = [m["word"] for m in list_icon_meanings()
               if re.search(rf"(?<![a-z]){re.escape(m['word'].lower())}"
                            r"(?![a-z])", visible)]
    if expect_words:
        assert len(present) == len(list_icon_meanings()), present
    else:
        assert present == []


def test_sheet_opens_the_page_unless_no_open_is_given(tmp_path, guard_browser):
    """Adversarial where: a command that never opens the page, opens it twice
    or opens it even with `--no-open` (which would launch a browser in every
    test run); without the flag exactly one open names the page file, with
    the flag none happens."""
    code, _, out, err, folder = run_sheet(tmp_path, open_page=True)
    assert code == 0, out + err
    assert len(guard_browser) == 1, guard_browser
    assert "sheet.html" in repr(guard_browser[0])
    guard_browser.clear()
    quiet = tmp_path / "quiet"
    quiet.mkdir()
    code, out, err = run_icons(
        ["sheet", "--out", str(quiet / "sheet.html"), "--no-open"])
    assert code == 0, out + err
    assert guard_browser == []


@pytest.mark.parametrize("sizes", ["abc", "10,x", "0", "-4", ""],
                         ids=["word", "one bad of two", "zero", "negative",
                              "empty"])
def test_sheet_refuses_a_bad_sizes_value_and_writes_nothing(
        tmp_path, guard_browser, sizes):
    """Adversarial where: a sizes value that is not a list of positive whole
    numbers (a word, one bad member beside a good one, zero, a negative, an
    empty string) that is accepted writes a page with no icon or a broken
    size; each row must exit 1, say why on stderr, write no page and open
    nothing; the message names the sizes."""
    code, text, out, err, folder = run_sheet(
        tmp_path, "--sizes", sizes, open_page=True)
    assert code == 1, out + err
    assert "size" in err.lower(), err
    assert "unknown subcommand" not in err
    assert text is None
    assert guard_browser == []


def test_sheet_accepts_the_smallest_whole_size(tmp_path, guard_browser):
    """Adversarial where: a check written `size > 1` refuses the smallest
    legal size; the boundary value 1 must write a page whose only size is
    1."""
    code, text, out, err, _ = run_sheet(tmp_path, "--sizes", "1")
    assert code == 0, out + err
    cells = find_cells(parse_page(text))
    assert {c.attrs["data-size"] for c in cells} == {"1"}


def test_usage_names_the_sheet_subcommand_and_its_flags():
    """Adversarial where: a subcommand that works but is missing from the
    usage text, so nobody finds `--guess`, `--sizes` or `--no-open`."""
    code, out, err = run_icons(["--help"])
    assert code == 0
    for word in ("sheet", "--guess", "--sizes", "--no-open", "--out"):
        assert word in out, word


# ----------------------------------------------------- saved answers


def test_save_guesses_writes_each_answer_with_its_size(tmp_path):
    """Adversarial where: an answers file that drops the size or the scale
    (so a 12 px answer cannot be told from a 24 px one), changes text on the
    way to disk (the guess holds non-ASCII letters) or loses a row; the
    file written into the folder must give back every answer with meaning,
    size, scale and text."""
    answers = [
        {"meaning": "note", "size": 12, "scale": 2, "guess": "speech bubble"},
        {"meaning": "done", "size": 10, "scale": 1,
         "guess": "caf\u00e9 \u6ce8\u610f"},
        {"meaning": "waiting-on-another-task", "size": 12, "scale": 1, "guess": ""},
    ]
    folder = tmp_path / "answers"
    folder.mkdir()
    path = Path(iconlib.save_guesses(folder, answers))
    assert path.parent == folder
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data if isinstance(data, list) else data["answers"]
    kept = [{k: row[k] for k in ("meaning", "size", "scale", "guess")}
            for row in rows]
    assert kept == answers


def test_save_guesses_keeps_every_sitting_in_its_own_file(tmp_path):
    """Adversarial where: a second sitting saved at once (inside the same
    clock second) that overwrites the first, which would destroy a person's
    answers; two saves must give two different files and leave the first
    file's bytes unchanged."""
    folder = tmp_path / "answers"
    folder.mkdir()
    first = Path(iconlib.save_guesses(folder, [
        {"meaning": "note", "size": 14, "scale": 1, "guess": "first"}]))
    before = first.read_bytes()
    second = Path(iconlib.save_guesses(folder, [
        {"meaning": "note", "size": 14, "scale": 1, "guess": "second"}]))
    assert second != first
    assert first.read_bytes() == before
    assert sorted(p.name for p in folder.iterdir()) == sorted(
        [first.name, second.name])


def test_save_guesses_refuses_one_answer_without_a_size_and_writes_nothing(
        tmp_path):
    """Adversarial where: nine good answers and one with no size, saved as
    they are, give a file whose rows cannot all be placed on a size; the
    save must raise and leave no partial file in the folder."""
    answers = [{"meaning": "note", "size": 12, "scale": 1, "guess": f"g{i}"}
               for i in range(9)]
    answers.append({"meaning": "done", "scale": 1, "guess": "no size"})
    folder = tmp_path / "answers"
    folder.mkdir()
    with pytest.raises((ValueError, KeyError, TypeError)):
        iconlib.save_guesses(folder, answers)
    assert list(folder.iterdir()) == []
