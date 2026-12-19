"""Tests for the full record line a built page carries on each marked guess:
the `data-more` attribute of a `.guess` element, which the review notes layer
shows when the reviewer hovers the guess.

Adversarial themes: a guess whose short label differs from its record line,
so an exact search misses it and the hover shows nothing; a label that shares
one stray word with an unrelated line and picks that line; a guess found
outside the card's own lines before the line inside them; a record line whose
quotes or angle brackets break out of the attribute; a record line holding a
home path that makes the page fail its own check; a bare `[guess]` that is
given some unrelated line.

The page test runs the real launcher against a temporary git repository built
by the helpers of `test_deck_build.py`. No test opens a connection.
"""

import sys

from .test_deck_build import (  # noqa: F401  (project is a fixture)
    CLI_DIR,
    build,
    find_article,
    load_cards,
    parse_page,
    project,
    read_html,
)

sys.path.insert(0, str(CLI_DIR))
import decklib  # noqa: E402

RECORD = [
    "# Plan",
    "> [!NOTE]- Three guesses",
    "> > - The central tool folder is `tools/` inside your Compass home.",
    "> > - Repair rounds stop at 2, and earlier when a round repeats an error.",
    "> > - A build stops after 300 seconds and returns its last 30 lines.",
    "",
    "- Writing records repair rounds, at most 2 `[guess: 2 rounds]`, then stops.",
    "- The folder is `tools/` in the home `[guess: this place]`.",
]


def test_a_built_guess_carries_its_full_record_line(project):
    """Adversarial where: the built `.guess` element has no `data-more`, or
    it holds the guess label instead of the record line it came from."""
    run = build(project, load_cards())
    assert run.code == 0, run.out
    tree = parse_page(read_html(project))
    guesses = [n for n in find_article(tree, "c-overview").walk()
               if "guess" in n.attrs.get("class", "").split()]
    by_words = {" ".join(n.text().split()): n.attrs.get("data-more")
                for n in guesses}
    assert by_words["Waiting on you the disk was idle"] == (
        "The flat layout read 400 files in 12 seconds. "
        "(Waiting on you: the disk was idle)")
    assert by_words["Waiting on you"] is None


def test_a_label_differing_from_its_line_finds_the_line_by_shared_words():
    """Adversarial where: a numbered short label ("5. repairs stop at 2
    rounds") matches no line exactly and gets nothing, or picks the task line
    outside the card's lines because it holds the same tag."""
    line = decklib.guess_record_line(
        RECORD, [2, 3, 4, 5], "5. repairs stop at 2 rounds, or when an error repeats")
    assert line == ("Repair rounds stop at 2, and earlier when a round "
                    "repeats an error.")


def test_an_exact_tag_inside_the_card_lines_wins_over_word_overlap():
    line = decklib.guess_record_line(RECORD, [3, 7], "2 rounds")
    assert line == ("Writing records repair rounds, at most 2 "
                    "[guess: 2 rounds], then stops.")


def test_a_tag_outside_the_card_lines_is_the_last_resort():
    """Adversarial where: a card whose lines do not hold its guess gets an
    unrelated line from its own range instead of the tagged line."""
    line = decklib.guess_record_line(RECORD, [1], "this place")
    assert line == "The folder is tools/ in the home [guess: this place]."


def test_one_shared_word_is_not_enough_and_a_bare_guess_gets_nothing():
    """Adversarial where: a label sharing only "the" or "a" with a line, or a
    bare `[guess]` with no words, is given that line."""
    assert decklib.guess_record_line(
        RECORD, [3, 4, 5], "motion engine licence scoring baseline the") is None
    assert decklib.guess_record_line(RECORD, [3, 4, 5], "") is None


def test_quotes_and_angle_brackets_in_the_line_stay_inside_the_attribute():
    """Adversarial where: a record line holding `"` or `<` ends the attribute
    or opens an element."""
    out = decklib._render_words(
        "x [guess: y]", lambda words: 'a "q" <b>&')
    assert 'data-more="a &quot;q&quot; &lt;b&gt;&amp;"' in out
    assert "<b>" not in out


def test_a_local_path_in_the_line_never_reaches_the_page():
    """Adversarial where: a record line naming `~/.compass`, `%APPDATA%` or a
    drive path is carried as is, so the built page fails the local path check
    and is never written."""
    lines = ["- Tools live in `~/.compass/tools` and not in `%APPDATA%\\x` or "
             "C:\\Users\\a `[guess: home]`."]
    line = decklib.guess_record_line(lines, [1], "home")
    assert line is not None
    assert decklib._local_paths([line]) == []
    assert line.startswith("Tools live in (a local folder) and not in")
