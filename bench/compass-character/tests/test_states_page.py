"""Tests for `states_page.py`: the review pages that show every look of
Pixel Buddy with its words.

Adversarial themes: a state or event missing from every page or shown twice; a
card over the word or look limit; a card citing a blank or missing record
line; an event whose cycle skips the state it settles into; a figure with no
still copy for readers who ask for less motion; a page the deck check
refuses; a record with a dash character or a non-ASCII letter.
"""

import re
import subprocess
import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
DRAW_DIR = TESTS_DIR.parent
if str(DRAW_DIR) not in sys.path:
    sys.path.insert(0, str(DRAW_DIR))

import draw  # noqa: E402
import export_character  # noqa: E402
import states_page  # noqa: E402

MACHINE = export_character.load_machine()
ITEMS = MACHINE["states"] + MACHINE["events"]
FIGURE = re.compile(r"<svg x=")


def git(folder, *args):
    done = subprocess.run(["git", *args], cwd=str(folder),
                          capture_output=True, timeout=120)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    root = tmp_path_factory.mktemp("project")
    git(root, "init", "-q")
    (root / ".compass").mkdir()
    for folder in (root, root / ".compass"):
        if folder != root:
            git(folder, "init", "-q")
        git(folder, "config", "user.email", "t@example.org")
        git(folder, "config", "user.name", "t")
    return root


@pytest.fixture(scope="module")
def built(project):
    return states_page.build(project)


@pytest.fixture(scope="module")
def art(project):
    return states_page.load_art(project)


@pytest.fixture(scope="module")
def lists(art, project):
    written, cites = states_page.write_records(project)
    return states_page.cards_for(art, MACHINE, cites), written


def test_every_page_is_built_and_passes_the_deck_check(built):
    names = [states_page.STEM] + [
        "%s-%s" % (states_page.STEM, g[0]) for g in states_page.GROUPS]
    assert [page.stem for page, _, _ in built] == names
    for page, out, code in built:
        assert code == 0, out
        assert page.is_file() and page.with_suffix(".cards.md").is_file()


def test_the_records_are_committed_before_the_pages_cite_them(project, built):
    for name in [states_page.STEM] + [
            "%s-%s" % (states_page.STEM, g[0]) for g in states_page.GROUPS]:
        record = "plans/human-surface/%s.md" % name
        status = subprocess.run(["git", "status", "--porcelain", "--",
                                 record], cwd=str(project / ".compass"),
                                capture_output=True)
        assert status.stdout.decode().strip() == "", record
        log = subprocess.run(["git", "log", "-1", "--format=%H", "--",
                              record], cwd=str(project / ".compass"),
                             capture_output=True)
        assert log.stdout.decode().strip(), record


def test_every_state_and_event_is_shown_on_exactly_one_card(lists):
    cards, _ = lists
    shown = {}
    for name, group in cards.items():
        for card in group:
            for line in card["text"]:
                for item in ITEMS:
                    look = draw.STATE_LOOKS[item["look"]]
                    if (name != states_page.STEM and line.endswith(
                            "%s: %s" % (look.name, item["message"]))):
                        shown.setdefault(item["look"], []).append(card["id"])
    assert sorted(shown) == sorted(item["look"] for item in ITEMS)
    assert all(len(cards_) == 1 for cards_ in shown.values()), {
        k: v for k, v in shown.items() if len(v) != 1}


def test_a_card_holds_at_most_five_looks_and_sixty_words(lists):
    cards, _ = lists
    for group in cards.values():
        assert len(group) <= 12
        for card in group:
            assert len(" ".join(card["text"]).split()) <= 60, card["id"]
            assert len(FIGURE.findall(card["picture"])) <= 5, card["id"]


def test_the_pictures_hold_one_figure_for_every_look_and_a_still_copy_each(
        lists):
    cards, _ = lists
    figures = stills = 0
    for name, group in cards.items():
        for card in group:
            if name == states_page.STEM and card["part"] != "question":
                continue
            if card["part"] == "overview":
                continue
            figures += len(FIGURE.findall(card["picture"]))
            stills += card["picture"].count('class="cn-still"')
    pairs = len(MACHINE["proposed_pairs"]) * 2
    assert figures == len(ITEMS) + pairs
    assert stills == figures


def test_an_event_plays_its_steps_then_the_steps_of_the_state_it_settles_into(
        art):
    event = next(i for i in MACHINE["events"] if i["to"] != "=")
    steps = states_page.look_steps(art, event["look"])
    own = art["looks"][event["look"]]["steps"]
    state = art["looks"][export_character.settle_of(event)]["steps"]
    assert steps == own + state
    assert states_page.look_steps(art, "state_send_working") == art[
        "looks"]["state_send_working"]["steps"]


def test_a_figure_cycle_lasts_as_long_as_its_steps(art):
    look = "event_send_send_failed"
    svg = states_page.figure(art, look, 0, 0, 88)
    total = sum(s[2] for s in states_page.look_steps(art, look))
    assert 'dur="%dms"' % total in svg
    assert svg.count('repeatCount="indefinite"') >= 2


def test_the_pair_cards_ask_share_or_separate_and_recommend_share(lists):
    cards, _ = lists
    pairs = [c for c in cards[states_page.STEM]
             if c["id"].startswith("q-pair-")]
    assert len(pairs) == len(MACHINE["proposed_pairs"]) == 5
    for card in pairs:
        assert card["choices"] == ["Share", "Separate"]
        assert card["recommended"] == "Share"
        assert len(FIGURE.findall(card["picture"])) == 2


def test_every_card_cites_lines_that_hold_text(lists):
    cards, written = lists
    for name, group in cards.items():
        lines = written[name].read_text(encoding="utf-8").splitlines()
        for card in group:
            for span in card["lines"].split(","):
                low, _, high = span.partition("-")
                for number in range(int(low), int(high or low) + 1):
                    assert lines[number - 1].strip(), (card["id"], number)


def test_the_records_are_ascii_and_free_of_dash_characters(lists):
    _, written = lists
    for path in written.values():
        text = path.read_text(encoding="utf-8")
        assert text.isascii(), path.name
        assert not re.search("[\u2013\u2014]", text)


def test_the_main_record_names_every_group_record(lists):
    _, written = lists
    text = written[states_page.STEM].read_text(encoding="utf-8")
    for group in states_page.GROUPS:
        assert "[[%s-%s]]" % (states_page.STEM, group[0]) in text


def test_every_look_has_a_plain_description_with_no_code_name():
    for item in ITEMS:
        text = states_page.describe(draw.STATE_LOOKS[item["look"]])
        assert text.endswith(".") and "_" not in text and "@" not in text
        assert text[0].isupper()


def test_the_main_page_asks_no_question_the_groups_ask(lists):
    cards, _ = lists
    assert cards[states_page.STEM][0]["part"] == "overview"
    for group in cards.values():
        assert re.search("you decide", group[0]["headline"], re.I)


def test_an_unknown_command_prints_the_usage(capsys):
    assert states_page.main(["bogus"]) == 2
    assert "states_page.py" in capsys.readouterr().out
