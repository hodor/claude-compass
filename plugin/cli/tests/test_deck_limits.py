"""Tests for the two size limits `compass deck check` and `deck build` apply
to a review page: at most 12 cards on a page and at most 60 words on a card,
counted below its headline.

Adversarial themes: a limit applied as "less than" or "at least", so a page of
12 cards is refused or one of 13 passes (likewise 60 and 61 words); labelled
parts left out of the word count; the headline counted inside the card's
words; words of a picture or of an answer widget counted as card words; a
refused build that still replaces the earlier page; a message that names
neither the card nor the count.

Pages are built by the real launcher in a temporary git repository holding
`fixtures/deck/page.md`, as the other deck tests do. The `plain_words`
fixtures hold six sample card lists and two sets of five question cards;
their tests read files only.
"""

import json
import re

import pytest

from .test_deck_build import (
    build,
    check_page,
    clone_card,
    load_cards,
    pick_card,
    project,  # noqa: F401  (pytest fixture)
)
from .test_deck_check import TESTS_DIR, write_text

PLAIN_WORDS = TESTS_DIR / "fixtures" / "plain_words"
CARD_LIMIT = 12
CARD_WORD_LIMIT = 60
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def words(count, word="layout"):
    return " ".join([word] * count)


def doc_with_cards(count):
    """The fixture card list grown to `count` cards by cloning its finding."""
    doc = load_cards()
    finding = pick_card(doc, "c-finding")
    number = 0
    while len(doc["cards"]) < count:
        number += 1
        doc["cards"].append(clone_card(finding, "v%d" % number))
    assert len(doc["cards"]) == count
    return doc


def question_text(doc, text):
    pick_card(doc, "c-question")["text"] = text
    return doc


@pytest.mark.parametrize("count,expected", [(12, 0), (13, 1)],
                         ids=["twelve_cards_build", "thirteen_cards_fail"])
def test_a_page_holds_at_most_twelve_cards(project, count, expected):  # noqa: F811
    """Adversarial where: the card limit is applied as 12 or more or as more
    than 13, so a page of exactly 12 cards is refused or one of 13 builds."""
    run = build(project, doc_with_cards(count))
    assert run.code == expected, run.out
    assert project.page.exists() == (expected == 0)
    if expected:
        assert "13 cards" in run.out and "12" in run.out, run.out


def test_the_card_count_message_says_to_simplify_or_split(project):  # noqa: F811
    """Adversarial where: the refusal gives a number and no way forward."""
    run = build(project, doc_with_cards(CARD_LIMIT + 1))
    assert run.code == 1, run.out
    assert "simpler" in run.out and "another" in run.out, run.out


@pytest.mark.parametrize("count,expected", [(60, 0), (61, 1)],
                         ids=["sixty_words_pass", "sixty_one_words_fail"])
def test_a_card_holds_at_most_sixty_words_below_its_headline(
        project, count, expected):  # noqa: F811
    """Adversarial where: the word limit is applied as 60 or more or as more
    than 61, so a card of exactly 60 words is refused or one of 61 passes. The
    card is a question, so its answer widget must not add words."""
    doc = question_text(load_cards(), [words(count)])
    run = build(project, doc)
    assert run.code == expected, run.out
    if expected:
        assert "c-question" in run.out and "61" in run.out, run.out
        assert "60" in run.out, run.out


def test_words_in_labelled_parts_count(project):  # noqa: F811
    """Adversarial where: only plain paragraphs are counted, so a card whose
    words sit in a labelled part ("What was done." and its text) gets past the
    limit. A label of 3 words plus 57 words makes 60; 58 makes 61."""
    ok = question_text(load_cards(), [
        {"label": "What was done.", "text": words(57)}])
    assert build(project, ok).code == 0
    over = question_text(load_cards(), [
        {"label": "What was done.", "text": words(58)}])
    run = build(project, over)
    assert run.code == 1, run.out
    assert "c-question" in run.out and "61" in run.out, run.out


def test_words_split_over_paragraphs_and_parts_are_added(project):  # noqa: F811
    """Adversarial where: the limit is applied to each paragraph, so a card of
    four 20-word paragraphs passes."""
    doc = question_text(load_cards(), [words(20)] * 4)
    run = build(project, doc)
    assert run.code == 1, run.out
    assert "80" in run.out, run.out


def test_the_headline_is_not_counted_as_card_words(project):  # noqa: F811
    """Adversarial where: the headline words are added to the card's, so a
    25-word headline over 60 words of text is refused."""
    doc = question_text(load_cards(), [words(60)])
    pick_card(doc, "c-question")["headline"] = "Flat " + words(23) + " layout."
    run = build(project, doc)
    assert run.code == 0, run.out


def test_picture_words_are_not_card_words(project):  # noqa: F811
    """Adversarial where: the words a picture shows are counted, so a
    labelled diagram makes a short card too long."""
    doc = load_cards()
    card = pick_card(doc, "c-question")
    card["text"] = [words(10)]
    card["picture"] = card["picture"].replace(
        "</svg>", "".join('<text x="2" y="%d">label</text>' % n
                          for n in range(80)) + "</svg>")
    run = build(project, doc)
    assert run.code == 0, run.out


def test_a_refused_build_leaves_the_earlier_page_in_place(project):  # noqa: F811
    """Adversarial where: a build over a limit replaces or removes the page
    already built, or removes its card file."""
    assert build(project, load_cards()).code == 0
    before = project.page.read_bytes()
    source = project.page.with_name(project.page.stem + ".cards.md")
    source_before = source.read_bytes()
    run = build(project, doc_with_cards(CARD_LIMIT + 1))
    assert run.code == 1, run.out
    assert project.page.read_bytes() == before
    assert source.read_bytes() == source_before


def test_deck_check_refuses_a_page_over_the_word_limit(project):  # noqa: F811
    """Adversarial where: the limit holds in `deck build` only, so a page
    edited by hand to a longer card passes `deck check`."""
    assert build(project, load_cards()).code == 0
    page = project.page.read_text(encoding="utf-8")
    anchor = "<p>Both layouts hold the same files"
    assert page.count(anchor) == 1
    longer = page.replace(anchor, "<p>%s</p>\n%s" % (words(CARD_WORD_LIMIT),
                                                      anchor))
    write_text(project.page, longer)
    run = check_page(project)
    assert run.code == 1, run.out
    assert "c-question" in run.out, run.out


def test_the_fixture_folder_holds_the_six_pages_and_both_card_sets():
    """Adversarial where: a page is left out of the copy, or a set loses its
    record of where it came from."""
    sources = json.loads((PLAIN_WORDS / "sources.json").read_text(
        encoding="utf-8"))
    assert len(sources["pages"]) == 6
    for entry in sources["pages"]:
        doc = json.loads((PLAIN_WORDS / entry["file"]).read_text(
            encoding="utf-8"))
        assert len(doc["cards"]) == entry["cards"], entry["file"]
        assert doc["commit"] == entry["commit"], entry["file"]
        assert entry["page"].endswith(".html")
    for name in ("originals.json", "rewrites.json"):
        assert name in sources["sets"]
        assert sources["sets"][name]["commit"]
        assert len(json.loads((PLAIN_WORDS / name).read_text(
            encoding="utf-8"))) == 5


def test_the_fixture_folder_holds_no_home_path_and_no_session_id():
    """Adversarial where: a copied card set carries a user's home folder or a
    session id into the repository."""
    for path in PLAIN_WORDS.rglob("*"):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"Users[\\/]|/home/|(?<![A-Za-z])[A-Za-z]:[\\/]",
                             text), path
        assert not UUID.search(text), path


def test_the_sample_pages_show_why_the_limits_exist():
    """Adversarial where: the folder holds pages that never needed a limit, so
    the fixture no longer shows a page over 12 cards or a card over 60
    words."""
    sources = json.loads((PLAIN_WORDS / "sources.json").read_text(
        encoding="utf-8"))
    counts = [entry["cards"] for entry in sources["pages"]]
    assert max(counts) > CARD_LIMIT and min(counts) <= CARD_LIMIT


def test_the_drawn_waiting_on_you_label_of_a_guess_is_not_a_card_word(project):  # noqa: F811
    """Adversarial where: each marked guess adds the three words of its
    drawn label, so a card of exactly 60 words with two guesses is refused."""
    doc = question_text(load_cards(), [
        "First [guess: a] and second [guess: b] marks. " + words(50)])
    # 7 words of its own sentence with the markers' words, plus 50: 57 + 3.
    own = len("First a and second b marks.".split()) + 50
    pick_card(doc, "c-question")["text"] = [
        "First [guess: a] and second [guess: b] marks. "
        + words(CARD_WORD_LIMIT - own)]
    run = build(project, doc)
    assert run.code == 0, run.out


def test_the_card_limit_can_be_raised_for_a_stress_build(project, monkeypatch):  # noqa: F811
    """Adversarial where: the environment override is ignored, or applies when
    it is not a whole number."""
    monkeypatch.setenv("COMPASS_DECK_CARD_LIMIT", "13")
    assert build(project, doc_with_cards(13)).code == 0
    monkeypatch.setenv("COMPASS_DECK_CARD_LIMIT", "many")
    assert build(project, doc_with_cards(13)).code == 1


def test_the_revision_badge_the_build_adds_is_not_counted():
    """A card at exactly 60 words of its own stays within the limit when a
    rebuild adds the "Changed since your last review" or "New since your last
    review" badge above its text."""
    from types import SimpleNamespace

    import decklib

    own = " ".join(["layout"] * 60)
    for badge in decklib.REVISION_BADGES:
        card = SimpleNamespace(prose=[badge, " " + own], labels=[], headline="")
        assert decklib._card_words(card) == 60, badge
    plain = SimpleNamespace(prose=[own + " extra"], labels=[], headline="")
    assert decklib._card_words(plain) == 61
