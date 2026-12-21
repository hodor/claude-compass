"""A marked guess draws the "Waiting on you" mark on every card; its Right,
Wrong, Not sure answer is drawn only on a card whose `ask_guesses` is "yes".

Adversarial where: a guess on a card without the field still gets an answer
field or splits its paragraph; `deck check` fails such a card for a missing
answer; a card with the field loses its answers or its check; a value other
than "yes" is accepted; the card file drops the field or reads it back
changed."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cardsourcelib  # noqa: E402
import decklib  # noqa: E402

TEXT = ["Beds face south [guess: bed 1 gets sun] and the tap "
        "[guess: the tap is near] at the end."]


def _card(**extra):
    card = {"id": "c1", "part": "finding", "headline": "Garden beds",
            "text": list(TEXT)}
    card.update(extra)
    return card


def _problems(card_html):
    parser = decklib._PageParser()
    parser.feed('<section class="slide">%s</section>' % card_html)
    parser.close()
    parser.finish()
    problems = []
    decklib._check_answers(parser, problems)
    return parser, problems


def test_a_guess_on_a_card_without_the_field_shows_the_mark_and_no_answer():
    page = decklib._render_card(_card(), "rec", "abc", None)
    assert page.count('class="guess"') == 2
    assert page.count(decklib.WAITING_LABEL) == 2
    assert "data-answer-id" not in page
    assert "Is this right?" not in page
    assert "data-ask-guesses" not in page
    assert page.count("<p>") == 1, "the paragraph was cut at its guesses"
    assert decklib._answer_ids(_card()) == []


def test_a_card_without_the_field_passes_the_answer_check():
    parser, problems = _problems(
        decklib._render_card(_card(), "rec", "abc", None))
    assert parser.cards[0].guesses == 2
    assert problems == []


def test_a_card_that_asks_draws_one_answer_per_guess_and_checks_them():
    card = _card(ask_guesses="yes")
    page = decklib._render_card(card, "rec", "abc", None)
    assert 'data-ask-guesses="yes"' in page
    assert page.count("Is this right?") == 2
    assert decklib._answer_ids(card) == ["c1.g1", "c1.g2"]
    _, problems = _problems(page)
    assert problems == []
    start = page.index('<fieldset class="answer" data-answer-id="c1.g2"')
    stripped = page[:start] + page[page.index("</fieldset>", start) + 11:]
    _, problems = _problems(stripped)
    assert problems == ["card c1: the guess c1.g2 has no answer field"]


def test_a_question_card_keeps_its_own_answer_without_the_field():
    card = _card(part="question")
    assert decklib._answer_ids(card) == ["c1"]
    page = decklib._render_card(card, "rec", "abc", None)
    assert page.count("data-answer-id") == 1
    assert _problems(page)[1] == []


@pytest.mark.parametrize("value", ["no", "Yes", "", True, 1])
def test_a_value_other_than_yes_is_refused(value):
    with pytest.raises(decklib.DeckError, match="ask_guesses"):
        decklib._check_card_shape(_card(ask_guesses=value), 0)


def test_the_card_file_keeps_the_field_and_reads_it_back():
    doc = {"record": ".compass/plans/page.md", "title": "Beds", "round": 1,
           "commit": "a" * 40, "used_ids": ["c1", "c2"],
           "cards": [dict(_card(ask_guesses="yes"), sources=[]),
                     dict(_card(), id="c2", sources=[])]}
    text = cardsourcelib.render_markdown(doc)
    assert text.count("ask_guesses: yes") == 1
    assert cardsourcelib.read_markdown(text) == doc
