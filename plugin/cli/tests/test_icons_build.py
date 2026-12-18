"""Tests for `compass icons build` and `compass icons build --check`.

Contract pinned here: `build` turns the icon folder (`icons/svg` plus
`icons/meanings.yaml`) into each place's format and writes it relative to the
CLI folder's own location:

- Obsidian: each shape scaled by 100/24 into the 100 by 100 box with the line
  set to `var(--icon-stroke)`, written between two markers in
  `plugin/obsidian/compass-review/main.js`, the licence notice above it.
- VS Code: `plugin/vscode/compass-review/media/icon.svg` is the review
  meaning's file as it is; the card icons go to `media/icons.js` with the
  notice.
- Web: `icons/build/sprite.svg` (one `<symbol>` per icon, line attributes
  restated on each) and `icons/build/icons.json`, both with the notice.
- Terminal: nothing is built.

`build` runs the file check first and writes nothing when a file fails, a
second run changes no byte, and `build --check` exits 1 when a built output
no longer matches the folder and 0 when it does.

Every build runs in a copy of the CLI folder, the add-on's `main.js` and the
VS Code `media` folder under `tmp_path`, so no shipped file is written. The
copy keeps the repository's relative layout, which is how the command finds
its outputs.

Adversarial themes: a scaler that touches arc flags or skips a shape kind, an
Obsidian block that keeps an unscaled 2 as its line, a sprite that loses the
line attributes or overwrites a dot's own fill, a notice cut to its first
line, a rebuild that appends a second region instead of replacing the first,
an icon removed from the folder that survives in an output, a `--check` that
looks at one output only or writes while checking, a failing file that stops
the build after some outputs were written, source line endings or the
checkout path leaking into the outputs, and a region that is not valid
JavaScript.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

CLI_DIR = Path(__file__).resolve().parent.parent
PLUGIN_DIR = CLI_DIR.parent

CLI_REL = Path("plugin/cli")
MAIN_JS_REL = Path("plugin/obsidian/compass-review/main.js")
MEDIA_REL = Path("plugin/vscode/compass-review/media")
SVG_REL = CLI_REL / "icons" / "svg"
LIST_REL = CLI_REL / "icons" / "meanings.yaml"
LICENCE_REL = CLI_REL / "icons" / "LICENSE-lucide.txt"
SPRITE_REL = CLI_REL / "icons" / "build" / "sprite.svg"
JSON_REL = CLI_REL / "icons" / "build" / "icons.json"
ICONS_JS_REL = MEDIA_REL / "icons.js"
ICON_SVG_REL = MEDIA_REL / "icon.svg"

NOTICED_OUTPUTS = {
    "sprite.svg": SPRITE_REL,
    "icons.json": JSON_REL,
    "icons.js": ICONS_JS_REL,
    "main.js": MAIN_JS_REL,
}
ALL_OUTPUTS = dict(NOTICED_OUTPUTS, **{"icon.svg": ICON_SVG_REL})
ALLOWED_PAINT = {"none", "currentcolor", "var(--icon-stroke)"}
OBSIDIAN_SCALE = 100 / 24
NUMBER_TOLERANCE = 0.06

ROOT_OPEN = (
    '<svg\n  xmlns="http://www.w3.org/2000/svg"\n  width="24"\n'
    '  height="24"\n  viewBox="0 0 24 24"\n  fill="none"\n'
    '  stroke="currentColor"\n  stroke-width="2"\n'
    '  stroke-linecap="round"\n  stroke-linejoin="round"\n>\n'
)

# Four synthetic icons, one per shape family, each with a drawing no other
# file in the repository repeats. Each spec is a list of (tag, attributes);
# a number list is compared numerically, a string is compared as written.
SYNTHETIC_ICONS = {
    "zz-ring": (
        '  <circle cx="12" cy="12" r="7" />\n'
        '  <path d="M5 12L19 12" />\n'),
    "zz-arc": (
        '  <path d="M2 2a3 3 0 0 1 6 6" />\n'
        '  <rect x="3" y="6" width="12" height="6" rx="3" />\n'
        '  <line x1="0" y1="0" x2="24" y2="12" />\n'),
    "zz-poly": (
        '  <polyline points="3 3 12 12 21 3" />\n'
        '  <polygon points="12 2 22 22 2 22" />\n'
        '  <ellipse cx="12" cy="12" rx="7" ry="3" />\n'),
    "zz-dot": (
        '  <circle cx="12" cy="12" r="1" fill="currentColor" />\n'),
}
SYNTHETIC_MEANINGS = [
    ("review", "review", "zz-ring"),
    ("view", "view", "zz-arc"),
    ("note", "note", "zz-poly"),
    ("dot", "dot", "zz-dot"),
    ("read", "read", None),
]
UNSCALED_SPECS = {
    "zz-ring": [
        ("circle", {"cx": [12], "cy": [12], "r": [7]}),
        ("path", {"d": "M5 12L19 12"})],
    "zz-arc": [
        ("path", {"d": "M2 2a3 3 0 0 1 6 6"}),
        ("rect", {"x": [3], "y": [6], "width": [12], "height": [6],
                  "rx": [3]}),
        ("line", {"x1": [0], "y1": [0], "x2": [24], "y2": [12]})],
    "zz-poly": [
        ("polyline", {"points": [3, 3, 12, 12, 21, 3]}),
        ("polygon", {"points": [12, 2, 22, 22, 2, 22]}),
        ("ellipse", {"cx": [12], "cy": [12], "rx": [7], "ry": [3]})],
    "zz-dot": [
        ("circle", {"cx": [12], "cy": [12], "r": [1],
                    "fill": "currentColor"})],
}
# 100 by 100 box: every length scaled by 100/24; an arc's flags and rotation
# are not lengths and stay as they are.
SCALED_SPECS = {
    "zz-ring": [
        ("circle", {"cx": [50], "cy": [50], "r": [175 / 6]}),
        ("path", {"d": "M125/6 50 L475/6 50"})],
    "zz-arc": [
        ("path", {"d": "M25/3 25/3 a12.5 12.5 0 0 1 25 25"}),
        ("rect", {"x": [12.5], "y": [25], "width": [50], "height": [25],
                  "rx": [12.5]}),
        ("line", {"x1": [0], "y1": [0], "x2": [100], "y2": [50]})],
    "zz-poly": [
        ("polyline", {"points": [12.5, 12.5, 50, 50, 87.5, 12.5]}),
        ("polygon", {"points": [50, 25 / 3, 275 / 3, 275 / 3,
                                25 / 3, 275 / 3]}),
        ("ellipse", {"cx": [50], "cy": [50], "rx": [175 / 6],
                     "ry": [12.5]})],
    "zz-dot": [
        ("circle", {"cx": [50], "cy": [50], "r": [25 / 6],
                    "fill": "currentColor"})],
}

SHAPE_PATTERN = re.compile(
    r"<(circle|ellipse|line|path|polyline|polygon|rect)\b([^<>]*?)/?>")
ATTRIBUTE_PATTERN = re.compile(
    r"([\w:-]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')")
TAG_PATTERN = re.compile(
    r"<(?:svg|symbol|g|circle|ellipse|line|path|polyline|polygon|rect)\b"
    r"[^<>]*>")
PATH_TOKEN = re.compile(r"[A-Za-z]|-?\d*\.?\d+")
NUMBER_TOKEN = re.compile(r"-?\d*\.?\d+")


# ---------------------------------------------------------------- helpers

def copy_cli_tree(tmp_path, name="tree"):
    """A copy of the CLI folder, `main.js` and the VS Code `media` folder at
    their repository-relative places."""
    root = tmp_path / name
    shutil.copytree(
        CLI_DIR, root / CLI_REL,
        ignore=shutil.ignore_patterns("tests", "__pycache__"))
    (root / MAIN_JS_REL).parent.mkdir(parents=True)
    shutil.copy2(PLUGIN_DIR / "obsidian" / "compass-review" / "main.js",
                 root / MAIN_JS_REL)
    shutil.copytree(
        PLUGIN_DIR / "vscode" / "compass-review" / "media", root / MEDIA_REL)
    return root


def run_icons(root, *args):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run(
        [sys.executable, str(root / CLI_REL / "compass"), "icons", *args],
        capture_output=True, text=True, encoding="utf-8", cwd=root,
        env=env, timeout=120)


def run_build(root, *flags):
    return run_icons(root, "build", *flags)


def expect_build_succeeds(root, *flags):
    result = run_build(root, *flags)
    assert result.returncode == 0, result.stdout + result.stderr


def expect_check_names(root, output_name, state):
    result = run_build(root, "--check")
    report = result.stdout + result.stderr
    assert result.returncode == 1, f"{state}: {report}"
    assert output_name in report, f"{state}: {report}"


def build_svg(shapes):
    return ROOT_OPEN + shapes + "</svg>\n"


def write_icon_set(root, icons=None, meanings=None):
    """Replace the icon folder and meaning list of the copy with a small set."""
    icons = SYNTHETIC_ICONS if icons is None else icons
    meanings = SYNTHETIC_MEANINGS if meanings is None else meanings
    svg_dir = root / SVG_REL
    shutil.rmtree(svg_dir)
    svg_dir.mkdir()
    for stem, shapes in icons.items():
        (svg_dir / f"{stem}.svg").write_bytes(build_svg(shapes).encode())
        (svg_dir / f"{stem}.json").write_text(
            '{"tags":[],"aliases":[],"changes":[],"source":"new"}\n',
            encoding="utf-8", newline="\n")
    lines = ["meanings:"]
    for meaning_id, word, stem in meanings:
        icon = "null" if stem is None else f'"{stem}.svg"'
        lines += [f'  - id: "{meaning_id}"', f'    word: "{word}"',
                  f"    icon: {icon}", "    shows: []",
                  "    terminal: null"]
    (root / LIST_REL).write_bytes(("\n".join(lines) + "\n").encode())


def read_bytes(root, relative):
    return (root / relative).read_bytes()


def read_text(root, relative):
    return unescape((root / relative).read_bytes().decode("utf-8"))


def unescape(text):
    return text.replace('\\"', '"').replace("\\'", "'")


def snapshot_tree(root):
    """Relative path -> sha256 of every file under the copy."""
    found = {}
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for file_name in files:
            path = Path(folder) / file_name
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            found[path.relative_to(root).as_posix()] = digest
    return found


def stale_built_copy(root):
    """Make the copy look unbuilt: the copied `main.js` loses its generated
    icon region and the copied side bar icon holds other bytes, so a build has
    those two files to change."""
    main = root / MAIN_JS_REL
    text = main.read_bytes().decode("utf-8")
    begin = text.find("// BEGIN COMPASS ICONS")
    end_marker = "// END COMPASS ICONS"
    end = text.find(end_marker)
    if begin != -1 and end != -1:
        text = text[:begin] + text[end + len(end_marker):]
        main.write_bytes(text.encode("utf-8"))
    (root / ICON_SVG_REL).write_bytes(b"<svg></svg>\n")


def snapshot_outputs(root):
    return {
        name: (hashlib.sha256((root / rel).read_bytes()).hexdigest()
               if (root / rel).exists() else None)
        for name, rel in ALL_OUTPUTS.items()}


def tokenise_path(value):
    return PATH_TOKEN.findall(value)


def tokenise_numbers(value):
    return [float(token) for token in NUMBER_TOKEN.findall(value)]


def parse_path_expectation(value):
    """A path written with fractions such as `25/3` becomes tokens."""
    tokens = re.findall(r"[A-Za-z]|/|-?\d*\.?\d+", value)
    folded = []
    index = 0
    while index < len(tokens):
        if index + 2 < len(tokens) and tokens[index + 1] == "/":
            folded.append(float(tokens[index]) / float(tokens[index + 2]))
            index += 3
        else:
            token = tokens[index]
            folded.append(token if token.isalpha() else float(token))
            index += 1
    return folded


def match_path(actual, expected):
    actual_tokens = tokenise_path(actual)
    expected_tokens = parse_path_expectation(expected)
    if len(actual_tokens) != len(expected_tokens):
        return False
    for got, want in zip(actual_tokens, expected_tokens):
        if isinstance(want, str):
            if got != want:
                return False
        elif got.isalpha() or abs(float(got) - want) > NUMBER_TOLERANCE:
            return False
    return True


def match_attribute(name, actual, expected):
    if name == "d":
        return match_path(actual, expected)
    if isinstance(expected, str):
        return actual == expected
    numbers = tokenise_numbers(actual)
    return (len(numbers) == len(expected) and all(
        abs(got - want) <= NUMBER_TOLERANCE
        for got, want in zip(numbers, expected)))


def count_elements(text, tag, expected):
    """How many `tag` elements in `text` carry every expected attribute."""
    total = 0
    for match in SHAPE_PATTERN.finditer(unescape(text)):
        if match.group(1) != tag:
            continue
        attributes = {
            found[0]: found[1] or found[2]
            for found in ATTRIBUTE_PATTERN.findall(match.group(2))}
        if all(name in attributes and match_attribute(
                name, attributes[name], want)
                for name, want in expected.items()):
            total += 1
    return total


def count_icon_signature(text, spec):
    """How many times the icon's first shape occurs in `text`."""
    tag, expected = spec[0]
    return count_elements(text, tag, expected)


def count_id(text, icon_id):
    return len(re.findall(
        rf"(?<![\w-]){re.escape(icon_id)}(?![\w-])", text))


def window_after_ids(text, stems, size=2500):
    windows = []
    for stem in stems:
        for match in re.finditer(
                rf"(?<![\w-])compass-{re.escape(stem)}(?![\w-])", text):
            window = text[match.start():match.start() + size]
            if len(window) == size and "\n" in window:
                window = window[:window.rindex("\n") + 1]
            windows.append(window)
    return windows


def list_shipped_stems():
    text = (CLI_DIR / "icons" / "meanings.yaml").read_text(encoding="utf-8")
    stems = []
    for match in re.finditer(r'icon:\s*"([^"]+)\.svg"', text):
        if match.group(1) not in stems:
            stems.append(match.group(1))
    return stems


def split_words(text):
    return re.findall(r"[A-Za-z]+", text)


def collect_strings(value):
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        found = []
        for key, item in value.items():
            found.append(str(key))
            found += collect_strings(item)
        return found
    if isinstance(value, list):
        found = []
        for item in value:
            found += collect_strings(item)
        return found
    return []


def contains_sequence(words, wanted):
    size = len(wanted)
    return any(words[i:i + size] == wanted
               for i in range(len(words) - size + 1))


def convert_line_endings(folder, suffixes, style):
    for path in Path(folder).rglob("*"):
        if path.is_file() and path.suffix in suffixes:
            data = path.read_bytes().replace(b"\r\n", b"\n")
            if style == "crlf":
                data = data.replace(b"\n", b"\r\n")
            path.write_bytes(data)


def local_name(tag):
    return tag.rsplit("}", 1)[-1]


def read_effective_shapes(symbol):
    """(tag, effective attributes) of each shape below a symbol; the nearest
    ancestor wins, and the symbol's own attributes count."""
    shapes = []

    def walk(element, inherited):
        merged = dict(inherited, **element.attrib)
        if local_name(element.tag) in (
                "circle", "ellipse", "line", "path", "polyline", "polygon",
                "rect"):
            shapes.append((local_name(element.tag), merged))
        for child in element:
            walk(child, merged)

    walk(symbol, {})
    return shapes


# ------------------------------------------------------------------ tests

def test_build_writes_every_format_and_only_those(tmp_path):
    """Adversarial where: a build that skips one place (no `icons.js`, no
    `icon.svg` refresh) or writes a terminal file or a stray extra file; the
    new files are exactly the sprite, the json and `icons.js`, the build
    folder holds only the sprite and the json, and the VS Code `icon.svg` and
    `main.js` change."""
    root = copy_cli_tree(tmp_path)
    shutil.rmtree(root / CLI_REL / "icons" / "build", ignore_errors=True)
    (root / ICONS_JS_REL).unlink(missing_ok=True)
    stale_built_copy(root)
    before = snapshot_tree(root)
    result = run_build(root)
    assert result.returncode == 0, result.stdout + result.stderr
    after = snapshot_tree(root)
    created = sorted(set(after) - set(before))
    assert created == sorted([
        SPRITE_REL.as_posix(), JSON_REL.as_posix(),
        ICONS_JS_REL.as_posix()]), created
    assert sorted(p.name for p in (root / SPRITE_REL).parent.iterdir()) == [
        "icons.json", "sprite.svg"]
    changed = sorted(k for k in before if before[k] != after.get(k))
    assert changed == sorted([ICON_SVG_REL.as_posix(),
                              MAIN_JS_REL.as_posix()]), changed


def test_review_icon_is_the_review_meaning_file_byte_for_byte(tmp_path):
    """Adversarial where: a build that re-serialises the review icon (new
    attribute order, trimmed whitespace, a 1.6 line weight kept from the old
    file) instead of copying the meaning's own SVG as it is; the side bar
    icon must equal the file named by the `review` meaning byte for byte."""
    root = copy_cli_tree(tmp_path)
    assert run_build(root).returncode == 0
    listing = read_bytes(root, LIST_REL).decode("utf-8")
    review = re.search(
        r'id:\s*"review"\s*\r?\n\s*word:[^\r\n]*\r?\n\s*icon:\s*"([^"]+)"',
        listing)
    assert review, "the review meaning must name an icon file"
    assert read_bytes(root, ICON_SVG_REL) == read_bytes(
        root, SVG_REL / review.group(1))


def test_sprite_holds_one_symbol_for_each_shipped_icon(tmp_path):
    """Adversarial where: a sprite that drops an icon, holds one twice, or
    holds a symbol for a word-only meaning; the symbol ids are exactly
    `compass-<picture>` for the distinct icon files of the meaning list and
    each symbol has the 24 box."""
    root = copy_cli_tree(tmp_path)
    assert run_build(root).returncode == 0
    sprite = ET.fromstring(read_bytes(root, SPRITE_REL))
    symbols = [e for e in sprite.iter() if local_name(e.tag) == "symbol"]
    ids = [symbol.get("id") for symbol in symbols]
    assert sorted(ids) == sorted(
        f"compass-{stem}" for stem in list_shipped_stems())
    assert all(symbol.get("viewBox") == "0 0 24 24" for symbol in symbols)


def test_sprite_restates_the_line_attributes_and_keeps_a_dot_fill(tmp_path):
    """Adversarial where: a sprite built from the inside of each file loses
    the root attributes (a symbol has no root to inherit them from), so a
    shape without fill, stroke, width, cap and join draws filled black; and
    a restatement that overwrites a shape's own `fill=\"currentColor\"` with
    `none` turns a dot into an empty ring; every shape's effective line
    attributes are the template's, and the dot keeps its own fill."""
    root = copy_cli_tree(tmp_path)
    write_icon_set(root)
    assert run_build(root).returncode == 0
    sprite = ET.fromstring(read_bytes(root, SPRITE_REL))
    problems = []
    seen = 0
    for symbol in (e for e in sprite.iter() if local_name(e.tag) == "symbol"):
        for tag, attributes in read_effective_shapes(symbol):
            seen += 1
            wanted = {"stroke": "currentColor", "stroke-width": "2",
                      "stroke-linecap": "round", "stroke-linejoin": "round",
                      "fill": "none"}
            if symbol.get("id") == "compass-zz-dot":
                wanted["fill"] = "currentColor"
            for name, value in wanted.items():
                if attributes.get(name) != value:
                    problems.append(
                        f"{symbol.get('id')} {tag}: {name}="
                        f"{attributes.get(name)!r}, expected {value!r}")
    assert seen == 9, f"expected nine shapes in the sprite, found {seen}"
    assert not problems, "\n".join(problems)


def test_icons_json_names_each_icon_once_and_skips_word_only_meanings(
        tmp_path):
    """Adversarial where: a json file that repeats an icon under two keys,
    leaves out an icon, or lists the word-only meaning `read`; it must parse,
    hold each `compass-<picture>` id exactly once and no id for a meaning
    without an icon."""
    root = copy_cli_tree(tmp_path)
    write_icon_set(root)
    assert run_build(root).returncode == 0
    strings = collect_strings(json.loads(read_bytes(root, JSON_REL)))
    for stem in SYNTHETIC_ICONS:
        assert strings.count(f"compass-{stem}") == 1, stem
    assert not [s for s in strings if s in ("compass-read", "read")]


def test_every_output_draws_each_icon_once(tmp_path):
    """Adversarial where: an output that draws an icon twice (a region
    appended on top of the old one, a sprite entry per meaning and per
    picture) or not at all; with four icons of distinct drawings, each
    icon's first shape occurs exactly once in the sprite, the json, `icons.js`
    (in the 24 box) and `main.js` (in the 100 box), and Obsidian's id for it
    occurs exactly once."""
    root = copy_cli_tree(tmp_path)
    write_icon_set(root)
    assert run_build(root).returncode == 0
    problems = []
    for stem in SYNTHETIC_ICONS:
        for name in ("sprite.svg", "icons.json", "icons.js"):
            text = read_text(root, ALL_OUTPUTS[name])
            found = count_icon_signature(text, UNSCALED_SPECS[stem])
            if found != 1:
                problems.append(f"{name}: {stem} drawn {found} times")
        main_text = read_text(root, MAIN_JS_REL)
        found = count_icon_signature(main_text, SCALED_SPECS[stem])
        if found != 1:
            problems.append(f"main.js: {stem} drawn {found} times")
        found = count_id(main_text, f"compass-{stem}")
        if found != 1:
            problems.append(f"main.js: id compass-{stem} found {found} times")
    assert not problems, "\n".join(problems)


def test_obsidian_block_scales_every_shape_and_uses_the_icon_stroke(
        tmp_path):
    """Adversarial where: a scaler that skips a shape kind (line, polyline,
    polygon, ellipse, rect), scales an arc's flags or rotation along with its
    lengths, mis-scales a relative command, drops a dot's own fill, or keeps
    `stroke-width=\"2\"` in a 100 box where it is a hairline; every shape of
    every synthetic icon must appear scaled by 100/24 near its id, and the
    block must name `var(--icon-stroke)` and no fixed width of 2."""
    root = copy_cli_tree(tmp_path)
    write_icon_set(root)
    assert run_build(root).returncode == 0
    text = read_text(root, MAIN_JS_REL)
    problems = []
    for stem, spec in SCALED_SPECS.items():
        ids = window_after_ids(text, [stem])
        if len(ids) != 1:
            problems.append(f"{stem}: id found {len(ids)} times")
            continue
        window = ids[0]
        for tag, expected in spec:
            if count_elements(window, tag, expected) < 1:
                problems.append(f"{stem}: no scaled {tag} {expected}")
        if "var(--icon-stroke)" not in window:
            problems.append(f"{stem}: no var(--icon-stroke) in the block")
        if re.search(r"stroke-width\s*=\s*[\"']2[\"']", window):
            problems.append(f"{stem}: keeps stroke-width 2")
    assert not problems, "\n".join(problems)


def test_no_output_holds_a_colour_besides_current_color(tmp_path):
    """Adversarial where: an output that bakes in a colour (a hex value, a
    named colour on `fill` or `stroke`, `rgb(...)`) from a default or a
    debugging aid; every `fill` and `stroke` value in the sprite, the json,
    `icons.js` and the Obsidian blocks is `none`, `currentColor` or
    `var(--icon-stroke)`, and no hex or `rgb`/`hsl` colour occurs outside
    `main.js`."""
    root = copy_cli_tree(tmp_path)
    assert run_build(root).returncode == 0
    problems = []
    texts = {name: read_text(root, ALL_OUTPUTS[name])
             for name in ("sprite.svg", "icons.json", "icons.js")}
    main_text = read_text(root, MAIN_JS_REL)
    texts["main.js blocks"] = "\n".join(
        window_after_ids(main_text, list_shipped_stems()))
    assert texts["main.js blocks"], "main.js carries no Compass icon block"
    for name, text in texts.items():
        for tag in TAG_PATTERN.findall(text):
            for match in re.finditer(
                    r"(?<![\w-])(?:fill|stroke)\s*=\s*(?:\"([^\"]*)\"|"
                    r"'([^']*)')", tag):
                value = (match.group(1) or match.group(2)).strip()
                if value.lower() not in ALLOWED_PAINT:
                    problems.append(f"{name}: paint {value!r}")
        if name != "main.js blocks":
            for hit in re.findall(
                    r"(?<![\w&])#[0-9a-fA-F]{3,8}(?![\w-])", text):
                problems.append(f"{name}: hex colour {hit}")
            for hit in re.findall(r"(?i)\b(?:rgba?|hsla?)\s*\(", text):
                problems.append(f"{name}: functional colour {hit}")
    assert not problems, "\n".join(sorted(set(problems)))


def test_licence_notice_is_in_every_built_output_word_for_word(tmp_path):
    """Adversarial where: a notice cut to its first line or its copyright
    line, or missing from one format (the json, which has no comment syntax,
    is the likely casualty); the whole of `LICENSE-lucide.txt`, word for
    word, is in the sprite, the json, `icons.js` and `main.js`."""
    root = copy_cli_tree(tmp_path)
    assert run_build(root).returncode == 0
    wanted = split_words(
        read_bytes(root, LICENCE_REL).decode("utf-8"))
    assert len(wanted) > 100
    problems = []
    for name, relative in NOTICED_OUTPUTS.items():
        raw = read_bytes(root, relative).decode("utf-8")
        if name == "icons.json":
            raw = " ".join(collect_strings(json.loads(raw)))
        if not contains_sequence(split_words(raw), wanted):
            problems.append(f"{name}: licence text missing or altered")
    assert not problems, "\n".join(problems)


def test_second_build_changes_no_byte(tmp_path):
    """Adversarial where: a rebuild that appends a second region to
    `main.js`, stamps a time, or reorders entries; every output and every
    other file in the copy is byte-identical after a second build."""
    root = copy_cli_tree(tmp_path)
    assert run_build(root).returncode == 0
    first = snapshot_tree(root)
    again = run_build(root)
    assert again.returncode == 0, again.stdout + again.stderr
    assert snapshot_tree(root) == first


def test_check_follows_the_folder_from_stale_to_current(tmp_path):
    """Adversarial where: a `--check` that always exits 0, one that exits 1
    on a clean tree, or one that does not notice an edited SVG; it must exit
    0 after a build, 1 after one SVG changes (still a legal drawing), and 0
    after the rebuild."""
    root = copy_cli_tree(tmp_path)
    expect_build_succeeds(root)
    expect_build_succeeds(root, "--check")
    target = root / SVG_REL / "circle-check.svg"
    original = target.read_bytes()
    edited = original.replace(b'r="10"', b'r="9"')
    assert edited != original
    target.write_bytes(edited)
    stale = run_build(root, "--check")
    assert stale.returncode == 1, stale.stdout + stale.stderr
    expect_build_succeeds(root)
    expect_build_succeeds(root, "--check")


@pytest.mark.parametrize("output_name", sorted(ALL_OUTPUTS))
def test_check_fails_when_one_output_is_altered(tmp_path, output_name):
    """Adversarial where: a `--check` that compares some outputs and not
    others (the sprite but not `main.js`, or the json but not `icon.svg`);
    one altered byte in the named output, or the output deleted, exits 1 and
    names that file, and a rebuild restores it byte for byte."""
    root = copy_cli_tree(tmp_path)
    write_icon_set(root)
    assert run_build(root).returncode == 0
    built = snapshot_tree(root)
    target = root / ALL_OUTPUTS[output_name]
    clean = target.read_bytes()
    if output_name == "main.js":
        text = clean.decode("utf-8")
        start = text.index("compass-zz-ring")
        marker = text.index("var(--icon-stroke)", start)
        altered = (text[:marker] + "var(--icon-strokeX)"
                   + text[marker + len("var(--icon-stroke)"):]).encode()
    else:
        altered = clean + b" "
    target.write_bytes(altered)
    expect_check_names(root, output_name, "altered")
    expect_build_succeeds(root)
    assert snapshot_tree(root) == built, "rebuild did not restore"
    if output_name == "main.js":
        return
    target.unlink()
    expect_check_names(root, output_name, "deleted")
    expect_build_succeeds(root)
    assert snapshot_tree(root) == built, "rebuild did not recreate the file"


def test_check_reports_a_missing_build_folder(tmp_path):
    """Adversarial where: a `--check` that treats a never-built tree as
    current because there is nothing to compare; with the build folder and
    `icons.js` absent it exits 1."""
    root = copy_cli_tree(tmp_path)
    assert run_build(root).returncode == 0
    shutil.rmtree(root / CLI_REL / "icons" / "build")
    (root / ICONS_JS_REL).unlink()
    result = run_build(root, "--check")
    assert result.returncode == 1, result.stdout + result.stderr


def test_check_writes_nothing(tmp_path):
    """Adversarial where: a `--check` that repairs what it finds (it must
    only report), on a stale tree and on a tree whose outputs are missing;
    the copy is byte-identical and gains no file."""
    root = copy_cli_tree(tmp_path)
    assert run_build(root).returncode == 0
    (root / SVG_REL / "circle-check.svg").write_bytes(
        read_bytes(root, SVG_REL / "circle-check.svg").replace(
            b'r="10"', b'r="8"'))
    (root / ICONS_JS_REL).unlink()
    before = snapshot_tree(root)
    result = run_build(root, "--check")
    assert result.returncode == 1
    assert snapshot_tree(root) == before


DEPARTURES = {
    "hard-coded-stroke": (b'stroke="currentColor"', b'stroke="#000000"'),
    "line-weight": (b'stroke-width="2"', b'stroke-width="3"'),
    "transform-on-shape": (b"<path", b'<path transform="scale(2)"'),
    "style-on-shape": (b"<path", b'<path style="stroke:red"'),
}


@pytest.mark.parametrize("departure", sorted(DEPARTURES))
def test_failing_svg_stops_build_with_nothing_written(tmp_path, departure):
    """Adversarial where: a build that runs the file check after writing the
    sprite (so one output is new and the rest stale), or one that reports the
    failure and exits 0; one file that fails the template makes `build` exit
    1, name the file and leave every file in the copy as it was, and
    `build --check` exit 1 as well."""
    root = copy_cli_tree(tmp_path)
    shutil.rmtree(root / CLI_REL / "icons" / "build", ignore_errors=True)
    (root / ICONS_JS_REL).unlink(missing_ok=True)
    target = root / SVG_REL / "lock.svg"
    old, new = DEPARTURES[departure]
    data = target.read_bytes()
    assert old in data
    target.write_bytes(data.replace(old, new, 1))
    before = snapshot_tree(root)
    result = run_build(root)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "lock.svg" in result.stdout + result.stderr
    assert snapshot_tree(root) == before
    assert run_build(root, "--check").returncode == 1


def test_smaller_set_drops_the_icons_it_no_longer_has(tmp_path):
    """Adversarial where: a build that only adds, so an icon removed from
    the folder lives on in the sprite, the json, `icons.js` or the
    `main.js` region; after building the synthetic set and then a set of one
    other icon, no output holds a trace of the first set, and the new icon
    is in each."""
    root = copy_cli_tree(tmp_path)
    write_icon_set(root)
    assert run_build(root).returncode == 0
    only = {"zz-only": '  <circle cx="12" cy="12" r="5" />\n'
                       '  <path d="M7 7L17 7" />\n'}
    write_icon_set(root, only, [("review", "review", "zz-only")])
    result = run_build(root)
    assert result.returncode == 0, result.stdout + result.stderr
    problems = []
    for name, relative in ALL_OUTPUTS.items():
        text = read_text(root, relative)
        for stem in SYNTHETIC_ICONS:
            if stem in text:
                problems.append(f"{name}: still holds {stem}")
        if name != "icon.svg" and "zz-only" not in text and (
                name != "icons.js"):
            problems.append(f"{name}: lacks zz-only")
    for name in ("sprite.svg", "icons.json", "icons.js"):
        text = read_text(root, ALL_OUTPUTS[name])
        if count_icon_signature(text, [("path", {"d": "M7 7L17 7"})]) != 1:
            problems.append(f"{name}: new icon not drawn once")
        for stem, spec in UNSCALED_SPECS.items():
            if count_icon_signature(text, spec):
                problems.append(f"{name}: still draws {stem}")
    for stem, spec in SCALED_SPECS.items():
        if count_icon_signature(read_text(root, MAIN_JS_REL), spec):
            problems.append(f"main.js: still draws {stem}")
    assert b"M7 7L17 7" in read_bytes(root, ICON_SVG_REL)
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("style", ["lf", "crlf"])
def test_main_js_keeps_its_line_endings_and_everything_outside_the_region(
        tmp_path, style):
    """Adversarial where: a region written with the other line ending than
    the file's own, so the add-on's source turns mixed (Python text mode on
    Windows does this to an LF file), or a build that rewrites the whole
    file; a pure LF file gains no carriage return, a pure CRLF file gains no
    lone line feed, and at least 95 percent of the original lines survive in
    order at the file's start and end."""
    root = copy_cli_tree(tmp_path)
    main_path = root / MAIN_JS_REL
    data = main_path.read_bytes().replace(b"\r\n", b"\n")
    if style == "crlf":
        data = data.replace(b"\n", b"\r\n")
    main_path.write_bytes(data)
    original_lines = data.decode("utf-8").splitlines()
    write_icon_set(root)
    assert run_build(root).returncode == 0
    built = main_path.read_bytes()
    if style == "lf":
        assert b"\r" not in built
    else:
        assert not re.search(rb"(?<!\r)\n", built)
    built_lines = built.decode("utf-8").splitlines()
    prefix = 0
    while (prefix < min(len(original_lines), len(built_lines))
           and original_lines[prefix] == built_lines[prefix]):
        prefix += 1
    suffix = 0
    while (suffix < min(len(original_lines), len(built_lines)) - prefix
           and original_lines[-1 - suffix] == built_lines[-1 - suffix]):
        suffix += 1
    assert prefix + suffix >= 0.95 * len(original_lines), (
        prefix, suffix, len(original_lines))


def test_outputs_do_not_depend_on_source_line_endings_or_location(tmp_path):
    """Adversarial where: an output that carries the source files' line
    endings (a licence file checked out as CRLF on one machine and LF on
    another) or the checkout's absolute path, so `--check` fails on the
    other machine; the same folder as CRLF and as LF, built under two
    different roots, gives the same sprite, json, `icons.js` and `main.js`,
    and none holds its root path."""
    crlf = copy_cli_tree(tmp_path, "tree-crlf")
    deeper = tmp_path / "elsewhere" / "deeper"
    deeper.mkdir(parents=True)
    lf = copy_cli_tree(deeper, "tree-lf")
    suffixes = {".svg", ".json", ".yaml", ".txt"}
    convert_line_endings(crlf / CLI_REL / "icons", suffixes, "crlf")
    convert_line_endings(lf / CLI_REL / "icons", suffixes, "lf")
    assert run_build(crlf).returncode == 0
    assert run_build(lf).returncode == 0
    problems = []
    for name, relative in NOTICED_OUTPUTS.items():
        left = read_bytes(crlf, relative)
        right = read_bytes(lf, relative)
        if left != right:
            problems.append(f"{name}: differs between CRLF and LF sources")
        for root in (crlf, lf):
            for form in (str(root), root.as_posix()):
                if form.encode() in read_bytes(root, relative):
                    problems.append(f"{name}: holds its root path")
    assert not problems, "\n".join(problems)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_built_javascript_parses(tmp_path):
    """Adversarial where: a region or a card icon file whose generated text
    is not valid JavaScript (an unescaped quote in a drawing, a trailing
    comma, a notice that closes its own comment early); `node --check`
    accepts `main.js` and `icons.js`, the latter as a plain script or as a
    module."""
    root = copy_cli_tree(tmp_path)
    assert run_build(root).returncode == 0
    checked = subprocess.run(
        ["node", "--check", str(root / MAIN_JS_REL)],
        capture_output=True, text=True, timeout=60)
    assert checked.returncode == 0, checked.stderr
    script = subprocess.run(
        ["node", "--check", str(root / ICONS_JS_REL)],
        capture_output=True, text=True, timeout=60)
    if script.returncode != 0:
        module = tmp_path / "icons-copy.mjs"
        module.write_bytes(read_bytes(root, ICONS_JS_REL))
        as_module = subprocess.run(
            ["node", "--check", str(module)],
            capture_output=True, text=True, timeout=60)
        assert as_module.returncode == 0, script.stderr + as_module.stderr
