"""Tests for the picture rules of `compass deck check`: a picture draws the
card's idea, so it holds at least 3 drawn shapes, its text runs are labels of
1 to 3 words, and its words do not repeat the card's own words.

Adversarial themes: a list of sentence boxes; a sentence cut into short
pieces so each run passes the length rule; a sentence split across `tspan`
lines or hidden in a `foreignObject`; the exact boundary of each limit (3
words, 4 words, 40% of the card's key words, 3 shapes); case, punctuation,
plurals, stopwords and numbers in the overlap count; text that is only the
accessible name (`title`, `desc`) and so may repeat the card; charts with
short labels that must pass.

The rules are read from card markup parsed directly, so each case controls
the card's words exactly. A few cases run `compass deck check` on the fixture
page to cover the command's output and exit code.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import decklib  # noqa: E402
from test_deck_check import (  # noqa: E402
    build_repo, load_page, replace_svg, run_check,
)

assert build_repo  # fixture re-exported for pytest

KEY_WORDS = ("alpha bravo charlie delta echo foxtrot golf hotel india "
             "juliet")
THREE_RECTS = '<rect width="1" height="1"/>' * 3


def card_html(picture, headline=KEY_WORDS, body=""):
    return ('<article data-card-id="c-test" data-part="idea">'
            "<h2>%s</h2>%s%s</article>" % (headline, picture, body))


def svg(inner, shapes=THREE_RECTS, title="A drawing"):
    return ('<svg id="p" role="img" aria-label="%s" viewBox="0 0 40 20">'
            "<title>%s</title>%s%s</svg>" % (title, title, shapes, inner))


def texts(*words):
    return "".join('<text x="1" y="%d">%s</text>' % (n * 3, word)
                   for n, word in enumerate(words, start=1))


def picture_problems(markup):
    parser = decklib._PageParser()
    parser.feed(markup)
    parser.close()
    parser.finish()
    problems = []
    decklib._check_cards(parser, problems)
    return [p for p in problems if "picture" in p]


def kinds(problems):
    found = set()
    for problem in problems:
        if "restates" in problem:
            found.add("restates")
        elif "draws" in problem:
            found.add("draws")
        elif "words" in problem:
            found.add("long")
    return found


# ----- text runs: a label is 1 to 3 words

LONG_ROWS = [
    ("three_words_pass", texts("Read the index"), set()),
    ("one_word_passes", texts("Flat"), set()),
    ("four_words_fail", texts("Read the index first"), {"long"}),
    ("sentence_fails", texts("Flat reads faster than nested."), {"long"}),
    ("punctuation_marks_are_not_words", texts("Flat - nested - both"),
     set()),
    ("four_words_among_punctuation_fail",
     texts("Flat - nested - both - neither"), {"long"}),
    ("dashes_and_arrows_do_not_add_words",
     texts("Flat -> nested -> both"), set()),
    ("two_tspans_make_one_run",
     '<text x="1" y="3"><tspan>Read the</tspan>'
     '<tspan x="1" dy="3">index first</tspan></text>', {"long"}),
    ("tspans_of_three_words_pass",
     '<text x="1" y="3"><tspan>Read the</tspan><tspan>index</tspan></text>',
     set()),
    ("separate_texts_are_separate_runs", texts("Read the index",
                                               "Write new rows"), set()),
    ("sentence_in_a_foreign_object_fails",
     '<foreignObject width="10" height="4"><div>Flat reads faster than '
     "nested</div></foreignObject>", {"long"}),
    ("one_word_blocks_in_a_foreign_object_pass",
     '<foreignObject width="10" height="4"><div>Flat</div><p>Nested</p>'
     "<div>Both</div></foreignObject>", set()),
    ("title_and_desc_may_be_long",
     "<desc>The flat layout reads faster than the nested layout in every "
     "run we timed</desc>", set()),
    ("styled_away_text_is_not_shown",
     '<text style="display:none">Four words are here now</text>', set()),
    ("a_styled_away_group_hides_its_text",
     '<g display="none"><text>Four words are here now</text></g>', set()),
    ("a_styled_away_tspan_hides_only_itself",
     '<text><tspan>Flat</tspan><tspan visibility="hidden">reads faster than'
     "</tspan><tspan>nested</tspan></text>", set()),
    ("aria_hidden_text_is_still_visible",
     '<text aria-hidden="true">Four words are here now</text>', {"long"}),
    ("a_hidden_element_in_a_foreign_object_does_not_hide_the_rest",
     '<foreignObject><div style="display:none">x</div>'
     "<div>Four words are here now</div></foreignObject>", {"long"}),
    ("inline_spans_in_a_foreign_object_are_separate_words",
     "<foreignObject><div><span>Flat</span><span>reads</span>"
     "<span>faster</span><span>than</span></div></foreignObject>",
     {"long"}),
    ("words_joined_by_slashes_are_separate_words",
     texts("flat/nested/both/neither"), {"long"}),
    ("a_hyphenated_word_is_one_word", texts("well-known flat-layout"),
     set()),
    ("a_title_inside_a_text_is_the_accessible_name",
     '<text>Flat<title>Four words are here now</title> Nested</text>',
     set()),
    ("text_around_a_title_stays_two_words",
     "<text>Flat<title>name</title>Nested</text>", set()),
]


@pytest.mark.parametrize("name,inner,expected", LONG_ROWS,
                         ids=[r[0] for r in LONG_ROWS])
def test_a_text_run_in_a_picture_is_a_label_of_at_most_three_words(
        name, inner, expected):
    """Adversarial where: a 4-word text passes, a 3-word text fails, a
    sentence broken over tspans or placed in a foreignObject slips past, or
    the accessible name counts as visible text."""
    problems = picture_problems(card_html(svg(inner)))
    assert kinds(problems) == expected, problems


def test_the_long_text_message_names_the_card_and_says_what_to_do():
    """Adversarial where: the message leaves out the card, the offending
    words or the instruction, so the agent cannot act on it."""
    problems = picture_problems(card_html(svg(texts(
        "Read the index first", "Write new rows now"))))
    [problem] = problems
    assert "card c-test" in problem
    assert "Read the index first" in problem and "Write new rows now" in problem
    assert "1 to 3 words" in problem
    assert "not a picture" in problem


def test_many_long_texts_are_listed_in_one_problem_with_a_count():
    """Adversarial where: a picture of ten sentence boxes prints ten
    problem lines, or none."""
    boxes = texts(*["one two three four %d" % n for n in range(10)])
    [problem] = picture_problems(card_html(svg(boxes)))
    assert "10 texts" in problem and "and 7 more" in problem


def test_a_four_row_list_of_sentence_boxes_fails():
    """Adversarial where: sentences placed inside boxes pass as a picture."""
    rows = "".join(
        '<rect x="1" y="%d" width="38" height="4"/><text x="2" y="%d">%s'
        "</text>" % (n * 5, n * 5 + 3, sentence)
        for n, sentence in enumerate([
            "The flat layout reads faster",
            "The nested layout reads slower",
            "Both layouts hold the same files",
            "The import must finish at night"]))
    problems = picture_problems(card_html(svg(rows, shapes="")))
    assert "long" in kinds(problems), problems


# ----- drawn shapes

SHAPE_ROWS = [
    ("two_rects_fail", '<rect width="1" height="1"/>' * 2, {"draws"}),
    ("three_rects_pass", '<rect width="1" height="1"/>' * 3, set()),
    ("no_shape_fails", "", {"draws"}),
    ("text_is_not_a_shape", texts("Flat", "Nested", "Both", "Neither"),
     {"draws"}),
    ("an_image_is_not_a_shape", '<image href="data:image/png;base64,AA"/>' * 3,
     {"draws"}),
    ("a_group_is_not_a_shape", "<g></g><g></g><g></g>", {"draws"}),
    ("mixed_shapes_pass",
     '<rect width="1" height="1"/><circle r="1"/><path d="M0 0L1 1"/>',
     set()),
    ("ellipse_line_polyline_polygon_use_count",
     '<ellipse rx="1" ry="1"/><line x2="1"/><polyline points="0,0 1,1"/>'
     '<polygon points="0,0 1,1 2,0"/><use href="#x"/>', set()),
    ("shapes_nested_in_groups_count",
     '<g><rect width="1" height="1"/><g><circle r="1"/></g></g>'
     '<line x2="1"/>', set()),
]


@pytest.mark.parametrize("name,shapes,expected", SHAPE_ROWS,
                         ids=[r[0] for r in SHAPE_ROWS])
def test_a_picture_draws_at_least_three_shapes_besides_its_text(
        name, shapes, expected):
    """Adversarial where: text, images or groups count as drawn shapes, or
    a picture with exactly 3 shapes is refused."""
    problems = picture_problems(card_html(svg("", shapes=shapes)))
    assert kinds(problems) == expected, problems


def test_the_shape_message_names_the_card_and_says_what_to_do():
    """Adversarial where: the message leaves out the card, the count or the
    instruction."""
    [problem] = picture_problems(card_html(svg("", shapes=THREE_RECTS[:28])))
    assert "card c-test" in problem
    assert "1 shape besides" in problem
    assert "at least 3" in problem
    assert "Draw the idea" in problem


# ----- overlap with the card's words

def cover(words):
    return texts(*words.split())


OVERLAP_ROWS = [
    ("four_of_ten_is_the_limit_and_passes", "alpha bravo charlie delta",
     set()),
    ("five_of_ten_fails", "alpha bravo charlie delta echo", {"restates"}),
    ("all_ten_fail", KEY_WORDS, {"restates"}),
    ("case_is_ignored", "ALPHA Bravo CHARLIE dElTa EcHo", {"restates"}),
    ("punctuation_is_stripped",
     "alpha! (bravo) charlie, delta: echo.", {"restates"}),
    ("a_plural_is_the_same_word", "alphas bravos charlies deltas echos",
     {"restates"}),
    ("words_the_card_lacks_do_not_count",
     "alpha bravo charlie delta kilo lima mike", set()),
]


@pytest.mark.parametrize("name,words,expected", OVERLAP_ROWS,
                         ids=[r[0] for r in OVERLAP_ROWS])
def test_the_pictures_words_may_cover_at_most_forty_percent_of_the_cards(
        name, words, expected):
    """Adversarial where: the 40% limit is inclusive instead of exclusive, or
    case, punctuation or a plural hides a repeated word."""
    problems = picture_problems(card_html(svg(cover(words))))
    assert kinds(problems) == expected, problems


def test_a_card_restated_as_short_pieces_fails_on_overlap():
    """Adversarial where: cutting the headline into three-word texts dodges
    both the length rule and the overlap rule."""
    pieces = texts("alpha bravo charlie", "delta echo foxtrot",
                   "golf hotel india", "juliet")
    problems = picture_problems(card_html(svg(pieces)))
    assert kinds(problems) == {"restates"}, problems


def test_a_sentence_cut_into_two_word_texts_fails_on_overlap():
    """Adversarial where: a sentence broken into many tiny runs is read as
    labels."""
    pieces = texts("alpha bravo", "charlie delta", "echo foxtrot",
                   "golf hotel")
    assert kinds(picture_problems(card_html(svg(pieces)))) == {"restates"}


def test_a_picture_sharing_fewer_than_four_words_never_restates_the_card():
    """Adversarial where: the labels of a 3-word card, all three of them its
    own words, are refused as a restatement."""
    headline = "alpha bravo charlie"
    problems = picture_problems(card_html(
        svg(texts("alpha", "bravo", "charlie")), headline=headline))
    assert problems == []


def test_four_shared_words_of_a_short_card_do_restate_it():
    """Adversarial where: the floor of 4 shared words lets a 5-word card be
    copied whole."""
    problems = picture_problems(card_html(
        svg(cover("alpha bravo charlie delta")),
        headline="alpha bravo charlie delta echo"))
    assert kinds(problems) == {"restates"}, problems


def test_the_body_text_counts_toward_the_cards_words():
    """Adversarial where: only the headline is compared, so a picture that
    copies the body passes."""
    body = "<p>kilo lima mike november oscar papa quebec romeo sierra</p>"
    problems = picture_problems(card_html(
        svg(cover("kilo lima mike november oscar papa quebec romeo")),
        body=body))
    assert kinds(problems) == {"restates"}, problems


def test_stopwords_and_numbers_are_not_counted():
    """Adversarial where: shared small words or numbers push a chart over the
    limit, or count toward the card's words."""
    headline = ("the alpha and bravo of charlie to delta in echo foxtrot golf "
                "hotel india juliet 12 400 31")
    labels = texts("the", "and", "of", "to", "in", "12", "400", "alpha",
                   "bravo", "charlie", "delta")
    assert picture_problems(card_html(svg(labels), headline=headline)) == []


def test_the_accessible_name_may_restate_the_card():
    """Adversarial where: the title, desc and aria-label are scored as
    picture text."""
    name = KEY_WORDS
    markup = card_html(svg(
        "<desc>%s</desc>%s" % (name, texts("Flat", "Nested")), title=name))
    assert picture_problems(markup) == []


def test_text_of_the_card_inside_the_picture_is_not_counted_as_card_words():
    """Adversarial where: the picture's own words enlarge the card's word
    set, so a copy shows a smaller share."""
    markup = card_html(svg(cover(
        "alpha bravo charlie delta echo kilo lima mike november oscar papa "
        "quebec romeo sierra tango")))
    assert kinds(picture_problems(markup)) == {"restates"}


def test_the_answer_field_words_are_not_the_cards_words():
    """Adversarial where: the Yes, No and Not sure choices of a question
    card shrink the share a picture covers."""
    fieldset = ('<fieldset data-answer-id="c-test"><label><input '
                'type="radio">alpha bravo charlie delta echo foxtrot golf '
                "hotel india juliet kilo lima mike november oscar papa "
                "quebec romeo sierra tango</label></fieldset>")
    markup = card_html(svg(cover("alpha bravo charlie delta echo")),
                       body=fieldset)
    assert kinds(picture_problems(markup)) == {"restates"}, markup


def test_the_overlap_message_names_the_card_and_says_what_to_do():
    """Adversarial where: the message leaves out the card, the share or the
    instruction."""
    [problem] = picture_problems(card_html(svg(cover(KEY_WORDS))))
    assert "card c-test" in problem
    assert "100%" in problem and "40%" in problem
    assert "restates the card's text" in problem
    assert "shapes" in problem


# ----- charts that pass

def test_a_waffle_chart_with_three_one_word_legend_labels_passes():
    """Adversarial where: a real chart is refused because it holds many
    shapes and a legend that names the card's own topic."""
    cells = "".join('<rect x="%d" y="%d" width="3" height="3"/>'
                    % (col * 4, row * 4) for row in range(5)
                    for col in range(10))
    legend = texts("Flat", "Nested", "Both")
    markup = card_html(
        svg(legend, shapes=cells),
        headline="The flat layout read 400 files in 12 seconds while the "
                 "nested layout took 31 seconds")
    assert picture_problems(markup) == []


def test_a_bar_chart_with_numbers_passes():
    """Adversarial where: numbers in the picture count as words that repeat
    the card, or as long text."""
    bars = ('<rect x="2" y="2" width="12" height="4"/>'
            '<rect x="2" y="8" width="31" height="4"/>'
            '<line x1="2" y1="0" x2="2" y2="14"/>')
    labels = texts("alpha", "bravo", "charlie", "delta", "12", "31", "400")
    markup = card_html(svg(labels, shapes=bars),
                       headline=KEY_WORDS + " 12 31 400")
    assert picture_problems(markup) == []


def test_a_diagram_with_exactly_three_word_labels_passes():
    """Adversarial where: the 3-word limit is applied as 'under 3'."""
    boxes = ('<rect x="1" y="1" width="12" height="6"/>'
             '<rect x="20" y="1" width="12" height="6"/>'
             '<line x1="13" y1="4" x2="20" y2="4"/>')
    labels = texts("Read the index", "Write new rows")
    markup = card_html(svg(labels, shapes=boxes),
                       headline="The import runs nightly on the shared disk")
    assert picture_problems(markup) == []


def test_an_image_picture_is_not_read_for_text():
    """Adversarial where: a png picture fails for having no readable shapes
    or text."""
    png = ('<img id="p" alt="A chart" src="data:image/png;base64,'
           'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4'
           'DwABBAEAX+XDSwAAAABJRU5ErkJggg==">')
    assert picture_problems(card_html(png)) == []


def test_each_picture_of_a_card_is_checked_on_its_own():
    """Adversarial where: only the first picture of a card is checked, so a
    second picture of sentences passes."""
    good = svg(texts("Flat", "Nested"))
    bad = svg(texts("Read the index first"), title="Second")
    problems = picture_problems(card_html(good + bad))
    assert kinds(problems) == {"long"}, problems


# ----- the command on a page

SENTENCE_BOXES = (
    '<svg id="pic-finding" role="img" aria-label="Four boxes" '
    'viewBox="0 0 40 20"><title>Four boxes</title>'
    '<g class="node" id="node-flat"><rect x="1" y="1" width="12" height="4"/>'
    '<text x="2" y="3">Flat took twelve seconds</text></g>'
    '<g class="node" id="node-nested"><rect x="1" y="6" width="12" '
    'height="4"/><text x="2" y="8">Nested took thirty one seconds</text></g>'
    '<g class="edge" id="edge-compare"><line x1="13" y1="7" x2="14" y2="7"/>'
    "</g></svg>")

BAR_CHART = (
    '<svg id="pic-finding" role="img" aria-label="Two bars, flat shorter" '
    'viewBox="0 0 40 20"><title>Two bars, flat shorter</title>'
    '<g class="node" id="node-flat"><rect x="1" y="1" width="12" height="4"/>'
    '<text x="14" y="3">12 s</text></g>'
    '<g class="node" id="node-nested"><rect x="1" y="6" width="31" '
    'height="4"/><text x="33" y="8">31 s</text></g>'
    '<g class="edge" id="edge-compare"><line x1="1" y1="0" x2="1" y2="12"/>'
    "</g></svg>")


def test_the_command_fails_a_card_of_sentence_boxes_and_names_the_card(
        build_repo):
    """Adversarial where: the check passes the page, or prints a problem that
    does not name the card or what to do."""
    run = run_check(build_repo, replace_svg(
        load_page(), "pic-finding", SENTENCE_BOXES))
    assert run.code == 1, run.out
    assert "card c-finding" in run.out
    assert "not a picture" in run.out


def test_the_command_passes_a_bar_chart_with_short_labels(build_repo):
    """Adversarial where: a chart of bars and numbers is refused."""
    run = run_check(build_repo, replace_svg(
        load_page(), "pic-finding", BAR_CHART))
    assert run.code == 0, run.out


def test_the_command_names_every_failing_card(build_repo):
    """Adversarial where: the check stops at the first card with a bad
    picture."""
    html = replace_svg(load_page(), "pic-finding", SENTENCE_BOXES)
    html = replace_svg(html, "pic-idea", (
        '<svg id="pic-idea" role="img" aria-label="Thin" viewBox="0 0 4 4">'
        '<rect width="1" height="1"/></svg>'))
    run = run_check(build_repo, html)
    assert run.code == 1, run.out
    assert "card c-finding" in run.out and "card c-idea" in run.out
