"""Tests for the rule that a document with an unanswered question card cannot be
approved and that Finish review waits for every question.

    reviewlib.open_questions(vault, request_path, request, positions)
        `{position: [answer id]}` for the listed `.html` documents among `positions`
        whose page holds a `data-answer-id` fieldset with no answer in the document's
        notes file. An answer counts once it holds a choice or a text.

    reviewlib.open_questions_words(count)
        "Answer the N open questions first." (the words of the state list), with
        "question" for one.

    POST /r/<id>/<token>/verdict  `approved` answers 409 with those words and writes
        nothing while the document, or the record or page paired with it, holds an
        open question. `changes` is taken as before.

    POST /r/<id>/<token>/done  answers 409 with those words and writes nothing while
        a document Finish review would approve holds an open question.

    Both wait for a notes file that another writer replaces or holds; one that stays
    unreadable is a 409 that says so and names the file.

Adversarial themes: an approval sent by a stale page; the record half of a record and
page pair approved while the page half holds the question; a question answered with a
text only, or with a choice and no text; an empty answer saved by clearing the field;
Needs changes refused with the approval; a document already approved holding Finish
review shut; one question left among several; a page with no question at all.
"""

import hashlib
import json
import os
import sys
import threading
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
from tests import test_review_web as web_tests  # noqa: E402
from tests.test_review_notes import each_read_refused, make_note, refuse_read  # noqa: E402

QUESTION_ID = "c-question"


class OpenQuestions(web_tests.WebProject):
    def request_file(self):
        return reviewlib.review_dir(self.vault) / f"{self.rid}.request.json"

    def answer(self, index, choice, text="", answer_id=QUESTION_ID):
        reviewlib.save_answer(self.request_file(), index, answer_id, choice, text, "about")

    def verdict_answer(self, document, word, note=None):
        body = {"document": document, "verdict": word}
        if note is not None:
            body["note"] = note
        return self.route("verdict", body)

    def written(self):
        return sorted(p.name for p in reviewlib.review_dir(self.vault).iterdir() if ".verdict" in p.name or ".revision" in p.name)

    def test_the_words_name_the_count_and_say_question_for_one(self):
        self.assertEqual(reviewlib.open_questions_words(3), "Answer the 3 open questions first.")
        self.assertEqual(reviewlib.open_questions_words(1), "Answer the 1 open question first.")

    def test_a_page_question_with_no_answer_is_open_and_an_answer_with_a_choice_or_text_closes_it(self):
        """Adversarial where: a text-only answer or a choice-only answer still counts as open, or an
        answer saved empty counts as given."""
        request = self.start(self.page)
        path = self.request_file()
        self.assertEqual(reviewlib.open_questions(self.vault, path, request, [0]), {0: [QUESTION_ID]})
        self.answer(0, None, "")
        self.assertEqual(reviewlib.open_questions(self.vault, path, request, [0]), {0: [QUESTION_ID]})
        self.answer(0, None, "   ")
        self.assertEqual(reviewlib.open_questions(self.vault, path, request, [0]), {0: [QUESTION_ID]})
        self.answer(0, "yes", "")
        self.assertEqual(reviewlib.open_questions(self.vault, path, request, [0]), {})
        self.answer(0, None, "my reasons")
        self.assertEqual(reviewlib.open_questions(self.vault, path, request, [0]), {})

    def test_a_record_with_no_page_holds_no_question(self):
        request = self.start(self.plan)
        self.assertEqual(reviewlib.open_questions(self.vault, self.request_file(), request, [0]), {})

    def test_approving_is_refused_with_the_count_and_writes_nothing_until_the_question_is_answered(self):
        """Adversarial where: a stale page approves anyway, or the refusal still writes a verdict."""
        self.start(self.page)
        status, answer = self.verdict_answer(0, "approved")
        self.assertEqual(status, 409, answer)
        self.assertEqual(answer["error"], "Answer the 1 open question first.")
        self.assertEqual(self.written(), [])
        self.answer(0, "yes")
        status, answer = self.verdict_answer(0, "approved")
        self.assertEqual(status, 200, answer)

    def notes_file(self, index=0):
        return reviewlib.notes_path(self.request_file(), index)

    def assert_refused_as_unreadable(self, status, answer, name):
        self.assertEqual(status, 409, answer)
        self.assertIn("cannot be read", answer["error"])
        self.assertIn(name, answer["error"])
        self.assertNotIn("question", answer["error"])

    def test_an_approval_and_a_finish_wait_for_a_notes_file_that_is_not_whole_for_a_moment(self):
        """Adversarial where: the file that another writer replaces reads as one
        with no answers, and a review with every question answered is refused."""
        for tail, body in (("done", {}), ("verdict", {"document": 0, "verdict": "approved"})):
            with self.subTest(tail):
                self.start(self.page)
                self.answer(0, "yes")
                whole = self.notes_file().read_bytes()
                self.notes_file().write_bytes(whole[:-20])
                timer = threading.Timer(0.3, self.notes_file().write_bytes, [whole])
                timer.start()
                status, answer = self.route(tail, body)
                timer.join()
                self.assertEqual(status, 200, answer)

    def test_a_finish_and_a_save_wait_for_a_held_notes_file_at_each_of_their_reads(self):
        """Adversarial where: the questions are read with patience and the `done`
        of Compass is not, so a finished review is refused as one Compass still
        works on."""
        for tail in ("done", "record"):
            def run():
                self.start(self.doc, self.page)
                self.answer(1, "yes")
                self.write_send(self.rid, 1, index=1, file="specs/SPEC-001-x.html")
                self.send_taken_path(self.rid).write_bytes(b"")
                reviewlib.set_progress(self.request_file(), "done", "Done")
                names.append(self.notes_file(1).name)
                text = self.doc.read_bytes()
                body = {} if tail == "done" else {"document": 0, "text": text.decode("utf-8") + "more\n",
                                                  "base": hashlib.sha256(text).hexdigest()}
                with refuse_read(names[-1], at, self.service.thread) as reads:
                    status, answer = self.route(tail, body)
                reviewlib.closed_path(self.request_file()).write_bytes(b"")
                self.assertEqual(status, 200, answer)
                if tail == "record":
                    self.git("commit", "-q", "-am", "the saved record")
                return len(reads)

            names = []
            for at in range(1, 50):
                with self.subTest(f"{tail}, read {at} refused"):
                    if run() < at:
                        break
            self.assertGreater(at, 1, tail)

    def test_a_notes_file_that_stays_unreadable_is_named_and_no_question_is_called_open(self):
        """Adversarial where: the refusal sends the human to questions that are
        answered, or the review is approved with its answers unread."""
        self.start(self.plan, self.page)
        self.answer(1, "yes")
        self.notes_file(1).write_text('{"notes": [', encoding="utf-8")
        name = self.notes_file(1).name
        self.assert_refused_as_unreadable(*self.route("done", {}), name)
        self.assert_refused_as_unreadable(*self.verdict_answer(1, "approved"), name)
        self.assertEqual(self.written(), [])
        self.assertFalse(reviewlib.closed_path(self.request_file()).exists())

    def test_the_question_of_a_page_that_is_held_is_not_passed_over(self):
        """Adversarial where: a held page reads as one with no question, so the
        review is approved or finished over a question nobody answered."""
        self.start(self.plan, self.page)
        routes = (("done", {}), ("verdict", {"document": 1, "verdict": "approved"}))
        for tail, body in routes:
            def refuse_open():
                status, answer = self.route(tail, body)
                self.assertEqual((status, answer.get("error")), (409, "Answer the 1 open question first."))

            with self.subTest(tail, held="a moment"):
                each_read_refused(self, self.page.name, refuse_open, self.service.thread)
        real = Path.read_text

        def read_text(path, *args, **kwargs):
            if path.name == self.page.name and threading.current_thread() is not self.service.thread:
                raise PermissionError(13, "Permission denied", str(path))
            return real(path, *args, **kwargs)

        with mock.patch.object(Path, "read_text", read_text):
            for tail, body in routes:
                with self.subTest(tail, held="always"):
                    self.assert_refused_as_unreadable(*self.route(tail, body), self.page.name)
        self.assertEqual(self.written(), [])
        self.assertFalse(reviewlib.closed_path(self.request_file()).exists())

    def test_an_answer_file_that_is_held_for_a_moment_counts_as_an_answer(self):
        """Adversarial where: the held file reads as no answer, so a verdict
        changed back is refused as one the document already holds."""
        self.start(self.page)
        self.answer(0, "yes")
        self.assertEqual(self.verdict_answer(0, "changes", "rework")[0], 200)
        self.assertEqual(self.verdict_answer(0, "approved")[0], 200)
        name = f"{self.rid}.revision.0.1.json"
        change = {"document": 0, "verdict": "changes", "note": "again"}

        def change_back():
            status, answer = self.route("verdict", change)
            self.assertEqual(status, 200, answer)
            newest = reviewlib.revision_path(self.request_file(), 0, 2)
            os.replace(newest, newest.with_suffix(".aside"))

        each_read_refused(self, name, change_back, self.service.thread)

    def test_a_finish_asks_nothing_of_an_approved_document_whose_answer_file_is_held_for_a_moment(self):
        for at in range(1, 50):
            with self.subTest(f"read {at} refused"):
                request = self.start(self.page)
                reviewlib.answer_document(self.request_file(), request, 0, "approved")
                with refuse_read(f"{self.rid}.verdict.json", at, self.service.thread) as reads:
                    status, answer = self.route("done", {})
                reviewlib.closed_path(self.request_file()).write_bytes(b"")
                self.assertEqual(status, 200, answer)
                self.assertEqual([name for name in self.written() if ".revision" in name and self.rid in name], [])
            if len(reads) < at:
                break
        self.assertGreater(at, 1)

    def test_a_review_whose_notes_file_is_held_or_torn_keeps_its_open_note(self):
        """Adversarial where: the next review of one document closes the older
        one, whose other document holds a note that nobody read."""
        request = self.start(self.plan, self.doc)
        path = self.request_file()
        for index in (0, 1):
            self.assertEqual(self.verdict_answer(index, "approved")[0], 200)
        for answer in reviewlib._answer_files(path, request):
            reviewlib.marker_of(answer).write_bytes(b"")
        holds = lambda: reviewlib.holds_work_beside(path, request, [self.plan])
        self.assertFalse(holds())
        self.write_notes(self.rid, [make_note("n1", resolved=True)], index=1)
        each_read_refused(self, self.notes_file(1).name, lambda: self.assertFalse(holds()), self.service.thread)
        self.write_notes(self.rid, [make_note("n1")], index=1)
        each_read_refused(self, self.notes_file(1).name, lambda: self.assertTrue(holds()), self.service.thread)
        self.notes_file(1).write_text("{", encoding="utf-8")
        self.assertTrue(holds())

    def test_needs_changes_is_taken_while_a_question_is_open(self):
        """Adversarial where: the guard also blocks the way to say the page itself is wrong."""
        self.start(self.page)
        status, answer = self.verdict_answer(0, "changes", "the question is wrong")
        self.assertEqual(status, 200, answer)

    def test_approving_the_record_half_of_a_pair_is_refused_when_the_page_half_holds_the_question(self):
        """Adversarial where: approving the record answers the page too and skips its questions."""
        self.start(self.plan, self.doc, self.page)
        status, answer = self.verdict_answer(1, "approved")
        self.assertEqual(status, 409, answer)
        self.assertEqual(self.written(), [])

    def test_a_document_that_asked_for_changes_is_refused_an_approval_while_a_question_is_open(self):
        self.start(self.page)
        self.assertEqual(self.verdict_answer(0, "changes", "rework")[0], 200)
        status, answer = self.verdict_answer(0, "approved")
        self.assertEqual(status, 409, answer)

    def test_finish_is_refused_with_the_count_until_every_question_is_answered(self):
        """Adversarial where: Finish approves the page with its question open, or counts only the
        document the person was on."""
        self.start(self.plan, self.page)
        status, answer = self.route("done", {})
        self.assertEqual(status, 409, answer)
        self.assertEqual(answer["error"], "Answer the 1 open question first.")
        self.assertEqual(self.written(), [])
        self.assertFalse(reviewlib.closed_path(self.request_file()).exists())
        self.answer(1, "no")
        status, answer = self.route("done", {})
        self.assertEqual(status, 200, answer)

    def test_finish_asks_nothing_of_a_question_on_a_document_a_newer_review_holds(self):
        """Adversarial where: the question of the page sent again refuses
        Finish on the review that keeps the other document."""
        request = self.start(self.plan, self.page)
        path = self.request_file()
        later = path.with_name("29991231T235959-ffffff.request.json")
        later.write_text(json.dumps({**request, "id": "29991231T235959-ffffff",
                                     "file": request["files"][1]["file"], "files": [request["files"][1]]}),
                         encoding="utf-8")
        status, answer = self.route("done", {})
        self.assertEqual(status, 200, answer)

    def test_the_bar_keeps_finish_off_and_names_the_open_questions_with_a_link_to_the_first(self):
        self.start(self.plan, self.page)
        _, _, text = self.bar()
        done = [t for t in __import__("re").findall(r'<button[^>]*data-action="done"[^>]*>', text)]
        self.assertTrue(done and all("disabled" in t for t in done), done)
        self.assertIn("Answer the 1 open question first.", text)
        self.assertIn('data-go="first-question"', text)
        approve = __import__("re").findall(r'<button[^>]*data-action="approve"[^>]*>', text)
        self.assertEqual(sum("disabled" in t for t in approve), 1, approve)
        self.answer(1, "yes")
        _, _, text = self.bar()
        done = __import__("re").findall(r'<button[^>]*data-action="done"[^>]*>', text)
        self.assertFalse(any("disabled" in t for t in done), done)
        counts = __import__("re").findall(r'<p class="open-questions[^"]*" role="status" data-count="(\d+)"', text)
        self.assertEqual(set(counts), {"0"})


def test_the_page_host_relays_the_open_questions_to_the_bar_and_the_bars_ask_to_the_page():
    """Adversarial where: the count is posted to the service as a message it does not know, or the bar's
    link never reaches the page."""
    import reviewserve
    script = reviewserve.HOST_SCRIPT
    assert 'message.type === "questions"' in script and '"compass-questions"' in script
    assert '"compass-question-go"' in script and 'type: "question-go"' in script
    relay = script.index('message.type === "questions"')
    assert relay < script.index('"compass-post"'), "the count goes to the bar before any message goes to the service"


def test_the_bar_script_keeps_approve_off_by_the_count_the_page_reports():
    from review_surfaces import web
    script = web.BAR_SCRIPT
    assert '"compass-questions"' in script and "syncQuestions" in script
    assert "data-held-by" in script and 'type: "compass-question-go"' in script
