"""The icon meaning list and the SVG template every icon file is held to.

`meanings.yaml` names each meaning Compass shows with its word, its icon
file, the places it shows (file and line) and its terminal character. The
file is a top-level `meanings:` list; each entry is a `- id:` row followed
by `key: value` lines indented under it. A value is `null`, a double-quoted
string, a list of double-quoted strings in square brackets, or a flat
`{key: "value"}` map. Icon files sit in an `svg` folder beside the list.

`load` reads the list and refuses a meaning without a word, a repeated id,
an icon file that is not on disk and two meanings that share a word; every
refusal names the offending id, word or file. `check_svg` holds one icon
file to the exact template of a 24 px Lucide drawing.
"""

import json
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
            value = json.loads(text)
        except ValueError:
            raise IconListError(
                f"line {line_number}: unreadable list {text}") from None
        return value
    if text.startswith("{") and text.endswith("}"):
        pairs = re.findall(r'(\w+):\s*("(?:[^"\\]|\\.)*")', text[1:-1])
        return {key: json.loads(value) for key, value in pairs}
    raise IconListError(f"line {line_number}: unreadable value {text}")


def parse_list(text):
    """The entries of a meaning list as dicts, in file order."""
    entries = []
    current = None
    in_list = False
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            in_list = line.strip() == "meanings:"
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
        if not separator:
            raise IconListError(f"line {number}: expected `key: value`")
        current[key.strip()] = _parse_value(raw, number)
    return entries


def load(path=None, check_files=True):
    """Load and validate the meaning list at `path` (default: the shipped
    list). `check_files=False` skips the icon-file existence check."""
    list_path = Path(path) if path is not None else DEFAULT_LIST
    try:
        text = list_path.read_text(encoding="utf-8")
    except OSError as error:
        raise IconListError(f"{list_path}: cannot read the list ({error})")
    entries = parse_list(text)
    svg_dir = list_path.parent / SVG_FOLDER
    seen_ids = {}
    seen_words = {}
    for index, entry in enumerate(entries, start=1):
        entry_id = entry.get("id")
        if not isinstance(entry_id, str) or not entry_id.strip():
            raise IconListError(f"{list_path}: entry {index} has no id")
        if entry_id in seen_ids:
            raise IconListError(f"duplicate id: {entry_id}")
        seen_ids[entry_id] = entry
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
        if check_files and icon is not None and not (svg_dir / icon).is_file():
            raise IconListError(
                f"meaning {entry_id}: icon file not found: {icon} "
                f"(looked in {svg_dir})")
    return entries


def _paint_problem(attributes):
    for name in PAINT_ATTRIBUTES:
        if name in attributes and attributes[name] not in PAINT_VALUES:
            return f"{name}=\"{attributes[name]}\" is not currentColor or none"
    return None


def check_svg(path):
    """The list of ways the file at `path` departs from the template; empty
    when it passes."""
    try:
        root = ElementTree.parse(path).getroot()
    except (OSError, ElementTree.ParseError, ValueError) as error:
        return [f"cannot be read as SVG ({error})"]
    problems = []
    if root.tag != f"{{{SVG_NAMESPACE}}}svg":
        return ["root element is not an svg in the SVG namespace"]
    for name, expected in ROOT_ATTRIBUTES.items():
        if root.get(name) != expected:
            problems.append(
                f"root {name} is {root.get(name)!r}, expected {expected!r}")
    for name in root.attrib:
        if name not in ROOT_ATTRIBUTES:
            problems.append(f"root carries attribute {name}")
    if (root.text or "").strip():
        problems.append("root holds text")
    for child in root:
        tag = child.tag.rsplit("}", 1)[-1]
        if tag not in SHAPE_TAGS:
            problems.append(f"element <{tag}> is not an allowed shape")
            continue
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
    return problems
