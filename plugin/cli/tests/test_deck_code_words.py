"""Tests for the code-name warning of `compass deck check`.

A card that shows a code name (a setting key, a command flag, a slash command,
a file name, a name in backticks, a joined name) without saying what it is
earns a warning. The warning never fails a page.

Adversarial themes: an explanation that sits beside one use of a name and is
taken to cover a different name; a colon after a code name taken as its
explanation; a name left unwarned because the rule only looks at the text and
not the labelled parts; words of the page's own interface ("Send to Compass")
and ordinary words ("install") warned as code; a warning that fails the page;
a quotation of the human's own words, six words or more, warned on.

The `plain_words` fixtures hold five cards that show code names and their
five rewrites in plain words; those tests call the rule directly. The page
tests build a page with the real launcher in a temporary git repository, as
the other deck tests do.
"""

import json
import re

import pytest

import plainlib

from .test_deck_build import (
    build,
    check_page,
    load_cards,
    pick_card,
    project,  # noqa: F401  (pytest fixture)
)
from .test_deck_check import TESTS_DIR

PLAIN_WORDS = TESTS_DIR / "fixtures" / "plain_words"


def read_card_text(card):
    """A fixture card's headline, plain paragraphs and labelled parts as the
    one string the page check reads."""
    parts = [card["headline"]]
    for item in card["text"]:
        parts.append(item if isinstance(item, str)
                     else item["label"] + " " + item["text"])
    return " ".join(parts)


def find_names(text):
    return [name for _, name in plainlib.find_code_names(text)]


def load_fixture_cards(name):
    return {card["id"]: card for card in json.loads(
        (PLAIN_WORDS / (name + ".json")).read_text(encoding="utf-8"))}


def test_a_card_with_a_setting_key_a_flag_and_a_slash_command_warns_on_all_three():
    """Adversarial where: the rule misses one of the three shapes in the card
    that asked for an editor setting, a flag and a slash command."""
    card = load_fixture_cards("originals")["q-open"]
    assert find_names(read_card_text(card)) == [
        "review_editor", "--editor", "/compass:update"]


def test_a_card_with_commands_and_a_file_name_warns_on_all_three():
    """Adversarial where: only setting keys are caught, so a command line and
    a card file name pass."""
    card = load_fixture_cards("originals")["q-research"]
    assert find_names(read_card_text(card)) == ["git log", "grep", ".cards.md"]


@pytest.mark.parametrize("card_id", ["q-rule", "q-band", "q-mark"])
def test_cards_of_plain_words_give_no_warning(card_id):
    """Adversarial where: plain words such as "Waiting on you" or a menu
    label are warned as code."""
    card = load_fixture_cards("originals")[card_id]
    assert plainlib.find_code_names(read_card_text(card)) == []


@pytest.mark.parametrize("card_id", ["q-open", "q-rule", "q-band", "q-mark",
                                     "q-research"])
def test_the_five_rewrites_give_no_warning(card_id):
    """Adversarial where: the rewritten cards, which a reader understood,
    still show a code name."""
    card = load_fixture_cards("rewrites")[card_id]
    assert plainlib.find_code_names(read_card_text(card)) == []


@pytest.mark.parametrize("text", [
    "Press install to add it.",
    "Press Send to Compass to send your answers.",
    "A re-open of the review shows the page again.",
    "The review editor is where reviews open.",
    "Say -- as a pause.",
], ids=["install", "send_to_compass", "hyphen_word", "two_words",
        "bare_dashes"])
def test_ordinary_words_and_page_labels_give_no_warning(text):
    """Adversarial where: the shapes are too loose, so an ordinary word, a
    page label, a hyphenated word or a bare double dash is warned."""
    assert plainlib.find_code_names(text) == []


@pytest.mark.parametrize("text,name", [
    ("Set review_editor to obsidian.", "review_editor"),
    ("Run it with --editor web.", "--editor"),
    ("Type /compass:update in the chat.", "/compass:update"),
    ("Open .cards.md beside the page.", ".cards.md"),
    ("Open notes.json beside the page.", "notes.json"),
    ("Press `Ctrl` to select.", "`Ctrl`"),
    ("The reviewEditor key is set.", "reviewEditor"),
    ("Use git log to see it.", "git log"),
], ids=["snake", "flag", "slash", "cards_file", "json_file", "backticks",
        "joined", "command"])
def test_each_code_shape_warns(text, name):
    """Adversarial where: one of the seven shapes is dropped from the rule."""
    assert find_names(text) == [name]


@pytest.mark.parametrize("text", [
    "Set review_editor (the setting that picks where reviews open).",
    "Set review_editor, the setting that picks where reviews open.",
    "Here review_editor means where a review opens.",
    "Here review_editor is the place a review opens.",
    "Here review_editor stands for the place a review opens.",
    "Look for the word review_editor on the page.",
    "A setting called review_editor picks where reviews open.",
], ids=["bracket", "clause", "means", "is", "stands_for", "the_word",
        "called"])
def test_a_name_the_card_explains_gives_no_warning(text):
    """Adversarial where: one of the explanation forms is not recognised, so
    a name the card explains is still warned."""
    assert plainlib.find_code_names(text) == []


@pytest.mark.parametrize("text", [
    "Set review_editor: obsidian in the settings.",
    "Add the line review_editor: browser.",
    "review_editor:\n  obsidian",
])
def test_a_colon_after_a_code_name_is_a_settings_line_not_an_explanation(text):
    """Adversarial where: a colon is taken as a gloss, so a settings line
    clears the name it shows."""
    assert find_names(text) == ["review_editor"]


def test_an_explanation_clears_only_its_own_name():
    """Adversarial where: one explained name clears every code name on the
    card, so the second unexplained name goes unwarned."""
    text = "Set review_editor (where reviews open) and then run --editor."
    assert find_names(text) == ["--editor"]


def test_an_explanation_clears_every_use_of_the_same_name():
    """Adversarial where: the explanation covers only the use beside it, so
    the first use of the name still warns."""
    text = ("Change review_editor now. Here review_editor means where a "
            "review opens.")
    assert plainlib.find_code_names(text) == []


def test_a_name_inside_backticks_is_warned_once_not_once_per_shape():
    """Adversarial where: a file name or setting key in backticks matches two
    shapes and is warned twice."""
    assert find_names("Open `notes.json` now.") == ["`notes.json`"]
    assert find_names("Open `review_editor` now.") == ["`review_editor`"]


def test_a_name_is_warned_once_however_often_it_appears():
    """Adversarial where: a name repeated three times gives three warnings."""
    assert find_names("review_editor, review_editor and review_editor.") == [
        "review_editor"]


def test_a_long_quotation_of_the_humans_words_is_not_warned_on():
    """Adversarial where: a six-word quotation of what the human said is
    judged as card text, or a five-word one is skipped."""
    six = 'You said "please show the review_editor setting again" before.'
    five = 'You said "show the review_editor setting" before.'
    assert plainlib.find_code_names(six) == []
    assert find_names(five) == ["review_editor"]


def test_the_warning_names_the_card_the_name_and_its_kind():
    """Adversarial where: the warning names neither the card nor the name, so
    the agent cannot find what to explain."""
    [warning] = plainlib.list_code_name_warnings("c-question", "Set review_editor.")
    assert "c-question" in warning
    assert '"review_editor"' in warning
    assert "setting key or code name" in warning


def test_a_card_with_no_code_name_gives_an_empty_warning_list():
    """Adversarial where: a card with no code name still gets one warning."""
    assert plainlib.list_code_name_warnings("c-question", "Press install.") == []


# ----- pages built and checked by the real launcher

def set_question_text(doc, text):
    pick_card(doc, "c-question")["text"] = text
    return doc


def test_a_page_with_a_code_name_builds_and_checks_with_a_warning(project):  # noqa: F811
    """Adversarial where: a code name fails the page instead of warning, or
    is warned about with no card named."""
    doc = set_question_text(
        load_cards(), ["Set review_editor to obsidian, then reload."])
    assert build(project, doc).code == 0
    run = check_page(project)
    assert run.code == 0, run.out
    assert 'code name "review_editor"' in run.out, run.out
    assert "c-question" in run.out, run.out
    assert "warn" in run.out.lower(), run.out


def test_a_name_inside_a_labelled_part_warns(project):  # noqa: F811
    """Adversarial where: only plain paragraphs are read, so a name in a
    labelled part ("Do this" and its text) goes unwarned."""
    doc = set_question_text(load_cards(), [
        {"label": "Do this", "text": "Run --editor web once."}])
    assert build(project, doc).code == 0
    run = check_page(project)
    assert run.code == 0, run.out
    assert 'code name "--editor"' in run.out, run.out


def test_a_name_in_the_headline_warns(project):  # noqa: F811
    """Adversarial where: the headline is left out of the text the rule
    reads."""
    doc = load_cards()
    pick_card(doc, "c-question")["headline"] = (
        "Does review_editor pick the right window?")
    assert build(project, doc).code == 0
    run = check_page(project)
    assert run.code == 0, run.out
    assert 'code name "review_editor"' in run.out, run.out


def test_an_explained_name_on_a_page_gives_no_code_name_warning(project):  # noqa: F811
    """Adversarial where: the page rule ignores the card's explanation that
    the text rule accepts."""
    doc = set_question_text(load_cards(), [
        "Set review_editor (the setting that picks where reviews open)."])
    assert build(project, doc).code == 0
    run = check_page(project)
    assert run.code == 0, run.out
    assert "code name" not in run.out, run.out


def test_a_colon_after_the_name_on_a_page_still_warns(project):  # noqa: F811
    """Adversarial where: the page rule counts a settings line as an
    explanation."""
    doc = set_question_text(load_cards(), ["Add review_editor: obsidian."])
    assert build(project, doc).code == 0
    run = check_page(project)
    assert run.code == 0, run.out
    assert 'code name "review_editor"' in run.out, run.out


def test_a_name_explained_on_another_card_still_warns_here(project):  # noqa: F811
    """Adversarial where: a page-wide search lets an explanation on one card
    clear the same name on a card that never explains it."""
    doc = load_cards()
    pick_card(doc, "c-question")["text"] = ["Set review_editor to obsidian."]
    pick_card(doc, "c-finding")["text"].append(
        "Here review_editor means where a review opens.")
    assert build(project, doc).code == 0
    run = check_page(project)
    assert run.code == 0, run.out
    warned = re.findall(r'card (\S+): the code name "review_editor"', run.out)
    assert warned == ["c-question"], run.out


def test_the_unchanged_fixture_page_has_no_code_name_warning(project):  # noqa: F811
    """Adversarial where: the rule warns on the ordinary cards of a page, so
    every page carries noise."""
    assert build(project, load_cards()).code == 0
    run = check_page(project)
    assert run.code == 0, run.out
    assert "code name" not in run.out, run.out
