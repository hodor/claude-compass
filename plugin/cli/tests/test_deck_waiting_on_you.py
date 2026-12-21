"""Tests for how a built review page shows a point the agent did not check.

The record marks such a point `[guess: words]` or a bare `[guess]`. The record
keeps that marker, which agents and `deck check` read. The page draws the point
with the "waiting on you" icon from the shipped icon set and the words
"Waiting on you", and it shows no visible "Guess" or "A guess" anywhere (the
badge, the words beside the answer choices, an accessible name).

Adversarial themes: a mark drawn with the right words but no icon, or the icon
of another meaning; an icon id written into the builder instead of read from
`iconlib` (a page built with another sprite then points at a symbol it does
not hold); one icon for a paragraph holding two marks; the old badge word left
behind in the answer legend or in an accessible name while the badge itself is
fixed; a missing sprite that drops the word with the icon; a page whose marks no
longer give `deck check` anything to find; a stored card list that loses the
record marker; a skill that still tells an agent to expect "A guess".

Every build runs the real launcher against a temporary git repository built by
the helpers of `test_deck_build.py`. No test opens a connection.
"""

import re
import sys

import pytest

from .test_deck_build import (  # noqa: F401  (project, stand_in_launchers are fixtures)
    CLI_DIR,
    build,
    check_page,
    find_article,
    load_cards,
    parse_page,
    pick_card,
    read_cards,
    read_html,
    squeeze,
    stand_in_launchers,
    create_project,
    project,
)
from .test_deck_check import names_line, write_text
from .test_deck_icons_real_seam import copy_with_damage, remove_sprite

sys.path.insert(0, str(CLI_DIR))

SKILL = CLI_DIR.parent / "skills" / "web-review" / "SKILL.md"
WAITING = "Waiting on you"
BANNED = re.compile(r"(?i)\bguess")
FIRST_SENTENCE = "The flat layout read 400 files in 12 seconds."
SECOND_SENTENCE = "The nested layout read the same files in 31 seconds."
TWO_MARKS = ("Two marks: first one [guess: alpha words] then another "
             "[guess: beta words] end.")

MARK_ROWS = [
    ("words_after_the_mark", "c-overview", FIRST_SENTENCE,
     ["the disk was idle"]),
    ("a_bare_mark", "c-overview", SECOND_SENTENCE, [None]),
    ("two_marks_in_one_text_item", "c-finding", "Two marks:",
     ["alpha words", "beta words"]),
]


def marked_cards():
    doc = load_cards()
    finding = pick_card(doc, "c-finding")
    finding["text"].append(TWO_MARKS)
    finding["ask_guesses"] = "yes"
    return doc


@pytest.fixture(scope="module")
def marked_page(tmp_path_factory):
    """The starting card list plus a paragraph holding two marks, built once;
    read-only for the tests that look at the page itself."""
    base = tmp_path_factory.mktemp("waiting")
    project = create_project(base)
    run = build(project, marked_cards())
    assert run.code == 0, run.out
    html = read_html(project)
    return {"project": project, "html": html, "tree": parse_page(html)}


def text_without_icons(node):
    """The words of a node, leaving out the drawing of any icon inside it."""
    parts = []
    for child in node.children:
        if isinstance(child, str):
            parts.append(child)
        elif child.tag != "svg":
            parts.append(text_without_icons(child))
    return "".join(parts)


def outermost_marks(node):
    """The outermost elements below `node` that hold the word "Waiting on you"
    exactly once, in page order."""
    found = []
    for child in node.element_children():
        count = squeeze(text_without_icons(child)).count(WAITING)
        if count == 1:
            found.append(child)
        elif count > 1:
            found.extend(outermost_marks(child))
    return found


def paragraph_holding(tree, card_id, sentence):
    article = find_article(tree, card_id)
    found = [p for p in article.find_all("p")
             if squeeze(text_without_icons(p)).startswith(sentence)]
    assert len(found) == 1, (card_id, sentence, len(found))
    return found[0]


def use_target(use):
    return use.attrs.get("href") or use.attrs.get("xlink:href", "")


def assert_marks(tree, symbol):
    """Every row of MARK_ROWS shows one mark per marker, each holding the
    words "Waiting on you" and, when `symbol` is given, one icon of that symbol
    beside them; with `symbol` None no icon is drawn at all."""
    for name, card_id, sentence, words in MARK_ROWS:
        paragraph = paragraph_holding(tree, card_id, sentence)
        paragraphs = find_article(tree, card_id).find_all("p")
        start = next(i for i, p in enumerate(paragraphs) if p is paragraph)
        marks = [m for p in paragraphs[start:start + len(words)]
                 for m in outermost_marks(p)][:len(words)]
        assert len(marks) == len(words), (name, [squeeze(m.text()) for m in marks])
        for mark, expected in zip(marks, words):
            shown = squeeze(text_without_icons(mark))
            assert shown.count(WAITING) == 1, (name, shown)
            if expected is not None:
                assert expected in shown, (name, shown)
            for other in words:
                if other is not None and other != expected:
                    assert other not in shown, (name, shown)
            uses = mark.find_all("use")
            if symbol is None:
                assert uses == [] and mark.find_all("svg") == [], (name, shown)
            else:
                assert [use_target(u) for u in uses] == ["#" + symbol], (
                    name, [use_target(u) for u in uses])


def visible_strings(node, under_script=False):
    """Every string a reader or a screen reader meets: text outside script and
    style, and the values of the attributes that name an element."""
    if under_script or node.tag in ("script", "style"):
        return []
    found = [c for c in node.children if isinstance(c, str)]
    for key in ("aria-label", "title", "alt", "placeholder", "aria-description"):
        if key in node.attrs:
            found.append(node.attrs[key])
    for child in node.element_children():
        found.extend(visible_strings(child))
    return found


def test_a_marked_point_is_drawn_with_the_waiting_on_you_icon_and_word(marked_page):
    """Adversarial where: a mark shows the words but no icon, draws the icon of
    another meaning, shares one icon between the two marks of a paragraph,
    leaves the icon without its word, or shows a bare `[guess]` as an icon
    alone."""
    import iconlib
    symbol = iconlib.icon_id("waiting-on-you")
    tree = marked_page["tree"]
    held = {n.attrs["id"] for n in tree.find_all("symbol")}
    assert symbol in held, (symbol, sorted(held))
    assert_marks(tree, symbol)


def test_the_icon_id_comes_from_the_sprite_the_page_embeds(
        project, stand_in_launchers):
    """Adversarial where: the builder writes the id of the real icon into the
    page, so a page built with another sprite points every mark at a symbol
    the page does not hold."""
    run = build(project, marked_cards(), launcher=stand_in_launchers["with"])
    assert run.code == 0, run.out
    tree = parse_page(read_html(project))
    held = {n.attrs["id"] for n in tree.find_all("symbol")}
    assert "stand-waiting-on-you" in held
    assert_marks(tree, "stand-waiting-on-you")


def test_the_page_shows_no_guess_word_anywhere_a_reader_meets(marked_page):
    """Adversarial where: the badge is changed but the word survives in the
    answer legend ("Is this guess right?"), in an accessible name, or in text
    that opens a card, or the legend is blanked instead of rewritten so the
    choices have no question."""
    tree = marked_page["tree"]
    offenders = [s.strip() for s in visible_strings(tree) if BANNED.search(s)]
    assert offenders == [], offenders
    guess_answers = [n for n in tree.walk()
                     if n.tag == "fieldset"
                     and re.search(r"\.g\d+$", n.attrs.get("data-answer-id", ""))]
    assert len(guess_answers) == 4, [n.attrs["data-answer-id"]
                                      for n in guess_answers]
    for answer in guess_answers:
        legends = answer.find_all("legend")
        assert len(legends) == 1, answer.attrs
        assert squeeze(legends[0].text()), answer.attrs
        areas = answer.find_all("textarea")
        assert len(areas) == 1 and squeeze(areas[0].attrs.get("aria-label", "")), \
            answer.attrs
    for article in [find_article(tree, c) for c in ("c-overview", "c-finding")]:
        assert not re.match(r"(?i)\s*a guess", article.text()), article.attrs


def test_a_page_without_a_sprite_keeps_the_word_and_draws_no_icon(
        project, tmp_path):
    """Adversarial where: a missing sprite drops the "Waiting on you" word with
    the icon, leaves an empty icon behind, falls back to the old "Guess" word,
    or fails the build."""
    launcher = copy_with_damage(tmp_path, "damaged", remove_sprite)
    run = build(project, marked_cards(), launcher=launcher)
    assert run.code == 0, run.out
    assert "Traceback" not in run.out, run.out
    tree = parse_page(read_html(project))
    assert tree.find_all("use") == []
    assert_marks(tree, None)
    offenders = [s.strip() for s in visible_strings(tree) if BANNED.search(s)]
    assert offenders == [], offenders


def test_deck_check_still_finds_every_marked_point(project):
    """Adversarial where: the drawn mark no longer lets `deck check` see a
    guess line the first slide must show, so a first slide that leaves one
    out (the one with words, the bare one) passes, or the clean page fails."""
    assert build(project, load_cards()).code == 0
    html = read_html(project)
    assert check_page(project).code == 0
    rows = [
        ("first_point_missing", FIRST_SENTENCE, 7, "the disk was idle"),
        ("bare_point_missing", SECOND_SENTENCE, 8,
         "nested layout read the same files"),
    ]
    for name, sentence, number, snippet in rows:
        pattern = r"<p[^>]*>%s(?:(?!</p>).)*</p>\n?" % re.escape(sentence)
        mutated, count = re.subn(pattern, "", html, count=1, flags=re.S)
        assert count == 1, name
        write_text(project.page, mutated)
        run = check_page(project)
        assert run.code == 1, (name, run.out)
        assert names_line(run.out, number, snippet), (name, run.out)


def test_the_stored_card_list_keeps_the_marker_and_a_rebuild_keeps_the_marks(
        project):
    """Adversarial where: the page draws the mark by rewriting the card text, so
    `deck cards` prints the drawn words instead of `[guess: ...]` and a rebuild
    from that list has no mark to draw."""
    assert build(project, marked_cards()).code == 0
    stored = read_cards(project)
    texts = [t for c in stored["cards"] for t in c["text"]
             if isinstance(t, str)]
    for marker in ("%s [guess: the disk was idle]" % FIRST_SENTENCE,
                   "%s [guess]" % SECOND_SENTENCE, TWO_MARKS):
        assert marker in texts, (marker, texts)
    assert not [t for t in texts if WAITING in t]
    assert build(project, stored).code == 0
    import iconlib
    assert_marks(parse_page(read_html(project)),
                 iconlib.icon_id("waiting-on-you"))


def test_the_skill_names_the_waiting_on_you_mark_and_keeps_the_record_marker():
    """Adversarial where: the skill still tells an agent the page draws a
    "marked Guess" or that a card opens with "A guess:", names no mark at all,
    or drops the `[guess: ...]` marker an agent must write."""
    text = SKILL.read_text(encoding="utf-8")
    lines = text.splitlines()
    assert "[guess:" in text
    assert not re.search(r"\bA guess:", text)
    assert not re.search(r"\bGuess\b", text)
    pairs = [lines[i] + " " + (lines[i + 1] if i + 1 < len(lines) else "")
             for i in range(len(lines))]
    assert any("[guess" in p and re.search(r"(?i)waiting on you", p)
               for p in pairs), "no passage ties the marker to the waiting mark"
