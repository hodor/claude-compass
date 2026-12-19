"""Scoring of the card-picture measurement from the human's notes files.

Adversarial themes: arms decided by the assignment and never by card order,
a mark chosen by time and by kind rather than by position in the file,
undefined means reported as None rather than 0 or a crash, half-readable
input (a truncated notes file, a lock file, an answer from Compass) leaving
the human's own marks intact, and a report that always carries its caveat.

Interface the builder must meet
===============================

Files and shapes
----------------
assignment.json (written by build_cards.py, read by score.py)
    {"seed": int,
     "cards": [{"id": str, "picture": bool, "flaw": null | "number" | "step"}]}
    One entry for each of the 12 judged cards. `picture` true: the card is
    shown with its picture; false: shown with a blank frame. `flaw` names the
    planted flaw of the card, null for a clean card.

notes files (written by the note layer, shape in plugin/cli/reviewlib.py)
    `<review id>.notes.<i>.json` holding {"notes": [{"id", "kind",
    "anchor": {"card_id", ...}, "resolved", "deleted", "messages": [{"author",
    "at", "text"}]}]}. A mark is a note of kind "good" or "bad"; kind "note"
    is ordinary commentary and never a mark.

score.py
    read_marks(notes_dir) -> {card_id: {"call": "good" | "bad",
                                        "confidence": 1 | 2 | 3 | None,
                                        "at": <ISO time string>}}
        Reads every file of `notes_dir` named `*.notes.*.json`; any other
        file (a lock, a request, a send) is ignored, and a file that is not
        whole JSON reads as absent. A directory with no such file gives {}.
        Only notes that are not deleted, of kind good or bad, anchored on a
        card id, make marks. A card with several such notes takes the one
        whose first human message is latest in time. The mark's `at` is the
        `at` of that note's first message by author "human"; messages by
        "compass" are never read. `confidence` comes from the first word of
        that human message, lower-cased, trailing punctuation removed:
        "guess" is 1, "maybe" is 2, "sure" is 3, any other word or an empty
        text is None.
    score_marks(assignment, marks, start=None) -> {
            "with_picture": arm, "without_picture": arm, "unmarked": [card id]}
        `assignment` is the parsed assignment.json; `marks` is read_marks'
        result; `start` is an ISO time string or None. A mark whose card id is
        not in the assignment is left out. `unmarked` lists the assignment's
        card ids that have no mark, sorted. An arm is the cards whose
        assignment `picture` is true (with_picture) or false (without_picture),
        and is {"cards": int,            cards in the arm
                "marked": int,           cards in the arm with a mark
                "right_calls": int,      a flawed card marked bad, or a clean
                                         card marked good
                "flaws_planted": int,    flawed cards in the arm
                "flaws_found": int,      flawed cards marked bad
                "false_alarms": int,     clean cards marked bad
                "mean_confidence": float | None,   mean over marks whose
                                         confidence is not None; None when none
                "mean_seconds": float | None}      mean seconds per card, below
        Seconds: marks are put in time order. The first mark's seconds are its
        time minus `start`; with `start` None the first mark has no seconds and
        is left out of the mean. Every later mark's seconds are its time minus
        the previous mark's time. The mean is over the arm's marks that have
        seconds, None when there are none. The previous mark counts whichever
        arm it belongs to.
    format_report(result) -> str
        One line for each arm, starting "with picture:" and "without picture:"
        (nothing else on the page starts with those words), each holding
        "right calls R of M", "flaws found F of P", "false alarms A",
        "sure C" and "seconds S", where M is `marked`, P is `flaws_planted`, and
        C and S are one decimal or "n/a" when None. The report ends with the sentence "One reviewer and 12
        cards give an indication, not proof."
    command line: python score.py ASSIGNMENT NOTES_DIR [--start ISO]
        prints format_report of the result, exit 0; a missing ASSIGNMENT file
        prints a message on stderr, no traceback, exit 1.

build_cards.py
    make_assignment(card_ids, seed) -> assignment dict (the shape above).
        Pure and deterministic in (card_ids, seed). Exactly half of the cards
        have `picture` true and exactly half carry a flaw, crossed: each of
        the four cells (picture or blank, flawed or clean) holds the same
        number of cards. Flawed cards carry "number" or "step", both kinds
        occur, clean cards carry None. `seed` is stored in the result.
    command line: python build_cards.py --out DIR [--source FILE] [--seed N]
        FILE is a card source (shape below), default a source of real plan
        and research cards the module ships; N defaults to a fixed number.
        Order of work: it reads the source, makes the assignment, writes
        DIR/assignment.json, and only then builds anything else. It then
        writes DIR/versions.json, {card id: {"with_picture": card,
        "without_picture": card}} where a card is a card of a `deck build`
        card list, and builds the pages into DIR with `compass deck build`:
        the record of the source is written into DIR and committed there, so
        the page lands beside it as DIR/<stem>.html. Each judged card is in
        exactly one page, in the version its assignment names. The overview
        card of the source opens each page, is not judged and is not in the
        assignment. Exit 0 on success; non-zero when a page fails to build,
        after assignment.json was written.
    The two versions of a card differ in `picture` alone: same id, part,
        headline, text, lines and sources. A planted flaw is already in both.
        Number flaw: some number in the headline and text is replaced by a
        different number, in one place or everywhere that number occurs, and
        no other word changes. Step flaw: exactly one item of `text` is
        removed. A clean card's text equals the source's.
    The picture of the with_picture version states no fact its text lacks:
        every word and number of its accessible name (aria-label, title) is
        a word or number of the version's own headline and text, so a planted
        flaw is not undone by the drawing. The without_picture version carries
        a blank frame because `deck check` fails a card with no picture: an
        inline svg of one `rect` inside `title`, its name holding the word
        "blank" and no digit.

card source (tests/fixtures/source.json)
    {"title", "record": "<stem>.md", "record_text": <the record's Markdown>,
     "overview": <card>, "cards": [<card> x 12]}
"""

import json
import shutil
import subprocess
import sys

import pytest

from card_picture_helpers import (
    CARD_PICTURE_DIR,
    FIXTURES,
    JUDGED_IDS,
    START,
    load_module,
    read_json,
)

ASSIGNMENT = read_json(FIXTURES / "assignment.json")
FULL = FIXTURES / "marks_full"
EDGES = FIXTURES / "marks_edges"
EMPTY = FIXTURES / "marks_empty"

ARM_KEYS = {
    "cards",
    "marked",
    "right_calls",
    "flaws_planted",
    "flaws_found",
    "false_alarms",
    "mean_confidence",
    "mean_seconds",
}


def scored(notes_dir, assignment=ASSIGNMENT, start=START):
    score = load_module("score")
    return score.score_marks(assignment, score.read_marks(notes_dir), start=start)


def test_counts_of_right_calls_and_flaws_found_are_kept_for_each_arm():
    """Adversarial where: counts taken over all 12 cards, or with the two arms
    swapped, would give 8 right calls and 3 flaws found in one pooled figure;
    the fixture gives the arms different numbers (5 and 3 right, 2 and 1
    found, 0 and 1 false alarms) so a pooled or swapped count shows."""
    result = scored(FULL)
    expected = {
        "with_picture": {
            "cards": 6,
            "marked": 6,
            "right_calls": 5,
            "flaws_planted": 3,
            "flaws_found": 2,
            "false_alarms": 0,
        },
        "without_picture": {
            "cards": 6,
            "marked": 6,
            "right_calls": 3,
            "flaws_planted": 3,
            "flaws_found": 1,
            "false_alarms": 1,
        },
    }
    for arm, counts in expected.items():
        assert ARM_KEYS <= set(result[arm]), arm
        for key, value in counts.items():
            assert result[arm][key] == value, f"{arm} {key}"
    assert result["unmarked"] == []


def test_arms_follow_the_assignment_and_not_the_card_order():
    """Adversarial where: an arm decided by card position (the first six cards
    are with picture) would give the same result for an assignment with every
    picture flag flipped; flipping the flags must swap the two arms' results."""
    flipped = {
        "seed": 1,
        "cards": [{**entry, "picture": not entry["picture"]} for entry in ASSIGNMENT["cards"]],
    }
    straight = scored(FULL)
    swapped = scored(FULL, assignment=flipped)
    assert swapped["with_picture"] == straight["without_picture"]
    assert swapped["without_picture"] == straight["with_picture"]


def test_how_sure_is_the_mean_of_the_confidence_words_that_are_recognised():
    """Adversarial where: an unknown word or an empty text counted as 0 would
    pull the without-picture mean below 2.25, and a mean divided by the number
    of marks and not the number of recognised words would do the same; case
    ("SURE"), trailing punctuation ("Sure!") and a first word followed by more
    words ("sure, the 31 looks off") must still read as a word. The folder also holds
    a notes file cut off mid-write, a lock file and a request; a reader that
    fails on the cut file, or reads the lock or the request as notes, loses
    the human's 12 marks."""
    score = load_module("score")
    marks = score.read_marks(FULL)
    assert {card: mark["confidence"] for card, mark in marks.items()} == {
        "c01": 3,
        "c02": 1,
        "c03": 3,
        "c04": 2,
        "c05": 2,
        "c06": None,
        "c07": 3,
        "c08": 1,
        "c09": 3,
        "c10": 3,
        "c11": None,
        "c12": 2,
    }
    result = score.score_marks(ASSIGNMENT, marks, start=START)
    assert result["with_picture"]["mean_confidence"] == pytest.approx(14 / 6)
    assert result["without_picture"]["mean_confidence"] == pytest.approx(9 / 4)


def test_seconds_per_card_are_gaps_between_marks_in_time_order():
    """Adversarial where: gaps taken in slide order (card id order) or in file
    order give a different mean than gaps in time order; the first mark must
    be measured from `start` when there is one, and left out when there is
    none, not counted as 0 seconds. The Compass reply on c09 at +900 seconds
    and the commentary note on c12 at +500 are not marks and move no time."""
    with_start = scored(FULL, start=START)
    assert with_start["with_picture"]["mean_seconds"] == pytest.approx(230 / 6)
    assert with_start["without_picture"]["mean_seconds"] == pytest.approx(225 / 6)
    no_start = scored(FULL, start=None)
    assert no_start["with_picture"]["mean_seconds"] == pytest.approx(200 / 5)
    assert no_start["without_picture"]["mean_seconds"] == pytest.approx(225 / 6)


def test_only_live_good_and_bad_notes_on_judged_cards_make_marks():
    """Adversarial where: a deleted mark counted, a commentary note counted as
    a mark, the first of two marks on a card winning (the file lists the later
    one first), a Compass reply read as the human's words, or a note on the
    overview card counted would each change a number below. A card with no
    mark is listed as unmarked and is never counted right."""
    score = load_module("score")
    marks = score.read_marks(EDGES)
    assert sorted(marks) == ["c-overview", "c01", "c02", "c05"]
    assert [marks[card]["call"] for card in ("c01", "c02", "c05")] == ["good", "bad", "bad"]
    assert [marks[card]["confidence"] for card in ("c01", "c02", "c05")] == [3, 2, 1]

    result = score.score_marks(ASSIGNMENT, marks, start=START)
    assert result["with_picture"] == {
        "cards": 6,
        "marked": 2,
        "right_calls": 1,
        "flaws_planted": 3,
        "flaws_found": 1,
        "false_alarms": 0,
        "mean_confidence": pytest.approx(2.0),
        "mean_seconds": pytest.approx(25.0),
    }
    assert result["without_picture"] == {
        "cards": 6,
        "marked": 1,
        "right_calls": 0,
        "flaws_planted": 3,
        "flaws_found": 0,
        "false_alarms": 1,
        "mean_confidence": pytest.approx(2.0),
        "mean_seconds": pytest.approx(40.0),
    }
    assert result["unmarked"] == sorted(set(JUDGED_IDS) - {"c01", "c02", "c05"})
    without_start = score.score_marks(ASSIGNMENT, marks, start=None)
    assert without_start["with_picture"]["mean_seconds"] == pytest.approx(30.0)
    assert without_start["without_picture"]["mean_seconds"] == pytest.approx(40.0)


def test_an_arm_with_no_marks_reports_none_for_means_and_does_not_fail(tmp_path):
    """Adversarial where: a mean over zero marks must be None, not 0.0 and not a
    ZeroDivisionError; a notes file holding an empty note list and a folder
    holding only a request and a lock file (no notes file at all) must give the
    same all-unmarked result."""
    score = load_module("score")
    shutil.copy(FULL / "review.request.json", tmp_path / "review.request.json")
    (tmp_path / "review.notes.0.json.lock").write_text("", encoding="utf-8")
    for name, notes_dir in (("empty note list", EMPTY), ("no notes file", tmp_path)):
        assert score.read_marks(notes_dir) == {}, name
        result = scored(notes_dir)
        for arm in ("with_picture", "without_picture"):
            assert result[arm]["marked"] == 0, name
            assert result[arm]["right_calls"] == 0, name
            assert result[arm]["flaws_found"] == 0, name
            assert result[arm]["false_alarms"] == 0, name
            assert result[arm]["flaws_planted"] == 3, name
            assert result[arm]["mean_confidence"] is None, name
            assert result[arm]["mean_seconds"] is None, name
        assert result["unmarked"] == sorted(JUDGED_IDS), name


def test_the_report_names_both_arms_their_counts_and_the_caveat():
    """Adversarial where: a report that drops the caveat, merges the arms, or
    prints a None mean as 0 or as the word None would mislead the one reader
    who decides from it."""
    score = load_module("score")
    report = score.format_report(scored(FULL))
    lines = report.splitlines()
    with_line = next(line for line in lines if line.startswith("with picture:"))
    without_line = next(line for line in lines if line.startswith("without picture:"))
    assert "right calls 5 of 6" in with_line
    assert "flaws found 2 of 3" in with_line
    assert "false alarms 0" in with_line
    assert "sure 2.3" in with_line
    assert "seconds 38.3" in with_line
    assert "right calls 3 of 6" in without_line
    assert "flaws found 1 of 3" in without_line
    assert "false alarms 1" in without_line
    assert "sure 2.2" in without_line or "sure 2.3" in without_line
    assert "seconds 37.5" in without_line
    assert "One reviewer and 12 cards give an indication, not proof." in report

    empty_report = score.format_report(scored(EMPTY))
    empty_lines = empty_report.splitlines()
    for prefix in ("with picture:", "without picture:"):
        line = next(line for line in empty_lines if line.startswith(prefix))
        assert "sure n/a" in line
        assert "seconds n/a" in line
        assert "None" not in line
    assert "indication, not proof" in empty_report


def test_the_command_line_prints_the_report_and_refuses_a_missing_assignment(tmp_path):
    """Adversarial where: a command line that needs the module's own test
    fixtures, ignores --start, or ends in a traceback on a missing assignment
    file."""
    script = CARD_PICTURE_DIR / "score.py"
    done = subprocess.run(
        [sys.executable, str(script), str(FIXTURES / "assignment.json"), str(FULL), "--start", START],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert done.returncode == 0, done.stderr
    assert "right calls 5 of 6" in done.stdout
    assert "seconds 38.3" in done.stdout
    assert "indication, not proof" in done.stdout

    missing = subprocess.run(
        [sys.executable, str(script), str(tmp_path / "no-such.json"), str(FULL)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert missing.returncode == 1
    assert "Traceback" not in missing.stderr
    assert missing.stderr.strip()


def test_confidence_is_read_from_a_later_message_after_a_seeded_verdict_word(tmp_path):
    """Adversarial where: a verdict press seeds the note with its own word, so
    the first human message ("good") holds no confidence; a reader that takes
    the first message only loses the confidence, and one that takes the first
    recognised word instead of the latest keeps a replaced confidence. A
    bare verdict reads None, and the mark's time stays the seed's."""
    score = load_module("score")

    def note(note_id, card, texts):
        return {
            "id": note_id, "kind": "good", "resolved": False, "deleted": False,
            "anchor": {"card_id": card},
            "messages": [{"author": "human", "at": "2026-01-01T00:00:%02d.000000Z" % (10 + i),
                          "text": text} for i, text in enumerate(texts)],
        }

    notes = [
        note("n1", "c01", ["good", "maybe", "sure", "it looks right to me"]),
        note("n2", "c02", ["good", "because the label reads well"]),
        note("n3", "c03", ["good"]),
    ]
    (tmp_path / "review.notes.0.json").write_text(
        json.dumps({"notes": notes}), encoding="utf-8")
    marks = score.read_marks(tmp_path)
    assert {card: mark["confidence"] for card, mark in marks.items()} == {
        "c01": 3, "c02": None, "c03": None}
    assert marks["c01"]["at"] == "2026-01-01T00:00:10.000000Z"
