"""Tests for the "Review in a visual surface" paragraph of the pipeline rules
template: it names the skill that makes the page, the command that brings the
page back and the words of the icon set.

Adversarial themes: the `web-review` skill, the `--editor web` return path or
the "waiting on you" icon words lost from the paragraph.
"""

import re
import unittest
from pathlib import Path

RULE = Path(__file__).resolve().parents[2] / "templates" / "rules" / "compass-pipeline.md"
HEADING = "**Review in a visual surface.**"

def review_paragraph():
    text = RULE.read_text(encoding="utf-8")
    blocks = [b for b in re.split(r"\n\s*\n", text) if b.lstrip().startswith(HEADING)]
    assert len(blocks) == 1, f"expected one paragraph opening with {HEADING}, found {len(blocks)}"
    return blocks[0]


class ReviewRulePageFirst(unittest.TestCase):
    def test_paragraph_names_the_skill_the_return_path_and_the_icon_words(self):
        """Adversarial where: the paragraph keeps the prose but loses `web-review`
        (the page is never built), `--editor web` (no way back to the page) or
        "waiting on you" (the unchecked-point icon has no name)."""
        paragraph = review_paragraph()
        for needle in ("web-review", "--editor web", "waiting on you"):
            with self.subTest(needle=needle):
                self.assertIn(needle, paragraph)


if __name__ == "__main__":
    unittest.main()
