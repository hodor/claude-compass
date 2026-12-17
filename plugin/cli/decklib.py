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
"""

import json
import os
import re
import subprocess
from html.parser import HTMLParser
from pathlib import Path

HEADLINE_WORD_LIMIT = 25
MAX_RANGE = 100000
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

SOURCE_NOTE = re.compile(
    r"^(?P<stem>[^@:/\\]+)@(?P<commit>[0-9a-fA-F]{4,40}):"
    r"(?P<lines>\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*)$")
LOCAL_PATH = re.compile(
    r"(?<![A-Za-z0-9])[A-Za-z]:(?:\\\\|[\\/])(?![\\/])[^\s\"'<>)]+"
    r"|(?<![\w:/.\-])/(?:home|Users|root|tmp|var|etc|opt|mnt|usr|private|"
    r"Volumes)/[^\s\"'<>)]+")
CSS_URL = re.compile(r"url\(\s*([\"']?)([^)\"']*)\1\s*\)", re.I)
CSS_IMPORT = re.compile(r"@import\s+([\"'])([^\"']+)\1", re.I)
SCRIPT_LOADS = [
    re.compile(r"\bfetch\s*\(\s*([\"'`])([^\"'`]+)\1"),
    re.compile(r"\bimport\s*\(\s*([\"'`])([^\"'`]+)\1"),
    re.compile(r"\bimport\s+(?:[\w*${},\s]+?\s+from\s+)?([\"'])([^\"']+)\1"),
    re.compile(r"\bimportScripts\s*\(\s*([\"'])([^\"']+)\1"),
    re.compile(r"\bnew\s+(?:Shared)?Worker\s*\(\s*([\"'])([^\"']+)\1"),
    re.compile(r"\.open\s*\(\s*[\"'][A-Za-z]+[\"']\s*,\s*([\"'])([^\"']+)\1"),
]
SHORTHAND = re.compile(r"(?<![\w-])(?:[A-Z]{1,3}\d{1,3}|[A-Z]{2,6})(?![\w-])")
SENTENCE_BREAK = re.compile(r"[.!?]\s+[A-Z]")
SELF_CONTAINED = ("data:", "blob:", "#", "about:")
LOADING_ATTRS = ("src", "srcset", "data", "poster")
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input",
             "link", "meta", "param", "source", "track", "wbr"}
LABEL_TAGS = {"strong", "b", "h3", "h4", "h5", "h6", "dt", "summary", "label"}
COLOUR_STYLE = re.compile(
    r"(?:^|;)\s*(?:background(?:-color)?|color)\s*:\s*(?!\s*(?:transparent|"
    r"inherit|initial|unset|none)\b)[^;\s]", re.I)


def _is_inside_file(target):
    target = target.strip()
    return target == "" or target.lower().startswith(SELF_CONTAINED)


class _Card:
    def __init__(self, attrs, line):
        self.id = attrs.get("data-card-id")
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
        self.tables = []


class _Picture:
    def __init__(self, tag, attrs, line):
        self.tag = tag
        self.id = attrs.get("id")
        self.line = line
        self.named = bool((attrs.get("aria-label") or "").strip()
                          or (attrs.get("aria-labelledby") or "").strip()
                          or (tag == "img" and (attrs.get("alt") or "").strip()))
        src = (attrs.get("src") or "").strip().lower()
        self.countable = tag == "svg" or src.startswith("data:image/png")


class _Table:
    def __init__(self, line):
        self.line = line
        self.cells = 0
        self.uncoloured = 0
        self.has_legend = False


class _PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.slides = []
        self.cards = []
        self.loads = []
        self.path_texts = []
        self.texts = []
        self.abbr = set()
        self._slide = None
        self._card = None
        self._svg_depth = 0
        self._picture = None
        self._raw = None
        self._raw_chunks = []
        self._heading = None
        self._heading_chunks = []
        self._label = None
        self._label_chunks = []
        self._abbr_chunks = None
        self._title_chunks = None
        self._table = None
        self._in_thead = 0
        self._label_depth = 0

    # ----- tags

    def handle_starttag(self, tag, attrs):
        attrs = {k: (v if v is not None else "") for k, v in attrs}
        line = self.getpos()[0]
        self._note_attributes(tag, attrs)
        classes = attrs.get("class", "").split()

        if tag == "section" and "slide" in classes:
            self._slide = {"id": attrs.get("data-slide-id"), "line": line,
                           "cards": [], "text": []}
            self.slides.append(self._slide)
        elif tag == "article":
            self._card = _Card(attrs, line)
            self.cards.append(self._card)
            if self._slide is not None:
                self._slide["cards"].append(self._card)
        elif self._card is not None:
            self._note_in_card(tag, attrs, classes, line)

        if tag in ("script", "style"):
            self._raw = tag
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
            if not value.lower().startswith("data:"):
                self.path_texts.append(value)
        if tag == "link" and "href" in attrs:
            if not _is_inside_file(attrs["href"]):
                self.loads.append((tag + " href", attrs["href"]))
        if tag != "a":
            for name in LOADING_ATTRS:
                if name in attrs and not _is_inside_file(attrs[name]):
                    self.loads.append((tag + " " + name, attrs[name]))
        if "style" in attrs:
            self._note_css(attrs["style"])

    def _note_in_card(self, tag, attrs, classes, line):
        card = self._card
        if "id" in attrs:
            card.ids.append(attrs["id"])
        if tag == "svg":
            if self._svg_depth == 0:
                self._picture = _Picture("svg", attrs, line)
                card.pictures.append(self._picture)
            self._svg_depth += 1
        elif tag == "img":
            picture = _Picture("img", attrs, line)
            card.pictures.append(picture)
        elif self._svg_depth and ("node" in classes or "edge" in classes):
            if not attrs.get("id"):
                card.unnamed_ids.append((("edge" if "edge" in classes
                                          else "node"), line))
        if "legend" in classes or "data-legend" in attrs:
            card.has_legend = True
            if self._table is not None:
                self._table.has_legend = True
        if tag == "table":
            self._table = _Table(line)
            card.tables.append(self._table)
        elif tag == "thead":
            self._in_thead += 1
        elif tag == "td" and self._table is not None and not self._in_thead:
            self._table.cells += 1
            style = attrs.get("style", "")
            if not (COLOUR_STYLE.search(style) or attrs.get("bgcolor")):
                self._table.uncoloured += 1

    def handle_endtag(self, tag):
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
        if self._card is not None:
            if tag == "svg" and self._svg_depth:
                self._svg_depth -= 1
                if self._svg_depth == 0:
                    self._picture = None
            elif tag == "title" and self._title_chunks is not None:
                if "".join(self._title_chunks).strip() and self._picture:
                    self._picture.named = True
                self._title_chunks = None
            elif tag == "thead" and self._in_thead:
                self._in_thead -= 1
            elif tag == "table":
                self._table = None
            if tag in LABEL_TAGS and self._label_depth:
                self._label_depth -= 1
                if self._label_depth == 0 and self._label == "card":
                    self._card.labels.append(
                        " ".join("".join(self._label_chunks).split()).lower())
                    self._label = None
        if tag == "article":
            self._card = None
            self._table = None
            self._svg_depth = 0
            self._picture = None
            self._label_depth = 0
            if self._label == "card":
                self._label = None
        elif tag == "section" and self._slide is not None:
            self._slide = None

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
            self._note_css(body)
            return
        for pattern in SCRIPT_LOADS:
            for match in pattern.finditer(body):
                target = match.group(2)
                if not _is_inside_file(target):
                    self.loads.append(("script", target))

    def _note_css(self, css):
        for match in CSS_URL.finditer(css):
            if not _is_inside_file(match.group(2)):
                self.loads.append(("css url", match.group(2)))
        for match in CSS_IMPORT.finditer(css):
            if not _is_inside_file(match.group(2)):
                self.loads.append(("css import", match.group(2)))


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

    def _read(self, stem, commit):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        try:
            result = subprocess.run(
                ["git", "-c", "core.quotepath=off", "show",
                 "%s:./%s.md" % (commit, stem)],
                cwd=str(self.directory), env=env, capture_output=True,
                timeout=60)
        except (OSError, subprocess.SubprocessError):
            return None
        if result.returncode != 0:
            return None
        text = result.stdout.decode("utf-8", errors="replace")
        lines = [line.rstrip("\r") for line in text.split("\n")]
        if lines and lines[-1] == "":
            lines.pop()
        return lines


def parse_lines(spec):
    """The line numbers a note's list names, in order, from `6-8,10`."""
    numbers = []
    for part in spec.split(","):
        if "-" in part:
            low, high = (int(n) for n in part.split("-"))
            if high < low or high - low > MAX_RANGE:
                return None
            numbers.extend(range(low, high + 1))
        else:
            numbers.append(int(part))
    return numbers


# ----- the checks

def _check_loads(parser, problems):
    seen = set()
    for kind, target in parser.loads:
        if (kind, target) in seen:
            continue
        seen.add((kind, target))
        problems.append("%s loads %s from outside the file; a page opened "
                        "from disk cannot load it" % (kind, target))
    paths = []
    for text in parser.path_texts:
        for match in LOCAL_PATH.finditer(text):
            if match.group(0) not in paths:
                paths.append(match.group(0))
    for path in paths:
        problems.append("local absolute path in the page: %s" % path)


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


def _check_cards(parser, problems):
    for card in parser.cards:
        label = card.id or "at line %d" % card.line
        good = [p for p in card.pictures if p.countable]
        if not good:
            problems.append("card %s holds no picture (an inline svg or an "
                            "img with a data:image/png source)" % label)
        for picture in card.pictures:
            if not picture.named:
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
            if SENTENCE_BREAK.search(headline):
                problems.append("card %s opens with more than one sentence"
                                % label)
        if card.part == "finding":
            for key, shown in FINDING_PARTS:
                if not any(key in text for text in card.labels):
                    problems.append("finding card %s has no part labelled "
                                    "\"%s\"" % (label, shown))
        for table in card.tables:
            if table.cells and table.uncoloured:
                problems.append("table at line %d in card %s: %d of %d body "
                                "cells carry no colour" % (
                                    table.line, label, table.uncoloured,
                                    table.cells))
            elif table.cells and not (table.has_legend or card.has_legend):
                problems.append("table at line %d in card %s has no legend"
                                % (table.line, label))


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
        for number in numbers:
            if number < 1 or number > len(lines):
                problems.append("card %s: record line %d does not exist (the "
                                "record has %d lines)" % (label, number,
                                                          len(lines)))
            elif not lines[number - 1].strip():
                problems.append("card %s: record line %d is blank"
                                % (label, number))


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
    cited = set()
    for card in first["cards"]:
        card_note = _note_of(card)
        if card_note and card_note.group("commit").lower() == \
                note.group("commit").lower():
            numbers = parse_lines(card_note.group("lines"))
            cited.update(numbers or [])
    for number, line in enumerate(lines, start=1):
        if "[guess" not in line:
            continue
        shown = " ".join(line.split())
        if number in cited or shown in first_text:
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
    page_text = " ".join(" ".join(parser.texts).split()).lower()
    for number, line in enumerate(lines, start=1):
        match = re.match(r"##\s+(.+?)\s*#*\s*$", line)
        if not match:
            continue
        title = match.group(1)
        if number in cited or title.lower() in page_text:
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
    records = _Records(page.resolve().parent)
    problems = []
    _check_loads(parser, problems)
    _check_ids(parser, problems)
    _check_cards(parser, problems)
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
        "warnings": _shorthand_warnings(parser),
    }


def render_json(page, report):
    document = dict(report)
    document["page"] = str(page)
    document["ok"] = not report["problems"]
    return json.dumps(document, indent=2)
