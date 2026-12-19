"""Tests for the branches the "waiting on you" mark introduced in `decklib.py`:
the check that tells a drawn icon of the icon set from a card's picture, the
hover line a mark carries, and a sprite that lacks only the mark's symbol.

Adversarial themes: an icon of the set counted as a card's picture (so every
mark demands an id and a name), or taken for a picture that satisfies the
"every card holds a picture" rule; the icon's state leaking into the shape
count of the picture next to it; an author's own drawing that wears the class
`icon` and `aria-hidden` and so escapes the id and name rules of a picture;
a hover line that still spells the old word for a second, an uppercase or a
bare marker; a sprite that holds every symbol but the mark's own.

The check tests read card markup parsed directly, so each case controls the
card's words exactly. The page tests run the real launcher against a temporary
git repository built by the helpers of `test_deck_build.py`. No test opens a
connection.
"""

import re
import sys

import pytest

from .test_deck_build import (  # noqa: F401  (project, stand_in_launchers are fixtures)
    CLI_DIR,
    STAND_IN_SOURCE,
    build,
    copy_command_line,
    find_article,
    load_cards,
    parse_page,
    pick_card,
    project,
    read_html,
    squeeze,
    write_text,
)
from .test_deck_check import run_git

sys.path.insert(0, str(CLI_DIR))
import decklib  # noqa: E402

BANNED = re.compile(r"(?i)\bguess")
THREE_RECTS = '<rect width="1" height="1"/>' * 3
ONE_RECT = '<rect width="1" height="1"/>'
TWO_RECTS = ONE_RECT * 2
ICON = ('<svg class="icon" aria-hidden="true" focusable="false">'
        '<use href="#compass-hourglass"/></svg> ')
MARK = "<p>%sWaiting on you the disk was idle</p>" % ICON


def real_picture(shapes=THREE_RECTS):
    return ('<svg id="p" role="img" aria-label="A drawing" viewBox="0 0 40 20">'
            "<title>A drawing</title>%s</svg>" % shapes)


def problems_of(body):
    """Every problem `deck check` finds in one card holding `body`."""
    parser = decklib._PageParser()
    parser.feed('<article data-card-id="c-test" data-part="idea">'
                "<h2>Alpha bravo</h2>%s</article>" % body)
    parser.close()
    parser.finish()
    found = []
    decklib._check_cards(parser, found)
    decklib._check_ids(parser, found)
    return found


def has(found, word):
    return any(word in problem for problem in found)


def test_a_drawn_icon_is_not_a_picture_and_does_not_disturb_the_picture_beside_it():
    """Adversarial where: a mark's icon is counted as a picture (it has no id
    and no name, so every marked card fails), or it satisfies the rule that a
    card holds a picture, or it leaves state behind so that the picture drawn
    after it (or before it) takes its shape, or loses its own."""
    rows = [
        ("icon_alone_is_no_picture", MARK,
         lambda f: has(f, "holds no picture") and not has(f, "no id")
         and not has(f, "accessible name")),
        ("icon_before_picture_adds_nothing", MARK + real_picture(), lambda f: f == []),
        ("icon_after_picture_adds_nothing", real_picture() + MARK, lambda f: f == []),
        ("icon_before_a_two_shape_picture_still_fails_the_shape_rule",
         MARK + real_picture(TWO_RECTS),
         lambda f: has(f, "draws 2 shapes") and not has(f, "draws 3")),
        ("icon_with_its_own_title_names_no_picture",
         '<svg class="icon" aria-hidden="true"><title>words of a name</title>'
         '<use href="#x"/></svg>',
         lambda f: has(f, "holds no picture")),
    ]
    for name, body, holds in rows:
        found = problems_of(body)
        assert holds(found), (name, found)


def test_an_icon_class_without_aria_hidden_is_still_a_picture():
    """Adversarial where: the class `icon` alone, or `aria-hidden="false"`,
    is enough to be taken for an icon of the set and so skips the id and name
    rules of a picture."""
    rows = [
        ("no_aria_hidden", '<svg class="icon"><use href="#x"/></svg>'),
        ("aria_hidden_false",
         '<svg class="icon" aria-hidden="false"><use href="#x"/></svg>'),
    ]
    for name, icon in rows:
        found = problems_of(icon + real_picture())
        assert has(found, "no id") and has(found, "no accessible name"), (name, found)


def test_a_drawing_that_wears_the_icon_class_and_aria_hidden_is_still_checked():
    """Adversarial where: an author's own svg of shapes that carries the class
    `icon` and `aria-hidden="true"` is skipped as an icon of the set, so a
    drawing with no id and no accessible name slips past `deck check` beside
    a card's real picture (a page without the class reports both)."""
    drawing = ('<svg class="%s" aria-hidden="true" viewBox="0 0 40 20">%s</svg>')
    rows = [
        ("class_icon", drawing % ("icon", THREE_RECTS)),
        ("class_list_with_icon", drawing % ("chart icon big", THREE_RECTS)),
        ("one_shape", drawing % ("icon", ONE_RECT)),
    ]
    for name, body in rows:
        found = problems_of(real_picture() + body)
        assert has(found, "no id"), (name, found)


# Markers inside code ticks are not points of the first slide for the page
# check, so one record line can hold a marker of every shape.
MULTI_RECORD_LINE = ("- Try a packed archive `[guess: packed wins]` or "
                     "`[GUESS:  smaller   files ]` or `[guess]` instead.")
LINE_NUMBER = 15


def test_the_hover_line_of_a_mark_spells_every_marker_as_waiting_on_you(project):
    """Adversarial where: the hover line keeps the record's marker for a second
    marker, an uppercase `[GUESS: ...]` marker, one with stray spaces or a
    bare `[guess]` of the same line, so the old word shows on hover while the
    badge is fixed."""
    record = project.record.read_text(encoding="utf-8")
    write_text(project.record, record + MULTI_RECORD_LINE + "\n")
    assert record.count("\n") + 1 == LINE_NUMBER, record.count("\n")
    run_git(project.root, "add", ".compass")
    run_git(project.root, "commit", "-q", "-m", "record changed")
    doc = load_cards()
    overview = pick_card(doc, "c-overview")
    overview["lines"] += ",%d" % LINE_NUMBER
    overview["text"].append("Try a packed archive [guess: packed wins].")
    run = build(project, doc)
    assert run.code == 0, run.out
    tree = parse_page(read_html(project))
    held = {squeeze(n.text()): n.attrs.get("data-more")
            for n in find_article(tree, "c-overview").walk()
            if "guess" in n.attrs.get("class", "").split()}
    assert held["Waiting on you packed wins"] == (
        "Try a packed archive (Waiting on you: packed wins) or "
        "(Waiting on you: smaller files) or (Waiting on you) instead."), held
    assert not [v for v in held.values() if v and BANNED.search(v)], held


PARTIAL_SPRITE_SOURCE = STAND_IN_SOURCE + '''
_whole_stand_in_sprite = sprite


def sprite():
    return re.sub(r'<symbol id="stand-waiting-on-you".*?</symbol>', "",
                  _whole_stand_in_sprite())
'''


def test_a_sprite_lacking_only_the_waiting_symbol_keeps_the_word_and_the_other_icons(
        project, tmp_path):
    """Adversarial where: a sprite that holds every symbol but the mark's own
    draws the mark with an icon pointing at nothing, drops the word with the
    icon, or drops every icon of the page instead of that one."""
    launcher = copy_command_line(tmp_path, "partial", PARTIAL_SPRITE_SOURCE)
    run = build(project, load_cards(), launcher=launcher)
    assert run.code == 0, run.out
    tree = parse_page(read_html(project))
    held = {n.attrs["id"] for n in tree.find_all("symbol")}
    assert "stand-waiting-on-you" not in held and "stand-note" in held
    uses = {u.attrs.get("href") or u.attrs.get("xlink:href", "")
            for u in tree.find_all("use")}
    assert uses and "#stand-waiting-on-you" not in uses, uses
    marks = [n for n in find_article(tree, "c-overview").walk()
             if "guess" in n.attrs.get("class", "").split()]
    assert len(marks) == 2
    for mark in marks:
        assert mark.find_all("svg") == [], mark.attrs
        assert squeeze(mark.text()).startswith("Waiting on you"), squeeze(mark.text())
