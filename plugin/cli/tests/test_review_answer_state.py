"""Tests for the answer part of `reviewlib.review_state`: what the review's files
say about the human's answer (an `<id>.verdict*.json` or `<id>.revision.*.json`
file) after it is written.

`idle` holds while no answer waits on Compass. `saved_waiting` holds while an
answer file has no `.taken` marker (the waiting command has not handed it on).
`taken` holds once every answer file has its marker and no `done` status covers
them: the status carries `after_answers`, the number of answer files handed on
when it was written, and covers the answers when that number is at least the
number of answer files. A status without the field covers them when its notes
file is no older than the newest marker. An ended review reads `idle`.

Adversarial themes: an answer read as idle (the bar says "Ready for you" for an
answer nobody took), a `done` written before the answer was handed on read as
the answer to it, a revision that leaves the earlier answer's `done` standing, a
review that ended while an answer waited, an Approve-only review that cannot
report done, and a table that does not carry the states.
"""

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
from tests.test_review_per_document_verdict import SPEC1  # noqa: E402
from tests.test_review_state import StateProject  # noqa: E402


class AnswerRound(StateProject):
    def answered(self, word="approved"):
        rid = self.start()
        self.see(rid)
        path = self.answer_whole(rid, word)
        return rid, path

    def take(self, path):
        reviewlib.marker_of(path).write_bytes(b"")

    def done(self, rid, after_answers=None, **extra):
        status = {"state": "done", "text": "x", "step": None, "of": None, "after_send": 0, **extra}
        if after_answers is not None:
            status["after_answers"] = after_answers
        self.write_notes(rid, [], status=status)

    def test_a_review_nobody_answered_reads_idle(self):
        rid = self.start()
        self.see(rid)
        self.assertEqual(self.part(rid, "answer"), "idle")

    def test_an_answer_with_no_marker_reads_saved_waiting_and_not_idle(self):
        """Adversarial where: the answer is read as settled, so the page says
        Ready for you before anyone took the answer."""
        rid, _ = self.answered()
        self.assertEqual(self.part(rid, "answer"), "saved_waiting")

    def test_an_answer_with_its_marker_reads_taken(self):
        rid, path = self.answered("changes")
        self.take(path)
        self.assertEqual(self.part(rid, "answer"), "taken")

    def test_a_done_that_counts_the_answer_ends_the_round(self):
        rid, path = self.answered()
        self.take(path)
        self.done(rid, after_answers=1)
        self.assertEqual(self.part(rid, "answer"), "idle")

    def test_a_done_written_before_the_answer_was_handed_on_does_not_end_it(self):
        """Adversarial where: any done status answers any answer."""
        rid, path = self.answered()
        self.take(path)
        self.done(rid, after_answers=0)
        self.assertEqual(self.part(rid, "answer"), "taken")

    def test_a_done_does_not_turn_an_untaken_answer_idle(self):
        rid, _ = self.answered()
        self.done(rid, after_answers=1)
        self.assertEqual(self.part(rid, "answer"), "saved_waiting")

    def test_a_revision_after_a_finished_round_reads_saved_waiting_then_taken_then_idle(self):
        """Adversarial where: the earlier answer's done covers a newer one."""
        rid, path = self.answered("approved")
        self.take(path)
        self.done(rid, after_answers=1)
        self.assertEqual(self.part(rid, "answer"), "idle")
        self.revise(rid, "changes")
        self.assertEqual(self.part(rid, "answer"), "saved_waiting")
        revision = reviewlib.revision_path(self.path_of(rid), 0, 1)
        self.take(revision)
        self.assertEqual(self.part(rid, "answer"), "taken")
        self.done(rid, after_answers=2)
        self.assertEqual(self.part(rid, "answer"), "idle")

    def test_a_status_with_no_count_covers_the_answer_only_when_it_is_no_older_than_the_marker(self):
        """Adversarial where: a status written before the answer was handed on,
        by a version that kept no count, ends the round."""
        rid, path = self.answered()
        self.take(path)
        marker = reviewlib.marker_of(path)
        self.done(rid)
        notes = self.notes_path(rid)
        before = marker.stat().st_mtime - 50
        os.utime(notes, (before, before))
        self.assertEqual(self.part(rid, "answer"), "taken")
        after = marker.stat().st_mtime + 50
        os.utime(notes, (after, after))
        self.assertEqual(self.part(rid, "answer"), "idle")

    def test_an_ended_review_reads_idle(self):
        """Adversarial where: a closed review keeps saying Compass is acting."""
        rid, path = self.answered()
        self.take(path)
        self.end(rid)
        self.assertEqual(self.part(rid, "answer"), "idle")

    def test_the_answer_part_changes_no_allowed_action(self):
        """Adversarial where: the new part refuses an action the files allowed."""
        rid, path = self.answered()
        before = self.state(rid)
        self.take(path)
        after = self.state(rid)
        self.assertEqual(before["allowed"], after["allowed"])
        self.assertEqual(before["refused"], after["refused"])

    def test_a_progress_status_records_how_many_answers_were_handed_on(self):
        rid, path = self.answered("changes")
        self.take(path)
        code, out, err = self.review("--progress", rid, "done", "Ready")
        self.assertEqual(code, 0, (out, err))
        status = self.read_notes(rid)["status"] if self.notes_path(rid).exists() else json.loads(
            reviewlib.progress_path(self.path_of(rid)).read_text("utf-8"))
        self.assertEqual(status["after_answers"], 1)
        self.assertEqual(self.part(rid, "answer"), "idle")

    def test_progress_works_on_a_review_with_no_notes_once_it_is_approved(self):
        """Adversarial where: an Approve-only review has no way to report done,
        so the answer reads taken until the review times out."""
        rid, path = self.answered("approved")
        self.assertFalse(self.notes_path(rid).exists())
        self.take(path)
        self.assertEqual(self.part(rid, "answer"), "taken")
        code, out, err = self.review("--progress", rid, "done", "Ready")
        self.assertEqual(code, 0, (out, err))
        self.assertEqual(self.part(rid, "answer"), "idle")

    def test_progress_on_an_unanswered_review_with_no_notes_is_still_refused(self):
        rid = self.start()
        code, _, err = self.review("--progress", rid, "working", "x")
        self.assertEqual(code, 1)
        self.assertIn("no notes file", err)


class AnswerStatesInTheTable(StateProject):
    def test_the_table_holds_the_answer_part_with_a_look_and_words_for_each_state(self):
        machine = reviewlib.load_machine()
        self.assertEqual(machine["parts"]["answer"]["states"], ["idle", "saved_waiting", "taken"])
        self.assertEqual(machine["parts"]["answer"]["read"], "files")
        for name in ("idle", "saved_waiting", "taken"):
            state = next(s for s in machine["states"] if s["part"] == "answer" and s["id"] == name)
            self.assertIn(state["look"], machine["looks"])
            self.assertTrue(state["message"].endswith("."))
        loud = [s for s in machine["priority"] if s.startswith("answer.")]
        self.assertEqual(sorted(loud), ["answer.saved_waiting", "answer.taken"])

    def test_the_two_loud_answer_states_are_shown_before_a_send_that_is_done(self):
        machine = reviewlib.load_machine()
        order = machine["priority"]
        for key in ("answer.saved_waiting", "answer.taken"):
            self.assertLess(order.index(key), order.index("send.done"))
            self.assertLess(order.index(key), order.index("agent.listening"))

    def test_a_state_reading_names_a_state_of_the_answer_part(self):
        rid = self.start()
        self.assertIn(self.state(rid)["parts"]["answer"], reviewlib.load_machine()["parts"]["answer"]["states"])
