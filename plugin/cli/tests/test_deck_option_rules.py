"""Rules a card with options follows: it may name an option as the one to go
with, it lists options or choices and not both, and no two answers on a page
share an id."""
import copy
import re

import pytest

from .test_deck_build import build, create_project, load_cards, pick_card, read_html
from .test_deck_options import OPTIONS, doc_with_options, fieldset_of


@pytest.fixture
def project(tmp_path):
    return create_project(tmp_path)


def test_recommended_names_an_option_id_and_the_page_marks_it(project):
    """Adversarial where: a card with options refuses its own option id as
    the recommended one (the check reads the default Yes, No, Not sure), or the
    build accepts it and the page never carries it for Go with recommended."""
    doc = doc_with_options()
    pick_card(doc, "c-question")["recommended"] = "opt-keep"
    run = build(project, doc)
    assert run.code == 0, run.out
    assert 'data-recommended="opt-keep"' in fieldset_of(read_html(project), "c-question")


def test_recommended_that_is_not_an_option_id_is_refused(project):
    """Adversarial where: a recommendation of a default word (Yes) or a label
    on a card with options builds a page whose recommended pick matches no
    tile."""
    for word in ("Yes", "Flat layout", "opt-nowhere"):
        doc = doc_with_options()
        pick_card(doc, "c-question")["recommended"] = word
        run = build(project, doc)
        assert run.code != 0, word
        assert "recommended" in run.out and "option" in run.out, run.out


def test_a_card_with_choices_and_options_is_refused(project):
    """Adversarial where: the page keeps the options and drops the choices
    without a word, so the author's choices never show."""
    doc = doc_with_options()
    pick_card(doc, "c-question")["choices"] = ["Flat", "Nested"]
    run = build(project, doc)
    assert run.code != 0
    assert "choices" in run.out and "options" in run.out, run.out


def test_two_answers_with_one_id_are_refused(project):
    """Adversarial where: a card whose id reads as another card's guess id
    (c-question.g1) gives two answer fields one id, and the layer makes a
    widget for the first only."""
    doc = load_cards()
    question = pick_card(doc, "c-question")
    question["text"] = ["A claim. [guess: the disk was idle]"]
    question["ask_guesses"] = "yes"
    twin = copy.deepcopy(question)
    twin["id"] = "c-question.g1"
    twin["headline"] = "A second question that reuses the guess id."
    twin["text"] = []
    doc["cards"].append(twin)
    run = build(project, doc)
    assert run.code != 0
    assert "answer id" in run.out and "c-question.g1" in run.out, run.out
