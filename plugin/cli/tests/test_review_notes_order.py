"""Tests for the order in which the wait lists a review's notes: the order of
the page, by card (the page's `data-card-id` values in document order), then the
top and then the left of the mark's share of its card. Notes whose card the page
does not hold follow in the file's order, and notes at one spot keep the file's
order, so the order never depends on when a note was written or answered.

Adversarial themes: notes listed in file order (the order they were written),
a reply moving its note, a note on a card the page lacks taking first place, or
share values that are not numbers breaking the sort.
"""

import contextlib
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

PAGE = """<!DOCTYPE html><html><body>
<section data-slide-id="s1"><article data-card-id="c-top"></article><article data-card-id='c-next'></article></section>
<section data-slide-id="s2"><article data-card-id="c-last"></article><article data-card-id="c-top"></article></section>
</body></html>"""


def note(note_id, card_id, y=0.0, x=0.0, messages=None):
    return {"id": note_id, "kind": "comment",
            "anchor": {"card_id": card_id, "card": card_id, "quote": "", "share": {"x": x, "y": y, "w": 0.1, "h": 0.1}},
            "resolved": False, "deleted": False,
            "messages": messages or [{"author": "human", "at": "2026-01-01T10:00:00+00:00", "text": f"words of {note_id}"}]}


class PageOrder(unittest.TestCase):
    def test_notes_follow_the_page_whatever_order_the_file_holds(self):
        """Adversarial where: the file's order wins, the second mention of a
        card counts, the left decides before the top, or a note on a card the
        page lacks comes first."""
        notes = [note("n1", "c-last"), note("n2", "gone"), note("n3", "c-top", y=0.5),
                 note("n4", "c-top", y=0.1, x=0.6), note("n5", "c-next"), note("n6", "c-top", y=0.1, x=0.2),
                 note("n7", "also-gone")]
        ordered = [n["id"] for n in reviewlib.notes_in_page_order(notes, PAGE)]
        self.assertEqual(ordered, ["n6", "n4", "n3", "n5", "n1", "n2", "n7"])
        self.assertEqual(reviewlib.card_order(PAGE), ["c-top", "c-next", "c-last"])

    def test_a_document_with_no_page_and_odd_anchors_keep_the_files_order(self):
        """Adversarial where: a Markdown document's notes (no cards) are
        reordered by their share, or an anchor with no share, a share of text
        or a boolean breaks the sort."""
        notes = [note("n1", "c-top", y=0.9), note("n2", "c-top", y=0.1)]
        self.assertEqual([n["id"] for n in reviewlib.notes_in_page_order(notes, "")], ["n1", "n2"])
        odd = [{"id": "a", "anchor": {"card_id": "c-top", "share": {"y": "low", "x": True}}},
               {"id": "b", "anchor": "not a dict"}, {"id": "c", "anchor": {"card_id": "c-top"}}, "not a note"]
        self.assertEqual([n["id"] if isinstance(n, dict) else n for n in reviewlib.notes_in_page_order(odd, PAGE)],
                         ["a", "c", "b", "not a note"])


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
        notes = [note("n1", "c-last", messages=[human("a", 1)]), note("n2", "c-next", messages=[human("b", 2)]),
                 note("n3", "c-top", messages=[human("c", 3)])]
        self.assertEqual(self.hand_on(notes, 1), ["n3", "n2", "n1"])
        notes[1]["messages"] += [compass("answer", 5), human("more", 6)]
        notes[0]["messages"] += [compass("answer", 4), human("more", 7)]
        self.assertEqual(self.hand_on(notes, 2), ["n3", "n2", "n1"])
