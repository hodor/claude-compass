"""Tests for the guide skill: it keeps `AskUserQuestion` among its allowed
tools for the closing questions, and its text carries no long dash."""

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
GUIDE = REPO / "plugin" / "skills" / "guide" / "SKILL.md"


class GuideRetainedContentTest(unittest.TestCase):
    def setUp(self):
        self.text = GUIDE.read_text(encoding="utf-8")

    def test_ask_user_question_stays_in_allowed_tools(self):
        """Adversarial where: the skill asks its closing questions through
        `AskUserQuestion` but the frontmatter no longer grants the tool, so
        every question fails."""
        frontmatter = self.text.split("---", 2)[1]
        self.assertRegex(frontmatter, r"allowed-tools:.*\bAskUserQuestion\b")

    def test_guide_text_carries_no_dash_characters(self):
        """Adversarial where: the rewritten prose introduces an em-dash or
        en-dash (the repo bans both in every output), which a byte-budget or
        wording check never sees."""
        for char, name in ((chr(0x2014), "em-dash"), (chr(0x2013), "en-dash")):
            with self.subTest(char=name):
                self.assertNotIn(char, self.text)


if __name__ == "__main__":
    unittest.main()
