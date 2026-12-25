"""Two tabs of one document, and what one of them does to a note of the other after the
service forgot what it knew of an open page: it was started again, or served more pages
than it remembers. What a review answers while one of its files is held. And the words
half typed in one note while the page writes in another.
"""
import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import reviewserve  # noqa: E402
from tests import test_review_page_ids as page_ids  # noqa: E402
from tests import test_review_save_again as save_again  # noqa: E402
from tests.test_review_notes import make_message, make_note  # noqa: E402
from tests.test_review_serve import PAGE_INDEX, ServeProject, http_request  # noqa: E402
from tests.test_review_web_edit_links import held_by_another  # noqa: E402


def draw_mark(x, *messages, card="c-a", **fields):
    """The note `n1` over a picture of a card: a mark with no quote."""
    return {**make_note("n1", quote="", messages=list(messages), **fields),
            "anchor": {"card_id": card, "quote": "", "share": {"x": x, "y": 0.1, "w": 0.2, "h": 0.2}}}


class TwoTabs(ServeProject):
    def setUp(self):
        super().setUp()
        self.service = self.serve(own=True)

    def restart(self):
        self.service.stop()
        self.service = self.serve(own=True)

    def open_page(self, older=False):
        return page_ids.OpenPage(self, older)

    def clear(self):
        reviewlib.notes_path(self.request_path(self.rid), PAGE_INDEX).write_text('{"notes": []}', encoding="utf-8")

    def load_many(self):
        for _ in range(reviewserve.VIEWS_HELD + 1):
            self.open_page()

    def test_a_tab_that_adds_a_message_leaves_the_place_and_the_state_another_tab_gave_the_note(self):
        """Adversarial where: the service no longer knows which copy of the note the
        tab was loaded with, and takes every field the tab did not change for a
        change, so the note goes back to its old card and is open again."""
        for name, forget in (("restarted", self.restart), ("many pages loaded", self.load_many)):
            with self.subTest(name):
                self.clear()
                first = self.open_page()
                said = make_message("human", "first words", 1)
                first.save(draw_mark(0.1, said))
                second = self.open_page()
                first.save(draw_mark(0.1, said, card="c-moved", resolved=True))
                forget()
                second.save(draw_mark(0.1, said, make_message("human", "second words", 2)))
                (note,) = self.notes_body()["notes"]
                self.assertEqual([m["text"] for m in note["messages"]], ["first words", "second words"])
                self.assertEqual((note["anchor"]["card_id"], note["resolved"]), ("c-moved", True))

    def test_the_words_of_an_older_tab_do_not_go_into_a_mark_of_a_new_one_on_the_same_card(self):
        """Adversarial where: two marks over pictures of one card have the same card
        and no quote, so the older tab's note is stored as the new tab's mark, which
        is gone with the words half typed in it."""
        older = self.open_page(older=True)
        new = self.open_page()
        new.save(draw_mark(0.1))
        self.assertEqual(new.draft("n1", "half typed"), 200)
        older.save(draw_mark(0.6, make_message("human", "older tab", 1)))
        body = self.notes_body()
        held = {note["anchor"]["share"]["x"]: ([m["text"] for m in note["messages"]], body["drafts"].get(note["id"]))
                for note in body["notes"]}
        self.assertEqual(held, {0.1: ([], "half typed"), 0.6: (["older tab"], None)})

    def test_a_mark_with_no_words_is_not_stored_again_once_the_file_forgot_its_page(self):
        """Adversarial where: the pages loaded since pushed the page out of `page_ids`,
        and its mark, which has no words to be known by, is stored as a second note
        while the words half typed in it stay on the first."""
        self.clear()
        page = self.open_page()
        self.write_notes(self.rid, [page_ids.write_words("their words", 1)], index=PAGE_INDEX, file="specs/SPEC-001-x.html")
        page.save(draw_mark(0.1))
        self.assertEqual(page.draft("n1", "half typed"), 200)
        with mock.patch.object(reviewlib, "PAGES_KEPT", 2):
            for number in range(2):
                other = self.open_page()
                other.save({**page_ids.write_words(f"other {number}", 3 + number), "id": f"n{9 + number}"})
        page.save(draw_mark(0.1, make_message("human", "at last", 9)))
        body = self.notes_body()
        marks = [note for note in body["notes"] if note["anchor"]["card_id"] == "c-a"]
        self.assertEqual([[m["text"] for m in note["messages"]] for note in marks], [["at last"]], json.dumps(marks))

    @unittest.skipUnless(sys.platform == "win32", "a file another program holds open refuses a read on Windows only")
    def test_a_page_loaded_while_its_notes_file_is_held_is_not_shown_as_one_with_no_notes(self):
        """Adversarial where: the file that cannot be read stands for no notes, so the
        page shows none of them, nor their drafts, until it is loaded once more."""
        self.open_page().save(draw_mark(0.1, make_message("human", "first words", 1)))
        with held_by_another(reviewlib.notes_path(self.request_path(self.rid), PAGE_INDEX), 0, 3):
            status, _, text = self.get_page(self.service)
        if status == 200:
            self.assertEqual([note["id"] for note in self.page_state(text)["saved"]["notes"]], ["n1"])

    @unittest.skipUnless(sys.platform == "win32", "a file another program holds open refuses a read on Windows only")
    def test_a_decision_waits_for_a_request_file_that_is_held_for_a_moment(self):
        """Adversarial where: the request file that cannot be read stands for no
        review, and an answer is refused at once with `no such review`."""
        self.get_page(self.service)
        time.sleep(0.5)  # the list of reviews takes in what the page load wrote
        self.get_page(self.service)
        with held_by_another(self.request_path(self.rid), 0, 0.3):
            status, _, body = http_request(self.service.port, "POST", f"/r/{self.rid}/{self.token()}/verdict",
                                           body={"document": 0, "verdict": "changes", "note": "rework"})
        self.assertEqual(status, 200, body)


@unittest.skipUnless(save_again.NODE, "node is needed to run the bar's script")
class DraftsOfTwoNotes(unittest.TestCase):
    def test_a_draft_that_was_not_stored_is_kept_when_another_note_is_typed_in(self):
        """Adversarial where: a draft of any note stands for the one that failed, so the
        page loads again and the words half typed in the first note are nowhere."""
        def draft(note, text):
            return {"post": {"type": "draft", "note": note, "text": text}}

        steps = save_again.run_steps(save_again.refuse(draft("n1", "first"), draft=0), save_again.refuse(draft("n2", "second")),
                                     save_again.CHANGED, save_again.WAIT)
        stored = [(m["note"], m["text"]) for step in steps[1:] for m in step["posted"]]
        self.assertEqual(sorted(stored), [("n1", "first"), ("n2", "second")])


if __name__ == "__main__":
    unittest.main()
