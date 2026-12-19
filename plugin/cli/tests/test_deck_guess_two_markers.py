"""Tests for a record line that holds several `[guess: ...]` markers outside
code ticks: the first slide must show every marker of the line, each as its own
marked element.

Adversarial themes: a check that reads only the first marker of a line, so the
clean page of such a line fails the build or a missing second marker passes;
a line whose marked elements are used up although one marker has none; a
marker inside code ticks counted among the points of the line.

The page tests run the real launcher against a temporary git repository built
by the helpers of `test_deck_build.py`. No test opens a connection.
"""

import sys

from .test_deck_build import (  # noqa: F401  (project is a fixture)
    CLI_DIR,
    build,
    load_cards,
    pick_card,
    project,
)
from .test_deck_check import run_git, write_text

sys.path.insert(0, str(CLI_DIR))
import decklib  # noqa: E402

TWO_MARKER_LINE = ("- Try a packed archive [guess: packed wins] or a split "
                   "one [guess: split wins] before shipping.")
LINE_NUMBER = 15
FIRST_TEXT = ("Try a packed archive Waiting on you packed wins or a split one "
              "Waiting on you split wins before shipping.")


def build_with_line(project, paragraph):
    record = project.record.read_text(encoding="utf-8")
    write_text(project.record, record + TWO_MARKER_LINE + "\n")
    assert record.count("\n") + 1 == LINE_NUMBER, record.count("\n")
    run_git(project.root, "add", ".compass")
    run_git(project.root, "commit", "-q", "-m", "record changed")
    doc = load_cards()
    overview = pick_card(doc, "c-overview")
    overview["lines"] += ",%d" % LINE_NUMBER
    overview["text"].append(paragraph)
    return build(project, doc)


def test_a_line_with_two_markers_builds_when_the_first_slide_marks_both(project):
    """Adversarial where: the check reads only the first marker of the line, so
    the second marker's words are searched for beside the first and the clean
    page fails its own check."""
    run = build_with_line(
        project, "Try a packed archive [guess: packed wins] or a split one "
        "[guess: split wins] before shipping.")
    assert run.code == 0, run.out


def test_a_line_with_two_markers_fails_when_the_first_slide_marks_only_one(project):
    """Adversarial where: only the first marker of the line is read, so a
    first slide that marks one of two points passes."""
    run = build_with_line(
        project, "Try a packed archive [guess: packed wins] or a split one "
        "before shipping.")
    assert run.code == 1, run.out
    assert "line %d" % LINE_NUMBER in run.out, run.out


def test_marked_elements_are_used_up_only_when_every_marker_has_one():
    """Adversarial where: the element of the first marker is used up before
    the second marker finds none, so the next record line loses it."""
    marked = ["Waiting on you packed wins"]
    assert not decklib._guess_is_marked(TWO_MARKER_LINE, FIRST_TEXT, marked)
    assert marked == ["Waiting on you packed wins"]
    both = ["Waiting on you packed wins", "Waiting on you split wins"]
    assert decklib._guess_is_marked(TWO_MARKER_LINE, FIRST_TEXT, both)
    assert both == []


def test_a_marker_inside_code_ticks_is_not_a_point_of_the_line():
    """Adversarial where: a marker written inside code ticks next to a real one
    asks the first slide for a second marked element."""
    line = "Try a packed archive [guess: packed wins] or `[guess: split wins]`."
    marked = ["Waiting on you packed wins"]
    text = "Try a packed archive Waiting on you packed wins or `[guess: split wins]`."
    assert decklib._guess_is_marked(line, text, marked)
    assert marked == []
