"""Review page checks: the rules a page beside a Markdown record must meet.

A page is one HTML file of slides (`section.slide` with `data-slide-id`),
each holding cards (`article` with `data-card-id`, `data-part` and a
`data-src` note naming the record lines it came from). `check_page` parses
the page and returns every problem line, every warning line and the page
size. A problem fails the page; a warning is for the agent's own pass.

The record is the Markdown file beside the page with the same stem. A card's
note reads `<stem>@<commit>:<lines>` where lines are `N`, `N-M` or a comma
list of those, and each line is read from `git show <commit>:<record>`, so
later edits to the record do not move the lines a page cites.

What a page loads is found through four tables: `LOAD_ATTRIBUTES` (tag and
attribute pairs that fetch an address), `CSS_ATTRIBUTES` (attributes holding
CSS), `CSS_LOADS` (CSS functions and rules that fetch an address) and
`SCRIPT_CALLS` (script calls that fetch an address). A new kind of load is
one more row in one of them.
"""

import json
import os
import re
import subprocess
from collections import namedtuple
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

HEADLINE_WORD_LIMIT = 25
MAX_RANGE = 100000
MAX_LINE_DIGITS = 9
MAX_LISTED_RANGES = 8
FINDING_PARTS = (
    ("what was done", "what was done"),
    ("what was found", "what was found"),
    ("why it matters", "why it matters to this project"),
)
PLAN_PARTS = ("problem", "model", "roles", "data-flow", "stages", "research",
              "you-decide")
SHORTHAND_ALLOWED = {
    "HTML", "CSS", "SVG", "PNG", "JSON", "URL", "ID", "OK", "API", "CLI",
    "PDF", "GIT", "JS",
}
ABBREVIATIONS = {"dr", "mr", "mrs", "ms", "prof", "sr", "jr", "st", "vs",
                 "e.g", "i.e", "cf", "fig", "approx"}

SOURCE_NOTE = re.compile(
    r"^(?P<stem>[^@:/\\]+)@(?P<commit>[0-9a-fA-F]{4,40}):"
    r"(?P<lines>\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*)$")
DATA_URI = re.compile(r"(?<!\w)data:[^\s\"'<>()]*", re.I)
PATH_TAIL = r"[^\s\"'<>)]+"
LOCAL_PATH = re.compile(
    r"file:/{2,3}" + PATH_TAIL
    + r"|(?<![A-Za-z0-9])[A-Za-z]:(?:\\\\|[\\/])(?![\\/])" + PATH_TAIL
    + r"|(?<![\w:/.\-])/(?:home|Users|root|tmp|var|etc|opt|mnt|usr|private|"
    r"Volumes)/" + PATH_TAIL
    + r"|(?<![\w:/.\-])/[A-Za-z]/(?:Users|Windows|ProgramData|Program Files|"
    r"Documents and Settings)/[^\s\"'<>)]*"
    + r"|(?<![\w\\:])\\\\[\w.$\-]+\\" + PATH_TAIL
    + r"|(?<![\w/.~\-])~/" + PATH_TAIL
    + r"|%(?:USERPROFILE|HOMEPATH|HOMEDRIVE|APPDATA|LOCALAPPDATA|TEMP|TMP)%"
    r"[^\s\"'<>)]*")
SHORTHAND = re.compile(r"(?<![\w-])(?:[A-Z]{1,3}\d{1,3}|[A-Z]{2,6})(?![\w-])")
SENTENCE_BREAK = re.compile(r"(?<!\S)(\S*)[.!?]\s+(?=[A-Z])")
SELF_CONTAINED = ("data:", "blob:", "#", "about:")
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input",
             "link", "meta", "param", "source", "track", "wbr"}
LABEL_TAGS = {"strong", "b", "h3", "h4", "h5", "h6", "dt", "summary", "label"}
SHAPE_TAGS = {"path", "rect", "circle", "ellipse", "line", "polyline",
              "polygon", "text", "image", "use", "foreignobject"}
SPACING_TAGS = {"br"}
ROW_GROUP_TAGS = ("thead", "tbody", "tfoot")

# Attributes that fetch an address when the page opens, by tag. "*" holds the
# attributes read on every tag except those in NOT_LOADING_TAGS.
LOAD_ATTRIBUTES = {
    "*": ("src", "srcset", "poster"),
    "object": ("data",),
    "link": ("href",),
    "base": ("href",),
    "use": ("href", "xlink:href"),
    "image": ("href", "xlink:href"),
    "feimage": ("href", "xlink:href"),
}
NOT_LOADING_TAGS = {"a"}
LIST_ATTRIBUTES = {"srcset"}
SRCSET_DESCRIPTOR = re.compile(r"[\d.]+[wx],?$")
# Attributes whose value is CSS or holds an address in `url(...)`.
CSS_ATTRIBUTES = ("style", "fill", "stroke", "filter", "mask", "clip-path",
                  "marker-start", "marker-mid", "marker-end")
# Attributes whose value is a page of its own.
DOCUMENT_ATTRIBUTES = {"iframe": "srcdoc"}
REFRESH_ADDRESS = re.compile(r"url\s*=\s*['\"]?([^'\";]*)", re.I)

CSS_COMMENT = re.compile(r"/\*.*?(?:\*/|\Z)", re.S)
CSS_STRING = re.compile(r"\"([^\"]*)\"|'([^']*)'")
CSS_URL_CALL = re.compile(r"url\([^()]*\)", re.I)
# CSS that fetches an address: (kind, pattern, whether the pattern captures a
# function's arguments whose strings are addresses). Otherwise the first
# captured group that matched is the address.
CSS_LOADS = (
    ("css url", re.compile(
        r"url\(\s*(?:\"([^\"]*)\"|'([^']*)'|([^()\"'\s]*))", re.I), False),
    ("css import", re.compile(
        r"@import\s+(?:\"([^\"]*)\"|'([^']*)')", re.I), False),
    ("css image-set", re.compile(
        r"(?<![\w-])(?:-webkit-)?image-set\("
        r"((?:[^()\"']|\"[^\"]*\"|'[^']*'|\([^()]*\))*)", re.I), True),
    ("css src", re.compile(
        r"(?<![\w-])src\(((?:[^()\"']|\"[^\"]*\"|'[^']*'|\([^()]*\))*)",
        re.I), True),
)

JS_TOKEN = re.compile(
    r"\"(?:[^\"\\\n]|\\.)*\"?|'(?:[^'\\\n]|\\.)*'?|`(?:[^`\\]|\\.)*`?"
    r"|/\*.*?(?:\*/|\Z)|//[^\n]*", re.S)
EXECUTABLE_SCRIPT_TYPES = {
    "", "module", "text/javascript", "application/javascript",
    "application/x-javascript", "text/ecmascript", "application/ecmascript",
    "text/jscript", "text/livescript", "text/x-javascript",
}
_QUOTED_ADDRESS = r"\s*(?:(?P<q>[\"'`])(?P<target>[^\"'`]*)(?P=q))"
# Script calls that fetch an address: (kind, the call up to its address,
# whether the address must be a literal). A call whose address is not a
# literal cannot be read by the checker and prints a warning.
SCRIPT_CALLS = tuple(
    (kind, re.compile(call + _QUOTED_ADDRESS + ("" if required else "?")),
     required)
    for kind, call, required in (
        ("fetch", r"\bfetch\s*\(", False),
        ("Request", r"\bnew\s+Request\s*\(", False),
        ("import()", r"\bimport\s*\(", False),
        ("importScripts", r"\bimportScripts\s*\(", False),
        ("Worker", r"\bnew\s+(?:Shared)?Worker\s*\(", False),
        ("WebSocket", r"\bnew\s+WebSocket\s*\(", False),
        ("EventSource", r"\bnew\s+EventSource\s*\(", False),
        ("sendBeacon", r"\bsendBeacon\s*\(", False),
        ("XMLHttpRequest.open",
         r"\.open\s*\(\s*[\"'](?i:get|post|put|delete|head|options|patch)"
         r"[\"']\s*,", False),
        ("serviceWorker.register", r"\bserviceWorker\s*\.\s*register\s*\(",
         False),
        ("src assignment", r"\.(?:src|srcset|poster)\s*=(?!=)", False),
        ("setAttribute",
         r"\.setAttribute\s*\(\s*[\"'](?:src|srcset|poster)[\"']\s*,", False),
        ("import from",
         r"\b(?:import|export)\b[^;\"'`]{0,400}?\bfrom\s*", True),
        ("import", r"\bimport\s*", True),
    ))

COLOUR_TOKEN = re.compile(
    r"#[0-9a-f]{3,8}(?![0-9a-z])|(?:rgb|hsl)a?\([^()]*\)"
    r"|(?<![\w#.\-])[a-z][a-z-]*", re.I)
NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)%?")
NON_COLOUR_WORDS = {
    "white", "transparent", "inherit", "initial", "unset", "revert",
    "revert-layer", "none", "currentcolor", "important", "repeat",
    "no-repeat", "repeat-x", "repeat-y", "space", "round", "fixed", "scroll",
    "local", "center", "top", "bottom", "left", "right", "cover", "contain",
    "auto", "border-box", "padding-box", "content-box", "text", "url",
}
BACKGROUND_PROPERTIES = ("background", "background-color")
SELECTOR = re.compile(r"^(?P<tag>[a-z][a-z0-9]*)?(?P<classes>(?:\.[\w-]+)*)$",
                      re.I)
HIDDEN_STYLE = re.compile(
    r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden"
    r"|(?:width|height)\s*:\s*0(?:px|%|em|rem)?\s*(?:;|$))", re.I)

_Cell = namedtuple("_Cell", "tag classes coloured")
_CSS_RULE = namedtuple("_CSS_RULE", "tag classes")


def _is_inside_file(target):
    target = target.strip()
    return target == "" or target.lower().startswith(SELF_CONTAINED)


def _strip_css_comments(css):
    return CSS_COMMENT.sub(" ", css)


def _strip_js_comments(body):
    return JS_TOKEN.sub(
        lambda m: m.group(0) if m.group(0)[:2] not in ("/*", "//") else " ",
        body)


def _addresses(name, value):
    if name in LIST_ATTRIBUTES:
        return [token.rstrip(",") for token in value.split()
                if not SRCSET_DESCRIPTOR.match(token) and token.rstrip(",")]
    return [value]


# ----- colour

def _channel(number):
    if number.endswith("%"):
        return float(number[:-1]) * 2.55
    return float(number)


def _alpha(number):
    if number.endswith("%"):
        return float(number[:-1]) / 100
    return float(number)


def _token_is_visible_colour(token):
    token = token.lower()
    if token.startswith("#"):
        digits = token[1:]
        if len(digits) in (3, 4):
            digits = "".join(c * 2 for c in digits)
        if len(digits) not in (6, 8):
            return False
        alpha = int(digits[6:8], 16) if len(digits) == 8 else 255
        return alpha > 0 and digits[:6] != "ffffff"
    if token.startswith(("rgb", "hsl")):
        numbers = NUMBER.findall(token[token.index("("):])
        if len(numbers) < 3:
            return True
        if len(numbers) > 3 and _alpha(numbers[3]) <= 0:
            return False
        if token.startswith("rgb"):
            return not all(_channel(n) >= 255 for n in numbers[:3])
        return float(numbers[2].rstrip("%")) < 100
    return token not in NON_COLOUR_WORDS


def _value_has_visible_colour(value):
    value = CSS_URL_CALL.sub(" ", value)
    return any(_token_is_visible_colour(token)
               for token in COLOUR_TOKEN.findall(value))


def _declares_background(declarations):
    for declaration in declarations.split(";"):
        name, _, value = declaration.partition(":")
        if (name.strip().lower() in BACKGROUND_PROPERTIES
                and _value_has_visible_colour(value)):
            return True
    return False


def _background_rules(css_blocks):
    """The simple selectors (a tag, classes, or both) of the page's own style
    sheets whose rule paints a background colour."""
    rules = []
    for css in css_blocks:
        for chunk in css.split("}"):
            before, brace, declarations = chunk.rpartition("{")
            if not brace or not _declares_background(declarations):
                continue
            for selector in re.split(r"[{;]", before)[-1].split(","):
                match = SELECTOR.match(selector.strip())
                if match and selector.strip():
                    rules.append(_CSS_RULE(
                        (match.group("tag") or "").lower(),
                        frozenset(match.group("classes").split(".")[1:])))
    return rules


def _cell_has_inline_colour(attrs):
    if _declares_background(attrs.get("style", "")):
        return True
    legacy = (attrs.get("bgcolor") or "").strip()
    if re.fullmatch(r"[0-9a-fA-F]{6}", legacy):
        legacy = "#" + legacy
    return bool(legacy) and _value_has_visible_colour(legacy)


# ----- parser objects

class _Card:
    def __init__(self, attrs, line):
        self.id = (attrs.get("data-card-id") or "").strip() or None
        self.part = attrs.get("data-part", "")
        self.src = attrs.get("data-src")
        self.line = line
        self.headline = None
        self.ids = []
        self.pictures = []
        self.unnamed_ids = []
        self.text = []
        self.labels = []
        self.has_legend = False


def _is_hidden(attrs):
    if "hidden" in attrs:
        return True
    if (attrs.get("aria-hidden") or "").strip().lower() == "true":
        return True
    if HIDDEN_STYLE.search(attrs.get("style", "")):
        return True
    for name in ("width", "height"):
        try:
            if float(attrs.get(name, "1").strip().rstrip("px") or "1") <= 0:
                return True
        except ValueError:
            continue
    return False


class _Picture:
    def __init__(self, tag, attrs, line):
        self.tag = tag
        self.id = (attrs.get("id") or "").strip()
        self.line = line
        self.labelled_by = (attrs.get("aria-labelledby") or "").split()
        self.named = bool((attrs.get("aria-label") or "").strip()
                          or (tag == "img" and (attrs.get("alt") or "").strip()))
        self.hidden = _is_hidden(attrs)
        self.shapes = 0
        src = (attrs.get("src") or "").strip().lower()
        self.has_png = (src.startswith("data:image/png")
                        and bool(src.partition(",")[2].strip()))

    @property
    def countable(self):
        if self.hidden:
            return False
        return self.shapes > 0 if self.tag == "svg" else self.has_png


class _Table:
    """A table's body cells. A row that holds a `td` counts only its `td`
    cells (its `th` cells head the row); a row of `th` cells alone counts
    them all; rows of a `thead` count none."""

    def __init__(self, line, card, slide):
        self.line = line
        self.card = card
        self.slide = slide
        self.cells = []
        self.row = []
        self.in_thead = False
        self.has_legend = False

    def add_cell(self, cell):
        if not self.in_thead:
            self.row.append(cell)

    def end_row(self):
        row, self.row = self.row, []
        data = [cell for cell in row if cell.tag == "td"]
        self.cells.extend(data or row)


class _PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.slides = []
        self.cards = []
        self.tables = []
        self.loads = []
        self.unresolved = {}
        self.path_texts = []
        self.texts = []
        self.style_blocks = []
        self.id_ranges = {}
        self.abbr = set()
        self.page_legend = False
        self._slide = None
        self._card = None
        self._svg_depth = 0
        self._picture = None
        self._raw = None
        self._raw_type = ""
        self._raw_chunks = []
        self._heading = None
        self._heading_chunks = []
        self._label = None
        self._label_chunks = []
        self._abbr_chunks = None
        self._title_chunks = None
        self._open_tables = []
        self._open_ids = []
        self._label_depth = 0

    # ----- tags

    def handle_starttag(self, tag, attrs):
        attrs = {k: (v if v is not None else "") for k, v in attrs}
        line = self.getpos()[0]
        if tag in SPACING_TAGS:
            self.handle_data(" ")
        self._note_attributes(tag, attrs)
        self._note_id(tag, attrs)
        classes = attrs.get("class", "").split()

        if tag == "section" and "slide" in classes:
            self._slide = {"id": (attrs.get("data-slide-id") or "").strip()
                           or None, "line": line, "cards": [], "text": [],
                           "legend": False}
            self.slides.append(self._slide)
        elif tag == "article":
            self._card = _Card(attrs, line)
            self.cards.append(self._card)
            if self._slide is not None:
                self._slide["cards"].append(self._card)
        elif self._card is not None:
            self._note_in_card(tag, attrs, classes, line)
        self._note_table(tag, attrs, classes, line)
        self._note_legend(attrs, classes)

        if tag in ("script", "style"):
            self._raw = tag
            self._raw_type = attrs.get("type", "")
            self._raw_chunks = []
        elif tag == "abbr" and attrs.get("title") is not None:
            self._abbr_chunks = []
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6") and self._card:
            if self._card.headline is None and self._heading is None:
                self._heading = tag
                self._heading_chunks = []
        if tag in LABEL_TAGS and self._card:
            self._label_depth += 1
            if self._label_depth == 1:
                self._label_chunks = []
                self._label = "card"
        if tag == "title" and self._svg_depth and self._picture is not None:
            self._title_chunks = []

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID_TAGS:
            self.handle_endtag(tag)

    def _note_attributes(self, tag, attrs):
        for value in attrs.values():
            self.path_texts.append(value)
        names = LOAD_ATTRIBUTES.get(tag, ())
        if tag not in NOT_LOADING_TAGS:
            names = names + LOAD_ATTRIBUTES["*"]
        for name in names:
            if name in attrs:
                for address in _addresses(name, attrs[name]):
                    self._note_address(tag + " " + name, address)
        for name in CSS_ATTRIBUTES:
            if name in attrs:
                self._note_css(_strip_css_comments(attrs[name]))
        if (tag == "meta"
                and attrs.get("http-equiv", "").strip().lower() == "refresh"):
            match = REFRESH_ADDRESS.search(attrs.get("content", ""))
            if match:
                self._note_address("meta refresh", match.group(1))
        document = DOCUMENT_ATTRIBUTES.get(tag)
        if document and document in attrs:
            inner = _PageParser()
            inner.feed(attrs[document])
            inner.close()
            inner.finish()
            self.loads.extend(inner.loads)
            self.unresolved.update(inner.unresolved)
            self.path_texts.extend(inner.path_texts)

    def _note_address(self, kind, address):
        if not _is_inside_file(address):
            self.loads.append((kind, address.strip()))

    def _note_id(self, tag, attrs):
        identifier = (attrs.get("id") or "").strip()
        if not identifier:
            return
        start = len(self.texts)
        if tag in VOID_TAGS:
            self.id_ranges.setdefault(identifier, (start, start))
        else:
            self._open_ids.append((tag, identifier, start))

    def _note_in_card(self, tag, attrs, classes, line):
        card = self._card
        identifier = (attrs.get("id") or "").strip()
        if identifier:
            card.ids.append(identifier)
        if tag == "svg":
            if self._svg_depth == 0:
                self._picture = _Picture("svg", attrs, line)
                card.pictures.append(self._picture)
            self._svg_depth += 1
        elif tag == "img":
            card.pictures.append(_Picture("img", attrs, line))
        elif self._svg_depth and ("node" in classes or "edge" in classes):
            if not identifier:
                card.unnamed_ids.append((("edge" if "edge" in classes
                                          else "node"), line))
        if (self._svg_depth and self._picture is not None
                and tag in SHAPE_TAGS):
            self._picture.shapes += 1

    def _note_legend(self, attrs, classes):
        if "legend" not in classes and "data-legend" not in attrs:
            return
        self.page_legend = True
        if self._slide is not None:
            self._slide["legend"] = True
        if self._card is not None:
            self._card.has_legend = True
        for table in self._open_tables:
            table.has_legend = True

    def _note_table(self, tag, attrs, classes, line):
        if tag == "table":
            table = _Table(line, self._card, self._slide)
            self.tables.append(table)
            self._open_tables.append(table)
            return
        if not self._open_tables:
            return
        table = self._open_tables[-1]
        if tag == "tr" or tag in ROW_GROUP_TAGS:
            table.end_row()
            if tag in ROW_GROUP_TAGS:
                table.in_thead = tag == "thead"
        elif tag in ("td", "th"):
            table.add_cell(_Cell(tag, frozenset(classes),
                                 _cell_has_inline_colour(attrs)))

    def handle_endtag(self, tag):
        self._close_id(tag)
        if tag in ("script", "style") and self._raw == tag:
            self._finish_raw(tag)
        elif tag == "abbr" and self._abbr_chunks is not None:
            self.abbr.add("".join(self._abbr_chunks).strip())
            self._abbr_chunks = None
        elif self._heading == tag:
            if self._card is not None:
                self._card.headline = " ".join(
                    "".join(self._heading_chunks).split())
            self._heading = None
        if self._open_tables:
            table = self._open_tables[-1]
            if tag == "table":
                table.end_row()
                self._open_tables.pop()
            elif tag == "tr" or tag in ROW_GROUP_TAGS:
                table.end_row()
                if tag == "thead":
                    table.in_thead = False
        if self._card is not None:
            if tag == "svg" and self._svg_depth:
                self._svg_depth -= 1
                if self._svg_depth == 0:
                    self._picture = None
            elif tag == "title" and self._title_chunks is not None:
                if "".join(self._title_chunks).strip() and self._picture:
                    self._picture.named = True
                self._title_chunks = None
            if tag in LABEL_TAGS and self._label_depth:
                self._label_depth -= 1
                if self._label_depth == 0 and self._label == "card":
                    self._card.labels.append(
                        " ".join("".join(self._label_chunks).split()).lower())
                    self._label = None
        if tag == "article":
            self._close_tables(card=self._card)
            self._card = None
            self._svg_depth = 0
            self._picture = None
            self._label_depth = 0
            if self._label == "card":
                self._label = None
        elif tag == "section" and self._slide is not None:
            self._close_tables(slide=self._slide)
            self._slide = None

    def _close_tables(self, card=None, slide=None):
        while self._open_tables:
            table = self._open_tables[-1]
            if (card is not None and table.card is not card) or (
                    slide is not None and table.slide is not slide):
                break
            table.end_row()
            self._open_tables.pop()

    def _close_id(self, tag):
        stack = self._open_ids
        for depth in range(1, min(len(stack), 32) + 1):
            if stack[-depth][0] == tag:
                end = len(self.texts)
                for _, identifier, start in stack[-depth:]:
                    self.id_ranges.setdefault(identifier, (start, end))
                del stack[-depth:]
                return

    def text_of(self, identifier):
        """The text inside the element with this id, or None when no
        element has it."""
        if identifier not in self.id_ranges:
            return None
        start, end = self.id_ranges[identifier]
        return " ".join(" ".join(self.texts[start:end]).split())

    def finish(self):
        """End what the markup left open: a script or style that never
        closed still runs, and a table row or element still open ends."""
        if self._raw:
            self._finish_raw(self._raw)
        for table in self._open_tables:
            table.end_row()
        self._open_tables = []
        end = len(self.texts)
        for _, identifier, start in self._open_ids:
            self.id_ranges.setdefault(identifier, (start, end))
        self._open_ids = []

    # ----- text

    def handle_data(self, data):
        if self._raw:
            self._raw_chunks.append(data)
            return
        if self._title_chunks is not None:
            self._title_chunks.append(data)
        if self._heading:
            self._heading_chunks.append(data)
        if self._abbr_chunks is not None:
            self._abbr_chunks.append(data)
        if self._label == "card":
            self._label_chunks.append(data)
        self.texts.append(data)
        self.path_texts.append(data)
        if self._slide is not None:
            self._slide["text"].append(data)
        if self._card is not None:
            self._card.text.append(data)

    def handle_comment(self, data):
        self.path_texts.append(data)

    def _finish_raw(self, tag):
        body = "".join(self._raw_chunks)
        self._raw = None
        self.path_texts.append(body)
        if tag == "style":
            css = _strip_css_comments(body)
            self.style_blocks.append(css)
            self._note_css(css)
        elif self._raw_type.strip().lower() in EXECUTABLE_SCRIPT_TYPES:
            self._note_script(_strip_js_comments(body))

    def _note_css(self, css):
        for kind, pattern, in_arguments in CSS_LOADS:
            for match in pattern.finditer(css):
                if in_arguments:
                    arguments = CSS_URL_CALL.sub(" ", match.group(1))
                    targets = [a or b for a, b in
                               CSS_STRING.findall(arguments)]
                else:
                    targets = [next((g for g in match.groups() if g), "")]
                for target in targets:
                    self._note_address(kind, target)

    def _note_script(self, body):
        for kind, pattern, _ in SCRIPT_CALLS:
            for match in pattern.finditer(body):
                target = match.group("target")
                if target is None:
                    self.unresolved[kind] = True
                else:
                    self._note_address("script " + kind, target)


# ----- the record at a commit

class _Records:
    """Record text read through `git show`, one read per commit and stem."""

    def __init__(self, directory):
        self.directory = directory
        self._cache = {}

    def lines(self, stem, commit):
        """The record's lines at the commit, or None when git has none."""
        key = (stem, commit.lower())
        if key not in self._cache:
            self._cache[key] = self._read(stem, commit)
        return self._cache[key]

    def _git(self, args, stdin=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        try:
            result = subprocess.run(
                ["git", "-c", "core.quotepath=off"] + args,
                cwd=str(self.directory), env=env, capture_output=True,
                input=stdin, timeout=60)
        except (OSError, subprocess.SubprocessError):
            return None
        if result.returncode != 0:
            return None
        return result.stdout

    def _full_commit(self, abbreviation):
        """The one commit whose id starts with the abbreviation, so a branch
        or tag of the same name cannot stand in for it."""
        listed = self._git(["rev-parse", "--disambiguate=" + abbreviation])
        if not listed or not listed.split():
            return None
        kinds = self._git(["cat-file", "--batch-check"], stdin=listed)
        commits = [line.split()[0] for line in
                   (kinds or b"").decode("ascii", "replace").splitlines()
                   if line.split()[1:2] == ["commit"]]
        return commits[0] if len(commits) == 1 else None

    def _read(self, stem, commit):
        full = self._full_commit(commit)
        if full is None:
            return None
        out = self._git(["show", "%s:./%s.md" % (full, stem)])
        if out is None:
            return None
        text = out.decode("utf-8", errors="replace")
        lines = [line.rstrip("\r") for line in text.split("\n")]
        if lines and lines[-1] == "":
            lines.pop()
        return lines


def parse_lines(spec):
    """The line numbers a note's list names, in order, from `6-8,10`; None
    when a range runs backwards or is too long."""
    numbers = []
    for part in spec.split(","):
        bounds = part.split("-")
        if any(len(n) > MAX_LINE_DIGITS for n in bounds):
            return None
        if len(bounds) == 2:
            low, high = (int(n) for n in bounds)
            if high < low or high - low > MAX_RANGE:
                return None
            numbers.extend(range(low, high + 1))
        else:
            numbers.append(int(part))
    return numbers


def _describe_lines(numbers):
    """`4, 7-9, 12`: the numbers as runs, with the tail counted when long."""
    runs = []
    for number in sorted(set(numbers)):
        if runs and number == runs[-1][1] + 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    shown = ", ".join(str(a) if a == b else "%d-%d" % (a, b)
                      for a, b in runs[:MAX_LISTED_RANGES])
    if len(runs) > MAX_LISTED_RANGES:
        shown += " and %d more runs" % (len(runs) - MAX_LISTED_RANGES)
    return shown


# ----- the checks

def _local_paths(texts):
    found = {}
    for text in texts:
        text = DATA_URI.sub(" ", text)
        variants = [text, unquote(text)] if "%" in text else [text]
        for variant in variants:
            for match in LOCAL_PATH.finditer(variant):
                found[match.group(0)] = True
    return list(found)


def _check_loads(parser, problems):
    seen = set()
    for kind, target in parser.loads:
        if (kind, target) in seen:
            continue
        seen.add((kind, target))
        problems.append("%s loads %s from outside the file; a page opened "
                        "from disk cannot load it" % (kind, target))
    for path in _local_paths(parser.path_texts):
        problems.append("local absolute path in the page: %s" % path)


def _unresolved_warnings(parser):
    return ["script %s takes an address the checker cannot read; make sure "
            "it loads only a data: or blob: address" % kind
            for kind in parser.unresolved]


def _check_ids(parser, problems):
    slide_ids = {}
    for slide in parser.slides:
        if not slide["id"]:
            problems.append("slide at line %d has no data-slide-id"
                            % slide["line"])
        else:
            slide_ids.setdefault(slide["id"], 0)
            slide_ids[slide["id"]] += 1
    for slide_id, count in slide_ids.items():
        if count > 1:
            problems.append("slide id %s is used %d times" % (slide_id, count))
    card_ids = {}
    for card in parser.cards:
        if not card.id:
            problems.append("card at line %d has no data-card-id" % card.line)
        else:
            card_ids.setdefault(card.id, 0)
            card_ids[card.id] += 1
    for card_id, count in card_ids.items():
        if count > 1:
            problems.append("card id %s is used %d times" % (card_id, count))
    for card in parser.cards:
        label = card.id or "at line %d" % card.line
        counts = {}
        for element_id in card.ids:
            counts[element_id] = counts.get(element_id, 0) + 1
        for element_id, count in counts.items():
            if count > 1:
                problems.append("card %s repeats the id %s %d times"
                                % (label, element_id, count))
        for picture in card.pictures:
            if not picture.id:
                problems.append("card %s: a picture at line %d has no id"
                                % (label, picture.line))
        for kind, line in card.unnamed_ids:
            problems.append("card %s: a diagram %s at line %d has no id"
                            % (label, kind, line))


def _is_named(parser, picture):
    if picture.named:
        return True
    return any(parser.text_of(identifier)
               for identifier in picture.labelled_by)


def _has_sentence_break(headline):
    return any(match.group(1).lower().strip("()\"'") not in ABBREVIATIONS
               for match in SENTENCE_BREAK.finditer(headline))


def _check_cards(parser, problems):
    for card in parser.cards:
        label = card.id or "at line %d" % card.line
        good = [p for p in card.pictures if p.countable]
        if not good:
            problems.append("card %s holds no picture (an inline svg or an "
                            "img with a data:image/png source)" % label)
        for picture in card.pictures:
            if not _is_named(parser, picture):
                problems.append("card %s: the %s at line %d has no accessible "
                                "name" % (label, picture.tag, picture.line))
        headline = card.headline
        if not headline:
            problems.append("card %s has no headline sentence" % label)
        else:
            words = len(headline.split())
            if words > HEADLINE_WORD_LIMIT:
                problems.append("card %s opens with %d words; the limit is %d"
                                % (label, words, HEADLINE_WORD_LIMIT))
            if _has_sentence_break(headline):
                problems.append("card %s opens with more than one sentence"
                                % label)
        if card.part == "finding":
            for key, shown in FINDING_PARTS:
                if not any(key in text for text in card.labels):
                    problems.append("finding card %s has no part labelled "
                                    "\"%s\"" % (label, shown))


def _check_tables(parser, problems):
    rules = _background_rules(parser.style_blocks)
    for table in parser.tables:
        if not table.cells:
            continue
        uncoloured = sum(
            1 for cell in table.cells
            if not (cell.coloured or any(
                rule.classes <= cell.classes
                and rule.tag in ("", cell.tag)
                and (rule.tag or rule.classes) for rule in rules)))
        if table.card is not None:
            where = "in card %s" % (table.card.id
                                    or "at line %d" % table.card.line)
        else:
            where = "outside any card"
        if uncoloured:
            problems.append("table at line %d %s: %d of %d body cells carry "
                            "no colour" % (table.line, where, uncoloured,
                                           len(table.cells)))
        elif not _table_has_legend(parser, table):
            problems.append("table at line %d %s has no legend"
                            % (table.line, where))


def _table_has_legend(parser, table):
    if table.has_legend:
        return True
    if table.card is not None:
        return table.card.has_legend
    if table.slide is not None:
        return table.slide["legend"]
    return parser.page_legend


def _check_order(parser, problems):
    cards = parser.cards
    for position, card in enumerate(cards):
        if card.part != "idea":
            continue
        for later in cards[position + 1:]:
            if later.part not in ("idea", "sources"):
                problems.append(
                    "idea card %s comes before %s card %s; ideas come after "
                    "every card except sources" % (
                        card.id or card.line, later.part or "a",
                        later.id or later.line))
                break


def _check_sources(parser, records, problems):
    """Check every card's note against the record at its commit."""
    for card in parser.cards:
        label = card.id or "at line %d" % card.line
        if card.src is None:
            problems.append("card %s names no source lines (data-src)" % label)
            continue
        match = SOURCE_NOTE.match(card.src.strip())
        if not match:
            problems.append("card %s: data-src \"%s\" is not "
                            "<record>@<commit>:<lines>" % (label, card.src))
            continue
        stem, commit = match.group("stem"), match.group("commit")
        lines = records.lines(stem, commit)
        if lines is None:
            problems.append("card %s: the record %s.md is not in commit %s"
                            % (label, stem, commit))
            continue
        numbers = parse_lines(match.group("lines"))
        if numbers is None:
            problems.append("card %s: data-src line range \"%s\" runs "
                            "backwards or too long" % (label, match.group("lines")))
            continue
        missing = [n for n in numbers if n < 1 or n > len(lines)]
        blank = [n for n in numbers
                 if 1 <= n <= len(lines) and not lines[n - 1].strip()]
        if missing:
            problems.append("card %s: record %s %s (the record has %d lines)"
                            % (label, "line" if len(missing) == 1 else "lines",
                               _describe_lines(missing) + (
                                   " does not exist" if len(missing) == 1
                                   else " do not exist"), len(lines)))
        if blank:
            problems.append("card %s: record %s %s %s" % (
                label, "line" if len(blank) == 1 else "lines",
                _describe_lines(blank), "is blank" if len(blank) == 1
                else "are blank"))


def _note_of(card):
    if card.src is None:
        return None
    return SOURCE_NOTE.match(card.src.strip())


def _check_overview(parser, records, problems):
    if not parser.slides:
        problems.append("the page has no slide")
        return
    first = parser.slides[0]
    first_text = " ".join(" ".join(first["text"]).split())
    if not re.search(r"you decide", first_text, re.I):
        problems.append("the first slide does not hold the \"You decide\" "
                        "question")
    note = None
    for card in first["cards"]:
        note = _note_of(card)
        if note:
            break
    if note is None:
        for card in parser.cards:
            note = _note_of(card)
            if note:
                break
    if note is None:
        return
    lines = records.lines(note.group("stem"), note.group("commit"))
    if lines is None:
        return
    for number, line in enumerate(lines, start=1):
        if "[guess" not in line:
            continue
        shown = " ".join(line.split())
        if shown in first_text:
            continue
        problems.append("the first slide does not show the guess on record "
                        "line %d: %s" % (number, shown))


def _check_sections(parser, records, problems):
    note = None
    for card in parser.cards:
        note = _note_of(card)
        if note:
            break
    if note is None:
        problems.append("--units sections: no card names a record")
        return
    lines = records.lines(note.group("stem"), note.group("commit"))
    if lines is None:
        problems.append("--units sections: the record is not at the named "
                        "commit")
        return
    cited = set()
    for card in parser.cards:
        card_note = _note_of(card)
        if card_note:
            cited.update(parse_lines(card_note.group("lines")) or [])
    card_text = " ".join(" ".join(" ".join(card.text) for card in
                                  parser.cards).split())
    for number, line in enumerate(lines, start=1):
        match = re.match(r"##\s+(.+?)\s*#*\s*$", line)
        if not match:
            continue
        title = match.group(1)
        named = re.search(r"(?<!\w)%s(?!\w)" % re.escape(title), card_text,
                          re.I)
        if number in cited or named:
            continue
        problems.append("section \"%s\" (record line %d) is named by no card"
                        % (title, number))


def _check_plan_parts(parser, problems):
    present = {card.part for card in parser.cards}
    for part in PLAN_PARTS:
        if part not in present:
            problems.append("the plan page has no card with data-part=\"%s\""
                            % part)


def _shorthand_warnings(parser):
    text = " ".join(parser.texts)
    warnings = []
    seen = set()
    for match in SHORTHAND.finditer(text):
        token = match.group(0)
        if token in seen or token in SHORTHAND_ALLOWED or token in parser.abbr:
            continue
        seen.add(token)
        escaped = re.escape(token)
        explained = re.search(
            r"%s\s*\(|\(\s*%s\s*\)|%s\s+(?:means|stands for|is short for"
            r"|is the)\b|%s\s*[:=]\s*\w" % ((escaped,) * 4), text)
        if not explained:
            warnings.append("shorthand \"%s\" has no explanation on the page"
                            % token)
    return warnings


def check_page(page, units=None):
    """Check a page; return `{"size", "slides", "cards", "problems",
    "warnings"}`. Raises FileNotFoundError when the page does not exist."""
    page = Path(page)
    raw = page.read_bytes()
    parser = _PageParser()
    parser.feed(raw.decode("utf-8", errors="replace"))
    parser.close()
    parser.finish()
    records = _Records(page.resolve().parent)
    problems = []
    _check_loads(parser, problems)
    _check_ids(parser, problems)
    _check_cards(parser, problems)
    _check_tables(parser, problems)
    _check_order(parser, problems)
    _check_sources(parser, records, problems)
    _check_overview(parser, records, problems)
    if units == "sections":
        _check_sections(parser, records, problems)
    elif units == "plan":
        _check_plan_parts(parser, problems)
    return {
        "size": len(raw),
        "slides": len(parser.slides),
        "cards": len(parser.cards),
        "problems": problems,
        "warnings": _unresolved_warnings(parser) + _shorthand_warnings(parser),
    }


def render_json(page, report):
    document = dict(report)
    document["page"] = str(page)
    document["ok"] = not report["problems"]
    return json.dumps(document, indent=2)


def unreadable_report(message):
    """The report for a page that could not be read."""
    return {"size": 0, "slides": 0, "cards": 0, "problems": [message],
            "warnings": []}
