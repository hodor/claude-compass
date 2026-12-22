"""Tests for what a review's page and bar learn about the human's answer.

The page's state block holds `answer` (a state of the answer part of the review
state list) and `answers` (how many answer files the review holds). The page's
event stream sends `{"type": "answer-state", "state", "answers"}` once on
opening and again each time either changes: when an answer file is written, when
a waiting command writes its `.taken` marker and when a done status that counts
the answers arrives. The review bar holds the words of the answer state in its
top line, so a review with an answer waiting never says "Ready for you".

Adversarial themes: an answer that reaches the files and not the stream, a
stream that repeats a state it already sent, a state read from the files after
the review ended, a bar that says Ready for you over a saved answer, Compass
working or a finished review hidden by the answer words.
"""

import json
import re
import time

import reviewlib
from tests.test_review_serve import PAGE_INDEX, EventStream, ServeProject, http_request
from tests.test_review_web import web_module

ARRIVE_SECONDS = 3.0
QUIET_SECONDS = 1.0


def words(state):
    table = reviewlib.load_machine()
    return next(s["message"] for s in table["states"] if s["part"] == "answer" and s["id"] == state)


def answer_the_question(project):
    """Answer the page's one question card, so an approval is not held back by it."""
    reviewlib.save_answer(project.request_path(project.rid), PAGE_INDEX, "c-question", "yes", "", "about")


class AnswerStream(ServeProject):
    def setUp(self):
        super().setUp()
        answer_the_question(self)
        self.service = self.serve()

    def open_stream(self):
        status, _, text = self.get_page(self.service)
        self.assertEqual(status, 200)
        stream = EventStream(self.service.port, self.path(tail="/events?page=" + self.page_state(text)["page"]))
        self.addCleanup(stream.close)
        return stream

    def answer(self, word="approved", document=0):
        body = {"document": document, "verdict": word}
        if word == "changes":
            body["note"] = "rework it"
        path = f"/r/{self.rid}/{self.token()}/verdict"
        status, _, _ = http_request(self.service.port, "POST", path, body=body)
        self.assertEqual(status, 200)

    def next_answer_state(self, stream, seconds=ARRIVE_SECONDS):
        found = stream.wait_for(lambda m: m.get("type") == "answer-state", seconds)
        return None if found is None else found[1]

    def take_everything(self):
        request_path = self.request_path(self.rid)
        request = reviewlib.read_json(request_path)
        for path in reviewlib._answer_files(request_path, request):
            reviewlib.marker_of(path).write_bytes(b"")

    def test_the_state_block_of_a_page_names_the_answer_state_and_count(self):
        """Adversarial where: a page loaded after an answer boots as if no
        answer was given."""
        _, _, text = self.get_page(self.service)
        self.assertEqual((self.page_state(text)["answer"], self.page_state(text)["answers"]), ("idle", 0))
        self.answer()
        _, _, text = self.get_page(self.service)
        self.assertEqual((self.page_state(text)["answer"], self.page_state(text)["answers"]), ("saved_waiting", 1))

    def test_a_stream_opens_with_the_state_and_follows_the_answer_through_each_step(self):
        """Adversarial where: the answer writes verdict files the stream does not
        watch, so the character only changes when the page reloads."""
        stream = self.open_stream()
        self.assertEqual(self.next_answer_state(stream), {"type": "answer-state", "state": "idle", "answers": 0})
        self.answer()
        self.assertEqual(self.next_answer_state(stream), {"type": "answer-state", "state": "saved_waiting", "answers": 1})
        self.take_everything()
        self.assertEqual(self.next_answer_state(stream), {"type": "answer-state", "state": "taken", "answers": 1})
        done = self.run_compass("--progress", self.rid, "done", "Ready")
        done.communicate(timeout=60)
        self.assertEqual(self.next_answer_state(stream), {"type": "answer-state", "state": "idle", "answers": 1})

    def test_a_second_answer_is_a_new_state_of_its_own_count(self):
        """Adversarial where: a revision leaves the state at taken, so the page
        does not learn Compass has a new answer to take."""
        self.answer("approved")
        self.take_everything()
        stream = self.open_stream()
        self.assertEqual(self.next_answer_state(stream)["state"], "taken")
        self.answer("changes")
        self.assertEqual(self.next_answer_state(stream), {"type": "answer-state", "state": "saved_waiting", "answers": 3})

    def test_an_unchanged_state_is_not_sent_again(self):
        """Adversarial where: the stream repeats the state on every poll."""
        self.answer()
        stream = self.open_stream()
        self.assertIsNotNone(self.next_answer_state(stream))
        self.assertIsNone(self.next_answer_state(stream, QUIET_SECONDS))


class AnswerOnTheBar(ServeProject):
    def line(self, **options):
        page = web_module().bar_html("Ship it?", [{"title": "Plan", "page": None, "verdict": "approved"}], **options)
        found = re.search(r'<p class="review-state"[^>]*data-state="([^"]*)"[^>]*>([^<]*)</p>', page)
        return found.group(1), found.group(2)

    def test_an_answer_waiting_says_its_own_words_and_not_ready_for_you(self):
        """Adversarial where: the line stays on Ready for you after the answer."""
        state, text = self.line(answer="saved_waiting")
        self.assertEqual((state, text), ("saved", words("saved_waiting")))
        state, text = self.line(answer="taken")
        self.assertEqual((state, text), ("acting", words("taken")))

    def test_the_words_are_the_ones_of_the_review_state_list(self):
        """Adversarial where: the bar and the character say different words for
        one state."""
        self.assertEqual(web_module().STATE_WORDS["saved"], words("saved_waiting"))
        self.assertEqual(web_module().STATE_WORDS["acting"], words("taken"))
        self.assertIn(words("saved_waiting"), web_module().BAR_SCRIPT)

    def test_working_and_finished_win_over_an_answer(self):
        """Adversarial where: the answer words hide that Compass works on a send
        or that the review ended."""
        self.assertEqual(self.line(answer="taken", working=True)[0], "working")
        self.assertEqual(self.line(answer="taken", finished=True)[0], "closed")
        self.assertEqual(self.line(answer="idle")[1], "Ready for you")

    def test_the_served_bar_reads_the_answer_from_the_files(self):
        answer_the_question(self)
        service = self.serve()
        path = f"/r/{self.rid}/{self.token()}"
        _, _, raw = http_request(service.port, "GET", path)
        self.assertIn(b"Ready for you", raw)
        status, _, _ = http_request(service.port, "POST", path + "/verdict", body={"document": 0, "verdict": "approved"})
        self.assertEqual(status, 200)
        _, _, raw = http_request(service.port, "GET", path)
        self.assertIn(words("saved_waiting").encode(), raw)
        self.assertNotIn(b">Ready for you<", raw)
