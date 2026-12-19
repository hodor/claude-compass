"""Tests for the widget records the note service stores and returns.

A widget message `{"type": "widget", "record": {...}, "rev"}` carries the whole
record a widget's `save()` gave, a `type` and an `id` with the widget's fields.
The service stores it in the notes file under `widgets`, keyed `<type>:<id>`,
answers `saved` with the rev, and returns every stored record as
`saved.widgets` in the page's state block. A record whose id names an answer of
the page and that holds a `choice` and a `text` is also written as that answer,
so the sends keep reading `answers`.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_review_answers import AnswerProject  # noqa: E402


def widget_message(record, **extra):
    return {"type": "widget", "record": record, **extra}


class WidgetStore(AnswerProject):
    def test_a_record_is_stored_by_type_and_id_replaced_by_the_next_and_returned_after_a_reload(self):
        """Adversarial where: two widgets of one id and different types share a
        slot, a second save of one widget adds a second entry, the record is
        stored trimmed to the fields a type declares, the save is acknowledged
        with another rev, or a reload shows nothing."""
        service = self.serve()
        self.get_page(service)
        choice = {"type": "choice", "id": "ch-3", "options": [{"id": "a", "kind": "text", "text": "A"}], "picked": "a", "text": "why"}
        status, _, saved = self.post(service, widget_message(choice, rev=7))
        self.assertEqual((status, saved["type"], saved["rev"]), (200, "saved", 7))
        self.post(service, widget_message({"type": "mark", "id": "ch-3", "kind": "good"}))
        self.post(service, widget_message({**choice, "picked": None, "text": "changed"}))
        held = self.notes_body()["widgets"]
        self.assertEqual(sorted(held), ['["choice","ch-3"]', '["mark","ch-3"]'])
        self.assertEqual(held['["choice","ch-3"]']["record"], {**choice, "picked": None, "text": "changed"})
        state = self.page_state(self.get_page(service)[2])
        records = state["saved"]["widgets"]
        self.assertEqual(sorted(r["type"] for r in records), ["choice", "mark"])
        self.assertIn({**choice, "picked": None, "text": "changed"}, records)

    def test_an_answer_shaped_record_of_a_page_answer_is_also_written_as_that_answer(self):
        """Adversarial where: the widget path stores a widget record but the
        send never sees the answer, the choice `-` is stored as a word, or a
        record that is not an answer of the page lands in `answers`."""
        service = self.serve()
        self.get_page(service)
        for record in ({"type": "answer", "id": "q3", "choice": "no", "text": "kept"},
                       {"type": "answer", "id": "q4", "choice": "-", "text": "no word"},
                       {"type": "verdict", "id": "not-on-the-page", "choice": "approve", "text": "x"}):
            self.assertEqual(self.post(service, widget_message(record))[0], 200, record)
        body = self.notes_body()
        self.assertEqual((body["answers"]["q3"]["choice"], body["answers"]["q3"]["text"]), ("no", "kept"))
        self.assertEqual((body["answers"]["q4"]["choice"], body["answers"]["q4"]["text"]), (None, "no word"))
        self.assertNotIn("not-on-the-page", body["answers"])
        self.assertIn('["verdict","not-on-the-page"]', body["widgets"])

    def test_a_record_with_a_pick_is_written_as_the_answer_with_the_picked_id(self):
        """Adversarial where: a choice widget's pick is kept only in `widgets`,
        so the send reports no answer for a card the human answered."""
        service = self.serve()
        self.get_page(service)
        record = {"type": "choice", "id": "q5", "options": [], "picked": "yes", "text": "because"}
        self.assertEqual(self.post(service, widget_message(record))[0], 200)
        answer = self.notes_body()["answers"]["q5"]
        self.assertEqual((answer["choice"], answer["text"]), ("yes", "because"))
        self.assertEqual(self.post(service, widget_message({**record, "picked": None}))[0], 200)
        self.assertIsNone(self.notes_body()["answers"]["q5"]["choice"])

    def test_a_widget_message_without_a_type_or_an_id_is_refused_and_writes_nothing(self):
        """Adversarial where: a record with a blank type, a missing id, a number
        for a record or a list of records is stored under a key that collides
        with a real widget."""
        service = self.serve()
        self.get_page(service)
        for label, record in (("no type", {"id": "x"}), ("blank type", {"type": " ", "id": "x"}),
                              ("no id", {"type": "note"}), ("id a number", {"type": "note", "id": 4}),
                              ("a list", [{"type": "note", "id": "x"}]), ("a string", "note"), ("null", None)):
            with self.subTest(label):
                status, _, _ = self.post(service, widget_message(record))
                self.assertEqual(status, 400)
        self.assertNotIn("widgets", self.notes_body() if self.notes_path(self.rid, 1).exists() else {})

    def test_a_notes_file_with_no_widgets_gives_an_empty_list(self):
        """Adversarial where: a file written before widgets existed breaks the
        page's state block or yields a null where a list is promised."""
        service = self.serve()
        self.post(service, {"type": "draft", "note": "n1", "text": "t"})
        state = self.page_state(self.get_page(service)[2])
        self.assertEqual(state["saved"]["widgets"], [])
