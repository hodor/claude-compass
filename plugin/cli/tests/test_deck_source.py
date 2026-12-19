"""Tests for the plain-text card file a review page is built from.

`compass deck build` writes `<name>.cards.md` beside `<name>.html`: the card
list as Markdown (a front block of `key: value` lines, then one `##` heading
per card, the picture in a fenced `svg` block). `compass deck cards <page>`
reads that file, `compass deck check <page>` fails when page and file differ,
and the `web-review` skill sends agents to the file, never to the HTML.

Adversarial themes: a card file that is missing, left from an earlier round,
or written only on a first build; a page edited by hand whose card file still
holds the old words; a card file edited by hand whose page still holds the old
words; a rebuild from the file that changes the page bytes; `deck cards`
quietly falling back to parsing the HTML; text that sits on the file's own
markup (a paragraph that is a `## ` heading or a `key: ` line) written to the
file and read back as something else; a damaged file (CRLF, byte order mark,
a deleted front line) read into a changed list or a crash with a traceback; a
skill that still sends agents to the HTML.

Every run drives the real launcher against a temporary git repository, as
`test_deck_build.py` does. No test opens a connection.
"""

import json
import re
from pathlib import Path

import pytest

from .test_deck_build import (
    build,
    create_project,
    load_cards,
    pick_card,
    read_cards,
    read_html,
    run_deck,
)
from .test_deck_check import LAUNCHER, RECORD_PATH, run_git, write_text

CARD_FILE_PATH = ".compass/plans/page.cards.md"
SKILL_PATH = LAUNCHER.parent.parent / "skills" / "web-review" / "SKILL.md"

QUESTION_HEADLINE = (
    "The study asks which cache layout reads faster for the nightly import.")
EDITED_HEADLINE = (
    "The study asks which cache layout reads the nightly import faster.")
OVERVIEW_PARAGRAPH = (
    "This study compares two cache layouts for the nightly import.")
EDITED_PARAGRAPH = (
    "This study compares three cache layouts for the nightly import.")
PICTURE_LABEL = "Two boxes labelled flat and nested"
EDITED_PICTURE_LABEL = "Two boxes labelled flat and packed"

FENCED_PICTURE = re.compile(r"```svg\n.*?\n```", re.S)


def card_file_of(project):
    return project.root / CARD_FILE_PATH


def built_project(base):
    project = create_project(base)
    run = build(project, load_cards())
    assert run.code == 0, run.out
    return project


def swap_all(text, old, new):
    assert old in text, "mutation anchor missing: %r" % old
    return text.replace(old, new)


def edit_page(project, old, new):
    write_text(project.page, swap_all(read_html(project), old, new))


def edit_card_file(project, old, new):
    path = card_file_of(project)
    write_text(path, swap_all(path.read_text(encoding="utf-8"), old, new))


def build_second_round(project):
    """Extend the record, commit it and build again, so the page is round 2."""
    with project.record.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write("\nA note added after the first round.\n")
    run_git(project.root, "add", RECORD_PATH)
    run_git(project.root, "commit", "-q", "-m", "extend the record")
    run = build(project, load_cards())
    assert run.code == 0, run.out


def assert_loud_failure(run):
    assert run.code != 0, run.out
    assert "Traceback" not in run.out, run.out
    assert run.out.strip(), "a failure that says nothing"


def assert_cards_match(doc, stored):
    """Every card the build was given comes back with the fields it holds."""
    by_id = {c["id"]: c for c in stored["cards"]}
    assert [c["id"] for c in doc["cards"]] == [c["id"] for c in stored["cards"]]
    for card in doc["cards"]:
        for key in ("part", "headline", "picture", "text", "lines"):
            assert by_id[card["id"]][key] == card[key], (card["id"], key)


# ------------------------------------------------------- the file a build writes


def test_a_build_writes_a_plain_markdown_card_file_beside_the_page(tmp_path):
    """Adversarial where: a build that writes no card file, writes it under
    the gitignored `.compass/tmp/`, names it after something other than the
    page, writes JSON or HTML instead of the Markdown form, or
    leaves the headline of a card on more than one line (so `grep` finds a
    card twice) gives agents no single greppable text source in history."""
    project = built_project(tmp_path)
    card_file = card_file_of(project)
    assert card_file.is_file(), sorted(
        p.name for p in project.page.parent.iterdir())
    text = card_file.read_text(encoding="utf-8")
    lines = text.split("\n")
    assert "\r" not in text
    assert lines[0] == "---", lines[:3]
    assert "record: " + RECORD_PATH in lines
    assert "round: 1" in lines
    assert "commit: " + run_git(project.root, "rev-parse", "HEAD") in lines
    for card in load_cards()["cards"]:
        assert [ln for ln in lines if card["headline"] in ln] == [
            "## " + card["headline"]], card["id"]
    outside_pictures = FENCED_PICTURE.sub("", text)
    for markup in ("<html", "<script", "<style", "<section", "<svg"):
        assert markup not in outside_pictures, markup


# ------------------------------------------------ the page is built from the file


def test_a_page_rebuilds_byte_for_byte_from_its_card_file_alone(tmp_path):
    """Adversarial where: a card file that drops a field the page shows (the
    lines a card cites, a label item, the picture), orders cards or keys
    differently, or a builder that cannot take the file as its input, makes
    the rebuilt page differ from the committed one, so the file is a copy
    that drifts and not the source the page is built from. A hand edit to the
    file must reach the page."""
    project = built_project(tmp_path)
    card_file = card_file_of(project)
    page_bytes = project.page.read_bytes()
    file_bytes = card_file.read_bytes()
    project.page.unlink()
    run = run_deck(project, "build", str(card_file))
    assert run.code == 0, run.out
    assert project.page.read_bytes() == page_bytes
    assert card_file.read_bytes() == file_bytes

    edit_card_file(project, QUESTION_HEADLINE, EDITED_HEADLINE)
    run = run_deck(project, "build", str(card_file))
    assert run.code == 0, run.out
    html = read_html(project)
    assert EDITED_HEADLINE in html
    assert QUESTION_HEADLINE not in html
    assert EDITED_HEADLINE in card_file.read_text(encoding="utf-8")


# ----------------------------------------------------------------- deck check


def page_headline_edit(project):
    edit_page(project, QUESTION_HEADLINE, EDITED_HEADLINE)


def page_paragraph_edit(project):
    edit_page(project, OVERVIEW_PARAGRAPH, EDITED_PARAGRAPH)


def page_picture_edit(project):
    edit_page(project, PICTURE_LABEL, EDITED_PICTURE_LABEL)


def card_file_headline_edit(project):
    edit_card_file(project, QUESTION_HEADLINE, EDITED_HEADLINE)


def card_file_deleted(project):
    card_file_of(project).unlink()


def card_file_from_an_earlier_round(project):
    earlier = card_file_of(project).read_bytes()
    build_second_round(project)
    card_file_of(project).write_bytes(earlier)


def second_round_rebuild(project):
    build_second_round(project)


def nothing_changed(project):
    return None


CHECK_ROWS = [
    pytest.param(nothing_changed, True, id="a built page and its file agree"),
    pytest.param(second_round_rebuild, True,
                 id="a second build moves the file with the page"),
    pytest.param(page_headline_edit, False,
                 id="a headline edited in the page only"),
    pytest.param(page_paragraph_edit, False,
                 id="a paragraph edited in the page only"),
    pytest.param(page_picture_edit, False,
                 id="a picture edited in the page only"),
    pytest.param(card_file_headline_edit, False,
                 id="a headline edited in the card file only"),
    pytest.param(card_file_deleted, False,
                 id="a page whose card file is gone"),
    pytest.param(card_file_from_an_earlier_round, False,
                 id="a card file left from the round before"),
]


@pytest.mark.parametrize("mutate,passes", CHECK_ROWS)
def test_deck_check_fails_exactly_when_the_page_and_its_card_file_differ(
        tmp_path, mutate, passes):
    """Adversarial where: a check that compares nothing, compares only the
    headlines, reads only the page, or passes when the file is missing or one
    round old lets a page that no file explains be committed, so the next
    agent that reads the file reads words the human never saw. The two
    passing rows guard the other way: a check that always fails, or a build
    that leaves the file at round 1, would fail them."""
    project = built_project(tmp_path)
    mutate(project)
    run = run_deck(project, "check", str(project.page))
    if passes:
        assert run.code == 0, run.out
        return
    assert_loud_failure(run)
    assert "cards.md" in run.out, run.out


# ------------------------------------------------------------------ deck cards


def test_deck_cards_reads_the_card_file_and_never_parses_the_html(tmp_path):
    """Adversarial where: `deck cards` that still digs the list out of the
    page's own HTML gives the same answer while the HTML is whole, so only a
    page that is not HTML at all, or a card file the page does not match,
    shows which source it read; an agent reading history through it would
    get the HTML's words, not the file's."""
    project = built_project(tmp_path)
    before = read_cards(project)

    write_text(project.page, "<<< not a page >>>\n")
    garbled = run_deck(project, "cards", str(project.page))
    assert garbled.code == 0, garbled.out
    assert json.loads(garbled.stdout) == before

    write_text(project.page, "")
    emptied = run_deck(project, "cards", str(project.page))
    assert emptied.code == 0, emptied.out
    assert json.loads(emptied.stdout) == before

    edit_card_file(project, QUESTION_HEADLINE, EDITED_HEADLINE)
    edited = run_deck(project, "cards", str(project.page))
    assert edited.code == 0, edited.out
    headlines = {c["id"]: c["headline"]
                 for c in json.loads(edited.stdout)["cards"]}
    assert headlines["c-question"] == EDITED_HEADLINE


# ---------------------------------------------------------- lossless or refused


LOSSLESS_TEXT = {
    "colons inside a paragraph": "Note: this: that, a: b.",
    "a hash at the start of a paragraph": "# not a heading",
    "a leading dash": "- item",
    "inline backticks": "use `x` and ``y`` in the layout",
    "unicode beyond latin": "caf\u00e9 \u2603 \u4e2d\u6587 \U0001F600",
}

REFUSED_TEXT = {
    "a paragraph that is a card heading": "## a heading line",
    "a paragraph that is a label heading": "### a label line",
    "a paragraph that is a key line": "id: x",
    "a paragraph that is a choice line": "choice: Yes",
    "a paragraph that opens a fence": "```py",
    "a paragraph with a blank line inside": "line one\n\nline two",
}


def doc_with_question_text(value):
    doc = load_cards()
    pick_card(doc, "c-question")["text"][0] = value
    return doc


def test_spaces_around_a_paragraph_are_dropped_from_the_card_file(tmp_path):
    """Spaces around a paragraph are invisible on the page, so the card list
    stores the paragraph without them and an editor that trims line ends
    leaves the file equal to its page."""
    project = create_project(tmp_path)
    doc = doc_with_question_text(" ends with a space ")
    run = build(project, doc)
    assert run.code == 0, run.out
    stored = pick_card(read_cards(project), "c-question")
    assert stored["text"][0] == "ends with a space"


@pytest.mark.parametrize("name", sorted(LOSSLESS_TEXT))
def test_text_the_card_file_can_carry_comes_back_exactly(tmp_path, name):
    """Adversarial where: text carrying `:`, `#`, a leading dash, backticks or
    non-latin characters is cut by a `key: value` split, read as a heading or
    list, or mangled by an encoding on the way into the card file, so the page
    the next build makes differs from the page the agent approved."""
    project = create_project(tmp_path)
    doc = doc_with_question_text(LOSSLESS_TEXT[name])
    run = build(project, doc)
    assert run.code == 0, run.out
    assert card_file_of(project).is_file()
    assert_cards_match(doc, read_cards(project))


@pytest.mark.parametrize("name", sorted(REFUSED_TEXT))
def test_text_the_card_file_cannot_carry_is_refused_loudly_with_no_page(
        tmp_path, name):
    """Adversarial where: a paragraph that sits on the file's own markup is
    written as is, so the file reads back as another card, key or picture
    while the page keeps the paragraph; or the page is written and the file
    is refused afterwards, leaving a page with no source. The build must exit
    non-zero with a message and write neither file, or carry the text
    exactly."""
    project = create_project(tmp_path)
    doc = doc_with_question_text(REFUSED_TEXT[name])
    run = build(project, doc)
    if run.code == 0:
        assert card_file_of(project).is_file()
        assert_cards_match(doc, read_cards(project))
        return
    assert_loud_failure(run)
    assert not project.page.exists()
    assert not card_file_of(project).exists()


# ------------------------------------------------------------ a damaged file


def damage_with_crlf(project):
    path = card_file_of(project)
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))


def damage_with_a_byte_order_mark(project):
    path = card_file_of(project)
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())


def damage_by_deleting_the_record_line(project):
    edit_card_file(project, "record: " + RECORD_PATH + "\n", "")


def damage_with_a_round_that_is_not_a_number(project):
    edit_card_file(project, "round: 1", "round: one")


def damage_by_leaving_the_front_block_open(project):
    edit_card_file(project, "\n---\n", "\n")


DAMAGE_ROWS = [
    pytest.param(damage_with_crlf, id="crlf line endings"),
    pytest.param(damage_with_a_byte_order_mark, id="a byte order mark"),
    pytest.param(damage_by_deleting_the_record_line,
                 id="the record line deleted by hand"),
    pytest.param(damage_with_a_round_that_is_not_a_number,
                 id="a round that is not a number"),
    pytest.param(damage_by_leaving_the_front_block_open,
                 id="a front block that never closes"),
]


@pytest.mark.parametrize("damage", DAMAGE_ROWS)
def test_a_damaged_card_file_is_read_exactly_or_rejected_without_a_traceback(
        tmp_path, damage):
    """Adversarial where: a file an editor touched is read into a card list
    that quietly lacks a card or a key, or raises a KeyError or IndexError that
    prints a traceback instead of saying the file is malformed. `deck cards`
    returns the original list or exits non-zero with a message; when it
    refuses, `deck check` must fail too, so a page with an unreadable source
    never passes."""
    project = built_project(tmp_path)
    before = read_cards(project)
    damage(project)
    cards = run_deck(project, "cards", str(project.page))
    if cards.code == 0:
        assert json.loads(cards.stdout) == before
        return
    assert_loud_failure(cards)
    check = run_deck(project, "check", str(project.page))
    assert_loud_failure(check)


# ----------------------------------------------------------------------- skill


def skill_lines():
    return SKILL_PATH.read_text(encoding="utf-8").splitlines()


def test_the_skill_sends_agents_to_the_card_file_and_never_to_the_html():
    """Adversarial where: a skill that says nothing about the card file leaves
    agents reading the page's HTML to learn what a past page said, and one
    that tells them to commit only the record and the page leaves the file out
    of history, so `git log` and `grep` find nothing."""
    lines = skill_lines()
    named = [ln for ln in lines if "cards.md" in ln]
    assert named, "the skill never names the `.cards.md` file"
    commits = [ln for ln in lines
               if re.search(r"(?i)\bcommit", ln)
               and re.search(r"(?i)cards\.md|card file", ln)]
    assert commits, "no line tells the agent to commit the card file"
    never_html = [ln for ln in lines
                  if re.search(r"(?i)\bnever\b", ln)
                  and re.search(r"(?i)\bhtml\b", ln)
                  and re.search(r"(?i)\b(read|parse|grep|search)", ln)]
    assert never_html, "no line forbids reading the page's HTML"
