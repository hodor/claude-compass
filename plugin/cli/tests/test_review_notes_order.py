"""Tests for the order in which the wait lists a review's notes: the order the
page shows them, by slide, then the top and then the left of the mark on its
slide (`anchor.spot`, written by the page), then the file's order. The shared
cases in `fixtures/notes_order/cases.json` are also run against the note
layer's `notesInPageOrder`, so the wait and the page agree.

Adversarial themes: notes listed in file order (the order they were written),
a reply moving its note, two cards side by side ordered by card instead of by
the mark's place on the slide, a note on no slide taking first place, or a
spot that is not two numbers breaking the sort.
"""

import contextlib
import copy
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
from commands import review  # noqa: E402

CASES = json.loads((Path(__file__).resolve().parent / "fixtures" / "notes_order" / "cases.json").read_text(encoding="utf-8"))
PAGE = CASES["page"]


def note(note_id, card_id, slide_id, y, x, messages=None):
    return {"id": note_id, "kind": "comment",
            "anchor": {"slide_id": slide_id, "card_id": card_id, "card": card_id, "quote": "", "spot": {"y": y, "x": x}},
            "resolved": False, "deleted": False,
            "messages": messages or [{"author": "human", "at": "2026-01-01T10:00:00+00:00", "text": f"words of {note_id}"}]}


class PageOrder(unittest.TestCase):
    def test_the_page_reads_into_the_slides_the_note_layer_measures(self):
        """Adversarial where: a card id in single quotes is missed, a card is
        put on the wrong slide, or a card on two slides is kept once."""
        self.assertEqual(reviewlib.page_slides(PAGE), CASES["slides"])

    def test_every_shared_case_gives_its_order(self):
        """Adversarial where: the wait orders notes by another rule than the
        page (card order before the mark's top, no spot first, the file's order
        before the slide)."""
        for case in CASES["cases"]:
            with self.subTest(case["name"]):
                got = reviewlib.notes_in_page_order(copy.deepcopy(case["notes"]), PAGE)
                self.assertEqual([n["id"] for n in got], case["order"])

    def test_a_document_with_no_page_and_odd_notes_keep_the_files_order(self):
        """Adversarial where: a Markdown document's notes are reordered by
        their spot, or a note that is not a dict breaks the sort."""
        notes = [note("n1", "left", "s1", 0.9, 0.0), note("n2", "left", "s1", 0.1, 0.0)]
        self.assertEqual([n["id"] for n in reviewlib.notes_in_page_order(notes, "")], ["n1", "n2"])
        odd = [{"id": "a", "anchor": "not a dict"}, "not a note", note("b", "left", "s1", 0.5, 0.5)]
        self.assertEqual([n["id"] if isinstance(n, dict) else n for n in reviewlib.notes_in_page_order(odd, PAGE)],
                         ["b", "a", "not a note"])


class SendLines(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.page = self.tmp / "page.html"
        self.page.write_text(PAGE, encoding="utf-8")
        directory = self.tmp / "review"
        directory.mkdir()
        self.request_path = directory / "r1.request.json"
        self.request = {"id": "r1", "file": "page.html"}

    def hand_on(self, notes, n):
        reviewlib.notes_path(self.request_path, 0).write_text(json.dumps(
            {"id": "r1", "index": 0, "file": "page.html", "notes": notes, "draft": "", "status": None, "tour": []}),
            encoding="utf-8")
        self.request_path.with_name(f"r1.send.{n}.json").write_text(json.dumps(
            {"id": "r1", "n": n, "index": 0, "file": "page.html", "at": "2026-01-09T10:00:00+00:00"}), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertTrue(review._hand_send(self.request, self.request_path, [("page.html", self.page)]))
        return [line.split()[1] for line in out.getvalue().splitlines() if line.startswith("note ")]

    def test_the_send_lists_open_notes_in_page_order_before_and_after_replies(self):
        """Adversarial where: the send lists notes as the file holds them
        (written order), or a reply to one note, written later than the
        others, moves it."""
        human = lambda text, day: {"author": "human", "at": f"2026-01-0{day}T10:00:00+00:00", "text": text}  # noqa: E731
        compass = lambda text, day: {"author": "compass", "at": f"2026-01-0{day}T10:00:00+00:00", "text": text}  # noqa: E731
        notes = [note("n1", "lower", "s2", 0.0, 0.0, messages=[human("a", 1)]),
                 note("n2", "left", "s1", 0.6, 0.1, messages=[human("b", 2)]),
                 note("n3", "right", "s1", 0.2, 0.7, messages=[human("c", 3)])]
        self.assertEqual(self.hand_on(notes, 1), ["n3", "n2", "n1"])
        notes[1]["messages"] += [compass("answer", 5), human("more", 6)]
        notes[0]["messages"] += [compass("answer", 4), human("more", 7)]
        self.assertEqual(self.hand_on(notes, 2), ["n3", "n2", "n1"])
