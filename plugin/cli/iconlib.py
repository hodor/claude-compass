"""The icon meaning list and the SVG template every icon file is held to.

`meanings.yaml` names each meaning Compass shows with its word, its icon
file, the places it shows and its terminal character. A place is
`"<repo path>: <snippet>"`: the repository-relative file and a piece of text
that occurs exactly once in it (it may span lines, written with `\n`). The
line a place names is found by searching the file, so edits elsewhere in the
file never move it; `resolve_place` returns it. The
file is a top-level `meanings:` list; each entry is a `- id:` row followed
by `key: value` lines indented under it. A value is `null`, a double-quoted
string, a list of double-quoted strings in square brackets, or a flat
`{key: "value"}` map. Icon files sit in an `svg` folder beside the list.

The reader takes UTF-8 text (a leading byte-order mark is skipped) indented
with spaces; a tab indent, other bytes, a top-level line it does not know and
a repeated key are refused. `load` reads the list and refuses a field of the
wrong type, a meaning without a word, an id that repeats (letter case
ignored), an icon path that leaves the svg folder, an icon file that is not
on disk under exactly that spelling, two meanings that share a word and a
place whose file is missing or whose snippet is absent or occurs more than
once; every refusal names the offending id, word, file or place. `check_svg` holds one icon
file to the exact template of a 24 px Lucide drawing.

`build_outputs` turns the icon folder into each format;
`write_outputs` and `stale_outputs` write them (all or none) and compare them
with what is on disk. Outputs sit relative to the repository the CLI folder lives in: the
web sprite and json under `icons/build`, the Obsidian add-on's `main.js` (the
text between two marker lines) and the VS Code `media/icon.svg` and
`media/icons.js`. Source text is read with LF line endings, so an output does
not depend on how the checkout stores its files.

The web seam lets any page draw the set: `icon_id(meaning)` names a meaning's
sprite symbol, `sprite()` returns the built sprite to embed once in a page,
and `inline(meaning, size)` returns one icon as an `<svg>` of its own. All
draw with `currentColor` and `aria-hidden`; the caller places the word.
`build_sheet` renders `icons/sheet.html` into the page `compass icons sheet`
writes: every icon beside its word at each size, in a light and a dark half,
with the contrast of icon against background under each half. In guess mode
the words are hidden, the icons shuffled and each gets a text input;
`save_guesses` writes the typed answers, each with its size.

The terminal place is `mark(meaning, stream)`: the meaning's terminal
character when `stream` is a terminal whose encoding is UTF-8, and its plain
fallback otherwise. The mark is one character with no colour code, so
`NO_COLOR` leaves it alone, and the caller always prints the meaning's word
beside it. `probe_lines` lists every candidate character the terminal place
was measured with, each between two bars, for checking a host by eye.
"""

import codecs
import datetime
import functools
import html
import json
import os
import random
import re
import xml.etree.ElementTree as ElementTree
from pathlib import Path

CLI_DIR = Path(__file__).resolve().parent
ICONS_DIR = CLI_DIR / "icons"
DEFAULT_LIST = ICONS_DIR / "meanings.yaml"
SVG_FOLDER = "svg"

SVG_NAMESPACE = "http://www.w3.org/2000/svg"
ROOT_ATTRIBUTES = {
    "width": "24",
    "height": "24",
    "viewBox": "0 0 24 24",
    "fill": "none",
    "stroke": "currentColor",
    "stroke-width": "2",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
}
SHAPE_TAGS = frozenset(
    ("path", "circle", "ellipse", "line", "polyline", "polygon", "rect"))
GEOMETRY_ATTRIBUTES = frozenset((
    "d", "cx", "cy", "r", "rx", "ry", "x", "y", "x1", "y1", "x2", "y2",
    "points", "width", "height"))
FIXED_SHAPE_ATTRIBUTES = {
    "stroke-width": ("2",),
    "stroke-linecap": ("round",),
    "stroke-linejoin": ("round",),
}
PAINT_ATTRIBUTES = ("fill", "stroke")
PAINT_VALUES = ("currentColor", "none")


class IconListError(ValueError):
    """The meaning list is malformed; the message names the offender."""


_MAP_PAIR = re.compile(r'\s*(\w+):\s*("(?:[^"\\]|\\.)*")\s*(?:,|$)')


def _parse_map(text, line_number):
    pairs = {}
    position = 0
    body = text[1:-1]
    while body[position:].strip():
        match = _MAP_PAIR.match(body, position)
        if not match:
            raise IconListError(
                f"line {line_number}: unreadable map {text}")
        try:
            pairs[match.group(1)] = json.loads(match.group(2))
        except ValueError:
            raise IconListError(
                f"line {line_number}: unreadable map {text}") from None
        position = match.end()
    return pairs


def _parse_value(raw, line_number):
    text = raw.strip()
    if text in ("", "null", "~"):
        return None
    if text.startswith('"'):
        try:
            return json.loads(text)
        except ValueError:
            raise IconListError(
                f"line {line_number}: unreadable string {text}") from None
    if text.startswith("["):
        try:
            return json.loads(text)
        except ValueError:
            raise IconListError(
                f"line {line_number}: unreadable list {text}") from None
    if text.startswith("{") and text.endswith("}"):
        return _parse_map(text, line_number)
    raise IconListError(f"line {line_number}: unreadable value {text}")


def parse_list(text):
    """The entries of a meaning list as dicts, in file order."""
    entries = []
    current = None
    in_list = False
    found_list = False
    for number, line in enumerate(text.lstrip("\ufeff").splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = line[:len(line) - len(line.lstrip(" \t"))]
        if "\t" in indent:
            raise IconListError(
                f"line {number}: tab indentation; indent with spaces")
        if not indent:
            if line.strip() != "meanings:":
                raise IconListError(
                    f"line {number}: expected `meanings:`, found "
                    f"{line.strip()}")
            in_list = found_list = True
            continue
        if not in_list:
            continue
        stripped = line.strip()
        if stripped.startswith("- "):
            current = {}
            entries.append(current)
            stripped = stripped[2:]
        if current is None:
            raise IconListError(f"line {number}: field outside an entry")
        key, separator, raw = stripped.partition(":")
        key = key.strip()
        if not separator or not re.fullmatch(r"\w+", key):
            raise IconListError(f"line {number}: expected `key: value`")
        if key in current:
            raise IconListError(f"line {number}: repeated key {key}")
        current[key] = _parse_value(raw, number)
    if not found_list:
        raise IconListError("no `meanings:` list found")
    return entries


def _read_text(list_path):
    try:
        data = list_path.read_bytes()
    except OSError as error:
        raise IconListError(
            f"{list_path.name}: cannot read the list ({error})") from None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise IconListError(
            f"{list_path.name}: not UTF-8 text ({error.reason} at byte "
            f"{error.start})") from None


def _icon_path_problem(icon):
    """Why `icon` is not a path inside the svg folder, or None."""
    if "\\" in icon or ":" in icon or not icon:
        return "must be a forward-slash path inside the svg folder"
    parts = icon.split("/")
    if icon.startswith("/") or any(part in ("", ".", "..") for part in parts):
        return "must be a forward-slash path inside the svg folder"
    return None


def _exists_with_exact_case(svg_dir, icon):
    folder = svg_dir
    parts = icon.split("/")
    for index, part in enumerate(parts):
        try:
            names = os.listdir(folder)
        except OSError:
            return False
        if part not in names:
            return False
        folder = folder / part
        if index < len(parts) - 1 and not folder.is_dir():
            return False
    return folder.is_file()


def _read_place_file(place, path_text, root):
    problem = _icon_path_problem(path_text)
    if problem:
        raise IconListError(
            f"place {place!r}: the file must be a repository-relative "
            "forward-slash path")
    try:
        data = (Path(root) / path_text).read_bytes()
        return data.decode("utf-8").replace("\r\n", "\n")
    except (OSError, UnicodeDecodeError) as error:
        raise IconListError(
            f"place {place!r}: {path_text} cannot be read ({error})"
        ) from None


def resolve_place(place, root=None):
    """(file, line) of a place `"<repo path>: <snippet>"`: the file as
    written and the 1-based line where the snippet starts. Raises
    IconListError naming the place when its file cannot be read or its
    snippet is absent or occurs more than once."""
    path_text, separator, snippet = place.partition(": ")
    if not separator or not path_text or not snippet.strip():
        raise IconListError(
            f"place {place!r}: expected `<repo path>: <snippet>`")
    text = _read_place_file(
        place, path_text, REPO_ROOT if root is None else root)
    found = text.count(snippet)
    if found == 0:
        raise IconListError(
            f"place {place!r}: the snippet is not in {path_text}")
    if found > 1:
        raise IconListError(
            f"place {place!r}: the snippet occurs {found} times in "
            f"{path_text}; use a longer one")
    return path_text, text.count("\n", 0, text.index(snippet)) + 1


def _check_field_types(entry_id, entry):
    for name in ("word", "icon"):
        value = entry.get(name)
        if value is not None and not isinstance(value, str):
            raise IconListError(
                f"meaning {entry_id}: {name} must be text, not "
                f"{type(value).__name__}")
    shows = entry.get("shows")
    if shows is not None and not (
            isinstance(shows, list)
            and all(isinstance(place, str) for place in shows)):
        raise IconListError(
            f"meaning {entry_id}: shows must be a list of text places")
    terminal = entry.get("terminal")
    if terminal is not None and not (
            isinstance(terminal, dict)
            and all(isinstance(value, str) for value in terminal.values())):
        raise IconListError(
            f"meaning {entry_id}: terminal must be null or a "
            f"{{char, fallback}} map")


def load(path=None, check_files=True, check_places=None):
    """Load and validate the meaning list at `path` (default: the shipped
    list). `check_files=False` skips the icon-file existence check;
    `check_places` (default: the value of `check_files`) controls whether
    each place is resolved against the repository's files."""
    if check_places is None:
        check_places = check_files
    list_path = Path(path) if path is not None else DEFAULT_LIST
    entries = parse_list(_read_text(list_path))
    svg_dir = list_path.parent / SVG_FOLDER
    seen_ids = {}
    seen_words = {}
    for index, entry in enumerate(entries, start=1):
        entry_id = entry.get("id")
        if not isinstance(entry_id, str) or not entry_id.strip():
            raise IconListError(f"{list_path.name}: entry {index} has no id")
        folded_id = entry_id.casefold()
        if folded_id in seen_ids:
            raise IconListError(
                f"duplicate id: {entry_id} (same as {seen_ids[folded_id]} "
                f"when letter case is ignored)"
                if seen_ids[folded_id] != entry_id
                else f"duplicate id: {entry_id}")
        seen_ids[folded_id] = entry_id
        _check_field_types(entry_id, entry)
        word = entry.get("word")
        if not isinstance(word, str) or not word.strip():
            raise IconListError(f"meaning {entry_id}: no word")
        folded = word.strip().casefold()
        if folded in seen_words:
            raise IconListError(
                f"word shared by two meanings: {word} "
                f"({seen_words[folded]} and {entry_id})")
        seen_words[folded] = entry_id
        if check_places:
            for place in entry.get("shows") or ():
                try:
                    resolve_place(place)
                except IconListError as error:
                    raise IconListError(
                        f"meaning {entry_id}: {error}") from None
        icon = entry.get("icon")
        if icon is None:
            continue
        problem = _icon_path_problem(icon)
        if problem:
            raise IconListError(
                f"meaning {entry_id}: icon {icon!r} {problem}")
        if check_files and not _exists_with_exact_case(svg_dir, icon):
            raise IconListError(
                f"meaning {entry_id}: icon file not found: {icon} "
                f"(looked in the svg folder beside {list_path.name})")
    return entries


def _paint_problem(attributes):
    for name in PAINT_ATTRIBUTES:
        if name in attributes and attributes[name] not in PAINT_VALUES:
            return f"{name}=\"{attributes[name]}\" is not currentColor or none"
    return None


class _SvgTarget(ElementTree.TreeBuilder):
    """Builds the tree and records each processing instruction, including the
    ones before the root element that the plain parser drops."""

    def __init__(self):
        super().__init__()
        self.instructions = []

    def pi(self, target, data=None):
        self.instructions.append(target)


def _parse_svg(path):
    target = _SvgTarget()
    parser = ElementTree.XMLParser(target=target)
    parser.feed(Path(path).read_bytes())
    return parser.close(), target.instructions


def check_svg(path):
    """The list of ways the file at `path` departs from the template; empty
    when it passes."""
    try:
        root, instructions = _parse_svg(path)
    except (OSError, ElementTree.ParseError, ValueError, LookupError) as error:
        return [f"cannot be read as SVG ({error})"]
    problems = []
    if root.tag != f"{{{SVG_NAMESPACE}}}svg":
        return ["root element is not an svg in the SVG namespace"]
    for target in instructions:
        problems.append(f"carries a processing instruction <?{target}?>")
    for name, expected in ROOT_ATTRIBUTES.items():
        if root.get(name) != expected:
            problems.append(
                f"root {name} is {root.get(name)!r}, expected {expected!r}")
    for name in root.attrib:
        if name not in ROOT_ATTRIBUTES:
            problems.append(f"root carries attribute {name}")
    if (root.text or "").strip():
        problems.append("root holds text")
    shapes = 0
    for child in root:
        namespace, _, tag = child.tag.rpartition("}")
        if namespace != f"{{{SVG_NAMESPACE}" or tag not in SHAPE_TAGS:
            problems.append(f"element <{tag}> is not an allowed shape")
            continue
        shapes += 1
        if (child.tail or "").strip():
            problems.append(f"text follows <{tag}>")
        if (child.text or "").strip() or len(child):
            problems.append(f"<{tag}> holds content")
        for name, value in child.attrib.items():
            if name in GEOMETRY_ATTRIBUTES or name in PAINT_ATTRIBUTES:
                continue
            if name in FIXED_SHAPE_ATTRIBUTES:
                if value not in FIXED_SHAPE_ATTRIBUTES[name]:
                    problems.append(f"<{tag}> {name}=\"{value}\"")
                continue
            problems.append(f"<{tag}> carries attribute {name}")
        paint = _paint_problem(child.attrib)
        if paint:
            problems.append(f"<{tag}> {paint}")
    if not shapes:
        problems.append("draws no shape")
    return problems


# ------------------------------------------------------------------ build

REPO_ROOT = CLI_DIR.parent.parent
BUILD_DIR = ICONS_DIR / "build"
LICENCE_FILE = ICONS_DIR / "LICENSE-lucide.txt"
OBSIDIAN_MAIN = REPO_ROOT / "plugin" / "obsidian" / "compass-review" / "main.js"
VSCODE_MEDIA = REPO_ROOT / "plugin" / "vscode" / "compass-review" / "media"
SPRITE_FILE = BUILD_DIR / "sprite.svg"
JSON_FILE = BUILD_DIR / "icons.json"
CARD_ICONS_FILE = VSCODE_MEDIA / "icons.js"
SIDE_BAR_ICON_FILE = VSCODE_MEDIA / "icon.svg"

REGION_BEGIN = ("// BEGIN COMPASS ICONS: generated by `compass icons build`, "
                "edit icons/svg instead")
REGION_END = "// END COMPASS ICONS"
ICON_ID_PREFIX = "compass-"
ICON_ID_PATTERN = re.compile(r"compass-[A-Za-z0-9_.-]+")
OBSIDIAN_BOX = 100
SOURCE_BOX = 24
LINE_ATTRIBUTES = ("stroke-width", "stroke-linecap", "stroke-linejoin")
OBSIDIAN_LINE_STYLE = "stroke-width:var(--icon-stroke)"

_NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_NUMBER_PATTERN = re.compile(_NUMBER)
_PATH_ARITY = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4,
               "T": 2, "A": 7, "Z": 0}
_SCALED_ATTRIBUTES = frozenset((
    "cx", "cy", "r", "rx", "ry", "x", "y", "x1", "y1", "x2", "y2",
    "width", "height"))


class IconBuildError(ValueError):
    """The icon folder cannot be built; the message names the cause."""


def _file_id(icon_file):
    """The id every format uses for an icon file such as `lock.svg`."""
    return ICON_ID_PREFIX + icon_file.rsplit("/", 1)[-1].removesuffix(".svg")


def _read_lf(path):
    try:
        return Path(path).read_bytes().decode("utf-8").replace("\r\n", "\n")
    except (OSError, UnicodeDecodeError) as error:
        raise IconBuildError(f"{path}: cannot be read ({error})") from None


def _format_number(value):
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _scale_number(token):
    return _format_number(float(token) * OBSIDIAN_BOX / SOURCE_BOX)


def _scale_path(data):
    """A path's lengths scaled to the Obsidian box; an arc's rotation and
    flags stay as written, and compact flags such as `011` are split."""
    tokens = []
    position = 0
    length = len(data)

    def skip_separators(at):
        while at < length and data[at] in " ,\t\r\n":
            at += 1
        return at

    command = None
    while True:
        position = skip_separators(position)
        if position >= length:
            break
        char = data[position]
        if char.isalpha():
            if char.upper() not in _PATH_ARITY:
                raise IconBuildError(f"unknown path command {char!r}")
            command = char
            tokens.append(command)
            position += 1
            if command.upper() == "Z":
                continue
            position = skip_separators(position)
            if position >= length or data[position].isalpha():
                raise IconBuildError(f"path command {command} has no values")
        elif command is None or command.upper() == "Z":
            raise IconBuildError("path does not start with a command")
        for index in range(_PATH_ARITY[command.upper()]):
            position = skip_separators(position)
            is_flag = command.upper() == "A" and index in (3, 4)
            if is_flag:
                if position >= length or data[position] not in "01":
                    raise IconBuildError("arc flag is not 0 or 1")
                tokens.append(data[position])
                position += 1
                continue
            match = _NUMBER_PATTERN.match(data, position)
            if not match:
                raise IconBuildError(f"path value expected at {position}")
            position = match.end()
            if command.upper() == "A" and index == 2:
                tokens.append(_format_number(float(match.group())))
            else:
                tokens.append(_scale_number(match.group()))
    return " ".join(tokens)


def _scale_value(name, value):
    if name == "d":
        return _scale_path(value)
    if name == "points":
        numbers = _NUMBER_PATTERN.findall(value)
        return " ".join(_scale_number(number) for number in numbers)
    if name in _SCALED_ATTRIBUTES:
        match = _NUMBER_PATTERN.fullmatch(value.strip())
        if not match:
            raise IconBuildError(f"{name}=\"{value}\" is not a number")
        return _scale_number(match.group())
    return value


def _escape_attribute(value):
    return (value.replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _shape_markup(tag, attributes):
    parts = "".join(
        f' {name}="{_escape_attribute(value)}"'
        for name, value in attributes)
    return f"<{tag}{parts}/>"


def _read_shapes(path):
    """(tag, [(name, value)]) of each shape of the icon file at `path`."""
    try:
        root, _ = _parse_svg(path)
    except (OSError, ElementTree.ParseError, ValueError, LookupError) as error:
        raise IconBuildError(
            f"{path.name}: cannot be read as SVG ({error})") from None
    return [(child.tag.rpartition("}")[2], list(child.attrib.items()))
            for child in root]


def _shapes_markup(shapes, scaled=False):
    markup = []
    for tag, attributes in shapes:
        if scaled:
            attributes = [
                (name, _scale_value(name, value))
                for name, value in attributes if name not in LINE_ATTRIBUTES]
        markup.append(_shape_markup(tag, attributes))
    return "".join(markup)


def _icon_files(entries):
    """The distinct icon files of the list in list order."""
    files = []
    for entry in entries:
        icon = entry.get("icon")
        if icon and icon not in files:
            files.append(icon)
    return files


def _notice():
    return _read_lf(LICENCE_FILE).lstrip("\ufeff").strip()


def _xml_comment_text(notice):
    return re.sub(r"-{2,}", lambda run: " ".join("-" * len(run.group())),
                  notice)


def _js_comment_text(notice):
    return notice.replace("*/", "* /")


def _card_svg(shapes):
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" '
        'viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" '
        'aria-hidden="true" focusable="false">'
        f"{_shapes_markup(shapes)}</svg>")


def _symbol_markup(name, shapes):
    """The sprite's `<symbol>` of one icon, from its first tag to its last."""
    lines = [f'<symbol id="{name}" viewBox="0 0 24 24" fill="none" '
             'stroke="currentColor" stroke-width="2" stroke-linecap="round" '
             'stroke-linejoin="round">']
    lines += [f"    {_shape_markup(tag, attributes)}"
              for tag, attributes in shapes]
    lines.append("  </symbol>")
    return "\n".join(lines)


def _sprite(notice, drawings):
    lines = [f"<!--\n{_xml_comment_text(notice)}\n-->",
             '<svg xmlns="http://www.w3.org/2000/svg" width="0" height="0" '
             'aria-hidden="true" focusable="false">']
    for name, shapes in drawings:
        lines.append(f"  {_symbol_markup(name, shapes)}")
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def _json_file(notice, drawings):
    icons = {name: _card_svg(shapes) for name, shapes in drawings}
    return json.dumps({"notice": notice, "icons": icons}, indent=2,
                      ensure_ascii=False) + "\n"


def _card_icons_file(notice, drawings):
    lines = [f"/*\n{_js_comment_text(notice)}\n*/",
             "globalThis.COMPASS_ICONS = Object.freeze({"]
    lines += [f"  {json.dumps(name)}: "
              f"{json.dumps(_card_svg(shapes), ensure_ascii=False)},"
              for name, shapes in drawings]
    lines.append("});")
    return "\n".join(lines) + "\n"


def _obsidian_region(notice, drawings):
    lines = [REGION_BEGIN, f"/*\n{_js_comment_text(notice)}\n*/",
             "const COMPASS_ICONS = {"]
    for name, shapes in drawings:
        body = (f'<g fill="none" stroke="currentColor" '
                f'stroke-linecap="round" stroke-linejoin="round" '
                f'style="{OBSIDIAN_LINE_STYLE}">'
                f"{_shapes_markup(shapes, scaled=True)}</g>")
        lines.append(f"  {json.dumps(name)}: "
                     f"{json.dumps(body, ensure_ascii=False)},")
    lines += ["};", REGION_END]
    return "\n".join(lines)


_OBSIDIAN_REQUIRE = re.compile(
    r'^const \{[^}\n]*\} = require\("obsidian"\);[ \t]*\r?\n', re.M)


_BEGIN_LINE = re.compile(
    "^" + re.escape(REGION_BEGIN) + r"[ \t]*\r?$", re.M)
_END_LINE = re.compile("^" + re.escape(REGION_END) + r"[ \t]*\r?$", re.M)
_REGION_OPENING = re.compile(r"\r?\n/\*[ \t]*\r?\n")


def _put_region(current, region):
    """`current` (the add-on's text) with the generated region replaced, or
    inserted after the line that requires obsidian; the file's line endings
    are kept. A marker is a line holding only the marker text; the same text
    inside a string or a longer line is hand-written code and is left alone,
    and a begin marker not followed by the region's opening comment is
    refused."""
    eol = "\r\n" if "\r\n" in current else "\n"
    region = region.replace("\n", eol)
    begins = list(_BEGIN_LINE.finditer(current))
    ends = list(_END_LINE.finditer(current))
    if len(begins) > 1 or len(ends) != len(begins):
        raise IconBuildError(
            f"{OBSIDIAN_MAIN.name}: the icon region markers are not one "
            "begin line and one end line")
    if begins:
        begin, end = begins[0], ends[0]
        if end.start() < begin.start():
            raise IconBuildError(
                f"{OBSIDIAN_MAIN.name}: the icon region ends before it "
                "begins")
        if not _REGION_OPENING.match(current, begin.end()):
            raise IconBuildError(
                f"{OBSIDIAN_MAIN.name}: the text after the icon region "
                "begin line is not a generated region; remove the marker "
                "lines")
        return (current[:begin.start()] + region
                + current[end.start() + len(REGION_END):])
    match = _OBSIDIAN_REQUIRE.search(current)
    if not match:
        raise IconBuildError(
            f"{OBSIDIAN_MAIN.name}: no `require(\"obsidian\")` line to "
            "place the icon region after")
    return current[:match.end()] + eol + region + eol + current[match.end():]


def svg_files(svg_dir):
    """Every `.svg` file in the icon folder and its subfolders, sorted."""
    return sorted(path for path in Path(svg_dir).rglob("*.svg")
                  if path.is_file())


def check_folder(folder=None):
    """Every failure of every SVG in the icon folder as `FAIL file: why`."""
    svg_dir = Path(folder) if folder else ICONS_DIR / SVG_FOLDER
    failures = []
    for path in svg_files(svg_dir):
        name = path.relative_to(svg_dir).as_posix()
        failures += [f"FAIL {SVG_FOLDER}/{name}: {problem}"
                     for problem in check_svg(path)]
    return failures


def build_outputs(list_path=None):
    """{output path: bytes} for every built file. Raises IconListError or
    IconBuildError; nothing is written."""
    entries = load(list_path, check_places=False)
    svg_dir = (Path(list_path).parent if list_path else ICONS_DIR) / SVG_FOLDER
    notice = _notice()
    files = _icon_files(entries)
    owners = {}
    for icon in files:
        name = _file_id(icon)
        if not ICON_ID_PATTERN.fullmatch(name):
            raise IconBuildError(
                f"icon file {icon}: the id {name!r} may hold only letters, "
                "digits, `-`, `_` and `.`; rename the file")
        if name in owners:
            raise IconBuildError(
                f"icon files {owners[name]} and {icon} both give the id "
                f"{name}; rename one")
        owners[name] = icon
    drawings = [(_file_id(icon), _read_shapes(svg_dir / icon))
                for icon in files]
    review = next((e for e in entries if e["id"] == "review"), None)
    if review is None or not review.get("icon"):
        raise IconBuildError("the review meaning has no icon file")
    try:
        main_text = OBSIDIAN_MAIN.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise IconBuildError(
            f"{OBSIDIAN_MAIN.name}: cannot be read ({error})") from None
    main_text = _put_region(main_text, _obsidian_region(notice, drawings))
    return {
        SPRITE_FILE: _sprite(notice, drawings).encode("utf-8"),
        JSON_FILE: _json_file(notice, drawings).encode("utf-8"),
        CARD_ICONS_FILE: _card_icons_file(notice, drawings).encode("utf-8"),
        OBSIDIAN_MAIN: main_text.encode("utf-8"),
        SIDE_BAR_ICON_FILE: (svg_dir / review["icon"]).read_bytes(),
    }


def stale_outputs(outputs):
    """The built paths whose bytes on disk differ from `outputs`, or are
    missing."""
    stale = []
    for path, data in outputs.items():
        try:
            same = path.read_bytes() == data
        except OSError:
            same = False
        if not same:
            stale.append(path)
    return stale


def _blocked_output(path):
    """Why `path` cannot be written, or None."""
    if path.is_dir():
        return "is a folder"
    if path.exists():
        try:
            with open(path, "ab"):
                pass
        except OSError as error:
            return f"cannot be written ({error.strerror or error})"
    return None


def write_outputs(outputs):
    """Write each output that differs; returns the paths written. Either
    every differing output is written or none is: an output that cannot be
    written raises IconBuildError naming it and leaves the others as they
    were."""
    written = stale_outputs(outputs)
    for path in written:
        reason = _blocked_output(path)
        if reason:
            raise IconBuildError(f"{output_name(path)} {reason}")
    originals = {}
    current = None
    try:
        for current in written:
            originals[current] = (
                current.read_bytes() if current.exists() else None)
            current.parent.mkdir(parents=True, exist_ok=True)
            current.write_bytes(outputs[current])
    except OSError as error:
        for path, data in originals.items():
            try:
                if data is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(data)
            except OSError:
                pass
        raise IconBuildError(
            f"{output_name(current)} cannot be written "
            f"({error.strerror or error}); no output was changed") from None
    return written


def output_name(path):
    """An output path as written in reports: relative to the repository."""
    try:
        return Path(path).relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return str(path)


# ------------------------------------------------------------- the web seam

SHEET_TEMPLATE = ICONS_DIR / "sheet.html"
DEFAULT_SHEET_SIZES = (14, 16, 18, 24, 32)
LARGEST_SHEET_SIZE = 512
CONTRAST_FLOOR = 3.0
DEFAULT_COLORS = {
    "light": {"foreground": "#1f2430", "background": "#ffffff"},
    "dark": {"foreground": "#eceef4", "background": "#07070a"},
}
THEMES = ("light", "dark")
_HEX_COLOUR = re.compile(r"#[0-9a-fA-F]{6}")
_SLOT = re.compile(r"<!--@(\w+)@-->|/\*@(\w+)@\*/")
CELL_PADDING = 16


@functools.lru_cache(maxsize=1)
def _meaning_table():
    return {entry["id"]: entry for entry in load(check_places=False)}


def _icon_entry(meaning):
    if not isinstance(meaning, str):
        raise ValueError(f"meaning must be a string, not {meaning!r}")
    entry = _meaning_table().get(meaning)
    if entry is None:
        raise LookupError(f"no meaning {meaning!r} in the icon list")
    return entry


_SYMBOL_BLOCK = re.compile(r'<symbol id="([^"]*)".*?</symbol>', re.S)


def _sprite_symbols(text):
    return {found.group(1): found.group(0)
            for found in _SYMBOL_BLOCK.finditer(text)}


def _symbol_problem(icon, symbols):
    """Why the sprite's symbol for the icon file `icon` is missing or does
    not draw the svg file, or None."""
    name = _file_id(icon)
    if name not in symbols:
        return (f"{SPRITE_FILE.name} has no symbol {name} for {icon}; "
                "run `compass icons build`")
    drawing = _read_shapes(Path(DEFAULT_LIST).parent / SVG_FOLDER / icon)
    if symbols[name] != _symbol_markup(name, drawing):
        return (f"{SPRITE_FILE.name} draws {name} differently from {icon}; "
                "run `compass icons build`")
    return None


def icon_id(meaning):
    """The sprite symbol id of a meaning, or None for a meaning shown as its
    word alone. Raises LookupError for an id the list does not hold and
    IconBuildError when the sprite lacks the icon's symbol or draws it
    differently from its svg file."""
    icon = _icon_entry(meaning).get("icon")
    if not icon:
        return None
    problem = _symbol_problem(icon, _sprite_symbols(_read_lf(SPRITE_FILE)))
    if problem:
        raise IconBuildError(problem)
    return _file_id(icon)


def sprite():
    """The built sprite: one `<symbol>` per icon, to embed once in a page.
    Raises IconBuildError when the file cannot be read, holds no symbol, or
    lacks or mis-draws the symbol of an icon file of the list."""
    text = _read_lf(SPRITE_FILE)
    symbols = _sprite_symbols(text)
    if not symbols:
        raise IconBuildError(f"{SPRITE_FILE.name} holds no symbol; "
                             "run `compass icons build`")
    for icon in _icon_files(_meaning_table().values()):
        problem = _symbol_problem(icon, symbols)
        if problem:
            raise IconBuildError(problem)
    return text


def _size_value(size):
    if isinstance(size, bool) or not isinstance(size, int) or size < 1:
        raise ValueError(f"size must be a whole number of 1 or more, "
                         f"not {size!r}")
    return size


def inline(meaning, size=16):
    """One icon as inline SVG of `size` px, drawn with `currentColor`."""
    size = _size_value(size)
    icon = _icon_entry(meaning).get("icon")
    if not icon:
        raise LookupError(f"meaning {meaning!r} has no icon; show its word")
    shapes = _read_shapes(ICONS_DIR / SVG_FOLDER / icon)
    return (
        f'<svg xmlns="{SVG_NAMESPACE}" width="{size}" height="{size}" '
        'viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" '
        f'aria-hidden="true" focusable="false">{_shapes_markup(shapes)}</svg>')


def _luminance(colour):
    channels = []
    for start in (1, 3, 5):
        value = int(colour[start:start + 2], 16) / 255
        channels.append(value / 12.92 if value <= 0.03928
                        else ((value + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast_ratio(first, second):
    """The WCAG contrast ratio of two `#rrggbb` colours, 1 to 21."""
    for colour in (first, second):
        if not isinstance(colour, str) or not _HEX_COLOUR.fullmatch(colour):
            raise ValueError(f"colour must be #rrggbb, not {colour!r}")
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _sheet_sizes(sizes):
    if sizes is None:
        return list(DEFAULT_SHEET_SIZES), (1,)
    sizes = [_size_value(size) for size in sizes]
    if not sizes:
        raise ValueError("sizes must name at least one size")
    if max(sizes) > LARGEST_SHEET_SIZE:
        raise ValueError(f"sizes must be {LARGEST_SHEET_SIZE} or less")
    return list(dict.fromkeys(sizes)), (1, 2)


def _sheet_colors(colors):
    merged = {theme: dict(DEFAULT_COLORS[theme]) for theme in THEMES}
    if colors is not None and not isinstance(colors, dict):
        raise ValueError(f"colors must map a half to its colours, "
                         f"not {colors!r}")
    for theme, pair in (colors or {}).items():
        if theme not in merged:
            raise ValueError(f"no half named {theme!r}")
        if not isinstance(pair, dict):
            raise ValueError(f"the {theme} half's colours must be a map of "
                             f"foreground and background, not {pair!r}")
        unknown = sorted(set(pair) - set(DEFAULT_COLORS[theme]), key=str)
        if unknown:
            raise ValueError(f"the {theme} half has no colour "
                             f"{unknown[0]!r}; use foreground or background")
        merged[theme].update(pair)
    for pair in merged.values():
        contrast_ratio(pair["foreground"], pair["background"])
    return merged


def _attribute(value):
    return html.escape(value, quote=True)


def _icon_svg(entry, size, scale):
    drawn = size * scale
    return (f'<svg data-icon="{_attribute(entry["id"])}" '
            f'data-size="{size}" data-scale="{scale}" '
            f'width="{drawn}" height="{drawn}" '
            'aria-hidden="true" focusable="false">'
            f'<use href="#{_attribute(_file_id(entry["icon"]))}"/></svg>')


def _column_label(size, scale):
    return f"{size} px" if scale == 1 else f"{size} px at 2x"


def _contrast_line(pair):
    ratio = contrast_ratio(pair["foreground"], pair["background"])
    status = "pass" if ratio >= CONTRAST_FLOOR else "fail"
    floor = f"{CONTRAST_FLOOR:g} to 1 needed"
    return (
        f'<p class="contrast" data-contrast="{ratio:.2f}" '
        f'data-contrast-status="{status}" '
        f'data-foreground="{pair["foreground"]}" '
        f'data-background="{pair["background"]}">'
        f'Icon against background <b>{ratio:.2f} to 1</b> '
        f'<span class="verdict">{status}</span> '
        f'<span class="floor">({floor})</span></p>')


def _word_half(theme, pair, entries, columns):
    head = "".join(f"<span>{_column_label(size, scale)}</span>"
                   for size, scale in columns)
    rows = []
    for entry in entries:
        cells = "".join(_icon_svg(entry, size, scale)
                        for size, scale in columns)
        rows.append(f'<li class="row"><span class="word">{html.escape(entry["word"])}'
                    f"</span>{cells}</li>")
    return (f'<section class="half" data-theme="{theme}">'
            f'<h2>{theme.capitalize()}</h2>'
            f'<div class="head"><span></span>{head}</div>'
            f'<ul class="rows">{"".join(rows)}</ul>'
            f"{_contrast_line(pair)}</section>")


def _guess_half(theme, pair, entries, columns, shuffler):
    cards = [(entry, size, scale) for entry in entries
             for size, scale in columns]
    list_order = [entry["id"] for entry in entries]
    shuffler.shuffle(cards)
    for _ in range(100):
        if len(entries) < 2 or _first_seen(cards) != list_order:
            break
        shuffler.shuffle(cards)
    items = []
    for entry, size, scale in cards:
        items.append(
            '<li class="card">'
            f"{_icon_svg(entry, size, scale)}"
            f'<span class="size">{_column_label(size, scale)}</span>'
            f'<input type="text" autocomplete="off" spellcheck="false" '
            f'aria-label="Your guess" data-half="{theme}" '
            f'data-meaning="{_attribute(entry["id"])}" data-size="{size}" '
            f'data-scale="{scale}"/></li>')
    return (f'<section class="half" data-theme="{theme}">'
            f'<h2>{theme.capitalize()}</h2>'
            f'<ul class="cards">{"".join(items)}</ul>'
            f"{_contrast_line(pair)}</section>")


def _first_seen(cards):
    return list(dict.fromkeys(entry["id"] for entry, _, _ in cards))


def build_sheet(guess=False, sizes=None, colors=None):
    """The text of the icon sheet page: one self-contained HTML file."""
    shown_sizes, scales = _sheet_sizes(sizes)
    palette = _sheet_colors(colors)
    entries = [entry for entry in load(check_places=False)
               if entry.get("icon")]
    columns = [(size, scale) for size in shown_sizes for scale in scales]
    shuffler = random.Random()
    halves = []
    for theme in THEMES:
        if guess:
            halves.append(_guess_half(theme, palette[theme], entries,
                                      columns, shuffler))
        else:
            halves.append(_word_half(theme, palette[theme], entries, columns))
    styles = "".join(
        f'[data-theme="{theme}"]{{--fg:{palette[theme]["foreground"]};'
        f'--bg:{palette[theme]["background"]}}}' for theme in THEMES)
    if guess:
        title = "Compass icon guessing"
        intro = ("Type what each icon means. Each icon is drawn at the "
                 "size shown; nothing is named. Save when you are finished.")
    else:
        title = "Compass icons"
        intro = ("Every icon beside its word, at the sizes the places draw, "
                 "in a light and a dark half.")
    template = SHEET_TEMPLATE.read_text(encoding="utf-8").replace("\r\n", "\n")
    cell = max(size * scale for size, scale in columns) + CELL_PADDING
    fills = {"title": title, "intro": intro, "body": "".join(halves),
             "sprite": sprite(), "mode": "guess" if guess else "sheet",
             "colors": styles,
             "columns": f"--n:{len(columns)};--cell:{cell}px"}
    return _SLOT.sub(
        lambda found: fills[found.group(1) or found.group(2)], template)


SHEET_SCALES = (1, 2)
ANSWER_KEYS = ("meaning", "size", "scale", "guess")


def _answer_meaning(meaning):
    """Raise unless `meaning` names a meaning with an icon, the things a
    guess page draws."""
    entry = _meaning_table().get(meaning)
    if entry is None:
        raise ValueError(f"no meaning {meaning!r} in the icon list")
    if not entry.get("icon"):
        raise ValueError(f"meaning {meaning!r} has no icon, so no guess "
                         "page draws it")


def checked_answers(answers):
    """The answers as rows of meaning, size, scale, guess and, when given,
    theme. Raises ValueError or TypeError at the first answer that cannot be
    placed on a drawn icon, and for a sitting with no answer."""
    if not isinstance(answers, (list, tuple)) or not answers:
        raise ValueError("a sitting needs at least one answer")
    rows = []
    for answer in answers:
        if not isinstance(answer, dict):
            raise TypeError(f"an answer must be a mapping, not {answer!r}")
        for key in ANSWER_KEYS:
            if key not in answer:
                raise ValueError(f"answer {answer!r} has no {key}")
        if not isinstance(answer["meaning"], str) or not answer["meaning"]:
            raise ValueError(f"answer meaning must be text: {answer!r}")
        _answer_meaning(answer["meaning"])
        if _size_value(answer["size"]) > LARGEST_SHEET_SIZE:
            raise ValueError(f"answer size must be {LARGEST_SHEET_SIZE} or "
                             f"less: {answer!r}")
        if _size_value(answer["scale"]) not in SHEET_SCALES:
            raise ValueError(f"answer scale must be one of {SHEET_SCALES}: "
                             f"{answer!r}")
        if not isinstance(answer["guess"], str):
            raise ValueError(f"answer guess must be text: {answer!r}")
        row = {key: answer[key] for key in ANSWER_KEYS}
        if "theme" in answer:
            if answer["theme"] not in THEMES:
                raise ValueError(f"answer theme must be one of {THEMES}: "
                                 f"{answer!r}")
            row["theme"] = answer["theme"]
        rows.append(row)
    return rows


def save_guesses(folder, answers):
    """Write `answers` to a new file in `folder`, one file per sitting, and
    return its path. Each answer carries its meaning, size, scale and guess;
    nothing is written when one cannot be placed on a drawn icon."""
    rows = checked_answers(answers)
    moment = datetime.datetime.now(datetime.timezone.utc)
    text = json.dumps({"saved": moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
                       "answers": rows}, indent=2, ensure_ascii=False) + "\n"
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = moment.strftime("%Y%m%dT%H%M%S")
    for number in range(1, 10000):
        suffix = "" if number == 1 else f"-{number}"
        path = folder / f"icon-guesses-{stamp}{suffix}.json"
        try:
            with open(path, "x", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
        except FileExistsError:
            continue
        return str(path)
    raise OSError(f"{folder}: no free answers file name")


PROBE_CANDIDATES = (
    ("passed", "\u2713"),
    ("failed", "\u2717"),
    ("warning", "!"),
    ("info", "i"),
    ("warning sign", "\u26a0"),
    ("info sign", "\u2139"),
    ("heavy check", "\u2714"),
)


def is_utf8_terminal(stream):
    """True when `stream` is a terminal whose encoding is UTF-8. A stream that
    cannot answer (missing, a missing, uncallable or failing `isatty`, a
    closed handle, an absent or unreadable encoding) is not a terminal and
    answers False. An encoding counts as UTF-8 when the codec lookup resolves
    it to `utf-8`, so a byte-order-mark codec does not."""
    if stream is None:
        return False
    try:
        if not stream.isatty():
            return False
        encoding = stream.encoding
        if not isinstance(encoding, str):
            return False
        return codecs.lookup(encoding.strip()).name == "utf-8"
    except Exception:
        return False


def _mark_character(meaning, entry, key):
    text = entry.get(key) if isinstance(entry, dict) else None
    if not isinstance(text, str) or len(text) != 1:
        raise ValueError(f"meaning {meaning!r}: terminal {key} must be "
                         f"one character, not {text!r}")
    return text


def mark(meaning, stream):
    """The terminal character of `meaning` for a UTF-8 terminal `stream`, the
    plain fallback for any other stream. Each is exactly one character."""
    terminal = _icon_entry(meaning).get("terminal")
    if not terminal:
        raise LookupError(f"meaning {meaning!r} has no terminal character")
    key = "char" if is_utf8_terminal(stream) else "fallback"
    return _mark_character(meaning, terminal, key)


def probe_lines():
    """One line per candidate character: its name, then the character
    between two bars."""
    return [f"{name:<13}| {char} |" for name, char in PROBE_CANDIDATES]
