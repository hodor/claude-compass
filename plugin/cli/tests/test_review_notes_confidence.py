"""Tests for the confidence of a verdict note in a review's notes file.

A verdict note (kind good, bad or research on a whole card) carries
`confidence` (sure, maybe, guess or null) and `confidence_at`, the time it was
last set or cleared. A note written with no `confidence` field holds its
confidence as human messages of those words, the latest one counting. The wait
prints the confidence after the kind: `note n1 good (sure) card ...`, and a
confidence changed after the last message makes the note open.

Adversarial themes: a cleared confidence the merge does not carry to the file,
a change after Compass's reply that the wait does not hand on, a confidence
word from Compass or in a plain note read as the human's, a confidence change
the web host never pushes to another open page.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import reviewserve  # noqa: E402
from tests.test_review_notes import NotesProject, find_note, make_message, make_note  # noqa: E402
from tests.test_review_per_document_verdict import SPEC1  # noqa: E402


def verdict(note_id, kind, messages, **extra):
    note = make_note(note_id, kind=kind, messages=messages)
    note.update(extra)
    return note


class Confidence(unittest.TestCase):
    def test_the_confidence_field_wins_and_an_old_note_reads_its_latest_word(self):
        """Adversarial where: a note with the field still reads its messages
        (so a cleared confidence comes back), an old note reads the first word,
        Compass's word, a word with other case or spacing missed, or a plain
        note's message "sure" is a confidence."""
        words = [make_message("human", "good", 1), make_message("human", "sure", 2),
                 make_message("human", " Maybe ", 3), make_message("compass", "guess", 4)]
        rows = [
            ("field set", verdict("n1", "good", words, confidence="guess"), "guess"),
            ("field cleared", verdict("n1", "good", words, confidence=None), None),
            ("field not a word", verdict("n1", "good", words, confidence="very"), None),
            ("old note: latest human word", verdict("n1", "good", words), "maybe"),
            ("old note with no word", verdict("n1", "bad", words[:1]), None),
            ("plain note", verdict("n1", "comment", words), None),
            ("not a dict", "n1", None),
        ]
        for name, note, want in rows:
            with self.subTest(name):
                self.assertEqual(reviewlib.note_confidence(note), want)

    def test_a_confidence_changed_after_the_last_message_opens_the_note(self):
        """Adversarial where: a change after Compass answered is not open, a
        change before the answer is, a time that is not a time opens it, or a
        note with no message is open."""
        asked = [make_message("human", "good", 1), make_message("compass", "noted", 2)]
        rows = [
            ("changed after the answer", verdict("n1", "good", asked, confidence="sure", confidence_at="2026-01-03T10:00:00+00:00"), True),
            ("cleared after the answer", verdict("n1", "good", asked, confidence=None, confidence_at="2026-01-03T10:00:00+00:00"), True),
            ("changed before the answer", verdict("n1", "good", asked, confidence="sure", confidence_at="2026-01-01T12:00:00+00:00"), False),
            ("a time that is not a time", verdict("n1", "good", asked, confidence="sure", confidence_at="soon"), False),
            ("no message", verdict("n1", "good", [], confidence="sure", confidence_at="2026-01-03T10:00:00+00:00"), False),
            ("resolved", verdict("n1", "good", asked, confidence="sure", confidence_at="2026-01-03T10:00:00+00:00", resolved=True), False),
        ]
        for name, note, want in rows:
            with self.subTest(name):
                self.assertIs(reviewlib.is_open_note(note), want)

    def test_the_web_host_tells_a_page_of_a_changed_confidence(self):
        """Adversarial where: only new messages count as news, so a
        confidence set or cleared on one page never reaches another."""
        base = verdict("n1", "good", [make_message("human", "good", 1)], confidence="sure", confidence_at="2026-01-02T10:00:00+00:00")
        known = {}
        reviewserve.remember_notes(known, [base])
        self.assertFalse(reviewserve.holds_more([base], [known]))
        for changed in ({**base, "confidence": None, "confidence_at": "2026-01-03T10:00:00+00:00"},
                        {**base, "confidence": "maybe", "confidence_at": "2026-01-03T10:00:00+00:00"}):
            self.assertTrue(reviewserve.holds_more([changed], [known]))


class ConfidenceInTheFile(NotesProject):
    def test_a_cleared_confidence_from_the_page_reaches_the_file(self):
        """Adversarial where: the merge reads a null confidence as nothing to
        change and the file keeps the old word."""
        seed = [make_message("human", "good", 1)]
        before = verdict("n1", "good", seed, confidence="sure", confidence_at="2026-01-02T10:00:00+00:00")
        rid = self.start_review([before])
        page = {**before, "confidence": None, "confidence_at": "2026-01-03T10:00:00+00:00"}
        reviewlib.save_page_notes(self.request_path(rid), 0, [page], {"n1": before}, {})
        note = find_note(self.read_notes(rid), "n1")
        self.assertEqual((note["confidence"], note["confidence_at"]), (None, "2026-01-03T10:00:00+00:00"))
        self.assertEqual(note["messages"], seed)

    def test_the_wait_prints_the_confidence_after_the_kind_and_hands_on_a_change_after_a_reply(self):
        """Adversarial where: the confidence is missing from the note line, a
        note with none gets empty brackets, or a verdict whose confidence
        changed after Compass's reply is not handed on."""
        answered = [make_message("human", "good", 1), make_message("compass", "noted", 2)]
        rid = self.start_review([
            verdict("n1", "good", answered, confidence="sure", confidence_at="2026-01-03T10:00:00+00:00"),
            verdict("n2", "bad", [make_message("human", "bad", 1)], confidence=None, confidence_at="2026-01-01T11:00:00+00:00"),
            verdict("n3", "research", [make_message("human", "needs research", 1), make_message("human", "guess", 2)]),
        ])
        self.write_send(rid)
        code, out, _ = self.wait_for(rid)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.lines_starting(out, "sent "), [f"sent {rid} 1: {SPEC1}: 3 open notes"])
        self.assertEqual(self.lines_starting(out, "note "), [
            'note n1 good (sure) card "Intro": "quoted words"',
            'note n2 bad card "Intro": "quoted words"',
            'note n3 research (guess) card "Intro": "quoted words"',
        ])
