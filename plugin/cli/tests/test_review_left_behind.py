"""Tests for what a review keeps listed when work on it is left behind.

What they pin.

    An answer or a send nobody took keeps a revisable review from ending by its
    age: the session's hooks go on listing it until a waiter takes it or
    `<id>.closed` is written.

    A several-document review is judged document by document. A newer review
    of some of its documents takes those over; the others keep their own
    state. The older review is closed by the newer request only when every
    other document is approved and its answer taken, and it reads `replaced`
    only when a newer review holds every document.

Adversarial themes: an answer that leaves every list after a day, a service
timer that fires without end on a review its age can no longer close, one
newer document hiding the state of the others, and the verdict of a document
taken over speaking for the ones that stay.
"""

import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewindex  # noqa: E402
import reviewlib  # noqa: E402
from tests.test_review_per_document_verdict import PerDocument  # noqa: E402
from tests.test_review_stalled import EDITOR_READ, SESSION  # noqa: E402
from tests.test_review_web_next_version import ids_ahead  # noqa: E402

DAY = reviewlib.REVISE_SECONDS


class LeftBehind(PerDocument):
    asked = 0

    def ask(self, *docs, session=SESSION):
        """A review of `docs` asked by `session`, later than every one before."""
        self.git("commit", "--allow-empty", "-q", "-m", "asked")
        self.asked += 1
        with ids_ahead(self.asked), mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": session}):
            return self.send(*map(str, docs))["id"]

    def load(self, rid):
        return json.loads(self.request_path(rid).read_text(encoding="utf-8"))

    def answer(self, rid, position, word, ago=0):
        path = self.request_path(rid)
        before = set(path.parent.glob(f"{rid}.verdict*.json"))
        reviewlib.answer_document(path, self.load(rid), position, word, "change it" if word == "changes" else "")
        for written in set(path.parent.glob(f"{rid}.verdict*.json")) - before:
            body = json.loads(written.read_text(encoding="utf-8"))
            body["at"] = datetime.fromtimestamp(time.time() - ago, timezone.utc).isoformat()
            written.write_text(json.dumps(body), encoding="utf-8")

    def take(self, rid):
        for path in reviewlib._answer_files(self.request_path(rid), self.load(rid)):
            reviewlib.marker_of(path).write_bytes(b"")

    def listed(self, rid):
        directory = reviewlib.review_dir(self.vault)
        return rid in [path.name.split(".")[0] for path, _ in reviewlib.list_reviews_of(directory, SESSION)]

    def lifecycle(self, rid):
        return reviewlib.review_state(self.request_path(rid), only=("lifecycle",))["parts"]["lifecycle"]

    def part(self, rid, name):
        return reviewlib.review_state(self.request_path(rid), only=(name,))["parts"][name]

    def end_turn(self):
        reviewlib.write_turn(reviewlib.review_dir(self.vault), SESSION, "ended")

    def shown_state(self, rid):
        shown = reviewlib.read_shown_status(self.request_path(rid))
        return shown and shown["state"]

    def read_in_editor(self, rid):
        source = Path(__file__).resolve().parents[2] / "obsidian" / "compass-review" / "machine.js"
        done = subprocess.run(["node", "-e", EDITOR_READ, str(source), self.request_path(rid).as_posix()],
                              capture_output=True, text=True, encoding="utf-8", check=True)
        return json.loads(done.stdout)

    def assert_editor_agrees(self, rid):
        if not shutil.which("node"):
            self.skipTest("node is not installed")
        shown = reviewlib.read_shown_status(self.request_path(rid))
        self.assertEqual(self.read_in_editor(rid), shown if shown and shown.get("judged") else None)


class AnAnswerNobodyTook(LeftBehind):
    def test_an_untaken_answer_stays_listed_after_a_day_until_it_is_taken(self):
        """Adversarial where: the age rule ends the review and no hook ever
        names the answer again."""
        rid = self.ask(self.doc)
        self.answer(rid, 0, "changes", ago=2 * DAY)
        self.assertEqual(self.lifecycle(rid), "all_answered")
        self.assertTrue(self.listed(rid))
        self.take(rid)
        self.assertEqual(self.lifecycle(rid), "closed")
        self.assertFalse(self.listed(rid))

    def test_the_next_version_of_an_old_untaken_answer_is_still_being_prepared(self):
        """Adversarial where: the review stays open while its next version is
        dropped by age."""
        rid = self.ask(self.doc)
        self.answer(rid, 0, "changes", ago=2 * DAY)
        self.assertEqual(self.part(rid, "next"), "preparing")
        self.take(rid)
        self.assertEqual(self.part(rid, "next"), "no_next")

    def test_closing_the_review_ends_an_untaken_answer(self):
        rid = self.ask(self.doc)
        self.answer(rid, 0, "approved", ago=2 * DAY)
        reviewlib.closed_path(self.request_path(rid)).write_bytes(b"")
        self.assertFalse(self.listed(rid))

    def test_a_send_nobody_took_keeps_an_old_answered_review_listed(self):
        rid = self.ask(self.doc)
        self.answer(rid, 0, "approved", ago=2 * DAY)
        self.take(rid)
        send = self.request_path(rid).with_name(f"{rid}.send.1.json")
        send.write_text(json.dumps({"n": 1, "index": 0}), encoding="utf-8")
        self.assertTrue(self.listed(rid))
        reviewlib.marker_of(send).write_bytes(b"")
        self.assertFalse(self.listed(rid))

    def test_the_index_keeps_a_review_with_an_untaken_answer_open_and_sets_no_age_timer(self):
        """Adversarial where: the index keeps a past end time, so the service's
        timer fires again and again."""
        rid = self.ask(self.doc)
        self.answer(rid, 0, "approved", ago=2 * DAY)
        index = reviewindex.ReviewIndex(self.vault)
        self.assertIn(rid, index.open)
        self.assertNotIn(rid, index.ends)
        self.take(rid)
        index.update([p.name for p in reviewlib.review_dir(self.vault).glob(f"{rid}.*")])
        self.assertNotIn(rid, index.open)

    def test_the_editor_reads_an_old_untaken_answer_as_the_library_does(self):
        rid = self.ask(self.doc)
        self.answer(rid, 0, "approved", ago=2 * DAY)
        reviewlib.set_progress(self.request_path(rid), "working", "Applying")
        self.end_turn()
        self.assertEqual(self.shown_state(rid), "unheard")
        self.assert_editor_agrees(rid)


class ANewerReviewOfOneDocument(LeftBehind):
    def both(self, first, second):
        """A review of two documents, each answered and taken."""
        rid = self.ask(self.plan, self.spec2)
        self.answer(rid, 0, first)
        self.answer(rid, 1, second)
        self.take(rid)
        return rid

    def test_the_other_document_keeps_its_own_state(self):
        """Adversarial where: a newer review of one document silences the
        changes asked on the other."""
        rid = self.both("changes", "changes")
        self.ask(self.spec2, session="another-session")
        self.end_turn()
        self.assertFalse(reviewlib.closed_path(self.request_path(rid)).exists())
        self.assertEqual(self.lifecycle(rid), "all_answered")
        self.assertEqual(self.shown_state(rid), "stopped")
        self.assert_editor_agrees(rid)

    def test_the_verdict_of_the_taken_over_document_does_not_speak_for_the_rest(self):
        """Adversarial where: the changes asked on the document that moved on
        read as work left undone on the approved one."""
        rid = self.both("approved", "changes")
        self.ask(self.spec2)
        self.end_turn()
        self.assertTrue(reviewlib.closed_path(self.request_path(rid)).exists())
        self.assertNotEqual(self.shown_state(rid), "stopped")
        self.assert_editor_agrees(rid)

    def test_an_untaken_answer_on_another_document_keeps_the_review_listed(self):
        rid = self.ask(self.plan, self.spec2)
        self.answer(rid, 0, "approved")
        self.answer(rid, 1, "changes")
        self.ask(self.spec2)
        self.assertFalse(reviewlib.closed_path(self.request_path(rid)).exists())
        self.assertTrue(self.listed(rid))

    def test_an_untaken_answer_on_the_document_taken_over_still_keeps_the_review_listed(self):
        """Adversarial where: the age rule looks only at the documents that
        stayed, and the answer on the other is never handed on."""
        rid = self.ask(self.plan, self.spec2)
        self.answer(rid, 1, "changes", ago=2 * DAY)
        self.take(rid)
        self.answer(rid, 0, "changes", ago=2 * DAY)
        self.ask(self.plan)
        self.assertEqual(self.lifecycle(rid), "all_answered")
        self.assertTrue(self.listed(rid))

    def test_a_note_still_waiting_on_another_document_keeps_the_review_open(self):
        """Adversarial where: an approved document with a note nobody replied
        to is closed by a newer review of its neighbour."""
        rid = self.both("approved", "approved")
        note = {"id": "n1", "messages": [{"author": "human", "text": "why?", "at": "2026-01-01T00:00:00Z"}]}
        self.request_path(rid).with_name(f"{rid}.notes.0.json").write_text(
            json.dumps({"notes": [note]}), encoding="utf-8")
        self.ask(self.spec2)
        self.assertFalse(reviewlib.closed_path(self.request_path(rid)).exists())

    def test_a_document_taken_over_reads_moved_and_its_send_no_longer_counts(self):
        """Adversarial where: the actions of the older review still weigh the
        document the newer one holds."""
        rid = self.both("changes", "changes")
        send = self.request_path(rid).with_name(f"{rid}.send.1.json")
        send.write_text(json.dumps({"n": 1, "index": 1}), encoding="utf-8")
        reviewlib.marker_of(send).write_bytes(b"")
        self.assertEqual(self.part(rid, "send"), "taken")
        self.ask(self.spec2, session="another-session")
        self.assertEqual([d["moved"] for d in self.part(rid, "verdict")], [False, True])
        self.assertEqual(self.part(rid, "send"), "idle")

    def test_newer_reviews_of_every_document_replace_the_review(self):
        rid = self.both("changes", "changes")
        self.ask(self.spec2)
        self.ask(self.plan)
        self.assertEqual(self.lifecycle(rid), "replaced")
        self.end_turn()
        self.assertIsNone(self.shown_state(rid))
        self.assert_editor_agrees(rid)


if __name__ == "__main__":
    unittest.main()
