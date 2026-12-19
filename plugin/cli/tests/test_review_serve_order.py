"""Tests for the order of the host messages the note service sends: a page that
hears a done status already holds the tour of that round (`Stream.next_messages`
in `plugin/cli/reviewserve.py`)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewserve  # noqa: E402


def note(note_id, text="words"):
    return {"id": note_id, "kind": "note", "anchor": {}, "resolved": False, "deleted": False,
            "messages": [{"author": "human", "at": "2026-12-19T10:00:00.000000+00:00", "text": text}]}


class MessageOrder(unittest.TestCase):
    def messages(self, body):
        page = reviewserve.Page({"notes": [note("n1")], "status": None, "tour": []}, "{}")
        stream = reviewserve.Stream(page)
        return [m["type"] for m in stream.next_messages(page, body)]

    def test_the_tour_comes_before_the_status_and_after_the_replies(self):
        """Adversarial where: a done status is sent before its tour, so the page
        announces that nothing changed and then a count; or the tour moves ahead
        of the replies it points at."""
        body = {
            "notes": [note("n1"), note("n2", "a reply")],
            "status": {"state": "done", "text": "Plan revised"},
            "tour": [{"note": "n1", "text": "Changed."}],
        }
        got = self.messages(body)
        self.assertEqual(got, ["replies", "tour", "status"])

    def test_a_status_with_no_tour_is_still_sent(self):
        """Adversarial where: the reorder drops the status when the body holds no tour."""
        body = {"notes": [note("n1")], "status": {"state": "working", "text": "Reading"}, "tour": []}
        self.assertEqual(self.messages(body), ["status"])


if __name__ == "__main__":
    unittest.main()
