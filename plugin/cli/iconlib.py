"""The icon meaning list and the SVG template every icon file is held to.

`meanings.yaml` names each meaning Compass shows with its word, its icon
file, the places it shows (file and line) and its terminal character. The
file is a top-level `meanings:` list; each entry is a `- id:` row followed
by `key: value` lines indented under it. A value is `null`, a double-quoted
string, a list of double-quoted strings in square brackets, or a flat
`{key: "value"}` map. Icon files sit in an `svg` folder beside the list.

The reader takes UTF-8 text (a leading byte-order mark is skipped) indented
with spaces; a tab indent, other bytes, a top-level line it does not know and
a repeated key are refused. `load` reads the list and refuses a field of the
wrong type, a meaning without a word, an id that repeats (letter case
ignored), an icon path that leaves the svg folder, an icon file that is not
on disk under exactly that spelling and two meanings that share a word; every
refusal names the offending id, word or file. `check_svg` holds one icon
file to the exact template of a 24 px Lucide drawing.
"""

import json
import os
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


def load(path=None, check_files=True):
    """Load and validate the meaning list at `path` (default: the shipped
    list). `check_files=False` skips the icon-file existence check."""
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
