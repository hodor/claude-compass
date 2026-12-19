"""Tests for the research note kind, the seeded verdict note and the
recommended choice of an answer.

A verdict press on a page seeds one human message holding the verdict word
(`good`, `bad`, `needs research`), so the note is open and a send hands it on.
Adversarial themes: a research note lost or renamed on the way through the
notes file, a bare verdict (one seeded message, no comment) left out of a
send's note lines or of its open count, a seeded verdict counted open after it
is deleted or resolved, a recommended choice that names no radio, and a
guess whose recommended choice is not Right.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import decklib  # noqa: E402
import reviewlib  # noqa: E402
from tests.test_review_notes import NotesProject, SPEC1, make_message, make_note  # noqa: E402


def verdict_note(note_id, kind, word, card="Intro", **flags):
    note = make_note(note_id, kind, card, "", [make_message("human", word, 1)], **flags)
    note["anchor"] = {"card_id": f"c-{note_id}", "card": card, "quote": "", "element_id": None,
                      "share": {"x": 0, "y": 0, "w": 1, "h": 1}}
    return note


class VerdictNotes(NotesProject):
    def test_a_bare_verdict_of_each_kind_is_an_open_note_in_a_send(self):
        """Adversarial where: a verdict with one seeded message and no comment
        is left out of the open count, the research kind is renamed or dropped
        in the printed line, or a deleted or resolved verdict is still sent."""
        notes = [
            verdict_note("n1", "good", "good", "Gate"),
            verdict_note("n2", "bad", "bad", "Budget"),
            verdict_note("n3", "research", "needs research", "Rollout"),
            verdict_note("n4", "research", "needs research", "Gone", deleted=True),
            verdict_note("n5", "good", "good", "Done", resolved=True),
        ]
        rid = self.start_review(notes)
        self.write_send(rid)
        code, out, _ = self.wait_for(rid)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.lines_starting(out, "sent "), [f"sent {rid} 1: {SPEC1}: 3 open notes"])
        self.assertEqual(self.lines_starting(out, "note "), [
            'note n1 good card "Gate": ""',
            'note n2 bad card "Budget": ""',
            'note n3 research card "Rollout": ""',
        ])
        self.assertIn("needs research", out)
        self.assertEqual([reviewlib.is_open_note(n) for n in notes], [True, True, True, False, False])

    def test_the_research_kind_survives_a_page_save_and_a_reload(self):
        """Adversarial where: the merge of a page's notes into the notes file
        rewrites an unlisted kind to `note`, or a second save with a comment
        drops the seeded message."""
        rid = self.start_review([])
        request = self.request_path(rid)
        sent = verdict_note("p1", "research", "needs research", "Rollout")
        reviewlib.save_page_notes(request, 0, [sent], {}, {})
        held = self.read_notes(rid)["notes"]
        self.assertEqual([n["kind"] for n in held], ["research"])
        self.assertEqual([m["text"] for m in held[0]["messages"]], ["needs research"])
        comment = {**sent, "messages": sent["messages"] + [make_message("human", "needs a source", 2)]}
        reviewlib.save_page_notes(request, 0, [comment], {"p1": sent}, {})
        held = self.read_notes(rid)["notes"]
        self.assertEqual(len(held), 1)
        self.assertEqual([m["text"] for m in held[0]["messages"]], ["needs research", "needs a source"])


class RecommendedChoice(unittest.TestCase):
    def test_a_guess_recommends_right_and_a_question_names_its_recommended_choice(self):
        """Adversarial where: a guess carries no recommendation, a question
        recommends one nobody chose, or the attribute names a value no radio
        carries (a default's value is lower-cased with a hyphen)."""
        guess = decklib._render_answer("c.g1", "a guess", "Is this guess right?", decklib.GUESS_CHOICES,
                                       decklib.GUESS_CHOICES, decklib.GUESS_RECOMMENDED)
        self.assertIn('data-recommended="right"', guess)
        self.assertIn('value="right"', guess)
        question = decklib._render_answer("c", "q", "Your answer", ("Flat", "Nested"), decklib.QUESTION_CHOICES, "Nested")
        self.assertIn('data-recommended="Nested"', question)
        default = decklib._render_answer("c", "q", "Your answer", decklib.QUESTION_CHOICES, decklib.QUESTION_CHOICES,
                                         "Not sure")
        self.assertIn('data-recommended="not-sure"', default)
        self.assertIn('value="not-sure"', default)
        plain = decklib._render_answer("c", "q", "Your answer", decklib.QUESTION_CHOICES, decklib.QUESTION_CHOICES)
        self.assertNotIn("data-recommended", plain)

    def test_a_card_recommending_a_choice_it_does_not_offer_is_refused(self):
        """Adversarial where: a typo in `recommended` passes and the page then
        offers a recommendation no radio can take."""
        card = {"id": "q", "part": "question", "headline": "Which layout?", "text": ["words"],
                "choices": ["Flat", "Nested"], "recommended": "Neither"}
        with self.assertRaises(decklib.DeckError):
            decklib._check_card_shape(card, 0)


if __name__ == "__main__":
    unittest.main()
