"""Each guess's "Is this right?" answer sits right after that guess on the
page, also when one text item holds several guesses."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import decklib  # noqa: E402


def _card(text):
    return {"id": "c1", "part": "finding", "headline": "Garden beds",
            "text": text, "ask_guesses": "yes"}


def _order(html_text):
    marks = re.finditer(
        r'<span class="guess"|data-answer-id="([^"]+)"', html_text)
    return ["guess" if m.group(1) is None else m.group(1) for m in marks]


def test_each_answer_follows_its_own_guess_in_one_item():
    text = [{"label": "Points:", "text":
             "Beds face south [guess: bed 1 gets sun] and the tap "
             "[guess: the tap is near] then the shed [guess: shed holds "
             "tools] at the end."}]
    page = decklib._render_card(_card(text), "rec", "abc", None)
    assert _order(page) == ["guess", "c1.g1", "guess", "c1.g2",
                            "guess", "c1.g3"]
    assert "at the end." in page
    assert page.index("at the end.") > page.index('data-answer-id="c1.g3"')
    assert page.count("<strong>Points:</strong>") == 1


def test_answer_ids_keep_counting_across_items():
    text = ["One [guess: a] two [guess: b]", "Three [guess: c]"]
    page = decklib._render_card(_card(text), "rec", "abc", None)
    assert _order(page) == ["guess", "c1.g1", "guess", "c1.g2",
                            "guess", "c1.g3"]


def test_single_guess_item_renders_as_before():
    text = ["Only one [guess: lone point] here."]
    page = decklib._render_card(_card(text), "rec", "abc", None)
    assert page.count("<p>") == 1
    assert page.index("here.") < page.index('data-answer-id="c1.g1"')


def test_no_piece_is_an_empty_paragraph():
    text = ["[guess: a][guess: b]"]
    page = decklib._render_card(_card(text), "rec", "abc", None)
    assert "<p></p>" not in page
    assert _order(page) == ["guess", "c1.g1", "guess", "c1.g2"]


def test_a_question_card_shows_its_answer_right_after_the_question():
    card = {"id": "q1", "part": "question",
            "headline": "Which bed gets the tomatoes?",
            "picture": "<svg><rect/><rect/><rect/></svg>",
            "text": ["North: more sun.", "South: near the tap.",
                     "Nobody measured the shade [guess: south is shadier]"],
            "choices": ["North", "South"], "recommended": "North",
            "ask_guesses": "yes"}
    page = decklib._render_card(card, "rec", "abc", None)
    question_end = page.index("</h2>")
    answer = page.index('data-answer-id="q1"')
    assert question_end < answer < page.index('class="picture"')
    assert answer < page.index("North: more sun.")
    assert page.index('data-answer-id="q1"') < page.index('data-answer-id="q1.g1"')
    assert page.count('data-answer-id="q1"') == 1


def test_an_options_card_shows_its_pick_right_after_the_question():
    card = {"id": "q2", "part": "question", "headline": "Which layout?",
            "text": ["Two layouts were drawn."],
            "options": [{"id": "flat", "kind": "text", "text": "Flat"},
                        {"id": "raised", "kind": "text", "text": "Raised"}]}
    page = decklib._render_card(card, "rec", "abc", None)
    assert page.index("</h2>") < page.index('data-answer-id="q2"') < page.index(
        "Two layouts were drawn.")
