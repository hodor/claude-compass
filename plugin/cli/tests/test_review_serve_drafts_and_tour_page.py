"""Tests for two things the note service keeps so a page that loads again
loses nothing: the words typed in every note (`drafts` in the notes file)
and the page a round's tour was shown on (`tour_seen_page`).

A page posts `{"type": "draft", "note", "text", "rev"}` as the human types;
the notes file keeps one entry per note in `drafts`, and the served state
block gives every entry back. A page posts `{"type": "tour", "seen": true,
"round", "page"}` once it shows a round's tour; when the page file served
next differs from `page`, the state block's `seen_round` is one lower, so
the revised page shows that round's tour again.

Adversarial themes: a second note's words replacing the first's, clearing
one note's draft clearing another's, a stale tour mark hiding the tour of a
page rebuilt after it was shown, and an unchanged page replaying a tour the
human already saw.
"""

import hashlib
import json

from tests.test_review_notes import make_message, make_note
from tests.test_review_serve import PAGE_INDEX, PAGE_REL, ServeProject


class DraftsAndTourPage(ServeProject):
    def open(self):
        service = self.serve()
        self.write_notes(self.rid, [make_note("n1", messages=[make_message("human", "asked", 1)]),
                                    make_note("n2", messages=[make_message("human", "asked too", 1)])],
                         index=PAGE_INDEX, file=PAGE_REL)
        status, _, _ = self.get_page(service)
        self.assertEqual(status, 200)
        return service

    def state(self, service):
        status, _, text = self.get_page(service)
        self.assertEqual(status, 200)
        return self.page_state(text)

    def test_every_note_keeps_its_own_unsent_words_across_a_reload(self):
        """Adversarial where: the file holds one draft, so typing in a second
        note drops the first note's words, or clearing one note's draft clears
        the other's."""
        service = self.open()
        self.assertEqual(self.post(service, {"type": "draft", "note": "n1", "text": "first words", "rev": 1})[0], 200)
        self.assertEqual(self.post(service, {"type": "draft", "note": "n2", "text": "second words", "rev": 2})[0], 200)
        saved = self.state(service)["saved"]
        self.assertEqual(saved["drafts"], {"n1": "first words", "n2": "second words"})
        self.assertEqual((saved["draft_note"], saved["draft"]), ("n2", "second words"))
        self.assertEqual(self.post(service, {"type": "draft", "note": "n1", "text": "", "rev": 1})[0], 200)
        saved = self.state(service)["saved"]
        self.assertEqual(saved["drafts"], {"n2": "second words"})
        self.assertEqual((saved["draft_note"], saved["draft"]), ("n2", "second words"))

    def test_a_tour_shown_on_an_older_page_plays_again_on_the_rebuilt_page_and_not_on_the_same_one(self):
        """Adversarial where: a round marked seen on the page Compass replaced
        keeps the revised page from showing that round's tour, or the same
        page replays a tour already shown on it."""
        service = self.open()
        served = self.state(service)
        self.assertEqual(served["page"], hashlib.sha256(self.page.read_bytes()).hexdigest())
        self.assertEqual(self.post(service, {"type": "tour", "seen": True, "round": 1, "page": served["page"]})[0], 200)
        self.assertEqual(self.notes_body()["tour_seen_page"], served["page"])
        self.assertEqual(self.state(service)["seen_round"], 1, "the same page replays a tour it showed")
        self.page.write_bytes(self.page.read_bytes() + b"\n<!-- rebuilt -->\n")
        self.assertEqual(self.state(service)["seen_round"], 0, "the rebuilt page hides the round's tour")

    def test_a_tour_mark_with_no_page_keeps_the_round_seen(self):
        """Adversarial where: a mark from a page that names no page hash (an
        editor surface) is read as shown on another page and replays."""
        service = self.open()
        self.assertEqual(self.post(service, {"type": "tour", "seen": True, "round": 1})[0], 200)
        self.page.write_bytes(self.page.read_bytes() + b"\n<!-- rebuilt -->\n")
        self.assertNotIn("tour_seen_page", self.notes_body())
        self.assertEqual(self.state(service)["seen_round"], 1)

    def test_a_file_holding_only_the_one_draft_keeps_it_when_another_note_is_typed_in(self):
        """Adversarial where: a notes file written before drafts were kept per
        note holds `draft` and `draft_note` only, and typing in another note
        replaces them, so the first note's words are gone after a reload."""
        service = self.serve()
        self.write_notes(self.rid, [make_note("n1", messages=[make_message("human", "asked", 1)]),
                                    make_note("n2", messages=[make_message("human", "asked too", 1)])],
                         index=PAGE_INDEX, file=PAGE_REL, draft="older words")
        body = self.notes_body()
        body["draft_note"] = "n1"
        self.notes_path(self.rid, PAGE_INDEX).write_text(json.dumps(body), encoding="utf-8")
        self.assertEqual(self.state(service)["saved"]["draft"], "older words")
        self.assertEqual(self.post(service, {"type": "draft", "note": "n2", "text": "newer words", "rev": 1})[0], 200)
        self.assertEqual(self.state(service)["saved"]["drafts"], {"n1": "older words", "n2": "newer words"})
