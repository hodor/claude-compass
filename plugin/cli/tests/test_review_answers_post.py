"""Post-build tests for the answers of a review page: the edges the written
service, the block printer and the page order exposed.

Adversarial themes: an answer for an id the page does not hold reaching the
block; an answer taken by a closed review; a choice the page never offered; text
that carries line separators of any kind, 10,000 characters, or non-ASCII
letters measured against the size bound; two tabs writing one field; an answer
arriving between a send and the print of its block; a revised page that dropped a
guess; one malformed entry among good ones in a notes file written by hand; a
verdict with no answers; the page built from the hand fixture cards.

Every send goes through the real service in this process and every wait through
the real `compass review --wait`, as in the pre-build tests.
"""

import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
from tests.test_review_answers import (  # noqa: E402
    EXPECTED_IDS,
    OVERHEAD,
    AnswerProject,
    answer_message,
    parse_line,
)
from tests.test_review_serve import PAGE_INDEX  # noqa: E402

LINE_BREAKERS = "\u2028\u2029\x85\x0b\x0c\x1c\x1d\x1e"


def answer_ids(out):
    return [line.split(" ", 1)[0] for line in out.splitlines() if not line.startswith(("sent ", "note ", "answers ", " "))]


class AnswerIds(AnswerProject):
    def test_an_answer_for_an_id_the_page_does_not_hold_never_reaches_the_block(self):
        """Adversarial where: a post naming an id no fieldset of the page carries
        (a stale tab, a typo, a hand-made request) is stored and printed after the
        real answers, so the agent reads an answer to a question nobody asked."""
        service = self.serve()
        self.post(service, answer_message("q2", "yes", "real"))
        status, _, _ = self.post(service, answer_message("q99", "yes", "nobody asked"))
        self.post(service, answer_message("q2.g1", "right", "q2 holds no guess"))
        self.post_send(service)
        out = self.wait_out()
        first, rest = self.block(out)
        shown = [parse_line(line)[0] for line in rest]
        self.assertEqual(shown, ["q2"], (status, out))
        self.assertEqual(first, f"answers {self.rid} send 1: 1 changed of 1")

    def test_a_choice_with_a_space_or_tab_in_it_is_refused_and_not_printed(self):
        """Adversarial where: a choice with an inner space (`not sure`) or a tab is
        stored and printed, so the line reads `q2 not sure ...` and a reader that
        splits on the first two spaces takes `sure` for the start of the text."""
        service = self.serve()
        self.post(service, answer_message("q1", "yes", "kept"))
        for name, choice in {"inner space": "not sure", "tab inside": "no\tyes"}.items():
            with self.subTest(name):
                status, _, _ = self.post(service, answer_message("q2", choice, "words"))
                self.assertGreaterEqual(status, 400, name)
                self.assertLess(status, 500, name)
        self.post_send(service)
        first, rest = self.block(self.wait_out())
        self.assertEqual([parse_line(line)[:2] for line in rest], [("q1", "yes")])

    def test_a_choice_the_question_never_offered_is_refused_or_kept_out_of_the_block(self):
        """Adversarial where: a choice outside the question's own choices (`maybe`
        on a Yes/No/Not sure card, a word of another card's `choices`) is stored
        and handed to the agent as the reader's pick."""
        service = self.serve()
        self.post(service, answer_message("q1", "yes", "kept"))
        status, _, _ = self.post(service, answer_message("q2", "maybe", "words"))
        self.post_send(service)
        out = self.wait_out()
        self.assertTrue(status >= 400 or "q2 maybe" not in out, (status, out))


class ClosedReview(AnswerProject):
    def test_an_answer_posted_to_a_closed_review_is_refused_and_writes_nothing(self):
        """Adversarial where: an answer message takes a different route than a
        notes message, so a review the human closed still stores answers into a
        notes file nobody reads."""
        service = self.serve()
        self.post(service, answer_message("q1", "yes", "kept"))
        reviewlib.closed_path(self.request_path(self.rid)).write_bytes(b"")
        before = self.review_snapshot()
        status, _, _ = self.post(service, answer_message("q1", "no", "after close"))
        self.assertIn(status, (404, 410))
        self.assertEqual(self.review_snapshot(), before)


class LineSafety(AnswerProject):
    def test_texts_with_every_kind_of_line_separator_ten_thousand_characters_or_wide_letters_stay_one_line_within_the_bound(self):
        """Adversarial where: a text holding U+2028, U+2029, NEL, VT, FF or a file
        separator is printed raw so a reader splitting lines breaks one answer in
        two; the six-character text `"\\u2028"` is decoded on the way and loses its
        backslash; a 10,000 character text is cut; a text of 500 wide letters and
        100 astral characters outgrows its own JSON text by more than 64 bytes."""
        rows = {
            "q1": ("yes", "a" * 10000),
            "q2": ("no", '"\\u2028"'),
            "q3": (None, "x" + LINE_BREAKERS + "y\r\nz\r"),
            "q4": ("yes", "\u65e5" * 500 + "\U0001f600" * 100),
            "q5": ("no", ""),
        }
        service = self.serve()
        for answer_id, (choice, text) in rows.items():
            self.post(service, answer_message(answer_id, choice, text))
        self.post_send(service)
        out = self.wait_out()
        for char in LINE_BREAKERS + "\r":
            self.assertNotIn(char, out, repr(char))
        first, rest = self.block(out)
        self.assertEqual(first, f"answers {self.rid} send 1: 5 changed of 5")
        self.assertEqual(len(rest), 5, out)
        for line, (answer_id, (choice, text)) in zip(rest, rows.items()):
            with self.subTest(answer_id):
                got_id, got_choice, got_text = parse_line(line)
                self.assertEqual((got_id, got_choice, got_text), (answer_id, choice or "-", text))
                own = len(json.dumps(text, ensure_ascii=True).encode("utf-8"))
                self.assertLessEqual(len(line.encode("utf-8")), own + OVERHEAD)


class Concurrency(AnswerProject):
    def test_two_tabs_on_one_field_end_on_the_last_write_and_a_return_to_the_sent_text_is_no_change(self):
        """Adversarial where: the field of a second tab is kept beside the first
        so the block prints one id twice, an earlier write wins over a later one,
        or a field typed away and back to the text already sent counts as a change."""
        service = self.serve()
        self.post(service, answer_message("q1", "yes", "tab one"))
        self.post(service, answer_message("q1", "no", "tab two"))
        self.post_send(service)
        first, rest = self.block(self.wait_out())
        self.assertEqual(first, f"answers {self.rid} send 1: 1 changed of 1")
        self.assertEqual([parse_line(line) for line in rest], [("q1", "no", "tab two")])
        self.post(service, answer_message("q1", "yes", "tab one again"))
        self.post(service, answer_message("q1", "no", "tab two"))
        self.post_send(service)
        out = self.wait_out()
        self.assertEqual([line for line in out.splitlines() if line.startswith("answers ")], [], out)

    def test_an_answer_that_lands_between_a_send_and_the_print_of_its_block_is_handed_on_exactly_once(self):
        """Adversarial where: an answer posted after the send file is written but
        before the waiter prints is lost (printed in neither block), printed twice,
        or printed in the first block and marked unsent so the next send repeats it."""
        service = self.serve()
        self.post(service, answer_message("q1", "yes", "before the send"))
        self.post_send(service)
        self.post(service, answer_message("q1", "no", "after the send"))
        first_out = self.wait_out()
        self.post_send(service)
        second_out = self.wait_out()
        printed = []
        for out in (first_out, second_out):
            for line in out.splitlines():
                if line.startswith("q1 "):
                    printed.append(parse_line(line)[2])
        self.assertEqual(printed[-1], "after the send", (first_out, second_out))
        self.assertLessEqual(len(printed), 2, (first_out, second_out))
        self.assertNotEqual(printed, ["after the send", "after the send"], (first_out, second_out))


class PageOrderAfterRevision(AnswerProject):
    def test_a_stored_answer_whose_guess_a_revised_page_dropped_does_not_break_the_order_of_the_rest(self):
        """Adversarial where: the revised page no longer holds `q14.g2`; its stored
        answer is placed by file order among the others or ahead of the ones the
        page holds, so the remaining ids leave page order."""
        service = self.serve()
        self.put_all(service)
        text = self.page.read_text(encoding="utf-8")
        revised = re.sub(r'<fieldset\b[^>]*data-answer-id="q14\.g2".*?</fieldset>', "", text, flags=re.S)
        self.assertNotEqual(text, revised, "the fieldset of q14.g2 was not found in the built page")
        self.page.write_text(revised, encoding="utf-8", newline="")
        self.post_send(service)
        out = self.wait_out()
        first, rest = self.block(out)
        shown = [parse_line(line)[0] for line in rest]
        kept = [i for i in EXPECTED_IDS if i != "q14.g2"]
        self.assertEqual([i for i in shown if i != "q14.g2"], kept, out)


class HandEditedNotesFile(AnswerProject):
    def test_one_malformed_answer_among_good_ones_is_skipped_and_the_count_holds_the_rest(self):
        """Adversarial where: an `answers` entry written by hand with a number for
        its text, a list for its choice or no text at all aborts the print of the
        whole block or is counted in M, so the first line disagrees with the lines."""
        service = self.serve()
        self.post(service, answer_message("q1", "yes", "good one"))
        self.post(service, answer_message("q3", "no", "good three"))
        path = reviewlib.notes_path(self.request_path(self.rid), PAGE_INDEX)
        body = json.loads(path.read_text(encoding="utf-8"))
        body["answers"]["q2"] = {"choice": "yes", "text": 7, "about": "", "at": "t"}
        body["answers"]["q4"] = {"choice": ["no"], "text": "x", "about": "", "at": "t"}
        body["answers"]["q5"] = {"choice": None}
        body["answers"]["q6"] = "not an object"
        path.write_text(json.dumps(body), encoding="utf-8")
        self.post_send(service)
        first, rest = self.block(self.wait_out())
        self.assertEqual(first, f"answers {self.rid} send 1: 2 changed of 2")
        self.assertEqual([parse_line(line)[0] for line in rest], ["q1", "q3"])


class VerdictBlock(AnswerProject):
    def answered(self):
        request = json.loads(self.request_path(self.rid).read_text(encoding="utf-8"))
        names = reviewlib.request_files(request)
        verdict = {"id": self.rid, "file": request["file"], "verdict": "approved", "notes": "", "at": "t",
                   "files": [{"file": name, "read": True, "note": "", "verdict": "approved"} for name in names]}
        reviewlib.verdict_path(self.request_path(self.rid)).write_text(json.dumps(verdict), encoding="utf-8")

    def test_a_verdict_with_no_answers_prints_no_block_and_one_after_a_send_prints_one_block_of_its_own(self):
        """Adversarial where: a verdict of a review nobody answered prints an empty
        `answers ... verdict: 0 of 0` block, or a verdict that follows a send mixes
        its block into the send's (one first line for both)."""
        with self.subTest("no answers held"):
            self.answered()
            out = self.wait_out()
            self.assertEqual([line for line in out.splitlines() if line.startswith("answers ")], [], out)
        with self.subTest("a send block and then a verdict block"):
            self.rid = self.send(str(self.doc), str(self.page))["id"]
            service = self.serve()
            self.post(service, answer_message("q2", "yes", "two"))
            self.post(service, answer_message("q1", "no", "one"))
            self.post_send(service)
            sent_out = self.wait_out()
            sent_first, _ = self.block(sent_out)
            self.assertIn(" send 1: 2 changed of 2", sent_first)
            self.assertNotIn("verdict", sent_out)
            self.answered()
            verdict_out = self.wait_out()
            first, rest = self.block(verdict_out)
            self.assertRegex(first, rf"^answers {re.escape(self.rid)} \S.* of 2$")
            self.assertNotIn(" send ", first)
            self.assertEqual([parse_line(line)[0] for line in rest[:2]], ["q1", "q2"])


if __name__ == "__main__":
    unittest.main()
