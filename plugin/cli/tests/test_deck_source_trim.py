"""Spaces around card text carry no meaning: the card list drops them when it
is read and stored, so an editor that trims line ends cannot make a correct
card file differ from its page.

Adversarial where: a card list that keeps trailing spaces writes them into the
card file, and a hook that trims the file then makes `deck check` fail on a
page nobody changed; a trim of only the ends of a value leaves a space before
a line break in a multi-line paragraph or picture.
"""

import re

from .test_deck_build import build, create_project, load_cards, pick_card, read_cards, run_deck
from .test_deck_source import CARD_FILE_PATH, card_file_of


def padded_cards():
    doc = load_cards()
    card = pick_card(doc, "c-question")
    card["headline"] = "  " + card["headline"] + "   "
    card["text"][0] = " " + card["text"][0] + "  "
    card["text"].append("first line   \nsecond line \nthird line")
    card["picture"] = card["picture"].replace("><", ">  \n  <", 1) + "  "
    return doc


def test_a_card_list_is_stored_without_spaces_around_its_text(tmp_path):
    project = create_project(tmp_path)
    run = build(project, padded_cards())
    assert run.code == 0, run.out
    text = card_file_of(project).read_text(encoding="utf-8")
    assert not [ln for ln in text.split("\n") if ln != ln.rstrip()], CARD_FILE_PATH
    stored = pick_card(read_cards(project), "c-question")
    assert stored["headline"] == stored["headline"].strip()
    assert stored["text"][-1] == "first line\nsecond line\nthird line"
    assert stored["text"][0] == stored["text"][0].strip()
    assert not re.search(r"[ \t]\n", stored["picture"])


def test_a_card_file_that_lost_its_trailing_spaces_still_checks_and_rebuilds(
        tmp_path):
    project = create_project(tmp_path)
    assert build(project, padded_cards()).code == 0
    card_file = card_file_of(project)
    page_bytes = project.page.read_bytes()
    spaced = "\n".join(
        ln + " " if ln and not ln.startswith(("```", "---")) else ln
        for ln in card_file.read_text(encoding="utf-8").split("\n"))
    card_file.write_bytes(spaced.encode("utf-8"))
    checked = run_deck(project, "check", str(project.page))
    assert checked.code == 0, checked.out

    trimmed = "\n".join(
        ln.rstrip() for ln in spaced.split("\n")).encode("utf-8")
    card_file.write_bytes(trimmed)
    checked = run_deck(project, "check", str(project.page))
    assert checked.code == 0, checked.out
    project.page.unlink()
    rebuilt = run_deck(project, "build", str(card_file))
    assert rebuilt.code == 0, rebuilt.out
    assert project.page.read_bytes() == page_bytes
