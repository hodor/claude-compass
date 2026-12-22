"""Tests for a card that lists options: a choice between pictures, texts or
videos.

A card may hold `options`, a list of `{id, kind, src | text, label}` with `kind`
one of `picture`, `text` or `video`. The page draws the card's choice as an
answer fieldset (`data-answer-id` the card id) that carries `data-widget="choice"`
and `data-options` (the options as JSON) for the review layer, and holds a radio
for each option (the value the option id) and a text field for a page without
the layer. The card file holds each option as one `option:` line of JSON, and
`compass deck build` accepts that file again.
"""
import copy
import html as html_module
import json
import re

import pytest

import cardsourcelib
from .test_deck_build import build, create_project, load_cards, pick_card, read_html, run_deck

OPTIONS = [
    {"id": "opt-flat", "kind": "picture", "src": "pic/flat.png", "label": "Flat layout"},
    {"id": "opt-keep", "kind": "text", "text": "Keep the nested layout as it is"},
    {"id": "opt-clip", "kind": "video", "src": "clip/walk.mp4", "label": "Walkthrough"},
]


def doc_with_options(options=None):
    doc = load_cards()
    pick_card(doc, "c-question")["options"] = copy.deepcopy(OPTIONS if options is None else options)
    return doc


@pytest.fixture
def project(tmp_path):
    made = create_project(tmp_path)
    for option in OPTIONS:
        if "src" in option:
            named = made.record.parent / option["src"]
            named.parent.mkdir(parents=True, exist_ok=True)
            named.write_bytes(b"media")
    return made


def fieldset_of(page, card_id):
    found = re.search(r'<fieldset class="answer" data-answer-id="%s"[^>]*>.*?</fieldset>' % re.escape(card_id), page, re.S)
    assert found, "the page holds no answer for %s" % card_id
    return found.group(0)


def test_a_card_with_options_builds_a_choice_fieldset_the_layer_can_draw(project):
    """Adversarial where: the options are dropped from the page, the radio
    values are the labels (so the answer names a phrase and not an option), the
    JSON the layer reads is not the options as given, or the page loses the
    plain radios and text field a page without the layer needs."""
    run = build(project, doc_with_options())
    assert run.code == 0, run.out
    fieldset = fieldset_of(read_html(project), "c-question")
    assert 'data-widget="choice"' in fieldset
    listed = re.search(r'data-options="([^"]*)"', fieldset)
    assert json.loads(html_module.unescape(listed.group(1))) == OPTIONS
    assert re.findall(r'<input type="radio" name="[^"]*" value="([^"]*)"', fieldset) == ["opt-flat", "opt-keep", "opt-clip"]
    assert "Flat layout" in fieldset and "Keep the nested layout as it is" in fieldset and "Walkthrough" in fieldset
    assert "<textarea" in fieldset


def test_the_card_file_holds_each_option_on_one_line_and_builds_the_same_page(project):
    """Adversarial where: an option is lost or reordered by the card file, a
    non-ASCII label is written as an escape, or building from the file gives a
    different page than building from the list."""
    assert build(project, doc_with_options()).code == 0
    first = read_html(project)
    card_file = project.root / ".compass/plans/page.cards.md"
    text = card_file.read_text(encoding="utf-8")
    assert len([l for l in text.splitlines() if l.startswith("option: ")]) == 3
    assert cardsourcelib.read_markdown(text) == cardsourcelib.read_markdown(cardsourcelib.render_markdown(cardsourcelib.read_markdown(text)))
    assert run_deck(project, "build", ".compass/plans/page.cards.md").code == 0
    assert read_html(project) == first


def test_options_with_a_bad_shape_are_refused_and_name_the_option(project):
    """Adversarial where: a repeated id, an id with a space (it cannot be an
    answer's one word), an unknown kind, a picture with no src, a text with
    no text, a number for a field, or an empty list builds a page."""
    bad = {
        "two options with one id": [OPTIONS[0], {**OPTIONS[1], "id": "opt-flat"}],
        "id with a space": [{**OPTIONS[0], "id": "opt flat"}],
        "unknown kind": [{**OPTIONS[0], "kind": "audio"}],
        "picture with no src": [{"id": "p", "kind": "picture"}],
        "text with no text": [{"id": "t", "kind": "text", "label": "only a label"}],
        "a field that is a number": [{**OPTIONS[0], "label": 4}],
        "an empty list": [],
        "a field nothing declares": [{**OPTIONS[0], "colour": "red"}],
    }
    for label, options in bad.items():
        run = build(project, doc_with_options(options))
        assert run.code != 0, label
        assert "option" in run.out, (label, run.out)


def test_the_card_file_round_trips_options_exactly_and_refuses_what_it_cannot_hold():
    """Adversarial where: read and render disagree for options (text with a
    quote or a non-ASCII letter), an option line with invalid JSON is read, or
    a card holds options the file cannot write."""
    doc = {"record": "a.md", "title": "t", "round": 1, "commit": "x", "used_ids": [],
           "cards": [{"id": "c-1", "part": "question", "headline": "H", "text": ["p"], "sources": [],
                      "options": [{"id": "a", "kind": "text", "text": "say \"hi\" caf\u00e9"}, *OPTIONS]}]}
    text = cardsourcelib.render_markdown(doc)
    assert cardsourcelib.read_markdown(text) == doc
    assert cardsourcelib.render_markdown(cardsourcelib.read_markdown(text)) == text
    with pytest.raises(ValueError):
        cardsourcelib.read_markdown(text.replace('option: {"id":"a"', "option: {not json", 1))
    for options in ([], [{"id": "a", "kind": "audio", "src": "x"}], [{"id": "a", "kind": "text"}], ["a"]):
        broken = copy.deepcopy(doc)
        broken["cards"][0]["options"] = options
        with pytest.raises(ValueError):
            cardsourcelib.render_markdown(broken)
