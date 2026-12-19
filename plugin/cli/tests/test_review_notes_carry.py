"""Tests for the carry of notes into the next review of a document.

What they pin (builds on `test_review_notes.py`).

    A review requested for a document an earlier review listed starts with the
    notes file of that document holding the newest earlier review's notes for
    it: every note not deleted, with all its messages (the human's and
    Compass's, in order), its kind, resolved flag and anchor, each marked
    `carried_from` the review it came from. The notes file is written before
    the request file, so no page sees the review without it. A note carried
    once is carried again by the next review (a chain). The earlier review's
    files are never touched. A document no earlier review listed, or one an
    earlier review listed with no notes, gets no notes file.

Adversarial themes: a carry to a different file, a carry by position instead
of by document, a deleted note that returns, a reply lost or reordered, a
resolved note that reopens, two reviews numbering notes alike, a chain that
stops at one hop or reaches back past the newest earlier review, an earlier
review whose files change, a notes file that appears after the request, and a
withdrawn pending review whose notes are lost.
"""
import json
import os
import sys
import time
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
from tests.test_review_notes import (  # noqa: E402
    NotesProject, find_note, make_message, make_note)
from tests.test_review_per_document_verdict import PLAN, SPEC1, SPEC2  # noqa: E402

STAMP_SECONDS = 1.1  # a request id's stamp has a one second resolution


class Carry(NotesProject):
    def settle(self):
        """Close every open review, so a later request leaves their request
        files in place instead of withdrawing them."""
        for path, _ in reviewlib._pending_entries(self.vault):
            reviewlib.closed_path(path).write_bytes(b"")

    def later_send(self, *paths):
        """The id of a review of `paths` sent after a stamp second has passed,
        the earlier reviews being closed first."""
        self.settle()
        return self.later_send_pending(*paths)

    def later_send_pending(self, *paths):
        time.sleep(STAMP_SECONDS)
        return self.send(*map(str, paths))["id"]

    def files_of(self, rid):
        directory = reviewlib.review_dir(self.vault)
        return {p.name: p.read_bytes() for p in sorted(directory.iterdir()) if p.name.startswith(rid + ".")}

    def rich_notes(self):
        return [
            make_note("n1", "comment", "Intro", "make this clearer",
                      [make_message("human", "first thought", 1), make_message("compass", "asked back", 2),
                       make_message("human", "still unclear", 3)]),
            make_note("n2", "good", "Gate", "the gate", [make_message("human", "good card", 4)], resolved=True),
            make_note("n3", "bad", "Plan", "the plan", [make_message("human", "bad card", 5)]),
        ]

    def carried_fields(self, note):
        return {k: v for k, v in note.items() if k != "carried_from"}


class SameFile(Carry):
    def test_the_next_review_of_a_document_starts_with_the_notes_of_the_earlier_review(self):
        """Adversarial where: nothing is carried, a field of a note (kind,
        resolved flag, anchor, a message of either author) is lost, or the
        carried note is not marked with the review it came from."""
        first = self.start_review(self.rich_notes())
        second = self.later_send(self.doc)
        held = self.read_notes(second)
        self.assertEqual(held["id"], second)
        self.assertEqual(held["index"], 0)
        self.assertEqual(held["file"], SPEC1)
        self.assertEqual(held["status"], None)
        self.assertEqual([self.carried_fields(n) for n in held["notes"]], self.rich_notes())
        self.assertEqual({n["carried_from"] for n in held["notes"]}, {first})

    def test_a_resolved_note_carries_as_resolved_and_a_verdict_note_keeps_its_kind(self):
        """Adversarial where: the carry reopens a resolved note or turns a
        Good or Bad verdict note into a plain note."""
        self.start_review(self.rich_notes())
        held = self.read_notes(self.later_send(self.doc))
        self.assertIs(find_note(held, "n2")["resolved"], True)
        self.assertIs(find_note(held, "n3")["resolved"], False)
        self.assertEqual([n["kind"] for n in held["notes"]], ["comment", "good", "bad"])

    def test_replies_of_compass_carry_in_order_after_the_human_messages(self):
        """Adversarial where: replies written with `--reply` are left behind,
        or the messages come back in another order."""
        first = self.start_review([make_note("n1", messages=[make_message("human", "question", 1)])])
        for text in ("answer one", "answer two"):
            code, out, err = self.review("--reply", first, "n1", text)
            self.assertEqual(code, 0, (out, err))
        held = self.read_notes(self.later_send(self.doc))
        messages = find_note(held, "n1")["messages"]
        self.assertEqual([(m["author"], m["text"]) for m in messages],
                         [("human", "question"), ("compass", "answer one"), ("compass", "answer two")])

    def test_a_deleted_note_does_not_carry(self):
        """Adversarial where: a note marked deleted returns in the next
        review."""
        notes = [make_note("n1"), make_note("n2", deleted=True), make_note("n3")]
        self.start_review(notes)
        held = self.read_notes(self.later_send(self.doc))
        self.assertEqual([n["id"] for n in held["notes"]], ["n1", "n3"])

    def test_a_review_whose_notes_are_all_deleted_seeds_no_file(self):
        """Adversarial where: an empty notes file is written, so a review with
        no notes shows as one with a notes file."""
        first = self.start_review([make_note("n1", deleted=True)])
        second = self.later_send(self.doc)
        self.assertFalse(self.notes_path(second).exists())
        self.assertTrue(self.notes_path(first).exists())

    def test_an_earlier_review_with_no_notes_file_seeds_nothing(self):
        """Adversarial where: a missing notes file raises or writes a file."""
        self.send(str(self.doc))
        second = self.later_send(self.doc)
        self.assertFalse(self.notes_path(second).exists())

    def test_the_draft_and_status_do_not_carry(self):
        """Adversarial where: a draft the human never sent or a status of
        Compass's work on the earlier review reaches the new review."""
        self.start_review([make_note("n1")], draft="unsent words",
                          status={"state": "working", "text": "busy", "step": None, "of": None},
                          tour=[{"note": "n1", "text": "look here"}])
        held = self.read_notes(self.later_send(self.doc))
        self.assertEqual((held["draft"], held["status"]), ("", None))


class Targets(Carry):
    def test_a_different_file_gets_no_notes(self):
        """Adversarial where: the newest review carries into whatever is
        reviewed next."""
        self.start_review([make_note("n1")])
        second = self.later_send(self.spec2)
        self.assertFalse(self.notes_path(second).exists())

    def test_a_multi_document_review_carries_each_document_by_its_path_not_its_position(self):
        """Adversarial where: notes follow the position of the document in the
        request, so a reordered request puts the notes on the wrong document."""
        first = self.start_trio()
        self.write_notes(first, [make_note("n1", messages=[make_message("human", "on the plan", 1)])],
                         index=0, file=PLAN)
        self.write_notes(first, [make_note("n1", messages=[make_message("human", "on spec two", 2)])],
                         index=2, file=SPEC2)
        second = self.later_send(self.spec2, self.doc, self.plan)
        on_spec_two = self.read_notes(second, 0)
        on_plan = self.read_notes(second, 2)
        self.assertEqual(on_spec_two["file"], SPEC2)
        self.assertEqual(on_spec_two["notes"][0]["messages"][0]["text"], "on spec two")
        self.assertEqual(on_plan["file"], PLAN)
        self.assertEqual(on_plan["notes"][0]["messages"][0]["text"], "on the plan")
        self.assertFalse(self.notes_path(second, 1).exists())

    def test_each_document_takes_the_newest_earlier_review_that_lists_it(self):
        """Adversarial where: the carry reads the newest review of any file,
        or an older review of the document wins."""
        first = self.start_trio()
        self.write_notes(first, [make_note("n1", messages=[make_message("human", "plan note", 1)])],
                         index=0, file=PLAN)
        other = self.later_send(self.spec2)
        self.write_notes(other, [make_note("n1", messages=[make_message("human", "spec two note", 2)])],
                         index=0, file=SPEC2)
        third = self.later_send(self.plan, self.spec2)
        self.assertEqual(self.read_notes(third, 0)["notes"][0]["messages"][0]["text"], "plan note")
        self.assertEqual(self.read_notes(third, 1)["notes"][0]["messages"][0]["text"], "spec two note")

    def test_a_one_document_review_of_a_member_of_a_multi_document_review_carries(self):
        """Adversarial where: only a request that lists exactly one document
        is looked at."""
        first = self.start_trio()
        self.write_notes(first, [make_note("n1")], index=1, file=SPEC1)
        second = self.later_send(self.doc)
        self.assertEqual(self.read_notes(second)["notes"][0]["id"], "n1")


class Ids(Carry):
    def test_a_note_the_new_page_numbers_like_a_carried_one_gets_its_own_id(self):
        """Adversarial where: the new review's first note is numbered n1 by a
        page that has not seen the carried n1, and it overwrites it."""
        self.start_review([make_note("n1", messages=[make_message("human", "carried words", 1)]), make_note("n2")])
        second = self.later_send(self.doc)
        fresh = make_note("n1", messages=[make_message("human", "written in the new review", 9)])
        reviewlib.save_page_notes(self.request_path(second), 0, [fresh], {}, {})
        held = self.read_notes(second)
        ids = [n["id"] for n in held["notes"]]
        self.assertEqual(len(ids), len(set(ids)), ids)
        self.assertEqual(len(ids), 3)
        texts = {n["messages"][0]["text"] for n in held["notes"]}
        self.assertEqual(texts, {"carried words", "words of n2", "written in the new review"})

    def test_repeated_ids_in_the_earlier_file_are_made_unique(self):
        """Adversarial where: an earlier file holding one id twice seeds a file
        with the same id twice."""
        self.start_review([make_note("n1", messages=[make_message("human", "one", 1)]),
                           make_note("n1", messages=[make_message("human", "two", 2)])])
        held = self.read_notes(self.later_send(self.doc))
        ids = [n["id"] for n in held["notes"]]
        self.assertEqual(len(set(ids)), 2, ids)
        self.assertEqual([n["messages"][0]["text"] for n in held["notes"]], ["one", "two"])


class Chain(Carry):
    def test_a_note_carried_once_carries_again_with_the_notes_written_since(self):
        """Adversarial where: the chain stops after one hop, a reply written in
        the middle review is lost, or the third review reaches back past the
        second."""
        first = self.start_review([make_note("n1", messages=[make_message("human", "from the start", 1)])])
        second = self.later_send(self.doc)
        code, out, err = self.review("--reply", second, "n1", "reply in the middle")
        self.assertEqual(code, 0, (out, err))
        fresh = make_note("n9", messages=[make_message("human", "written in the middle", 5)])
        reviewlib.save_page_notes(self.request_path(second), 0, [fresh], {}, {})
        third = self.later_send(self.doc)
        held = self.read_notes(third)
        self.assertEqual([n["id"] for n in held["notes"]], ["n1", "n9"])
        self.assertEqual([m["text"] for m in find_note(held, "n1")["messages"]],
                         ["from the start", "reply in the middle"])
        self.assertEqual({n["carried_from"] for n in held["notes"]}, {second})
        self.assertNotEqual(first, second)

    def test_a_note_deleted_in_the_middle_review_stops_carrying(self):
        """Adversarial where: the third review reads the first review's
        notes, so a note the human deleted in the second comes back."""
        self.start_review([make_note("n1"), make_note("n2")])
        second = self.later_send(self.doc)
        body = self.read_notes(second)
        find_note(body, "n1")["deleted"] = True
        self.notes_path(second).write_text(json.dumps(body), encoding="utf-8")
        third = self.later_send(self.doc)
        self.assertEqual([n["id"] for n in self.read_notes(third)["notes"]], ["n2"])

    def test_a_resolved_note_stays_resolved_through_the_chain(self):
        """Adversarial where: a later hop resets the resolved flag."""
        self.start_review([make_note("n1", resolved=True)])
        self.later_send(self.doc)
        third = self.later_send(self.doc)
        self.assertIs(self.read_notes(third)["notes"][0]["resolved"], True)


class Untouched(Carry):
    def test_the_files_of_the_earlier_reviews_are_byte_identical_after_the_carry(self):
        """Adversarial where: the carry edits, moves or removes a file of the
        review it reads, or marks the note it copies."""
        first = self.start_review(self.rich_notes())
        self.settle()
        before_first = self.files_of(first)
        second = self.later_send(self.doc)
        self.settle()
        before_second = self.files_of(second)
        self.assertIn(f"{first}.request.json", before_first)
        self.later_send(self.doc)
        self.assertEqual(self.files_of(first), before_first)
        self.assertEqual(self.files_of(second), before_second)
        self.assertIn(f"{first}.notes.0.json", before_first)
        self.assertNotIn("carried_from", before_first[f"{first}.notes.0.json"].decode("utf-8"))

    def test_a_pending_review_withdrawn_by_the_new_request_still_hands_on_its_notes(self):
        """Adversarial where: the older pending review is withdrawn before its
        notes are read, so the notes of a review nobody answered are lost."""
        first = self.start_review([make_note("n1")])
        second = self.later_send_pending(self.doc)
        self.assertFalse(self.request_path(first).exists())
        self.assertEqual(self.read_notes(second)["notes"][0]["id"], "n1")
        self.assertTrue(self.notes_path(first).exists())


class BeforeAnyPage(Carry):
    def test_the_notes_file_exists_when_the_request_file_is_written(self):
        """Adversarial where: the seed is written after the request, so a page
        that loads in between saves its own file and the carry is lost or
        overwritten."""
        first = self.start_review(self.rich_notes())
        surface = self.request(first)["surface"]
        self.settle()
        time.sleep(STAMP_SECONDS)
        seen = {}
        real = reviewlib._write_atomic

        def watch(path, data):
            if path.name.endswith(".request.json"):
                rid = path.name[: -len(".request.json")]
                seen["notes"] = (path.parent / f"{rid}.notes.0.json").exists()
            return real(path, data)

        with mock.patch.object(reviewlib, "_write_atomic", watch):
            reviewlib.write_request(self.vault, surface, self.vault, self.doc, "again")
        self.assertIs(seen.get("notes"), True)

    def test_a_request_that_cannot_be_written_leaves_no_seeded_file_behind(self):
        """Adversarial where: a failed request leaves a notes file with no
        request beside it."""
        first = self.start_review(self.rich_notes())
        surface = self.request(first)["surface"]
        self.settle()
        time.sleep(STAMP_SECONDS)
        before = sorted(p.name for p in reviewlib.review_dir(self.vault).iterdir())

        def refuse(path, data):
            raise OSError("disk full")

        with mock.patch.object(reviewlib, "_write_atomic", refuse):
            with self.assertRaises(OSError):
                reviewlib.write_request(self.vault, surface, self.vault, self.doc, "again")
        self.assertEqual(sorted(p.name for p in reviewlib.review_dir(self.vault).iterdir()), before)


STEPS = [{"note": "n2", "text": "The gate card now names its owner."}, {"note": "n1", "text": "The intro is unchanged."}]


class Tours(Carry):
    def write_steps(self, steps):
        path = self.base / "steps.json"
        path.write_text(json.dumps(steps), encoding="utf-8")
        return path

    def store_tour(self, rid, steps):
        code, out, err = self.review("--tour", rid, str(self.write_steps(steps)))
        self.assertEqual(code, 0, (out, err))

    def progress_done(self, rid):
        return self.review("--progress", rid, "done", "ready for your review")

    def test_the_tour_carries_in_order_and_the_status_does_not(self):
        """Adversarial where: the new page opens with no tour, the steps come
        back in another order, or the status of the earlier review rides along."""
        self.start_review(self.rich_notes(), tour=STEPS,
                          status={"state": "done", "text": "ready", "step": None, "of": None})
        held = self.read_notes(self.later_send(self.doc))
        self.assertEqual(held["tour"], STEPS)
        self.assertIsNone(held["status"])

    def test_a_tour_step_naming_a_deleted_note_does_not_carry(self):
        """Adversarial where: a step names a note that was not carried, so the
        tour points at nothing."""
        self.start_review([make_note("n1"), make_note("n2", deleted=True)], tour=STEPS)
        held = self.read_notes(self.later_send(self.doc))
        self.assertEqual(held["tour"], [STEPS[1]])
        self.assertEqual([n["id"] for n in held["notes"]], ["n1"])

    def test_every_carried_step_names_a_note_of_the_new_file_when_ids_repeat(self):
        """Adversarial where: the carry renumbers a repeated note id and the
        tour keeps naming an id that no longer exists, or names none."""
        self.start_review([make_note("n1"), make_note("n1")], tour=[{"note": "n1", "text": "Look here."}])
        held = self.read_notes(self.later_send(self.doc))
        ids = {n["id"] for n in held["notes"]}
        self.assertEqual(len(ids), 2)
        self.assertTrue(held["tour"])
        self.assertTrue(all(step["note"] in ids for step in held["tour"]), (held["tour"], ids))

    def test_the_carried_tour_is_a_copy_and_the_earlier_file_is_untouched(self):
        """Adversarial where: the new review shares the earlier tour, so a
        later --tour changes the earlier review's file."""
        first = self.start_review(self.rich_notes(), tour=STEPS)
        before = self.notes_path(first).read_bytes()
        second = self.later_send(self.doc)
        self.store_tour(second, [{"note": "n3", "text": "A new step."}])
        self.assertEqual(self.notes_path(first).read_bytes(), before)

    def test_a_stored_tour_replaces_the_carried_one_whole(self):
        """Adversarial where: the new tour is appended to the carried steps."""
        self.start_review(self.rich_notes(), tour=STEPS)
        second = self.later_send(self.doc)
        new = [{"note": "n3", "text": "The plan card lost a row. It was a duplicate."}]
        self.store_tour(second, new)
        self.assertEqual(self.read_notes(second)["tour"], new)

    def test_the_tour_carries_through_a_chain_until_replaced(self):
        """Adversarial where: the chain stops after one hop, or the third
        review reads the first review's tour past the replacement."""
        self.start_review(self.rich_notes(), tour=STEPS)
        second = self.later_send(self.doc)
        third = self.later_send(self.doc)
        self.assertEqual(self.read_notes(third)["tour"], STEPS)
        new = [{"note": "n3", "text": "Only this changed."}]
        self.store_tour(third, new)
        self.assertEqual(self.read_notes(self.later_send(self.doc))["tour"], new)
        self.assertEqual(self.read_notes(second)["tour"], STEPS)

    def test_a_multi_document_review_carries_each_documents_tour_by_path(self):
        """Adversarial where: the tour of one document lands in the notes file
        of another."""
        first = self.start_trio()
        self.write_notes(first, [make_note("a1")], index=0, file=PLAN, tour=[{"note": "a1", "text": "One."}])
        self.write_notes(first, [make_note("b1")], index=2, file=SPEC2, tour=[{"note": "b1", "text": "Two."}])
        second = self.later_send(self.spec2, self.doc, self.plan)
        self.assertEqual(self.read_notes(second, 0)["tour"], [{"note": "b1", "text": "Two."}])
        self.assertEqual(self.read_notes(second, 2)["tour"], [{"note": "a1", "text": "One."}])

    def test_a_first_review_reports_done_without_a_tour(self):
        """Adversarial where: the refusal reaches a review no earlier review
        lists."""
        first = self.start_review(self.rich_notes())
        code, out, err = self.progress_done(first)
        self.assertEqual(code, 0, (out, err))
        self.assertEqual(self.read_notes(first)["status"]["state"], "done")

    def test_done_on_a_revision_is_refused_without_a_stored_tour(self):
        """Adversarial where: done is accepted, or the refusal leaves the
        status changed, or its message does not say what to write."""
        self.start_review(self.rich_notes(), tour=STEPS)
        second = self.later_send(self.doc)
        code, out, err = self.progress_done(second)
        self.assertEqual(code, 1, (out, err))
        self.assertIn("what changed and why", err)
        self.assertIn("stayed the same", err)
        self.assertIsNone(self.read_notes(second)["status"])

    def test_done_on_a_revision_is_allowed_after_a_tour_is_stored(self):
        """Adversarial where: a stored tour does not lift the refusal."""
        self.start_review(self.rich_notes(), tour=STEPS)
        second = self.later_send(self.doc)
        self.store_tour(second, STEPS)
        code, out, err = self.progress_done(second)
        self.assertEqual(code, 0, (out, err))
        self.assertEqual(self.read_notes(second)["status"]["state"], "done")

    def test_working_on_a_revision_is_never_refused(self):
        """Adversarial where: the refusal also blocks the working status that
        comes before the tour."""
        self.start_review(self.rich_notes())
        second = self.later_send(self.doc)
        code, out, err = self.review("--progress", second, "working", "revising")
        self.assertEqual(code, 0, (out, err))

    def test_the_carried_tour_alone_does_not_lift_the_refusal_in_the_next_review(self):
        """Adversarial where: a tour stored in one review counts as stored in
        the review that carried it."""
        self.start_review(self.rich_notes(), tour=STEPS)
        second = self.later_send(self.doc)
        self.store_tour(second, STEPS)
        third = self.later_send(self.doc)
        code, out, err = self.progress_done(third)
        self.assertEqual(code, 1, (out, err))

    def test_done_is_refused_when_the_earlier_review_was_withdrawn_by_the_new_request(self):
        """Adversarial where: the withdrawn earlier review's request file is
        gone, so the new review no longer shows as a revision and done passes
        without a tour."""
        self.start_review(self.rich_notes(), tour=STEPS)
        second = self.later_send_pending(self.doc)
        self.assertEqual(self.read_notes(second)["tour"], STEPS)
        code, out, err = self.progress_done(second)
        self.assertEqual(code, 1, (out, err))

    def test_done_is_allowed_on_a_revision_whose_notes_file_holds_no_note(self):
        """Adversarial where: a notes file the page made for a draft holds no
        note, no tour can be stored, and done stays refused for good."""
        self.send(str(self.doc))
        second = self.later_send(self.doc)
        reviewlib.save_draft(self.request_path(second), 0, "n1", "typed words")
        code, out, err = self.progress_done(second)
        self.assertEqual(code, 0, (out, err))

    def test_a_malformed_tour_in_the_earlier_file_carries_as_no_tour(self):
        """Adversarial where: a tour that is not a list raises in the carry."""
        self.start_review([make_note("n1")], tour=7)
        held = self.read_notes(self.later_send(self.doc))
        self.assertEqual(held["tour"], [])
