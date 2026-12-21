"""Tests for the "Review in a visual surface" paragraph of the pipeline rules
template: it sends the page first, in plain words and in the words of the icon
set.

Adversarial themes: a sentence of the rule reworded, dropped or reordered,
the `web-review` skill, the `--editor web` return path or the "waiting on you"
icon words lost, and a banned word ("guess", "gate's subject", "gate subject")
anywhere in the paragraph.
"""

import re
import unittest
from pathlib import Path

RULE = Path(__file__).resolve().parents[2] / "templates" / "rules" / "compass-pipeline.md"
HEADING = "**Review in a visual surface.**"

NEW_SENTENCES = [
    "When an agent needs your decision on a document, it sends the document to you for review.",
    "A document inside `.compass` comes to you as its Markdown record and its page, in one review in your browser.",
    "The agent makes the page with the `web-review` skill.",
    "It commits the record and the page together before it sends them.",
    "A point the agent did not check shows the waiting on you icon and words.",
    "From the page you can open the Markdown in your Markdown editor at any time.",
    "When you press Send to Compass, the agent answers each note on the page, changes the Markdown record and the page to follow your notes, commits them, and sends you the next version",
    "When you press Approve, the agent removes the \"You decide\" box from the document, follows your notes, does the work that follows,",
    "When you press Needs changes, the agent applies your notes and your edits, and sends you the next version",
    "When you press Done, the review is approved and closed.",
    "A document outside `.compass` goes to your Markdown editor.",
    "To review one project in a Markdown editor, ask the agent: it runs `compass review --editor obsidian`, `vscode` or `cursor`.",
    "To come back to the page, it runs `compass review --editor web`.",
]


def review_paragraph():
    text = RULE.read_text(encoding="utf-8")
    blocks = [b for b in re.split(r"\n\s*\n", text) if b.lstrip().startswith(HEADING)]
    assert len(blocks) == 1, f"expected one paragraph opening with {HEADING}, found {len(blocks)}"
    return blocks[0]


class ReviewRulePageFirst(unittest.TestCase):
    def test_new_text_sentences_appear_word_for_word_in_order(self):
        """Adversarial where: a sentence of the rule is reworded, dropped or
        moved, so the rule teaches agents words other than the listed ones."""
        paragraph = review_paragraph()
        cursor = -1
        for sentence in NEW_SENTENCES:
            with self.subTest(sentence=sentence[:60]):
                at = paragraph.find(sentence)
                self.assertNotEqual(at, -1, f"missing word for word: {sentence}")
                self.assertGreater(at, cursor, f"out of order: {sentence}")
                cursor = at

    def test_paragraph_names_the_skill_the_return_path_and_the_icon_words(self):
        """Adversarial where: the paragraph keeps the prose but loses `web-review`
        (the page is never built), `--editor web` (no way back to the page) or
        "waiting on you" (the unchecked-point icon has no name)."""
        paragraph = review_paragraph()
        for needle in ("web-review", "--editor web", "waiting on you"):
            with self.subTest(needle=needle):
                self.assertIn(needle, paragraph)

    def test_paragraph_has_none_of_the_old_jargon(self):
        """Adversarial where: a banned word ("guess", "gate's subject", "gate
        subject") appears in any sentence of the paragraph, in any letter case."""
        paragraph = review_paragraph().lower()
        for banned in ("guess", "gate's subject", "gate subject"):
            with self.subTest(banned=banned):
                self.assertNotIn(banned, paragraph)


if __name__ == "__main__":
    unittest.main()
