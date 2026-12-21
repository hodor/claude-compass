"""Tests for messages the human deleted from a note on a review page.

A page that deletes one message of the human sends the note without it and with
`removed`, a list of `{"author", "at"}` naming each deleted message. The notes
file then holds the note without that message, whatever copy (the file's, a
reply's, a stale page's) still lists it, and a note left with no messages is
not open.

Adversarial themes: a `--reply` written from a copy that still holds the
deleted message, a stale page save that brings it back, a send whose wait
prints a deleted message or counts an emptied note as open.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
from tests.test_review_notes import NotesProject, find_note, make_message, make_note  # noqa: E402
from tests.test_review_per_document_verdict import SPEC1  # noqa: E402


def key(message):
    return {"author": message["author"], "at": message["at"]}


class DeletedMessages(NotesProject):
    def save(self, rid, notes, bases=None):
        return reviewlib.save_page_notes(self.request_path(rid), 0, notes, bases or {}, {})

    def test_a_reply_and_a_stale_page_save_after_a_delete_never_bring_the_message_back(self):
        """Adversarial where: the reply's merge or a page that still shows the
        deleted message (it saved before the delete reached it) adds it to the
        file again, or the file forgets which message was deleted."""
        kept = make_message("human", "keep this", 1)
        gone = make_message("human", "take this out", 2)
        rid = self.start_review([make_note("n1", messages=[kept, gone])])
        before = make_note("n1", messages=[kept, gone])
        self.save(rid, [{**before, "messages": [kept], "removed": [key(gone)]}], {"n1": before})
        code, out, err = self.review("--reply", rid, "n1", "an answer")
        self.assertEqual(code, 0, (out, err))
        self.save(rid, [make_note("n1", messages=[kept, gone, make_message("human", "later", 3)])], {"n1": before})
        note = find_note(self.read_notes(rid), "n1")
        self.assertEqual([m["text"] for m in note["messages"]], ["keep this", "later", "an answer"])
        self.assertEqual(note["removed"], [key(gone)])
        self.assertIs(note["deleted"], False)

    def test_the_wait_does_not_hand_on_a_deleted_message_or_a_note_left_empty(self):
        """Adversarial where: a note whose last message of the human was
        deleted after Compass answered is still open, a note whose only message
        was deleted counts as open, or the deleted text reaches the wait output."""
        asked = make_message("human", "a question", 1)
        answered = make_message("compass", "answered", 2)
        retracted = make_message("human", "a follow up I take back", 3)
        lone = make_message("human", "only words", 1)
        rid = self.start_review([make_note("n1", messages=[asked, answered, retracted]),
                                 make_note("n2", messages=[lone]),
                                 make_note("n3", messages=[make_message("human", "still open", 1)])])
        self.save(rid, [make_note("n1", messages=[asked, answered]) | {"removed": [key(retracted)]},
                        make_note("n2", messages=[]) | {"removed": [key(lone)]}])
        self.write_send(rid)
        code, out, _ = self.wait_for(rid)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.lines_starting(out, "sent "), [f"sent {rid} 1: {SPEC1}: 1 open notes"])
        self.assertEqual(self.lines_starting(out, "note "), ['note n3 comment card "Intro": "quoted words"'])
        for left_out in ("a follow up I take back", "only words"):
            self.assertNotIn(left_out, out)
        self.assertEqual(find_note(self.read_notes(rid), "n2")["messages"], [])
        self.assertFalse(reviewlib.is_open_note(find_note(self.read_notes(rid), "n2")))

    def test_a_removed_entry_that_is_not_an_author_and_a_time_takes_nothing_out(self):
        """Adversarial where: a malformed `removed` entry (no time, a number,
        not a dict) matches messages and deletes them, or breaks the save."""
        words = make_message("human", "stay", 1)
        rid = self.start_review([make_note("n1", messages=[words])])
        self.save(rid, [make_note("n1", messages=[words]) | {"removed": [{"author": "human"}, 7, "x", {"at": words["at"]}]}])
        note = find_note(self.read_notes(rid), "n1")
        self.assertEqual(note["messages"], [words])
