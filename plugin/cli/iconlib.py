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

`build_outputs` turns the icon folder into each place's format;
`write_outputs` and `stale_outputs` write them and compare them with what is
on disk. Outputs sit relative to the repository the CLI folder lives in: the
web sprite and json under `icons/build`, the Obsidian add-on's `main.js` (the
text between two marker lines) and the VS Code `media/icon.svg` and
`media/icons.js`. Source text is read with LF line endings, so an output does
not depend on how the checkout stores its files.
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


def icon_id(icon_file):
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
    return _read_lf(LICENCE_FILE).strip()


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


def _sprite(notice, drawings):
    lines = [f"<!--\n{_xml_comment_text(notice)}\n-->",
             '<svg xmlns="http://www.w3.org/2000/svg" width="0" height="0" '
             'aria-hidden="true" focusable="false">']
    for name, shapes in drawings:
        lines.append(
            f'  <symbol id="{name}" viewBox="0 0 24 24" fill="none" '
            'stroke="currentColor" stroke-width="2" stroke-linecap="round" '
            'stroke-linejoin="round">')
        lines += [f"    {_shape_markup(tag, attributes)}"
                  for tag, attributes in shapes]
        lines.append("  </symbol>")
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


def _put_region(current, region):
    """`current` (the add-on's text) with the generated region replaced, or
    inserted after the line that requires obsidian; the file's line endings
    are kept."""
    eol = "\r\n" if "\r\n" in current else "\n"
    region = region.replace("\n", eol)
    begins = current.count(REGION_BEGIN)
    if begins > 1 or current.count(REGION_END) != begins:
        raise IconBuildError(
            f"{OBSIDIAN_MAIN.name}: the icon region markers are not one "
            "begin line and one end line")
    if begins:
        start = current.index(REGION_BEGIN)
        end = current.index(REGION_END) + len(REGION_END)
        if end < start:
            raise IconBuildError(
                f"{OBSIDIAN_MAIN.name}: the icon region ends before it "
                "begins")
        return current[:start] + region + current[end:]
    match = _OBSIDIAN_REQUIRE.search(current)
    if not match:
        raise IconBuildError(
            f"{OBSIDIAN_MAIN.name}: no `require(\"obsidian\")` line to "
            "place the icon region after")
    return current[:match.end()] + eol + region + eol + current[match.end():]


def check_folder(folder=None):
    """Every failure of every SVG in the icon folder as `FAIL file: why`."""
    svg_dir = Path(folder) if folder else ICONS_DIR / SVG_FOLDER
    failures = []
    for path in sorted(svg_dir.glob("*.svg")):
        failures += [f"FAIL {SVG_FOLDER}/{path.name}: {problem}"
                     for problem in check_svg(path)]
    return failures


def build_outputs(list_path=None):
    """{output path: bytes} for every built file. Raises IconListError or
    IconBuildError; nothing is written."""
    entries = load(list_path)
    svg_dir = (Path(list_path).parent if list_path else ICONS_DIR) / SVG_FOLDER
    notice = _notice()
    files = _icon_files(entries)
    drawings = [(icon_id(icon), _read_shapes(svg_dir / icon))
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


def write_outputs(outputs):
    """Write each output that differs; returns the paths written."""
    written = stale_outputs(outputs)
    for path in written:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(outputs[path])
    return written


def output_name(path):
    """An output path as written in reports: relative to the repository."""
    try:
        return Path(path).relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return str(path)
