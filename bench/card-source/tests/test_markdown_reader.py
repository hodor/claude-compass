"""Tests for the Markdown card-source form in `compare.py`: its writer
(`render_markdown`), its reader (`read_markdown`) and the measurements that
read both.

Adversarial themes: a card source that reads back different from what was
written changes the page the next `deck build` makes, so the form's one
promise is "the text comes back exactly, or the writer refuses it". The tests
hunt text that sits on the writer's markup (headings, fences, key lines),
values that a `: ` or `, ` split cuts, reader branches that fill in or drop
keys, damaged files the reader must reject with a `ValueError`, and
measurements (grep, `git log -S`, diff lines) that depend on those branches.

Rows marked `xfail(strict=True)` pin a confirmed defect: the row fails today,
and the day the defect is fixed it turns into an unexpected pass that forces
the marker off.
"""

import copy
import json
import os
import sys
from pathlib import Path

import pytest

CARD_SOURCE_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = CARD_SOURCE_DIR.parent.parent
if str(CARD_SOURCE_DIR) not in sys.path:
    sys.path.insert(0, str(CARD_SOURCE_DIR))

import compare  # noqa: E402


def _card(**fields):
    card = {"id": "c-1", "part": "finding", "headline": "Head",
            "picture": "<svg></svg>", "text": ["A paragraph."],
            "lines": "3-4", "sources": []}
    card.update(fields)
    return card


def _doc(*cards, **front):
    doc = {"record": "dir/REC.md", "title": "Title", "round": 2,
           "commit": "abc1234", "used_ids": ["c-1"],
           "cards": list(cards) or [_card()]}
    doc.update(front)
    return doc


def _same(left, right):
    """Equality that also sees key order, since a card's key order is stored
    in the page."""
    return json.dumps(left, ensure_ascii=False) == json.dumps(
        right, ensure_ascii=False)


def _round_trip(doc):
    return compare.read_markdown(compare.render_markdown(doc))


AWKWARD_BUT_PLAIN = {
    "hash inside and at the start of a paragraph": _doc(_card(
        text=["# not a heading", "see #3", "##no-space", "a ## b"])),
    "colons in paragraphs, headline and values": _doc(_card(
        headline="id: not a key", part="finding",
        text=["Note: this", "a: b: c", "idea: thing", "ids: 3"],
        lines="1: 2")),
    "leading dashes, rules and list markers": _doc(_card(
        text=["- item", "-- x", "---", "* star", "1. one", "> quote"])),
    "inline backticks that do not start the line": _doc(_card(
        text=["use `x` and ``y``", "a ``` b"])),
    "headline that looks like a card heading": _doc(_card(
        headline="## nested heading")),
    "headline that looks like a fence": _doc(_card(headline="```svg")),
    "headline with leading and trailing spaces": _doc(_card(
        headline="  spaced  ")),
    "label that looks like a card heading": _doc(_card(
        text=[{"label": "## x", "text": "y"}, "plain"])),
    "label items between plain paragraphs": _doc(_card(
        text=["a", {"label": "L", "text": "t"}, "b",
              {"label": "L2", "text": "t2"}])),
    "empty label": _doc(_card(text=[{"label": "", "text": "t"}])),
    "unicode, astral, nbsp inside, line separators": _doc(_card(
        headline="caf\u00e9 \u2603 \U0001F600",
        text=["\u4e2d\u6587 caf\u00e9", "in\u00a0side", "a\u2028b",
              "a\x0bb", "a\x85b"])),
    "tab inside a paragraph": _doc(_card(text=["x\ty"])),
    "duplicate paragraphs": _doc(_card(text=["same", "same"])),
    "title with colons and dashes": _doc(title="a: b: c --- d"),
    "title that is three dashes": _doc(title="---"),
    "empty title and empty used_ids": _doc(title="", used_ids=[]),
    "paragraph starting with a key name but no colon": _doc(_card(
        text=["order matters", "choice made", "source unknown"])),
    "empty text list": _doc(_card(text=[])),
    "empty picture": _doc(_card(picture="")),
    "picture holding a heading-like string": _doc(_card(
        picture="<svg>## x</svg>")),
    "no picture key": _doc({
        k: v for k, v in _card().items() if k != "picture"}),
    "empty lines, id and part values": _doc(_card(lines="", id="", part="")),
    "key order that is not the canonical one": _doc({
        "headline": "H", "id": "c-1", "part": "finding",
        "text": ["p"], "sources": [], "picture": "<svg></svg>"}),
    "choices with a recommended one": _doc(_card(
        choices=["Yes", "No"], recommended="No")),
    "two cards with the same headline": _doc(
        _card(id="c-1"), _card(id="c-2")),
}


def test_markdown_round_trip_returns_the_same_card_list_for_awkward_text():
    """Adversarial where: text carrying `#`, `:`, a leading `-`, backticks,
    a heading-like headline or label, unicode line separators or empty values
    is cut, re-typed or reclassified by the reader (a `: ` split in a front
    value, a `-` read as a list, a fence toggled by a mid-line backtick, a
    label read as a heading), so the page built from the file differs from
    the page built from the card list."""
    for name, doc in AWKWARD_BUT_PLAIN.items():
        back = _round_trip(doc)
        assert _same(back, doc), "%s: %s != %s" % (name, back, doc)


MISREAD_IF_WRITTEN = {
    "paragraph that is a card heading": _card(text=["## looks like a card"]),
    "paragraph that is a label heading": _card(text=["### looks like label"]),
    "paragraph that opens a fence": _card(text=["```py"]),
    "paragraph that is a key line": _card(text=["id: x"]),
    "paragraph that is a key line without the space": _card(text=["id:x"]),
    "paragraph that is a choice line": _card(text=["choice: Yes"]),
    "paragraph with a trailing space": _card(text=["abc "]),
    "paragraph with a leading space": _card(text=[" abc"]),
    "paragraph of only spaces": _card(text=["   "]),
    "paragraph with a blank line inside": _card(text=["one\n\ntwo"]),
    "paragraph with a carriage return": _card(text=["one\rtwo"]),
    "label text that is a heading": _card(
        text=[{"label": "L", "text": "### t"}]),
    "headline with a newline": _card(headline="one\ntwo"),
    "picture over two lines": _card(picture="<svg>\n</svg>"),
}


def test_markdown_writer_refuses_text_the_reader_would_misread():
    """Adversarial where: a writer that emits a paragraph starting with `## `,
    `### `, a fence or a key line, a paragraph with a blank line, trailing
    space or carriage return, or a value with a line break, writes a file the
    reader splits into other cards, blocks or keys, so the card list the file
    holds is not the one written; the writer must raise ValueError instead."""
    for name, card in MISREAD_IF_WRITTEN.items():
        with pytest.raises(ValueError, match=".") as caught:
            compare.render_markdown(_doc(card))
        assert caught.value.args, name
    with pytest.raises(ValueError):
        compare.render_markdown(_doc(title="a\nb"))


def _without(card, key):
    return {k: v for k, v in card.items() if k != key}


SILENT_CHANGE = [
    pytest.param(
        _doc(_without(_card(), "sources")),
        id="a card with no sources key gains an empty one",
        marks=pytest.mark.xfail(strict=True, reason="reader adds sources")),
    pytest.param(
        _doc(_card(text=[{"label": "L", "text": "t", "extra": 1}])),
        id="a label item loses a key beyond label and text",
        marks=pytest.mark.xfail(strict=True, reason="writer drops keys")),
    pytest.param(
        _doc(_card(text=[{"text": "t", "label": "L"}])),
        id="a label item written text-first comes back label-first",
        marks=pytest.mark.xfail(strict=True, reason="reader fixes the order")),
    pytest.param(
        _doc(used_ids=[""]),
        id="an empty used id vanishes",
        marks=pytest.mark.xfail(strict=True, reason="empty join reads as none")),
    pytest.param(
        _doc(used_ids=["a, b"]),
        id="a used id holding a comma splits in two",
        marks=pytest.mark.xfail(strict=True, reason="split on a comma")),
    pytest.param(
        _doc(_card(picture="```x")),
        id="a picture starting with backticks closes its own fence",
        marks=pytest.mark.xfail(strict=True, reason="fence toggled in body")),
    pytest.param(
        _doc(since="TASK-1"),
        id="a top-level key beyond the six is dropped",
        marks=pytest.mark.xfail(strict=True, reason="writer drops keys")),
]


@pytest.mark.parametrize("doc", SILENT_CHANGE)
def test_markdown_never_changes_a_card_list_without_saying_so(doc):
    """Adversarial where: a form whose writer or reader fills in, drops,
    reorders or splits something on the way through returns a different card
    list with no error, so the next `deck build` stores different JSON in the
    page and a hand edit round loses data nobody was told about. The whole
    list comes back equal, or the writer raises ValueError."""
    try:
        written = compare.render_markdown(doc)
    except ValueError:
        return
    back = compare.read_markdown(written)
    assert _same(back, doc), "%s != %s" % (back, doc)


@pytest.mark.xfail(strict=True, reason="the writer takes a source as a line")
def test_markdown_form_carries_a_card_with_a_source():
    """Adversarial where: `deck build` accepts a source as a label with an
    https address, but the writer treats every source as one string and
    refuses the object, so a card list with any source cannot be a Markdown
    card source and the sample, which has no source on any of its 49 cards,
    never exercised it."""
    source = {"label": "Paper", "href": "https://example.com/paper"}
    doc = _doc(_card(sources=[source]))
    assert _same(_round_trip(doc), doc)


def _damaged(name):
    text = compare.render_markdown(_doc(_card(), _card(id="c-2")))
    if name == "crlf":
        return text.replace("\n", "\r\n")
    if name == "byte order mark":
        return "\ufeff" + text
    if name == "no final newline":
        return text.rstrip("\n")
    if name == "trailing spaces stripped, empty used_ids":
        empty = compare.render_markdown(_doc(used_ids=[]))
        return "\n".join(line.rstrip() for line in empty.split("\n"))
    if name == "record line deleted":
        return text.replace("record: dir/REC.md\n", "")
    if name == "round not a number":
        return text.replace("round: 2", "round: two")
    if name == "front block never closed":
        return text.replace("\n---\n", "\n", 1)
    if name == "closing fence deleted":
        return text.replace("</svg>\n```", "</svg>", 1)
    raise AssertionError(name)


DAMAGED = [
    pytest.param("crlf", id="crlf line endings"),
    pytest.param("byte order mark", id="byte order mark"),
    pytest.param("no final newline", id="no final newline"),
    pytest.param("round not a number", id="round not a number"),
    pytest.param("front block never closed", id="front block never closed"),
    pytest.param(
        "trailing spaces stripped, empty used_ids",
        id="an editor strips the space after an empty front value",
        marks=pytest.mark.xfail(strict=True, reason="KeyError, not ValueError")),
    pytest.param(
        "record line deleted", id="a front line deleted by hand",
        marks=pytest.mark.xfail(strict=True, reason="KeyError, not ValueError")),
    pytest.param(
        "closing fence deleted", id="a picture's closing fence deleted",
        marks=pytest.mark.xfail(
            strict=True, reason="later cards swallowed into the picture")),
]


@pytest.mark.parametrize("name", DAMAGED)
def test_markdown_reader_reads_a_damaged_file_or_rejects_it_with_value_error(
        name):
    """Adversarial where: a file an editor touched (CRLF, a stripped trailing
    space, a deleted line, a lost fence) is read into a card list that quietly
    lacks cards or crashes with a KeyError or IndexError that names no file
    problem; the reader returns the original list or raises ValueError, which
    callers catch as 'the source is malformed'."""
    original = _doc(_card(), _card(id="c-2"))
    if name.startswith("trailing"):
        original = _doc(used_ids=[])
    try:
        back = compare.read_markdown(_damaged(name))
    except ValueError:
        return
    assert _same(back, original), "%s != %s" % (back, original)


def _measure(form, doc, sample=()):
    return compare.measure_form(form, doc, b"", None, list(sample))


def test_headline_grep_counts_a_headline_found_inside_another_line():
    """Adversarial where: a count that matches whole lines, or only heading
    lines, calls a headline unique when `grep -F` of it also hits another
    card's longer headline or a paragraph, so the measure overstates how well
    a form lets an agent find a card by its headline."""
    doc = _doc(
        _card(id="c-1", headline="Alpha", text=["x"]),
        _card(id="c-2", headline="Alpha beta", text=["y"]),
        _card(id="c-3", headline="Gamma", text=["Gamma is named here"]),
        _card(id="c-4", headline="Delta", text=["z"]),
    )
    # "Alpha" also sits in "Alpha beta" and "Gamma" in its own paragraph; only
    # "Alpha beta" and "Delta" sit on one line.
    assert _measure("markdown", doc)["headline_grep_unique"] == 2


def test_git_s_measure_separates_a_form_that_escapes_text_from_one_that_does_not():
    """Adversarial where: a measure that searches for the raw edited text
    credits JSON with a hit when the file holds the text with `\\"` escapes,
    and one that never builds the commit reports every form as perfect; with
    a double quote in the paragraph Markdown keeps the text as typed and
    JSON does not, which is the gap the research note reports."""
    doc = _doc(_card(text=['She said "go" twice.']))
    markdown = _measure("markdown", doc, sample=[0])["git_s_found"]
    as_json = _measure("json", doc, sample=[0])["git_s_found"]
    assert markdown == {"headline": 1, "paragraph": 1}
    assert as_json == {"headline": 1, "paragraph": 0}


def test_diff_line_measure_skips_a_picture_edit_for_a_card_without_a_picture():
    """Adversarial where: a measure that edits or counts a picture on a card
    that has none raises, or one whose picture edit finds no `<rect` and
    changes nothing counts 0 lines for a card that does have a picture, so
    the sum the winner is picked by shifts with the sample's picture mix.
    Two cards: the first has a picture with no `<rect`, the second none."""
    doc = _doc(_card(id="c-1", picture="<svg></svg>"),
               _without(_card(id="c-2"), "picture"))
    edits = _measure("markdown", doc)["diff_lines_by_edit"]
    assert edits == {"headline": 4, "paragraph": 4, "added": 4, "picture": 2}


def test_rebuild_page_leaves_the_environment_as_it_found_it_when_the_build_fails():
    """Adversarial where: a rebuild that points `CLAUDE_PROJECT_DIR` and the
    commit lookup at a scratch project and restores them only after a
    success leaves them pointing at a deleted directory when the build
    raises, so every later build in the same process reads a project that no
    longer exists."""
    sys.path.insert(0, str(REPO_ROOT / "plugin" / "cli"))
    try:
        import decklib
    finally:
        sys.path.remove(str(REPO_ROOT / "plugin" / "cli"))
    page = (REPO_ROOT / "plugin" / "obsidian" / "tests" / "fixtures"
            / "deck-page.html")
    page_bytes = page.read_bytes()
    doc = decklib.read_stored_cards(page)
    broken = copy.deepcopy(doc)
    broken["cards"][0]["part"] = "not-a-part"
    before = (os.environ.get("CLAUDE_PROJECT_DIR"), decklib._record_commit)
    with pytest.raises(Exception):
        compare.rebuild_page(broken, page_bytes)
    after = (os.environ.get("CLAUDE_PROJECT_DIR"), decklib._record_commit)
    assert after == before
