"""Tests for a card whose video options play in step.

A card with `"sync": true` lists at least two video options. Its answer
fieldset carries `data-sync="yes"` for the review layer, and the card file
holds the field as a `sync: yes` line.
"""
import copy

import pytest

import cardsourcelib
from .test_deck_build import build, create_project, load_cards, pick_card, read_html, run_deck
from .test_deck_options import fieldset_of

VIDEOS = [
    {"id": "before", "kind": "video", "src": "data:video/webm;base64,GkXfow==", "label": "Before"},
    {"id": "after", "kind": "video", "src": "data:video/webm;base64,GkXfow==", "label": "After"},
    {"id": "neither", "kind": "text", "text": "Neither of the two"},
]


def make_doc(options=VIDEOS, **fields):
    doc = load_cards()
    card = pick_card(doc, "c-question")
    card["options"] = copy.deepcopy(options)
    card.update(fields)
    return doc


@pytest.fixture
def project(tmp_path):
    return create_project(tmp_path)


def test_a_synced_video_card_marks_its_fieldset_and_keeps_every_option(project):
    """Adversarial where: the field is dropped from the page, every card with
    videos is marked, or the synced card loses the radio of an option."""
    run = build(project, make_doc(sync=True))
    assert run.code == 0, run.out
    fieldset = fieldset_of(read_html(project), "c-question")
    assert 'data-sync="yes"' in fieldset
    assert fieldset.count('type="radio"') == 3


@pytest.mark.parametrize("fields", [{}, {"sync": None}])
def test_a_video_card_without_the_field_is_not_synced(project, fields):
    """Adversarial where: an absent or null field syncs the card."""
    assert build(project, make_doc(**fields)).code == 0
    assert "data-sync" not in fieldset_of(read_html(project), "c-question")


def test_the_card_file_holds_the_field_and_builds_the_same_page(project):
    """Adversarial where: the card file loses the field, reads it as a word
    instead of true, or a second build from the file differs."""
    assert build(project, make_doc(sync=True)).code == 0
    first = read_html(project)
    text = (project.root / ".compass/plans/page.cards.md").read_text(encoding="utf-8")
    assert "sync: yes" in text.split("\n")
    read = cardsourcelib.read_markdown(text)
    assert pick_card(read, "c-question")["sync"] is True
    assert cardsourcelib.render_markdown(read) == text
    assert run_deck(project, "build", ".compass/plans/page.cards.md").code == 0
    assert read_html(project) == first


@pytest.mark.parametrize("line", ["sync: no", "sync: true", "sync: yes\nsync: yes"])
def test_a_card_file_with_another_sync_line_is_refused(project, line):
    """Adversarial where: any value reads as true, or a doubled line passes."""
    assert build(project, make_doc(sync=True)).code == 0
    text = (project.root / ".compass/plans/page.cards.md").read_text(encoding="utf-8")
    with pytest.raises(ValueError):
        cardsourcelib.read_markdown(text.replace("sync: yes", line))


@pytest.mark.parametrize("options, value", [
    (VIDEOS[1:], True),
    ([VIDEOS[2]], True),
    (None, True),
    (VIDEOS, False),
    (VIDEOS, "yes"),
    (VIDEOS, 1),
])
def test_sync_that_cannot_play_two_videos_is_refused(project, options, value):
    """Adversarial where: one video or none is "synced", or a value that is not
    true passes."""
    doc = make_doc(options, sync=value) if options else load_cards()
    if not options:
        pick_card(doc, "c-question")["sync"] = value
    run = build(project, doc)
    assert run.code != 0
    assert "sync" in run.out
