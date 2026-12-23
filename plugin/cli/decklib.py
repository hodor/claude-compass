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

A page is self-contained except for the pictures and videos of
`BESIDE_LOADS`, which may name a file in the page's folder by a relative
address: the file exists, is one the review page route serves
(`reviewfiles.find`) and is of the media family the attribute shows.
"""

import copy
import html
import json
import os
import re
import subprocess
from collections import namedtuple
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

import cardsourcelib
import plainlib
import reviewfiles
import reviewlib

HEADLINE_WORD_LIMIT = 25
CARD_LIMIT = 12
CARD_LIMIT_ENV = "COMPASS_DECK_CARD_LIMIT"
CARD_WORD_LIMIT = 60
REVISION_BADGES = ("New since your last review", "Changed since your last review")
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
SENTENCE_BREAK = re.compile(r"(?<!\S)(\S*)[.!?]\s+(?=[A-Z])")
GUESS_IN_TEXT = plainlib.GUESS
INLINE_CODE = re.compile(r"`[^`]*`")
FENCE_LINE = re.compile(r"^[ \t>]*(`{3,}|~{3,})")
WAITING_LABEL = "Waiting on you"
WAITING_MEANING = "waiting on you"
QUESTION_CHOICES = ("Yes", "No", "Not sure")
GUESS_CHOICES = ("Right", "Wrong", "Not sure")
GUESS_RECOMMENDED = "Right"
# The value of a card's `ask_guesses` field that gives each marked guess of
# the card its own Right, Wrong, Not sure answer.
ASK_GUESSES = "yes"
ABOUT_NAME_LIMIT = 80
SELF_CONTAINED = ("data:", "blob:", "#", "about:")
# The addresses that may name a file beside the page, by tag and attribute (or
# the kind of a card's option), with the media family each one shows.
BESIDE_LOADS = {"img src": "image", "image href": "image",
                "image xlink:href": "image", "option picture": "image",
                "video poster": "image", "video src": "video",
                "source src": "video", "option video": "video"}
# What a browser drops from both ends of an address: the C0 controls and space.
ADDRESS_BLANKS = "".join(map(chr, range(33)))
# An address with a scheme or a host of its own.
OUTSIDE_ADDRESS = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*:|//|\\\\")
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input",
             "link", "meta", "param", "source", "track", "wbr"}
LABEL_TAGS = {"strong", "b", "h3", "h4", "h5", "h6", "dt", "summary", "label"}
SHAPE_TAGS = {"path", "rect", "circle", "ellipse", "line", "polyline",
              "polygon", "text", "image", "use", "foreignobject"}
DRAWN_TAGS = {"path", "rect", "circle", "ellipse", "line", "polyline",
              "polygon", "use"}
BLOCK_TAGS = {"div", "p", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5",
              "h6", "section", "article", "table", "tr", "td", "th", "br",
              "dt", "dd", "blockquote", "pre"}
SPACING_TAGS = {"br"}
# Limits on a card's picture. A text run is a label of at most
# LABEL_WORD_LIMIT words. The picture's words restate the card when they cover
# more than PICTURE_ECHO_LIMIT of the card's content words and at least
# PICTURE_ECHO_FLOOR words are shared. A picture draws at least
# PICTURE_MIN_SHAPES shapes of DRAWN_TAGS.
LABEL_WORD_LIMIT = 3
PICTURE_ECHO_LIMIT = 0.4
PICTURE_ECHO_FLOOR = 4
PICTURE_MIN_SHAPES = 3
STOPWORDS = frozenset("""
a about above after again all also am an and any are as at be because been
before being below between both but by can could did do does doing down during
each few for from further had has have having he her here hers him his how i
if in into is it its itself just may me might more most must my no nor not of
off on once only or other our ours out over own same shall she should so some
such than that the their theirs them then there these they this those through
to too under until up upon us very was we were what when where which while who
whom whose why will with would yes you your yours
""".split())
CONTENT_WORD = re.compile(r"[^\W_]+(?:['\u2019][^\W_]+)*")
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
    **{tag: ("background",) for tag in ("body", "table", "thead", "tbody",
                                        "tfoot", "tr", "td", "th")},
}
# SVG elements that write another address into the element they animate.
ANIMATION_TAGS = ("set", "animate")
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
    target = target.strip(ADDRESS_BLANKS)
    return target == "" or target.lower().startswith(SELF_CONTAINED)


def _strip_query(address):
    """A relative address without its query and fragment."""
    return re.split(r"[?#]", address, maxsplit=1)[0]


def _list_media_suffixes(family):
    return sorted(suffix for suffix, kind in reviewfiles.TYPES.items()
                  if kind.startswith(family + "/"))


def _has_media_type(path, family):
    return PurePosixPath(unquote(path)).suffix.lower() in _list_media_suffixes(family)


def _split_path(address):
    """The segments of a relative address as a browser asks for them: no
    query or fragment, and no `.` segment before the last, which stays because
    a browser reads it as a folder."""
    segments = _strip_query(address).split("/")
    return [part for part in segments[:-1] if unquote(part) != "."] + segments[-1:]


def _find_file_problem(folder, address, family):
    """Why a page in `folder` cannot show the file the relative address
    `address` names as `family` (`image` or `video`), or None when it can."""
    path = _strip_query(address)
    if path.startswith("/"):
        return "starts at a root; name the file from the page's folder"
    if "\\" in path or any(ord(c) < 32 for c in path):
        return "holds a backslash or a control character"
    parts = _split_path(address)
    if any(unquote(part) == ".." for part in parts):
        return "leaves the page's folder"
    if any(set(unquote(part)) & set("/\\:\0") for part in parts):
        return "holds an encoded separator or a colon"
    if not _has_media_type(parts[-1], family):
        return "is not of a %s type a review page loads (%s)" % (
            family, ", ".join(_list_media_suffixes(family)))
    if not os.path.isfile(folder.joinpath(*map(unquote, parts))):
        return "names no file in the page's folder"
    vault = next((p for p in (folder, *folder.parents)
                  if p.name == ".compass"), folder)
    served = reviewfiles.find(folder, reviewlib.review_dir(vault), parts)
    if served is None:
        return "names a file a review page is not served"
    if not _has_media_type(served.name, family):
        return "names a link to a file of another type"
    return None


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
        self.prose = []
        self.labels = []
        self.has_legend = False
        self.guesses = 0
        self.asks_guesses = attrs.get("data-ask-guesses") == ASK_GUESSES
        self.answers = {}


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


def _may_be_icon_mark(attrs, classes):
    """True for an `svg` shaped like a drawn icon of the icon set at its start
    tag: the class `icon`, hidden from assistive technology, with no id."""
    return ("icon" in classes and not (attrs.get("id") or "").strip()
            and (attrs.get("aria-hidden") or "").strip().lower() == "true")


def _is_icon_mark(picture):
    """True when a picture that may be an icon holds exactly what the page
    builder writes: one `use` pointing into the page's sprite, and at most a
    `title` or `desc` beside it. It decorates a word and is not a card's
    picture."""
    if not picture.icon_candidate:
        return False
    parts = [part for part in picture.inner if part[0] not in ("title", "desc")]
    return (len(parts) == 1 and parts[0][0] == "use"
            and parts[0][1].startswith("#"))


def _is_styled_away(attrs):
    """True when the element's own style or presentation attributes remove it
    from view (aria-hidden leaves it visible)."""
    return bool(HIDDEN_STYLE.search(attrs.get("style", ""))
                or (attrs.get("display") or "").strip().lower() == "none"
                or (attrs.get("visibility") or "").strip().lower()
                in ("hidden", "collapse"))


class _Picture:
    def __init__(self, tag, attrs, line):
        self.tag = tag
        self.id = (attrs.get("id") or "").strip()
        self.line = line
        self.labelled_by = (attrs.get("aria-labelledby") or "").split()
        self.named = bool((attrs.get("aria-label") or "").strip()
                          or (tag == "img" and (attrs.get("alt") or "").strip()))
        self.hidden = _is_hidden(attrs)
        self.icon_candidate = False
        self.inner = []
        self.shapes = 0
        self.drawn = 0
        self.runs = []
        src = (attrs.get("src") or "").strip(ADDRESS_BLANKS)
        inline = src.lower()
        self.has_image = (
            inline.startswith("data:image/png")
            and bool(inline.partition(",")[2].strip())
            if _is_inside_file(src) else
            not OUTSIDE_ADDRESS.match(src)
            and _has_media_type(_strip_query(src), "image"))

    @property
    def countable(self):
        if self.hidden:
            return False
        return self.shapes > 0 if self.tag == "svg" else self.has_image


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
        self.files = []
        self.bases = []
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
        self._guess = None
        self._answer = None
        self._run = []
        self._hidden = []
        self._text_depth = 0
        self._object_depth = 0
        self._skip_depth = 0

    # ----- tags

    def handle_starttag(self, tag, attrs):
        # A browser keeps the first of an attribute written twice.
        attrs = {k: (v if v is not None else "") for k, v in reversed(attrs)}
        line = self.getpos()[0]
        if tag in SPACING_TAGS:
            self.handle_data(" ")
        self._note_attributes(tag, attrs)
        self._note_id(tag, attrs)
        classes = attrs.get("class", "").split()

        if tag == "section" and "slide" in classes:
            self._slide = {"id": (attrs.get("data-slide-id") or "").strip()
                           or None, "line": line, "cards": [], "text": [],
                           "legend": False, "guesses": []}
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
        self._note_guess(tag, classes)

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
        if self._picture is not None:
            self._picture_text_start(tag, attrs)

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
        if tag == "base" and "href" in attrs:
            self.bases.append(attrs["href"])
        if tag in ANIMATION_TAGS:
            self._note_animation(tag, attrs)
        if "data-options" in attrs:
            self._note_options(attrs["data-options"])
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
            self.files.extend(inner.files)
            self.unresolved.update(inner.unresolved)
            self.path_texts.extend(inner.path_texts)

    def _note_animation(self, tag, attrs):
        """The addresses an animation of a `href` puts in place of the
        first."""
        if (attrs.get("attributename") or "").strip() not in ("href",
                                                            "xlink:href"):
            return
        for name in ("from", "to"):
            self._note_address(tag + " " + name, attrs.get(name, ""))
        for address in attrs.get("values", "").split(";"):
            self._note_address(tag + " values", address)

    def _note_options(self, listed):
        """The addresses of the picture and video options the review layer
        draws from a `data-options` list."""
        try:
            options = json.loads(listed)
        except ValueError:
            return
        for option in options if isinstance(options, list) else []:
            if (isinstance(option, dict)
                    and option.get("kind") in ("picture", "video")
                    and isinstance(option.get("src"), str)):
                self._note_address("option " + option["kind"], option["src"])

    def _picture_text_start(self, tag, attrs):
        """Track the words a picture shows. They sit in `text` elements and
        in `foreignObject` blocks; `title` and `desc` hold the accessible
        name. An element styled away takes its words out of the run."""
        if self._hidden:
            if tag == self._hidden[-1][0]:
                self._hidden[-1][1] += 1
        elif tag not in VOID_TAGS and _is_styled_away(attrs):
            self._hidden.append([tag, 1])
        if tag in ("title", "desc"):
            self._run.append(" ")
            self._skip_depth += 1
        elif tag in ("text", "foreignobject"):
            self._flush_run()
            if tag == "text":
                self._text_depth += 1
            else:
                self._object_depth += 1
        elif self._object_depth and tag in BLOCK_TAGS:
            self._flush_run()
        else:
            self._run.append(" ")

    def _picture_text_end(self, tag):
        if self._hidden and tag == self._hidden[-1][0]:
            self._hidden[-1][1] -= 1
            if not self._hidden[-1][1]:
                self._hidden.pop()
        if tag in ("title", "desc"):
            self._run.append(" ")
            self._skip_depth = max(self._skip_depth - 1, 0)
        elif tag == "text" and self._text_depth:
            self._text_depth -= 1
            self._flush_run()
        elif tag == "foreignobject" and self._object_depth:
            self._object_depth -= 1
            self._flush_run()
        elif self._object_depth and tag in BLOCK_TAGS:
            self._flush_run()
        else:
            self._run.append(" ")

    def _flush_run(self):
        words = " ".join("".join(self._run).split())
        self._run = []
        if words and self._picture is not None:
            self._picture.runs.append(words)

    def _end_picture(self):
        self._flush_run()
        self._text_depth = self._object_depth = self._skip_depth = 0
        self._hidden = []
        self._picture = None

    def _note_address(self, kind, address):
        if _is_inside_file(address):
            return
        address = address.strip(ADDRESS_BLANKS)
        if kind in BESIDE_LOADS and not OUTSIDE_ADDRESS.match(address):
            self.files.append((kind, address))
        else:
            self.loads.append((kind, address))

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
        self._note_answer(card, tag, attrs)
        if self._svg_depth and self._picture is not None:
            self._picture.inner.append((tag, (
                attrs.get("href") or attrs.get("xlink:href") or "").strip()))
        if tag == "svg":
            if self._svg_depth == 0:
                self._picture = _Picture("svg", attrs, line)
                self._picture.icon_candidate = _may_be_icon_mark(attrs, classes)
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
            if tag in DRAWN_TAGS:
                self._picture.drawn += 1

    def _note_answer(self, card, tag, attrs):
        """A `fieldset` with `data-answer-id` is one answer: its radio inputs
        are counted and its textarea is named when it carries an accessible
        name."""
        if tag == "fieldset" and (attrs.get("data-answer-id") or "").strip():
            self._answer = {"radios": 0, "areas": 0, "named": 0}
            card.answers[attrs["data-answer-id"].strip()] = self._answer
        elif self._answer is not None:
            if tag == "input" and attrs.get("type", "").lower() == "radio":
                self._answer["radios"] += 1
            elif tag == "textarea":
                self._answer["areas"] += 1
                if (attrs.get("aria-label") or "").strip() \
                        or (attrs.get("aria-labelledby") or "").strip():
                    self._answer["named"] += 1

    def _note_guess(self, tag, classes):
        """An element with the class `guess` holds one marked guess; its text
        is kept on the slide."""
        if self._guess is not None:
            if tag == self._guess["tag"]:
                self._guess["depth"] += 1
        elif "guess" in classes and self._slide is not None \
                and tag not in VOID_TAGS:
            self._guess = {"tag": tag, "depth": 1, "chunks": [],
                           "slide": self._slide}
            if self._card is not None:
                self._card.guesses += 1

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
        if self._picture is not None:
            self._picture_text_end(tag)
        if tag == "fieldset":
            self._answer = None
        if self._guess is not None and tag == self._guess["tag"]:
            self._guess["depth"] -= 1
            if self._guess["depth"] == 0:
                self._guess["slide"]["guesses"].append(
                    " ".join("".join(self._guess["chunks"]).split()))
                self._guess = None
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
                    if self._picture is not None and _is_icon_mark(
                            self._picture):
                        self._card.pictures.remove(self._picture)
                    self._end_picture()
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
            self._end_picture()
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
        if self._guess is not None:
            self._guess["chunks"].append(data)
        self.texts.append(data)
        self.path_texts.append(data)
        if self._slide is not None:
            self._slide["text"].append(data)
        if self._card is not None:
            self._card.text.append(data)
            if self._svg_depth == 0 and self._answer is None:
                self._card.prose.append(data)
        if (self._picture is not None and not self._skip_depth
                and not self._hidden
                and (self._text_depth or self._object_depth)):
            self._run.append(data)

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


def _check_loads(parser, problems, folder):
    """Every address the page loads is inside it, or a picture or video file
    in `folder`, the page's own."""
    for kind, address in dict.fromkeys(parser.files):
        why = _find_file_problem(folder, address, BESIDE_LOADS[kind])
        if why:
            problems.append("%s loads %s, which %s" % (kind, address, why))
    if parser.files:
        for address in parser.bases:
            problems.append("base href \"%s\" moves the page's files: a page "
                            "that names files beside it sets no base address"
                            % address)
    seen = set()
    for kind, target in parser.loads:
        if (kind, target) in seen:
            continue
        seen.add((kind, target))
        problems.append("%s loads %s from outside the file; a page opened "
                        "from disk cannot load it" % (kind, target))


def _check_local_paths(parser, problems):
    for path in _local_paths(parser.path_texts):
        problems.append("local absolute path in the page: %s" % path)


def find_named_files(markup, folder):
    """`(files, problems)` for what `markup` loads: the path under `folder`,
    the record's folder, of each picture or video file it names, and the
    problem lines the page check has for its loads. With `folder` None a
    named file is a problem, and `files` is empty when there is any
    problem."""
    parser = _PageParser()
    parser.feed(markup)
    parser.close()
    parser.finish()
    named = list(dict.fromkeys(parser.files))
    if folder is None and named:
        return [], ["%s loads %s, and no record folder is given" % load
                    for load in named]
    problems = []
    _check_loads(parser, problems,
                 None if folder is None else Path(folder).resolve())
    if problems:
        return [], problems
    return list(dict.fromkeys(Path(*map(unquote, _split_path(address)))
                              for _, address in named)), []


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


def _content_words(text):
    """The distinct words that carry meaning in the text: lower case, with
    punctuation, stopwords and numbers dropped and a plural `s` removed."""
    words = set()
    for word in CONTENT_WORD.findall(text.lower()):
        word = word.replace("\u2019", "'")
        if len(word) < 2 or word in STOPWORDS or any(c.isdigit() for c in word):
            continue
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        words.add(word)
    return words


def _word_count(run):
    """The words of a text run: tokens split at spaces and slashes that hold a
    letter or digit."""
    return sum(1 for token in re.split(r"[\s/]+", run)
               if any(c.isalnum() for c in token))


def _quoted(runs, limit=3):
    shown = ", ".join('"%s"' % (run if len(run) <= 40 else run[:37] + "...")
                      for run in runs[:limit])
    if len(runs) > limit:
        shown += " and %d more" % (len(runs) - limit)
    return shown


def _check_picture_draws(card, label, picture, problems):
    """A picture draws the idea: it holds shapes, its labels are short and its
    words are not the card's own words."""
    if picture.drawn < PICTURE_MIN_SHAPES:
        problems.append(
            "card %s: the picture at line %d draws %d shape%s besides its "
            "words; a picture needs at least %d (boxes, bars, circles, "
            "lines). Draw the idea as shapes instead of writing it"
            % (label, picture.line, picture.drawn,
               "" if picture.drawn == 1 else "s", PICTURE_MIN_SHAPES))
    long_runs = [run for run in picture.runs
                 if _word_count(run) > LABEL_WORD_LIMIT]
    if long_runs:
        problems.append(
            "card %s: the picture at line %d holds %d text%s of more than %d "
            "words (%s). A label in a picture is 1 to %d words; a sentence "
            "inside a picture is text, not a picture. Cut each to a label and "
            "draw the idea as shapes" % (
                label, picture.line, len(long_runs),
                "" if len(long_runs) == 1 else "s", LABEL_WORD_LIMIT,
                _quoted(long_runs), LABEL_WORD_LIMIT))
    card_words = _content_words(" ".join(card.prose))
    shared = _content_words(" ".join(picture.runs)) & card_words
    if (card_words and len(shared) >= PICTURE_ECHO_FLOOR
            and len(shared) / len(card_words) > PICTURE_ECHO_LIMIT):
        problems.append(
            "card %s: the picture at line %d restates the card's text: its "
            "words cover %d%% of the card's key words (the limit is %d%%). "
            "Show the idea as shapes, numbers or a flow, and keep the "
            "sentences in the card text" % (
                label, picture.line, round(100 * len(shared) / len(card_words)),
                round(100 * PICTURE_ECHO_LIMIT)))


def _card_words(card):
    """The words of a card below its headline: its text and its labelled
    parts. Words inside a picture, inside an answer widget and in the
    "New/Changed since your last review" badge the build adds are not
    counted."""
    text = "".join(card.prose)
    for badge in REVISION_BADGES:
        text = text.replace(badge, " ", 1)
    shown = len(text.split())
    waiting = sum(1 for label in card.labels if label == WAITING_LABEL.lower())
    shown -= waiting * len(WAITING_LABEL.split())
    return max(shown - len((card.headline or "").split()), 0)


def _card_limit():
    """The most cards a page may hold: `CARD_LIMIT`, or the whole number in
    the environment variable `COMPASS_DECK_CARD_LIMIT` when one is set (used
    by the id and speed stress tests that build pages of many cards)."""
    try:
        return max(int(os.environ.get(CARD_LIMIT_ENV, "")), 1)
    except ValueError:
        return CARD_LIMIT


def _check_card_size(parser, problems):
    limit = _card_limit()
    if len(parser.cards) > limit:
        problems.append("the page holds %d cards; the limit is %d. Make the "
                        "idea simpler, or split it into another review"
                        % (len(parser.cards), limit))
    for card in parser.cards:
        words = _card_words(card)
        if words > CARD_WORD_LIMIT:
            label = card.id or "at line %d" % card.line
            problems.append("card %s holds %d words below its headline; the "
                            "limit is %d. Make the idea simpler, or split it "
                            "into another card" % (label, words,
                                                   CARD_WORD_LIMIT))


def _check_cards(parser, problems):
    _check_card_size(parser, problems)
    for card in parser.cards:
        label = card.id or "at line %d" % card.line
        good = [p for p in card.pictures if p.countable]
        if not good:
            problems.append("card %s holds no picture (an inline svg, or an "
                            "img that names a picture file beside the page or "
                            "holds a data:image/png source)" % label)
        for picture in card.pictures:
            if not _is_named(parser, picture):
                problems.append("card %s: the %s at line %d has no accessible "
                                "name" % (label, picture.tag, picture.line))
            if picture.tag == "svg" and not picture.hidden:
                _check_picture_draws(card, label, picture, problems)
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


def _guess_answer_id(card_id, number):
    return "%s.g%d" % (card_id, number)


def _asks_guesses(card):
    return card.get("ask_guesses") == ASK_GUESSES


def _answer_ids(card):
    """The ids of the answers a card's page draws: the card's own id when it is
    a question or lists options, and one for each marked guess when the card
    asks about its guesses."""
    ids = [card["id"]] if card["part"] == "question" or card.get("options") else []
    if not _asks_guesses(card):
        return ids
    number = 0
    for item in card.get("text", []):
        for _ in _guesses_of(item):
            number += 1
            ids.append(_guess_answer_id(card["id"], number))
    return ids


def _check_answer_ids(cards):
    """Refuses a document in which two answers on the page share an id, since the
    review layer makes one widget for each id and would leave the second out."""
    seen = {}
    for card in cards:
        for answer_id in _answer_ids(card):
            if answer_id in seen:
                raise DeckError("card %s: the answer id %s is also used by "
                                "card %s" % (card["id"], answer_id, seen[answer_id]))
            seen[answer_id] = card["id"]


def _check_answers(parser, problems):
    """Every question card, and every marked guess of a card that asks about
    its guesses, has an answer: a `fieldset` with `data-answer-id` holding a
    textarea with an accessible name."""
    uses = {}
    for card in parser.cards:
        uses[card.id] = uses.get(card.id, 0) + 1
    for card in parser.cards:
        if not card.id or uses[card.id] > 1:
            continue
        wanted = [(card.id, "question card")] if card.part == "question" else []
        wanted += [(_guess_answer_id(card.id, number), "guess")
                   for number in range(1, card.guesses + 1)
                   if card.asks_guesses]
        for answer_id, what in wanted:
            answer = card.answers.get(answer_id)
            if answer is None or not answer["areas"]:
                problems.append("card %s: the %s %s has no answer field"
                                % (card.id, what, answer_id))
            elif answer["named"] < answer["areas"]:
                problems.append("card %s: the answer field of %s has no "
                                "accessible name" % (card.id, answer_id))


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


def _guess_is_marked(shown, first_text, marked):
    """True when the first slide shows the record line's sentences and holds,
    for each marker of the line outside code ticks, an element marked as an
    unchecked point carrying the point's words (a bare `[guess]` needs an
    element carrying only the "Waiting on you" label). The elements are used
    up only when every marker of the line has one."""
    shown = RECORD_LINE_MARKS.sub("", shown)
    spans = [m.span() for m in INLINE_CODE.finditer(shown)]
    found = [m for m in GUESS_IN_TEXT.finditer(shown)
             if not any(a <= m.start() < b for a, b in spans)]
    if not found:
        return False
    edges = [0] + [x for m in found for x in m.span()] + [len(shown)]
    for start, end in zip(edges[::2], edges[1::2]):
        piece = shown[start:end].strip()
        if piece and piece not in first_text:
            return False
    left = list(marked)
    for marker in found:
        words = " ".join((marker.group(1) or "").split()).lower()
        for held in left:
            text = held.lower()
            if (words and words in text) or (
                    not words and text == WAITING_LABEL.lower()):
                left.remove(held)
                break
        else:
            return False
    marked[:] = left
    return True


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
    marked = list(first["guesses"])
    fence = None
    for number, line in enumerate(lines, start=1):
        opened = FENCE_LINE.match(line)
        if opened:
            if fence is None:
                fence = opened.group(1)
            elif opened.group(1)[0] == fence[0] and len(
                    opened.group(1)) >= len(fence):
                fence = None
            continue
        if fence is not None:
            continue
        if not GUESS_IN_TEXT.search(INLINE_CODE.sub("", line)):
            continue
        shown = " ".join(line.split())
        if shown in first_text or _guess_is_marked(
                shown, first_text, marked):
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


def _collect_plain_warnings(parser):
    """Warnings about words the page shows without explaining them: each
    card's code names (a local path is a problem of its own and is left out),
    then capital-letter abbreviations anywhere on the page. A warning never
    fails a page."""
    warnings = []
    for card in parser.cards:
        label = card.id or "at line %d" % card.line
        shown = LOCAL_PATH.sub(" ", unquote(" ".join(card.prose)))
        warnings.extend(plainlib.list_code_name_warnings(
            label, " ".join(shown.split())))
    warnings.extend(plainlib.list_shorthand_warnings(
        " ".join(parser.texts), parser.abbr))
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
    _check_loads(parser, problems, page.resolve().parent)
    _check_local_paths(parser, problems)
    _check_ids(parser, problems)
    _check_cards(parser, problems)
    _check_answers(parser, problems)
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
        "warnings": (_unresolved_warnings(parser)
                     + _collect_plain_warnings(parser)),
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


# ----- building a page from a card list

PARTS = ("overview", "question", "finding", "constraint", "idea", "sources")
PART_RANK = {"overview": 0, "question": 1, "finding": 1, "constraint": 1,
             "idea": 2, "sources": 3}
PART_WORDS = {"overview": "Overview", "question": "Question",
              "finding": "Finding", "constraint": "Constraint",
              "idea": "Idea", "sources": "Sources"}
NOTE_ICON_MEANINGS = ("note", "good", "bad", "needs research", "resolved",
                      "minimize", "select", "current", "ready")
SINCE_TITLE = "Since your last review"
SINCE_PAGE_ID = "since-page"
TEMPLATE = Path(__file__).resolve().parent / "deck_template.html"
CARDS_BLOCK = re.compile(
    r'<script type="application/json" id="deck-cards">(.*?)</script>', re.S)
CARD_FILE_SUFFIX = ".cards.md"
FULL_COMMIT = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
ICON_MARKUP = (
    re.compile(r'<div class="sprite-sheet">.*?</div>', re.S),
    re.compile(r'<svg class="icon" aria-hidden="true" focusable="false">'
               r'<use href="#[^"]*"/></svg> '),
    re.compile(r' data-icons="[^"]*"'),
)
SLOT = re.compile(r"@@(\w+)@@")
PICTURE_START = re.compile(r"\s*<(?:svg|img)\b", re.I)
ICONS_BUILD_COMMAND = "compass icons build"
SYMBOL_ID = re.compile(r"<symbol\b[^>]*?\bid=\"([^\"]+)\"")
DECIDE_LABEL = "You decide"
DECIDE_PREFIX = re.compile(r"\s*you decide\b[\s,:;.-]*", re.I)
FORBIDDEN_PICTURE_TAGS = {"script", "iframe", "frame", "frameset", "object",
                          "embed", "applet", "foreignobject"}
FORBIDDEN_PICTURE_SCHEMES = ("javascript:", "vbscript:")


class DeckError(Exception):
    """A card list, record or page the builder cannot use; the message names it."""


def _run_git(cwd, args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        result = subprocess.run(
            ["git", "-c", "core.quotepath=off"] + args, cwd=str(cwd), env=env,
            capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.decode("utf-8", errors="replace")


def _project_root():
    chosen = os.environ.get("CLAUDE_PROJECT_DIR")
    if chosen:
        return Path(chosen)
    top = _run_git(Path.cwd(), ["rev-parse", "--show-toplevel"])
    if not (top and top.strip()):
        return Path.cwd()
    root = Path(top.strip())
    if root.name == ".compass":
        return root.parent
    return root


def _file_repo(root, relative):
    """The folder and name to give git for a file of the project: the file's
    own folder, so git answers from the repository holding the file, which is
    the project's or a vault repository nested in it."""
    path = Path(root) / relative
    return path.parent, "./" + path.name


def _record_path(root, record):
    path = Path(record)
    if path.is_absolute():
        try:
            path = path.resolve().relative_to(root.resolve())
        except ValueError:
            raise DeckError("record %s is outside the project" % path.name)
    if ".." in path.parts or path.suffix != ".md":
        raise DeckError("record %s is not a Markdown file inside the project"
                        % record)
    relative = path.as_posix()
    if not (root / relative).is_file():
        raise DeckError("record %s does not exist" % relative)
    return relative


def _record_commit(root, relative):
    folder, name = _file_repo(root, relative)
    dirty = _run_git(folder, ["status", "--porcelain", "--", name])
    if dirty is None:
        raise DeckError("record %s is not in a git repository" % relative)
    if dirty.strip():
        raise DeckError("record %s has changes that are not committed; "
                        "commit the record first" % relative)
    commit = (_run_git(folder, ["log", "-1", "--format=%H", "--", name])
              or "").strip()
    if not commit:
        raise DeckError("record %s is not committed" % relative)
    return commit


def _load_card_list(path):
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise DeckError("cannot read %s: %s" % (path, exc.strerror or exc))
    try:
        doc = json.loads(text)
    except ValueError as exc:
        raise DeckError("%s is not JSON: %s" % (Path(path).name, exc))
    if (not isinstance(doc, dict) or not isinstance(doc.get("record"), str)
            or not isinstance(doc.get("cards"), list)):
        raise DeckError("%s needs a \"record\" and a \"cards\" list"
                        % Path(path).name)
    return doc


class _InertScan(HTMLParser):
    """Finds what makes a picture run code: a script-like element, an event
    handler attribute, or a script address."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found = None

    def handle_starttag(self, tag, attrs):
        if self.found:
            return
        if tag in FORBIDDEN_PICTURE_TAGS:
            self.found = "a <%s> element" % tag
            return
        for name, value in attrs:
            plain = "".join(c for c in (value or "") if ord(c) > 32).lower()
            if name.startswith("on") or name == "srcdoc":
                self.found = "the attribute %s" % name
            elif any(scheme in plain for scheme in FORBIDDEN_PICTURE_SCHEMES):
                self.found = "a script address in %s" % name
            if self.found:
                return

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)


def _check_picture_inert(picture, where):
    scan = _InertScan()
    scan.feed(picture)
    scan.close()
    if scan.found:
        raise DeckError("%s: the picture holds %s; a picture is a drawing "
                        "and runs no code" % (where, scan.found))
    if "<!--" in re.sub(r"<!--.*?-->", "", picture, flags=re.S):
        raise DeckError("%s: the picture holds a comment that never closes, "
                        "which would hide the cards after it" % where)


def _check_card_shape(card, position):
    where = "card %d" % (position + 1)
    if not isinstance(card, dict):
        raise DeckError("%s is not an object" % where)
    if card.get("part") not in PARTS:
        raise DeckError("%s: part must be one of %s" % (where, ", ".join(PARTS)))
    if not isinstance(card.get("headline"), str) or not card["headline"].strip():
        raise DeckError("%s has no headline" % where)
    if "id" in card and not (isinstance(card["id"], str) and card["id"].strip()):
        raise DeckError("%s has an empty id" % where)
    picture = card.get("picture")
    if picture is not None and not (isinstance(picture, str) and (
            not picture.strip() or PICTURE_START.match(picture))):
        raise DeckError("%s: the picture is not an svg or an img" % where)
    if isinstance(picture, str):
        _check_picture_inert(picture, where)
    items = card.get("text", [])
    if not isinstance(items, list):
        raise DeckError("%s: text is not a list" % where)
    for item in items:
        if isinstance(item, str):
            continue
        if not (isinstance(item, dict) and isinstance(item.get("label"), str)
                and isinstance(item.get("text"), str)):
            raise DeckError("%s: a text item is not a string or a label with "
                            "text" % where)
    choices = card.get("choices")
    if choices is not None and not (
            isinstance(choices, list) and choices and all(
                isinstance(c, str) and c.strip() and len(c.split()) == 1
                for c in choices)):
        raise DeckError("%s: choices is not a list of one-word strings"
                        % where)
    options = card.get("options")
    if options is not None:
        _check_options(options, where)
        if choices is not None:
            raise DeckError("%s: a card lists choices or options, not both"
                            % where)
    sync = card.get("sync")
    if sync is not None:
        if sync is not True:
            raise DeckError("%s: sync is true or absent" % where)
        if sum(o["kind"] == "video" for o in options or []) < 2:
            raise DeckError("%s: sync needs at least two video options"
                            % where)
    recommended = card.get("recommended")
    if options is not None:
        offered = [o["id"] for o in options]
        if recommended is not None and recommended not in offered:
            raise DeckError("%s: recommended is not one of the card's "
                            "options" % where)
    elif recommended is not None and recommended not in (
            choices or QUESTION_CHOICES):
        raise DeckError("%s: recommended is not one of the card's choices"
                        % where)
    if not isinstance(card.get("lines", ""), str):
        raise DeckError("%s: lines is not a string" % where)
    if "ask_guesses" in card and card["ask_guesses"] not in (ASK_GUESSES, None):
        raise DeckError("%s: ask_guesses is \"%s\" or absent"
                        % (where, ASK_GUESSES))
    for source in card.get("sources", []) or []:
        href = source.get("href", "") if isinstance(source, dict) else ""
        if not (isinstance(source, dict) and isinstance(
                source.get("label"), str) and href.startswith("https://")):
            raise DeckError("%s: a source needs a label and an https address"
                            % where)


def read_stored_cards(page):
    """The card list of a page: the one in its card file when the file is
    beside it, else the one stored in the page. Raises OSError when the page
    is unreadable and DeckError when it holds no list."""
    page = Path(page)
    if page.name.endswith(CARD_FILE_SUFFIX):
        return _read_card_file(page)
    source = _card_file_beside(page)
    if source.is_file():
        return _read_card_file(source)
    text = page.read_bytes().decode("utf-8", errors="replace")
    stored = _stored_in(text, page.name)
    if isinstance(stored, dict) and "source" in stored:
        raise DeckError("%s is built from %s, which is missing"
                        % (page.name, source.name))
    return stored


def _stored_in(text, name):
    found = CARDS_BLOCK.search(text)
    if not found:
        raise DeckError("%s holds no card list; it was not built by "
                        "`compass deck build`" % name)
    try:
        return json.loads(found.group(1))
    except ValueError:
        raise DeckError("the card list in %s is not JSON" % name)


def _assign_ids(cards, known, live=None):
    """Give every card without an id a fresh one; return every id in use or
    retired. `live` holds the ids of the cards on the previous page (None when
    there is no previous page); a supplied id that is known but not live was
    held by a removed card and is refused."""
    seen = set()
    for card in cards:
        card_id = card.get("id")
        if card_id is None:
            continue
        if card_id in seen:
            raise DeckError("card id %s is used by more than one card" % card_id)
        if live is not None and card_id in known and card_id not in live:
            raise DeckError("card id %s was held by a card that was removed; "
                            "a retired id is never reused" % card_id)
        seen.add(card_id)
    used = set(known) | seen
    counter = 0
    for card in cards:
        if card.get("id") is not None:
            continue
        while True:
            counter += 1
            fresh = "c-%d" % counter
            if fresh not in used:
                break
        card["id"] = fresh
        used.add(fresh)
    return used


def _slide_id(card):
    return "slide-" + card["id"]


def _sprite_and_icons():
    """The sprite text, the ids it holds, a function naming a meaning's icon
    id, and a warning line or None. A meaning the icon list lacks or shows as
    its word alone has no icon id. The sprite is empty, with a warning, when
    `iconlib` cannot give a current built sprite."""
    def no_icons(warning=None):
        return "", set(), (lambda meaning: None), warning
    try:
        import iconlib
    except ImportError:
        return no_icons()
    make = getattr(iconlib, "sprite", None)
    if not callable(make):
        return no_icons()
    try:
        sprite = make()
    except (ValueError, OSError) as exc:
        reason = str(exc).strip() or type(exc).__name__
        if ICONS_BUILD_COMMAND not in reason:
            reason = "%s; run `%s`" % (reason, ICONS_BUILD_COMMAND)
        return no_icons("no icons on the page, words alone: " + reason)
    if not sprite or not sprite.strip():
        return no_icons()
    held = set(SYMBOL_ID.findall(sprite))

    def name(meaning):
        try:
            found = iconlib.icon_id(meaning.replace(" ", "-"))
        except (LookupError, ValueError, TypeError, AttributeError):
            return None
        return found if found in held else None
    return sprite.strip(), held, name, None


def _icon(name, meaning):
    found = name(meaning)
    if not found:
        return ""
    return ('<svg class="icon" aria-hidden="true" focusable="false">'
            '<use href="#%s"/></svg> ' % html.escape(found, quote=True))


RECORD_LINE_MARKS = re.compile(r"^[\s>]*(?:[-*+]\s+|\d+[.)]\s+)?")
WORD = re.compile(r"[a-z0-9]+")


def _clean_record_line(line):
    """A record line as prose: quote and list markers and code ticks gone,
    spaces joined, and each local path the page check refuses written as
    "(a local folder)", keeping the punctuation that followed it."""
    text = " ".join(RECORD_LINE_MARKS.sub("", line).replace("`", "").split())
    return LOCAL_PATH.sub(
        lambda m: "(a local folder)" + re.search(r"[.,;:!?]*$", m.group(0)).group(0),
        text)


def guess_record_line(record_lines, numbers, words):
    """The full record line a guess of `words` came from: the line among
    `numbers` (1-based) holding `[guess: words]`, else the line among them
    sharing the most words with the guess, else the first line of the whole
    record holding `[guess: words]`. None when no line qualifies."""
    tag = "[guess: %s]" % words.lower() if words else None
    pool = [n for n in numbers or [] if 1 <= n <= len(record_lines)]
    if tag:
        for n in pool:
            if tag in " ".join(record_lines[n - 1].lower().split()):
                return _clean_record_line(record_lines[n - 1])
    wanted = set(WORD.findall(words.lower())) - {"guess"}
    best, best_score = None, 0
    for n in pool:
        have = set(WORD.findall(record_lines[n - 1].lower()))
        score = len(wanted & have)
        if score > best_score:
            best, best_score = n, score
    if best is not None and best_score >= max(1, len(wanted) // 3):
        return _clean_record_line(record_lines[best - 1])
    if tag:
        for line in record_lines:
            if tag in " ".join(line.lower().split()):
                return _clean_record_line(line)
    return None


def _render_record_line(line):
    """A record line as a reader sees it: each `[guess: words]` marker reads
    `(Waiting on you: words)`, a bare `[guess]` reads `(Waiting on you)`."""
    def show(found):
        words = " ".join((found.group(1) or "").split())
        return "(%s%s)" % (WAITING_LABEL, ": " + words if words else "")
    return GUESS_IN_TEXT.sub(show, line)


def _render_words(text, more=None, icon_name=None):
    """Escaped text; each `[guess: words]` of the record becomes its own marked
    element with the "waiting on you" icon (when `icon_name` names one), the
    words "Waiting on you" and the point's words. `more(words)` gives the full
    record line the point came from, carried in `data-more`."""
    out, last = [], 0
    icon = _icon(icon_name, WAITING_MEANING) if icon_name else ""
    for found in GUESS_IN_TEXT.finditer(text):
        out.append(html.escape(text[last:found.start()]))
        words = " ".join((found.group(1) or "").split())
        line = more(words) if more else None
        attr = ' data-more="%s"' % html.escape(line, quote=True) if line else ""
        out.append('<span class="guess"%s><strong>%s%s</strong>%s</span>' % (
            attr, icon, WAITING_LABEL,
            " " + html.escape(words) if words else ""))
        last = found.end()
    out.append(html.escape(text[last:]))
    return "".join(out)


def _choice_value(word, defaults):
    """The value a radio carries: a default's word lower-cased with a hyphen
    for its space, any other choice as listed."""
    return word.lower().replace(" ", "-") if word in defaults else word


OPTION_KINDS = ("picture", "text", "video")
OPTION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


def _check_options(options, where):
    """A card's options are a list of objects with an `id` (one word of
    letters, digits, `_`, `.` and `-`, each id once), a `kind` of picture, text
    or video, the `src` of a picture or a video or the `text` of a text, and an
    optional `label`; anything else raises DeckError."""
    if not (isinstance(options, list) and options):
        raise DeckError("%s: options is not a non-empty list" % where)
    seen = set()
    for option in options:
        if not (isinstance(option, dict) and option.get("kind") in OPTION_KINDS
                and isinstance(option.get("id"), str)
                and OPTION_ID.fullmatch(option["id"])):
            raise DeckError("%s: an option is not an object with an id and a "
                            "kind of picture, text or video" % where)
        held = "text" if option["kind"] == "text" else "src"
        if not (isinstance(option.get(held), str) and option[held].strip()):
            raise DeckError("%s: the %s option %s has no %s"
                            % (where, option["kind"], option["id"], held))
        if not set(option) <= {"id", "kind", "src", "text", "label"} or not all(
                isinstance(v, str) for v in option.values()):
            raise DeckError("%s: the option %s holds a field that is not "
                            "text" % (where, option["id"]))
        if option["id"] in seen:
            raise DeckError("%s: two options have the id %s"
                            % (where, option["id"]))
        seen.add(option["id"])


def _option_words(option):
    return option.get("label") or option.get("text") or option["id"]


def _render_options(card):
    """A card's choice between options: an answer whose radio values are the
    option ids. The `data-options` attribute holds the options for the review
    layer, which draws them with the choice widget; the radios and the text
    field are what a page without the layer shows. `data-sync` tells the layer
    to play the video options in step."""
    options = card["options"]
    return _render_answer(
        card["id"], card["headline"], "Pick one", [o["id"] for o in options],
        (), card.get("recommended"), options=options, sync=card.get("sync"))


def _render_answer(answer_id, about, legend, choices, defaults,
                   recommended=None, options=None, sync=None):
    """One answer: a group of radio choices and a text field, in a fieldset
    named by `data-answer-id`; `about` holds the words answered. The choice
    `recommended` is named by `data-recommended` as the radio's value."""
    shown = " ".join(about.split())
    name = html.escape("answer-" + answer_id, quote=True)
    words = {o["id"]: _option_words(o) for o in options or ()}
    radios = "".join(
        '<label class="choice"><input type="radio" name="%s" value="%s">'
        '<span>%s</span></label>' % (
            name, html.escape(_choice_value(word, defaults), quote=True),
            html.escape(words.get(word, word))) for word in choices)
    widget = (' data-widget="choice" data-options="%s"' % html.escape(
        json.dumps(options, ensure_ascii=False, separators=(",", ":")),
        quote=True) if options else "")
    if sync:
        widget += ' data-sync="yes"'
    wanted = (' data-recommended="%s"' % html.escape(
        _choice_value(recommended, defaults), quote=True)
        if recommended else "")
    return (
        '<fieldset class="answer" data-answer-id="%s" data-about="%s"%s%s>'
        '<legend>%s</legend><div class="choices">%s</div>'
        '<textarea name="%s-text" rows="3" aria-label="%s"></textarea>'
        '</fieldset>' % (
            html.escape(answer_id, quote=True),
            html.escape(shown, quote=True), wanted, widget,
            html.escape(legend),
            radios, name,
            html.escape("Your words on: " + shown[:ABOUT_NAME_LIMIT],
                        quote=True)))


def _guesses_of(item):
    """`[words]`, one entry for each `[guess]` marker of a text item: the
    guess's own words, else the item's text without its markers."""
    text = item["text"] if isinstance(item, dict) else item
    plain = " ".join(GUESS_IN_TEXT.sub(" ", text).split())
    return [" ".join((found.group(1) or "").split()) or plain
            for found in GUESS_IN_TEXT.finditer(text)]


def _text_pieces(item):
    """A text item cut after each `[guess]` marker, so each guess's answer
    sits right after the guess: the first piece keeps the item's label, and
    a blank tail after the last marker is dropped. An item with at most one
    marker stays whole."""
    text = item["text"] if isinstance(item, dict) else item
    ends = [found.end() for found in GUESS_IN_TEXT.finditer(text)]
    if len(ends) < 2:
        return [item]
    cuts = [0] + ends + ([len(text)] if text[ends[-1]:].strip() else [])
    pieces = [text[start:end].strip() for start, end in zip(cuts, cuts[1:])]
    if isinstance(item, dict):
        return [dict(item, text=pieces[0])] + pieces[1:]
    return pieces


def _render_text(item, more=None, icon_name=None):
    if isinstance(item, dict):
        return "<p><strong>%s</strong> %s</p>" % (
            html.escape(item["label"]),
            _render_words(item["text"], more, icon_name))
    return "<p>%s</p>" % _render_words(item, more, icon_name)


def _render_decide(headline):
    """The block of the first slide that holds the question the human
    decides."""
    if not DECIDE_PREFIX.match(headline):
        return ""
    question = DECIDE_PREFIX.sub("", headline, count=1).strip() or headline
    return ('<div class="decide"><span class="decide-label">%s</span> '
            '<span class="decide-question">%s</span></div>'
            % (DECIDE_LABEL, html.escape(question)))


def _render_card(card, stem, commit, mark, record_lines=(), icon_name=None):
    attrs = ['data-card-id="%s"' % html.escape(card["id"], quote=True),
             'data-part="%s"' % card["part"]]
    if card.get("lines"):
        attrs.append('data-src="%s"' % html.escape(
            "%s@%s:%s" % (stem, commit, card["lines"]), quote=True))
    if mark:
        attrs.append('data-mark="%s"' % mark)
    if _asks_guesses(card):
        attrs.append('data-ask-guesses="%s"' % ASK_GUESSES)
    parts = ["<article %s>" % " ".join(attrs),
             "<h2>%s</h2>" % html.escape(card["headline"])]
    if card.get("options"):
        parts.append(_render_options(card))
    elif card["part"] == "question":
        parts.append(_render_answer(
            card["id"], card["headline"], "Your answer",
            card.get("choices") or QUESTION_CHOICES, QUESTION_CHOICES,
            card.get("recommended")))
    if (card.get("picture") or "").strip():
        parts.append('<div class="picture">%s</div>' % card["picture"].strip())
    parts.append('<div class="body">')
    if mark:
        words = REVISION_BADGES[0] if mark == "new" else REVISION_BADGES[1]
        parts.append('<p class="mark">%s</p>' % words)
    try:
        numbers = parse_lines(card["lines"]) if card.get("lines") else None
    except ValueError:
        numbers = None

    def more(words):
        line = guess_record_line(record_lines, numbers, words)
        return _render_record_line(line) if line else None
    asks = _asks_guesses(card)
    guess_number = 0
    for item in card.get("text", []):
        guesses = _guesses_of(item) if asks else []
        pieces = _text_pieces(item) if asks else [item]
        for index, piece in enumerate(pieces):
            parts.append(_render_text(piece, more, icon_name))
            if index < len(guesses):
                guess_number += 1
                parts.append(_render_answer(
                    _guess_answer_id(card["id"], guess_number),
                    guesses[index], "Is this right?", GUESS_CHOICES,
                    GUESS_CHOICES, GUESS_RECOMMENDED))
    sources = card.get("sources") or []
    if sources:
        parts.append('<p class="src-title">Source</p><ul class="sources">')
        for source in sources:
            parts.append('<li><a href="%s" target="_blank" '
                         'rel="noopener noreferrer">%s</a></li>' % (
                             html.escape(source["href"], quote=True),
                             html.escape(source["label"])))
        parts.append("</ul>")
    parts.append("</div></article>")
    return "\n".join(parts)


def _order(cards):
    return sorted(cards, key=lambda card: PART_RANK[card["part"]])


def _words(text):
    return " ".join(text.split()) if isinstance(text, str) else text


def _normal_text(items):
    return [{"label": _words(i.get("label")), "text": _words(i.get("text"))}
            if isinstance(i, dict) else _words(i) for i in items or []
            if isinstance(i, (dict, str))]


class _PictureShape(HTMLParser):
    """Reduces a picture to its elements, their attributes in sorted order and
    its words with whitespace collapsed, so the layout of the markup does not
    count as a change."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.shape = []
        self._words = []

    def _flush(self):
        text = " ".join("".join(self._words).split())
        self._words = []
        if text:
            self.shape.append(("text", text))

    def handle_starttag(self, tag, attrs):
        self._flush()
        self.shape.append(("start", tag, tuple(sorted(
            (k, v if v is not None else "") for k, v in attrs))))

    def handle_endtag(self, tag):
        self._flush()
        self.shape.append(("end", tag))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID_TAGS:
            self.handle_endtag(tag)

    def handle_data(self, data):
        self._words.append(data)


def _picture_shape(picture):
    if not isinstance(picture, str):
        return picture
    reader = _PictureShape()
    reader.feed(picture)
    reader.close()
    reader._flush()
    return reader.shape


def _compare(old_cards, new_cards):
    old = {c["id"]: c for c in old_cards}
    new = {c["id"]: c for c in new_cards}
    changed = []
    for card_id, card in new.items():
        before = old.get(card_id)
        if before is None:
            continue
        picture = _picture_shape(before.get("picture")) != _picture_shape(
            card.get("picture"))
        if (picture
                or _words(before.get("headline")) != _words(card.get("headline"))
                or _normal_text(before.get("text")) != _normal_text(
                    card.get("text"))):
            changed.append((card, picture))
    return {
        "new": [c for i, c in new.items() if i not in old],
        "changed": [c for c, _ in changed],
        "picture": [c for c, picture in changed if picture],
        "removed": [c for i, c in old.items() if i not in new],
    }


SINCE_KINDS = (("New", "new"), ("Changed", "changed"), ("Removed", "removed"))


def _render_since(difference, commit, slide_of, slide_number):
    """The page shown before the slides on a revision: one row per new,
    changed or removed card, each with a tag in word and colour. A row of a
    card on the page links to its slide; a removed card shows its old
    headline only."""
    rows = []
    for tag, key in SINCE_KINDS:
        for card in difference[key]:
            headline = '<span class="since-head">%s</span>' % html.escape(
                card["headline"])
            tag_html = '<span class="since-tag">%s</span>' % tag
            if key != "removed" and card["id"] in slide_of:
                where = '<span class="since-num">Slide %d</span>' % (
                    slide_number[card["id"]])
                rows.append('<li class="since-row since-%s"><a href="#%s">%s%s%s'
                            '</a></li>' % (key, html.escape(
                                slide_of[card["id"]], quote=True),
                                           tag_html, where, headline))
            else:
                rows.append('<li class="since-row since-%s"><span class="since-'
                            'link">%s<span class="since-num"></span>%s</span>'
                            '</li>' % (key, tag_html, headline))
    counts = ", ".join("%d %s" % (len(difference[key]), tag.lower())
                       for tag, key in SINCE_KINDS)
    if not rows:
        rows.append('<li class="since-row">Nothing differs from your last '
                    'review.</li>')
    return "\n".join([
        '<div class="since-page" id="%s" role="region" '
        'aria-labelledby="since-title">' % SINCE_PAGE_ID,
        '<div class="since-panel">',
        '<h1 class="since-title" id="since-title">%s</h1>' % SINCE_TITLE,
        '<p class="doc-what">Compared with the page at commit %s: %s.</p>'
        % (html.escape(commit[:7]), counts),
        '<p class="since-go"><button type="button" id="since-start">'
        'Start at slide 1</button> <span class="since-keys">or press Enter;'
        ' a row opens its slide</span></p>',
        '<ul class="since-list">', "\n".join(rows), "</ul>",
        "</div>", "</div>"])


def _read_since_cards(root, page_relative, since):
    """The commit `since` names, as its full hash, and the cards of the page
    at that commit."""
    if not since.strip():
        raise DeckError("--since needs a commit, and it was empty")
    if since.startswith("-"):
        raise DeckError("--since takes a commit, not %s" % since)
    folder, name = _file_repo(root, page_relative)
    resolved = (_run_git(folder, ["rev-parse", "--verify", "--quiet",
                                  since + "^{commit}"]) or "").strip()
    if not resolved:
        raise DeckError("--since %s names no commit in this repository"
                        % since)
    text = _run_git(folder, ["show", "%s:%s" % (resolved, name)])
    if text is None:
        raise DeckError("no page %s at commit %s" % (page_relative, resolved))
    return resolved, _stored_in(
        text, "%s at %s" % (page_relative, resolved[:7])).get("cards", [])


def _json_block(doc):
    text = json.dumps(doc, indent=2, ensure_ascii=True)
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace(
        "&", "\\u0026")


def _trimmed(value):
    """A text without spaces around it or at the end of any of its lines, as
    an editor that trims line ends leaves it. Other values stay as they are."""
    if not isinstance(value, str):
        return value
    return "\n".join(line.rstrip() for line in value.split("\n")).strip()


def _trimmed_item(item):
    """A labelled text item, trimmed, with `label` before `text` and any other
    key after them."""
    if "label" not in item or "text" not in item:
        return item
    ordered = {"label": _trimmed(item["label"]), "text": _trimmed(item["text"])}
    ordered.update((k, v) for k, v in item.items() if k not in ordered)
    return ordered


def _trim_card(card):
    """Trim the words of a card: headline, text, labels, picture and the
    labels of its sources. A card that is not an object is left for the shape
    check."""
    if not isinstance(card, dict):
        return
    for key in ("headline", "picture"):
        if key in card:
            card[key] = _trimmed(card[key])
    if isinstance(card.get("text"), list):
        card["text"] = [
            _trimmed_item(item) if isinstance(item, dict) else _trimmed(item)
            for item in card["text"]]
    if isinstance(card.get("sources"), list):
        card["sources"] = [
            dict(source, label=_trimmed(source.get("label")))
            if isinstance(source, dict) and "label" in source else source
            for source in card["sources"]]


def _compose(doc, root, record, commit, record_lines, previous, since,
             rounds):
    """The page text and stored card list for a card list.

    `previous` is the card list stored in the page being replaced (None when
    there is none), `rounds` the number of rounds before this one, and `since`
    the commit of the last review or None. Returns `{"page", "stored",
    "cards", "since", "difference", "icon_warning"}`; raises DeckError for a
    card list the builder cannot use."""
    stem = Path(record).stem
    page_relative = record[:-3] + ".html"
    title = _trimmed(doc.get("title")) if isinstance(doc.get("title"), str) \
        and doc["title"].strip() else stem

    cards = copy.deepcopy(doc["cards"])
    for position, card in enumerate(cards):
        _trim_card(card)
        _check_card_shape(card, position)
        card.setdefault("text", [])
        if card.get("sources") is None:
            card["sources"] = []
        for key in ("picture", "choices", "options", "sync", "recommended",
                    "ask_guesses"):
            if key in card and card[key] is None:
                del card[key]
        card["sources"] = [
            {"label": s["label"], "href": s["href"]}
            if set(s) == {"label", "href"} else s for s in card["sources"]]
    known = list((previous or {}).get("used_ids", [])) + [
        c["id"] for c in (previous or {}).get("cards", []) if "id" in c]
    known += [i for i in doc.get("used_ids", []) if isinstance(i, str)]
    live = None if previous is None else {
        c["id"] for c in previous.get("cards", []) if "id" in c}
    used = _assign_ids(cards, known, live)
    _check_answer_ids(cards)

    difference = None
    if since is not None:
        since, earlier = _read_since_cards(root, page_relative, since)
        difference = _compare(earlier, cards)
    marks = {}
    if difference:
        marks = {c["id"]: "new" for c in difference["new"]}
        marks.update({c["id"]: "changed" for c in difference["changed"]})

    ordered = _order(cards)
    slide_of = {c["id"]: _slide_id(c) for c in ordered}
    slide_ids = list(slide_of.values())
    if len(set(slide_ids)) != len(slide_ids):
        raise DeckError("a card id makes a slide id that another slide holds")

    sprite, _, icon_name, icon_warning = _sprite_and_icons()
    slides, nav = [], []
    for card in ordered:
        slide = ['<section class="slide" data-slide-id="%s">'
                 % html.escape(slide_of[card["id"]], quote=True)]
        if card["part"] == "overview":
            slide.append('<p class="doc-title">%s</p>' % html.escape(title))
            slide.append(
                '<p class="doc-what">This page shows the record &quot;%s&quot; '
                'as one card for each point. Each card has its own picture; '
                'ideas and sources come last.</p>' % html.escape(title))
            decide = _render_decide(card["headline"])
            if decide:
                slide.append(decide)
        slide.append('<p class="kicker">%s%s</p>' % (
            _icon(icon_name, card["part"]), PART_WORDS[card["part"]]))
        slide.append(_render_card(card, stem, commit, marks.get(card["id"]),
                                  record_lines, icon_name))
        slide.append("</section>")
        slides.append("\n".join(slide))
        nav.append((slide_of[card["id"]], card["part"], card["headline"]))
    since_page = since_button = ""
    if difference is not None:
        slide_number = {c["id"]: n for n, c in enumerate(ordered, start=1)}
        since_page = _render_since(difference, since, slide_of, slide_number)
        since_button = ('<button type="button" id="deck-since">%sWhat changed'
                        '</button>' % _icon(icon_name, "changed"))

    nav_html = []
    for number, (slide_id, meaning, label) in enumerate(nav, start=1):
        nav_html.append(
            '<a href="#%s" aria-label="%d: %s">%s<span class="num">%d</span>'
            '<span class="nav-label"> %s</span></a>' % (
                html.escape(slide_id, quote=True), number,
                html.escape(label, quote=True), _icon(icon_name, meaning),
                number, html.escape(label)))

    stored = {"record": record, "title": title, "round": rounds + 1,
              "commit": commit, "used_ids": sorted(used)}
    if difference is not None:
        stored["since"] = since
    stored["cards"] = cards
    icons_attr = ""
    if sprite:
        mapping = {m: icon_name(m) for m in NOTE_ICON_MEANINGS
                   if icon_name(m)}
        icons_attr = ' data-icons="%s"' % html.escape(
            json.dumps(mapping), quote=True)
    values = {
        "TITLE": html.escape(title), "ICONS_ATTR": icons_attr,
        "SPRITE": sprite,
        "PREV": _icon(icon_name, "previous slide") + "Previous",
        "NEXT": _icon(icon_name, "next slide") + "Next",
        "NAV": "\n".join(nav_html), "SLIDES": "\n".join(slides),
        "SINCE": since_page, "SINCE_BUTTON": since_button,
        "CARDS_JSON": _json_block(dict(stored, source=_card_file_name(stem))),
    }
    template = TEMPLATE.read_text(encoding="utf-8")
    return {
        "page": SLOT.sub(lambda m: values.get(m.group(1), ""), template),
        "stored": stored, "cards": cards, "since": since,
        "difference": difference, "icon_warning": icon_warning,
    }


def _card_file_name(stem):
    return stem + CARD_FILE_SUFFIX


def _card_file_beside(page):
    page = Path(page)
    return page.with_name(_card_file_name(page.stem))


def _read_card_file(path):
    """The card list a card file holds. Raises OSError when the file cannot be
    read and DeckError when it is not a card file. Line endings written as
    CRLF read as LF."""
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise DeckError("%s is not UTF-8 text" % Path(path).name)
    try:
        return cardsourcelib.read_markdown(text.replace("\r\n", "\n"))
    except ValueError as exc:
        raise DeckError("%s is not a card file: %s" % (Path(path).name, exc))


def _render_card_file(stored, name):
    try:
        return cardsourcelib.render_markdown(stored)
    except ValueError as exc:
        raise DeckError("the cards cannot be written to %s: %s" % (name, exc))


def _verified_commit(root, record, commit, name):
    if not FULL_COMMIT.fullmatch(commit):
        raise DeckError("%s: commit %r is not a full commit hash"
                        % (name, commit))
    folder, _ = _file_repo(root, record)
    found = (_run_git(folder, ["rev-parse", "--verify", "--quiet",
                               commit + "^{commit}"]) or "").strip()
    if found != commit:
        raise DeckError("%s: commit %s is not in this repository"
                        % (name, commit))
    return commit


def _record_lines_at(root, commit, record):
    folder, name = _file_repo(root, record)
    text = _run_git(folder, ["show", "%s:%s" % (commit, name)])
    if text is None:
        raise DeckError("record %s does not exist at commit %s"
                        % (record, commit[:7]))
    return text.splitlines()


def build_page(cards_path, since=None):
    """Build the page for a card list beside its record and run the check.

    The input is a JSON card list or a `.cards.md` card file. A card file
    carries the round and the record commit its page is built with, and the
    `--since` commit when the page has the "Since your last review" slide; a
    JSON list takes the next round and the record's last commit. The page and the
    card file `<page stem>.cards.md` beside it are written only when the check
    finds no problem.

    Returns `{"page", "source", "cards", "round", "size", "since", "pictures",
    "problems", "warnings"}`. Raises DeckError for input the builder cannot
    use."""
    from_file = Path(cards_path).name.endswith(CARD_FILE_SUFFIX)
    try:
        doc = _read_card_file(cards_path) if from_file \
            else _load_card_list(cards_path)
    except OSError as exc:
        raise DeckError("cannot read %s: %s" % (cards_path,
                                                 exc.strerror or exc))
    root = _project_root()
    record = _record_path(root, doc["record"])
    page_relative = record[:-3] + ".html"
    page_file = root / page_relative

    previous = None
    if page_file.is_file():
        try:
            previous = _stored_in(
                page_file.read_bytes().decode("utf-8", errors="replace"),
                page_relative)
        except DeckError:
            if not from_file:
                raise
    if from_file:
        commit = _verified_commit(root, record, doc["commit"],
                                  Path(cards_path).name)
        record_lines = _record_lines_at(root, commit, record)
        rounds = doc["round"] - 1
        if since is None and "since" in doc:
            since = _verified_commit(root, record, doc["since"],
                                     Path(cards_path).name)
    else:
        commit = _record_commit(root, record)
        record_lines = (root / record).read_text(
            encoding="utf-8", errors="replace").splitlines()
        rounds = (previous or {}).get("round", 0)
        rounds = rounds if isinstance(rounds, int) else 0
    composed = _compose(doc, root, record, commit, record_lines, previous,
                        since, rounds)
    stored = composed["stored"]
    source_file = page_file.with_name(_card_file_name(page_file.stem))
    source_text = _render_card_file(stored, source_file.name)

    scratch = page_file.with_name(page_file.name + ".tmp")
    source_scratch = source_file.with_name(source_file.name + ".tmp")
    try:
        scratch.write_bytes(composed["page"].encode("utf-8"))
        report = check_page(scratch)
        if not report["problems"]:
            source_scratch.write_bytes(source_text.encode("utf-8"))
            import reviewserve  # loaded only by a build that has files to move
            for draft, target in ((source_scratch, source_file), (scratch, page_file)):
                reviewserve.retry_while_open(lambda: os.replace(draft, target))
    finally:
        for leftover in (scratch, source_scratch):
            if leftover.exists():
                leftover.unlink()
    difference = composed["difference"]
    icon_warning = composed["icon_warning"]
    return {
        "page": page_relative,
        "source": source_file.relative_to(root).as_posix(),
        "cards": len(composed["cards"]), "round": stored["round"],
        "size": report["size"], "problems": report["problems"],
        "warnings": report["warnings"] + (
            [icon_warning] if icon_warning else []),
        "commit": composed["since"],
        "since": None if difference is None else {
            k: len(difference[k]) for k in ("new", "changed", "removed")},
        "pictures": [] if difference is None else [
            (c["id"], c["headline"]) for c in difference["picture"]],
    }


def _root_of_page(page, record, name):
    """The project root, taken from where the page sits and the record path
    its card file names."""
    parts = Path(record).parts
    resolved = page.resolve()
    if (Path(record).is_absolute() or ".." in parts or not parts
            or len(resolved.parents) < len(parts)):
        raise DeckError("%s names the record %s, outside the project"
                        % (name, record))
    root = resolved.parents[len(parts) - 1]
    if (root / (record[:-3] + ".html")).resolve() != resolved:
        raise DeckError("%s names the record %s, which does not belong to "
                        "the page %s" % (name, record, page.name))
    return root


def _without_icons(text):
    """The page text without its sprite, its icon marks and its icon map: what
    the icons look like depends on the sprite built where the page was made,
    and the words and structure of the page do not."""
    for markup in ICON_MARKUP:
        text = markup.sub("", text)
    return text


def card_file_problems(page):
    """The problems a page has against its card file: the file is missing or
    malformed, or the page is not the page the file builds. A page whose
    stored list names no source has no card file and no problems. Raises
    OSError when the page cannot be read."""
    page = Path(page)
    raw_bytes = page.read_bytes()
    raw = raw_bytes.decode("utf-8", errors="replace")
    found = CARDS_BLOCK.search(raw)
    try:
        stored = json.loads(found.group(1)) if found else None
    except ValueError:
        stored = None
    if not isinstance(stored, dict) or "source" not in stored:
        return []
    source = _card_file_beside(page)
    name = source.name
    if not source.is_file():
        return ["the page is built from %s, which is missing; restore it "
                "from git or write it again" % name]
    try:
        doc = _read_card_file(source)
    except OSError as exc:
        return ["cannot read %s: %s" % (name, exc.strerror or exc)]
    except DeckError as exc:
        return [str(exc)]
    try:
        root = _root_of_page(page, doc["record"], name)
        record = _record_path(root, doc["record"])
        commit = _verified_commit(root, record, doc["commit"], name)
        since = (_verified_commit(root, record, doc["since"], name)
                 if "since" in doc else None)
        composed = _compose(doc, root, record, commit,
                            _record_lines_at(root, commit, record), None,
                            since, doc["round"] - 1)
    except DeckError as exc:
        return ["%s cannot build this page: %s" % (name, exc)]
    if _without_icons(composed["page"]) != _without_icons(
            raw.replace("\r\n", "\n")):
        return ["%s differs from the page %s builds (round %d); build it "
                "again with `compass deck build %s`, after copying any change "
                "made to the page into the card file"
                % (page.name, name, doc["round"], source.as_posix())]
    return []
