"""Tests for `compass deck build` and `compass deck cards`: the review page a
card list produces, and the card list a page stores.

Card list shape these tests fix:

    {"record": ".compass/plans/page.md",      path relative to the project
     "title": "Cache layout study",
     "cards": [{"id": "c-finding",            optional; a card without one is given one
                "part": "overview|question|finding|constraint|idea|sources",
                "headline": "One plain sentence.",
                "picture": "<svg id=... role=img aria-label=...>...</svg>",
                "text": ["paragraph", {"label": "What was done.", "text": "..."}],
                "lines": "6-8",              record lines, as `deck check` reads them
                "sources": [{"label": "...", "href": "https://..."}]}]}

`deck cards <page>` prints that document as JSON with `round` (an integer) and
`commit` (the record commit the page was built from) added.

Adversarial themes: a card losing its id or its slide's id when ten cards are
inserted before it; a new id that a removed card once held, so a note lands on
the wrong card; a repeated id accepted; ideas listed first staying first, or a
question added late landing after the ideas; `--since` reading the working page
instead of the page at the commit, listing an unchanged or merely moved card,
or missing a replaced picture; a first build that shows a "Since your last
review" slide; a card that opens with something other than its sentence or
loses its picture; an overview that does not say what the document is; a page
with a white background, unreadable contrast, literal colours or font sizes a
host cannot theme; a sprite drawn twice, an icon that is an image or a shape of
the page's own, or a sprite built without `iconlib.sprite`; a network load or a
home path inside the file; a failed `deck check` that still exits 0.

Every build runs against a temporary git repository that holds
`fixtures/deck/page.md` as its record and `fixtures/deck/cards.json` as its
starting card list. Builds call the deck command in process; the first build
row and the bad-input test run the real launcher. The two icon tests run a copy
of the command line with a stand-in `iconlib` appended. No test opens a
connection.
"""

import contextlib
import copy
import io
import json
import os
import re
import shutil
import subprocess
import sys
import traceback
from collections import namedtuple
from html.parser import HTMLParser
from pathlib import Path

import pytest

from commands import deck

from .test_deck_check import (
    FIXTURES,
    LAUNCHER,
    PAGE_PATH,
    RECORD_PATH,
    Run,
    clean_environment,
    read_fixture,
    run_git,
    write_text,
)

CLI_DIR = LAUNCHER.parent
CARDS_PATH = ".compass/tmp/cards.json"
SINCE_TITLE = "Since your last review"
ICON_MEANINGS = ("note", "good", "bad", "needs research", "resolved",
                 "minimize", "select", "current", "ready")
TAGS = ("alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta", "theta",
        "iota", "kappa")
GROUP_PARTS = ("question", "finding", "constraint")

Project = namedtuple("Project", "root cards_file page record")


# ---------------------------------------------------------------- projects


def create_project(base):
    """A repository whose first commit holds the record the fixture cards cite."""
    root = Path(base) / "repo"
    root.mkdir(parents=True)
    run_git(root, "init", "-q")
    record = root / RECORD_PATH
    record.parent.mkdir(parents=True)
    write_text(record, read_fixture("page.md"))
    run_git(root, "add", RECORD_PATH)
    run_git(root, "commit", "-q", "-m", "record")
    cards_file = root / CARDS_PATH
    cards_file.parent.mkdir(parents=True)
    return Project(root, cards_file, root / PAGE_PATH, record)


@pytest.fixture
def project(tmp_path):
    return create_project(tmp_path)


@pytest.fixture
def raised_card_limit(monkeypatch):
    """Lifts the page card limit for a test that builds many cards to check
    id tracking or speed; the launcher inherits the environment."""
    monkeypatch.setenv("COMPASS_DECK_CARD_LIMIT", "1000")


def load_cards():
    return json.loads(read_fixture("cards.json"))


def pick_card(doc, card_id):
    return next(c for c in doc["cards"] if c.get("id") == card_id)


def clone_card(card, tag, new_id=None):
    """A copy of a card under another headline, with a given id or none."""
    twin = copy.deepcopy(card)
    twin.pop("id", None)
    if new_id is not None:
        twin["id"] = new_id
    first = card["headline"][0].lower() + card["headline"][1:]
    twin["headline"] = "Variant %s of the study: %s" % (tag, first)
    return twin


def with_second_finding(doc=None):
    doc = doc or load_cards()
    twin = clone_card(pick_card(doc, "c-finding"), "beta", "c-finding-b")
    cards = doc["cards"]
    cards.insert(cards.index(pick_card(doc, "c-finding")) + 1, twin)
    return doc


def run_deck_process(project, *args, launcher=LAUNCHER):
    """`compass deck <args>` through a launcher in a child process."""
    result = subprocess.run(
        [sys.executable, str(launcher), "deck", *args],
        cwd=str(project.root), env=clean_environment(project.root),
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    return Run(result.returncode, result.stdout, result.stderr,
               result.stdout + "\n" + result.stderr)


def run_deck(project, *args, launcher=None):
    """`compass deck <args>` with the project as working folder and vault.
    With no `launcher` the command runs in this process, under the same
    environment the launcher gets; an exception that escapes the command
    counts as exit 1 with its traceback on stderr, as the launcher shows it.
    With a `launcher` it runs in a child process through that file."""
    if launcher is not None:
        return run_deck_process(project, *args, launcher=launcher)
    saved_env = dict(os.environ)
    saved_cwd = os.getcwd()
    out, err = io.StringIO(), io.StringIO()
    environment = clean_environment(project.root)
    os.environ.clear()
    os.environ.update(environment)
    os.chdir(project.root)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = deck.run(list(args))
            except SystemExit as stop:
                code = stop.code if isinstance(stop.code, int) else 1
            except Exception:  # noqa: BLE001 - shown as the launcher shows it
                err.write(traceback.format_exc())
                code = 1
    finally:
        os.chdir(saved_cwd)
        os.environ.clear()
        os.environ.update(saved_env)
    stdout, stderr = out.getvalue(), err.getvalue()
    return Run(code, stdout, stderr, stdout + "\n" + stderr)


def build(project, doc, *flags, launcher=None):
    write_text(project.cards_file, json.dumps(doc, indent=2))
    return run_deck(project, "build", str(project.cards_file), *flags,
                    launcher=launcher)


def check_page(project):
    return run_deck(project, "check", str(project.page))


def read_cards(project):
    run = run_deck(project, "cards", str(project.page))
    assert run.code == 0, run.out
    return json.loads(run.stdout)


def commit_page(project):
    run_git(project.root, "add", PAGE_PATH)
    run_git(project.root, "commit", "-q", "-m", "page")
    return run_git(project.root, "rev-parse", "HEAD")


def read_html(project):
    return project.page.read_text(encoding="utf-8")


# ----------------------------------------------------------- page structure


class Node:
    def __init__(self, tag, attrs, parent):
        self.tag = tag
        self.attrs = dict(attrs)
        self.parent = parent
        self.children = []

    def walk(self):
        yield self
        for child in self.children:
            if isinstance(child, Node):
                yield from child.walk()

    def find_all(self, tag):
        return [n for n in self.walk() if n.tag == tag]

    def text(self):
        parts = []
        for child in self.children:
            parts.append(child.text() if isinstance(child, Node) else child)
        return "".join(parts)

    def everything(self):
        """Text, attribute names and attribute values of the subtree, lower case."""
        parts = []
        for node in self.walk():
            parts.append(node.text() if node is self else "")
            parts.extend("%s=%s" % (k, v) for k, v in node.attrs.items())
        return " ".join(parts).lower()

    def has_ancestor(self, tag):
        node = self.parent
        while node is not None:
            if node.tag == tag:
                return True
            node = node.parent
        return False

    def element_children(self):
        return [c for c in self.children if isinstance(c, Node)]


HTML_VOID = {"meta", "link", "img", "br", "hr", "input", "source", "base",
             "col", "wbr", "area"}


class TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", {}, None)
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = Node(tag, [(k, v or "") for k, v in attrs], self.stack[-1])
        self.stack[-1].children.append(node)
        if tag not in HTML_VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        node = Node(tag, [(k, v or "") for k, v in attrs], self.stack[-1])
        self.stack[-1].children.append(node)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def parse_page(html):
    builder = TreeBuilder()
    builder.feed(html)
    builder.close()
    return builder.root


def has_class(node, name):
    return name in node.attrs.get("class", "").split()


def list_slides(tree):
    return [n for n in tree.find_all("section") if has_class(n, "slide")]


def list_articles(tree):
    return [n for n in tree.walk()
            if n.tag == "article" and "data-card-id" in n.attrs]


def map_card_slides(tree):
    return {a.attrs["data-card-id"]: s.attrs.get("data-slide-id")
            for s in list_slides(tree) for a in list_articles(s)}


def find_article(tree, card_id):
    found = [a for a in list_articles(tree)
             if a.attrs["data-card-id"] == card_id]
    assert len(found) == 1, (card_id, len(found))
    return found[0]


def squeeze(text):
    return " ".join(text.split())


def find_since_slide(tree):
    """The "Since your last review" page: the element with the class
    `since-page`, which sits outside the slides."""
    found = [n for n in tree.walk()
             if has_class(n, "since-page") and SINCE_TITLE in n.text()]
    return found[0] if found else None


def list_parts(tree):
    return [a.attrs.get("data-part") for a in list_articles(tree)]


def collect_style_text(tree):
    return "\n".join(s.text() for s in tree.find_all("style"))


def collect_script_text(tree):
    return [s.text() for s in tree.find_all("script")
            if "src" not in s.attrs
            and s.attrs.get("type", "text/javascript") in
            ("", "text/javascript", "module")]


# ------------------------------------------------------------------- styles

NAMED_COLOURS = {
    "white": (255, 255, 255), "black": (0, 0, 0), "red": (255, 0, 0),
    "silver": (192, 192, 192), "gray": (128, 128, 128), "grey": (128, 128, 128),
    "blue": (0, 0, 255), "navy": (0, 0, 128), "yellow": (255, 255, 0),
    "ivory": (255, 255, 240), "whitesmoke": (245, 245, 245),
    "lightgray": (211, 211, 211), "lightgrey": (211, 211, 211),
}
COLOUR_WORDS = r"\b(?:%s)\b" % "|".join(NAMED_COLOURS)
LITERAL_COLOUR = re.compile(
    r"#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(|" + COLOUR_WORDS, re.I)
COLOUR_PROPERTIES = (
    "color", "background", "background-color", "border", "border-color",
    "border-top", "border-bottom", "border-left", "border-right", "outline",
    "outline-color", "fill", "stroke", "box-shadow", "text-shadow",
    "caret-color", "accent-color")
Rule = namedtuple("Rule", "media selector declarations")


def strip_comments(text):
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def split_top_level(text, separator):
    parts, depth, start = [], 0, 0
    for index, char in enumerate(text):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == separator and depth == 0:
            parts.append(text[start:index])
            start = index + 1
    parts.append(text[start:])
    return parts


def parse_declarations(body):
    declarations = []
    for chunk in split_top_level(body, ";"):
        if ":" not in chunk:
            continue
        name, value = chunk.split(":", 1)
        value = re.sub(r"!\s*important", "", value, flags=re.I).strip()
        declarations.append((name.strip().lower(), value))
    return declarations


def parse_css(text, media=""):
    text = strip_comments(text)
    rules, position = [], 0
    while True:
        while True:
            stripped = text[position:].lstrip()
            position = len(text) - len(stripped)
            if stripped.startswith("@"):
                brace = stripped.find("{")
                semicolon = stripped.find(";")
                if semicolon != -1 and (brace == -1 or semicolon < brace):
                    position += semicolon + 1
                    continue
            break
        opening = text.find("{", position)
        if opening == -1:
            return rules
        depth, closing = 0, None
        for index in range(opening, len(text)):
            if text[index] == "{":
                depth += 1
            elif text[index] == "}":
                depth -= 1
                if depth == 0:
                    closing = index
                    break
        assert closing is not None, "unbalanced braces in the page style"
        prelude = text[position:opening].strip()
        body = text[opening + 1:closing]
        if prelude.lower().startswith(("@media", "@supports")):
            rules.extend(parse_css(body, prelude))
        elif not prelude.startswith("@"):
            rules.append(Rule(media, prelude, parse_declarations(body)))
        position = closing + 1


def collect_variables(rules):
    variables = {}
    for rule in rules:
        if rule.media:
            continue
        for name, value in rule.declarations:
            if name.startswith("--"):
                variables[name] = value
    return variables


VAR_CALL = re.compile(r"var\(\s*(--[\w-]+)\s*(?:,\s*([^()]*))?\)")


def resolve_value(value, variables, depth=0):
    assert depth < 10, "a custom property refers back to itself: %r" % value

    def replace(match):
        name, fallback = match.group(1), match.group(2)
        if name in variables:
            return resolve_value(variables[name], variables, depth + 1)
        return fallback if fallback is not None else "UNDEFINED(%s)" % name
    return VAR_CALL.sub(replace, value)


def parse_colour(value):
    """The first colour a value holds as (r, g, b), or None."""
    match = LITERAL_COLOUR.search(value)
    if match is None:
        return None
    token = match.group(0).lower()
    if token.startswith("#"):
        digits = token[1:]
        if len(digits) in (3, 4):
            digits = "".join(c * 2 for c in digits[:3])
        return tuple(int(digits[i:i + 2], 16) for i in (0, 2, 4))
    if token in NAMED_COLOURS:
        return NAMED_COLOURS[token]
    call = re.search(r"(rgba?|hsla?)\(([^)]*)\)", value, re.I)
    numbers = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", call.group(2))]
    if call.group(1).lower().startswith("rgb"):
        return tuple(int(n) for n in numbers[:3])
    hue, sat, light = numbers[0] / 360.0, numbers[1] / 100.0, numbers[2] / 100.0
    chroma = (1 - abs(2 * light - 1)) * sat
    secondary = chroma * (1 - abs((hue * 6) % 2 - 1))
    offset = light - chroma / 2
    sector = int(hue * 6) % 6
    triple = [(chroma, secondary, 0), (secondary, chroma, 0),
              (0, chroma, secondary), (0, secondary, chroma),
              (secondary, 0, chroma), (chroma, 0, secondary)][sector]
    return tuple(round((c + offset) * 255) for c in triple)


def measure_luminance(colour):
    def channel(value):
        value = value / 255.0
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4
    red, green, blue = (channel(c) for c in colour)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def measure_contrast(first, second):
    high, low = sorted((measure_luminance(first), measure_luminance(second)),
                       reverse=True)
    return (high + 0.05) / (low + 0.05)


def last_declaration(rules, selectors, properties, variables):
    found = None
    for rule in rules:
        if rule.media:
            continue
        names = [s.strip() for s in rule.selector.split(",")]
        if not any(n in selectors for n in names):
            continue
        for name, value in rule.declarations:
            if name in properties:
                found = resolve_value(value, variables)
    return found


# ------------------------------------------------------------- shared build


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """The starting card list built once into a repository, read-only for the
    tests that look at the page itself."""
    base = tmp_path_factory.mktemp("built")
    project = create_project(base)
    run = build(project, load_cards())
    assert run.code == 0, run.out
    html = read_html(project)
    cards_run = run_deck(project, "cards", str(project.page))
    return {"project": project, "run": run, "html": html,
            "tree": parse_page(html), "cards_out": cards_run.out,
            "base": str(base)}


# ----------------------------------------------------------------- the tests


def drop_all_but(parts):
    def mutate(doc):
        doc["cards"] = [c for c in doc["cards"] if c["part"] in parts]
        return doc
    return mutate


BUILD_ROWS = [
    ("the_starting_list", lambda doc: doc, 5),
    ("three_cards", drop_all_but(("overview", "finding", "idea")), 3),
]


@pytest.mark.parametrize("name,mutate,count", BUILD_ROWS,
                         ids=[row[0] for row in BUILD_ROWS])
def test_a_card_list_builds_a_page_beside_its_record_that_passes_the_check(
        project, name, mutate, count):
    """Adversarial where: the builder writes its page somewhere other than
    beside the record under the record's name, builds a page that `deck check`
    refuses yet exits 0, or builds a page with the wrong number of cards for a
    short list."""
    run = build(project, mutate(load_cards()), launcher=LAUNCHER)
    assert run.code == 0, run.out
    assert project.page.is_file(), run.out
    assert "Traceback" not in run.out, run.out
    checked = check_page(project)
    assert checked.code == 0, checked.out
    assert len(list_articles(parse_page(read_html(project)))) == count


GUESS_WORDS = re.compile(r"\s*\[guess(?::([^\]]*))?\]\s*")


def assert_paragraph_shown(paragraph, scope, scope_text):
    """A paragraph is on the page word for word; a `[guess: words]` of it is a
    marked element holding the label "Waiting on you" and the words, never
    bracket text."""
    found = GUESS_WORDS.search(paragraph)
    if not found:
        assert paragraph in scope_text, paragraph
        return
    assert "[guess" not in scope_text.lower(), scope_text
    sentence = paragraph[:found.start()].strip()
    assert sentence in scope_text, sentence
    words = squeeze(found.group(1) or "")
    marks = [n for n in scope.walk()
             if "guess" in n.attrs.get("class", "").split()]
    assert any(re.search(r"\bWaiting on you\b", squeeze(m.text()))
               and words in squeeze(m.text()) for m in marks), (paragraph, [
                   squeeze(m.text()) for m in marks])


def test_the_overview_says_what_the_document_is_and_what_you_decide(built):
    """Adversarial where: the first slide shows a decision with no document
    named, drops the overview's own paragraphs, or the page title is not the
    document's title, so a reader cannot tell what the page is about or for."""
    doc = load_cards()
    tree = built["tree"]
    first = list_slides(tree)[0]
    first_text = squeeze(first.text())
    assert doc["title"] in first_text, first_text
    titles = [t.text() for t in tree.find_all("title")
              if t.parent.tag == "head"]
    assert titles == [doc["title"]], titles
    overview = pick_card(doc, "c-overview")
    assert overview["headline"] in first_text, first_text
    assert overview["headline"].startswith("You decide")
    for paragraph in overview["text"]:
        assert_paragraph_shown(paragraph, first, first_text)
    assert find_article(first, "c-overview").attrs["data-part"] == "overview"


def test_every_card_opens_with_its_sentence_and_holds_its_picture(built):
    """Adversarial where: a card opens with a label, a picture or a paragraph
    instead of its plain sentence, drops its picture, loses a labelled part of
    its text, or names a record line other than the one the list gave."""
    doc = load_cards()
    tree = built["tree"]
    commit = json.loads(built["cards_out"])["commit"]
    for card in doc["cards"]:
        article = find_article(tree, card["id"])
        first = article.element_children()[0]
        assert first.tag in ("h1", "h2", "h3"), (card["id"], first.tag)
        assert squeeze(first.text()) == card["headline"], card["id"]
        picture_id = re.search(r'id="([^"]+)"', card["picture"]).group(1)
        pictures = [n for n in article.walk()
                    if n.attrs.get("id") == picture_id]
        assert len(pictures) == 1, (card["id"], picture_id)
        assert pictures[0].tag in ("svg", "img"), card["id"]
        assert article.attrs["data-part"] == card["part"], card["id"]
        assert article.attrs["data-src"] == "page@%s:%s" % (
            commit, card["lines"]), card["id"]
        body = squeeze(article.text())
        for item in card["text"]:
            if isinstance(item, dict):
                assert item["label"] in body and item["text"] in body, item
                assert body.index(item["label"]) < body.index(item["text"])
            else:
                assert_paragraph_shown(item, article, body)


def make_clones(base, parts):
    """Cards for a part list; a repeated part becomes a clone with its own id."""
    seen, cards = set(), []
    for part in parts:
        original = next(c for c in base["cards"] if c["part"] == part)
        if part in seen:
            tag = TAGS[len(cards)]
            cards.append(clone_card(original, tag, "c-%s-%s" % (part, tag)))
        else:
            cards.append(copy.deepcopy(original))
            seen.add(part)
    return cards


ORDER_ROWS = [
    ("idea_listed_first",
     ["idea", "overview", "question", "finding", "sources"]),
    ("finding_listed_after_the_idea",
     ["overview", "question", "idea", "finding", "sources"]),
    ("sources_and_two_ideas_listed_before_the_findings",
     ["sources", "idea", "overview", "idea", "finding", "finding",
      "question"]),
    ("question_added_after_everything",
     ["overview", "finding", "idea", "sources", "question"]),
]


@pytest.mark.parametrize("name,parts", ORDER_ROWS,
                         ids=[row[0] for row in ORDER_ROWS])
def test_the_page_orders_the_overview_then_questions_and_findings_then_ideas_then_sources(
        project, name, parts):
    """Adversarial where: the page keeps the list order so an idea listed
    first, or a question or finding added after the ideas, shows before a
    finding, or the overview or the sources are not first and last."""
    doc = load_cards()
    doc["cards"] = make_clones(doc, parts)
    run = build(project, doc)
    assert run.code == 0, run.out
    sequence = list_parts(parse_page(read_html(project)))
    assert sorted(sequence) == sorted(parts), sequence
    assert sequence[0] == "overview", sequence
    assert sequence[-1] == "sources", sequence
    last_group = max(i for i, p in enumerate(sequence) if p in GROUP_PARTS)
    first_idea = min(i for i, p in enumerate(sequence) if p == "idea")
    assert last_group < first_idea, sequence


@pytest.mark.usefixtures("raised_card_limit")
def test_ten_cards_inserted_before_a_card_keep_its_card_and_slide_id(project):
    """Adversarial where: slide or card ids follow list position, so ten new
    cards shift every later id and every note anchored to a later card lands
    on the wrong one; or the new cards share ids with each other or with the
    old ones."""
    doc = with_second_finding()
    assert build(project, doc).code == 0
    before = map_card_slides(parse_page(read_html(project)))
    position = doc["cards"].index(pick_card(doc, "c-finding"))
    for tag in reversed(TAGS):
        doc["cards"].insert(position, clone_card(
            pick_card(doc, "c-finding"), tag))
    run = build(project, doc)
    assert run.code == 0, run.out
    tree = parse_page(read_html(project))
    after = map_card_slides(tree)
    assert after["c-finding-b"] == before["c-finding-b"], (before, after)
    for card_id, slide_id in before.items():
        assert after[card_id] == slide_id, (card_id, before, after)
    new_ids = set(after) - set(before)
    assert len(new_ids) == 10, new_ids
    articles = list_articles(tree)
    assert len({a.attrs["data-card-id"] for a in articles}) == len(articles)
    slide_ids = [s.attrs["data-slide-id"] for s in list_slides(tree)]
    assert len(set(slide_ids)) == len(slide_ids), slide_ids


def test_a_card_without_an_id_gets_one_the_page_never_used(project):
    """Adversarial where: a new card takes the id of a card removed since the
    last round (a counter over the cards still listed), so a note on the
    removed card lands on the new one; or two new cards share an id."""
    doc = load_cards()
    for card in doc["cards"]:
        if card["part"] in ("idea", "sources"):
            del card["id"]
    assert build(project, doc).code == 0
    stored = read_cards(project)
    assigned = {c["part"]: c["id"] for c in stored["cards"]}
    assert assigned["idea"] and assigned["sources"]
    used = {c["id"] for c in stored["cards"]}
    assert len(used) == 5, stored["cards"]
    revision = copy.deepcopy(stored)
    revision["cards"] = [c for c in revision["cards"] if c["part"] != "idea"]
    first = clone_card(pick_card(doc, "c-finding"), "gamma")
    first["part"] = "idea"
    second = clone_card(pick_card(doc, "c-finding"), "delta")
    second["part"] = "idea"
    revision["cards"].extend([first, second])
    run = build(project, revision)
    assert run.code == 0, run.out
    stored_now = read_cards(project)["cards"]
    ids = [c["id"] for c in stored_now]
    assert len(set(ids)) == len(ids) == 6, ids
    new_ids = {c["id"] for c in stored_now
               if c["headline"] in (first["headline"], second["headline"])}
    assert len(new_ids) == 2, stored_now
    assert not (new_ids & used), (new_ids, used)


def test_a_repeated_card_id_in_the_list_is_refused_by_name(project):
    """Adversarial where: two cards with one id build a page whose notes can
    land on either card, or the refusal does not name the repeated id, or a
    half-built page is left behind."""
    doc = load_cards()
    pick_card(doc, "c-idea")["id"] = "c-finding"
    run = build(project, doc)
    assert run.code != 0, run.out
    assert "c-finding" in run.out, run.out
    assert "Traceback" not in run.out, run.out
    assert not project.page.exists()


def test_deck_cards_prints_the_stored_list_and_a_rebuild_from_it_counts_rounds(
        project):
    """Adversarial where: the stored list differs from the list that was built,
    the printed round is taken from the list instead of counted from the page
    so a rebuild from the printed list stays at round 1, or the commit is not
    one that holds the record as it was at the build."""
    doc = load_cards()
    assert build(project, doc).code == 0
    first = read_cards(project)
    assert first["round"] == 1, first
    by_id = {c["id"]: c for c in first["cards"]}
    assert set(by_id) == {c["id"] for c in doc["cards"]}, by_id.keys()
    for card in doc["cards"]:
        for key in ("part", "headline", "picture", "text", "lines"):
            assert by_id[card["id"]][key] == card[key], (card["id"], key)
    record_then = run_git(project.root, "show", "%s:%s" % (
        first["commit"], RECORD_PATH))
    assert record_then == project.record.read_text(encoding="utf-8").strip()
    with project.record.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write("\nA note added after the first round.\n")
    run_git(project.root, "add", RECORD_PATH)
    run_git(project.root, "commit", "-q", "-m", "extend the record")
    assert build(project, first).code == 0
    second = read_cards(project)
    assert second["round"] == 2, second
    assert second["commit"] != first["commit"], second
    record_now = run_git(project.root, "show", "%s:%s" % (
        second["commit"], RECORD_PATH))
    assert record_now == project.record.read_text(encoding="utf-8").strip()
    assert build(project, second).code == 0
    assert read_cards(project)["round"] == 3
    third = read_cards(project)
    assert {c["id"]: c for c in second["cards"]} == {
        c["id"]: c for c in third["cards"]}


def test_a_first_build_has_no_since_slide(built):
    """Adversarial where: a first build shows a "Since your last review"
    slide with nothing to compare against, so the second slide is not the
    first question."""
    tree = built["tree"]
    assert find_since_slide(tree) is None
    second = list_slides(tree)[1]
    assert [a.attrs["data-card-id"] for a in list_articles(second)] == [
        "c-question"]


def revision_with_changes(project):
    """Round one built and committed; the card list of round two."""
    doc = with_second_finding()
    assert build(project, doc).code == 0
    last_review = commit_page(project)
    changed = pick_card(doc, "c-finding")
    changed["text"][0]["text"] = "We timed both layouts on 400 files read twice."
    doc["cards"].remove(pick_card(doc, "c-finding-b"))
    added = clone_card(changed, "gamma")
    doc["cards"].insert(2, added)
    return doc, last_review, changed, added


def test_since_lists_the_new_the_changed_and_the_removed_card_and_no_other(
        project):
    """Adversarial where: `--since` lists an unchanged card, leaves out the
    card that was removed because it no longer exists in the new list, leaves
    out the new card, draws the summary as a slide instead of a page before
    the slides, leaves the changed card unmarked, or marks a card that did
    not change."""
    doc, last_review, changed, added = revision_with_changes(project)
    removed_headline = with_second_finding()["cards"][3]["headline"]
    run = build(project, doc, "--since", last_review)
    assert run.code == 0, run.out
    tree = parse_page(read_html(project))
    slide = find_since_slide(tree)
    assert slide is not None, run.out
    assert all(slide is not s for s in list_slides(tree))
    text = squeeze(slide.text())
    for headline in (changed["headline"], added["headline"],
                     removed_headline):
        assert headline in text, headline
    for card in load_cards()["cards"]:
        if card["id"] != "c-finding":
            assert card["headline"] not in text, card["id"]
    lowered = text.lower()
    for word in ("new", "changed", "removed"):
        assert word in lowered, word
    assert read_html(project).count(removed_headline) == 1
    assert "changed" in find_article(tree, "c-finding").everything()
    for article in list_articles(tree):
        if article.attrs["data-card-id"] != "c-finding":
            assert "changed" not in article.everything(), article.attrs


def change_text(card):
    card["text"][1]["text"] += " The result held on a second run."


def change_headline(card):
    card["headline"] = "The flat layout read 400 files in 12 seconds."


def change_picture(card):
    anchor = '<rect x="1" y="1" width="12" height="12"/>'
    assert anchor in card["picture"]
    card["picture"] = card["picture"].replace(
        anchor, '<rect x="1" y="1" width="14" height="14"/>')


CHANGE_ROWS = [
    ("a_paragraph_of_the_text", change_text, False),
    ("the_headline", change_headline, False),
    ("only_the_picture", change_picture, True),
]


@pytest.mark.parametrize("name,mutate,picture", CHANGE_ROWS,
                         ids=[row[0] for row in CHANGE_ROWS])
def test_since_lists_a_card_changed_in_text_or_picture_and_names_a_new_picture(
        project, name, mutate, picture):
    """Adversarial where: a change to the text, the headline or only the
    picture goes unlisted, or a replaced picture is not named in the output
    (the notes marked on the old picture would stay on it silently), or a text
    change is reported as a picture change."""
    doc = with_second_finding()
    assert build(project, doc).code == 0
    last_review = commit_page(project)
    card = pick_card(doc, "c-finding")
    old_headline = card["headline"]
    mutate(card)
    run = build(project, doc, "--since", last_review)
    assert run.code == 0, run.out
    tree = parse_page(read_html(project))
    slide = find_since_slide(tree)
    assert slide is not None, run.out
    text = squeeze(slide.text())
    assert card["headline"] in text, text
    assert pick_card(doc, "c-finding-b")["headline"] not in text
    assert "changed" in find_article(tree, "c-finding").everything()
    assert "changed" not in find_article(tree, "c-finding-b").everything()
    named = [line for line in run.out.splitlines()
             if "picture" in line.lower()
             and ("c-finding" in line or card["headline"] in line
                  or old_headline in line)
             and "c-finding-b" not in line]
    assert bool(named) == picture, run.out


def test_since_ignores_a_card_that_only_moved_in_the_list(project):
    """Adversarial where: cards are compared by list position instead of by
    id, so two findings that swapped places both show as changed."""
    doc = with_second_finding()
    assert build(project, doc).code == 0
    last_review = commit_page(project)
    cards = doc["cards"]
    first, second = pick_card(doc, "c-finding"), pick_card(doc, "c-finding-b")
    one, two = cards.index(first), cards.index(second)
    cards[one], cards[two] = cards[two], cards[one]
    pick_card(doc, "c-question")["text"][0] += " Both read the same files."
    run = build(project, doc, "--since", last_review)
    assert run.code == 0, run.out
    tree = parse_page(read_html(project))
    text = squeeze(find_since_slide(tree).text())
    assert pick_card(doc, "c-question")["headline"] in text
    assert first["headline"] not in text
    assert second["headline"] not in text
    assert "changed" not in find_article(tree, "c-finding").everything()
    assert "changed" not in find_article(tree, "c-finding-b").everything()


def test_since_compares_with_the_page_at_the_commit_not_the_working_page(
        project):
    """Adversarial where: `--since` reads the page now on disk, so a card that
    was edited in an unreviewed round and put back shows as changed against
    the unreviewed page, and a card new since the commit is lost."""
    doc = load_cards()
    assert build(project, doc).code == 0
    last_review = commit_page(project)
    original = copy.deepcopy(pick_card(doc, "c-finding"))
    pick_card(doc, "c-finding")["text"][0]["text"] = "We timed one run."
    assert build(project, doc).code == 0
    doc["cards"][doc["cards"].index(pick_card(doc, "c-finding"))] = original
    added = clone_card(original, "gamma")
    doc["cards"].insert(3, added)
    run = build(project, doc, "--since", last_review)
    assert run.code == 0, run.out
    tree = parse_page(read_html(project))
    text = squeeze(find_since_slide(tree).text())
    assert added["headline"] in text, text
    assert original["headline"] not in text, text
    assert "changed" not in find_article(tree, "c-finding").everything()


FAILING_ROWS = [
    ("headline_of_26_words", lambda d: pick_card(d, "c-finding").update(
        headline=" ".join(["layout"] * 25) + " tested."), ("26 words",)),
    ("card_without_a_picture", lambda d: pick_card(d, "c-idea").pop("picture"),
     ("no picture", "picture")),
    ("source_line_past_the_end_of_the_record", lambda d: pick_card(
        d, "c-idea").update(lines="10-15"), ("c-idea", "15")),
    ("overview_without_the_you_decide_question", lambda d: pick_card(
        d, "c-overview").update(
            headline="Choose which cache layout the nightly import should "
                     "use."), ("You decide",)),
]


@pytest.mark.parametrize("name,mutate,named", FAILING_ROWS,
                         ids=[row[0] for row in FAILING_ROWS])
def test_a_page_that_fails_the_check_makes_the_build_exit_1_and_name_the_problem(
        project, name, mutate, named):
    """Adversarial where: the builder writes a page `deck check` refuses and
    exits 0, exits 1 without printing the problem the check found, or crashes
    with a traceback instead."""
    doc = load_cards()
    mutate(doc)
    run = build(project, doc)
    assert run.code == 1, run.out
    assert "Traceback" not in run.out, run.out
    assert "usage:" not in run.out, run.out
    assert any(token in run.out for token in named), run.out


def test_bad_input_is_an_error_naming_the_input_and_never_a_traceback(project):
    """Adversarial where: a missing card list, a list that is not JSON, a list
    naming a record that does not exist, or a page `deck cards` cannot read
    raises a traceback or exits 0."""
    missing = run_deck(project, "build", str(project.root / "nowhere.json"),
                       launcher=LAUNCHER)
    broken_file = project.root / "broken.json"
    write_text(broken_file, '{"record": ".compass/plans/page.md", "cards": [')
    broken = run_deck(project, "build", str(broken_file), launcher=LAUNCHER)
    doc = load_cards()
    doc["record"] = ".compass/plans/ghost.md"
    ghost = build(project, doc, launcher=LAUNCHER)
    plain = run_deck(project, "cards", str(FIXTURES / "page.html"), launcher=LAUNCHER)
    absent = run_deck(project, "cards", str(project.root / "none.html"),
                      launcher=LAUNCHER)
    for run, name in ((missing, "nowhere"), (broken, "broken"),
                      (ghost, "ghost"), (absent, "none")):
        assert run.code != 0, run.out
        assert name in run.out, run.out
        assert "Traceback" not in run.out, run.out
    assert plain.code != 0, plain.out
    assert "Traceback" not in plain.out, plain.out
    assert not project.page.exists()


# -------------------------------------------------------- what a page holds


def test_the_page_loads_nothing_from_outside_itself(built):
    """Adversarial where: the template links a stylesheet, script or font from
    a network address or a sibling file, or its script fetches data, so the
    page shows blank when opened from disk."""
    tree = built["tree"]
    assert tree.find_all("link") == []
    assert tree.find_all("iframe") == []
    for node in tree.walk():
        if node.tag in ("script", "img", "source", "audio", "video"):
            assert not node.attrs.get("src", "").strip(), node.attrs
    css = collect_style_text(tree)
    assert "@import" not in css
    for target in re.findall(r"url\(\s*['\"]?([^'\")]+)", css):
        assert target.startswith("data:"), target
    for code in collect_script_text(tree):
        assert not re.search(r"\bfetch\s*\(|XMLHttpRequest|\bimport\s*\(|"
                             r"^\s*import\s", code, re.M), code
    for node in tree.find_all("a"):
        href = node.attrs.get("href", "")
        assert href.startswith(("#", "https://")), href


def test_the_page_and_the_command_output_hold_no_local_path(built):
    """Adversarial where: the stored list or the page keeps the absolute path
    of the record, the card list or the repository, or a home path, so the
    page leaks the machine it was built on."""
    project = built["project"]
    pieces = [built["html"], built["cards_out"], built["run"].out]
    roots = {str(project.root), str(project.cards_file), built["base"]}
    for piece in pieces:
        for root in roots:
            assert root not in piece
            assert root.replace("\\", "/") not in piece
        assert not re.search(r"(?<![A-Za-z])[A-Za-z]:[\\/]|/home/|/Users/|\\Users\\",
                              piece)


def test_the_page_text_holds_no_em_or_en_dash(project):
    """Adversarial where: a string of the template or the "Since your last
    review" slide holds an em dash or an en dash."""
    doc, last_review, _, _ = revision_with_changes(project)
    assert build(project, doc, "--since", last_review).code == 0
    html = read_html(project)
    assert SINCE_TITLE in html
    assert "\u2014" not in html and "\u2013" not in html
    assert "&mdash;" not in html and "&ndash;" not in html


def test_the_page_default_is_a_dark_scheme_with_readable_text(built):
    """Adversarial where: the page sets no background so the browser paints
    white, sets a white or light one, sets the dark scheme only inside a media
    query so the default stays light, sets no text colour, leaves text under
    4.5 to 1 contrast, or paints a light panel."""
    rules = parse_css(collect_style_text(built["tree"]))
    variables = collect_variables(rules)
    page = ("html", "body", ":root")
    background = last_declaration(
        rules, page, ("background", "background-color"), variables)
    assert background is not None, "no page background is set"
    ground = parse_colour(background)
    assert ground is not None, background
    assert measure_luminance(ground) < 0.15, (background, ground)
    text = last_declaration(rules, page, ("color",), variables)
    assert text is not None, "no page text colour is set"
    ink = parse_colour(text)
    assert ink is not None, text
    assert measure_contrast(ground, ink) >= 4.5, (background, text)
    for rule in rules:
        for name, value in rule.declarations:
            if name in ("background", "background-color"):
                colour = parse_colour(resolve_value(value, variables))
                if colour is not None:
                    assert measure_luminance(colour) <= 0.8, (
                        rule.selector, value)


def test_text_sizes_and_colours_come_from_css_variables(built):
    """Adversarial where: a rule sets a literal colour or font size so a host
    cannot theme the page, a rule uses a variable nothing defines so its size
    or colour silently falls away, or an element of the template carries an
    inline literal colour or size."""
    tree = built["tree"]
    rules = parse_css(collect_style_text(tree))
    variables = collect_variables(rules)
    assert variables, "the page defines no custom property"
    sizes = 0
    for rule in rules:
        for name, value in rule.declarations:
            if name.startswith("--"):
                continue
            bare = VAR_CALL.sub("", value)
            if name in COLOUR_PROPERTIES:
                assert LITERAL_COLOUR.search(bare) is None, (
                    rule.selector, name, value)
            if name == "font-size":
                sizes += 1
                assert value.startswith("var(") or value in (
                    "inherit", "initial", "unset"), (rule.selector, value)
            for used in VAR_CALL.finditer(value):
                if used.group(2) is None:
                    assert used.group(1) in variables, (
                        rule.selector, used.group(1))
    assert sizes > 0, "no rule sets a font size"
    for node in tree.walk():
        style = node.attrs.get("style", "")
        if not style or node.has_ancestor("article"):
            continue
        assert LITERAL_COLOUR.search(VAR_CALL.sub("", style)) is None, style
        assert not re.search(r"font-size\s*:\s*(?!var\()", style), style


def test_the_page_has_a_slide_list_arrow_keys_and_sources_in_a_new_tab(built):
    """Adversarial where: a slide has no entry in the slide list, the arrow
    keys have no handler, or a link that leaves the page opens in the same
    tab and replaces the page under review."""
    tree = built["tree"]
    targets = {a.attrs.get("href") for a in tree.find_all("a")}
    for slide in list_slides(tree):
        assert "#" + slide.attrs["data-slide-id"] in targets, slide.attrs
    code = "\n".join(collect_script_text(tree))
    assert "keydown" in code and "ArrowRight" in code and "ArrowLeft" in code
    outside = [a for a in tree.find_all("a")
               if not a.attrs.get("href", "#").startswith("#")]
    assert outside, "the fixture sources are not rendered as links"
    for anchor in outside:
        assert anchor.attrs.get("target") == "_blank", anchor.attrs


def test_the_scripts_of_the_page_are_valid_javascript(built, tmp_path):
    """Adversarial where: a script of the template has a syntax error, so no
    key or click moves through the page when it is opened."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    scripts = collect_script_text(built["tree"])
    assert scripts, "the page holds no script"
    for index, code in enumerate(scripts):
        target = tmp_path / ("page-script-%d.js" % index)
        write_text(target, code)
        result = subprocess.run([node, "--check", str(target)],
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        assert result.returncode == 0, result.stderr


# ----------------------------------------------------------------- the icons

STAND_IN_SOURCE = '''

# ---- stand-in appended by the deck build tests
_STAND_WORDS = (
    "note", "good", "bad", "needs research", "resolved", "overview", "question",
    "finding",
    "constraint", "idea", "sources", "decide", "changed", "new", "removed",
    "next", "previous", "slides", "link", "open", "list")


def _stand_meanings():
    text = (Path(__file__).parent / "icons" / "meanings.yaml").read_text(
        encoding="utf-8")
    return re.findall(r'^\\s*- id: "([^"]+)"', text, re.M)


def icon_id(meaning):
    if not meaning:
        raise KeyError(meaning)
    return "stand-" + str(meaning).replace(" ", "-")


def sprite():
    names = sorted(set(_STAND_WORDS) | set(_stand_meanings()))
    symbols = "".join(
        '<symbol id="stand-%s" viewBox="0 0 24 24"><path d="M2 2h20v20H2z"/>'
        '</symbol>' % name for name in names)
    return ('<svg xmlns="http://www.w3.org/2000/svg" id="stand-sprite" '
            'style="display:none" aria-hidden="true">' + symbols + '</svg>')
'''

NO_SPRITE_SOURCE = '''

# ---- the sprite is absent in this copy
globals().pop("sprite", None)
'''


def copy_command_line(base, name, appended):
    """A copy of the command line whose `iconlib` ends with `appended`."""
    target = Path(base) / name
    shutil.copytree(CLI_DIR, target, ignore=shutil.ignore_patterns(
        "tests", "__pycache__", "*.pyc"))
    module = target / "iconlib.py"
    source = module.read_text(encoding="utf-8")
    if "import re" not in source:
        source = "import re\n" + source
    write_text(module, source + appended)
    return target / "compass"


@pytest.fixture(scope="module")
def stand_in_launchers(tmp_path_factory):
    base = tmp_path_factory.mktemp("standin")
    return {"with": copy_command_line(base, "with", STAND_IN_SOURCE),
            "without": copy_command_line(base, "without", NO_SPRITE_SOURCE)}


def classify_svg(node, tree):
    if node.attrs.get("id") == "stand-sprite":
        return "sprite"
    shapes = [n for n in node.walk() if n is not node]
    if shapes and all(n.tag == "use" for n in shapes):
        return "icon"
    if node.has_ancestor("article") and node.attrs.get("id"):
        return "picture"
    return "other"


def read_icon_map(tree):
    maps = [n.attrs["data-icons"] for n in tree.walk()
            if "data-icons" in n.attrs]
    assert len(maps) == 1, maps
    return json.loads(maps[0])


def test_with_a_sprite_the_page_embeds_it_once_and_draws_every_icon_as_a_use(
        project, stand_in_launchers):
    """Adversarial where: the sprite is embedded twice or not at all, an icon
    is an image or a shape of the page's own, an icon refers to an id the
    sprite does not hold, an icon stands without its word, or the map of
    meanings the note layer reads is missing or names other ids."""
    run = build(project, load_cards(), launcher=stand_in_launchers["with"])
    assert run.code == 0, run.out
    html = read_html(project)
    tree = parse_page(html)
    assert html.count('id="stand-sprite"') == 1
    symbols = {n.attrs["id"] for n in tree.find_all("symbol")}
    assert symbols >= {"stand-" + m.replace(" ", "-") for m in ICON_MEANINGS}
    assert tree.find_all("img") == []
    icons = []
    for node in tree.find_all("svg"):
        kind = classify_svg(node, tree)
        assert kind != "other", node.attrs
        if kind == "icon":
            icons.append(node)
    assert icons, "the page draws no icon"
    for node in icons:
        use = node.find_all("use")[0]
        href = use.attrs.get("href") or use.attrs.get("xlink:href", "")
        assert href.startswith("#") and href[1:] in symbols, href
        word = squeeze("".join(
            c for c in node.parent.children if isinstance(c, str)) +
            " ".join(s.text() for s in node.parent.element_children()
                     if s.tag != "svg"))
        assert re.search(r"[A-Za-z]{3,}", word), (href, node.parent.attrs)
    assert read_icon_map(tree) == {
        m: "stand-" + m.replace(" ", "-") for m in ICON_MEANINGS}


def test_without_a_sprite_the_page_has_no_icon_and_shows_words_alone(
        project, stand_in_launchers):
    """Adversarial where: a command line whose `iconlib` has no `sprite`
    crashes, embeds an empty sprite, leaves a `data-icons` map or a `use`
    behind, or draws an icon of its own in place of the missing ones."""
    run = build(project, load_cards(), launcher=stand_in_launchers["without"])
    assert run.code == 0, run.out
    assert "Traceback" not in run.out, run.out
    html = read_html(project)
    tree = parse_page(html)
    assert tree.find_all("symbol") == []
    assert tree.find_all("use") == []
    assert tree.find_all("img") == []
    assert "data-icons" not in html
    assert [n for n in tree.find_all("svg")
            if classify_svg(n, tree) != "picture"] == []
    targets = {a.attrs.get("href") for a in tree.find_all("a")}
    for slide in list_slides(tree):
        assert "#" + slide.attrs["data-slide-id"] in targets


# ------------------------------------------------------------ answer fields
#
# Contract these tests fix: each question card and each marked guess has one
# answer, a `fieldset` with `data-answer-id="<id>"` holding one group of radio
# inputs (a shared `name`, each with a visible label) and one `textarea` named
# by its `aria-label`.
# A question's id is its card id; a guess's id is `<card-id>.g<k>`.


def answer_fieldsets(tree):
    return [n for n in tree.walk() if n.tag == "fieldset"
            and "data-answer-id" in n.attrs]


def answers_by_id(tree):
    return {n.attrs["data-answer-id"]: n for n in answer_fieldsets(tree)}


def radio_labels(fieldset):
    labels = []
    for radio in fieldset.find_all("input"):
        if radio.attrs.get("type") != "radio":
            continue
        holder = radio.parent
        while holder is not None and holder.tag != "label":
            holder = holder.parent
        text = squeeze(holder.text()) if holder is not None \
            else radio.attrs.get("aria-label", "")
        labels.append(text)
    return labels


def named_textarea(fieldset):
    areas = fieldset.find_all("textarea")
    assert len(areas) == 1, areas
    area = areas[0]
    if area.attrs.get("aria-label", "").strip():
        return area
    holder = area.parent
    while holder is not None and holder.tag != "label":
        holder = holder.parent
    assert holder is not None and squeeze(holder.text()), "the field has no name"
    return area


def drop_fieldset(html, answer_id):
    pattern = re.compile(
        r'<fieldset[^>]*data-answer-id="%s"[^>]*>.*?</fieldset>'
        % re.escape(answer_id), re.S)
    changed, count = pattern.subn("", html)
    assert count == 1, answer_id
    return changed


def test_a_question_card_with_three_choices_draws_one_group_of_three_and_a_named_field(
        project):
    """Adversarial where: the choices are drawn as one group per choice, as
    text without an input, with a shared name missing so two can be chosen,
    or the text field has no name a screen reader reads; or the page that
    carries them fails its own check."""
    doc = load_cards()
    pick_card(doc, "c-question")["choices"] = ["Flat", "Nested", "Neither"]
    run = build(project, doc)
    assert run.code == 0, run.out
    assert check_page(project).code == 0
    answer = answers_by_id(parse_page(read_html(project)))["c-question"]
    radios = [r for r in answer.find_all("input")
              if r.attrs.get("type") == "radio"]
    assert len(radios) == 3, answer.everything()
    assert len({r.attrs.get("name") for r in radios}) == 1
    assert radios[0].attrs.get("name")
    assert radio_labels(answer) == ["Flat", "Nested", "Neither"]
    named_textarea(answer)


def test_answers_belong_to_question_cards_and_guesses_alone_with_default_choices(
        built):
    """Adversarial where: a finding, an idea or the overview gets a field, a
    question card with no choices listed gets none or only Yes and No, a guess
    offers the words of a question, or a card's guess fields are drawn outside
    the card they answer."""
    tree = built["tree"]
    found = answers_by_id(tree)
    assert sorted(found) == ["c-overview.g1", "c-overview.g2", "c-question"], \
        sorted(found)
    assert radio_labels(found["c-question"]) == ["Yes", "No", "Not sure"]
    for guess_id in ("c-overview.g1", "c-overview.g2"):
        assert radio_labels(found[guess_id]) == ["Right", "Wrong", "Not sure"]
        named_textarea(found[guess_id])
    overview = find_article(tree, "c-overview")
    assert {n.attrs["data-answer-id"] for n in answer_fieldsets(overview)} == {
        "c-overview.g1", "c-overview.g2"}
    ordered = [n.attrs["data-answer-id"] for n in answer_fieldsets(overview)]
    assert ordered == ["c-overview.g1", "c-overview.g2"]


@pytest.mark.usefixtures("raised_card_limit")
def test_ten_cards_inserted_before_a_card_with_two_guesses_keep_its_guess_ids(
        project):
    """Adversarial where: a guess id counts from the page's slide or card
    position (or a counter over all guesses), so ten cards inserted before the
    card move its two guesses to other ids and the stored answers land on
    other guesses."""
    doc = load_cards()
    assert build(project, doc).code == 0
    before = sorted(answers_by_id(parse_page(read_html(project))))
    assert {"c-overview.g1", "c-overview.g2"} <= set(before), before
    position = doc["cards"].index(pick_card(doc, "c-overview"))
    for tag in reversed(TAGS):
        doc["cards"].insert(position, clone_card(
            pick_card(doc, "c-question"), tag))
    run = build(project, doc)
    assert run.code == 0, run.out
    tree = parse_page(read_html(project))
    after = answers_by_id(tree)
    assert set(before) <= set(after), (before, sorted(after))
    inside = {n.attrs["data-answer-id"]
              for n in answer_fieldsets(find_article(tree, "c-overview"))}
    assert inside == {"c-overview.g1", "c-overview.g2"}, inside
    assert len(after) == len(before) + 10, sorted(after)
    stored = read_cards(project)
    again = build(project, stored)
    assert again.code == 0, again.out
    assert set(answers_by_id(parse_page(read_html(project)))) == set(after)


def test_a_page_with_a_question_or_a_guess_that_has_no_named_answer_field_fails_the_check(
        project):
    """Adversarial where: `deck check` passes a question card whose answer was
    removed, a guess with no field, or a field whose name a screen reader
    cannot read (one bad answer among good ones)."""
    assert build(project, load_cards()).code == 0
    html = read_html(project)
    assert check_page(project).code == 0
    assert "data-answer-id" in html
    rows = {
        "question without its answer": drop_fieldset(html, "c-question"),
        "guess without its answer": drop_fieldset(html, "c-overview.g2"),
        "unnamed text field": re.sub(
            r'(<textarea[^>]*?)\s+aria-label="[^"]*"', r"\1", html, count=1),
    }
    for name, text in rows.items():
        assert text != html, name
        write_text(project.page, text)
        ran = check_page(project)
        assert ran.code != 0, (name, ran.out)
        assert "Traceback" not in ran.out, (name, ran.out)


def test_choices_that_are_not_a_list_of_words_are_refused_by_name(project):
    """Adversarial where: a bare string, or a list with one number among
    words, builds a page whose group draws one radio per character or fails
    with a traceback."""
    for name, value in {"a bare string": "yes", "a number among words":
                        ["Flat", 3]}.items():
        doc = load_cards()
        pick_card(doc, "c-question")["choices"] = value
        run = build(project, doc)
        assert run.code != 0, (name, run.out)
        assert "choices" in run.out, (name, run.out)
        assert "Traceback" not in run.out, (name, run.out)
