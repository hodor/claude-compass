"""Tests for the text that sends every review page through the teacher agent:
the web-review skill names the brief the teacher receives and the meaning check
that follows it, and step 7c of the build skill hands the wave's phase reports
to the teacher.

Adversarial themes: a brief that lets a summary stand in for the record, a
brief that omits the human's own words, a page maker step that still has the
building agent write card text, a meaning check run before the page exists, a
revised page written outside the teacher, and a 7c step that makes the stage
page without the teacher."""

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
WEB_REVIEW = REPO / "plugin" / "skills" / "web-review" / "SKILL.md"
BUILD = REPO / "plugin" / "skills" / "build" / "SKILL.md"


def read(path):
    return path.read_text(encoding="utf-8")


def squash(text):
    return re.sub(r"\s+", " ", text)


def making_a_page():
    text = read(WEB_REVIEW)
    return text.split("## Making a page", 1)[1].split("\n## ", 1)[0]


def answering_a_send():
    text = read(WEB_REVIEW)
    return text.split("## Answering a send", 1)[1].split("\n## ", 1)[0]


def step(body, number):
    match = re.search(rf"^{number}\. (.*?)(?=^\d+\. |\Z)", body, re.S | re.M)
    return squash(match.group(1)) if match else ""


class PageTeacherBriefTest(unittest.TestCase):
    def test_the_page_is_written_by_the_teacher_never_by_the_agent_that_built_the_work(self):
        """Adversarial where: step 2 still tells the page maker to write the
        card list as JSON, so the agent that built the work writes the words
        the human reads."""
        body = making_a_page()
        two = step(body, 2)
        self.assertRegex(two, r"[Ss]pawn the `teacher` agent")
        self.assertRegex(two, r"never writes card text")
        self.assertNotIn("Write the card list as JSON", read(WEB_REVIEW))

    def test_the_brief_carries_the_full_record_and_never_a_summary(self):
        """Adversarial where: the brief hands over notes or excerpts, so the
        rules and limits of the record are lost before the teacher starts."""
        two = step(making_a_page(), 2)
        self.assertIn("full record", two)
        self.assertIn("every result document", two)
        self.assertIn("never a summary", two)
        self.assertRegex(two, r"notes or excerpts")

    def test_the_brief_quotes_the_human_s_own_words_and_names_the_glossaries_and_the_question(self):
        """Adversarial where: the brief leaves out the human's words, the
        question he decides, or either glossary the teacher reads."""
        two = step(making_a_page(), 2)
        self.assertRegex(two, r"human's own words")
        self.assertIn("exactly", two)
        self.assertIn('"Decisions from the review"', two)
        self.assertRegex(two, r"the question he decides")
        self.assertIn("`glossary.md`", two)
        self.assertIn("`.compass/glossary.md`", two)

    def test_the_meaning_check_runs_after_the_page_is_built_and_sends_each_loss_back(self):
        """Adversarial where: `deck meaning` is named before the page exists,
        or a loss it names is reported instead of going back to the teacher."""
        body = making_a_page()
        three = step(body, 3)
        self.assertIn("compass deck meaning <page>", three)
        self.assertRegex(three, r"back to the teacher with the record line")
        self.assertLess(body.index("compass deck build"), body.index("compass deck meaning"))
        self.assertLess(body.index("compass deck meaning"), body.index("compass review <record>"))

    def test_a_revised_page_after_a_send_is_written_by_the_teacher_from_the_notes_and_the_record(self):
        """Adversarial where: the round steps rebuild the page with no teacher,
        so a revision is written by the agent that answered the notes."""
        six = step(answering_a_send(), 6)
        self.assertIn("`teacher`", six)
        self.assertIn("notes", six)
        self.assertIn("revised record", six)
        self.assertIn("compass deck build <cards.json> --since <commit>", six)

    def test_step_7c_of_the_build_skill_makes_the_stage_page_through_the_teacher(self):
        """Adversarial where: step 7c sends the stage page without the teacher,
        or hands the teacher a summary of the wave's phase reports."""
        pause = next(b for b in re.split(r"\n\s*\n", read(BUILD)) if "**7c." in b)
        flat = squash(pause)
        self.assertIn("web-review skill", flat)
        self.assertIn("`teacher`", flat)
        self.assertRegex(flat, r"phase reports, which reach it whole")


if __name__ == "__main__":
    unittest.main()
