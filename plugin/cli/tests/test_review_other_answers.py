"""Tests for the "Other" choice every question card of a review page offers.

The page's own radios list the card's choices or options; the review layer adds
Other to them. The service takes `other` for a question, a question answered
`other` stays open until its text explains it, and the answers block hands the
word `other` and the explanation to Compass.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
from tests import test_review_web as web_tests  # noqa: E402
from tests.test_review_answers import AnswerProject, answer_message, parse_line  # noqa: E402

PAGE = (
    '<fieldset class="answer" data-answer-id="c-q" data-about="Which?">'
    '<input type="radio" name="a" value="Flat"><input type="radio" name="a" value="Nested"></fieldset>'
    '<fieldset class="answer" data-answer-id="c-q.g1" data-about="warm">'
    '<input type="radio" name="b" value="right"><input type="radio" name="b" value="wrong"></fieldset>'
    '<fieldset class="answer" data-answer-id="c-o" data-about="Pick" data-widget="choice">'
    '<input type="radio" name="c" value="opt-a"><input type="radio" name="c" value="Other"></fieldset>'
)


def test_a_question_offers_other_beside_its_choices_and_a_guess_does_not():
    fields = reviewlib.page_fields(PAGE)
    assert fields["c-q"]["choices"] == ["Flat", "Nested", "other"]
    assert fields["c-q.g1"]["choices"] == ["right", "wrong"]
    assert fields["c-o"]["choices"] == ["opt-a", "Other", "other"]


class OtherOpenQuestion(web_tests.WebProject):
    def test_an_other_with_no_explanation_is_open_and_holds_approval(self):
        """Adversarial where: the pick alone counts as an answer, or blanks count
        as an explanation."""
        request = self.start(self.page)
        path = reviewlib.review_dir(self.vault) / f"{self.rid}.request.json"
        for choice, text in (("other", ""), ("other", " \n "), ("Other", "")):
            reviewlib.save_answer(path, 0, "c-question", choice, text, "about")
            self.assertEqual(reviewlib.open_questions(self.vault, path, request, [0]), {0: ["c-question"]},
                             (choice, text))
            status, answer = self.route("verdict", {"document": 0, "verdict": "approved"})
            self.assertEqual(status, 409, answer)
        reviewlib.save_answer(path, 0, "c-question", "other", "only on Fridays", "about")
        self.assertEqual(reviewlib.open_questions(self.vault, path, request, [0]), {})


class OtherAnswers(AnswerProject):
    def test_other_is_taken_for_a_question_and_handed_on_with_its_explanation(self):
        """Adversarial where: the service refuses a choice the page's radios do not
        list, or the block loses the word or the explanation."""
        service = self.serve()
        for answer_id, text in (("q1", "a third way"), ("q3", 'neither "flat"\nnor nested')):
            status, _, answer = self.post(service, answer_message(answer_id, "other", text))
            self.assertEqual(status, 200, answer)
        self.post_send(service)
        _, rest = self.block(self.wait_out())
        self.assertEqual([parse_line(line) for line in rest],
                         [("q1", "other", "a third way"), ("q3", "other", 'neither "flat"\nnor nested')])
