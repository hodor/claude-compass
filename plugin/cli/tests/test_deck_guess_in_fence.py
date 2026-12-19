"""Tests for a `[guess: ...]` marker on a record line inside a fenced block:
quoted text, such as an earlier version of a task kept for history, is not a
point the first slide must show.

Adversarial themes: a fence that never closes, so a live marker after it is
skipped; a fence closed by a shorter run or by the other fence character; a
live marker on a line next to a fenced one; a marker inside a fence that sits
in a block quote.

The page tests run the real launcher against a temporary git repository built
by the helpers of `test_deck_build.py`. No test opens a connection.
"""

from .test_deck_build import (  # noqa: F401  (project is a fixture)
    build,
    load_cards,
    pick_card,
    project,
)
from .test_deck_check import run_git, write_text


def build_with(project, tail, lines=None, paragraph=None):
    record = project.record.read_text(encoding="utf-8")
    first = record.count("\n") + 1
    write_text(project.record, record + tail)
    run_git(project.root, "add", ".compass")
    run_git(project.root, "commit", "-q", "-m", "record changed")
    doc = load_cards()
    overview = pick_card(doc, "c-overview")
    overview["lines"] += ",%d" % first
    if paragraph:
        overview["text"].append(paragraph)
    return build(project, doc), first


def test_a_marker_inside_a_fence_is_not_asked_of_the_first_slide(project):
    """Adversarial where: the fenced line is read as a live point, so the page
    fails until it shows quoted history."""
    run, _ = build_with(project, "```text\n- Old size [guess]: 120 units.\n```\n")
    assert run.code == 0, run.out


def test_a_marker_after_a_closed_fence_is_still_asked(project):
    """Adversarial where: the fence never closes, so every later live marker
    is skipped."""
    run, first = build_with(
        project, "```text\nquoted\n```\n- Try it [guess: it holds].\n")
    assert run.code == 1, run.out
    assert "line %d" % (first + 3) in run.out, run.out


def test_a_shorter_or_other_fence_does_not_close_the_block(project):
    """Adversarial where: a run of three backticks closes a four-backtick
    fence, or tildes close a backtick fence, and the quoted marker after it
    becomes a live point."""
    run, _ = build_with(
        project, "````text\n```\n~~~\n- Old [guess: kept].\n````\n")
    assert run.code == 0, run.out


def test_a_fence_inside_a_block_quote_is_a_fence(project):
    """Adversarial where: the fence check reads only column one, so a quoted
    fence leaves its marker live."""
    run, _ = build_with(project, "> ```\n> - Old [guess: kept].\n> ```\n")
    assert run.code == 0, run.out


def test_a_live_marker_beside_a_fence_is_shown_and_passes(project):
    """Adversarial where: skipping fenced lines also skips the live line after
    the fence, so a first slide that shows it is not matched."""
    run, _ = build_with(
        project, "```\nquoted [guess: old]\n```\n- Try it [guess: it holds].\n",
        paragraph="Try it [guess: it holds].")
    assert run.code == 0, run.out
